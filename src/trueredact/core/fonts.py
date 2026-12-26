"""Takes letters that no text uses any more out of the fonts of a file.

Many programs put only the letters of the document into a font, and some number them in
the order in which they came up. After a name is gone, such a table can still spell it.

Text that stays keeps its codes. That is the limit of this module: a letter that was
first used in the removed text and comes up again later keeps its number, too, and the
number says where it was first used. `Letters.forget` tells when that is so.
"""

import re
import struct
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise

import pymupdf
import pymupdf.mupdf as _mupdf

from .content import name_bytes, string_value, tokens

_LITERAL = rb"\((?:[^()\\]|\\.|\((?:[^()\\]|\\.|\((?:[^()\\]|\\.)*+\))*+\))*+\)"
_PAINT = re.compile(
    rb"(?P<text>" + _LITERAL + rb"|<[0-9A-Fa-f\s\0]*+>)"
    rb"(?=[\s\0]*(?:T[jJ]|['\"\]\[(<+\-.\d]))"
    rb"|" + _LITERAL + rb"|<[0-9A-Fa-f\s\0]*+>|(?P<open>\()|%[^\r\n]*"
    rb"|/(?P<font>[^\0\s()<>\[\]{}/%]+)[\s\0]+[-+.\d]+[\s\0]+Tf\b"
    rb"|(?P<save>(?<![^\0\s\])>])[qQ](?![^\0\s/\[(<]))|(?P<data>\bID(?=[\0\s]))",
    re.DOTALL,
)
_IMAGE_END = re.compile(rb"[\0\s]EI(?=[\0\s/<\[(]|$)")
_LINK = re.compile(rb"/([^\s/()<>\[\]{}%]+) ?(\d+) 0 R")
_IS_DRAWING = re.compile(rb"/Subtype ?/Form\b|/PatternType 1\b|/BBox\b")
_IS_PAGE = re.compile(rb"/Type ?/(?:Page|Template)\b")
_IS_FONT = re.compile(rb"/Type ?/Font\b")


@dataclass(slots=True)
class _Font:
    xref: int
    wide: bool
    """Two bytes for each letter."""
    plain: bool
    """Is a code of two bytes the number of the letter, and may the font change?"""
    holder: int
    """The object with the widths: the font itself, or the one below it."""
    details: int
    program: int
    table: int
    """Where the names of the letters are."""


@dataclass(slots=True)
class Letters:
    """What the text of a file uses of its fonts."""

    uses: dict[int, dict[int, None]]
    """The codes that are shown in each font, in the order in which they come up."""
    fonts: dict[int, _Font]

    def forget(self, doc: pymupdf.Document, now: "Letters") -> bool:
        """Takes out what the text used when these were counted and does not use `now`.
        True if a font still tells in which order the letters came up, those of the
        removed text included."""
        tells = False
        done: set[int] = set()
        for xref, codes in self.uses.items():
            if xref in done or [*codes] == now.of(xref):
                continue
            # Fonts that share a table or a program are looked at together
            font = self.fonts[xref]
            group = [
                other
                for other in self.fonts.values()
                if other is font
                or (other.program and other.program == font.program)
                or (other.table and other.table == font.table)
            ]
            done.update(other.xref for other in group)
            if any(other.xref in now.fonts for other in group):
                tells |= self._clean(doc, group, now)
        return tells

    def of(self, xref: int) -> list[int]:
        return [*self.uses.get(xref, ())]

    def _clean(self, doc: pymupdf.Document, group: list[_Font], now: "Letters") -> bool:
        before = {font.xref: self.of(font.xref) for font in group}
        after = {font.xref: now.of(font.xref) for font in group}
        glyphs = _Sample(doc, before).glyphs()
        kept = {code for codes in after.values() for code in codes}
        lost = {code for codes in before.values() for code in codes} - kept
        cleaned = True
        if lost:
            for font in group:
                cleaned &= _clean_tables(doc, font, lost)
            for program in {font.program for font in group} - {0}:
                codes = {f.xref: after[f.xref] for f in group if f.program == program}
                cleaned &= all(f.plain for f in group) and _clean_program(
                    doc, program, codes
                )
        for font in group:
            old, new = before[font.xref], after[font.xref]
            named = glyphs[font.xref]
            for number in (lambda c: c, lambda c, named=named: named.get(c, 0)):
                first, then = [[number(c) for c in codes] for codes in (old, new)]
                if _by_first_use(first) and (
                    (lost and not cleaned) or _strays(then) > _strays(first)
                ):
                    return True
        return False


def _strays(numbers: list[int]) -> int:
    """How many numbers are out of order."""
    ends: list[int] = []
    for number in numbers:
        at = bisect_left(ends, number)
        ends[at : at + 1] = [number]
    return len(numbers) - len(ends)


def _by_first_use(numbers: list[int]) -> bool:
    """Do the letters have the next number each time a new one comes up? Fixed numbers
    go up half of the time, and they leave out those of the letters nobody needed."""
    steps = [b > a for a, b in pairwise(numbers)]
    if len(steps) < 2 or max(numbers) - min(numbers) > 2 * len(numbers):
        return False
    return sum(steps) >= 0.8 * len(steps)


# ------------------------------------------------------------------ what is used


def letters_of(doc: pymupdf.Document, objects: dict[int, bytes]) -> Letters | None:
    """Every code that the file shows in each of its fonts, on hidden layers and in
    drawings nobody sees as well. `objects` are all objects of the file. None if nobody
    can say, because something is not written in the usual way."""
    fonts: dict[int, _Font] = {}
    named: dict[bytes, set[int]] = defaultdict(set)

    def known(listed: bytes) -> dict[bytes, int]:
        found = {}
        for raw, number in _LINK.findall(listed):
            xref = int(number)
            if _IS_FONT.search(objects.get(xref, b"")):
                if xref not in fonts:
                    fonts[xref] = _described(doc, xref)
                name = name_bytes(b"/" + raw)
                found[name] = xref
                named[name].add(xref)
        return found

    letter_drawings: set[int] = set()
    streams: list[tuple[list[int], dict[bytes, int]]] = []
    pages = {doc.page_xref(n): None for n in range(doc.page_count)}
    pages |= {x: None for x, described in objects.items() if _IS_PAGE.search(described)}
    for xref in pages:
        contents = _refs(doc, xref, "Contents")
        streams.append((contents, known(fonts_of(doc, xref).encode())))
    for xref, described in objects.items():
        inside = len(_IS_FONT.findall(described))
        if inside > (doc.xref_get_key(xref, "Type")[1] == "/Font") and re.search(
            rb"/(?:FontDescriptor|DescendantFonts|ToUnicode|CharProcs) ?\d", described
        ):
            return None  # A font inside of another object, with parts others may have
        if re.search(rb"/ExtGState\b", described) and b"/Font[" in described:
            return None  # A font that is set without its name
        known(described)
        if _IS_DRAWING.search(described) and doc.xref_is_stream(xref):
            streams.append(([xref], known(fonts_of(doc, xref).encode())))
        if b"/CharProcs" in described:
            letter_drawings.update(_refs(doc, xref, "CharProcs"))
    streams += [([xref], {}) for xref in letter_drawings]
    for number in _LINK.findall(_text(doc, *_linked(doc, "AcroForm/DR/Font"))):
        if int(number[1]) in fonts:
            fonts[int(number[1])].plain = False  # For what people type into a form

    uses: dict[int, dict[int, None]] = {xref: {} for xref in fonts}
    for parts, here in streams:
        data = b"\n".join(doc.xref_stream(x) or b"" for x in parts)
        for name, text in _shown(data):
            if name is None:  # The font of whoever shows the drawing
                takers = set(fonts)
            else:
                takers = {here[name]} if name in here else named.get(name, set())
            if text is None and takers:
                return None
            for xref in takers:
                uses[xref].update(dict.fromkeys(_codes(text or b"", fonts[xref])))
    return Letters(uses, fonts)


def _shown(data: bytes) -> Iterator[tuple[bytes | None, bytes | None]]:
    """The name of the font and the codes of each painted text. The codes are None
    where the text cannot be read. The cost grows with the length of the data."""
    font: bytes | None = None
    saved: list[bytes | None] = []
    at, has_end = 0, True
    while match := _PAINT.search(data, at):
        at = match.end()
        kind = match.lastgroup
        if kind == "text":
            yield font, string_value(match[0])
        elif kind == "font":
            font = name_bytes(b"/" + match["font"])
        elif kind == "save":
            if match[0] == b"q":
                saved.append(font)
            elif saved:
                font = saved.pop()
        elif kind == "data":
            end = _IMAGE_END.search(data, at) if has_end else None
            has_end = end is not None
            at = end.start() if end else at
        elif kind == "open":
            yield font, None
            return


def _codes(text: bytes, font: _Font) -> tuple[int, ...]:
    if not font.wide:
        return tuple(text)
    text += b"\0" * (len(text) % 2)
    return struct.unpack(f">{len(text) // 2}H", text)


def _described(doc: pymupdf.Document, xref: int) -> _Font:
    wide = doc.xref_get_key(xref, "Subtype")[1] == "/Type0"
    coded = doc.xref_get_key(xref, "Encoding")[1]
    below = _refs(doc, xref, "DescendantFonts") if wide else [xref]
    if below and doc.xref_object(below[0]).startswith("["):
        below = [*map(int, re.findall(r"(\d+) 0 R", doc.xref_object(below[0])))]
    holder = below[0] if below else 0
    details = (_refs(doc, holder, "FontDescriptor") or [0])[0] if holder else 0
    program = [
        number
        for key in ("FontFile", "FontFile2", "FontFile3")
        for number in (_refs(doc, details, key) if details else ())
    ]
    table = _refs(doc, xref, "ToUnicode")
    return _Font(
        xref,
        wide,
        bool(holder) and (not wide or coded in ("/Identity-H", "/Identity-V")),
        holder,
        details,
        program[0] if program else 0,
        table[0] if table else 0,
    )


def _refs(doc: pymupdf.Document, xref: int, key: str) -> list[int]:
    return [int(x) for x in re.findall(r"(\d+) 0 R", doc.xref_get_key(xref, key)[1])]


def _linked(doc: pymupdf.Document, path: str) -> tuple[str, str]:
    return doc.xref_get_key(doc.pdf_catalog(), path)


def _text(doc: pymupdf.Document, kind: str, value: str) -> bytes:
    """A value as text, also if it is an object of its own."""
    if kind == "xref":
        value = doc.xref_object(int(value.split()[0]), compressed=True, ascii=True)
    return value.encode("latin-1", "replace")


def inherited(doc: pymupdf.Document, xref: int, key: str) -> str:
    for _ in range(50):
        kind, value = doc.xref_get_key(xref, key)
        if kind != "null":
            return value
        kind, value = doc.xref_get_key(xref, "Parent")
        if kind != "xref":
            break
        xref = int(value.split()[0])
    return "null"


def fonts_of(doc: pymupdf.Document, xref: int) -> str:
    kind, value = doc.xref_get_key(xref, "Resources")
    if kind == "null":
        kind, value = "dict", inherited(doc, xref, "Resources")
    if re.fullmatch(r"\d+ 0 R", value):
        xref, key = int(value.split()[0]), "Font"
    else:
        key = "Resources/Font"
    kind, value = doc.xref_get_key(xref, key)
    if kind == "xref":
        return str(doc.xref_object(int(value.split()[0]), compressed=True))
    return value if kind == "dict" else ""


# ------------------------------------------------------------- what is taken out


def _clean_tables(doc: pymupdf.Document, font: _Font, lost: set[int]) -> bool:
    """Everything beside the font program that says something about these codes."""
    if not font.plain:
        return False
    for key in ("CIDSet", "CharSet") if font.details else ():
        doc.xref_set_key(font.details, key, "null")  # Lists of letters nobody needs
    if font.wide:
        _forget_wide_widths(doc, font, lost)
    else:
        _forget_widths(doc, font, lost)
        _forget_names(doc, font, lost)
    return not font.table or _forget_meanings(doc, font.table, lost)


def _forget_widths(doc: pymupdf.Document, font: _Font, lost: set[int]) -> None:
    widths = _text(doc, *doc.xref_get_key(font.xref, "Widths")).strip(b"[] ").split()
    first = doc.xref_get_key(font.xref, "FirstChar")[1]
    if not first.isdigit() or b"R" in widths:
        return
    for code in lost:
        if 0 <= code - int(first) < len(widths):
            widths[code - int(first)] = b"0"
    doc.xref_set_key(font.xref, "Widths", f"[{b' '.join(widths).decode()}]")


def _forget_wide_widths(doc: pymupdf.Document, font: _Font, lost: set[int]) -> None:
    """The list has two forms: a letter and [the widths from there on], or the first
    and the last letter and one width for all of them."""
    listed = _text(doc, *doc.xref_get_key(font.holder, "W"))
    kept: list[tuple[int, int, bytes]] = []
    numbers: list[bytes] = []
    start = None
    for kind, a, b in tokens(listed[1:-1]):
        word = listed[1:-1][a:b]
        if word == b"[":
            start, numbers = int(numbers[-1]), []
        elif word == b"]" and start is not None:
            kept += [(start + i, start + i, w) for i, w in enumerate(numbers)]
            start, numbers = None, []
        elif kind == "number":
            numbers.append(word)
            if start is None and len(numbers) == 3:
                kept.append((int(numbers[0]), int(numbers[1]), numbers[2]))
                numbers = []
        elif word == b"R":
            return
    out = []
    for first, last, width in kept:
        at = first
        for code in (
            sorted(c for c in lost if first <= c <= last) if last > first else ()
        ):
            out += [f"{at} {code - 1} {width.decode()}"] if code > at else []
            at = code + 1
        if at <= last and not (first == last and first in lost):
            out.append(f"{at} {last} {width.decode()}")
    if kept:
        doc.xref_set_key(font.holder, "W", f"[{' '.join(out)}]")


def _forget_names(doc: pymupdf.Document, font: _Font, lost: set[int]) -> None:
    """The names of the letters in the font, and the drawings of a font that has one
    for each letter."""
    described = _text(doc, *doc.xref_get_key(font.xref, "Encoding"))
    found = re.search(rb"/Differences ?\[([^\[\]]*)\]", described)
    if not found:
        return
    names: dict[int, bytes] = {}
    out, code = [], 0
    for word in re.findall(rb"/[^\s/]*|\d+", found[1]):
        if word[:1] != b"/":
            code = int(word)
            out.append(b" " + word)
            continue
        names[code] = word
        out.append(b"/.notdef" if code in lost else word)
        code += 1
    if lost.isdisjoint(names):
        return
    a, b = found.span(1)
    new = described[:a] + b"".join(out) + described[b:]
    doc.xref_set_key(font.xref, "Encoding", new.decode("latin-1"))
    unused = {names[c] for c in lost & names.keys()}
    unused -= {name for c, name in names.items() if c not in lost}
    drawings = _text(doc, *doc.xref_get_key(font.xref, "CharProcs"))
    if drawings.startswith(b"<<"):
        kept_drawings = [
            f"/{name.decode('latin-1')} {number.decode()} 0 R"
            for name, number in _LINK.findall(drawings)
            if b"/" + name not in unused
        ]
        doc.xref_set_key(font.xref, "CharProcs", f"<<{''.join(kept_drawings)}>>")


_MEANINGS = re.compile(rb"\d+\s*begin(bfchar|bfrange)\b(.*?)end\1", re.DOTALL)
_MAX_MEANINGS = 100_000


def _forget_meanings(doc: pymupdf.Document, table: int, lost: set[int]) -> bool:
    """Which characters the codes stand for."""
    data = doc.xref_stream(table) or b""
    if b"usecmap" in data:
        return False
    parts = [*_MEANINGS.finditer(data)]
    lines: list[tuple[int, bytes]] = []
    for part in parts:
        ranged = part[1] == b"bfrange"
        shape = _RANGE if ranged else _CHAR
        for match in shape.finditer(part[2]):
            code = b"".join(match[1].split())
            first = int(code, 16)
            last = int(b"".join(match[2].split()), 16) if ranged else first
            if last - first > 0xFFFF or len(lines) > _MAX_MEANINGS:
                return False
            if ranged and match[4] is not None:
                texts = re.findall(rb"<([0-9A-Fa-f\s]*)>", match[4])
            else:
                texts = _counted_up(match[3], last - first + 1)
            for i, text in enumerate(texts[: last - first + 1]):
                if first + i not in lost:
                    line = b"<%0*X><%b>" % (len(code), first + i, text)
                    lines.append((first + i, line))
    if not parts:
        return False
    out = [data[: parts[0].start()].rstrip()]
    for i in range(0, len(lines), 100):
        block = lines[i : i + 100]
        out.append(b"%d beginbfchar" % len(block))
        out += [line for _, line in block]
        out.append(b"endbfchar")
    doc.update_stream(table, b"\n".join([*out, data[parts[-1].end() :].lstrip()]))
    return True


_CHAR = re.compile(rb"<([0-9A-Fa-f\s]+)>\s*()<([0-9A-Fa-f\s]*)>")
_RANGE = re.compile(
    rb"<([0-9A-Fa-f\s]+)>\s*<([0-9A-Fa-f\s]+)>\s*"
    rb"(?:<([0-9A-Fa-f\s]*)>|\[([^\[\]]*)\])"
)


def _counted_up(text: bytes, count: int) -> list[bytes]:
    """The characters from this one on. Only the last one of several counts up."""
    text = b"".join(text.split())
    before, last = text[:-4], text[-4:]
    if count == 1 or not last:
        return [text] * count
    start = int(last, 16)
    return [before + b"%0*X" % (len(last), start + i) for i in range(count)]


def _clean_program(
    doc: pymupdf.Document, program: int, codes: dict[int, list[int]]
) -> bool:
    """Empties the outlines that no text uses. What is left has to look the same."""
    if not any(codes.values()):
        for xref in codes:
            for key in ("FontFile", "FontFile2", "FontFile3"):
                doc.xref_set_key(_described(doc, xref).details, key, "null")
        return True
    sample = _Sample(doc, codes)
    looks = sample.pictures()
    old = doc.xref_stream(program)
    new = sample.smaller_program()
    if old is None or new is None or new == old:
        return False
    doc.update_stream(program, new)
    if _Sample(doc, codes).pictures() != looks:
        doc.update_stream(program, old)
        return False
    if doc.xref_get_key(program, "Length1")[0] != "null":
        doc.xref_set_key(program, "Length1", str(len(new)))
    return True


class _Sample:
    """A small document that shows some letters of some fonts, each in its own place."""

    _WIDE, _HIGH, _CELL = 50, 30, 40

    def __init__(self, doc: pymupdf.Document, codes: dict[int, list[int]]) -> None:
        self._doc = pymupdf.open()
        pdf = pymupdf._as_pdf_document(doc)
        held = _mupdf.pdf_new_graft_map(pymupdf._as_pdf_document(self._doc))
        self._pages: list[tuple[int, list[int]]] = []
        self._fonts: list[int] = []
        for xref, shown in codes.items():
            wide = doc.xref_get_key(xref, "Subtype")[1] == "/Type0"
            link = _mupdf.pdf_new_indirect(pdf, xref, 0)
            font = _mupdf.pdf_to_num(_mupdf.pdf_graft_mapped_object(held, link))
            self._fonts.append(font)
            size = self._WIDE * self._HIGH
            for at in range(0, len(shown), size):
                self._add_page(font, shown[at : at + size], 4 if wide else 2)
                self._pages.append((xref, shown[at : at + size]))

    def _add_page(self, font: int, codes: list[int], digits: int) -> None:
        cell = self._CELL
        page = self._doc.new_page(width=self._WIDE * cell, height=self._HIGH * cell)
        lines = [
            f"1 0 0 1 {i % self._WIDE * cell + 10} {i // self._WIDE * cell + 12} Tm "
            f"<{code:0{digits}X}> Tj"
            for i, code in enumerate(codes)
        ]
        contents = self._doc.get_new_xref()
        self._doc.update_object(contents, "<<>>")
        self._doc.update_stream(contents, f"BT /F 20 Tf {' '.join(lines)} ET".encode())
        self._doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
        self._doc.xref_set_key(page.xref, "Resources", f"<</Font<</F {font} 0 R>>>>")

    def pictures(self) -> list[bytes]:
        return [page.get_pixmap(colorspace="gray").digest for page in self._doc]

    def glyphs(self) -> dict[int, dict[int, int]]:
        """For each font the number that each code has inside of the font program."""
        found: dict[int, dict[int, int]] = defaultdict(dict)
        cell = self._CELL
        for page, (xref, codes) in zip(self._doc, self._pages, strict=True):
            for span in page.get_texttrace():
                for _, glyph, (x, y), _ in span["chars"]:
                    row = round((self._HIGH * cell - y - 12) / cell)
                    at = row * self._WIDE + round((x - 10) / cell)
                    if glyph >= 0 and 0 <= at < len(codes):
                        found[xref].setdefault(codes[at], glyph)
        return found

    def smaller_program(self) -> bytes | None:
        pdf = pymupdf._as_pdf_document(self._doc)
        _mupdf.pdf_subset_fonts2(pdf, list(range(self._doc.page_count)))
        program = _described(self._doc, self._fonts[0]).program
        new: bytes | None = self._doc.xref_stream(program)
        return new
