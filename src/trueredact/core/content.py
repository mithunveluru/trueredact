"""Just enough PDF syntax to read and rewrite a content stream. No PyMuPDF.

Used by the fixed copy only. Everything it changes is checked afterwards on the
finished page, so a stream this module gets wrong ends as "needs a manual fix".
"""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from .words import BLOCKS

_TOKEN = re.compile(
    rb"(?P<gap>[\x00\t\n\f\r ]+|%[^\r\n]*)"
    rb"|(?P<hex><[0-9A-Fa-f\x00\t\n\f\r ]*>)"
    rb"|(?P<mark><<|>>|[\[\]{}<>)])"
    rb"|(?P<string>\()"
    rb"|(?P<name>/[^\x00\t\n\f\r ()<>\[\]{}/%]*)"
    rb"|(?P<number>[+-]*(?:\d+\.?\d*|\.\d+))"
    rb"|(?P<word>[^\x00\t\n\f\r ()<>\[\]{}/%]+)"
)
_IN_STRING = re.compile(rb"\\.|[()]", re.DOTALL)
_ESCAPE = re.compile(rb"\\([0-7]{1,3}|\r\n|.)", re.DOTALL)
_ESCAPES = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}
_IMAGE_END = re.compile(rb"[\x00\t\n\f\r ]EI(?=[\x00\t\n\f\r /<\[(]|$)")

Token = tuple[str, int, int]
"""Kind, start and end."""


def tokens(data: bytes, at: int = 0) -> Iterator[Token]:
    size = len(data)
    while at < size:
        match = _TOKEN.match(data, at)
        if match is None:
            at += 1
            continue
        kind, start, at = match.lastgroup or "", at, match.end()
        if kind == "gap":
            continue
        if kind == "string":
            depth = 1
            while depth:
                inner = _IN_STRING.search(data, at)
                if inner is None:
                    at = size
                    break
                at = inner.end()
                depth += {b"(": 1, b")": -1}.get(inner.group(), 0)
        yield kind, start, at
        if kind == "word" and data[start:at] == b"ID":
            end = _IMAGE_END.search(data, at)
            at = end.start() if end else size


def string_value(raw: bytes) -> bytes:
    """The bytes a string token stands for."""
    if raw[:1] == b"<":
        digits = re.sub(rb"[^0-9A-Fa-f]", b"", raw)
        return bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode())

    def plain(match: re.Match[bytes]) -> bytes:
        code = match.group(1)
        if code[:1] in b"01234567":
            return bytes([int(code, 8) & 255])
        return b"" if code in (b"\r\n", b"\r", b"\n") else _ESCAPES.get(code, code)

    return _ESCAPE.sub(plain, raw[1:-1])


_DELICATE = re.compile(rb"T\*|TL|['\"]")


def explicit(data: bytes) -> bytes:
    """The same stream, written so that MuPDF 1.28 rewrites it without damage.

    It forgets the line height (TL) and replaces Td by TD, which sets another one.
    Lines shown with ', " or T* then land in the wrong place, some of them outside
    the page. Plain moves have nothing to forget.
    """
    if not _DELICATE.search(data):
        return data
    out: list[bytes] = []
    done = 0
    height, saved = 0.0, []
    operands: list[Token] = []

    def number(index: int) -> float:
        _, start, end = operands[index]
        return float(re.sub(rb"^[+-]*(?=[+-])", b"", data[start:end]))

    for token in tokens(data):
        kind, start, end = token
        if kind != "word" or data[start:end] in (b"true", b"false", b"null"):
            operands.append(token)
            continue
        word = data[start:end]
        first = operands[0][1] if operands else start
        new = None
        if word == b"q":
            saved.append(height)
        elif word == b"Q":
            height = saved.pop() if saved else height
        elif word == b"TL" and operands:
            height, new = number(-1), b""
        elif word == b"TD" and operands:
            height = -number(-1)
        elif word == b"T*":
            new = b"0 %.6f Td" % -height
        elif word == b"'" and operands:
            shown = data[operands[-1][1] : operands[-1][2]]
            new = b"0 %.6f Td %b Tj" % (-height, shown)
        elif word == b'"' and len(operands) >= 3:
            wide, tight, shown = (data[a:b] for _, a, b in operands[-3:])
            new = b"%b Tw %b Tc 0 %.6f Td %b Tj" % (wide, tight, -height, shown)
        if new is not None:
            out += [data[done:first], b" ", new, b" "]
            done = end
        operands = []
    return b"".join([*out, data[done:]])


_SETTINGS = frozenset(
    b"/Registry /Ordering /CharSet /Panose /DA /ID /Lang /CreationDate /ModDate "
    b"/LastModified /M /O /U /OE /UE /Perms /Cert /ByteRange /Lookup".split()
)
"""Their values are settings for programs. A change would break a font or a colour."""


def rewrite_strings(described: bytes, change: Callable[[str], str | None]) -> bytes:
    """An object with some of its text values replaced. `change` gives the new text,
    or None to leave a value alone."""
    out: list[bytes] = []
    done = 0
    key = b""
    for kind, start, end in tokens(described):
        if kind == "name":
            key = described[start:end]
        if kind not in ("string", "hex") or key in _SETTINGS:
            continue
        address = key == b"/URI"
        for text, encode in string_readings(string_value(described[start:end])):
            new = change(text)
            if new is not None:
                if address:
                    new = new.replace(BLOCKS, "___")
                out += [described[done:start], b"<", encode(new, address), b">"]
                done = end
                break
    return b"".join([*out, described[done:]])


_HASH = re.compile(rb"#([0-9A-Fa-f]{2})")


def name_bytes(raw: bytes) -> bytes:
    return _HASH.sub(lambda match: bytes.fromhex(match[1].decode()), raw[1:])


def name_value(raw: bytes) -> str:
    """A PDF name as people would read it."""
    value = name_bytes(raw)
    try:
        return value.decode()
    except UnicodeDecodeError:
        return value.decode("latin-1")


def rename_targets(described: bytes, names: dict[str, bytes]) -> bytes:
    """An object in which links and actions point to places by their new names."""
    out: list[bytes] = []
    done = 0
    key = b""
    for kind, start, end in tokens(described):
        word = described[start:end]
        if kind == "name" and key in (b"/Dest", b"/D"):
            new = names.get(name_value(word))
            if new is not None:
                out += [described[done:start], new]
                done = end
        key = word
    return b"".join([*out, described[done:]])


_WITH_TEXT = re.compile(rb"<<(?=[^<>]*[(<])")
"""The start of every dictionary that can hold a text, and of a few that do not."""


def rewrite_properties(data: bytes, change: Callable[[str], str | None]) -> bytes:
    """A content stream with some of the texts in its marks replaced, as in
    `rewrite_strings`. Text that is painted is left alone."""
    out: list[bytes] = []
    done = looked = 0
    for match in _WITH_TEXT.finditer(data):
        if match.start() < looked:
            continue
        depth, end, marks = 0, 0, False
        for kind, start, stop in tokens(data, match.start()):
            looked = stop
            word = data[start:stop]
            if kind == "mark" and word in (b"<<", b">>"):
                depth += 1 if word == b"<<" else -1
                end = end or (0 if depth else stop)
            elif kind == "word" and word not in (b"true", b"false", b"null", b"R"):
                marks = word in (b"BDC", b"DP")
                break
            elif end:
                break
        if end and marks:
            new = rewrite_strings(data[match.start() : end], change)
            out += [data[done : match.start()], new]
            done = end
    return b"".join([*out, data[done:]])


_PDF_LETTERS = str.maketrans(
    dict(
        zip(
            [*range(0x18, 0x20), *range(0x80, 0x9F), 0xA0],
            "\u02d8\u02c7\u02c6\u02d9\u02dd\u02db\u02da\u02dc\u2022\u2020\u2021\u2026\u2014"
            "\u2013\u0192\u2044\u2039\u203a\u2212\u2030\u201e\u201c\u201d\u2018\u2019\u201a"
            "\u2122\ufb01\ufb02\u0141\u0152\u0160\u0178\u017d\u0131\u0142\u0153\u0161\u017e"
            "\u20ac",
            strict=True,
        )
    )
)
"""Where the PDF way of writing a text without a mark differs from Latin-1."""
_PDF_BYTES = {ord(letter): byte for byte, letter in _PDF_LETTERS.items()}

_OLD_CODES = (
    *("cp1252", "cp1250", "iso8859-2", "cp1251", "koi8-r", "cp1253", "cp1254"),
    *("cp1255", "cp1256", "cp1257", "cp1258", "cp874", "cp932", "euc_jp", "gbk"),
    *("big5", "euc_kr"),
)
"""Programs wrote texts and addresses as their own computer did, and no mark says so."""

_PDF = "pdf"
_WIDE_CODES = ("utf-16-be", "utf-16-le")


def _encoded(text: str, code: str, errors: str, blocks: str = "???") -> bytes:
    if code == _PDF:
        return text.translate(_PDF_BYTES).replace(BLOCKS, blocks).encode("latin-1")
    return text.replace(BLOCKS, blocks).encode(code, errors)


Reading = tuple[str, Callable[[str, bool], bytes]]
"""A text, and how to write a changed one: as hex for a string. True keeps the way it
was written, which an address needs."""


def _unmarked(value: bytes) -> Iterator[tuple[str, str, str]]:
    """Text, code and error rule for each way to read bytes that are not only ASCII.
    None of them loses a byte, so the rest of a changed text stays as it was."""
    yield value.decode("latin-1").translate(_PDF_LETTERS), _PDF, "strict"
    for code in ("utf-8", *_OLD_CODES):
        text = value.decode(code, "surrogateescape")
        if text.encode(code, "surrogateescape") == value:
            yield text, code, "surrogateescape"


def string_readings(value: bytes) -> Iterator[Reading]:
    """Every way in which programs may have meant a text value."""

    def marked(text: str, address: bool) -> bytes:
        if address:
            return _encoded(text, _PDF, "strict").hex().encode()
        return encode_text(text)[1:-1]

    if value[:2] in (b"\xfe\xff", b"\xff\xfe") or value[:3] == b"\xef\xbb\xbf":
        yield decode_text(value), lambda text, _: encode_text(text)[1:-1]
        return
    yield decode_text(value), marked
    if not value.isascii():
        for text, code, errors in _unmarked(value):
            yield text, _writer(code, errors)
    if len(value) >= 4:
        whole = len(value) // 2 * 2
        for code in _WIDE_CODES:
            text = value[:whole].decode(code, "surrogatepass")
            yield text, _writer(code, "surrogatepass", after=value[whole:])


def _writer(code: str, errors: str, after: bytes = b"") -> Callable[[str, bool], bytes]:
    def write(text: str, address: bool) -> bytes:
        return (_encoded(text, code, errors) + after).hex().encode()

    return write


def stream_readings(data: bytes) -> list[tuple[str, Callable[[str], bytes]]]:
    """The same for a whole stream. Binary data is read as text too, because a name in
    it is still a name."""
    if data[:2] in (b"\xfe\xff", b"\xff\xfe"):
        try:
            return [(data.decode("utf-16"), lambda text: text.encode("utf-16"))]
        except UnicodeDecodeError:
            pass
    ways: list[tuple[str, str, str, int, int]] = []
    size = len(data)
    try:
        ways.append((data.decode(), "utf-8", "strict", 0, size))
    except UnicodeDecodeError:
        ways.append((data.decode("latin-1"), "latin-1", "strict", 0, size))
        text = data.decode("utf-8", "surrogateescape")
        ways.append((text, "utf-8", "surrogateescape", 0, size))
        if b"\0" not in data:
            ways += [(*way, 0, size) for way in _unmarked(data)]
    if b"\0" in data:
        for start in (0, 1):
            end = start + (size - start) // 2 * 2
            for code in _WIDE_CODES:
                text = data[start:end].decode(code, "surrogatepass")
                ways.append((text, code, "surrogatepass", start, end))

    def writer(code: str, errors: str, start: int, end: int) -> Callable[[str], bytes]:
        blocks = BLOCKS if code == "utf-8" and errors == "strict" else "???"

        def write(text: str) -> bytes:
            return data[:start] + _encoded(text, code, errors, blocks) + data[end:]

        return write

    return [(text, writer(code, errors, a, b)) for text, code, errors, a, b in ways]


def decode_text(value: bytes) -> str:
    """A text value as people read it: UTF-16 or UTF-8 if marked so, else bytes."""
    if value[:2] == b"\xfe\xff":
        return value[2:].decode("utf-16-be", "replace")
    if value[:2] == b"\xff\xfe":
        return value[2:].decode("utf-16-le", "replace")
    if value[:3] == b"\xef\xbb\xbf":
        return value[3:].decode("utf-8", "replace")
    return value.decode("latin-1").translate(_PDF_LETTERS)


def encode_text(text: str) -> bytes:
    return b"<feff" + text.encode("utf-16-be", "replace").hex().encode() + b">"


@dataclass(slots=True)
class Marked:
    """One marked stretch of content, like a word with its own description."""

    stream: int
    """Number of the stream object it is written in, 0 for the page itself."""
    start: int
    end: int
    """Where its properties are."""
    mcid: int | None
    name: str = ""
    """Of its properties, if they are kept with the resources of the stream."""
    label: tuple = ()
    """Its tag and properties, the same however they are written."""
    shown: bytearray = field(default_factory=bytearray)

    @property
    def key(self) -> tuple:
        return self.label, bytes(self.shown)


_MCID = re.compile(rb"/MCID\s+(\d+)")
DESCRIPTIONS = ("ActualText", "Alt", "E")
"""What a screen reader says instead of the letters: the text itself, a description,
and the long form of an abbreviation."""


def _plain(kind: str, raw: bytes) -> object:
    if kind in ("string", "hex"):
        return string_value(raw)
    try:
        return float(raw) if kind == "number" else raw
    except ValueError:
        return raw


def marked_stretches(
    data: bytes,
    number: int,
    form: Callable[[int, bytes], tuple[int, bytes] | None],
    found: list[Marked] | None = None,
    around: tuple[Marked, ...] = (),
) -> list[Marked]:
    """Every marked stretch in the order it is painted, with the codes it shows.

    `form` gives the number and content of a drawing called by name in a stream.
    """
    found = [] if found is None else found
    opened: list[Marked] = []
    operands: list[Token] = []
    for token in tokens(data):
        kind, start, end = token
        if kind != "word":
            operands.append(token)
            continue
        word = data[start:end]
        if word in (b"BMC", b"BDC"):
            first = operands[1][1] if len(operands) > 1 else start
            mcid = _MCID.search(data, first, start)
            named = word == b"BDC" and len(operands) == 2 and operands[1][0] == "name"
            mark = Marked(
                number,
                first,
                start,
                int(mcid[1]) if mcid else None,
                data[operands[1][1] + 1 : operands[1][2]].decode("latin-1")
                if named
                else "",
                tuple(_plain(kind, data[a:b]) for kind, a, b in operands),
            )
            found.append(mark)
            opened.append(mark)
        elif word == b"EMC" and opened:
            opened.pop()
        elif word in (b"Tj", b"TJ", b"'", b'"'):
            shown = b"".join(
                string_value(data[a:b])
                for kind, a, b in operands
                if kind in ("string", "hex")
            )
            for mark in (*around, *opened):
                mark.shown += shown
        elif word == b"Do" and operands and len(around) < 200:
            inner = form(number, data[operands[-1][1] + 1 : operands[-1][2]])
            if inner is not None:
                marked_stretches(inner[1], inner[0], form, found, (*around, *opened))
        operands = []
    return found


def without_descriptions(data: bytes, marks: list[Marked]) -> bytes:
    """The stream without what a screen reader would say for these stretches."""
    keys = {b"/" + key.encode() for key in DESCRIPTIONS}
    out: list[bytes] = []
    done = 0
    for mark in sorted(marks, key=lambda m: m.start):
        key = None
        for kind, start, end in tokens(data[mark.start : mark.end]):
            if key is not None and kind in ("string", "hex"):
                out.append(data[done : mark.start + key])
                done = mark.start + end
            named = kind == "name" and data[mark.start + start : mark.start + end]
            key = start if named in keys else None
    return b"".join([*out, data[done:]])
