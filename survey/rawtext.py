"""Reads text out of the bytes of a PDF with nothing but zlib. A blunt instrument on purpose.

It follows no page tree, so it also sees old revisions, unused objects, fields,
comments and layers. Every string is decoded with every character table in the file.
"""

import base64
import re
import zlib

from .place import flat

_STREAM = re.compile(rb"stream\r?\n")
_CODES = re.compile(rb"<([0-9A-Fa-f\s]*)>")
_BINARY = re.compile(
    rb"/Image\b|/Length1|/Type1C|/CIDFontType0C|/OpenType|/XRef|/FunctionType"
)
_FONTS = (b"\0\1\0\0", b"true", b"OTTO", b"%!PS")
_ESCAPES = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}


def unpack(head, body):
    """One stream without its filters. Pictures and unknown filters come back as they are."""
    if b"ASCII85Decode" in head or b"/A85" in head:
        try:
            body = base64.a85decode(body.split(b"~>")[0].strip().removeprefix(b"<~"))
        except ValueError:
            return body
    if b"ASCIIHexDecode" in head:
        body = bytes.fromhex(
            re.sub(rb"[^0-9A-Fa-f]", b"", body.split(b">")[0]).decode()
        )
    if b"FlateDecode" in head or b"/Fl" in head:
        try:
            return zlib.decompressobj().decompress(body)
        except zlib.error:
            return body
    return body


def streams(data):
    for found in _STREAM.finditer(data):
        end = data.find(b"endstream", found.end())
        start = data.rfind(b" obj", 0, found.start())
        head = data[max(start, found.start() - 4000) : found.start()]
        yield head, unpack(head, data[found.end() : end if end > 0 else len(data)])


def _number(code):
    digits = re.sub(rb"\s", b"", code).decode()
    return bytes.fromhex(digits.zfill(len(digits) + len(digits) % 2))


def _letters(code):
    return _number(code).decode("utf-16-be", errors="replace")


def tables(parts):
    """Every character table: code bytes to text."""
    for part in parts:
        if b"begincmap" not in part:
            continue
        table = {}
        for block in re.findall(rb"beginbfchar(.*?)endbfchar", part, re.DOTALL):
            codes = _CODES.findall(block)
            table |= {_number(a): _letters(b) for a, b in zip(codes[::2], codes[1::2], strict=False)}  # fmt: skip
        for block in re.findall(rb"beginbfrange(.*?)endbfrange", part, re.DOTALL):
            for low, high, to in re.findall(
                rb"<([0-9A-Fa-f\s]+)>\s*<([0-9A-Fa-f\s]+)>\s*(<[^>]*>|\[.*?\])",
                block,
                re.DOTALL,
            ):
                low, high = _number(low), _number(high)
                first, last = int.from_bytes(low), int.from_bytes(high)
                many = [_letters(c) for c in _CODES.findall(to)]
                for n in range(min(last - first + 1, 65536)):
                    if to[:1] == b"[":
                        letters = many[n] if n < len(many) else ""
                    else:
                        letters = many[0][:-1] + chr(min(ord(many[0][-1]) + n, 0x10FFFF)) if many[0] else ""  # fmt: skip
                    table[(first + n).to_bytes(len(low))] = letters
        if table:
            yield table


_NEXT = re.compile(rb"[(<]")
_INSIDE = re.compile(rb"\\.|[()]", re.DOTALL)
_HEX = re.compile(rb"<[0-9A-Fa-f\s]*>")


def _unescape(raw):
    def one(m):
        c = m[1]
        if c[:1] in b"01234567":
            return bytes([int(c, 8) & 255])
        return b"" if c in b"\r\n" else _ESCAPES.get(c, c)

    return re.sub(rb"\\([0-7]{1,3}|.)", one, raw, flags=re.DOTALL)


def _closing(part, at):
    """Where the string that opens at `at` ends. Brackets inside may be nested."""
    depth = 0
    for m in _INSIDE.finditer(part, at):
        depth += {b"(": 1, b")": -1}.get(m[0], 0)
        if depth == 0:
            return m.end()
    return len(part)


def strings(part):
    """All strings of a part, one after the other, whatever they are for."""
    out, at = [], 0
    while found := _NEXT.search(part, at):
        at = found.start()
        if found[0] == b"(":
            end = _closing(part, at)
            out.append(_unescape(part[at + 1 : end - 1]))
            at = end
        elif code := _HEX.match(part, at):
            digits = re.sub(rb"\s", b"", code[0][1:-1])
            out.append(bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode()))
            at = code.end()
        else:
            at += 1
    return out


def everything(data):
    """Every reading of every string, as one searchable text without spaces."""
    frame = re.sub(rb"stream\r?\n.*?endstream", b" ", data, flags=re.DOTALL)
    parts = [frame] + [body for head, body in streams(data) if not _BINARY.search(head)]
    decoders, seen = [], set()
    for table in tables(parts):
        key = tuple(sorted(table.items()))
        if key not in seen:
            seen.add(key)
            decoders.append(table)
    out = []
    for part in parts:
        if b"begincmap" in part or part[:4] in _FONTS:
            continue
        found = strings(part)
        joined = b"".join(found)
        out.append(joined.decode("cp1252", errors="replace"))
        out += [
            s.decode("utf-16", errors="replace")
            for s in found
            if s[:2] in (b"\xfe\xff", b"\xff\xfe")
        ]
        for table in decoders:
            size = max(len(k) for k in table)
            out.append(
                "".join(
                    table.get(s[i : i + size], "")
                    for s in found
                    for i in range(0, len(s), size)
                )
            )
        out.append(part.decode("utf-8", errors="replace"))
    return flat("\n".join(out))


def holds(text, word):
    """Right to left text may be stored either way round."""
    word = flat(word)
    return word in text or word[::-1] in text
