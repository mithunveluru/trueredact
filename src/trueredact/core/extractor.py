"""Turn one PyMuPDF page into the PyMuPDF-free `PageContent` the detector consumes.

This is the only module that knows how PyMuPDF reports things. Two pieces of
planned complexity are absent because the spike showed they are not needed
(docs/spike-notes.md):

* no rotation transform — both source APIs already report unrotated,
  CropBox-relative coordinates, identically across /Rotate 0/90/180/270;
* no XObject recursion — MuPDF flattens form XObjects, emitting their content in
  page space with correctly interleaved sequence numbers.

Paint order
-----------
Text, drawings and pictures share one counter. `get_bboxlog()` lists every paint
operation, and its index is the `seqno` that `get_texttrace()` and `get_drawings()`
report. That is MuPDF behaviour rather than a promise, so tests pin it and
`_images` checks it on every page before relying on it.

Extraction does not judge. Colours, blending and opacity are passed through, so
what counts as a cover stays a detector decision that can be tested without a PDF.

MuPDF diagnostics
-----------------
MuPDF recovers from a corrupted content stream without raising: it returns
whatever it salvaged and reports the problem out-of-band. Left unchecked, such a
page extracts as empty and is then reported CLEAN — "nothing here" when the truth
is "we could not read this". That is the single worst failure this tool can have.

MuPDF separates *errors* from *warnings* into two channels, and that distinction
is exactly the one we need:

* errors   — "syntax error in content stream": the page did not parse
* warnings — "FT_Get_Advance(...): invalid glyph index": cosmetic font noise
  that affects neither geometry nor text recovery

Measured over the 4,419-page survey corpus: the *error* channel fires on 1 page
(0.02%), the warning channel on 144 (3.26%). So the error channel alone is the
signal, and reading it needs no knowledge of MuPDF's wording — an earlier version
substring-matched the warning text, which would have silently stopped working if
MuPDF ever reworded a message, reinstating the CLEAN-on-corrupt bug.
"""

import threading
import unicodedata
from collections import Counter, defaultdict, deque
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import pairwise
from math import hypot, prod

import pymupdf
import pymupdf.mupdf as _mupdf

from .detector import is_light, may_hide, sticks_out
from .geometry import BBox, Grid, Point, Region, area, intersect, union
from .layers import all_layers, layers_of
from .models import (
    CUTS_ONLY,
    TOO_MUCH,
    Char,
    Color,
    ImageBox,
    PageContent,
    ShapeObject,
    TextSpan,
)
from .order import PaintOrder, colourless
from .pixels import PagePixels, View
from .workload import too_much

_MAX_UNICODE = 0x10FFFF

_MIN_STROKE = 1.5
"""pt. Thinner strokes are rules, underlines and box outlines. A pen that hides
words is several points wide; a scribble of 2 pt lines can still add up."""

_WORD_GAP = 0.15
"""Gap between words as a share of the type size. The space of common Indian fonts is
0.2 to 0.3 of it, and TeX narrows it by up to a third."""

_CURVE_STEPS = 8
_REPLACEMENT = "\ufffd"
_FULL_BLOCK = "\u2588"
_PAINTED_TYPES = ("fill-image", "fill-imgmask")

# Where the letter comes in a contextual or display form of an ordinary one
_FORMS = ((0xFB00, 0xFDFF), (0xFE70, 0xFEFE), (0x2E80, 0x2FDF))

_diagnostics_lock = threading.Lock()
"""Serializes the capture window below.

MuPDF's callbacks are process-global, so two threads extracting at once would mix
their diagnostics and attribute one page's parse failure to another. Holding this
lock across each page's extraction makes concurrent use *correct*, at the cost of
serializing extraction. That is the right trade for a single-threaded CLI: the lock
is uncontended here and costs nothing, and it removes a latent correctness trap for
anyone who later calls this from a thread pool.
"""

_captured_errors: list[str] = []


def _register_mupdf_error_callback() -> None:
    """Route MuPDF's error channel into `_captured_errors`.

    Deliberately fails loudly. If PyMuPDF ever drops this API, detecting an
    unparseable page becomes impossible, and continuing would mean silently
    reporting damaged pages as clean — the exact bug this machinery exists to
    prevent. A hard failure at import is the honest outcome. The dependency is
    version-pinned, so this can only fire if someone unpins it deliberately.
    """
    try:
        _mupdf.fz_set_error_callback(_captured_errors.append)
    except AttributeError as exc:  # pragma: no cover - requires an unpinned PyMuPDF
        raise RuntimeError(
            "this PyMuPDF build does not expose fz_set_error_callback, so pages "
            "that fail to parse cannot be distinguished from empty ones; refusing "
            "to run rather than risk reporting a damaged page as clean"
        ) from exc


_register_mupdf_error_callback()


@contextmanager
def _mupdf_errors() -> Iterator[list[str]]:
    """Collect MuPDF errors raised during the block, into the yielded list.

    The list is populated on exit, so read it after the `with` block, not inside.
    """
    collected: list[str] = []
    with _diagnostics_lock:
        _captured_errors.clear()
        try:
            yield collected
        finally:
            collected.extend(_captured_errors)
            _captured_errors.clear()


def _bbox(raw) -> BBox:
    """Normalize any rect-like to (x0, y0, x1, y1) with x0 <= x1 and y0 <= y1.

    PDF rectangles may be stored with either corner first; MuPDF passes that
    through, and an un-normalized box silently breaks intersection arithmetic.
    """
    x0, y0, x1, y1 = raw
    if x0 <= x1 and y0 <= y1:
        return (float(x0), float(y0), float(x1), float(y1))
    return (
        float(min(x0, x1)),
        float(min(y0, y1)),
        float(max(x0, x1)),
        float(max(y0, y1)),
    )


@lru_cache(maxsize=4096)
def _decode(code: int) -> str:
    """One character, safe to write anywhere. What the font cannot name becomes a
    visible placeholder, because the letter is still there for a reader to uncover."""
    if not 0 <= code <= _MAX_UNICODE or 0xD800 <= code <= 0xDFFF:
        return _REPLACEMENT
    char = chr(code)
    if any(low <= code <= high for low, high in _FORMS):
        return unicodedata.normalize("NFKC", char)
    if unicodedata.category(char) in ("Cc", "Cf"):
        return " " if char.isspace() else ""
    return char


_Known = tuple[str, BBox, int, int, bool]
"""Text, inked box, reading order, line and whether a space comes before."""


def _between(before: dict, char: dict, side: int) -> float:
    """The gap between two letters of a line, whichever way it runs."""
    a, b = before["bbox"], char["bbox"]
    return max(b[side] - a[side + 2], a[side] - b[side + 2])


def _on_a_grid(chars: list[dict], side: int, size: float) -> set[int]:
    """Made up spaces between letters that start one even step after each other."""
    steps: list[tuple[float, list[int]]] = []
    before = None
    spaces: list[int] = []
    for index, char in enumerate(chars):
        if char["c"].isspace():
            spaces.append(index)
            continue
        if before is not None and all(chars[i].get("synthetic") for i in spaces):
            step = abs(char["origin"][side] - before["origin"][side])
            steps.append((step, spaces))
        before, spaces = char, []
    if len(steps) < 4:
        return set()
    usual = sorted(step for step, _ in steps)[len(steps) // 2]
    even = sum(abs(step - usual) <= 0.03 * usual for step, _ in steps)
    if usual > size or even < 0.8 * len(steps):
        return set()
    return {i for step, places in steps if step <= 1.3 * usual for i in places}


def _false_spaces(chars: list[dict], direction, size: float) -> set[int]:
    """Places where MuPDF put a space between letters that are only set far apart.

    It adds one for every wide gap, so S E C R E T comes back as six words. Where at
    least three such gaps follow each other, the usual gap is letter spacing, and only
    a clearly wider one is a space. Letters may also start at even steps whatever their
    width, as on a form. Then only the narrow ones leave a wide gap, and only a step
    that skips a place is a space. Spaces that are really in the file always count.
    """
    if not any(char.get("synthetic") for char in chars):
        return set()
    side = 0 if abs(direction[0]) > 0.5 else 1
    false = _on_a_grid(chars, side, size)
    run: list[tuple[int, float]] = []

    def settle() -> None:
        if len(run) >= 3:
            usual = sorted(gap for _, gap in run)[len(run) // 4]
            if usual <= size:
                limit = 1.6 * usual + 0.1 * size
                false.update(index for index, gap in run if gap <= limit)
        run.clear()

    before = None
    spaces: list[int] = []
    for index, char in enumerate(chars):
        if char["c"].isspace():
            spaces.append(index)
            continue
        if before is not None:
            if not spaces:
                settle()
            elif all(chars[i].get("synthetic") for i in spaces):
                run += [(i, _between(before, char, side)) for i in spaces]
        before, spaces = char, []
    settle()
    return false


def _spaces(chars: list[dict], direction, size: float) -> tuple[set[int], set[int]]:
    """Spaces of a line that are none, and letters with a space missing before them.

    TeX moves the pen between words and writes no space. MuPDF fills those in for
    most scripts but not for Indian ones, whose letters otherwise touch each other.
    """
    missing: set[int] = set()
    if any(_is_indic(char["c"]) for char in chars):
        side = 0 if abs(direction[0]) > 0.5 else 1
        for index in range(1, len(chars)):
            before, char = chars[index - 1], chars[index]
            if not _is_indic(before["c"]) and not _is_indic(char["c"]):
                continue
            a = before["bbox"]
            if a[side] == a[side + 2] and unicodedata.category(before["c"]) != "Mn":
                continue  # a vowel sign whose real width the file does not tell
            if _between(before, char, side) > _WORD_GAP * size:
                missing.add(index)
    return _false_spaces(chars, direction, size), missing


def _is_indic(char: str) -> bool:
    return "\u0900" <= char <= "\u0dff"


class _ReadingOrder:
    """MuPDF's reading order, looked up by where each letter was painted.

    The paint list says when a letter was painted but gives a tall font box and no
    spaces. The text page gives the inked box, the spaces and the lines but not the
    paint order. Both use the same origin for the same letter.

    One glyph can stand for several letters. The text page then lists the others
    after it, at the origin of whatever comes next, sometimes with a made up width.
    So of all letters at one origin only the last can have a glyph of its own there.
    """

    FLAGS = pymupdf.TEXT_ACCURATE_BBOXES | pymupdf.TEXT_PRESERVE_WHITESPACE

    def __init__(self, page: pymupdf.Page, painted: Counter) -> None:
        self._found: dict[tuple[int, int], list[_Known]] = defaultdict(list)
        self._used: Counter = Counter()
        self.rest: set[tuple[int, int]] = set()
        """Origins of letters already counted as part of the one before."""
        self._painted = painted
        self.last_order = self.last_line = 0
        for block in page.get_text("rawdict", flags=self.FLAGS)["blocks"]:
            for line in block.get("lines", ()):
                self.last_line += 1
                chars = [char for span in line["spans"] for char in span["chars"]]
                size = max((span["size"] for span in line["spans"]), default=0.0)
                self._read_line(chars, _spaces(chars, line["dir"], size))

    def _read_line(self, chars: list[dict], found: tuple[set[int], set[int]]) -> None:
        ignored, missing = found
        space = False
        owner = rest = None
        keys = [self.key(char["origin"]) for char in chars]
        for index, (char, key) in enumerate(zip(chars, keys, strict=True)):
            self.last_order += 1
            raw, box = char["c"], char["bbox"]
            if raw.isspace():
                space = space or index not in ignored
                continue
            space = space or index in missing
            text = _decode(ord(raw)) if len(raw) == 1 else raw
            thin = box[0] == box[2] and box[1] != box[3]
            if _right_to_left(text):
                if thin:
                    continue
            elif owner is not None:
                follower = chars[index + 1]["c"] if index + 1 < len(keys) else " "
                shared = not follower.isspace() and keys[index + 1] == key
                # The same letter twice at one spot is one that was painted twice
                shared = shared and not (follower == raw and self._painted[key] > 1)
                if thin or key not in self._painted or shared:
                    known = self._found[owner][-1]
                    self._found[owner][-1] = (known[0] + text, *known[1:])
                    self.rest.add(key)
                    rest = text, key
                    continue
                if rest == (text, key) and unicodedata.category(raw[0])[0] == "M":
                    text = ""  # a vowel sign listed with its cluster and again alone
            owner, rest = key, None
            self._found[key].append((text, box, self.last_order, self.last_line, space))
            space = False

    @staticmethod
    def key(origin) -> tuple[int, int]:
        return round(origin[0] * 50), round(origin[1] * 50)

    def at(self, origin, text: str) -> _Known | None:
        """The entry for a letter just met in the paint list.

        Slides paint a new number over the old one at exactly the same spot, so
        entries are handed out in the order they were painted, checked by letter.
        """
        x, y = self.key(origin)
        for key in ((x, y), (x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            entries = self._found.get(key)
            if not entries:
                continue
            first = min(self._used[key], len(entries) - 1)
            for index in (*range(first, min(first + 8, len(entries))), 0):
                if entries[index][0][:1] == text[:1]:
                    self._used[key] = index + 1
                    return entries[index]
            if len(entries) == 1 or text[:1] == _REPLACEMENT or _right_to_left(text):
                self._used[key] = first + 1
                return entries[first]
        return None


@lru_cache(maxsize=4096)
def _right_to_left(text: str) -> bool:
    return any(unicodedata.bidirectional(char) in ("R", "AL") for char in text)


def _glyphs(chars) -> list[tuple[str, tuple]]:
    """Paint-list characters joined into glyphs. Entries without a glyph id are the
    remaining letters of the ligature painted just before them."""
    glyphs: list[tuple[str, tuple]] = []
    for char in chars:
        if char[1] == -1 and glyphs:
            glyphs[-1] = (glyphs[-1][0] + _decode(char[0]), glyphs[-1][1])
        else:
            glyphs.append((_decode(char[0]), char))
    return glyphs


def _letters_that_only_cut(page: pymupdf.Page) -> list[dict]:
    """Letters that paint nothing and only cut a shape out of what is painted next (text
    mode 7). `get_texttrace()` leaves them out, but every program can copy them."""
    everywhere = _mupdf.FzRect(-1e6, -1e6, 1e6, 1e6)
    text = _mupdf.FzStextPage(everywhere)
    options = _mupdf.FzStextOptions()
    options.flags = _ReadingOrder.FLAGS
    device = _mupdf.fz_new_stext_device(text, options)
    for kind in ("fill_text", "stroke_text", "ignore_text"):
        setattr(device.m_internal, kind, None)
    turn = _mupdf.FzMatrix(*page.derotation_matrix)
    # Not from a display list, because that leaves these letters out as well
    _mupdf.fz_run_page(pymupdf._as_fz_page(page), device, turn, _mupdf.FzCookie())
    _mupdf.fz_close_device(device)
    return [
        {
            "seqno": -1,
            "type": CUTS_ONLY,
            "size": span["size"],
            "dir": line["dir"],
            "color": None,
            "opacity": 1.0,
            "bbox": span["bbox"],
            "chars": [(ord(c["c"]), 0, c["origin"], c["bbox"]) for c in span["chars"]],
        }
        for block in pymupdf.TextPage(text).extractRAWDICT()["blocks"]
        for line in block.get("lines", ())
        for span in line["spans"]
    ]


def text_trace(page: pymupdf.Page) -> list[dict]:
    """All text of a page in paint order. Letters without a place in that order, and
    without paint of their own, come last."""
    trace = page.get_texttrace()
    cutting = _letters_that_only_cut(page)
    if cutting:
        # Text can be painted and cut at once, and then it is in both lists
        known = {_ReadingOrder.key(c[2]) for span in trace for c in span["chars"]}
        for span in cutting:
            span["chars"] = [
                c for c in span["chars"] if _ReadingOrder.key(c[2]) not in known
            ]
        trace += [span for span in cutting if span["chars"]]
    return trace


@dataclass(frozen=True, slots=True)
class Glyph:
    """One painted glyph. Its place in the list is its number in `Char.glyphs`."""

    text: str
    origin: Point
    box: BBox
    size: float
    look: tuple
    """Render mode, colour and opacity."""


def painted_glyphs(page: pymupdf.Page) -> list[Glyph]:
    """Every glyph of the page in paint order, spaces and hidden ones included."""
    return [
        Glyph(
            text,
            _point(raw[2]),
            _bbox(raw[3]),
            float(span["size"]),
            (span["type"], span.get("color"), span.get("opacity")),
        )
        for span in text_trace(page)
        for text, raw in _glyphs(span["chars"])
    ]


_LOW_LETTERS = frozenset("acemnorsuvwxz")
_TAILS = frozenset("gjpqy,;()[]{}Q")


@lru_cache(maxsize=4096)
def _heights(text: str) -> tuple[float, float]:
    letters = set(text)
    return -0.20 if letters & _TAILS else 0.0, 0.46 if letters <= _LOW_LETTERS else 0.70


def _estimated_ink(
    text: str, origin, start: float, end: float, size: float, direction
) -> list:
    """Corners of roughly where a letter has ink, for text MuPDF gives no exact box
    for. Heights are those of common book and office fonts, in parts of the size."""
    low, top = _heights(text)
    dx, dy = direction
    ox, oy = origin
    return [
        (ox + dx * along + dy * up * size, oy + dy * along - dx * up * size)
        for along, up in ((start, low), (end, low), (end, top), (start, top))
    ]


def _exact(ink, font_box: BBox, text: str, direction) -> bool:
    """Did MuPDF measure this letter? For some fonts it repeats the tall font box."""
    if ink[0] == ink[2] or ink[1] == ink[3]:
        return False
    across = 1 if abs(direction[0]) > 0.5 else 0
    tall = font_box[across + 2] - font_box[across]
    return ord(text[0]) >= 0x2E80 or ink[across + 2] - ink[across] < 0.97 * tall


def _chars(
    glyphs, reading: _ReadingOrder, size: float, direction, fallback_line: int, first
) -> list[Char]:
    """The letters of one run. `first` is the number of its first glyph on the page."""
    made: list[Char] = []
    loose: tuple[int, ...] = ()
    """Glyphs that are part of a neighbour, like the vowel sign of a cluster."""

    def attach(number: int) -> None:
        nonlocal loose
        if made and not space:
            made[-1] = replace(made[-1], glyphs=(*made[-1].glyphs, number))
        else:
            loose += (number,)

    straight = min(abs(direction[0]), abs(direction[1])) < 0.02
    space = False
    for index, (text, raw) in enumerate(glyphs):
        if not text.strip():
            if not text:
                attach(first + index)
            space = space or bool(text)
            continue
        origin = (float(raw[2][0]), float(raw[2][1]))
        known = reading.at(origin, text)
        box = _bbox(raw[3])
        order, line, space_before = reading.last_order + index + 1, fallback_line, space
        if known is not None:
            if _REPLACEMENT in text or not _right_to_left(text):
                # Knows the letters behind ligatures and clusters. Not used for right
                # to left letters, where it reverses those inside a ligature
                text = known[0]
            if not text:
                attach(first + index)
                continue
            order, line, space_before = known[2], known[3], known[4] or space
        elif reading.key(origin) in reading.rest:
            attach(first + index)
            continue
        space = False
        corners = None
        if not straight:
            after = glyphs[index + 1][1][2] if index + 1 < len(glyphs) else None
            wide = (
                hypot(after[0] - origin[0], after[1] - origin[1])
                if after
                else 0.5 * size
            )
            points = _estimated_ink(
                text, origin, 0.0, min(wide, 1.2 * size), size, direction
            )
            corners = tuple(points)
            box = union((x, y, x, y) for x, y in points)
        elif known is not None and _exact(known[1], box, text, direction):
            box = _bbox(known[1])
        elif area(box) > 0:
            down, up = (size * height for height in _heights(text))
            if abs(direction[0]) > 0.5:
                turn = direction[0]
                box = _bbox(
                    (box[0], origin[1] - turn * up, box[2], origin[1] - turn * down)
                )
            else:
                turn = direction[1]
                box = _bbox(
                    (origin[0] + turn * down, box[1], origin[0] + turn * up, box[3])
                )
        numbers = (*loose, first + index)
        loose = ()
        made.append(
            Char(text, box, origin, space_before, order, line, corners, numbers)
        )
    return made


def _span(raw: dict, text: str, chars: tuple[Char, ...] = ()) -> TextSpan:
    opacity = raw.get("opacity")
    return TextSpan(
        bbox=_bbox(raw["bbox"]),
        text=text,
        paint_order=raw["seqno"],
        render_mode=raw["type"],
        opacity=1.0 if opacity is None else float(opacity),
        chars=chars,
        size=float(raw["size"]),
        direction=(float(raw["dir"][0]), float(raw["dir"][1])),
        color=_rgb(raw.get("color")),
    )


def _spans(trace: list[dict]) -> Iterator[TextSpan]:
    """The runs of text alone, enough to see that nothing can hide them."""
    for raw in trace:
        size, box = float(raw["size"]), raw["bbox"]
        side = 1 if abs(raw["dir"][0]) >= abs(raw["dir"][1]) else 0
        lines = [raw["chars"]]
        if box[side + 2] - box[side] > 1.6 * size:
            # A paragraph in one run. Its box would reach over all that stands beside
            # its short lines
            lines = []
            level = None
            for char in raw["chars"]:
                if level is None or abs(char[2][side] - level) > 0.3 * size:
                    lines.append([])
                level = char[2][side]
                lines[-1].append(char)
        color = _rgb(raw.get("color"))
        for chars in lines:
            glyphs = _glyphs(chars)
            text = "".join(text for text, _ in glyphs)
            if not text.strip():
                continue
            part = union(map(_bbox, (c[3] for c in chars))) if lines[1:] else box
            light = color is not None and is_light(color)
            rough = _rough_letters(raw, glyphs) if light else ()
            yield _span(raw | {"bbox": part}, text, tuple(rough))


def _rough_letters(raw: dict, glyphs) -> Iterator[Char]:
    """Letters about where they are, good enough to see whether something shows there."""
    size, direction = float(raw["size"]), raw["dir"]
    for text, char in glyphs:
        if text.strip():
            x0, y0, x1, y1 = _bbox(char[3])
            wide = x1 - x0 if abs(direction[0]) >= abs(direction[1]) else y1 - y0
            ink = _estimated_ink(text, char[2], 0.0, wide, size, direction)
            yield Char(text, union((x, y, x, y) for x, y in ink), _point(char[2]))


def read_letters(page: pymupdf.Page, trace: list[dict]) -> Iterator[TextSpan]:
    """The runs of text with every letter in its place, which takes most of the time
    a page needs. `trace` is the page's `text_trace()`."""
    painted = Counter(
        _ReadingOrder.key(char[2])
        for span in trace
        for char in span["chars"]
        if char[1] != -1
    )
    reading = _ReadingOrder(page, painted)
    counted = 0
    for number, raw in enumerate(trace, 1):
        glyphs = _glyphs(raw["chars"])
        first = counted
        counted += len(glyphs)
        size = float(raw["size"])
        direction = (float(raw["dir"][0]), float(raw["dir"][1]))
        chars = tuple(
            _chars(glyphs, reading, size, direction, reading.last_line + number, first)
        )
        if not chars:
            continue  # whitespace-only runs carry no recoverable secret
        yield _span(raw, "".join(text for text, _ in glyphs), chars)


def _rgb(raw) -> Color | None:
    """Any colour PyMuPDF reports, as RGB."""
    if raw is None:
        return None
    values = [float(v) for v in raw] if isinstance(raw, (tuple, list)) else [float(raw)]
    if len(values) == 1:
        return (values[0], values[0], values[0])
    if len(values) == 3:
        return (values[0], values[1], values[2])
    if len(values) == 4:
        c, m, y, k = values
        return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return None


def _point(raw) -> Point:
    return float(raw[0]), float(raw[1])


def _polygons(items) -> list[list[Point]]:
    """The subpaths of a drawing, curves flattened into short straight steps."""
    polygons: list[list[Point]] = []
    for item in items:
        kind = item[0]
        if kind == "re":
            x0, y0, x1, y1 = _bbox(item[1])
            corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            # The third value says which way round it was drawn, which decides
            # whether a rectangle inside another one is a hole
            polygons.append(corners if item[2] > 0 else corners[::-1])
            continue
        if kind == "qu":
            left, right, low_left, low_right = map(_point, item[1])
            polygons.append([left, right, low_right, low_left])
            continue
        points = [_point(p) for p in item[1:]]
        if not polygons or polygons[-1][-1] != points[0] or items[0] is item:
            polygons.append([points[0]])
        if kind == "l":
            polygons[-1].append(points[1])
        else:
            a, b, c, d = points
            for step in range(1, _CURVE_STEPS):
                t = step / _CURVE_STEPS
                u = 1 - t
                w = (u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t)
                polygons[-1].append(
                    (
                        w[0] * a[0] + w[1] * b[0] + w[2] * c[0] + w[3] * d[0],
                        w[0] * a[1] + w[1] * b[1] + w[2] * c[1] + w[3] * d[1],
                    )
                )
            polygons[-1].append(d)
    return polygons


def _as_box(polygon: list[Point]) -> BBox | None:
    """The polygon as a box, if it is exactly an upright rectangle."""
    points = [p for i, p in enumerate(polygon) if p != polygon[i - 1]]
    if len(points) != 4:
        return None
    x0, y0, x1, y1 = union((x, y, x, y) for x, y in points)
    corners = {(x0, y0), (x1, y0), (x1, y1), (x0, y1)}
    upright = all(
        points[i][0] == points[i - 1][0] or points[i][1] == points[i - 1][1]
        for i in range(4)
    )
    return (x0, y0, x1, y1) if upright and set(points) == corners else None


def _stroke_polygons(items, width: float, cap: int) -> list[list[Point]]:
    """A thick line as the area its ink fills: one rectangle for each straight step."""
    half = width / 2
    polygons = []
    for line in _polygons(items):
        closed = any(item[0] in ("re", "qu") for item in items)
        points = [*line, line[0]] if closed else line
        last = len(points) - 2
        for index, (a, b) in enumerate(pairwise(points)):
            length = hypot(b[0] - a[0], b[1] - a[1])
            if length == 0 and cap == 0:
                continue
            dx, dy = (
                ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
                if length
                else (1.0, 0.0)
            )
            # Joints and round or square ends reach past the end point
            end = half * (0.8 if cap == 1 else 1.0 if cap == 2 else 0.0)
            before = half * 0.8 if index or closed else end
            after = half * 0.8 if index < last or closed else end
            ax, ay = a[0] - dx * before, a[1] - dy * before
            bx, by = b[0] + dx * after, b[1] + dy * after
            nx, ny = -dy * half, dx * half
            polygons.append(
                [
                    (ax + nx, ay + ny),
                    (ax - nx, ay - ny),
                    (bx - nx, by - ny),
                    (bx + nx, by + ny),
                ]
            )
    return polygons


class _Layers:
    """The clips and transparency groups open around the current drawing."""

    def __init__(self) -> None:
        self._open: list[tuple[int, BBox | None, Region | None, float, str]] = []

    def enter(self, path) -> None:
        level = path["level"]
        self.leave(level)
        if path["type"] == "group":
            blend = path.get("blendmode") or "Normal"
            self._open.append(
                (level, None, None, float(path.get("opacity") or 0.0), blend)
            )
            return
        raw = path.get("scissor") or path.get("rect")
        # An inverted rectangle is how MuPDF says that nothing is left inside
        empty = raw is None or raw[0] >= raw[2] or raw[1] >= raw[3]
        box: BBox = (0.0, 0.0, 0.0, 0.0) if empty else _bbox(raw)
        region = None
        polygons = [p for p in _polygons(path.get("items") or ()) if len(p) > 2]
        if polygons and not empty:
            only = _as_box(polygons[0]) if len(polygons) == 1 else None
            if only is None:
                region = Region(polygons, bool(path.get("even_odd")))
            else:
                box = intersect(box, only) or (0.0, 0.0, 0.0, 0.0)
        self._open.append((level, box, region, 1.0, "Normal"))

    def leave(self, level: int) -> None:
        while self._open and self._open[-1][0] >= level:
            self._open.pop()

    def clip(self, box: BBox) -> BBox | None:
        clipped: BBox | None = box
        for _, limit, _, _, _ in self._open:
            if limit is not None and clipped is not None:
                clipped = intersect(clipped, limit)
        return clipped

    @property
    def regions(self) -> tuple[Region, ...]:
        return tuple(region for _, _, region, _, _ in self._open if region is not None)

    @property
    def opacity(self) -> float:
        return prod(opacity for _, _, _, opacity, _ in self._open)

    @property
    def blend(self) -> str:
        return next((b for *_, b in reversed(self._open) if b != "Normal"), "Normal")


_PATHS = ("fill-path", "stroke-path")


def _is_empty_path(operation) -> bool:
    """A path without any line, such as `0 0 m f`. Its box has no inside."""
    return operation[0] in _PATHS and operation[1][0] > operation[1][2]


def _shapes(page: pymupdf.Page, operations, place: PaintOrder):
    """Yield every filled path and thick stroke, reduced to the area it paints.

    `extended=True` additionally reports clips and transparency groups. Without the
    clips a fill looks like it covers its full rectangle even when only a sliver of
    it is painted elsewhere on the page. Without the groups a see-through highlight
    looks like a solid box.

    The list of drawings leaves out empty paths and does not count them either, so its
    numbers are looked up among the operations without them.
    """
    layers = _Layers()
    counted = [i for i, one in enumerate(operations) if not _is_empty_path(one)]
    # The C version: get_drawings turns every point into an object first, which takes
    # longer than all the rest on a page with a map
    for path in page.get_cdrawings(extended=True):
        if path["type"] in ("clip", "group"):
            layers.enter(path)
            continue
        layers.leave(path.get("level", 0))
        items = path.get("items") or []
        number = counted[path["seqno"]]
        fill, stroke = _rgb(path.get("fill")), _rgb(path.get("color"))
        if fill is not None:
            polygons = [p for p in _polygons(items) if len(p) > 2]
            even_odd = bool(path.get("even_odd"))
            yield from _painted(
                polygons,
                even_odd,
                fill,
                path.get("fill_opacity"),
                place[number],
                layers,
            )
        width = float(path.get("width") or 0.0)
        solid = (path.get("dashes") or "").startswith("[]")
        if stroke is not None and solid and width >= _MIN_STROKE:
            cap = int((path.get("lineCap") or (0,))[0])
            if fill is not None:
                # The same path filled and then stroked, with other things in between
                number += 1
                while operations[number][0] != "stroke-path":
                    number += 1
            yield from _painted(
                _stroke_polygons(items, width, cap),
                False,
                stroke,
                path.get("stroke_opacity"),
                place[number],
                layers,
            )


def drawings(page: pymupdf.Page) -> Iterator[tuple[int, dict]]:
    """Every path on the page with its place in the paint order, thin lines as well."""
    operations = page.get_bboxlog()
    place = PaintOrder(page, len(operations))
    counted = [i for i, one in enumerate(operations) if not _is_empty_path(one)]
    for path in page.get_cdrawings():
        yield place[counted[path["seqno"]]], path


def _painted(
    polygons, even_odd: bool, color: Color, alpha, order: int, layers: _Layers
):
    if not polygons:
        return
    opacity = (1.0 if alpha is None else float(alpha)) * layers.opacity
    boxes = [_as_box(polygon) for polygon in polygons]
    separate = len(boxes) == 1 or (not even_odd and _same_way_round(polygons))
    pieces: list[tuple[BBox, Region | None]]
    if separate and all(boxes):
        # Every rectangle is solid on its own, so each can be looked up by itself
        pieces = [(box, None) for box in boxes if box is not None]
    else:
        whole = Region(polygons, even_odd)
        pieces = [(whole.bbox, whole)]
    for box, region in pieces:
        painted = layers.clip(box)
        if painted is not None:
            yield ShapeObject(
                bbox=painted,
                fill_color=color,
                alpha=opacity,
                paint_order=order,
                region=region,
                clips=layers.regions,
                blend=layers.blend,
            )


def _same_way_round(polygons) -> bool:
    turns = set()
    for polygon in polygons:
        turned = sum(
            a[0] * b[1] - b[0] * a[1]
            for a, b in zip(polygon, [*polygon[1:], polygon[0]], strict=True)
        )
        turns.add(turned > 0)
    return len(turns) == 1


def _has_block_letters(span: TextSpan) -> bool:
    return _FULL_BLOCK in span.text and span.render_mode == 0


def _block_letters(spans):
    """Text redacted by typing full blocks over it: the letter itself is the cover."""
    for span in spans:
        if _has_block_letters(span):
            for char in span.chars:
                if char.text == _FULL_BLOCK and char.corners is None:
                    yield ShapeObject(
                        char.bbox, span.color, span.opacity, span.paint_order
                    )


def _images(page: pymupdf.Page, operations, place: PaintOrder) -> list[ImageBox]:
    """Pictures and gradients, matched to their place in the list of operations.

    MuPDF's list of pictures has both, in paint order, with the area they really
    fill. The list of operations has the order, but no usable area for a gradient.
    Only if both agree on the count is the order relied on.
    """
    kinds = (*_PAINTED_TYPES, "fill-shade")
    orders = [i for i, (kind, *_) in enumerate(operations) if kind in kinds]
    if not orders:
        return []  # get_image_info would read the whole page again to say the same
    known = [_bbox(info["bbox"]) for info in page.get_image_info()]
    if len(orders) == len(known):
        return [
            ImageBox(box, place[order], gradient=operations[order][0] == "fill-shade")
            for box, order in zip(known, orders, strict=True)
        ]
    pictures = [i for i in orders if operations[i][0] in _PAINTED_TYPES]
    whole = (0.0, 0.0, page.cropbox.width, page.cropbox.height)
    return [ImageBox(_bbox(operations[i][1]), place[i]) for i in pictures] + [
        ImageBox(whole, place[i], gradient=True)
        for i in orders
        if operations[i][0] == "fill-shade"
    ]


def _hidden_layers(page: pymupdf.Page, trace: list[dict]):
    """The text that only appears once every layer is switched on."""
    with all_layers(page.parent) as changed:
        if not changed:
            return
        everything = list(read_letters(page, text_trace(page)))
    shown = read_letters(page, trace)
    known = Counter(_same_char(char) for span in shown for char in span.chars)
    for span in everything:
        hidden = []
        for char in span.chars:
            if known[_same_char(char)] > 0:
                known[_same_char(char)] -= 1
            else:
                hidden.append(char)
        if hidden:
            yield replace(span, chars=tuple(hidden))


def _same_char(char: Char) -> tuple:
    return char.text, *_ReadingOrder.key(char.origin)


def page_images(page: pymupdf.Page) -> list[ImageBox]:
    if too_much(page):
        return []
    operations = page.get_bboxlog()
    return _images(page, operations, PaintOrder(page, len(operations)))


_NOT_SHOWN = pymupdf.PDF_ANNOT_IS_HIDDEN | pymupdf.PDF_ANNOT_IS_NO_VIEW


def _hidden_notes(page: pymupdf.Page) -> Iterator[tuple[str, BBox]]:
    """What comments and form fields say that are set to be hidden. No viewer shows
    them, and every program that lists comments or fields does. MuPDF leaves some of
    them out of its own list, so they are read from the file."""
    listed = _mupdf.pdf_dict_gets(pymupdf._as_pdf_page(page).obj(), "Annots")
    for i in range(_mupdf.pdf_array_len(listed)):
        note = _mupdf.pdf_array_get(listed, i)

        def value(key: str, note=note):
            return _mupdf.pdf_dict_get_inheritable(note, _mupdf.pdf_new_name(key))

        kind = _mupdf.pdf_to_name(value("Subtype"))
        if not _mupdf.pdf_to_int(value("F")) & _NOT_SHOWN or kind == "Popup":
            continue
        if kind == "Widget" and _mupdf.pdf_to_name(value("FT")) not in ("Tx", "Ch"):
            continue
        text = _mupdf.pdf_to_text_string(value("V" if kind == "Widget" else "Contents"))
        rect = _mupdf.pdf_to_rect(value("Rect"))
        box = pymupdf.Rect(rect.x0, rect.y0, rect.x1, rect.y1)
        yield text, _bbox(box * page.transformation_matrix)


def _may_miss_something(content: PageContent, trace: list[dict]) -> bool:
    """Is there a letter that does not show on the drawn page? Asked where the rules
    see no reason to read the letters one by one, so it only has rough ones."""
    pixels = content.pixels
    if not isinstance(pixels, PagePixels):
        return False
    sight = pixels.sight
    size = (0.0, 0.0, *pixels.size)
    texts = {raw["seqno"] for raw in trace}
    drawings: Grid | None = None
    places: set[tuple] = set()
    lines = Grid()
    boxes_so_far: list[BBox] = []
    for raw in trace:
        if raw["type"] == CUTS_ONLY:
            return True
        if sticks_out(_bbox(raw["bbox"]), pixels.size) and any(
            _is_letter(code)
            and (box[2] <= 0 or box[3] <= 0 or box[0] >= size[2] or box[1] >= size[3])
            for code, _, _, box in raw["chars"]
        ):
            return True
        if raw["type"] == 3 or (raw.get("opacity") or 0.0) <= 0.05:
            continue
        box = _bbox(raw["bbox"])
        here = {(c[0], round(c[2][0]), round(c[2][1])) for c in raw["chars"]}
        if not places.isdisjoint(here) and any(
            _is_letter(code) for code, *_ in here & places
        ):
            return True  # painted twice at one place, perhaps with other words
        places |= here
        parts = _lines_of(raw, box)
        for part in parts:
            for cell in lines.lists(part):
                for index in cell:
                    shared = intersect(part, boxes_so_far[index])
                    if shared and _lies_on(shared, part, boxes_so_far[index]):
                        return True
            lines.add(len(boxes_so_far), part)
            boxes_so_far.append(part)
        if intersect(box, size) is None:
            continue
        if drawings is None:
            drawings = Grid()
            for order, painted in enumerate(content.painted):
                if order not in texts:
                    drawings.add(order, painted)
        if any(
            cell[-1] > raw["seqno"] and _any_meets(box, content.painted, cell, raw)
            for cell in drawings.lists(box)
            if cell
        ) and any(sight.has_faint(part, float(raw["size"]) or 1.0) for part in parts):
            return True
        if not any(sight.is_odd(part, float(raw["size"])) for part in parts):
            continue
        boxes = [
            char.bbox
            for char in _rough_letters(raw, _glyphs(raw["chars"]))
            if char.text[0].isalnum() and intersect(char.bbox, size)
        ]
        if sight.suspects(boxes) or any(not sight.has_ink(b) for b in boxes):
            return True
    return False


def _lines_of(raw: dict, box: BBox) -> list[BBox]:
    """One run can go on over several lines."""
    if box[3] - box[1] <= 1.6 * raw["size"] or abs(raw["dir"][0]) < 0.99:
        return [box] if any(_is_letter(c[0]) for c in raw["chars"]) else []
    rows: dict[int, list[BBox]] = {}
    for code, _, origin, place in raw["chars"]:
        if _is_letter(code):
            rows.setdefault(round(origin[1]), []).append(place)
    return [union(row) for row in rows.values()]


def _any_meets(box: BBox, painted: tuple[BBox, ...], cell, raw: dict) -> bool:
    """Was one of these drawn over the text after it? A crowded spot counts without
    asking, because one close look too many does no harm."""
    if len(cell) > 100:
        return True
    return any(o > raw["seqno"] and intersect(box, painted[o]) for o in cell)


def _lies_on(shared: BBox, *boxes: BBox) -> bool:
    """Is one line of text written across the other, and not just close to it?"""
    low = min(min(b[2] - b[0], b[3] - b[1]) for b in boxes)
    return min(shared[2] - shared[0], shared[3] - shared[1]) > 0.6 * low


@lru_cache(maxsize=4096)
def _is_letter(code: int) -> bool:
    return 0 < code <= _MAX_UNICODE and chr(code).isalnum()


def _redactions(page: pymupdf.Page):
    """Bboxes of `/Redact` annotations still on the page.

    A `/Redact` annotation is a *mark*, not a removal. Acrobat's "Mark for
    Redaction" adds one and the text underneath stays in the file until "Apply
    Redactions" runs — which deletes the text *and* the annotation. So one still
    sitting here is direct evidence the removal never happened.

    It needs its own extraction path because a `/Redact` annotation paints nothing:
    measured, `get_drawings()` reports an empty list for a page carrying one, so
    the shape pipeline cannot see it at any threshold. `/Square` annotations need
    no such handling — MuPDF flattens their appearance stream into `get_drawings()`
    with a correct `seqno`, so they already arrive as ordinary shapes (pinned by a
    test, since that is MuPDF behaviour rather than a guarantee we control).
    """
    for annot in page.annots(types=[pymupdf.PDF_ANNOT_REDACT]):
        yield from mark_areas(annot)


def mark_areas(annot: pymupdf.Annot) -> list[BBox]:
    """What one mark covers. Over several lines it lists each line's own area."""
    corners = annot.vertices or []
    lines = [corners[i : i + 4] for i in range(0, len(corners) - 3, 4)]
    if lines:
        return [union((x, y, x, y) for x, y in map(_point, line)) for line in lines]
    return [_bbox(annot.rect)]


def extract_page(page: pymupdf.Page, page_number: int) -> PageContent:
    """Extract one page. A malformed page yields a PageContent carrying `error`.

    Faults are contained per page rather than raised: one unreadable page must not
    abort the scan of the rest of the document, but it must also not silently look
    like an empty (and therefore clean) page. The catch is broad on purpose —
    MuPDF surfaces malformed-stream failures as several unrelated exception types.

    Where viewers can show different layers, `other` has the page with those that fewer
    of them show.
    """
    try:
        layers = layers_of(page.parent)
        content = _extract(page, page_number, nullcontext)
        if not layers.differ or content.error == TOO_MUCH:
            return content
        shown = page.get_bboxlog()
        trace = text_trace(page)
        with layers.by_notes():
            if page.get_bboxlog() == shown:
                return content
            other = _extract(page, page_number, layers.by_notes)
            numbers = _numbers_in(trace, text_trace(page))
        return replace(
            content, other=_renumbered(other, numbers), disputed=layers.disputed
        )
    except Exception as exc:  # noqa: BLE001 - deliberate: see docstring
        return PageContent(page_number, error=f"{type(exc).__name__}: {exc}")


def _numbers_in(trace: list[dict], other: list[dict]) -> dict[int, int]:
    """For the number of each glyph in the `other` list its number in the first one, if
    it is there as well."""
    known: dict[tuple, deque[int]] = defaultdict(deque)

    def each(spans: list[dict]) -> Iterator[tuple[int, tuple]]:
        glyphs = (glyph for span in spans for glyph in _glyphs(span["chars"]))
        for number, (text, raw) in enumerate(glyphs):
            yield number, (text, *_ReadingOrder.key(raw[2]))

    for number, key in each(trace):
        known[key].append(number)
    return {number: known[key].popleft() for number, key in each(other) if known[key]}


def _renumbered(content: PageContent, numbers: dict[int, int]) -> PageContent:
    """The same page with the glyph numbers of the first look. Letters that were not
    there are left out: that look has them as text on a hidden layer."""
    if content.skimmed:
        return content
    spans = []
    for span in content.spans:
        chars = tuple(
            replace(char, glyphs=glyphs)
            for char in span.chars
            if (glyphs := tuple(numbers[n] for n in char.glyphs if n in numbers))
        )
        if chars:
            spans.append(replace(span, chars=chars))
    return replace(content, spans=tuple(spans))


def _extract(page: pymupdf.Page, page_number: int, view: View) -> PageContent:
    """The page with the layers that show now. `view` shows them again, for when a
    question about the drawn page comes later."""
    try:
        with _diagnostics_lock:
            heavy = too_much(page)
        if heavy:
            return PageContent(page_number=page_number, error=TOO_MUCH)
        with _mupdf_errors() as errors:
            pixels = PagePixels(page.parent, page_number, _diagnostics_lock, view)
            operations = page.get_bboxlog()
            place = PaintOrder(page, len(operations))
            trace = text_trace(page)
            for raw in trace:
                raw["seqno"] = place[raw["seqno"]]
            spans = tuple(
                s for s in _spans(trace) if s.paint_order not in place.made_up
            )
            images = _images(page, operations, place)
            painted: list[BBox] = [(0.0, 0.0, 0.0, 0.0)] * len(operations)
            for number, operation in enumerate(operations):
                if not _is_empty_path(operation):
                    painted[place[number]] = operation[1]
            for image in images:
                if image.paint_order is not None:
                    painted[image.paint_order] = image.bbox
            content = PageContent(
                page_number=page_number,
                spans=spans,
                shapes=tuple(_shapes(page, operations, place)),
                images=tuple(images),
                redactions=tuple(_redactions(page)),
                painted=tuple(painted),
                fields=place.fields,
                colourless=colourless(page, place),
                hidden_layers=tuple(_hidden_layers(page, trace)),
                hidden_notes=tuple(_hidden_notes(page)),
                pixels=pixels,
                skimmed=True,
            )
        if (
            any(map(_has_block_letters, spans))
            or may_hide(content)
            or place.fields
            or (spans and _may_miss_something(content, trace))
        ):
            with _mupdf_errors() as more:
                spans = tuple(
                    s
                    for s in read_letters(page, trace)
                    if s.paint_order not in place.made_up
                )
            errors += more
            shapes = (*content.shapes, *_block_letters(spans))
            content = replace(content, spans=spans, shapes=shapes, skimmed=False)
            pixels.prepare()
        else:
            pixels.release()
    except Exception as exc:  # noqa: BLE001 - deliberate: see docstring
        return PageContent(
            page_number=page_number,
            error=f"{type(exc).__name__}: {exc}",
        )

    if errors:
        # Any error there means this page did not parse
        # Salvaged content is kept so a real leak survives
        return replace(
            content,
            error=f"MuPDF could not fully parse this page: {errors[0].strip()}",
        )
    return content


def extract_document(doc: pymupdf.Document) -> list[PageContent]:
    pages = []
    for index in range(doc.page_count):
        try:
            page = doc.load_page(index)
        except Exception as exc:  # noqa: BLE001 - deliberate: see extract_page docstring
            pages.append(
                PageContent(
                    page_number=index + 1,
                    error=f"could not load page: {type(exc).__name__}: {exc}",
                )
            )
            continue
        content = extract_page(page, index + 1)
        if content.pixels:
            content.pixels.release()  # the pictures of a long document need much room
        if content.other and content.other.pixels:
            content.other.pixels.release()
        pages.append(content)
    return pages
