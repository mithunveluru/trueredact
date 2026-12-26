"""What does the page look like where a character should be?

Geometry decides most cases. The rendered page settles the rest: pictures, unusual
blending, and text in the same colour as what lies behind it.
"""

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from functools import lru_cache
from math import dist
from operator import sub
from threading import Lock

import pymupdf

from .geometry import BBox, intersect, union
from .models import ALIKE
from .order import display_list
from .visibility import SEAMLESS, Visibility

_SCALE = 2.0
_MAX_PIXELS = 6_000_000
"""One grey byte each. Two pixels per point shows strokes of 6 pt type; larger
sheets are drawn smaller, and spots too small to judge are answered with None."""

_EDGE = 24
"""Grey steps out of 255 between neighbours that count as an edge. JPEG noise on a
flat scanned area stays below this; grey text on white is far above it."""

_EDGE_SHARE = 0.03
"""Up to this share of edges is still noise. In a large letter even its own outline is
less than that, so the count must also stay below one edge for each row or column: the
two sides of a single stroke already make twice as many."""

_MIN_SIDE = 3

_STROKES, _SPECK = 0.3, 0.05
"""Share of the rows or columns of a spot that cross at least one stroke where it shows
a letter, and the share of a spot up to which dark or light dots are only dust."""

_SHIFTS = sorted(
    ((x, y) for x in range(-12, 13) for y in range(-5, 6)),
    key=lambda at: abs(at[0]) + abs(at[1]),
)
"""Pixels. Recognised words sit loosely on a scan."""

COLOUR_CONTRAST = 40.0
"""Distance between two colours, in Lab units, from which one is plainly readable on
the other. Grey alone is blind to colour: pure yellow is 7 grey steps from white, and
white numbers on yellow are easy to read. Lab distance follows the eye. Tinted papers,
on which white text cannot be read, lie up to 22 from white (cream), and strong
yellow, lime or cyan from 50 to 97. In doubt text counts as hidden, so the number sits
close to the strong colours."""


@lru_cache(maxsize=512)
def _marks(limit: float) -> bytes:
    return bytes(value > limit for value in range(256))


@lru_cache(maxsize=4096)
def _lab(red: int, green: int, blue: int) -> tuple[float, float, float]:
    """An sRGB pixel in CIE Lab, where equal distances look equally different."""
    r, g, b = (
        v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
        for v in (red / 255, green / 255, blue / 255)
    )
    x, y, z = (
        v ** (1 / 3) if v > 0.008856 else 7.787 * v + 16 / 116
        for v in (
            (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.9505,
            0.2126 * r + 0.7152 * g + 0.0722 * b,
            (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.089,
        )
    )
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


View = Callable[[], AbstractContextManager]


class PagePixels:
    """Renders at most three times, and only if somebody asks."""

    def __init__(
        self,
        doc: pymupdf.Document,
        page_number: int,
        lock: Lock,
        view: View = nullcontext,
    ) -> None:
        """Inside of `view()` the document shows the layers that are asked about."""
        self._doc = doc
        self._view = view
        self._lock = lock
        self._index = page_number - 1
        self._with: tuple | None = None
        self._without: tuple | None = None
        self._coloured: tuple | None = None
        self._sight: Visibility | None = None
        self._shapes: tuple | None = None
        self._thick: tuple | None = None
        box = doc.load_page(self._index).cropbox
        self.size = box.width, box.height

    @property
    def sight(self) -> Visibility:
        if self._sight is None:
            with self._view():
                self._sight = Visibility(self._doc.load_page(self._index), self._lock)
        return self._sight

    def prepare(self) -> None:
        """Read what a look at the page needs, while the document is surely open."""
        assert self.sight

    def lost(
        self, boxes: list[BBox], doubtful: Sequence[int] = ()
    ) -> list[float | None]:
        """The share of each letter that nobody can see, None for one without ink."""
        return self.sight.lost(boxes, doubtful)

    def faint(self, boxes: list[BBox]) -> list[int]:
        """Letters that change the page less than they could."""
        return self.sight.faint(boxes)

    def veiled(self, boxes: list[BBox]) -> list[bool]:
        """Letters that only show where hairlines are drawn thinner than a dot."""
        return self.sight.veiled(boxes)

    def release(self) -> None:
        """Forget the pictures. A long document would otherwise keep one per page."""
        self._with = self._without = self._coloured = self._sight = None
        self._shapes = self._thick = None

    def _draw(
        self, page: pymupdf.Page, colorspace=pymupdf.csGRAY, area: BBox | None = None
    ) -> tuple:
        rect = page.cropbox
        size = max(rect.width * rect.height, 1.0)
        scale = min(_SCALE, (_MAX_PIXELS / size) ** 0.5)
        with self._lock, self._view():
            # Characters are measured before rotation, so the picture is too
            matrix = page.derotation_matrix * pymupdf.Matrix(scale, scale)
            clip = pymupdf.Rect(area) * page.rotation_matrix if area else None
            pixmap = display_list(page).get_pixmap(
                matrix=matrix, colorspace=colorspace, alpha=0, clip=clip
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
                for xref in {image[0] for image in page.get_images(full=True)}:
                    page.delete_image(xref)  # leaves a clear picture of one pixel
                page = copy.reload_page(page)
                left = page.get_image_info()
                if any(max(image["width"], image["height"]) > 1 for image in left):
                    raise ValueError(
                        "a picture inside the page stream cannot be taken out"
                    )
                self._without = self._draw(page)
                copy.close()
            except Exception:  # noqa: BLE001 - no picture means no opinion
                self._without = ()
        return self._without

    def _page_in_colour(self) -> tuple:
        if self._coloured is None:
            try:
                page = self._doc.load_page(self._index)
                self._coloured = self._draw(page, pymupdf.csRGB)
            except Exception:  # noqa: BLE001 - no picture means no opinion
                self._coloured = ()
        return self._coloured

    @staticmethod
    def _rows(picture: tuple, box: BBox, bytes_each: int = 1) -> list[bytes] | None:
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
        first, last = x0 * bytes_each, x1 * bytes_each
        return [samples[y * stride + first : y * stride + last] for y in range(y0, y1)]

    def look(self, box: BBox) -> tuple[bool, int, int] | None:
        """(flat, darkest, lightest) inside the box, or None when it cannot be judged.

        Flat means no edges. A smooth gradient is flat too: it shows no letter.
        """
        return self._judge(self._rows(self._page_with(), box))

    def is_flat(self, box: BBox) -> bool:
        """The same for a letter of any size, which may cost one more drawing."""
        look = self.look(box)
        if look is None and intersect(box, (0.0, 0.0, *self.size)):
            look = self._judge(self.sight.enlarged(box) or None)
        return look is not None and look[0]

    def contrasts(self, boxes: list[BBox]) -> list[int | None]:
        """The contrast in each box where thin lines are drawn at least a point wide.
        None where it cannot be judged."""
        if self._thick is None:
            try:
                width, height = self.size
                size = max(width * height, 1.0)
                scale = min(_SCALE, (_MAX_PIXELS / size) ** 0.5)
                drawn = self.sight.with_thick_lines(scale)
                self._thick = (
                    *(drawn.samples, drawn.width, drawn.height, drawn.stride),
                    *(scale, drawn.x, drawn.y),
                )
            except Exception:  # noqa: BLE001 - no picture means no opinion
                self._thick = ()
        found = (self._rows(self._thick, box) for box in boxes)
        return [
            None if rows is None else max(map(max, rows)) - min(map(min, rows))
            for rows in found
        ]

    def is_closed(self, box: BBox) -> bool:
        """Is there nothing to see here even from very close?"""
        look = self._judge(self.sight.enlarged(box, SEAMLESS) or None)
        return look is not None and look[0]

    def on_page(self, box: BBox) -> bool:
        """Does any of this box lie on the page as shown?"""
        return intersect(box, (0.0, 0.0, *self.size)) is not None

    def all_show(self, boxes: list[BBox]) -> bool:
        """Is there something to see in every one of these boxes? Draws only the part of
        the page around them, so it is cheap for a heading."""
        try:
            page = self._doc.load_page(self._index)
            x0, y0, x1, y1 = union(boxes)
            part = self._draw(page, area=(x0 - 2, y0 - 2, x1 + 2, y1 + 2))
        except Exception:  # noqa: BLE001 - no picture means no opinion
            return False
        looks = (self._judge(self._rows(part, box)) for box in boxes)
        return all(look is not None and not look[0] for look in looks)

    @staticmethod
    def _judge(rows: list[bytes] | None) -> tuple[bool, int, int] | None:
        if rows is None:
            return None
        low, high = min(map(min, rows)), max(map(max, rows))
        if high - low <= _EDGE:
            return True, low, high
        longest = max(len(rows), len(rows[0]))
        allowed = min(_EDGE_SHARE * 2 * len(rows) * len(rows[0]), longest)
        edges = 0
        for index, row in enumerate(rows):
            steps = [*map(sub, row, row[1:])]
            if index:
                steps += map(sub, row, rows[index - 1])
            if max(steps) > _EDGE or min(steps) < -_EDGE:
                edges += sum(step > _EDGE or step < -_EDGE for step in steps)
                if edges > allowed:
                    return False, low, high  # most spots show a letter
        return True, low, high

    def has_strokes(self, box: BBox) -> bool | None:
        """Does this spot look like a letter? One edge, as where two colours of a logo
        meet, is no stroke, and neither is dust. None when it cannot be judged."""
        rows = self._rows(self._page_with(), box)
        if rows is None:
            return None
        low, high = min(map(min, rows)), max(map(max, rows))
        if high - low <= _EDGE:
            return False
        marks = [[2 * value > low + high for value in row] for row in rows]
        light = sum(map(sum, marks)) / (len(rows) * len(rows[0]))
        if min(light, 1 - light) < _SPECK:
            return False

        def crossed(lines: list) -> float:
            turns = (sum(map(bool.__ne__, x, x[1:])) for x in lines)
            return sum(count > 1 for count in turns) / len(lines)

        columns = list(zip(*marks, strict=True))
        return max(crossed(marks), crossed(columns)) >= _STROKES

    def likeness(self, box: BBox, enough: float = ALIKE) -> float | None:
        """How well the page shows the very letters that the file has in this box: 1 for
        the same shapes, about 0 for anything else. Dark and light may be swapped. None
        where the letters have no shape, as in the font of some recognised words. The
        search ends at the first place that is alike `enough`."""
        picture = self._page_with()
        if not picture:
            return None
        samples, width, height, stride, scale, *_ = picture
        if self._shapes is None:
            try:
                drawn = self.sight.shapes(scale)
                self._shapes = drawn.samples, drawn.width, drawn.height, drawn.stride
            except Exception:  # noqa: BLE001 - no picture means no opinion
                self._shapes = ()
        if not self._shapes or self._shapes[1:3] != (width, height):
            return None
        ink = self._shapes[0]
        x0, y0 = max(int(box[0] * scale) - 1, 0), max(int(box[1] * scale) - 1, 0)
        x1, y1 = (
            min(int(box[2] * scale) + 2, width),
            min(int(box[3] * scale) + 2, height),
        )
        if x1 - x0 < _MIN_SIDE or y1 - y0 < _MIN_SIDE:
            return None
        rows = [
            ink[y * self._shapes[3] + x0 : y * self._shapes[3] + x1]
            for y in range(y0, y1)
        ]
        most = max(map(max, rows))
        if most < 40:
            return None
        letters = b"".join(rows).translate(_marks(most / 2))
        seen = [samples[y * stride + x0 : y * stride + x1] for y in range(y0, y1)]
        low, high = min(map(min, seen)), max(map(max, seen))
        if high - low <= _EDGE:
            return 0.0
        table = _marks((low + high) / 2)
        shape, size = int.from_bytes(letters, "big"), len(letters)
        inked = shape.bit_count()
        best = 0.0
        for dx, dy in _SHIFTS:
            left, right = x0 + dx, x1 + dx
            if left < 0 or right > width or y0 + dy < 0 or y1 + dy > height:
                continue
            shown = int.from_bytes(
                b"".join(
                    samples[y * stride + left : y * stride + right]
                    for y in range(y0 + dy, y1 + dy)
                ).translate(table),
                "big",
            )
            light = shown.bit_count()
            if 0 < light < size and 0 < inked < size:
                both = (shape & shown).bit_count()
                spread = inked * (size - inked) * light * (size - light)
                best = max(best, abs(size * both - inked * light) / spread**0.5)
                if best >= enough:
                    break
        return best

    def texture(self, box: BBox) -> tuple[float, float, float] | None:
        """What a word looks like, whatever its letters are: how much of the box is ink,
        and how many edges a line along it and a line across it meets. None where nothing is to be seen."""
        rows = self._rows(self._page_with(), box)
        if rows is None:
            return None
        low, high = min(map(min, rows)), max(map(max, rows))
        if high - low <= _EDGE:
            return None
        marks = [[2 * value > low + high for value in row] for row in rows]
        light = sum(map(sum, marks)) / (len(rows) * len(rows[0]))

        def edges(lines: list) -> float:
            return sum(sum(map(bool.__ne__, x, x[1:])) for x in lines) / len(lines)

        return (
            min(light, 1 - light),
            edges(marks),
            edges(list(zip(*marks, strict=True))),
        )

    def only_lines(self, box: BBox) -> bool:
        """Is there nothing here but straight lines from side to side, or nothing at
        all? That is no letter, except perhaps one like I or a dash."""
        rows = self._rows(self._page_with(), box)
        if rows is None:
            return False
        return any(
            all(max(line) - min(line) <= _EDGE for line in lines)
            for lines in (rows, list(zip(*rows, strict=True)))
        )

    def stands_out(self, box: BBox, color: tuple[float, float, float]) -> bool | None:
        """Is something of this colour on view here, on a clearly other colour? For
        spots that are flat in grey. None when it cannot be judged."""
        rows = self._rows(self._page_in_colour(), box, 3)
        if rows is None:
            return None
        ink = _lab(*(round(255 * min(max(c, 0.0), 1.0)) for c in color))
        far = sorted(
            dist(ink, _lab(*row[i : i + 3]))
            for row in rows
            for i in range(0, len(row), 3)
        )
        # The letter fills only part of the spot, so most of it is the background
        back = far[len(far) * 3 // 4]
        return back >= COLOUR_CONTRAST and far[0] <= back / 2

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
