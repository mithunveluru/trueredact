"""Is any removed word still in the finished file? A second opinion.

The removal in fixer.py knows how to take a word out. This module only looks, and it
does so in a cruder way of its own: every text, name, comment and stream is read in all
the ways it may be meant, joined into one long text, and searched with one expression
per word that lets any signs stand between the letters. So a gap in one of the two shows
in the other. Only the definition of what a removed word is and the list in `exempt`
are shared.
"""

import base64
import binascii
import html
import re
import unicodedata
from collections.abc import Iterable, Iterator
from urllib.parse import unquote

import pymupdf
import pymupdf.mupdf as _mupdf

from . import exempt
from .words import Secret

_WALL = " \u0298 "
"""Between two texts. A letter that no expression for a word can step over."""

_CODES = (
    *("utf-8", "cp1252", "cp1250", "iso8859-2", "cp1251", "koi8-r", "cp1253"),
    *("cp1254", "cp1255", "cp1256", "cp1257", "cp1258", "cp874", "cp932", "euc_jp"),
    *("gbk", "big5", "euc_kr", "mac_roman"),
)
_PDF_EXTRA = bytes(range(0x18, 0x20)) + bytes(range(0x80, 0xA1))
_PDF_LETTERS = "˘ˇˆ˙˝˛˚˜•†‡…—–ƒ⁄‹›−‰„“”‘’‚™ﬁﬂŁŒŠŸŽıłœšž\ufffd€"
_PDF_TABLE = {code: _PDF_LETTERS[i] for i, code in enumerate(_PDF_EXTRA)}

_VALUE = re.compile(
    rb"/(?P<name>[^\s\0/()<>\[\]{}%]+)|\((?P<text>(?:[^\\()]|\\.)*)\)"
    rb"|(?<!<)<(?P<hex>[0-9A-Fa-f\s]*)>",
    re.DOTALL,
)
_PALETTE = re.compile(
    rb"/Indexed\s*(?:/\w++|\[[^\[\]]*\]|\d+ \d+ R)\s*\d++\s*"
    rb"(?:\((?:[^\\()]|\\.)*\)|<[0-9A-Fa-f\s]*>)",
    re.DOTALL,
)
_LETTER_LISTS = re.compile(rb"/Differences\s*\[[^\[\]]*\]|/CharProcs\s*<<[^<>]*>>")
_FACE_KEYS = (b"/BaseFont", b"/FontName", b"/FontFamily")
_NOT_READ = re.compile(
    rb"/Subtype\s*/(?:Image|Type1C|CIDFontType0C|OpenType)\b|/Length1 |/EmbeddedFile\b"
    rb"|/FunctionType [023]|/ShadingType|/Type\s*/(?:ObjStm|XRef)\b"
)
"""Pictures, fonts, attached files, tables of numbers. They are named to the user as not
checked, or hold no text."""
_NUMBERS_ONLY = re.compile(
    rb"/(?:FontFile[23]?|ICCBased|DestOutputProfile)\s*(\d+) 0 R"
)
_PAINTS = re.compile(rb"/Subtype\s*/Form\b|/PatternType|/FunctionType 4")

_PAINTED = re.compile(
    rb"\[(?:[^\[\]()\\]|\((?:[^\\()]|\\.)*+\))*+\]\s*TJ|\((?:[^\\()]|\\.)*+\)\s*(?:Tj|'|\")"
    rb"|<[0-9A-Fa-f\s]*+>\s*(?:Tj|'|\")|(?P<escaped>\\.)",
    re.DOTALL,
)
_SAID = re.compile(
    rb"(?P<comment>%[^\r\n]*)|/(?P<name>[^\s\0/()<>\[\]{}%]+)"
    rb"|\((?P<text>(?:[^\\()]|\\.)*+)(?:\)|\Z)|(?<!<)<(?P<hex>[0-9A-Fa-f\s]*+)>"
    rb"|\\.",
    re.DOTALL,
)
"""Both pass over what is escaped. In a text without an end the search would begin anew
at each escaped bracket."""
_PICTURE = re.compile(rb"\sID\s")
_PICTURE_END = re.compile(rb"\sEI(?=\s|$)")

_LETTER_SIGNS = "".join(
    chr(c) for c in range(0x900, 0x10A0) if unicodedata.category(chr(c))[0] == "M"
)
"""Vowels of Indian and other scripts. A word does not end before one."""
_LOOSE = re.compile(
    "[\u0300-\u036f\u0591-\u05bd\u0610-\u061a\u0640\u064b-\u065f\u0670]"
)
_SIGNS = re.compile(r"[\W_]+")
_AS_TYPED = dict(
    zip(
        "øłđðħıŧŋæœþ",
        ("o", "l", "d", "d", "h", "i", "t", "n", "ae", "oe", "th"),
        strict=True,
    )
)
_TYPED = re.compile("[øłđðħıŧŋæœþ]")
"""Letters with a stroke and the like, as they are typed without them."""
_CAMEL = re.compile(
    r"(?<=[a-z\u00df-\u00f6\u00f8-\u00ff])(?=[A-Z\u00c0-\u00d6\u00d8-\u00de])"
)
_TO_DIGIT = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])")
_FULL_WIDTH = re.compile("[\u1100-\u11ff\u2e80-\ud7ff\uf900-\uffef]|[^\x00-\uffff]")

_MAY_BE_CODED = re.compile(r"[&%\\#=]|xn--", re.IGNORECASE)
_BASE64 = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/_-]{12,}={0,2}")
_BASE64_LETTERS = 5
"""Every long word could be base64, and what comes out is then chance."""

_TOGETHER = 50_000
_BINARY = re.compile(r"[\x00-\x08\x0e-\x1f]")

Found = tuple[Secret, str]


def left_in(doc: pymupdf.Document, secrets: Iterable[Secret]) -> list[Found]:
    """The words that are still in the file, each with the first place it is in."""
    search = _Search(secrets)
    if not search.wanted:
        return []
    # Many small texts are looked at together, because one by one takes much longer
    waiting: dict[str, list[tuple[str, list[str]]]] = {}
    sizes: dict[str, int] = {}
    for place, texts, kind in _everything(doc):
        if kind == "raw" and any(_BINARY.search(text) for text in texts):
            search.look(place, texts, kind)
            continue
        waiting.setdefault(kind, []).append((place, texts))
        sizes[kind] = sizes.get(kind, 0) + sum(map(len, texts))
        if sizes[kind] > _TOGETHER:
            search.look_at_all(waiting.pop(kind), kind)
            sizes[kind] = 0
    for kind, parts in waiting.items():
        search.look_at_all(parts, kind)
    return list(search.found.items())


def holding(values: list[bytes], secrets: list[Secret]) -> list[bytes]:
    """Those of the values that have one of the words in them, each read on its own."""
    search = _Search(secrets)
    search.look("", [way for value in values for way in _ways(value)], "value")
    if not search.found or len(values) < 2:
        return values if search.found else []
    middle = len(values) // 2
    return holding(values[:middle], secrets) + holding(values[middle:], secrets)


# ------------------------------------------------------------------ what there is


def _everything(doc: pymupdf.Document) -> Iterator[tuple[str, list[str], str]]:
    """Place, the texts that are there, and what kind they are: value, name, palette,
    face, or raw for a whole stream."""
    pdf = pymupdf._as_pdf_document(doc)
    objects = {-1: _described(doc, -1)}
    for xref in range(1, doc.xref_length()):
        if _mupdf.pdf_object_exists(pdf, xref):
            objects[xref] = _described(doc, xref)
    key = re.search(rb"/Encrypt (\d+) 0 R", objects[-1])
    if key:
        objects.pop(int(key[1]), None)  # The keys of the file, 32 random bytes each
    elif b"/Encrypt" in objects[-1]:
        objects[-1] = _KEYS.sub(_without_key, objects[-1])
    numbers_only: set[int] = set()
    letters: set[int] = set()
    lists: set[int] = set()
    for raw in objects.values():
        numbers_only.update(map(int, _NUMBERS_ONLY.findall(raw)))
        lists.update(map(int, re.findall(rb"/CharProcs\s*(\d+) 0 R", raw)))
        for own in re.findall(rb"/CharProcs\s*<<([^<>]*)>>", raw):
            letters.update(map(int, re.findall(rb"(\d+) 0 R", own)))
    for xref in lists & objects.keys():
        letters.update(map(int, re.findall(rb"(\d+) 0 R", objects[xref])))
    paints = {xref for page in doc for xref in page.get_contents()} | letters
    for page in doc:
        # Read as one, because a text may begin in one part and end in the next
        yield from _drawing(f"page {(page.number or 0) + 1}", page.read_contents())
    for xref, raw in objects.items():
        place = f"object {xref}" if xref > 0 else "the end of the file"
        yield from _values(place, raw, xref in lists)
        if xref < 0 or not doc.xref_is_stream(xref) or _NOT_READ.search(raw):
            continue
        if xref in numbers_only:
            continue
        data = doc.xref_stream(xref) or b""
        if xref in paints or _PAINTS.search(raw):
            yield from _drawing(place, data)
        else:
            yield place, list(_ways(data)), "raw"


_KEYS = re.compile(rb"/(?:O|U|OE|UE|Perms) ?<([0-9A-Fa-f]{32,96})>")


def _without_key(match: re.Match[bytes]) -> bytes:
    """Random bytes spell short names by chance. A key that is plain text is no key."""
    return match[0] if bytes.fromhex(match[1].decode()).isascii() else b""


def _described(doc: pymupdf.Document, xref: int) -> bytes:
    return doc.xref_object(xref, compressed=True, ascii=True).encode(
        "latin-1", "replace"
    )


def _values(
    place: str, raw: bytes, is_list: bool
) -> Iterator[tuple[str, list[str], str]]:
    kinds: dict[str, list[str]] = {"value": [], "name": [], "state": [], "face": []}
    colours = [m[0] for m in _PALETTE.finditer(raw)] if b"/Indexed" in raw else []
    if colours:
        raw = _PALETTE.sub(b" ", raw)
        found = [v for part in colours for v in _VALUE.finditer(part) if not v["name"]]
        yield place, [way for v in found for way in _ways(_bytes(v))], "palette"
    if b"/Differences" in raw or b"/CharProcs" in raw:
        raw = _LETTER_LISTS.sub(b" ", raw)
    key = b""
    for value in _VALUE.finditer(raw):
        if value["name"] is None:
            content = _bytes(value)
            if key in exempt.DATE_KEYS and exempt.DATE.fullmatch(content):
                continue
            if key in (b"/Registry", b"/Ordering") and content in exempt.COLLECTIONS:
                continue
            kinds["face" if key in _FACE_KEYS else "value"] += _ways(content)
            continue
        name = _unhashed(value["name"])
        kind = (
            "face" if key in _FACE_KEYS else "state" if key in exempt.CHOSEN else "name"
        )
        if not is_list:
            kinds[kind] += _ways(name)
        key = b"/" + name
    for kind, texts in kinds.items():
        if texts:
            yield place, texts, kind


def _drawing(place: str, data: bytes) -> Iterator[tuple[str, list[str], str]]:
    """What a content stream says without painting it."""
    parts, done = [], 0
    while picture := _PICTURE.search(data, done):
        end = _PICTURE_END.search(data, picture.end())
        if end is None:
            break
        parts.append(data[done : picture.start()])
        done = end.end()
    rest = _PAINTED.sub(
        lambda match: match["escaped"] or b" ", b"\n".join([*parts, data[done:]])
    )
    said: list[str] = []
    names: set[bytes] = set()
    for match in _SAID.finditer(rest):
        if match["name"]:
            names.add(_unhashed(match["name"]))
        elif match["comment"]:
            said += _ways(match["comment"][1:])
        elif match["text"] is not None or match["hex"] is not None:
            said += _ways(_bytes(match))
    yield place, said, "value"
    yield place, [way for name in names for way in _ways(name)], "name"


def _bytes(match: re.Match[bytes]) -> bytes:
    if match["hex"] is not None:
        digits = b"".join(match["hex"].split()).decode()
        return bytes.fromhex(digits + "0" * (len(digits) % 2))
    return re.sub(
        rb"\\(?:([0-7]{1,3})|(\r\n|.))",
        lambda m: bytes([int(m[1], 8) & 255]) if m[1] else _escaped(m[2]),
        match["text"],
        flags=re.DOTALL,
    )


def _escaped(sign: bytes) -> bytes:
    known = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}
    return b"" if sign in (b"\n", b"\r", b"\r\n") else known.get(sign, sign)


def _unhashed(name: bytes) -> bytes:
    return re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes.fromhex(m[1].decode()), name)


def _ways(data: bytes) -> Iterator[str]:
    """The text these bytes may stand for, in every way of writing."""
    if data[:2] in (b"\xfe\xff", b"\xff\xfe"):
        code = "utf-16-be" if data[0] == 0xFE else "utf-16-le"
        yield data[2:].decode(code, "replace")
        return
    if data.isascii():
        yield data.decode("ascii")
    elif len(data) > 200 and _is_utf8(data):
        yield data.decode()  # That long, it is no other code by chance
    else:
        yield data.decode("latin-1").translate(_PDF_TABLE)
        binary = b"\0" in data and len(data) > 1000
        for code in _CODES[:1] if binary else _CODES:
            yield data.decode(code, "replace")
    if len(data) >= 4 and (b"\0" in data or len(data) < 1000):
        for code in ("utf-16-be", "utf-16-le"):
            for start in (0, 1) if b"\0" in data else (0,):
                yield data[start:].decode(code, "replace")


def _is_utf8(data: bytes) -> bool:
    try:
        data.decode()
    except UnicodeDecodeError:
        return False
    return True


# ---------------------------------------------------------------- looking for words


def _uncoded(text: str) -> Iterator[str]:
    """The text with the codes of XML, addresses, scripts and mail read."""
    if _MAY_BE_CODED.search(text):
        once = html.unescape(html.unescape(text))
        for code in ("utf-8", "latin-1"):
            yield unquote(unquote(once, code, "replace"), code, "replace")
        yield re.sub(r"(?:%u|\\u\{?)([0-9A-Fa-f]{4,6})\}?", _sign, once)
        for mark in (r"\\x", "#", "="):
            yield re.sub(rf"(?:{mark}[0-9A-Fa-f]{{2}})+", _signs, once)
        yield re.sub(r"(?:\\[0-3][0-7]{2})+", _octal, once)
        yield re.sub(r"xn--([a-z0-9-]{1,59})", _host, once, flags=re.IGNORECASE)
        yield re.sub(r"\\(.)", r"\1", once)


def _sign(match: re.Match[str]) -> str:
    number = int(match[1], 16)
    return chr(number) if number < 0x110000 else " "


def _signs(match: re.Match[str]) -> str:
    digits = re.sub(r"\\x|[#=]", "", match[0])
    return _text_of(bytes.fromhex(digits))


def _octal(match: re.Match[str]) -> str:
    return _text_of(bytes(int(n, 8) for n in match[0][1:].split("\\")))


def _host(match: re.Match[str]) -> str:
    try:
        return match[1].encode("ascii").decode("punycode")
    except (UnicodeError, ValueError):
        return match[0]


def _text_of(data: bytes) -> str:
    try:
        return data.decode()
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _from_base64(text: str) -> Iterator[str]:
    for match in _BASE64.finditer(text):
        letters = match[0].rstrip("=").replace("-", "+").replace("_", "/")
        letters = letters[: len(letters) - (len(letters) % 4 == 1)]
        try:
            data = base64.b64decode(letters + "=" * (-len(letters) % 4))
        except binascii.Error:
            continue
        yield data.decode("utf-8", "ignore")


def _simple(text: str) -> str:
    """Small letters without accents. Where a word may begin inside another one, as in
    JohnSmith or scan12, there is a space."""
    text = _LOOSE.sub("", unicodedata.normalize("NFKD", _CAMEL.sub(" ", text)))
    text = _LOOSE.sub("", unicodedata.normalize("NFKD", text.casefold()))
    return text if text.isascii() else _TYPED.sub(lambda m: _AS_TYPED[m[0]], text)


class _Search:
    def __init__(self, secrets: Iterable[Secret]) -> None:
        self.wanted: dict[Secret, tuple[str, re.Pattern[str]]] = {}
        self.found: dict[Secret, str] = {}
        for secret in secrets:
            if "\ufffd" not in secret.letters:
                self.wanted[secret] = _expression(secret.letters)

    def look_at_all(self, parts: list[tuple[str, list[str]]], kind: str) -> None:
        known = set(self.found)
        self.look("", [text for _, texts in parts for text in texts], kind)
        new = self.found.keys() - known
        for secret in new:
            del self.found[secret]
        if new:
            for place, texts in parts:
                self.look(place, texts, kind)
        for secret in new:
            self.found.setdefault(secret, parts[0][0])

    def look(self, place: str, texts: list[str], kind: str) -> None:
        if kind in ("name", "state", "face"):
            texts = [text for text in texts if not _is_own(text, kind)]
        if not texts:
            return
        joined = _WALL.join(texts)
        for other in dict.fromkeys((joined, *_uncoded(joined))):
            self._look(place, other, texts, kind)
        for hidden in (_WALL.join(_from_base64(joined)),):
            self._look(place, hidden, texts, "base64")

    def _look(self, place: str, text: str, texts: list[str], kind: str) -> None:
        if not text:
            return
        simple = _simple(text)
        bare = _SIGNS.sub("", simple)
        cleaned = ""
        for secret, (letters, expression) in self.wanted.items():
            if secret in self.found or letters not in bare:
                continue
            if kind == "palette" and len(letters) < exempt.PALETTE_LETTERS:
                continue
            if kind == "base64" and len(letters) < _BASE64_LETTERS:
                continue
            if kind == "raw" and secret.single:
                # Only now, because it takes longer than the search itself
                cleaned = cleaned or _simple(_people_only(text))
                where = cleaned
            else:
                where = simple
            if _has(expression, where, kind == "raw" and len(letters)):
                self.found[secret] = place


def _expression(letters: str) -> tuple[str, re.Pattern[str]]:
    parts = []
    for char in letters:
        if char.isalnum():
            parts.append(re.escape(char))
        elif parts and char not in _LETTER_SIGNS:
            parts.append("")
    spelled = [part for part in parts if part]
    pattern = r"[\W_]*".join(spelled)
    first, last = letters[:1], letters[-1:]
    before = "" if _FULL_WIDTH.match(first) else r"(?<![^\W_])"
    after = "" if _FULL_WIDTH.match(last) else rf"(?![^\W_]|[{_LETTER_SIGNS}])"
    return _SIGNS.sub("", letters), re.compile(before + pattern + after)


def _has(expression: re.Pattern[str], text: str, letters: int | bool) -> bool:
    """Is the word in the text? One of three letters turns up by chance in raw data."""
    match = expression.search(text)
    if match is None or not letters or letters >= exempt.CHANCE_LETTERS:
        return match is not None
    controls = sum(1 for c in text if c < " " and c not in "\t\n\v\f\r")
    if controls <= exempt.CHANCE_CONTROLS:
        return True
    return any(expression.search(run[0]) for run in exempt.CHANCE_RUN.finditer(text))


def _is_own(name: str, kind: str) -> bool:
    """A word of PDF itself."""
    if kind == "face":
        return exempt.is_common_face(name)
    if kind == "state":
        return name in exempt.STATES
    return name in exempt.pdf_words()


def _people_only(text: str) -> str:
    """A whole stream without the words of its own format."""
    parts = text.split(_WALL)
    for number, part in enumerate(parts):
        if "begincmap" in part:
            parts[number] = _table_words(part)
        elif part[:200].lstrip("\ufeff \t\r\n")[:1] == "<":
            parts[number] = _markup_words(part)
        elif re.search(r"\bvar\s|\bfunction\b|\bthis\.|\bapp\.|\bevent\.", part):
            parts[number] = exempt.COMMANDS.sub(" ", part)
    return _WALL.join(parts)


def _table_words(text: str) -> str:
    text = re.sub(r"<[0-9A-Fa-f\s]*>", " ", text)
    return re.sub(
        r"[A-Za-z]+",
        lambda m: " " if m[0].lower() in exempt.LETTER_TABLE else m[0],
        text,
    )


def _markup_words(text: str) -> str:
    def tag(match: re.Match[str]) -> str:
        return re.sub(
            r"([\w.-]+(?::[\w.-]+)?)(?:\s*=\s*([\"'])(.*?)\2)?", attribute, match[0]
        )

    def attribute(match: re.Match[str]) -> str:
        name, value = match[1], match[3] or ""
        if name.startswith("xmlns") and exempt.XML_HOSTS.fullmatch(value):
            value = ""
        if _is_date(name) and exempt.XML_DATE.fullmatch(value):
            value = ""
        return f"{'' if exempt.is_known_tag(name) else name} = '{value}'"

    text = re.sub(
        r"(<([\w.:-]++)[^<>]*+>)([^<>]*+)",
        lambda m: (
            m[1] if _is_date(m[2]) and exempt.XML_DATE.fullmatch(m[3]) else m[1] + m[3]
        ),
        text,
    )
    text = re.sub(r"<(?!!)[^<>]*>", tag, text)
    # Also with nothing in place of the tags, which may stand inside a word
    return f"{text}{_WALL}{re.sub(r'<[^<>]*>', '', text)}"


def _is_date(name: str) -> bool:
    return name.rpartition(":")[2] in exempt.XML_DATES
