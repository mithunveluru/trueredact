"""The detection core: which letters can still be read out of the file but not seen?

Pure and deterministic. No I/O and no PyMuPDF: it consumes `PageContent` and returns
`Finding`s, so the highest-risk logic in the project can be tested with hand-built
objects. The rendered page is reachable only through the small `Pixels` interface,
and everything still works, more cautiously, without it.

One page goes through five steps:

1. every letter is compared with what was painted over it (`_Page.classify`)
2. covers that turn out to be see-through on the rendered page are thrown out
3. hidden letters next to each other become pieces of a line, in reading order
4. pieces under the same cover become one finding
5. a piece that can also be read elsewhere on the page is marked down to UNCERTAIN

Between 2 and 3 comes the check that needs no rule (`check_seen`): a letter whose ink
changes nothing on the drawn page is hidden, whatever hides it.
"""

import unicodedata
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import groupby, pairwise
from math import dist, inf
from statistics import median

from .geometry import BBox, Grid, Point, area, coverage, intersect, union
from .models import (
    ALIKE,
    CUTS_ONLY,
    TOO_MUCH,
    Char,
    Color,
    CoveredSpan,
    Finding,
    PageContent,
    Pixels,
    ShapeObject,
    TextSpan,
    Verdict,
)

COVERED = 0.65
"""Share of a letter's ink that must be hidden to call it covered. Measured on 12 pt
Helvetica, Times and Courier: a box that stops at the baseline, and so leaves the
tails of g and y showing, still covers at least 67 percent of every letter."""

TOUCHED = 0.4
"""Below this a letter counts as readable. In the same measurement a 1 pt strike
through covered at most 20 percent of a letter and a 2 pt one at most 40. A box that
slips 2 pt into a line covered a typical letter by 31 to 39 percent. Between the two
numbers nobody can say, so the result is UNCERTAIN."""

LINE_COVERED = 0.65
"""Share of a line's height, from the baseline to its tallest letter, that a box must
hide when it cuts through the line. Ink alone misjudges this: a box over the lower half
of `Tarrow` hides 78 percent of the small letters, and the row of tops above it can
still be read. In the tuning files every box meant as half a line hid at most 60
percent of this height, and no box meant to hide a name cut through its letters at
all. The small letters of common fonts end at 62 to 73 percent, so from about here only
the tips of tall letters are left. Tails below the baseline do not count."""

OPAQUE = 0.9
"""Opacity from which any fill hides text."""

DARK_OPAQUE = 0.5
"""Opacity from which a dark fill counts as a cover. Someone who draws a dark box
meant to hide the text, and one that is both see-through and copyable is worse, not
better. A light fill this thin is a highlighter."""

_DARK = 0.4
_WHITE = (1.0, 1.0, 1.0)
_HIDDEN_CONTRAST = 0.15
_PALE, _TRACE = 110, 10
"""Out of 255: the contrast on white up to which print counts as pale, and the contrast
from which it can still be seen."""

_SAME_GREY = 24
"""Out of 255: two greys nobody tells apart in a small spot."""

_SAME_COLOR = 0.08
_WORK_LIMIT = 2_500_000
"""Comparisons per page before giving up with an UNCERTAIN result. A page of dense
text under a hundred boxes needs well under one million."""

_GLANCES = 100_000
"""Box comparisons before a page is read letter by letter without looking further."""

_RULE = 0.12
"""Table rules and underlines that touch a run of text cannot hide it while together
they are no higher than this share of the type size: small letters are 0.4 to 0.55 of
it, and less than 40 percent of a letter does not count as covered."""

_STEPS_ALONG, _STEPS_UP = 5, 8
_CUT_STEPS = 20
_LOST, _HALF_LOST = 0.8, 0.5
"""Share of a letter's ink that changes nothing on the drawn page. Dashes and thin lines
leave narrow gaps, which show up to a tenth of a letter but tell nobody what it is. From
half on nobody can say."""

_SOME_LOST = 0.12
"""The same for a letter with another one painted across it. The ink of the later letter
does show, so little is left to notice that the earlier one does not."""

_FADED = 0.6
"""Share of the contrast of the other words below which a word on a scan with something
painted over it gets a look from very close."""

_LEAST, _MOST = 0.35, 2.1
"""How far the look of a recognised word may be from the usual one of its page. On some
sixty scans, tilted and dusty ones too, all shown words were between 0.4 and 1.9."""

_FEW_WORDS = 8
"""With fewer words nobody knows what is usual, so each has to look like its letters."""

_LIKE, _FEW_ALIKE, UNLIKE = 0.4, 0.7, 0.25
"""How much the page has to look like a word to show it, the same for one or two
letters, and what is surely another picture. See `models.ALIKE`."""

_SMALLEST = 1.2
"""Points. A line whose letters are drawn lower than this, or on average narrower than
half of it, cannot be read. Three point type is 2.1 high."""

_DOT = 0.1
"""Points. No letter, just a dot."""

_MIN_REPEAT = 3
"""Letters a hidden text needs before finding it elsewhere means anything."""

_OUTSIDE = "outside"
_HIDDEN, _PARTLY, _ORDER, _PICTURE, _FLAT_PICTURE, _BLEND, _LAYER, _ABSENT, _VEILED = (
    "hidden",
    "partly",
    "order",
    "picture",
    "flat_picture",
    "blend",
    "layer",
    "absent",
    "veiled",
)
_CODES = {
    _PARTLY: "partly_covered",
    _ORDER: "order_unknown",
    _PICTURE: "image_over",
    _BLEND: "blend_unknown",
    _LAYER: "hidden_layer",
    _ABSENT: "not_shown",
    _OUTSIDE: "not_shown",
    _VEILED: "partly_covered",
}


class _TooMuchWork(Exception):
    pass


# --------------------------------------------------------------- what hides text


def _brightness(color: Color) -> float:
    return 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]


def _burn(back: float, front: float) -> float:
    return 1.0 if back >= 1 else 0.0 if front <= 0 else 1 - min(1.0, (1 - back) / front)


def _dodge(back: float, front: float) -> float:
    return 0.0 if back <= 0 else 1.0 if front >= 1 else min(1.0, back / (1 - front))


def _hard(back: float, front: float) -> float:
    return 2 * back * front if front <= 0.5 else 1 - 2 * (1 - back) * (1 - front)


_BLENDS: dict[str, Callable[[float, float], float]] = {
    "Normal": lambda b, f: f,
    "Compatible": lambda b, f: f,
    "Multiply": lambda b, f: b * f,
    "Screen": lambda b, f: b + f - b * f,
    "Darken": min,
    "Lighten": max,
    "ColorBurn": _burn,
    "ColorDodge": _dodge,
    "HardLight": _hard,
    "Overlay": lambda b, f: _hard(f, b),
    "SoftLight": lambda b, f: b,
    "Difference": lambda b, f: abs(b - f),
    "Exclusion": lambda b, f: b + f - 2 * b * f,
    "Hue": lambda b, f: b,
    "Saturation": lambda b, f: b,
    "Color": lambda b, f: b,
    "Luminosity": lambda b, f: f,
}


def hides(shape: ShapeObject) -> bool | None:
    """Would black text on white paper vanish under this? None for an unknown blend.

    The colour itself is never a reason to skip a shape: a dark blue box, or a white
    one on white paper, hides exactly as much as a black one.
    """
    if shape.fill_color is None:
        return False
    blend = _BLENDS.get(shape.blend)
    if blend is None:
        return None
    alpha = 1.0 if shape.alpha is None else shape.alpha
    left = max(abs(blend(1.0, c) - blend(0.0, c)) for c in shape.fill_color)
    if left > _HIDDEN_CONTRAST:
        return False
    return alpha >= OPAQUE or (
        alpha >= DARK_OPAQUE and _brightness(shape.fill_color) < _DARK
    )


# ------------------------------------------------------------------- one letter


@dataclass(slots=True, eq=False)
class _Letter:
    char: Char
    span: TextSpan
    size: float
    along: float
    """Where the letter starts and ends in writing direction, and its baseline."""
    end: float
    base: float
    state: str = ""
    share: float = 0.0
    covers: list[int] = field(default_factory=list)
    """Indices into `_Page.covers`, the most important first."""
    behind: ShapeObject | None = None
    label: bool = False
    """Printed on an earlier box of the kind that hides it now."""
    unseen: bool = False
    """No rule found out what hides it, but it changes nothing on the drawn page."""
    pale: bool = False
    """Pale print under a marker that leaves a trace on the page, so never a sure leak."""
    short: bool = False
    """One of the only two letters of a word that a scan does not show."""
    twins: list["_Letter"] = field(default_factory=list)

    @property
    def seen(self) -> bool:
        return not self.state and not _invisible(self.span)


@dataclass(slots=True)
class _Cover:
    box: BBox
    order: float
    shape: ShapeObject | None
    """None for a removal mark, which lies above everything."""

    def contains(self, x: float, y: float) -> bool:
        if self.shape is not None:
            return self.shape.paints(x, y)
        return self.box[0] <= x <= self.box[2] and self.box[1] <= y <= self.box[3]

    @property
    def plain(self) -> bool:
        return self.shape is None or (
            self.shape.region is None and not self.shape.clips
        )


def _spread(span: TextSpan, line: int) -> tuple[Char, ...]:
    """Letters for a span that came without any, evenly spaced over its box."""
    x0, y0, x1, y1 = span.bbox
    step = (x1 - x0) / max(len(span.text), 1)
    chars, space = [], False
    for index, text in enumerate(span.text):
        if text.isspace():
            space = True
            continue
        box = (x0 + index * step, y0, x0 + (index + 1) * step, y1)
        chars.append(Char(text, box, (box[0], y1), space, index, -line))
        space = False
    return tuple(chars)


def _letter(char: Char, span: TextSpan) -> _Letter | None:
    if area(char.bbox) <= 0:
        return None  # nothing there that could be covered
    dx, dy = span.direction
    x0, y0, x1, y1 = char.bbox
    size = span.size or (y1 - y0 if abs(dx) >= abs(dy) else x1 - x0)
    corners = char.corners or ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    reach = [x * dx + y * dy for x, y in corners]
    base = char.origin[1] * dx - char.origin[0] * dy
    return _Letter(char, span, max(size, 0.01), min(reach), max(reach), base)


def _height(letter: _Letter) -> tuple[float, float]:
    """Where the ink starts and ends above the baseline. Tails below it are left out,
    unless the letter hangs from its origin, as in vertical writing."""
    dx, dy = letter.span.direction
    x0, y0, x1, y1 = letter.char.bbox
    corners = letter.char.corners or ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    heights = [letter.base - (y * dx - x * dy) for x, y in corners]
    low, high = min(heights), max(heights)
    return (max(low, 0.0), high) if high > 0.2 * letter.size else (low, high)


def _patch(letter: _Letter) -> BBox:
    """The area to look at on the rendered page. A dash or dot is too small to judge
    alone, so it gets a little of its surroundings."""
    x0, y0, x1, y1 = letter.char.bbox
    grow_x = max(0.0, 0.3 * letter.size - (x1 - x0)) / 2
    grow_y = max(0.0, 0.45 * letter.size - (y1 - y0)) / 2
    return (x0 - grow_x, y0 - grow_y, x1 + grow_x, y1 + grow_y)


def _samples(char: Char) -> list[Point]:
    """Points spread over the inked area, following the slope of tilted text."""
    x0, y0, x1, y1 = char.bbox
    a, b, _, d = char.corners or ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    points = []
    for i in range(_STEPS_ALONG):
        s = (i + 0.5) / _STEPS_ALONG
        for j in range(_STEPS_UP):
            t = (j + 0.5) / _STEPS_UP
            points.append(
                (
                    a[0] + s * (b[0] - a[0]) + t * (d[0] - a[0]),
                    a[1] + s * (b[1] - a[1]) + t * (d[1] - a[1]),
                )
            )
    return points


# --------------------------------------------------------------------- one page


class _Page:
    def __init__(self, page: PageContent) -> None:
        self.page = page
        self.work = 0
        self.covers = self._make_covers()
        self._index_covers()
        self.painted_grid: Grid | None = None
        self.unreal: set[int] = set()
        """Paint orders of covers that turned out not to be painted at all."""
        self.images = page.images
        self.image_grid = Grid()
        for index, image in enumerate(self.images):
            self.image_grid.add(index, image.bbox)

    @cached_property
    def letters(self) -> list[_Letter]:
        return [
            letter
            for number, span in enumerate(self.page.spans, 1)
            for char in (span.chars or _spread(span, number))
            if (letter := _letter(char, span)) is not None
        ]

    def may_hide(self) -> bool:
        """Is there any text that something could hide? Looks at whole runs of text and
        at boxes only, so most pages are done without looking at a single letter.
        """
        over = [*self.covers, *map(_as_cover, self.see_through + self.unknown)]
        over += [
            _Cover(x.bbox, inf if x.paint_order is None else x.paint_order, None)
            for x in self.images
        ]
        over.sort(key=lambda cover: cover.order)
        backs = self._backs()
        above, below = Grid(), Grid()
        for index, cover in enumerate(over):
            above.add(index, cover.box)
        for index, shape in enumerate(backs):
            below.add(index, shape.bbox)
        steps = 0
        light: list[BBox] = []
        pixels = self.page.pixels
        for span in self.page.spans:
            if _invisible(span):
                return True
            looked_at = span.color is None
            if span.color is not None and is_light(span.color):
                if not span.chars or pixels is None:
                    return True
                if pixels.on_page(span.bbox):  # book covers have a flap beside the page
                    light += [char.bbox for char in span.chars]
                    looked_at = True
            box, side = _surroundings(span)
            # Some fonts state a size far larger than their letters
            slight = _RULE * min(span.size, span.bbox[side + 2] - span.bbox[side])
            heights: list[tuple[float, float]] = []
            for cell in above.lists(box):
                for index in reversed(cell):
                    if over[index].order < span.paint_order:
                        break
                    steps += 1
                    if steps > _GLANCES:
                        return True
                    shared = intersect(box, over[index].box)
                    if shared:
                        heights.append((shared[side], shared[side + 2]))
            if _joint_length(heights) > slight:
                return True
            if looked_at:
                continue
            for cell in below.lists(box):
                for index in cell:
                    steps += 1
                    if steps > _GLANCES:
                        return True
                    shape = backs[index]
                    if shape.paint_order > span.paint_order:
                        continue
                    shared = intersect(box, shape.bbox)
                    if (
                        shared
                        and shared[side + 2] - shared[side] > slight
                        and _alike(span.color, shape.fill_color)
                    ):
                        return True
        return pixels is not None and bool(light) and not pixels.all_show(light)

    def on_paper(self, letter: _Letter) -> bool:
        pixels, box = self.page.pixels, letter.char.bbox
        middle = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        return pixels is None or pixels.on_page((*middle, box[2], box[3]))

    def spend(self, amount: int = 1) -> None:
        self.work += amount
        if self.work > _WORK_LIMIT:
            raise _TooMuchWork

    # covers

    def _make_covers(self) -> list[_Cover]:
        """Everything that may hide text, lowest first, identical boxes only once."""
        kept: dict[tuple, _Cover] = {}
        self.see_through: list[ShapeObject] = []
        self.unknown: list[ShapeObject] = []
        for shape in self.page.shapes:
            hiding = hides(shape)
            if hiding is None:
                self.unknown.append(shape)
            elif not hiding:
                if shape.fill_color is not None:
                    self.see_through.append(shape)
            else:
                exact = shape.region is not None or shape.clips
                key = (shape.bbox, id(shape) if exact else None)
                if key not in kept or kept[key].order < shape.paint_order:
                    kept[key] = _Cover(shape.bbox, shape.paint_order, shape)
        covers = sorted(kept.values(), key=lambda cover: cover.order)
        return covers + [
            _Cover(box, inf, None) for box in dict.fromkeys(self.page.redactions)
        ]

    def _index_covers(self) -> None:
        self.grid = Grid()
        for index, cover in enumerate(self.covers):
            self.grid.add(index, cover.box)

    def _over(self, letter: _Letter, without: set[int] | None = None) -> list[int]:
        """Covers painted with or after the letter that touch it, topmost first."""
        box, order = letter.char.bbox, letter.span.paint_order
        found = set()
        for cell in self.grid.lists(box):
            for index in reversed(cell):
                cover = self.covers[index]
                if cover.order < order:
                    break
                self.spend()
                if without and index in without:
                    continue
                other = cover.box
                if (
                    other[0] < box[2]
                    and box[0] < other[2]
                    and other[1] < box[3]
                    and box[1] < other[3]
                ):
                    found.add(index)
                    if (
                        cover.plain
                        and cover.order > order
                        and coverage(box, other) >= 0.999
                    ):
                        # Nothing below this one can matter any more
                        return sorted((i for i in found if i >= index), reverse=True)
        return sorted(found, reverse=True)

    def _share(self, letter: _Letter, covers: list[int]) -> tuple[float, list[int]]:
        """How much of the letter these covers hide together, most important first."""
        box = letter.char.bbox
        if letter.char.corners is None:
            for index in covers:
                if self.covers[index].plain:
                    share = coverage(box, self.covers[index].box)
                    if share >= 0.999 or (len(covers) == 1 and share > 0):
                        return share, [index]
        points = _samples(letter.char)
        total = len(points)
        left = points
        gains: list[tuple[int, int]] = []
        for index in covers:
            cover = self.covers[index]
            shape = cover.shape
            price = 1
            for region in (shape.region, *shape.clips) if shape is not None else ():
                if region is not None:
                    price += region.cost(points[0][1])
            self.spend(len(left) * price)
            rest = [p for p in left if not cover.contains(*p)]
            if len(rest) < len(left):
                gains.append((len(left) - len(rest), index))
                left = rest
            if not left:
                break
        gains.sort(key=lambda gain: (-gain[0], -gain[1]))
        return 1 - len(left) / total, [index for _, index in gains]

    def classify(self) -> None:
        for letter in self.letters:
            self.spend()
            letter.state, letter.share, letter.covers = "", 0.0, []
            if self.page.fields and self._under_field(letter):
                continue
            over = self._over(letter)
            if not over:
                continue
            later = [i for i in over if self.covers[i].order > letter.span.paint_order]
            share, used = self._share(letter, later) if later else (0.0, [])
            if share < COVERED and len(later) < len(over):
                level, together = self._share(letter, over)
                if level >= COVERED:
                    letter.state, letter.share, letter.covers = _ORDER, level, together
                    continue
            if share >= TOUCHED:
                letter.state = _HIDDEN if share >= COVERED else _PARTLY
                letter.share, letter.covers = share, used

    def _under_field(self, letter: _Letter) -> bool:
        """A comment typed over a field: a viewer that paints all fields last puts the
        field on top, and if the field is filled, its comment is gone."""
        order, fields = letter.span.paint_order, self.page.fields
        if order in fields or order < min(fields):
            return False
        later = {
            i
            for cell in self.grid.lists(letter.char.bbox)
            for i in cell
            if self.covers[i].order < order and self.covers[i].order in fields
        }
        self.spend(len(later))
        share, used = self._share(letter, sorted(later, reverse=True))
        if not later or share < COVERED:
            return False
        letter.state, letter.share, letter.covers = _ORDER, share, used
        return True

    def check_cut_lines(self) -> None:
        """A box that ends inside the letters leaves a row of tops or feet to read."""
        lines: dict[tuple[int, int], list[_Letter]] = defaultdict(list)
        for letter in self.letters:
            if (
                letter.covers
                and letter.state in (_HIDDEN, _PARTLY)
                and letter.char.text[0].isalnum()
                and self.covers[letter.covers[0]].shape is not None
            ):
                lines[letter.covers[0], letter.char.line].append(letter)
        for letters in lines.values():
            if all(x.share >= 0.999 for x in letters):
                continue
            tallest = max(_height(x)[1] for x in letters)
            tall = [x for x in letters if _height(x)[1] >= 0.9 * tallest]
            limit = (1 - LINE_COVERED) * tallest
            if 2 * sum(self._open_height(x) > limit for x in tall) < len(tall):
                continue
            for letter in letters:
                if letter.state == _HIDDEN and self._open_height(letter) > 0:
                    letter.state = _PARTLY

    def check_colours(self) -> None:
        """A shape in the colour None is there for some viewers and not for others."""
        orders = self.page.colourless
        unsure = {i for i, cover in enumerate(self.covers) if cover.order in orders}
        for letter in self.letters if unsure else ():
            if letter.state not in (_HIDDEN, _PARTLY) or unsure.isdisjoint(
                letter.covers
            ):
                continue
            sure = [
                i
                for i in self._over(letter, unsure)
                if self.covers[i].order > letter.span.paint_order
            ]
            if not sure or self._share(letter, sure)[0] < COVERED:
                # Taken for a box that may be see-through, whatever the drawn page shows
                letter.state, letter.pale = _BLEND, True

    def find_labels(self) -> None:
        """Letters printed on one removal box and then hidden by the next one.

        Removal tools print a label on their box, and where two removals overlap the
        second box hides the first label. A dark area higher than two lines is part of
        the design of the page, and text on it is as secret as any other.
        """
        hidden = [
            x
            for x in self.letters
            if x.state == _HIDDEN and x.covers and self._is_dark_box(x.covers[0])
        ]
        if not hidden:
            return
        backs = [
            s for s in self._backs() if _brightness(s.fill_color or _WHITE) < _DARK
        ]
        grid = Grid()
        for index, shape in enumerate(backs):
            grid.add(index, shape.bbox)
        for letter in hidden:
            top = self.covers[letter.covers[0]].shape
            side = _surroundings(letter.span)[1]
            earlier = []
            for index in {i for cell in grid.lists(letter.char.bbox) for i in cell}:
                shape = backs[index]
                self.spend()
                if (
                    top is not None
                    and shape.paint_order < letter.span.paint_order
                    and shape.bbox[side + 2] - shape.bbox[side] <= 2 * letter.size
                    and _alike(shape.fill_color, top.fill_color)
                    and not _alike(shape.fill_color, letter.span.color)
                ):
                    earlier.append(shape)
            if earlier:
                points = _samples(letter.char)
                self.spend(len(points) * len(earlier))
                on = sum(any(s.paints(*p) for s in earlier) for p in points)
                letter.label = on >= COVERED * len(points)

    def _is_dark_box(self, index: int) -> bool:
        shape = self.covers[index].shape
        return shape is not None and _brightness(shape.fill_color or _WHITE) < _DARK

    def _open_height(self, letter: _Letter) -> float:
        """How much of the letter's height above the baseline is open from side to
        side. Zero if no part of it is hidden from side to side, because then the box
        only slipped onto the letter from the left or right."""
        dx, dy = letter.span.direction
        low, high = _height(letter)
        wide = letter.end - letter.along
        covers = [self.covers[i] for i in letter.covers]
        is_open = is_shut = 0
        for step in range(_CUT_STEPS):
            down = letter.base - low - (step + 0.5) / _CUT_STEPS * (high - low)
            hidden = 0
            for part in (0.2, 0.5, 0.8):
                along = letter.along + part * wide
                x, y = along * dx - down * dy, along * dy + down * dx
                self.spend(len(covers))
                hidden += any(cover.contains(x, y) for cover in covers)
            is_open += hidden == 0
            is_shut += hidden == 3
        return is_open / _CUT_STEPS * (high - low) if is_shut else 0.0

    def drop_disproved_covers(self) -> bool:
        """Check covers against the rendered page. True if any had to go.

        Soft masks, and fills clipped to a letter shape, look solid in the drawing
        list. A cover is not real if its colour is missing where nothing was painted
        afterwards, or if letters under it still show there with strong contrast.
        """
        pixels = self.page.pixels
        if pixels is None:
            return False
        under: dict[int, list[_Letter]] = defaultdict(list)
        for letter in self.letters:
            if (
                letter.state == _HIDDEN
                and len(letter.covers) == 1
                and letter.share > 0.98
            ):
                under[letter.covers[0]].append(letter)
        used = {i for letter in self.letters if letter.state for i in letter.covers}
        bogus = {i for i in used if self._never_painted(self.covers[i])}
        for index, letters in under.items():
            cover = self.covers[index]
            alpha = 1.0 if cover.shape is None else cover.shape.alpha
            if cover.shape is None or (alpha is not None and alpha < OPAQUE):
                continue
            showing = unclear = checked = 0
            for letter in letters[:: max(1, len(letters) // 24)]:
                box = letter.char.bbox
                self.spend(50)
                look = pixels.look(box)
                if look is None or self._painted_after(box, cover.order):
                    continue
                checked += 1
                showing += not look[0] and look[2] - look[1] >= 100
                unclear += not look[0]
            if showing >= 2 and showing >= 0.8 * checked:
                bogus.add(index)
            elif checked and unclear >= 0.5 * checked:
                for letter in letters:
                    letter.state = _BLEND
        if bogus:
            self.unreal.update(int(self.covers[i].order) for i in bogus)
            self.covers = [c for i, c in enumerate(self.covers) if i not in bogus]
            self._index_covers()
        return bool(bogus)

    def _never_painted(self, cover: _Cover) -> bool:
        shape, pixels = cover.shape, self.page.pixels
        if (
            shape is None
            or shape.fill_color is None
            or shape.blend != "Normal"
            or (shape.alpha is not None and shape.alpha < OPAQUE)
            or pixels is None
        ):
            return False
        expected = pixels.grey_of(shape.fill_color)
        x0, y0, x1, y1 = shape.bbox
        wrong = checked = 0
        for i in range(8):
            for j in range(5):
                x, y = x0 + (i + 0.5) / 8 * (x1 - x0), y0 + (j + 0.5) / 5 * (y1 - y0)
                self.spend(10)
                grey = pixels.grey(x, y)
                if grey is None or not shape.paints(x, y):
                    continue
                spot = (x - 0.6, y - 0.6, x + 0.6, y + 0.6)
                if self._painted_after(spot, cover.order):
                    continue
                checked += 1
                wrong += abs(grey - expected) > 20
        return checked >= 5 and wrong >= 0.8 * checked

    def _painted_after(self, box: BBox, order: float) -> bool:
        if self.painted_grid is None:
            self.painted_grid = Grid()
            for index, painted in enumerate(self.page.painted):
                self.painted_grid.add(index, painted)
        for cell in self.painted_grid.lists(box):
            for index in reversed(cell):
                if index <= order:
                    break
                self.spend()
                if index not in self.unreal and intersect(
                    box, self.page.painted[index]
                ):
                    return True
        return False

    def check_see_through(self) -> None:
        """Letters under a highlight or an unknown blend: ask the rendered page."""
        shapes = self.see_through + self.unknown
        if not shapes:
            return
        grid = Grid()
        for index, shape in enumerate(shapes):
            grid.add(index, shape.bbox)
        marks_start = len(self.covers)
        added: dict[int, int] = {}
        plain: set[tuple[int, int]] = set()
        pale: list[tuple[tuple[int, int], _Letter]] = []
        for letter in self.letters:
            if letter.state or letter.span.render_mode == 3:
                continue
            box = letter.char.bbox
            near = {i for cell in grid.lists(box) for i in cell}
            self.spend(len(near) + 1)
            for index in sorted(near, reverse=True):
                shape = shapes[index]
                place = id(letter.span), index
                if (
                    shape.paint_order <= letter.span.paint_order
                    or coverage(box, shape.bbox) < COVERED
                    or not shape.paints((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
                ):
                    continue
                look = (
                    self.page.pixels.look(_patch(letter)) if self.page.pixels else None
                )
                known = index < len(self.see_through)
                if look is None and known:
                    continue
                if look is not None and not look[0]:
                    plain.add(place)
                    break
                if look is not None and (kept := self._kept(letter, look)):
                    pale.append((place, letter))
                    letter.share = 1.0 - kept
                    break
                if index not in added:
                    added[index] = marks_start + len(added)
                    self.covers.append(_Cover(shape.bbox, shape.paint_order, shape))
                letter.state = _BLEND if look is None else _HIDDEN
                letter.share, letter.covers = 1.0, [added[index]]
                break
        for place, letter in pale:
            # A narrow letter looks flat where the wide ones beside it are plain to see
            if place not in plain:
                letter.state, letter.pale = _PARTLY, True

    def _kept(self, letter: _Letter, look: tuple[bool, int, int]) -> float:
        """How much of its own contrast pale print still has under a marker, or 0 if
        that is too little to see. A nearly solid box over black text leaves a trace as
        faint, but that is a small part of what black had."""
        pixels, color = self.page.pixels, letter.span.color
        if pixels is None or color is None or is_light(color):
            return 0.0
        own, left = 255 - pixels.grey_of(color), look[2] - look[1]
        if own > _PALE or left < _TRACE or left < 0.35 * own:
            return 0.0
        return min(left / own, 1.0)

    # pictures, and text nobody can see

    def check_pictures(self) -> None:
        if not self.images:
            return
        pixels = self.page.pixels
        below: set[int] = set()
        for letter in self.letters:
            if letter.state:
                continue
            box, span = letter.char.bbox, letter.span
            over = under = gradient = False
            for cell in self.image_grid.lists(box):
                for index in cell:
                    self.spend()
                    image = self.images[index]
                    if coverage(box, image.bbox) < COVERED:
                        continue
                    if (
                        image.paint_order is None
                        or image.paint_order > span.paint_order
                    ):
                        gradient = gradient or image.gradient
                        over = over or not image.gradient
                    else:
                        under = under or not image.gradient
            look = (
                pixels.look(_patch(letter))
                if pixels and (over or under or gradient)
                else None
            )
            if _invisible(span):
                # Recognised text lies invisibly on a scan. The scan shows the same
                # letters, except where somebody blacked them out
                if look is not None and look[0] and (over or under):
                    letter.state = _FLAT_PICTURE
                elif look is None and over:
                    letter.state = _PICTURE
            elif look is not None and look[0] and (over or gradient):
                letter.state = _FLAT_PICTURE
            elif over and look is None and pixels and pixels.is_flat(_patch(letter)):
                self.spend(500)
                letter.state = _FLAT_PICTURE
            elif over and (
                look is None or not (pixels and pixels.shows_through(_patch(letter)))
            ):
                self.spend(20)
                letter.state = _PICTURE
            if letter.state:
                letter.share = 1.0
            if (over or under) and (letter.state or _invisible(span)):
                below.add(id(letter))
        if below and pixels:
            self._judge_words(below, pixels)
            self._look_through_lines(below, pixels)

    def _look_through_lines(self, below: set[int], pixels: Pixels) -> None:
        """Many thin lines over a scan are solid, but where they meet the drawn page has
        a pale seam, and in it the letters of the scan still look like themselves."""
        letters = [
            x
            for x in self.letters
            if id(x) in below and not x.state and _invisible(x.span)
        ]
        crossed = [x for x in letters if self._is_scan_painted_over(x)]
        if not crossed:
            return
        self.spend(10 * len(letters))
        known = pixels.contrasts([x.char.bbox for x in letters])
        usual = max((c for c in known if c is not None), default=0)
        crossed_ids = {id(x) for x in crossed}
        for x, contrast in zip(letters, known, strict=True):
            if id(x) not in crossed_ids or contrast is None:
                continue
            if contrast < _FADED * usual or contrast <= _SAME_GREY:
                self.spend(500)
                if pixels.is_closed(x.char.bbox):
                    x.state, x.share = _FLAT_PICTURE, 1.0
                elif contrast <= _SAME_GREY:
                    x.state, x.share = _VEILED, 1.0
        for word in self.words:
            if len(word) == 2 and all(x.state == _FLAT_PICTURE for x in word):
                for x in word:
                    x.short = True

    def _is_scan_painted_over(self, letter: _Letter) -> bool:
        box = letter.char.bbox
        pictures = [
            self.images[i].paint_order
            for cell in self.image_grid.lists(box)
            for i in cell
            if not self.images[i].gradient
            and coverage(box, self.images[i].bbox) >= COVERED
        ]
        lowest = min((order for order in pictures if order is not None), default=None)
        if lowest is None:
            return False
        for cell in self._drawings.lists(box):
            for other in reversed(cell):
                self.spend()
                if other <= lowest:
                    break
                if intersect(box, self.page.painted[other]):
                    return True
        return False

    def _judge_words(self, below: set[int], pixels: Pixels) -> None:
        """Something to see at the spot of a letter is no proof that it is the letter.
        `below` are the letters a picture may show or hide."""
        shown: list[list[_Letter]] = []
        for word in self.words:
            letters = [x for x in word if id(x) in below and x.char.text[0].isalnum()]
            flat = sum(x.state == _FLAT_PICTURE for x in letters)
            if letters and not flat and self._is_whole(letters, pixels):
                shown.append(letters)
                continue
            self.spend(20 * len(letters))
            strokes = {
                id(x): x.state != _FLAT_PICTURE
                and pixels.has_strokes(_patch(x)) is not False
                for x in letters
            }
            plain = [x for x in letters if not strokes[id(x)]]
            if not letters:
                continue
            most = 2 * len(plain) > len(letters) and (flat > 1 or len(plain) > 2)
            if (most or flat > 2) and self._is_whole(letters, pixels):
                # Thin letters such as i and l fill their own boxes and so look flat
                clear = pixels.shows_through(union(x.char.bbox for x in letters))
                for x in letters:
                    x.state = "" if clear or _invisible(x.span) else _PICTURE
                continue
            for bare, run in groupby(letters, key=lambda x: not strokes[id(x)]):
                part = list(run)
                if bare:
                    blank = sum(x.state == _FLAT_PICTURE for x in part)
                    hidden = most or blank > 2
                else:
                    seen = not _invisible(part[0].span)
                    hidden = (most or (seen and flat > 0)) and not self._is_shown(
                        part, pixels
                    )
                if hidden:
                    for x in part:
                        x.state, x.share = _FLAT_PICTURE, 1.0
            if all(x.state == _FLAT_PICTURE for x in letters):
                for x in word:
                    # A comma behind the name may well be there to see
                    if id(x) in below and pixels.has_strokes(_patch(x)) is False:
                        x.state, x.share = _FLAT_PICTURE, 1.0
                for x in letters if len(letters) == 2 else ():
                    x.short = True
            else:
                shown.append(letters)
        self._check_recognised(shown, pixels)
        self._spread_along_lines(below, pixels)

    def _is_whole(self, letters: list[_Letter], pixels: Pixels) -> bool:
        self.spend(200)
        like = pixels.likeness(union(x.char.bbox for x in letters))
        return like is not None and like >= ALIKE

    def _is_shown(self, letters: list[_Letter], pixels: Pixels) -> bool:
        self.spend(200)
        # One or two letters are like many things
        needed = _LIKE if len(letters) > 2 else _FEW_ALIKE
        like = pixels.likeness(union(x.char.bbox for x in letters), needed)
        return len(letters) > 2 if like is None else like >= needed

    def _spread_along_lines(self, below: set[int], pixels: Pixels) -> None:
        """A picture that hides one word is no scan of the words beside it, unless it
        shows them."""
        lines: dict[int, list[list[_Letter]]] = defaultdict(list)
        for word in self.words:
            if id(word[0]) in below:
                lines[word[0].char.line].append(word)
        for line in lines.values():
            for words in (line, line[::-1]):
                for word, beside in pairwise(words):
                    if (
                        any(x.state == _FLAT_PICTURE for x in word)
                        and all(x.state == _PICTURE for x in beside if id(x) in below)
                        and self._same_picture(word[0], beside[0])
                        and not self._is_shown(beside, pixels)
                    ):
                        for x in beside:
                            if id(x) in below:
                                x.state = _FLAT_PICTURE

    def _same_picture(self, a: _Letter, b: _Letter) -> bool:
        def pictures(x: _Letter) -> set[int]:
            return {
                i
                for cell in self.image_grid.lists(x.char.bbox)
                for i in cell
                if coverage(x.char.bbox, self.images[i].bbox) >= COVERED
            }

        return not pictures(a).isdisjoint(pictures(b))

    def _check_recognised(self, words: list[list[_Letter]], pixels: Pixels) -> None:
        """Recognised words that a scan does not show, although it shows the others:
        something with strokes of its own was put over them, like a hatched box."""
        found = []
        for letters in words:
            rest = [x for x in letters if x.state != _FLAT_PICTURE]
            if len(letters) > 2 and rest and _invisible(rest[0].span):
                found.append((union(x.char.bbox for x in rest), letters))
        sample = []
        for box, _ in found[:: len(found) // 12 + 1]:
            self.spend(1000)
            if (like := pixels.likeness(box, 1.0)) is not None:
                sample.append(like)
        if len(sample) < 3 or (usual := sorted(sample)[len(sample) // 2]) < ALIKE:
            self._compare_words(found, pixels)
            return
        needed = max(UNLIKE, usual / 2)
        for box, letters in found:
            self.spend(100)
            like = pixels.likeness(box, needed)
            if like is not None and like < needed:
                blank = sum(x.state == _FLAT_PICTURE for x in letters)
                for x in letters:  # where most is blank, the rest is dust
                    x.state, x.share = _FLAT_PICTURE if blank > 2 else _PICTURE, 1.0

    def _compare_words(
        self, found: list[tuple[BBox, list[_Letter]]], pixels: Pixels
    ) -> None:
        """The same where the letters of the file have no shape, or not the right one:
        a word that looks unlike the other words of the page is not surely a word."""
        looks = []
        for box, letters in found:
            self.spend(20 * len(letters))
            if look := pixels.texture(box):
                ink, along, across = look
                looks.append(((ink, along / len(letters), across), letters))
        if len(looks) < _FEW_WORDS:
            for box, letters in found:
                self.spend(200)
                if (pixels.likeness(box) or 0.0) < ALIKE:
                    for x in letters:
                        if x.state != _FLAT_PICTURE:
                            x.state, x.share = _PICTURE, 1.0
            return
        usual = [median(look[n] for look, _ in looks) for n in range(3)]
        for look, letters in looks:
            if not all(
                _LEAST * use <= value <= _MOST * use
                for value, use in zip(look, usual, strict=True)
            ):
                for x in letters:
                    x.state, x.share = _PICTURE, 1.0

    def _backs(self) -> list[ShapeObject]:
        """Shapes that text of the same colour vanishes on."""
        return [
            s
            for s in self.page.shapes
            if s.fill_color is not None
            and min(s.bbox[2] - s.bbox[0], s.bbox[3] - s.bbox[1]) >= 3
            and hides(s)
        ]

    def check_same_color(self) -> None:
        """Black on black, white on white: painted last and still invisible."""
        colors = {
            s.color
            for s in self.page.spans
            if s.color is not None and s.render_mode != 3
        }
        pixels = self.page.pixels
        backs = self._backs()
        twins = {
            c for c in colors if any(_alike(c, s.fill_color) for s in _distinct(backs))
        }
        grid = Grid()
        if twins:
            for index, shape in enumerate(backs):
                grid.add(index, shape.bbox)
        lines: dict[int, list[_Letter]] = defaultdict(list)
        for letter in self.letters:
            if letter.state:
                continue
            box, span = letter.char.bbox, letter.span
            if _invisible(span):
                if pixels is None or any(
                    intersect(box, self.images[i].bbox)
                    for cell in self.image_grid.lists(box)
                    for i in cell
                ):
                    continue
                look = pixels.look(_patch(letter))
                if look is not None and look[0]:
                    letter.state, letter.share = _HIDDEN, 1.0
                lines[letter.char.line].append(letter)
                continue
            if span.color is None:
                continue
            behind = None
            if span.color in twins:
                near = {i for cell in grid.lists(box) for i in cell}
                self.spend(len(near) + 1)
                for index in near:
                    shape = backs[index]
                    if (
                        shape.paint_order < span.paint_order
                        and (behind is None or shape.paint_order > behind.paint_order)
                        and coverage(box, shape.bbox) >= COVERED
                        and shape.paints((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
                    ):
                        behind = shape
            same = behind is not None and _alike(span.color, behind.fill_color)
            if not same and not is_light(span.color):
                continue
            patch = _patch(letter)
            if same and behind is not None:
                # The background may end a hair before the letter does
                patch = intersect(patch, behind.bbox) or patch
            look = pixels.look(patch) if pixels else None
            if pixels and look is not None and look[0] and look[2] - look[1] >= 3:
                # The same grey is not yet the same colour
                self.spend(20)
                if pixels.stands_out(patch, span.color):
                    continue
            if (look is None and same) or (look is not None and look[0]):
                letter.state, letter.share = _HIDDEN, 1.0
                letter.behind = behind if same else None
        # Invisible text over a drawing is fine if the drawing shows the same letters.
        # Lines of a table or a form are no letters
        for line in lines.values():
            bare = [
                x for x in line if x.state or (pixels and pixels.only_lines(_patch(x)))
            ]
            self.spend(20 * len(line))
            if len(bare) >= 0.8 * len(line):
                for x in bare:
                    x.state, x.share = _HIDDEN, 1.0

    # what the drawn page shows

    def check_seen(self) -> None:
        """Ask the drawn page about every letter, whatever the rules think of it."""
        pixels = self.page.pixels
        if pixels is None:
            return
        letters = [
            x
            for x in self.letters
            if x.state in ("", _PARTLY, _BLEND)
            and not _invisible(x.span)
            and pixels.on_page(x.char.bbox)
        ]
        self.spend(10 * len(letters))
        boxes = [x.char.bbox for x in letters]
        doubtful = [i for i in pixels.faint(boxes) if self._is_painted_over(letters[i])]
        shares = pixels.lost(boxes, doubtful)
        if any(shares) or None in shares:
            self._judge_shares(letters, shares)
        self._check_typed_over()
        self._clear_dots()
        clear = [x for x in letters if not x.state]
        for letter, veiled in zip(
            clear, pixels.veiled([x.char.bbox for x in clear]), strict=True
        ):
            if veiled:
                letter.state, letter.share = _VEILED, 1.0

    def _judge_shares(self, letters: list[_Letter], shares: list[float | None]) -> None:
        crossed = []
        gone = {
            id(x)
            for x, lost in zip(letters, shares, strict=True)
            if lost is None or lost >= _LOST
        }
        # The tops of tall letters tell what a half covered word says
        unsure = {
            id(x)
            for word in self.words
            if not all(id(x) in gone for x in word if x.char.text[0].isalnum())
            for x in word
            if x.state == _PARTLY
        }
        # A letter mostly gone tells nothing if the rest of its word is gone
        lonely = {
            id(x)
            for word in self.words
            if 2 * sum(id(x) in gone for x in word) >= len(word)
            for x in word
        }
        for letter, lost in zip(letters, shares, strict=True):
            if id(letter) in unsure:
                continue
            if lost is None:
                if not letter.state and letter.char.text[0].isalnum():
                    letter.state, letter.share = _ABSENT, 1.0
            elif lost >= _LOST or (
                lost >= _HALF_LOST and not letter.state and id(letter) in lonely
            ):
                self._hide(letter, lost)
            elif lost >= _HALF_LOST and not letter.state:
                letter.state, letter.share = _PARTLY, lost
            elif lost >= _SOME_LOST and not letter.state:
                crossed.append(letter)
        self._check_crossed(crossed)

    @cached_property
    def _crossed_words(self) -> set[int]:
        """Words that share their place with letters of another word."""
        grid = Grid()
        boxes = [union(x.char.bbox for x in word) for word in self.words]
        found = set()
        self.spend(20 * len(boxes))
        for index, box in enumerate(boxes):
            for cell in grid.lists(box):
                self.spend(1 + len(cell) // 4)
                for other in cell:
                    shared = intersect(box, boxes[other])
                    if shared is None:
                        continue
                    low = min(
                        min(b[2] - b[0], b[3] - b[1]) for b in (box, boxes[other])
                    )
                    if min(shared[2] - shared[0], shared[3] - shared[1]) > 0.3 * low:
                        found |= {id(self.words[index]), id(self.words[other])}
            grid.add(index, box)
        return found

    @cached_property
    def _drawings(self) -> Grid:
        """The paint operations that are no text."""
        texts = {span.paint_order for span in self.page.spans}
        grid = Grid()
        for order, box in enumerate(self.page.painted):
            if order not in texts:
                grid.add(order, box)
        self.spend(len(self.page.painted))
        return grid

    def _is_painted_over(self, letter: _Letter) -> bool:
        box, order = letter.char.bbox, letter.span.paint_order
        for cell in self._drawings.lists(box):
            for other in reversed(cell):
                self.spend()
                if other <= order:
                    break
                if intersect(box, self.page.painted[other]):
                    return True
        return False

    def _hide(self, letter: _Letter, share: float) -> None:
        if letter.pale:
            return
        box, order = letter.char.bbox, letter.span.paint_order
        photo = any(
            not image.gradient
            and (image.paint_order is None or image.paint_order > order)
            and intersect(box, image.bbox)
            for cell in self.image_grid.lists(box)
            for image in map(self.images.__getitem__, cell)
        )
        if photo and self.page.pixels:
            self.spend(500)
            photo = not self.page.pixels.is_flat(_patch(letter))
        letter.state, letter.share = _PICTURE if photo else _HIDDEN, share
        if not letter.covers:
            letter.unseen = True

    def _check_crossed(self, letters: list[_Letter]) -> None:
        """Letters that lost some ink. If another letter was painted across them, what
        still shows there may well be that one."""
        if not letters:
            return
        grid = Grid()
        for index, letter in enumerate(self.letters):
            grid.add(index, letter.char.bbox)

        def crossed(letter: _Letter) -> bool:
            box, order = letter.char.bbox, letter.span.paint_order
            for cell in grid.lists(box):
                for index in cell:
                    self.spend()
                    other = self.letters[index]
                    if other.span.paint_order > order and (
                        coverage(box, other.char.bbox) >= 0.2
                    ):
                        return True
            return False

        found = {id(one) for one in letters if crossed(one)}
        for word in self.words if found else ():
            if any(id(x) in found for x in word):
                for x in word:
                    if not x.state and (id(x) in found or crossed(x)):
                        self._hide(x, 1.0)

    def _clear_dots(self) -> None:
        """Some programs write a heading once more, a hundredth of a point high, for
        people who have the page read out. Such dots are fine if their words can be
        read on this page."""
        dots: dict[int, list[_Letter]] = defaultdict(list)
        for letter in self.letters:
            box = letter.char.bbox
            if letter.unseen and max(box[2] - box[0], box[3] - box[1]) < _DOT:
                dots[id(letter.span)].append(letter)
        if not dots:
            return
        text = _squash(" ".join(_read(x) for x in _seen_lines(self).values()))
        for letters in dots.values():
            words = _squash(letters[0].span.text)
            self.spend(1 + len(text) // 200)
            if _as_words(words, text, self):
                for letter in letters:
                    letter.state, letter.unseen = "again", False

    def _check_typed_over(self) -> None:
        """Letters with other letters on top that leave one solid area, like a row of
        black squares. The page without text does not have them either, so the letters
        do change it and only their shape is gone."""
        pixels = self.page.pixels
        if pixels is None or not self._crossed_words:
            return
        grid = Grid()
        for index, letter in enumerate(self.letters):
            if not _invisible(letter.span):
                grid.add(index, letter.char.bbox)

        def on_top(letter: _Letter) -> list[_Letter]:
            box, order = letter.char.bbox, letter.span.paint_order
            over = []
            for cell in grid.lists(box):
                self.spend(1 + len(cell) // 8)
                for index in cell:
                    other = self.letters[index]
                    if (
                        other.span.paint_order > order
                        and (
                            other.char.text != letter.char.text
                            or dist(other.char.origin, letter.char.origin)
                            > 0.35 * letter.size
                        )
                        and intersect(box, other.char.bbox)
                    ):
                        over.append(other)
            shared = [intersect(box, x.char.bbox) or box for x in over]
            return over if over and coverage(box, union(shared)) >= 0.5 else []

        for word in self.words:
            if id(word) not in self._crossed_words:
                continue
            below = [(x, over) for x in word if not x.state and (over := on_top(x))]
            told = flat = empty = 0
            for letter, over in below:
                x0, y0, x1, y1 = _patch(letter)
                tall = y1 - y0
                if letter.char.text[0].isalnum() and x1 - x0 > 0.35 * tall:  # no bar
                    told += 1
                    # The tips of tall letters may stick out
                    look = pixels.look((x0, y0 + 0.25 * tall, x1, y1 - 0.1 * tall))
                    if look is not None and look[0]:
                        paint = {
                            pixels.grey_of(x.span.color or (0, 0, 0)) for x in over
                        }
                        if any(abs(look[1] - grey) <= _SAME_GREY for grey in paint):
                            flat += 1
                        else:
                            empty += 1
            if told and flat >= 0.6 * told:
                for letter, _ in below:
                    self._hide(letter, 1.0)
            elif told and empty >= 0.6 * told:
                # Neither the letters nor what crosses them: they are cut away
                for letter in word:
                    if not letter.state:
                        letter.state, letter.share = _ABSENT, 1.0

    @cached_property
    def words(self) -> list[list[_Letter]]:
        """Letters without a space between them. Spaces between digits do not count,
        because many languages write 1 000 000."""
        lines: dict[int, list[_Letter]] = defaultdict(list)
        for letter in self.letters:
            lines[letter.char.line].append(letter)
        words: list[list[_Letter]] = []
        for line in lines.values():
            line.sort(key=lambda x: x.char.order)
            for index, x in enumerate(line):
                if index and _same_word(line[index - 1], x):
                    words[-1].append(x)
                else:
                    words.append([x])
        return words

    # text painted again

    def clear_reprints(self) -> None:
        """Forget hidden words that were painted again at the same place.

        Whole words only. A new value typed over the old one often shares letters with
        it at the very same spot: 5500 is not there again because of 55000.
        """
        spots: dict[tuple[str, int, int], list[_Letter]] = defaultdict(list)
        cell = 4.0
        for letter in self.letters:
            if letter.seen:
                x, y = letter.char.origin
                spots[(letter.char.text, int(x // cell), int(y // cell))].append(letter)
        owner = {id(x): word for word in self.words for x in word}

        def again(letter: _Letter) -> _Letter | None:
            x, y = letter.char.origin
            reach = letter.size * 0.35
            best, near = None, reach
            for cx in range(int((x - reach) // cell), int((x + reach) // cell) + 1):
                for cy in range(int((y - reach) // cell), int((y + reach) // cell) + 1):
                    for other in spots.get((letter.char.text, cx, cy), ()):
                        self.spend()
                        away = dist(other.char.origin, letter.char.origin)
                        if other is not letter and away <= near:
                            best, near = other, away
            return best

        def whole(word: list[_Letter], copied: list[_Letter], copies) -> bool:
            """Do the copies belong to words that say the same as this one? Whatever
            else those words say has to be a letter of this word that was not copied."""
            mine = {id(x) for x in copies}
            gone = {id(x) for x in copied}
            left = [x for x in word if id(x) not in gone]
            spread = {id(w): w for w in (owner[id(c)] for c in copies)}
            for other in spread.values():
                for x in other:
                    if id(x) in mine or not _counts(x, other):
                        continue
                    same = [
                        y
                        for y in left
                        if x.char.text == y.char.text
                        and dist(x.char.origin, y.char.origin) <= 0.35 * y.size
                    ]
                    if not same:
                        return False
                    left.remove(same[0])
            return len(mine) == len(copied)

        marked = {i for i, cover in enumerate(self.covers) if cover.shape is None}
        texts = {span.paint_order for span in self.page.spans}
        for word in self.words:
            telling = [x for x in word if _counts(x, word)]
            hidden = [x for x in telling if x.state] or [x for x in word if x.state]
            if hidden:
                if marked and any(marked.intersection(x.covers) for x in hidden):
                    continue
                copies = [again(x) for x in hidden]
                found = [x for x in copies if x is not None]
                if len(found) == len(hidden) and whole(word, hidden, found):
                    for one in word:
                        if one.state:
                            one.state = "again"
            elif telling and telling[0].seen and id(word) in self._crossed_words:
                # Every letter still shows, but as part of another word, and something
                # was painted between the two
                copies = [again(x) for x in telling]
                found = [x for x in copies if x is not None]
                order = telling[0].span.paint_order
                later = min((x.span.paint_order for x in found), default=order)
                if (
                    len(found) == len(telling)
                    and later > order + 1
                    and not whole(word, telling, found)
                    and self._paint_between(word, order, later, texts)
                ):
                    for one in word:
                        self._hide(one, 1.0)

    def _paint_between(
        self, word: list[_Letter], after: int, before: int, texts: set[int]
    ) -> bool:
        box = union(x.char.bbox for x in word)
        painted = self.page.painted
        self.spend(before - after)
        return any(
            order not in texts and intersect(box, painted[order])
            for order in range(after + 1, min(before, len(painted)))
        )


def _same_word(before: _Letter, x: _Letter) -> bool:
    if x.along < before.along - 0.2 * x.size and _strong(x.char.text) == "L":
        return False  # the pen went back, so this is a new text over the old one
    if not x.char.space_before:
        return True
    number = before.char.text[-1].isdigit() and x.char.text[0].isdigit()
    return number and x.along - before.end < 0.6 * x.size


def _counts(letter: _Letter, word: list[_Letter]) -> bool:
    """Does this letter change what the word says? A comma does not, a minus does."""
    kind = unicodedata.category(letter.char.text[0])
    return kind[0] in "LN\ufffd" or (
        kind in ("Sm", "Sc", "Pd", "So", "Co", "Cn") and len(word) > 1
    )


def _invisible(span: TextSpan) -> bool:
    return span.render_mode in (3, CUTS_ONLY) or span.opacity <= 0.05


def _surroundings(span: TextSpan) -> tuple[BBox, int]:
    """The box that holds all ink of a run, and the side its height is measured on."""
    x0, y0, x1, y1 = span.bbox
    side = 1 if abs(span.direction[0]) >= abs(span.direction[1]) else 0
    straight = min(abs(span.direction[0]), abs(span.direction[1])) < 0.02
    height = span.bbox[side + 2] - span.bbox[side]
    if not straight or height < 0.8 * span.size:
        # Tilted ink leaves this box, and some fonts state nonsense about their height
        pad = max(span.size, 0.5)
        return (x0 - pad, y0 - pad, x1 + pad, y1 + pad), side
    # In writing direction it is exact. A box that ends where a word starts misses it
    pad, less = max(0.1 * span.size, 0.5), min(0.05 * span.size, (x1 - x0) / 4)
    if side:
        return (x0 + less, y0 - pad, x1 - less, y1 + pad), side
    less = min(0.05 * span.size, (y1 - y0) / 4)
    return (x0 - pad, y0 + less, x1 + pad, y1 - less), side


def _joint_length(parts: list[tuple[float, float]]) -> float:
    """How much of a line these stretches take up together."""
    total, end = 0.0, -inf
    for start, stop in sorted(parts):
        total += max(0.0, stop - max(start, end))
        end = max(end, stop)
    return total


def is_light(color: Color) -> bool:
    """Could text of this colour vanish on plain paper?"""
    return min(color) >= 0.92


def _as_cover(shape: ShapeObject) -> _Cover:
    return _Cover(shape.bbox, shape.paint_order, shape)


def _distinct(shapes: list[ShapeObject]) -> list[ShapeObject]:
    return list({s.fill_color: s for s in shapes}.values())


def _alike(a: Color | None, b: Color | None) -> bool:
    if a is None or b is None:
        return False
    return max(abs(x - y) for x, y in zip(a, b, strict=True)) <= _SAME_COLOR


# ------------------------------------------------------------ pieces of a line


@dataclass(slots=True)
class _Piece:
    """Hidden letters next to each other in one line."""

    letters: list[_Letter]
    kind: str
    text: str = ""
    repeated: bool = False
    label: bool = False
    copies: list[_Letter] = field(default_factory=list)
    """The same letters painted again at the same spot. One secret to a reader, but
    every copy has to go."""

    @property
    def glyphs(self) -> tuple[int, ...]:
        letters = [*self.letters, *self.copies]
        letters += [twin for x in letters for twin in x.twins]
        return tuple(sorted({n for x in letters for n in x.char.glyphs}))

    @property
    def along(self) -> float:
        return min(x.along for x in self.letters)

    @property
    def end(self) -> float:
        return max(x.end for x in self.letters)


def _pieces(letters: list[_Letter]) -> list[_Piece]:
    lines: dict[int, list[_Letter]] = defaultdict(list)
    for letter in letters:
        if letter.state != "again":
            lines[letter.char.line].append(letter)
    pieces: list[_Piece] = []
    for line in lines.values():
        line.sort(key=lambda x: x.char.order)
        run: list[_Letter] = []
        last: _Letter | None = None
        for x in line:
            if last is not None and x.char.order == last.char.order:
                # Painted twice for a bold look, which is one letter to a reader
                if x.state:
                    last.twins.append(x)
                continue
            last = x
            if run and (not x.state or _family(x) != _family(run[-1])):
                pieces.extend(_trim(run))
                run = []
            if x.state:
                run.append(x)
        pieces.extend(_trim(run))
    return pieces


def _family(letter: _Letter) -> str:
    """States that may stand next to each other in one piece."""
    if letter.state == _PARTLY:
        return _HIDDEN
    return _PICTURE if letter.state == _FLAT_PICTURE else letter.state


def _belongs(edge: _Letter) -> bool:
    """A comma or full stop that can still be seen, under the round end of a marker
    for example, is not part of the hidden word."""
    return edge.share >= 0.5 and unicodedata.category(edge.char.text[0])[0] in "LNMS"


def _trim(run: list[_Letter]) -> list[_Piece]:
    if not run:
        return []
    family = _family(run[0])
    if family == _PICTURE:
        return _picture_pieces(run)
    if family != _HIDDEN:
        return [_Piece(run, family)]
    whole = [i for i, x in enumerate(run) if x.state == _HIDDEN]
    if whole:
        # A half covered letter at the edge belongs to the hidden word if most of
        # it is gone. Otherwise it is a readable neighbour the box slipped onto
        first, last = whole[0], whole[-1]
        while first and _belongs(run[first - 1]) and not run[first].char.space_before:
            first -= 1
        while (
            last + 1 < len(run)
            and _belongs(run[last + 1])
            and not run[last + 1].char.space_before
        ):
            last += 1
        return [
            *_trim(run[:first]),
            _Piece(run[first : last + 1], _HIDDEN),
            *_trim(run[last + 1 :]),
        ]
    if len(run) == 1 and run[0].share < 0.6:
        return []  # the side of a box slipped onto one readable letter
    return [_Piece(run, _PARTLY)]


def _picture_pieces(run: list[_Letter]) -> list[_Piece]:
    """Split text under pictures into stretches where the picture is blank, which
    hides the text, and the rest, where a picture of the same text may be showing.

    Recognised text sits loosely on a scan, so one or two letters beside a mark in
    the picture prove nothing.
    """
    pieces: list[_Piece] = []
    start = 0
    for index in range(1, len(run) + 1):
        if index < len(run) and run[index].state == run[start].state:
            continue
        part, start = run[start:index], index
        blank = part[0].state == _FLAT_PICTURE and (
            len(part) >= 3 or len(part) == len(run)
        )
        ocr = part[0].span.render_mode == 3
        if ocr and (not blank or len(part) < 3):
            # Two letters are no proof, but if they are a whole word, no detail either
            if part[0].state == _PICTURE or all(x.short for x in part):
                pieces.append(_Piece(part, _PICTURE))
            continue
        kind = _HIDDEN if blank else _PICTURE
        if pieces and pieces[-1].kind == kind == _PICTURE:
            pieces[-1].letters.extend(part)
        else:
            pieces.append(_Piece(part, kind))
    return pieces


def _join_pieces(
    pieces: list[_Piece], seen: Grid, letters: list[_Letter]
) -> list[_Piece]:
    """Join pieces of one line that the producer painted separately.

    Browsers and word processors paint a name in several steps, and two boxes may
    share one name. Neighbours on the same baseline with nothing readable between
    them are one piece of text.
    """

    def row(piece: _Piece) -> tuple:
        first = piece.letters[0]
        dx, dy = first.span.direction
        return piece.kind, round(dx, 1), round(dy, 1), first.base

    ordered = sorted(pieces, key=lambda p: (row(p), p.along))
    rows: list[list[_Piece]] = []
    for piece in ordered:
        if rows:
            last = rows[-1][-1]
            slack = 0.3 * min(piece.letters[0].size, last.letters[0].size)
            if (
                row(piece)[:3] == row(last)[:3]
                and row(piece)[3] - row(last)[3] <= slack
            ):
                rows[-1].append(piece)
                continue
        rows.append([piece])
    joined = []
    for members in rows:
        members.sort(key=lambda p: p.along)
        current = members[0]
        for piece in members[1:]:
            size = min(piece.letters[0].size, current.letters[0].size)
            gap = piece.along - current.end
            if -0.3 * size <= gap <= size and not (
                gap > 0.45 * size and _something_between(current, piece, seen, letters)
            ):
                current.letters.extend(piece.letters)
            else:
                joined.append(current)
                current = piece
        joined.append(current)
    return _join_columns(joined)


def _join_columns(pieces: list[_Piece]) -> list[_Piece]:
    """Join single letters stacked below each other, as in vertical Japanese."""

    def stacks(piece: _Piece) -> bool:
        return len(piece.letters) == 1 and ord(piece.letters[0].char.text[0]) >= 0x2E80

    single = [p for p in pieces if stacks(p)]
    if len(single) < 2:
        return pieces

    def middle(piece: _Piece) -> float:
        box = piece.letters[-1].char.bbox
        return (box[0] + box[2]) / 2

    single.sort(
        key=lambda p: (
            -round(middle(p) / p.letters[0].size),
            p.letters[0].char.origin[1],
        )
    )
    joined = [p for p in pieces if not stacks(p)]
    current: _Piece | None = None
    for piece in single:
        if current is not None and current.kind == piece.kind:
            last, size = current.letters[-1].char.origin, piece.letters[0].size
            down = piece.letters[0].char.origin[1] - last[1]
            if (
                abs(middle(piece) - middle(current)) < 0.3 * size
                and 0 < down < 1.5 * size
            ):
                current.letters.extend(piece.letters)
                continue
        current = piece
        joined.append(piece)
    return joined


def _without_copies(pieces: list[_Piece]) -> list[_Piece]:
    """The same words hidden twice at the same spot are one secret."""
    kept: dict[tuple, _Piece] = {}
    for piece in pieces:
        first = piece.letters[0]
        step = first.size * 0.5
        spot = round(piece.along / step), round(first.base / step)
        first_one = kept.setdefault((piece.kind, piece.text, *spot), piece)
        if first_one is not piece:
            first_one.copies += [*piece.letters, *piece.copies]
    return list(kept.values())


def _something_between(
    a: _Piece, b: _Piece, seen: Grid, letters: list[_Letter]
) -> bool:
    left = max(a.letters, key=lambda x: x.end)
    right = min(b.letters, key=lambda x: x.along)
    gap = union([left.char.bbox, right.char.bbox])
    for cell in seen.lists(gap):
        for index in cell:
            other = letters[index]
            middle = (other.along + other.end) / 2
            if (
                left.end < middle < right.along
                and abs(other.base - left.base) < 0.3 * left.size
            ):
                return True
    return False


# --------------------------------------------------------------- reading order


def _strong(text: str) -> str:
    """R for right to left letters, L for left to right ones and digits, M for a
    mark that sits on another letter, empty for the rest."""
    for char in text:
        kind = unicodedata.bidirectional(char)
        if kind in ("R", "AL"):
            return "R"
        if kind in ("L", "EN", "AN"):
            return "L"
        if kind == "NSM":
            return "M"
    return ""


def _read(letters: list[_Letter]) -> str:
    """The letters as a person would read them, spaces included."""
    kinds = {id(x): _strong(x.char.text) for x in letters}
    if "R" not in kinds.values():
        ordered = letters
        if len({x.char.line for x in letters}) > 1:
            first: dict[int, float] = {}
            for x in letters:
                first[x.char.line] = min(first.get(x.char.line, inf), x.along)
            ordered = sorted(letters, key=lambda x: (first[x.char.line], x.char.order))
        return "".join(
            (" " if i and _space(ordered[i - 1], x) else "") + x.char.text
            for i, x in enumerate(ordered)
        )
    # Marks travel with the letter they sit on
    bases = sorted(
        (x for x in letters if kinds[id(x)] != "M"), key=lambda x: x.along + x.end
    )
    if not bases:
        return "".join(x.char.text for x in letters)
    text = {id(x): x.char.text for x in bases}
    middles = [x.along + x.end for x in bases]
    for mark in letters:
        if kinds[id(mark)] == "M":
            at = mark.along + mark.end
            place = bisect_right(middles, at)
            near = min(
                (i for i in (place - 1, place) if 0 <= i < len(bases)),
                key=lambda i: abs(middles[i] - at),
            )
            text[id(bases[near])] += mark.char.text
    main = (
        "R"
        if sum(k == "R" for k in kinds.values()) * 2
        >= sum(k in ("R", "L") for k in kinds.values())
        else "L"
    )
    # Punctuation and spaces between two runs of the other direction go with them
    direction = [kinds[id(x)] or "?" for x in bases]
    known = [i for i, d in enumerate(direction) if d != "?"]
    before = main
    for i in range(len(direction)):
        if direction[i] == "?":
            place = bisect_right(known, i)
            after = direction[known[place]] if place < len(known) else main
            direction[i] = before if before == after else main
        else:
            before = direction[i]
    parts: list[str] = []
    index = 0
    while index < len(bases):
        stop = index
        while stop < len(bases) and direction[stop] == direction[index]:
            stop += 1
        words = []
        for i in range(index, stop):
            gap = i > index and _gap(bases[i - 1], bases[i])
            words.append((" " if gap else "", text[id(bases[i])]))
        if direction[index] == "R":
            part = "".join(
                t + (words[len(words) - 1 - k][0])
                for k, (_, t) in enumerate(reversed(words))
            )
        else:
            part = "".join(s + t for s, t in words)
        if index and _gap(bases[index - 1], bases[index]):
            parts.append(" ")
        parts.append(part)
        index = stop
    if main == "R":
        parts.reverse()
    return "".join(parts)


def _gap(left: _Letter, right: _Letter) -> bool:
    return right.along - left.end > 0.12 * min(left.size, right.size)


def _space(left: _Letter, right: _Letter) -> bool:
    if left.char.line == right.char.line and right.char.space_before:
        return True
    return left.char.line != right.char.line and (
        right.char.space_before or _gap(left, right)
    )


# -------------------------------------------------------------- whole findings


def _squash(text: str) -> str:
    return " ".join(text.split()).casefold()


def _is_part(char: str) -> bool:
    """Could this character continue a word written with spaces between words?"""
    return char.isalnum() and ord(char) < 0x2E80


def _find_repeats(pieces: list[_Piece], page: _Page) -> None:
    """Mark hidden text that can also be read somewhere else on the page."""
    wanted = [
        p
        for p in pieces
        if p.kind == _HIDDEN
        and sum(c.isalnum() for c in p.text) >= _MIN_REPEAT
        and not any(page.covers[i].shape is None for x in p.letters for i in x.covers)
    ]
    if not wanted:
        return
    readable = _squash(" ".join(_read(x) for x in _seen_lines(page).values()))
    answers: dict[str, bool] = {}
    for piece in wanted:
        needle = _squash(piece.text)
        if needle not in answers:
            page.spend(1 + len(readable) // 200)
            answers[needle] = _as_words(needle, readable, page)
        piece.repeated = answers[needle]


def _seen_lines(page: _Page) -> dict[int, list[_Letter]]:
    """The letters a reader can make out, line by line."""
    lines: dict[int, list[_Letter]] = defaultdict(list)
    # What is left of a word with hidden letters is no copy of them
    broken = {
        id(x)
        for word in page.words
        if any(x.state and not x.seen and _counts(x, word) for x in word)
        for x in word
    }
    for letter in page.letters:
        if letter.seen and id(letter) not in broken and page.on_paper(letter):
            lines[letter.char.line].append(letter)
    for number, line in list(lines.items()):
        line.sort(key=lambda x: x.char.order)
        if not is_legible([x.char.bbox for x in line]):
            del lines[number]
    return lines


def is_legible(boxes: list[BBox]) -> bool:
    """Is this line drawn large enough to be read? The size of its font does not tell,
    because a line can be squashed flat."""
    sides = sorted((x1 - x0, y1 - y0) for x0, y0, x1, y1 in boxes)
    along = union(boxes)
    if along[3] - along[1] > along[2] - along[0]:
        sides = [(high, wide) for wide, high in sides]
    return max(high for _, high in sides) >= _SMALLEST and sum(
        wide for wide, _ in sides
    ) >= _SMALLEST / 2 * len(sides)


def _as_words(needle: str, text: str, page: _Page) -> bool:
    at = text.find(needle)
    while at >= 0:
        page.spend()
        end = at + len(needle)
        starts = at == 0 or not (_is_part(text[at - 1]) and _is_part(needle[0]))
        ends = end == len(text) or not (_is_part(text[end]) and _is_part(needle[-1]))
        if starts and ends:
            return True
        at = text.find(needle, at + 1)
    return False


def _says_something(piece: _Piece) -> bool:
    """Only punctuation is no secret, and dotted lines run under many boxes."""
    return any(unicodedata.category(c)[0] in "LNS" or c == "\ufffd" for c in piece.text)


def _group(pieces: list[_Piece]) -> list[list[_Piece]]:
    """Pieces under the same main cover belong together, like a covered paragraph."""
    parent = list(range(len(pieces)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner: dict[tuple, int] = {}
    for index, piece in enumerate(pieces):
        keys = {("cover", x.covers[0]) for x in piece.letters if x.covers}
        keys |= {
            ("behind", id(x.behind)) for x in piece.letters if x.behind is not None
        }
        if piece.kind == _PICTURE:
            keys = {("picture", 0)}
        for key in keys:
            full = (piece.kind, piece.repeated, piece.label, *key)
            if full in owner:
                parent[root(index)] = root(owner[full])
            else:
                owner[full] = index
    groups: dict[int, list[_Piece]] = defaultdict(list)
    for index, piece in enumerate(pieces):
        groups[root(index)].append(piece)
    return list(groups.values())


def _finding(group: list[_Piece], page: _Page) -> Finding:
    first = group[0]
    letters = [x for piece in group for x in piece.letters]
    used = list(dict.fromkeys(i for x in letters for i in x.covers))
    counted: dict[int, int] = defaultdict(int)
    for x in letters:
        for i in x.covers[:1]:
            counted[i] += 1
    shapes = [i for i in used if page.covers[i].shape is not None]
    main = max(shapes, key=lambda i: counted[i], default=None)
    shape = page.covers[main].shape if main is not None else first.letters[0].behind
    covers = [page.covers[i].box for i in used]
    if not covers and shape is not None:
        covers = [shape.bbox]
    marked = any(page.covers[i].shape is None for i in used)
    low, high = min(x.share for x in letters), max(x.share for x in letters)
    what = f"{len(letters)} character{'s' if len(letters) > 1 else ''}"
    by = "a solid box" if shape is not None else "a picture"
    verdict, code = Verdict.UNCERTAIN, _CODES.get(first.kind, "covered")
    if first.kind == _HIDDEN and first.repeated:
        code = "repeated"
        reason = (
            f"{what} under {by} are covered, but the same text can also be read "
            f"elsewhere on this page, so it may not be a secret"
        )
    elif first.kind == _HIDDEN and first.label:
        reason = (
            f"{what} under {by} are covered, but they were printed on an "
            f"earlier box of the same colour, so they may only be the label of that box"
        )
    elif first.kind == _HIDDEN:
        verdict = Verdict.FAKE_REDACTION
        if any(x.unseen for x in letters):
            reason = (
                f"{what} are in the file but change nothing on the page as it is drawn: "
                f"something covers them, or what lies behind them has the same colour. "
                f"Anyone can still copy them"
            )
        elif marked and not shapes:
            code = "redact_mark"
            reason = (
                f"{what} lie under a /Redact annotation that was never applied: the "
                f"region is marked for removal and the text is still in the file"
            )
        elif not used and (shape is not None or not _under_picture(first, page)):
            reason = (
                f"{what} have the same colour as what lies behind them or are drawn "
                f"invisibly, so they cannot be seen, but anyone can copy them"
            )
        else:
            invisible = sum(x.span.render_mode == 3 for x in letters)
            note = (
                f". {invisible} of them were printed invisibly and can be copied too"
                if invisible
                else ""
            )
            reason = (
                f"{what} under {by} are still in the file, and anyone can copy "
                f"them{note}"
            )
    elif first.kind == _PARTLY:
        reason = (
            f"{what} are only partly covered ({low:.0%}-{high:.0%} of each) and may or "
            f"may not be readable"
        )
    elif first.kind == _ORDER and page.page.fields:
        reason = (
            f"{what} belong to a comment on a filled form field. Some viewers show the "
            f"comment, others paint the field over it"
        )
    elif first.kind == _ORDER:
        reason = (
            f"{what} and the box over them have the same place in the drawing order, so "
            f"which of them is on top cannot be established"
        )
    elif first.kind == _BLEND:
        reason = f"{what} lie under a shape whose blending could not be worked out"
    elif first.kind == _VEILED:
        reason = (
            f"{what} lie under lines so close together that many programs show them as "
            f"one solid area"
        )
    elif first.kind == _ABSENT:
        reason = (
            f"{what} are in the file, but the page leaves no trace of them: they are cut "
            f"away or have no size. Anyone can copy them"
        )
    elif first.kind == _OUTSIDE:
        reason = (
            f"{what} lie outside the visible page. No viewer shows them, but anyone can "
            f"enlarge the page again or copy the text"
        )
    elif first.kind == _LAYER:
        reason = (
            f"{what} are on a layer that is switched off: viewers do not show them, "
            f"but anyone can switch it on or copy the text"
        )
    else:
        reason = (
            f"{what} lie under a picture. A scan with its recognised text below the "
            f"picture looks the same in the file, so the paint order does not prove that "
            f"the picture hides this text"
        )
    return Finding(
        page_number=page.page.page_number,
        verdict=verdict,
        reason=reason,
        shape=shape,
        covered=tuple(
            CoveredSpan(
                text=piece.text,
                bbox=union(x.char.bbox for x in piece.letters),
                coverage=min(x.share for x in piece.letters),
                paint_order=piece.letters[0].span.paint_order,
                render_mode=piece.letters[0].span.render_mode,
                glyphs=piece.glyphs,
            )
            for piece in group
        ),
        code=code,
        covers=tuple(covers),
    )


def _hidden_layers(content: PageContent) -> list[Finding]:
    """Text no viewer shows, because its layer is switched off. That can be on purpose
    and harmless, and anybody can switch it on, so nobody can say what it means."""
    pieces = []
    lines: dict[int, list[_Letter]] = defaultdict(list)
    for span in content.hidden_layers:
        for char in span.chars:
            letter = _letter(char, span)
            if letter is not None:
                letter.share = 1.0
                lines[char.line].append(letter)
    for line in lines.values():
        line.sort(key=lambda x: x.char.order)
        piece = _Piece(line, _LAYER, _read(line))
        if _says_something(piece):
            pieces.append(piece)
    return [_finding(pieces, _Page(content))] if pieces else []


def _outside(content: PageContent, known: list[Finding]) -> list[Finding]:
    """Text beside the visible page, as a cropped page has it, in one finding. MuPDF
    puts such letters in no line of their own, so they are told apart by baseline."""
    pixels = content.pixels
    if content.skimmed or pixels is None:
        return []
    width, height = pixels.size
    told = {n for f in known for c in f.covered for n in c.glyphs}
    lines: dict[tuple, list[_Letter]] = defaultdict(list)
    for span in content.spans:
        if not sticks_out(span.bbox, pixels.size):
            continue
        for char in span.chars:
            x0, y0, x1, y1 = char.bbox
            sides = x1 <= 0, y1 <= 0, x0 >= width, y0 >= height
            if not any(sides) or not told.isdisjoint(char.glyphs):
                continue
            letter = _letter(char, span)
            if letter is not None:
                letter.share = 1.0
                lines[char.line, sides, round(letter.base)].append(letter)
    pieces = []
    for line in lines.values():
        line.sort(key=lambda x: x.char.order)
        piece = _Piece(line, _OUTSIDE, _read(line))
        if _says_something(piece):
            pieces.append(piece)
    pieces.sort(key=lambda p: p.letters[0].char.order)
    return [_finding(pieces, _Page(content))] if pieces else []


def sticks_out(box: BBox, size: tuple[float, float]) -> bool:
    return box[0] < 0 or box[1] < 0 or box[2] > size[0] or box[3] > size[1]


def _hidden_notes(content: PageContent) -> list[Finding]:
    """Comments and fields that no viewer shows, if they say anything."""
    return [
        Finding(
            page_number=content.page_number,
            verdict=Verdict.UNCERTAIN,
            reason=(
                "a comment or form field is set to be hidden: viewers do not show it, "
                "but its text is in the file"
            ),
            covered=(CoveredSpan(text, box, 1.0, 0, 0),),
            code="not_shown",
        )
        for text, box in content.hidden_notes
        if any(sum(map(str.isalpha, word)) >= _MIN_REPEAT for word in text.split())
    ]


def _under_picture(piece: _Piece, page: _Page) -> bool:
    box = piece.letters[0].char.bbox
    return any(intersect(box, image.bbox) for image in page.images)


def may_hide(content: PageContent) -> bool:
    """False if no text on the page can be hidden, which saves reading its letters."""
    return bool(content.spans) and _Page(content).may_hide()


def _covered_text(content: PageContent) -> list[Finding]:
    page = _Page(content)
    if content.skimmed:
        return []
    gave_up = False
    try:
        page.classify()
        for _ in range(5):
            if not page.drop_disproved_covers():
                break
            page.classify()
        page.check_cut_lines()
        page.check_colours()
        page.find_labels()
        page.check_see_through()
        page.check_pictures()
        page.check_same_color()
        page.check_seen()
        page.clear_reprints()
    except _TooMuchWork:
        gave_up = True
    findings = []
    try:
        if gave_up:
            page.work = 0  # what was found so far is still worth reporting
        elif not any(x.state for x in page.letters):
            return []
        seen = Grid()
        for index, letter in enumerate(page.letters):
            if letter.seen:
                seen.add(index, letter.char.bbox)
        pieces = _join_pieces(_pieces(page.letters), seen, page.letters)
        for piece in pieces:
            piece.text = _read(piece.letters)
            piece.label = sum(x.label for x in piece.letters) > 0.8 * len(piece.letters)
        pieces = _without_copies([p for p in pieces if _says_something(p)])
        try:
            _find_repeats(pieces, page)
        except _TooMuchWork:
            gave_up = True
        pieces.sort(key=lambda p: min(x.char.order for x in p.letters))
        findings = [_finding(group, page) for group in _group(pieces)]
    finally:
        if content.pixels is not None:
            content.pixels.release()
    if gave_up:
        findings.append(
            _page_note(
                content, "limit", "page has too much overlapping content to check fully"
            )
        )
    return findings


def _page_note(page: PageContent, code: str, reason: str) -> Finding:
    return Finding(page.page_number, Verdict.UNCERTAIN, reason, code=code)


def detect_page(page: PageContent) -> list[Finding]:
    """Classify one page. Always returns at least one finding, leaks first."""
    if page.other is None:
        return _judge(page)
    found = _both_looks(page, _judge(page), _judge(page.other))
    found.sort(key=lambda f: f.verdict is not Verdict.FAKE_REDACTION)
    return found


def _both_looks(
    page: PageContent, first: list[Finding], other: list[Finding]
) -> list[Finding]:
    """One answer where viewers do not show the same layers. `first` goes by the plain
    settings of the file, as most viewers do, so what is hidden there is hidden. What
    only the other look hides, or what is not settled at all, nobody can say."""

    def hidden(findings: list[Finding]) -> set[int]:
        return {
            n
            for f in findings
            if f.verdict is Verdict.FAKE_REDACTION
            for c in f.covered
            for n in c.glyphs
        }

    in_both = hidden(first) & hidden(other)
    known = {
        n
        for f in first
        if f.code != "hidden_layer"
        for c in f.covered
        for n in c.glyphs
    }
    found = []
    for finding in first:
        leak = finding.verdict is Verdict.FAKE_REDACTION
        if finding.verdict is Verdict.CLEAN:
            continue
        if leak and page.disputed and not hidden([finding]) <= in_both:
            finding = _only_some_viewers(finding)
        found.append(finding)
    codes = {f.code for f in found}
    for finding in other:
        if finding.verdict is Verdict.CLEAN or (
            not finding.covered and finding.code in codes
        ):
            continue
        if finding.code != "hidden_layer" and finding.covered:
            new = tuple(
                c for c in finding.covered if not c.glyphs or not known >= {*c.glyphs}
            )
            if not new:
                continue
            finding = _only_some_viewers(replace(finding, covered=new))
        elif finding in found:
            continue
        found.append(finding)
    return found or first


def _only_some_viewers(finding: Finding) -> Finding:
    return replace(
        finding,
        verdict=Verdict.UNCERTAIN,
        code="order_unknown",
        reason=(
            "the file has layers that not every program shows. Some hide this text and "
            "others do not, but anyone can copy it"
        ),
    )


def _judge(page: PageContent) -> list[Finding]:
    findings = _covered_text(page) if page.spans else []
    findings += _outside(page, findings)
    findings += _hidden_layers(page)
    findings += _hidden_notes(page)
    findings.sort(key=lambda f: f.verdict is not Verdict.FAKE_REDACTION)
    if page.error:
        # Reported alongside real findings, never instead of them
        code = "limit" if page.error == TOO_MUCH else "unreadable"
        findings.append(
            _page_note(page, code, f"page could not be fully analysed: {page.error}")
        )
    elif not page.spans and page.images:
        # No text layer, and no OCR by design
        findings.append(
            _page_note(
                page,
                "no_text",
                "no extractable text on this page, but it contains images — likely a "
                "scan, which this tool cannot audit",
            )
        )
    if findings:
        return findings
    if not page.spans:
        reason = "page contains no extractable text, so nothing can be hidden in it"
    elif page.shapes:
        reason = "no opaque shape is painted over extractable text on this page"
    else:
        reason = "no redaction-shaped objects on this page"
    return [Finding(page.page_number, Verdict.CLEAN, reason)]


def detect_document(pages: list[PageContent]) -> list[Finding]:
    return [finding for page in pages for finding in detect_page(page)]


__all__ = [
    "COVERED",
    "TOUCHED",
    "coverage",
    "detect_document",
    "detect_page",
    "hides",
    "may_hide",
    "sticks_out",
]
