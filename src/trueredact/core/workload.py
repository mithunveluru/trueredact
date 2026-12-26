"""How much is there to paint on a page? Asked before MuPDF starts to paint it.

A drawing can paint another one ten times, and that one again. Eleven levels of that
fit into 3 KB and would take days. MuPDF cannot be stopped from inside Python, and in
the browser not at all, so such a page must never be started.

Two counts. The first reads the streams and adds up steps, letters drawn by small
programs of their own (Type 3 fonts) included. Each stream is read once, however often
it is painted, so the cost grows with the size of the file and not with the number.
The second knows that one step can fill the whole page or blend ten thousand tiles. It
lets MuPDF run the page into a device that paints nothing and only adds up what painting
would cost. That device can stop it, and the first count keeps the run short.
"""

import re
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import suppress
from math import hypot

import pymupdf
import pymupdf.mupdf as _mupdf

from .content import string_value

MAX_WORK = 200_000
"""Lines, curves, boxes, texts and fills, and one more for every four bytes of letters.
Such a page takes about 5 seconds. The largest official page measured has 29,462."""

MAX_BYTES = 10_000_000

MAX_EFFORT = 5_000_000.0
"""Microseconds that drawing the page once may take, at two dots per point and as
estimated by `_Meter`. The largest of 4,943 official pages is estimated at 2.3 seconds."""

_MAX_DEPTH = 50

_WORK = 25.0
"""Microseconds for one of MAX_WORK."""

_PROGRAM_STEP = 0.0086
"""Microseconds for one word of a function that computes colours."""
_DOT_STEP = 0.0035
"""The same for each dot of a picture. MuPDF remembers colours it has seen, and in a
real picture they return: a page of 10 million such dots takes 2 seconds."""
_SHADE_CALLS = {1: 62_000}
_FEW_CALLS = 300
"""How often MuPDF calls the function of a gradient when it loads it, by kind."""

_GAP = rb"[\0\s]"
_AFTER = rb"(?=[\0\s/\[(<\])>%]|$)"
_WORKING = rb"re|[mlcvyhfFBbSs]\*?|T[jJ]|'|\"|sh|Do|BI"
_STEPS = re.compile(rb"(?<![^\0\s\])>])(?:" + _WORKING + rb")" + _AFTER)
_LETTERS = re.compile(rb"\((?:\\.|[^\\()])*+\)|<[^<>]*>|\\.", re.DOTALL)
"""What is escaped is passed over. In a text without an end the search would begin anew
at each escaped bracket."""
_TOKENS = re.compile(
    rb"\((?:\\.|[^\\()])*+\)|\\.|%[^\r\n]*|/([^\0\s/()<>\[\]{}%]*)"
    rb"|(?<![^\0\s\])>])(q|Q|gs|sc|scn|SC|SCN|g|G|rg|RG|k|K|cs|CS|Tf|"
    + _WORKING
    + rb")"
    + _AFTER
    + rb"|<[0-9A-Fa-f\0\s]*>",
    re.DOTALL,
)
_DO = re.compile(rb"(?<![^\0\s\])>])Do" + _AFTER)
_PAINTING = re.compile(
    rb"(?<![^\0\s\])>])(?:[fFBbS]\*?|s|T[jJ]|'|\"|sh|Do|BI)" + _AFTER
)
_COLOURS = re.compile(rb"(?<![^\0\s\])>])(?:sc|scn|SC|SCN|cs|CS)" + _AFTER)
_WORDS = re.compile(rb"[^\s{}]+")
_HASH = re.compile(rb"#([0-9A-Fa-f]{2})")
_FILLS = frozenset((b"sc", b"scn", b"g", b"rg", b"k", b"cs"))
_LINES = frozenset((b"SC", b"SCN", b"G", b"RG", b"K", b"CS"))
_PAINTS = frozenset(
    b"f f* F F* B B* b b* S s Tj TJ ' \" sh Do BI".split()
)  # everything that puts something on the page

_SHOWS = frozenset((b"Tj", b"TJ", b"'", b'"'))

_Work = tuple[int, int]
_NOTHING = (0, 0)


def too_much(page: pymupdf.Page) -> bool:
    """Would reading this page take far longer than any real page does?"""
    reader = _Reader()
    try:
        work, size = reader.page(page)
    except _TooDeep:
        return True
    if work > MAX_WORK or size > MAX_BYTES:
        return True
    return effort(page, reader.glyph_steps, reader.program) > MAX_EFFORT


class _TooDeep(Exception):
    pass


def _add(*parts: _Work) -> _Work:
    return sum(p[0] for p in parts), sum(p[1] for p in parts)


def _times(count: int, work: _Work) -> _Work:
    return count * work[0], count * work[1]


def _get(held, key: str):
    """A value of a dictionary, or None. MuPDF follows references itself."""
    value = _mupdf.pdf_dict_gets(held, key)
    return value if value.m_internal else None


def _read(load: Callable[[], bytes | None]) -> bytes:
    """A stream that cannot be read paints nothing. The scan itself then reports it."""
    try:
        return load() or b""
    except Exception:  # noqa: BLE001 - MuPDF has several unrelated kinds
        return b""


def _content(held) -> bytes:
    return _read(lambda: _mupdf.fz_buffer_extract_copy(_mupdf.pdf_load_stream(held)))


class _Reader:
    def __init__(self) -> None:
        self._known: dict[tuple[int, int], _Work] = {}
        self._open: set[tuple[int, int]] = set()
        self._fonts: dict[int, _Letters] = {}
        self.glyph_steps = 0
        """Steps of the heaviest letter that is a drawing."""
        self.program = 0
        """Words of the longest function that computes a colour."""
        self._programs: dict[int, int] = {}
        self._loaded: set[int] = set()
        self._loading = 0.0

    def page(self, page: pymupdf.Page) -> _Work:
        held = pymupdf._as_pdf_page(page).obj()
        resources = _mupdf.pdf_dict_get_inheritable(
            held, _mupdf.pdf_new_name("Resources")
        )
        total = self._stream(_read(page.read_contents), resources)
        annots = _get(held, "Annots")
        for i in range(_mupdf.pdf_array_len(annots) if annots else 0):
            looks = _get(_mupdf.pdf_array_get(annots, i), "AP")
            normal = _get(looks, "N") if looks else None
            if normal:
                total = _add(total, self._look(normal, resources))
        return _add(total, (int(self._loading / _WORK), 0))

    def length(self, held, depth: int = 0) -> int:
        """Words of the function that a colour or gradient is computed with. A table
        with many inputs counts too: its size doubles with each."""
        if depth > 5:
            return 0
        if _mupdf.pdf_is_array(held):
            entries = range(min(_mupdf.pdf_array_len(held), 100))
            return max(
                (
                    self.length(_mupdf.pdf_array_get(held, i), depth + 1)
                    for i in entries
                ),
                default=0,
            )
        if not _mupdf.pdf_is_dict(held):
            return 0
        number = _mupdf.pdf_to_num(held)
        if number not in self._programs or not number:
            kind = _get(held, "FunctionType")
            inner = _get(held, "Functions") or _get(held, "Function")
            words = self.length(inner, depth + 1) if inner else 0
            if kind and _mupdf.pdf_to_int(kind) == 4:
                words = len(_WORDS.findall(_content(held)))
            elif kind and _mupdf.pdf_to_int(kind) == 0:
                inputs, outputs = _get(held, "Domain"), _get(held, "Range")
                count = _mupdf.pdf_array_len(inputs) // 2 if inputs else 1
                results = _mupdf.pdf_array_len(outputs) // 2 if outputs else 1
                words = max(results, 1) << min(count, 40)
            self._programs[number] = words
        return self._programs[number]

    def load_shade(self, held) -> None:
        number = _mupdf.pdf_to_num(held)
        if number and number in self._loaded:
            return
        self._loaded.add(number)
        kind = _get(held, "ShadingType")
        calls = _SHADE_CALLS.get(_mupdf.pdf_to_int(kind) if kind else 0, _FEW_CALLS)
        self._loading += calls * _PROGRAM_STEP * self.length(held)

    def _look(self, held, resources) -> _Work:
        """One of the states of a check box shows, and the heaviest is counted."""
        if _mupdf.pdf_is_stream(held):
            return self._drawing(held, resources)
        states = [
            _mupdf.pdf_dict_get_val(held, i) for i in range(_mupdf.pdf_dict_len(held))
        ]
        return max(
            (self._drawing(s, resources) for s in states if _mupdf.pdf_is_stream(s)),
            default=_NOTHING,
        )

    def _drawing(self, held, parent) -> _Work:
        """A form or a pattern with everything in it."""
        own = _get(held, "Resources")
        key = _mupdf.pdf_to_num(held), 0 if own else _mupdf.pdf_to_num(parent)
        if key in self._open:
            return _NOTHING  # MuPDF stops at a drawing that paints itself
        if key not in self._known:
            if len(self._open) >= _MAX_DEPTH:
                raise _TooDeep
            self._open.add(key)
            self._known[key] = self._stream(_content(held), own or parent)
            self._open.discard(key)
        return self._known[key]

    def font(self, held, parent) -> "_Letters | None":
        """The letters of a font made of drawings (Type 3). None for all others, which
        MuPDF draws once and keeps."""
        kind = _get(held, "Subtype")
        if not kind or _mupdf.pdf_to_name(kind) != "Type3":
            return None
        number = _mupdf.pdf_to_num(held)
        if number not in self._fonts:
            self._fonts[number] = _Letters(self, held, parent)
        return self._fonts[number] if number else _Letters(self, held, parent)

    def _stream(self, data: bytes, resources) -> _Work:
        size = len(data)
        if size > MAX_BYTES:
            return 0, size
        own = 0
        if size > MAX_WORK // 10:
            letters = sum(b - a for a, b in map(re.Match.span, _LETTERS.finditer(data)))
            own = letters // 4
        own += sum(1 for _ in _STEPS.finditer(data))
        inside = _Resources(self, resources)
        if inside.program:
            words = inside.program * len(_COLOURS.findall(data))
            own += int(words * _PROGRAM_STEP / _WORK)
        if not inside.has_drawings:
            return own, size
        return _add((own, size), *self._painted(data, inside))

    def _painted(self, data: bytes, inside: "_Resources") -> Iterator[_Work]:
        """What the drawings add that a stream paints itself, fills shapes with, or
        uses as a mask."""
        name = b""
        drawn = painted = 0
        font: _Letters | None = None
        shown: list[bytes] = []
        fill = line = mask = _NOTHING
        kept: list[tuple[_Work, _Work, _Work]] = []
        for match in _TOKENS.finditer(data):
            if match[1] is not None:
                name = match[1]
                continue
            word = match[2]
            if word is None:
                if font and match[0][:1] in b"(<":
                    shown.append(string_value(match[0]))
                continue
            if word in _SHOWS and shown:
                for code, times in Counter(b"".join(shown)).items():
                    yield _times(
                        times, _add(font.work(code), (1, 0)) if font else _NOTHING
                    )
                shown = []
            if word in _PAINTS:
                painted += 1
                if word == b"Do":
                    drawn += 1
                    drawing = inside.work("XObject", name)
                    yield drawing
                    # It takes over the pattern and the mask for all it paints
                    yield _times(drawing[0], _add(fill, line, mask))
                elif fill[1] or line[1] or mask[1]:
                    yield _add(fill, line, mask)
            elif word == b"q":
                kept.append((fill, line, mask))
            elif word == b"Q":
                if kept:
                    fill, line, mask = kept.pop()
            elif word == b"gs":
                mask = inside.work("ExtGState", name)
                font = inside.font_set_by(name) or font
            elif word == b"Tf":
                font = inside.font(name)
                shown = []
            elif word in _FILLS:
                fill = inside.work("Pattern", name) if word == b"scn" else _NOTHING
            elif word in _LINES:
                line = inside.work("Pattern", name) if word == b"SCN" else _NOTHING
        # The data of a picture can look like the start of a text and hide what follows.
        # What was not met above counts as the heaviest it could be
        most = inside.heaviest("XObject")
        yield _times(len(_DO.findall(data)) - drawn, most)
        most = _add(inside.heaviest("Pattern"), inside.heaviest("ExtGState"))
        missed = len(_PAINTING.findall(data)) - painted
        if missed > 0:
            yield _times(missed, _add(most, inside.heaviest_letter()))


class _Letters:
    """The work of each letter of a font made of drawings."""

    def __init__(self, reader: _Reader, held, parent) -> None:
        self._reader = reader
        self._parent = _get(held, "Resources") or parent
        self._drawings = _get(held, "CharProcs")
        self._names: dict[int, str] = {}
        self._works: dict[int, _Work] = {}
        encoding = _get(held, "Encoding")
        is_list = encoding and _mupdf.pdf_is_dict(encoding)
        listed = _get(encoding, "Differences") if is_list else None
        code = 0
        for i in range(_mupdf.pdf_array_len(listed) if listed else 0):
            entry = _mupdf.pdf_array_get(listed, i)
            if _mupdf.pdf_is_name(entry):
                self._names[code] = _mupdf.pdf_to_name(entry)
                code += 1
            else:
                code = _mupdf.pdf_to_int(entry)

    def work(self, code: int) -> _Work:
        if code not in self._works:
            # A letter the font has no name for counts as the heaviest it could be
            name = self._names.get(code)
            found = (
                _get(self._drawings, name)
                if name is not None and self._drawings
                else None
            )
            self._works[code] = self._one(found) if found else self.heaviest()
        return self._works[code]

    def heaviest(self) -> _Work:
        held = self._drawings
        count = _mupdf.pdf_dict_len(held) if held else 0
        works = [self._one(_mupdf.pdf_dict_get_val(held, i)) for i in range(count)]
        return max((w[0] for w in works), default=0), max(
            (w[1] for w in works), default=0
        )

    def _one(self, drawing) -> _Work:
        if not _mupdf.pdf_is_stream(drawing):
            return _NOTHING
        work = self._reader._drawing(drawing, self._parent)
        self._reader.glyph_steps = max(self._reader.glyph_steps, work[0])
        return work


def _values(held) -> Iterator:
    for i in range(_mupdf.pdf_dict_len(held) if held else 0):
        yield _mupdf.pdf_dict_get_val(held, i)


class _Resources:
    """The drawings that a stream can name."""

    def __init__(self, reader: _Reader, held) -> None:
        self._reader, self._held = reader, held
        self._groups = {k: _get(held, k) for k in ("XObject", "Pattern", "ExtGState")}
        self._works: dict[tuple[str, bytes], _Work] = {}
        self._fonts = _get(held, "Font")
        self.program = self._colours()
        self.has_drawings = any(
            self._groups[group] and any(self._drawings(group)) for group in self._groups
        ) or any(self._all_fonts())

    def _colours(self) -> int:
        """The longest function of the colours in use. Those of gradients run when
        MuPDF loads them, which is counted here too."""
        spaces = list(_values(_get(self._held, "ColorSpace")))
        shades = list(_values(_get(self._held, "Shading")))
        for pattern in _values(self._groups["Pattern"]):
            if _mupdf.pdf_is_dict(pattern) and (shade := _get(pattern, "Shading")):
                shades.append(shade)
        for state in _values(self._groups["ExtGState"]):
            mask = _get(state, "SMask")
            if mask and _mupdf.pdf_is_dict(mask) and (change := _get(mask, "TR")):
                self._reader.load_shade(change)
        for shade in shades:
            self._reader.load_shade(shade)
            spaces.append(_get(shade, "ColorSpace"))
        own = max((self._reader.length(x) for x in spaces if x), default=0)
        pictures = [_get(x, "ColorSpace") for x in _values(self._groups["XObject"])]
        theirs = max((self._reader.length(x) for x in pictures if x), default=0)
        self._reader.program = max(self._reader.program, own, theirs)
        return own

    def _all_fonts(self) -> Iterator["_Letters"]:
        """The fonts made of drawings that a stream can use."""
        fonts = self._fonts
        for i in range(_mupdf.pdf_dict_len(fonts) if fonts else 0):
            held = _mupdf.pdf_dict_get_val(fonts, i)
            if found := self._reader.font(held, self._held):
                yield found
        states = self._groups["ExtGState"]
        for i in range(_mupdf.pdf_dict_len(states) if states else 0):
            if found := self._font_of(_mupdf.pdf_dict_get_val(states, i)):
                yield found

    def heaviest_letter(self) -> _Work:
        works = [font.heaviest() for font in self._all_fonts()]
        return max((w[0] for w in works), default=0), max(
            (w[1] for w in works), default=0
        )

    def font(self, name: bytes) -> _Letters | None:
        found = self._named(self._fonts, name)
        return self._reader.font(found, self._held) if found else None

    def font_set_by(self, name: bytes) -> _Letters | None:
        found = self._named(self._groups["ExtGState"], name)
        return self._font_of(found) if found else None

    def _font_of(self, state) -> _Letters | None:
        listed = _get(state, "Font")
        found = _mupdf.pdf_array_get(listed, 0) if listed else None
        return self._reader.font(found, self._held) if found else None

    @staticmethod
    def _named(held, name: bytes):
        raw = _HASH.sub(lambda m: bytes.fromhex(m[1].decode()), name)
        return _get(held, raw.decode("utf-8", "surrogateescape")) if held else None

    def _drawings(self, group: str) -> Iterator:
        held = self._groups[group]
        for i in range(_mupdf.pdf_dict_len(held) if held else 0):
            if found := self._drawing_in(group, _mupdf.pdf_dict_get_val(held, i)):
                yield found

    def heaviest(self, group: str) -> _Work:
        works = [self._reader._drawing(x, self._held) for x in self._drawings(group)]
        return max((w[0] for w in works), default=0), max(
            (w[1] for w in works), default=0
        )

    def work(self, group: str, name: bytes) -> _Work:
        key = group, name
        if key not in self._works:
            self._works[key] = self._look_up(group, name)
        return self._works[key]

    def _look_up(self, group: str, name: bytes) -> _Work:
        found = self._named(self._groups[group], name)
        drawing = self._drawing_in(group, found) if found else None
        return self._reader._drawing(drawing, self._held) if drawing else _NOTHING

    @staticmethod
    def _drawing_in(group: str, found):
        """The form, pattern or mask that this value stands for, if it is one."""
        if group == "ExtGState":
            mask = _get(found, "SMask")
            found = _get(mask, "G") if mask and _mupdf.pdf_is_dict(mask) else None
        if not found or not _mupdf.pdf_is_stream(found):
            return None
        kind = _get(found, "Subtype") if group == "XObject" else None
        if kind and _mupdf.pdf_to_name(kind) == "Image":
            return None
        return found


# ------------------------------------------------------------ what painting would cost

_FILL, _ROW = 0.0055, 0.27
"""Microseconds for a square point of a filled shape, and for each row of dots that a
line of its outline crosses."""
_BOX, _CLIP, _GROUP, _BLEND = 0.005, 0.045, 0.02, 0.045
_SHADE, _TILE, _DASH = 0.13, 0.12, 2.1
_PICTURE = 0.005
_SLOW_PICTURE = {_mupdf.FZ_IMAGE_JPX: 0.05, _mupdf.FZ_IMAGE_JBIG2: 0.02}
"""For each dot of a picture and colour, however small it is shown. A few KB of these two
can hold a huge picture. The number for JBIG2 is a guess."""
_STEP = 3.0
_LETTER = 0.5
_WORTH_A_WALK = 2000.0

_Box = tuple[float, float, float, float]


def effort(page: pymupdf.Page, glyph_steps: int = 0, program: int = 0) -> float:
    """Roughly how many microseconds drawing the page takes, or some number above
    MAX_EFFORT. Layers that are switched off count too, because the scan reads them."""
    from .extractor import all_layers

    meter = _Meter(page, glyph_steps, program)
    # A damaged page ends early, here and later. The scan itself then reports it
    with all_layers(page.parent), suppress(Exception):
        _mupdf.fz_run_page(
            pymupdf._as_fz_page(page), meter, _mupdf.FzMatrix(), meter.cookie
        )
    _mupdf.fz_close_device(meter)
    return meter.spent if meter.spent == meter.spent else float("inf")


class _Points(_mupdf.FzPathWalker2):
    """How far an outline goes, up and down and in all, inside the visible part."""

    def __init__(self, box: _Box, matrix) -> None:
        super().__init__()
        self.use_virtual_moveto()
        self.use_virtual_lineto()
        self.use_virtual_curveto()
        self._box, self._matrix = box, matrix
        self._at = (0.0, 0.0)
        self.rows = self.length = 0.0

    def _place(self, x: float, y: float) -> tuple[float, float]:
        m, (x0, y0, x1, y1) = self._matrix, self._box
        a, b = x * m.a + y * m.c + m.e, x * m.b + y * m.d + m.f
        return min(max(a, x0), x1), min(max(b, y0), y1)

    def moveto(self, ctx, x: float, y: float) -> None:
        self._at = self._place(x, y)

    def lineto(self, ctx, x: float, y: float) -> None:
        old, self._at = self._at, self._place(x, y)
        self.rows += abs(self._at[1] - old[1])
        self.length += hypot(self._at[0] - old[0], self._at[1] - old[1])

    def curveto(self, ctx, *places: float) -> None:
        for i in (0, 2, 4):
            self.lineto(ctx, *places[i : i + 2])


class _Meter(_mupdf.FzDevice2):
    """Adds up what MuPDF would paint. The numbers were measured with MuPDF 1.28."""

    _KINDS = (
        *("fill_path", "stroke_path", "clip_path", "clip_stroke_path", "fill_text"),
        *("stroke_text", "clip_text", "clip_stroke_text", "fill_shade", "fill_image"),
        *("fill_image_mask", "clip_image_mask", "pop_clip", "begin_mask"),
        *("begin_group", "end_group", "begin_tile", "end_tile"),
    )

    def __init__(self, page: pymupdf.Page, glyph_steps: int, program: int) -> None:
        super().__init__()
        for kind in self._KINDS:
            getattr(self, f"use_virtual_{kind}")()
        self.cookie = _mupdf.FzCookie()
        self.spent = 0.0
        self._glyph_steps = glyph_steps
        self._program = program
        self._clips: list[_Box] = [(0.0, 0.0, page.rect.width, page.rect.height)]

    def _spend(self, cost: float) -> None:
        self.spent += _STEP + cost
        if not self.spent <= MAX_EFFORT:  # also when a page has numbers without sense
            self.cookie.m_internal.abort = 1

    def _seen(self, rect) -> _Box:
        x0, y0, x1, y1 = self._clips[-1]
        x0, y0 = max(x0, rect.x0), max(y0, rect.y0)
        return x0, y0, max(min(x1, rect.x1), x0), max(min(y1, rect.y1), y0)

    def _outline(self, path, stroke, ctm, area: float) -> tuple[_Box, float]:
        """The visible box of a shape, and the cost of finding its inside."""
        box = self._seen(_mupdf.ll_fz_bound_path(path, stroke, ctm))
        points = _mupdf.ll_fz_packed_path_size(path) / 8
        dash = 0.0
        if stroke and stroke.dash_len:
            scale = abs(ctm.a * ctm.d - ctm.b * ctm.c) ** 0.5
            dash = scale * sum(
                _mupdf.floats_getitem(stroke.dash_list, i)
                for i in range(stroke.dash_len)
            )
        rows = points * (box[3] - box[1])
        lines = 2 if stroke else 1
        cost = 2 * _ROW * rows * lines
        if cost > _WORTH_A_WALK or dash:
            walk = _Points(box, ctm)
            _mupdf.fz_walk_path(
                _mupdf.FzPath(_mupdf.ll_fz_keep_path(path)), walk, walk.m_internal
            )
            cost = 2 * _ROW * walk.rows * lines
            if dash:
                cost += _DASH * walk.length / max(dash, 0.01)
        return box, cost + area * _size(box)

    def fill_path(self, ctx, path, even_odd, ctm, *_) -> None:
        if _mupdf.ll_fz_path_is_rect(path, ctm):
            box = self._seen(_mupdf.ll_fz_bound_path(path, None, ctm))
            self._spend(_BOX * _size(box))
        else:
            self._spend(self._outline(path, None, ctm, _FILL)[1])

    def stroke_path(self, ctx, path, stroke, ctm, *_) -> None:
        self._spend(self._outline(path, stroke, ctm, _FILL)[1])

    def clip_path(self, ctx, path, even_odd, ctm, scissor) -> None:
        if _mupdf.ll_fz_path_is_rect(path, ctm):
            self._clip(_mupdf.ll_fz_bound_path(path, None, ctm), 0.0)
        else:
            self._clip_outline(path, None, ctm)

    def clip_stroke_path(self, ctx, path, stroke, ctm, scissor) -> None:
        self._clip_outline(path, stroke, ctm)

    def _clip_outline(self, path, stroke, ctm) -> None:
        box, cost = self._outline(path, stroke, ctm, _CLIP)
        self._clips.append(box)
        self._spend(cost)

    def _clip(self, rect, cost: float) -> None:
        self._clips.append(self._seen(rect))
        self._spend(cost * _size(self._clips[-1]))

    def pop_clip(self, ctx) -> None:
        if len(self._clips) > 1:
            self._clips.pop()

    def _text(self, text, stroke, ctm) -> None:
        area = _size(self._seen(_mupdf.ll_fz_bound_text(text, stroke, ctm)))
        span = text.head
        while span:
            t = span.trm
            tall = abs(t.a * t.d - t.b * t.c) * abs(ctm.a * ctm.d - ctm.b * ctm.c)
            steps = self._glyph_steps if span.font.t3procs else 1
            letter = _LETTER + _FILL * min(area, 2 * tall)
            self._spend(span.len * max(steps, 1) * letter)
            span = span.next

    def fill_text(self, ctx, text, ctm, *_) -> None:
        self._text(text, None, ctm)

    def stroke_text(self, ctx, text, stroke, ctm, *_) -> None:
        self._text(text, stroke, ctm)

    def clip_text(self, ctx, text, ctm, scissor) -> None:
        self._text(text, None, ctm)
        self._clip(_mupdf.ll_fz_bound_text(text, None, ctm), _CLIP)

    def clip_stroke_text(self, ctx, text, stroke, ctm, scissor) -> None:
        self._text(text, stroke, ctm)
        self._clip(_mupdf.ll_fz_bound_text(text, stroke, ctm), _CLIP)

    def fill_shade(self, ctx, shade, ctm, *_) -> None:
        area = _size(self._seen(_mupdf.ll_fz_bound_shade(shade, ctm)))
        self._spend(area * (_SHADE + 4 * self._computed(shade.colorspace)))

    def _computed(self, colorspace) -> float:
        """What computing the colour of one dot costs, for colours that are computed."""
        if not self._program or not colorspace:
            return 0.0
        special = _mupdf.ll_fz_colorspace_is_device_n(colorspace)
        return self._program * _DOT_STEP if special else 0.0

    def _picture(self, image, ctm) -> tuple:
        dots = image.w * image.h * max(image.n, 1)
        kind = _mupdf.ll_fz_compressed_image_type(image)
        self._spend(_SLOW_PICTURE.get(kind, _PICTURE) * dots)
        self._spend(image.w * image.h * self._computed(image.colorspace))
        if image.mask:
            self._picture(image.mask, ctm)
        return _mupdf.ll_fz_transform_rect(_mupdf.fz_unit_rect, ctm)

    def fill_image(self, ctx, image, ctm, *_) -> None:
        self._spend(_BOX * _size(self._seen(self._picture(image, ctm))))

    def fill_image_mask(self, ctx, image, ctm, *_) -> None:
        self._spend(_BOX * _size(self._seen(self._picture(image, ctm))))

    def clip_image_mask(self, ctx, image, ctm, scissor) -> None:
        self._clip(self._picture(image, ctm), _CLIP)

    def begin_mask(self, ctx, area, *_) -> None:
        self._clip(area, _GROUP)

    def begin_group(self, ctx, area, colorspace, isolated, knockout, blend, *_) -> None:
        self._clip(area, _BLEND if blend else _GROUP)

    def end_group(self, ctx) -> None:
        self.pop_clip(ctx)

    def begin_tile(self, ctx, area, view, across, down, ctm, *_) -> int:
        """The tile itself is drawn once, then copied to every place."""
        shown = _size(self._seen(area))
        scale = abs(ctm.a * ctm.d - ctm.b * ctm.c)
        step = max(abs(across * down) * scale, 1e-6)
        tile = (view.x1 - view.x0) * (view.y1 - view.y0) * scale
        copies = shown / step
        self._spend(copies * (_TILE + _BOX * min(max(tile, 0.0), shown)))
        self._clips.append(self._seen(area))
        return 0

    def end_tile(self, ctx) -> None:
        self.pop_clip(ctx)


def _size(box: _Box) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])
