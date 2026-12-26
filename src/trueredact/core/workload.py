"""How much is there to paint on a page? Asked before MuPDF starts to paint it.

A drawing can paint another one ten times, and that one again. Eleven levels of that
fit into 3 KB and would take days. MuPDF cannot be stopped from inside Python, and in
the browser not at all, so such a page must never be started.

Each stream is read once, however often it is painted, so the cost grows with the size
of the file and not with the number this returns.
"""

import re
from collections.abc import Callable, Iterator

import pymupdf
import pymupdf.mupdf as _mupdf

MAX_WORK = 200_000
"""Lines, curves, boxes, texts and fills, and one more for every four bytes of letters.
Such a page takes about 5 seconds. The largest official page measured has 29,462."""

MAX_BYTES = 10_000_000
_MAX_DEPTH = 50
TOO_MUCH = "there is too much on this page to check it"

_GAP = rb"[\0\s]"
_AFTER = rb"(?=[\0\s/\[(<\])>%]|$)"
_WORKING = rb"re|[mlcvyhfFBbSs]\*?|T[jJ]|'|\"|sh|Do|BI"
_STEPS = re.compile(rb"(?<![^\0\s\])>])(?:" + _WORKING + rb")" + _AFTER)
_LETTERS = re.compile(rb"\((?:\\.|[^\\()])*\)|<[^<>]*>", re.DOTALL)
_TOKENS = re.compile(
    rb"\((?:\\.|[^\\()])*\)|%[^\r\n]*|/([^\0\s/()<>\[\]{}%]*)"
    rb"|(?<![^\0\s\])>])(q|Q|gs|sc|scn|SC|SCN|g|G|rg|RG|k|K|cs|CS|"
    + _WORKING
    + rb")"
    + _AFTER,
    re.DOTALL,
)
_DO = re.compile(rb"(?<![^\0\s\])>])Do" + _AFTER)
_PAINTING = re.compile(
    rb"(?<![^\0\s\])>])(?:[fFBbS]\*?|s|T[jJ]|'|\"|sh|Do|BI)" + _AFTER
)
_HASH = re.compile(rb"#([0-9A-Fa-f]{2})")
_FILLS = frozenset((b"sc", b"scn", b"g", b"rg", b"k", b"cs"))
_LINES = frozenset((b"SC", b"SCN", b"G", b"RG", b"K", b"CS"))
_PAINTS = frozenset(
    b"f f* F F* B B* b b* S s Tj TJ ' \" sh Do BI".split()
)  # everything that puts something on the page

_Work = tuple[int, int]
_NOTHING = (0, 0)


def too_much(page: pymupdf.Page) -> bool:
    """Would reading this page take far longer than any real page does?"""
    try:
        work, size = _Reader().page(page)
    except _TooDeep:
        return True
    return work > MAX_WORK or size > MAX_BYTES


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


class _Reader:
    def __init__(self) -> None:
        self._known: dict[tuple[int, int], _Work] = {}
        self._open: set[tuple[int, int]] = set()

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
        return total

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
            data = _read(
                lambda: _mupdf.fz_buffer_extract_copy(_mupdf.pdf_load_stream(held))
            )
            self._known[key] = self._stream(data, own or parent)
            self._open.discard(key)
        return self._known[key]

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
        if not inside.has_drawings:
            return own, size
        return _add((own, size), *self._painted(data, inside))

    def _painted(self, data: bytes, inside: "_Resources") -> Iterator[_Work]:
        """What the drawings add that a stream paints itself, fills shapes with, or
        uses as a mask."""
        name = b""
        drawn = painted = 0
        fill = line = mask = _NOTHING
        kept: list[tuple[_Work, _Work, _Work]] = []
        for match in _TOKENS.finditer(data):
            if match[1] is not None:
                name = match[1]
                continue
            word = match[2]
            if word is None:
                continue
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
            elif word in _FILLS:
                fill = inside.work("Pattern", name) if word == b"scn" else _NOTHING
            elif word in _LINES:
                line = inside.work("Pattern", name) if word == b"SCN" else _NOTHING
        # The data of a picture can look like the start of a text and hide what follows.
        # What was not met above counts as the heaviest it could be
        most = inside.heaviest("XObject")
        yield _times(len(_DO.findall(data)) - drawn, most)
        most = _add(inside.heaviest("Pattern"), inside.heaviest("ExtGState"))
        if most != _NOTHING:
            yield _times(len(_PAINTING.findall(data)) - painted, most)


class _Resources:
    """The drawings that a stream can name."""

    def __init__(self, reader: _Reader, held) -> None:
        self._reader, self._held = reader, held
        self._groups = {k: _get(held, k) for k in ("XObject", "Pattern", "ExtGState")}
        self._works: dict[tuple[str, bytes], _Work] = {}
        self.has_drawings = any(
            self._groups[group] and any(self._drawings(group)) for group in self._groups
        )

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
        raw = _HASH.sub(lambda m: bytes.fromhex(m[1].decode()), name)
        held = self._groups[group]
        found = _get(held, raw.decode("utf-8", "surrogateescape")) if held else None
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
