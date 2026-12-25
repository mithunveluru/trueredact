"""Just enough PDF syntax to read and rewrite a content stream. No PyMuPDF.

Used by the fixed copy only. Everything it changes is checked afterwards on the
finished page, so a stream this module gets wrong ends as "needs a manual fix".
"""

import re
from collections.abc import Iterator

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


def tokens(data: bytes) -> Iterator[Token]:
    at, size = 0, len(data)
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
