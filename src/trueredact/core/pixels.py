"""What does the page look like where a character should be?

Geometry decides most cases. The rendered page settles the rest: pictures, unusual
blending, and text in the same colour as what lies behind it.
"""

from itertools import pairwise
from threading import Lock

import pymupdf

from .geometry import BBox

_SCALE = 2.0
_MAX_PIXELS = 6_000_000
"""One grey byte each. Two pixels per point shows strokes of 6 pt type; larger
sheets are drawn smaller, and spots too small to judge are answered with None."""

_EDGE = 24
"""Grey steps out of 255 between neighbours that count as an edge. JPEG noise on a
flat scanned area stays below this; grey text on white is far above it."""

_EDGE_SHARE = 0.03

_MIN_SIDE = 3


class PagePixels:
    """Renders at most twice, and only if somebody asks."""

    def __init__(self, doc: pymupdf.Document, page_number: int, lock: Lock) -> None:
        self._doc = doc
        self._lock = lock
        self._index = page_number - 1
        self._with: tuple | None = None
        self._without: tuple | None = None

    def release(self) -> None:
        """Forget the pictures. A long document would otherwise keep one per page."""
        self._with = self._without = None

    def _draw(self, page: pymupdf.Page) -> tuple:
        rect = page.cropbox
        size = max(rect.width * rect.height, 1.0)
        scale = min(_SCALE, (_MAX_PIXELS / size) ** 0.5)
        with self._lock:
            # Characters are measured before rotation, so the picture is too
            matrix = page.derotation_matrix * pymupdf.Matrix(scale, scale)
            pixmap = page.get_pixmap(
                matrix=matrix, colorspace=pymupdf.csGRAY, alpha=False
            )
        return (
            pixmap.samples,
            pixmap.width,
            pixmap.height,
            pixmap.stride,
            scale,
            pixmap.x,
            pixmap.y,
        )

    def _page_with(self) -> tuple:
        if self._with is None:
            try:
                self._with = self._draw(self._doc.load_page(self._index))
            except Exception:  # noqa: BLE001 - no picture means no opinion
                self._with = ()
        return self._with

    def _page_without(self) -> tuple:
        """The same page with every picture taken out, or () if that cannot be done."""
        if self._without is None:
            try:
                copy = pymupdf.open()
                copy.insert_pdf(self._doc, from_page=self._index, to_page=self._index)
                page = copy[0]
                for info in page.get_image_info(xrefs=True):
                    if not info["xref"]:
                        raise ValueError(
                            "a picture inside the page stream cannot be taken out"
                        )
                for xref in {info["xref"] for info in page.get_image_info(xrefs=True)}:
                    page.delete_image(xref)
                self._without = self._draw(copy.reload_page(page))
                copy.close()
            except Exception:  # noqa: BLE001 - no picture means no opinion
                self._without = ()
        return self._without

    @staticmethod
    def _rows(picture: tuple, box: BBox) -> list[bytes] | None:
        if not picture:
            return None
        samples, width, height, stride, scale, left, top = picture
        # One pixel in from the edge, so a cover drawn flush does not look like text
        x0 = int(box[0] * scale - left) + 1
        y0 = int(box[1] * scale - top) + 1
        x1 = int(box[2] * scale - left)
        y1 = int(box[3] * scale - top)
        if x0 < 0 or y0 < 0 or x1 > width or y1 > height:
            return None
        if x1 - x0 < _MIN_SIDE or y1 - y0 < _MIN_SIDE:
            return None
        return [samples[y * stride + x0 : y * stride + x1] for y in range(y0, y1)]

    def look(self, box: BBox) -> tuple[bool, int, int] | None:
        """(flat, darkest, lightest) inside the box, or None when it cannot be judged.

        Flat means no edges. A smooth gradient is flat too: it shows no letter.
        """
        rows = self._rows(self._page_with(), box)
        if rows is None:
            return None
        low, high = min(map(min, rows)), max(map(max, rows))
        if high - low <= _EDGE:
            return True, low, high
        edges = sum(abs(a - b) > _EDGE for row in rows for a, b in pairwise(row)) + sum(
            abs(a - b) > _EDGE
            for upper, lower in pairwise(rows)
            for a, b in zip(upper, lower, strict=True)
        )
        return edges <= _EDGE_SHARE * 2 * len(rows) * len(rows[0]), low, high

    @staticmethod
    def grey_of(color: tuple[float, float, float]) -> int:
        """The grey this colour has on the rendered page. MuPDF does the conversion,
        because its colour profiles give other values than the usual formula."""
        dot = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 1, 1), False)
        dot.set_pixel(0, 0, tuple(round(255 * min(max(c, 0.0), 1.0)) for c in color))
        return pymupdf.Pixmap(pymupdf.csGRAY, dot).samples[0]

    def grey(self, x: float, y: float) -> int | None:
        """How light the page is at one point, 0 to 255."""
        picture = self._page_with()
        if not picture:
            return None
        samples, width, height, stride, scale, left, top = picture
        column, row = int(x * scale - left), int(y * scale - top)
        inside = 0 <= column < width and 0 <= row < height
        return samples[row * stride + column] if inside else None

    def shows_through(self, box: BBox) -> bool | None:
        """Is the letter still visible although a picture lies over it?

        Compares the page with and without its pictures: the letter shows if the
        same shape is there both times with a fair part of its contrast.
        """
        before = self._rows(self._page_without(), box)
        after = self._rows(self._page_with(), box)
        if before is None or after is None:
            return None
        a, b = b"".join(before), b"".join(after)
        if len(a) != len(b):
            return None
        mean_a, mean_b = sum(a) / len(a), sum(b) / len(b)
        spread_a = sum((v - mean_a) ** 2 for v in a)
        spread_b = sum((v - mean_b) ** 2 for v in b)
        if spread_a < len(a) * 25:
            return None  # no letter to look for even without the picture
        if spread_b < 0.09 * spread_a:
            return False
        together = sum((v - mean_a) * (w - mean_b) for v, w in zip(a, b, strict=True))
        return together / (spread_a * spread_b) ** 0.5 > 0.8
