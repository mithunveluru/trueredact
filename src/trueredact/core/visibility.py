"""Does a letter that is in the file also show on the page?

Rules know the usual ways to cover text. This check knows none of them. It draws the
page with and without its text. Where a letter has ink and both pictures are the same,
nobody can see that letter, whatever the reason: a box, a pattern, a hundred thin lines,
or paint of its own colour.

MuPDF does the drawing and the comparing: the page without text is laid over the page
with the blend mode Difference, so what is left is black where text changes nothing. The
kinds of paint a drawing should leave out are switched off by clearing the function the
drawing device has for them, which MuPDF then skips.
"""

from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager

import pymupdf
import pymupdf.mupdf as _mupdf

from .geometry import BBox, intersect, union
from .order import display_list

_LETTERS = ("fill_text", "stroke_text")
_REST = (
    "fill_path", "stroke_path", "fill_shade", "fill_image", "fill_image_mask",
    "begin_tile", "end_tile", "begin_group", "end_group",
)  # fmt: skip
"""Groups go too: a blend mode has nothing to work with where there is only ink."""

_SMALL = 0.5
"""Pixels per point where a whole page is looked at. A letter is a few grey dots then,
but whether they change anything can still be told, at a quarter of the cost."""

_MAX_PIXELS = 4_000_000
_PART_PIXELS = 1_500_000
_MAX_PARTS = 16
"""Places looked at closely on one page. What is left then shares one larger picture."""

_TALL = 24.0
"""Pixels a letter should have on its longer side to be judged."""
_SEAMS = 0.25, 0.8
"""Share of a letter that is lost, from and to which a look at more pixels may help."""

_SCALES = (2.0, 4.0, 8.0, 16.0, 32.0, 64.0)

_SOLID = 128
"""Out of 255: from where a pixel is mostly ink."""

SEAMLESS = 4 * _TALL
"""Pixels from which strokes side by side leave no pale seam between them."""

_NO_CHANGE = 20
"""Out of 255, in the strongest of the three colours. Ink that changes a pixel by no more
than this cannot be told from what lies behind it. White on cream paper differs by 20 to
40, pale grey print (0.85) on white by 38."""

_ROUGH_SHARE = 0.25
"""Share of a letter's pixels from which it gets a close look. At this size its edges are
grey, so a hidden letter does not reach 1. A line through a letter stays below."""


def _table(low: int, high: int) -> bytes:
    return bytes(255 if low <= value <= high else 0 for value in range(256))


_IS_SOLID, _IS_SAME = _table(_SOLID, 255), _table(0, _NO_CHANGE)
_HAS_INK = _table(8, 255)
_STEPS = ((8, 0, 5), (24, 3, 16), (64, 8, 45), (128, 17, 85), (192, 25, 120))
"""Ink from where a step begins, the change up to which such ink counts as lost, and the
change up to which it counts as faint. A pixel with little ink changes little even where
all is well. Faint is less than half of what black does on white. That is true of grey
print, and of letters with lines across them."""

_LIMITS = sorted({limit for _, *limits in _STEPS for limit in limits})
_INK_STEP = bytes(16 * sum(v >= start for start, *_ in _STEPS) for v in range(256))
_CHANGE_STEP = bytes(sum(v > limit for limit in _LIMITS) for v in range(256))


def _step_table(which: int) -> bytes:
    """255 for each pair of steps, ink * 16 + change, that counts as lost or faint."""
    marks = bytearray(256)
    for number, step in enumerate(_STEPS, 1):
        for change in range(_LIMITS.index(step[which]) + 1):
            marks[16 * number + change] = 255
    return bytes(marks)


_PAIR_HAS_INK, _PAIR_IS_LOST = _table(16, 255), _step_table(1)
_PAIR_IS_FAINT = _step_table(2)

_HAIRLINE = 1.0
"""Points. Most programs draw the thinnest line one dot wide, so a hatch of hairlines
that MuPDF draws as a grey veil is black for others. The rough look does the same."""

_VEILED = 0.8
"""Share of a letter that has to vanish under such lines before anybody is told."""


def _both(*masks: bytes) -> int:
    """A number whose bytes are 255 where all of the masks have 255. Joining numbers
    is the only way in plain Python to compare a million pixels in a few milliseconds."""
    joined = int.from_bytes(masks[0], "big")
    for mask in masks[1:]:
        joined &= int.from_bytes(mask, "big")
    return joined


class _Shapes(_mupdf.FzDevice2):
    """Paints all letters in black, those nobody is meant to see included."""

    def __init__(self, paper) -> None:
        super().__init__()
        self.use_virtual_fill_text()
        self.use_virtual_stroke_text()
        self.use_virtual_ignore_text()
        self._paper = paper
        self._how = _mupdf.FzColorParams()

    def _paint(self, text, ctm) -> None:
        _mupdf.ll_fz_fill_text(
            self._paper.m_internal, text, ctm, None, (), 1.0, self._how.internal()
        )

    def fill_text(self, ctx, text, ctm, *_) -> None:
        self._paint(text, ctm)

    def stroke_text(self, ctx, text, stroke, ctm, *_) -> None:
        self._paint(text, ctm)

    def ignore_text(self, ctx, text, ctm) -> None:
        self._paint(text, ctm)


_Lines = list[tuple[list[int], BBox]]
"""Numbers of boxes that follow each other, and the area of all of them."""


class _Part:
    """A piece of the page: where it has ink, and where that ink changes nothing."""

    def __init__(self, ink: bytes, lost: bytes, area: tuple, scale: float) -> None:
        self.ink, self.lost, self.scale = ink, lost, scale
        self.x, self.y, right, bottom = area
        self.width, self.height = right - self.x, bottom - self.y

    def count(self, box: BBox) -> tuple[int, int]:
        """Pixels of ink in the box, and how many of them change nothing."""
        x0 = max(int(box[0] * self.scale) - self.x, 0)
        x1 = min(int(box[2] * self.scale) + 1 - self.x, self.width)
        y0 = max(int(box[1] * self.scale) - self.y, 0)
        y1 = min(int(box[3] * self.scale) + 1 - self.y, self.height)
        if x0 >= x1 or y0 >= y1:
            return 0, 0
        rows = range(y0 * self.width, y1 * self.width, self.width)
        ink = lost = 0
        for row in rows:
            ink += self.ink.count(255, row + x0, row + x1)
            lost += self.lost.count(255, row + x0, row + x1)
        return ink, lost

    def shares(self, boxes: Sequence[BBox], lines: _Lines, least: float) -> list[int]:
        """The numbers of the boxes where at least this share of the ink is lost."""
        found = []
        for line, area in lines:
            if self.count(area)[1]:
                for number in line:
                    ink, lost = self.count(boxes[number])
                    if lost and lost >= least * ink:
                        found.append(number)
        return found

    def columns(self, box: BBox) -> bytes:
        """For each column of pixels in the box, 0 if it has no ink."""
        x0 = max(int(box[0] * self.scale) - self.x, 0)
        x1 = min(int(box[2] * self.scale) + 1 - self.x, self.width)
        y0 = max(int(box[1] * self.scale) - self.y, 0)
        y1 = min(int(box[3] * self.scale) + 1 - self.y, self.height)
        joined = 0
        for row in range(y0 * self.width, y1 * self.width, self.width):
            joined |= int.from_bytes(self.ink[row + x0 : row + x1], "big")
        return joined.to_bytes(max(x1 - x0, 0), "big")


class Visibility:
    """Draws only when asked, and forgets nothing that a second question may need."""

    def __init__(self, page: pymupdf.Page, lock: AbstractContextManager) -> None:
        """Reads all it needs at once, so the document may be closed afterwards."""
        self._lock = lock
        self._size = (0.0, 0.0, page.cropbox.width, page.cropbox.height)
        self._turn = page.derotation_matrix
        with lock:  # else an error here is taken for one of another thread's page
            self._shown = display_list(page)
        self._paint = self._shown.this
        self._whole: _Part | None = None
        self._faint: _Part | None = None
        self._asked: tuple[Sequence[BBox], _Lines] = ((), [])

    def _lines(self, boxes: Sequence[BBox]) -> _Lines:
        """Several questions follow each other about the same letters."""
        if self._asked[0] is not boxes:
            self._asked = boxes, list(_in_lines(boxes))
        return self._asked[1]

    def _draw(self, area: BBox, scale: float, color: bool, thin: float = 0.0) -> tuple:
        """How much each pixel changes with the text, and how much ink of text it has.
        No line is drawn thinner than `thin` pixels."""
        with self._lock:
            pymupdf.TOOLS.set_graphics_min_line_width(thin)
            try:
                return self._pictures(area, scale, color)
            finally:
                pymupdf.TOOLS.set_graphics_min_line_width(0.0)

    def _pictures(self, area: BBox, scale: float, color: bool) -> tuple:
        spread = self._turn * pymupdf.Matrix(scale, scale)
        matrix = _mupdf.FzMatrix(*spread)
        pixels = _mupdf.fz_round_rect(_mupdf.FzRect(*(value * scale for value in area)))
        limits = _mupdf.FzRect(pixels)
        space = (pymupdf.csRGB if color else pymupdf.csGRAY).this

        def run(device) -> None:
            _mupdf.fz_run_display_list(
                self._paint, device, matrix, limits, _mupdf.FzCookie()
            )

        def leave_out(device, kinds: Sequence[str]) -> None:
            for kind in kinds:
                setattr(device.m_internal, kind, None)

        paper = _mupdf.fz_new_pixmap_with_bbox(space, pixels, _mupdf.FzSeparations(), 0)
        _mupdf.fz_clear_pixmap_with_value(paper, 255)
        device = _mupdf.fz_new_draw_device(_mupdf.FzMatrix(), paper)
        run(device)
        if color:
            # A pattern is kept once drawn, with the letters in it
            _mupdf.fz_empty_store()
        _mupdf.fz_begin_group(
            device, limits, space, 1, 0, _mupdf.FZ_BLEND_DIFFERENCE, 1.0
        )
        path = _mupdf.fz_new_path()
        _mupdf.fz_rectto(path, limits.x0, limits.y0, limits.x1, limits.y1)
        white = _mupdf.new_floats(1)
        _mupdf.floats_setitem(white, 0, 1.0)
        _mupdf.fz_fill_path(
            device, path, 0, _mupdf.FzMatrix(), pymupdf.csGRAY.this, white, 1.0,
            _mupdf.FzColorParams(),
        )  # fmt: skip
        _mupdf.delete_floats(white)
        leave_out(device, _LETTERS)
        run(device)
        _mupdf.fz_end_group(device)
        _mupdf.fz_close_device(device)
        change = pymupdf.Pixmap("raw", paper).samples

        only = _mupdf.fz_new_pixmap_with_bbox(
            _mupdf.FzColorspace(), pixels, _mupdf.FzSeparations(), 1
        )
        _mupdf.fz_clear_pixmap(only)
        device = _mupdf.fz_new_draw_device(_mupdf.FzMatrix(), only)
        leave_out(device, _REST)
        run(device)
        _mupdf.fz_close_device(device)
        if color:
            _mupdf.fz_empty_store()
        where = (pixels.x0, pixels.y0, pixels.x1, pixels.y1)
        return change, pymupdf.Pixmap("raw", only).samples, where

    def shapes(self, scale: float) -> pymupdf.Pixmap:
        """The shapes of all letters on the page, whatever hides them."""
        area = _mupdf.FzRect(*(value * scale for value in self._size))
        pixels = _mupdf.fz_round_rect(area)
        paper = _mupdf.fz_new_pixmap_with_bbox(
            _mupdf.FzColorspace(), pixels, _mupdf.FzSeparations(), 1
        )
        matrix = _mupdf.FzMatrix(*(self._turn * pymupdf.Matrix(scale, scale)))
        with self._lock:
            _mupdf.fz_clear_pixmap(paper)
            device = _mupdf.fz_new_draw_device(_mupdf.FzMatrix(), paper)
            shapes = _Shapes(device)
            _mupdf.fz_run_display_list(
                self._paint, shapes, matrix, _mupdf.FzRect(pixels), _mupdf.FzCookie()
            )
            _mupdf.fz_close_device(shapes)
            _mupdf.fz_close_device(device)
        return pymupdf.Pixmap("raw", paper)

    def enlarged(self, box: BBox, tall: float = _TALL) -> list[bytes]:
        """The rows of pixels in a very small box, in grey, drawn large."""
        scale = tall / max(_side(box), 1e-3)
        turned = pymupdf.Rect(box) * ~self._turn
        with self._lock:
            pixmap = self._shown.get_pixmap(
                matrix=self._turn * pymupdf.Matrix(scale, scale),
                colorspace=pymupdf.csGRAY,
                alpha=0,
                clip=turned,
            )
        width, data = pixmap.stride, pixmap.samples
        return [data[i : i + width] for i in range(0, len(data), width)]

    def with_thick_lines(self, scale: float) -> pymupdf.Pixmap:
        """The page in grey with no line thinner than some programs draw it."""
        with self._lock:
            pymupdf.TOOLS.set_graphics_min_line_width(_HAIRLINE * scale)
            try:
                return self._shown.get_pixmap(
                    matrix=self._turn * pymupdf.Matrix(scale, scale),
                    colorspace=pymupdf.csGRAY,
                    alpha=0,
                )
            finally:
                pymupdf.TOOLS.set_graphics_min_line_width(0.0)

    def whole(self) -> _Part:
        """The page in small, enough to see where nothing is wrong."""
        if self._whole is None:
            size = self._size
            scale = min(_SMALL, (_MAX_PIXELS / max(size[2] * size[3], 1.0)) ** 0.5)
            change, drawn, where = self._draw(size, scale, False, _HAIRLINE * scale)
            pairs = int.from_bytes(drawn.translate(_INK_STEP), "big")
            pairs |= int.from_bytes(change.translate(_CHANGE_STEP), "big")
            both = pairs.to_bytes(len(drawn), "big")
            ink, lost = both.translate(_PAIR_HAS_INK), both.translate(_PAIR_IS_LOST)
            faint = both.translate(_PAIR_IS_FAINT)
            self._whole = _Part(ink, lost if 255 in lost else b"", where, scale)
            if 255 in faint:
                self._faint = _Part(ink, faint, where, scale)
        return self._whole

    def is_odd(self, box: BBox, size: float) -> bool:
        """Can a run of text in this box have letters that do not show? True where
        some ink is lost, and where ink is missing for longer than a letter is wide."""
        whole = self.whole()
        if whole.lost and whole.count(box)[1]:
            return True
        columns = whole.columns(box)
        if box[3] - box[1] > 2 * size or not columns:
            return True
        return bytes(int(1.2 * size * whole.scale) + 2) in columns

    def faint(self, boxes: Sequence[BBox]) -> list[int]:
        """Boxes with text that changes the page less than its ink could. Then it is
        worth asking whether something was painted over it."""
        self.whole()
        return self._faint.shares(boxes, self._lines(boxes), 0.4) if self._faint else []

    def has_faint(self, line: BBox, size: float) -> bool:
        """The same for any piece of a line about two letters long."""
        x0, y0, x1, y1 = line
        self.whole()
        if not self._faint or not self._faint.count(line)[1]:
            return False
        if y1 - y0 > x1 - x0:
            count = int((y1 - y0) / (2 * size)) + 1
            step = (y1 - y0) / count
            cuts = [(x0, y0 + i * step, x1, y0 + (i + 1) * step) for i in range(count)]
        else:
            count = int((x1 - x0) / (2 * size)) + 1
            step = (x1 - x0) / count
            cuts = [(x0 + i * step, y0, x0 + (i + 1) * step, y1) for i in range(count)]
        return bool(self.faint(cuts))

    def has_ink(self, box: BBox) -> bool:
        return self.whole().count(box)[0] > 0

    def suspects(self, boxes: Sequence[BBox]) -> list[int]:
        """The numbers of the boxes that need a close look."""
        whole = self.whole()
        return (
            whole.shares(boxes, self._lines(boxes), _ROUGH_SHARE) if whole.lost else []
        )

    def _without_ink(self, boxes: Sequence[BBox]) -> list[int]:
        whole = self.whole()
        found = []
        for line, area in self._lines(boxes):
            columns = whole.columns(area)
            left = max(int(area[0] * whole.scale), whole.x)
            for number in line:
                x0 = max(int(boxes[number][0] * whole.scale) - left, 0)
                x1 = max(int(boxes[number][2] * whole.scale) + 1 - left, 0)
                if not any(columns[x0:x1]):
                    found.append(number)
        return found

    def lost(
        self, boxes: Sequence[BBox], doubtful: Sequence[int] = ()
    ) -> list[float | None]:
        """For each letter the share of its ink that nobody can see. None where the
        page has no ink for it at all. The doubtful ones get a close look anyway."""
        shares: list[float | None] = [0.0] * len(boxes)
        close = sorted({*self.suspects(boxes), *doubtful, *self._without_ink(boxes)})
        for tall in (_TALL, SEAMLESS):
            # Strokes side by side leave a pale seam, unless there are pixels enough
            seen = self._look_closely([boxes[i] for i in close], tall)
            for i, share in zip(close, seen, strict=True):
                shares[i] = share
            close = [i for i in close if _SEAMS[0] <= (shares[i] or 0.0) < _SEAMS[1]]
        return shares

    def veiled(self, boxes: Sequence[BBox]) -> list[bool]:
        """Would these letters vanish if the thinnest lines were one dot wide?"""
        found = [False] * len(boxes)
        whole = self.whole()
        close = whole.shares(boxes, self._lines(boxes), _VEILED) if whole.lost else []
        shares = self._look_closely([boxes[i] for i in close], thin=_HAIRLINE)
        for i, share in zip(close, shares, strict=True):
            found[i] = share is not None and share >= _VEILED
        return found

    def _look_closely(
        self, boxes: Sequence[BBox], tall: float = _TALL, thin: float = 0.0
    ) -> list[float | None]:
        shares: list[float | None] = [None] * len(boxes)
        for numbers, area, scale in _parts(boxes, self._size, tall):
            change, drawn, where = self._draw(area, scale, True, thin * scale)
            same = change.translate(_IS_SAME)
            channels = same[0::3], same[1::3], same[2::3]
            left = numbers
            for table in (_IS_SOLID, _HAS_INK):  # some letters are thinner than a dot
                ink = drawn.translate(table)
                lost = _both(ink, *channels).to_bytes(len(ink), "big")
                part = _Part(ink, lost, where, scale)
                for number in left:
                    count, gone = part.count(boxes[number])
                    shares[number] = gone / count if count else None
                left = [n for n in left if shares[n] is None]
                if not left:
                    break
            if left:
                # Letters can also cut a picture out, and then they show without ink
                everywhere = b"\xff" * len(ink)
                lost = _both(*channels).to_bytes(len(ink), "big")
                part = _Part(everywhere, lost, where, scale)
                for number in left:
                    count, gone = part.count(boxes[number])
                    if count - gone > 0.05 * count:
                        shares[number] = 0.0
        return shares


def _in_lines(boxes: Sequence[BBox]) -> Iterator[tuple[list[int], BBox]]:
    """Letters that follow each other on a level line together, with the area of all.
    One question about a line answers most questions about its letters."""
    line: list[int] = []
    left = top = right = bottom = first = 0.0
    for number, (x0, y0, x1, y1) in enumerate(boxes):
        if line:
            low, high = min(top, y0), max(bottom, y1)
            tall = max(y1 - y0, first)
            if high - low <= 2 * tall and max(right, x1) - min(left, x0) < 60 * tall:
                line.append(number)
                left, right, top, bottom = min(left, x0), max(right, x1), low, high
                continue
            yield line, (left, top, right, bottom)
        line, first = [number], y1 - y0
        left, top, right, bottom = x0, y0, x1, y1
    if line:
        yield line, (left, top, right, bottom)


def _side(box: BBox) -> float:
    return max(box[2] - box[0], box[3] - box[1])


def _parts(
    boxes: Sequence[BBox], page: BBox, tall: float
) -> Iterator[tuple[list[int], BBox, float]]:
    """Neighbouring boxes together, each lot at a scale that suits its letters."""
    lots: dict[float, list[int]] = {}
    for number, box in enumerate(boxes):
        if intersect(box, page) is None:
            continue
        need = tall / max(_side(box), 1e-3)
        scale = next((s for s in _SCALES if s >= need), _SCALES[-1])
        lots.setdefault(scale, []).append(number)
    count = 0
    for scale, numbers in lots.items():
        numbers.sort(key=lambda n: (round(boxes[n][3]), boxes[n][0]))
        lot: list[int] = []
        area: BBox | None = None
        for number in numbers:
            wider = union([area, boxes[number]]) if area else boxes[number]
            large = (wider[2] - wider[0]) * (wider[3] - wider[1]) * scale * scale
            if area and large > _PART_PIXELS and count < _MAX_PARTS:
                yield lot, _around(area, page), scale
                count += 1
                lot, wider = [], boxes[number]
            lot.append(number)
            area = wider
        if area:
            size = max((area[2] - area[0]) * (area[3] - area[1]), 1e-6)
            yield lot, _around(area, page), min(scale, (_MAX_PIXELS / size) ** 0.5)
            count += 1


def _around(area: BBox, page: BBox) -> BBox:
    wide = (area[0] - 0.5, area[1] - 0.5, area[2] + 0.5, area[3] + 0.5)
    return intersect(wide, page) or page
