"""Just enough PDF syntax to read and rewrite a content stream. No PyMuPDF.

Used by the fixed copy only. Everything it changes is checked afterwards on the
finished page, so a stream this module gets wrong ends as "needs a manual fix".
"""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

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
        new = change(decode_text(string_value(described[start:end])))
        if new is not None:
            out += [described[done:start], encode_text(new)]
            done = end
    return b"".join([*out, described[done:]])


_HASH = re.compile(rb"#([0-9A-Fa-f]{2})")


def name_value(raw: bytes) -> str:
    """A PDF name as people would read it."""
    value = _HASH.sub(lambda match: bytes.fromhex(match[1].decode()), raw[1:])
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


def decode_text(value: bytes) -> str:
    """A text value as people read it: UTF-16 or UTF-8 if marked so, else bytes."""
    if value[:2] == b"\xfe\xff":
        return value[2:].decode("utf-16-be", "replace")
    if value[:2] == b"\xff\xfe":
        return value[2:].decode("utf-16-le", "replace")
    if value[:3] == b"\xef\xbb\xbf":
        return value[3:].decode("utf-8", "replace")
    return value.decode("latin-1")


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
