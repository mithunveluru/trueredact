"""Finding removed words again, however they are written. No PyMuPDF.

`Anna Weiß` can come back as ANNA WEISS in a title, as `anna_weiss.docx`, with its
letters in codes such as `&#xDF;`, or with accents that are characters of their own.
So both sides are brought into one plain form first. Every match is then taken back to
its place in the text as it was, because only that place may be changed.
"""

import base64
import binascii
import html
import re
import unicodedata
from array import array
from bisect import bisect_right
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import cached_property
from itertools import islice

from .exempt import (
    CHANCE_CONTROLS,
    CHANCE_LETTERS,
    CHANCE_RUN,
    COMMANDS,
    LETTER_TABLE,
    PALETTE_LETTERS,
    XML_DATE,
    XML_DATES,
    XML_HOSTS,
    is_known_tag,
)

BLOCKS = "\u2588\u2588\u2588"

UNKNOWN = "\ufffd"
"""A letter whose name the file does not tell. Fonts of Indic and Arabic text have many:
one drawing stands for several letters."""

_MIN_WEIGHT = 3
_MIN_DIGITS = 4
"""Digits a number needs to be found with other signs between them too."""

_SPACES = "+\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\u2028\u2029\u3000"
_HYPHENS = "-\u058a\u05be\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u30fb\uff65"
_APOSTROPHES = "'`\u02b9\u02bb\u02bc\u02bd\u02c8\u2018\u2019\u201a\u201b\u2032\u2035"
_UNSEEN = "\u00ad\u061c\u115f\u1160\u180e\u200b\u200c\u200d\u200e\u200f\u2060\u2061\u2062\u2063\u2064\ufeff"
_LOOSE_MARKS = [
    *range(0x300, 0x370),  # accents: Pena finds Peña, and either way of writing it
    *range(0x591, 0x5BE),  # vowel points, which Hebrew and Arabic mostly leave out
    *range(0x610, 0x61B),
    0x640,
    *range(0x64B, 0x660),
    0x670,
    *range(0x202A, 0x202F),
    *range(0x2066, 0x206A),
    *range(0xFE00, 0xFE10),
]
_PRIVATE = dict.fromkeys(range(0xE000, 0xF900), UNKNOWN)
"""Numbers without a meaning, which some fonts use as names of letters."""
_DROPPED: dict[int, str | None] = dict.fromkeys(
    [*map(ord, _SPACES + _HYPHENS + _APOSTROPHES + _UNSEEN + "_"), *_LOOSE_MARKS]
)

_FOLD = _DROPPED | _PRIVATE
_GAPS = frozenset(map(chr, _DROPPED))
_ANY_GAP = re.compile("[" + re.escape("".join(_GAPS)) + "]+")
_NAMELESS = re.compile("[\ue000-\uf8ff]")

_STROKES = {
    "\u00f8": "o",
    "\u0142": "l",
    "\u0111": "d",
    "\u00f0": "d",
    "\u0127": "h",
    "\u0131": "i",
    "\u0167": "t",
    "\u014b": "n",
    "\u00e6": "ae",
    "\u0153": "oe",
    "\u00fe": "th",
}
"""Letters Unicode does not take apart, as they are typed without the right keyboard:
S\u00f8rensen and Sorensen, \u0141ukasz and Lukasz."""
_STROKE = re.compile("[" + "".join(_STROKES) + "]")

_SPELLED = str.maketrans(
    {"\u00e4": "ae", "\u00f6": "oe", "\u00fc": "ue", "\u00f8": "oe", "\u00e5": "aa"}
)
"""The other way to type them: Mueller for M\u00fcller."""

_ESCAPE = re.compile(
    r"&(?:amp;)*(?:#x[0-9a-f]{1,6}|#[0-9]{1,7}|[a-z][a-z0-9]{1,30});"
    r"|(?:%(?:25)*[0-9a-f]{2})+|(?:%(?:25)*u[0-9a-f]{4})+|(?:#[0-9a-f]{2})+"
    r"|(?:\\u[0-9a-f]{4})+|\\u\{[0-9a-f]{1,6}\}"
    r"|(?:\\x[0-9a-f]{2})+|(?:\\[0-3][0-7]{2})+|\\[0-7]{1,2}|\\."
    r"|xn--[a-z0-9-]{1,59}|(?-i:(?:=[C-F][0-9A-F](?:=[89AB][0-9A-F])+)+)"
    r"|(?<=base64,)[a-z0-9+/_-]{4,}={0,2}",
    re.IGNORECASE | re.DOTALL,
)
"""XML, addresses (also coded twice), PDF names, scripts, names of internet hosts, mail,
and data inside an address."""

_MAY_ESCAPE = re.compile(r"[&%#\\=]|[Xx][Nn]--|[Bb][Aa][Ss][Ee]64,")
_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1b]")
_TAG = re.compile(r"<[^<>]*>")
_IN_TAG = re.compile(r"([\w.-]+(?::[\w.-]+)?)(?:\s*=\s*(\"[^\"]*\"|'[^']*'))?")
_ELEMENT = re.compile(r"<([\w.-]++(?::[\w.-]++)?+)[^<>]*+>([^<>]*+)")
_SCRIPT = re.compile(r"\bvar\s|\bfunction\b|\bthis\.|\bapp\.|\bevent\.")
_CODES = re.compile(r"<[0-9A-Fa-f\s]*>")
_SEPARATOR = re.compile(r"(?<=\d)[.,:/()]++(?=[\s.,:/()-]*+\d)")
"""A sign between two digits. $48,500 is 48500 elsewhere, and 12/03/1985 is 12.03.1985."""


def _plain(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text).casefold()
    folded = unicodedata.normalize("NFKD", folded)
    if folded.isascii():
        return folded.translate(_FOLD)
    # The same as `translate`, which is slow for anything but ASCII
    folded = _STROKE.sub(lambda m: _STROKES[m[0]], _ANY_GAP.sub("", folded))
    return _NAMELESS.sub(UNKNOWN, folded)


def _is_letter(char: str) -> bool:
    return char.isalnum() or char == UNKNOWN or unicodedata.category(char)[0] == "M"


def _stands_alone(char: str) -> bool:
    """Chinese, Japanese and Korean are written without spaces around a name."""
    return ord(char) >= 0x2E80 or 0x1100 <= ord(char) <= 0x11FF


class RawText(str):
    """The bytes of a table of colours. A short word in it is chance."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class Secret:
    """Removed words that must not be found anywhere else in the file."""

    letters: str
    single: bool
    """One word. It may also be an ordinary one, so it is not looked for in places
    where such words are part of the machinery, like the name of an XML tag."""


def secrets_in(text: str) -> list[Secret]:
    """The whole text, each of its words, and what somebody would write instead. Very
    short ones are left out, because they would match everywhere."""
    text = text.translate(_PRIVATE)
    words = _words(text)
    found = dict.fromkeys(words)
    whole = text.strip("".join({c for c in text if not _is_letter(c)}))
    pieces = [(whole, len(words) < 2 and len(whole.split()) < 2)]
    pieces += [(word, True) for word in found]
    pieces += [(part, True) for word in found for part in _around_apostrophes(word)]
    pieces += [(name, False) for name in _COMPOUND.findall(text)]
    secrets: dict[str, Secret] = {}
    for piece, single in pieces:
        for way in dict.fromkeys((piece, _spelled_ways(piece))):
            letters = _plain(way)
            if _weight(way) >= _MIN_WEIGHT and letters:
                secrets.setdefault(letters, Secret(letters, single))
        for number in _numbers(piece):
            secrets.setdefault(number, Secret(number, True))
    for number in (*_number_groups(words), *_national(text)):
        secrets.setdefault(number, Secret(number, True))
    return list(secrets.values())


_COMPOUND = re.compile(rf"(?<!\w)\w++(?:[{re.escape(_HYPHENS)}]\w++)++")
"""Jean-Luc is jeanluc in the name of a file."""
_APOSTROPHE = re.compile(f"[{_APOSTROPHES}]")


def _around_apostrophes(word: str) -> list[str]:
    """The name in Anna's, d'Arcy, L'Or\u00e9al and O'Brien's, without what is added to it.
    That is the longest part, and every other one that begins with a capital."""
    parts = [part for part in _APOSTROPHE.split(word) if part]
    if len(parts) == 1 and word[0] == parts[0][0] and parts[0][-1] in "sS":
        return [parts[0][:-1]] if word != parts[0] else []  # the Smiths' house
    if len(parts) < 2 or (parts[-1] in "tT" and parts[-2][-1] in "nN"):
        return []  # Don is not in don't
    longest = max(parts, key=len)
    names = [] if word.isupper() else [p for p in parts if p[0].isupper()]
    if len(parts) > 2:
        names.append("".join(parts[:-1]))  # O'Brien in O'Brien's
    return list(dict.fromkeys([longest, *names]))


def _spelled_ways(piece: str) -> str:
    return unicodedata.normalize("NFC", piece).casefold().translate(_SPELLED)


_MIN_JOINED = 7
"""Digits from which a number is one of a kind, so it can be looked for in parts."""
_MANY_GROUPS = 8


def _number_groups(words: list[str]) -> Iterator[str]:
    """Numbers written in groups, such as an IBAN, without the gaps between them. What
    stands beside one may be a number too, so parts of a short row are taken as well."""
    row: list[str] = []
    for word in [*words, ""]:
        if _has_digit(word):
            row.append("".join(c for c in _plain(word) if c.isalnum()))
            continue
        few = len(row) <= _MANY_GROUPS
        for first in range(len(row) if few else 1):
            for last in range(first + 2 if few else len(row), len(row) + 1):
                number = "".join(row[first:last])
                if sum(map(str.isdigit, number)) >= _MIN_JOINED:
                    yield number
        row = []


_PHONE = re.compile(r"(?<![\w+])(?:\+|00?(?=\d))([\d\s()./-]{6,24})")


def _national(text: str) -> Iterator[str]:
    """A phone number as it is written inside its country, with and without the 0. And
    without that 0, as it follows the number of the country."""
    for match in _PHONE.finditer(text):
        groups = re.findall(r"\d+", match[1].replace("(0)", " "))
        digits = "".join(groups)
        if match[0][:2] != "00" and match[0][0] == "0":
            rests = [digits]
        elif groups and len(groups[0]) <= 3:
            rests = [digits, digits[len(groups[0]) :]]
        else:
            rests = [digits, *(digits[size:] for size in (1, 2, 3))]
        for rest in rests:
            if len(rest) >= _MIN_JOINED:
                yield _plain(rest)
                yield "0" + _plain(rest)


_LINE_END = re.compile(rf"[{re.escape(_HYPHENS)}\u00ad]\s*$")
_LINES_AHEAD = 3


def over_lines(
    lines: list[str], after: list[str], shown: Iterable[str]
) -> Iterator[str]:
    """Words that begin on one line and end on another. `lines` are hidden and in
    reading order. The other half can be in the next few hidden ones, called `after`,
    because boxes can stand in columns. Or a reader can see it in one of the lines
    `shown` on the page, where nobody knows which one comes next."""
    starts = [_first_word(line) for line in (*lines, *after)]
    cut = [(n, _last_word(line)) for n, line in enumerate(lines) if _is_cut(line)]
    for number, word in cut:
        ahead = starts[number + 1 : number + 1 + _LINES_AHEAD]
        yield from (word + start for start in ahead if start)
    ends, begins = [], []
    for line in shown:
        if _is_cut(line):
            ends.append(_last_word(line))
        if cut and (start := _first_word(line)).islower():
            begins.append(start)
    yield from (word + start for _, word in cut for start in dict.fromkeys(begins))
    for start in starts[: len(lines)]:
        if start.islower():
            yield from (end + start for end in ends if end)


def _is_cut(line: str) -> bool:
    return _LINE_END.search(line[-10:]) is not None


def _has_digit(word: str) -> bool:
    return any(char.isdigit() for char in word)


def _first_word(line: str) -> str:
    return next(iter(_words(line[:200])), "")


def _last_word(line: str) -> str:
    return next(reversed(_words(line[-200:])), "")


def _numbers(piece: str) -> list[str]:
    """The digits of a number, and those before cents that are zero."""
    if any(c.isalpha() for c in piece):
        return []
    whole = re.sub(r"[.,]00$", "", piece)
    digits = ["".join(c for c in p if c.isdigit()) for p in (piece, whole)]
    return [_plain(d) for d in digits if len(d) >= _MIN_DIGITS]


def is_nameless(text: str) -> bool:
    """Is there a word that nobody can look for, because too few of its letters have a
    name? A single sign without one is no word. Bullets and logos often are like that."""
    for word in _words(text.translate(_PRIVATE)):
        unknown = word.count(UNKNOWN)
        known = _weight(word)
        could_be_long = unknown and known + 2 * unknown >= _MIN_WEIGHT
        if could_be_long and (known < _MIN_WEIGHT or unknown > known):
            return True
    return False


def _weight(piece: str) -> int:
    return sum(
        2 if ord(c) >= 0x2E80 else _is_letter(c)
        for c in unicodedata.normalize("NFC", piece)
        if ord(c) not in _DROPPED and c != UNKNOWN
    )


def _words(text: str) -> list[str]:
    """Numbers keep the points and dashes inside them, and names their apostrophe."""
    words, start = [], None
    for at, char in enumerate(text + " "):
        inside = _is_letter(char) or char in _UNSEEN or char in _APOSTROPHES
        if not inside and 0 < at < len(text) - 1 and char in ".,:/-":
            inside = text[at - 1].isdigit() and text[at + 1].isdigit()
        if inside and start is None:
            start = at
        elif not inside and start is not None:
            words.append(text[start:at])
            start = None
    return words


def _as_utf8(raw: bytes) -> str:
    try:
        return raw.decode()
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _decoded(match: re.Match[str]) -> str:
    """What a code stands for."""
    code = match[0]
    if code[0] not in "&%#\\":
        return _decoded_run(code)
    if code[0] == "&":
        return html.unescape("&" + re.sub(r"(?:amp;)+(?=.)", "", code[1:]))
    if code[0] == "%" and "u" in code.lower():
        digits = "".join(re.findall(r"u([0-9a-f]{4})", code, re.IGNORECASE))
        return bytes.fromhex(digits).decode("utf-16-be", "replace")
    if code[0] in "%#":
        parts = code[1:].split(code[0])
        return _as_utf8(bytes.fromhex("".join(part[-2:] for part in parts)))
    if code[1] in "uU" and len(code) > 2:
        if code[2] == "{":
            number = int(code[3:-1], 16)
            return chr(number) if number <= 0x10FFFF else " "
        raw = bytes.fromhex(re.sub(r"\\u", "", code, flags=re.IGNORECASE))
        return raw.decode("utf-16-be", "replace")
    if code[1] in "xX" and len(code) >= 4:
        return _as_utf8(bytes.fromhex(re.sub(r"\\x", "", code, flags=re.IGNORECASE)))
    if code[1] in "01234567":
        return _as_utf8(bytes(int(part, 8) for part in code[1:].split("\\")))
    return " " if code[1] in "nrtbfv" else code[1:]


def _decoded_run(code: str) -> str:
    if code[0] == "=":
        return _as_utf8(bytes.fromhex(code.replace("=", "")))
    if code[:4].lower() == "xn--":
        try:
            return code[4:].encode("ascii").decode("punycode")
        except (UnicodeError, ValueError):
            return code
    letters = code.rstrip("=").replace("-", "+").replace("_", "/")
    try:
        text = _as_utf8(base64.b64decode(letters + "=" * (-len(letters) % 4)))
    except binascii.Error:
        return code
    return " " if _CONTROL.search(text) else text  # a picture


class _Reading:
    """One way to read a text: as it is, with its codes read, or without its tags. For
    `numbers` the signs between digits are left out."""

    def __init__(
        self, text: str, codes: bool = False, tags: bool = False, numbers: bool = False
    ) -> None:
        self.numbers = numbers
        if numbers:
            text = _SEPARATOR.sub(lambda m: "-" * len(m[0]), text)
        self.text, self._codes, self._tags = text, codes, tags
        self.plain = _plain(self.decoded())

    def decoded(self) -> str:
        return "".join(part for part, _, _ in self._parts())

    def _parts(self) -> Iterator[tuple[str, int, int]]:
        """Pieces of the text. One that came from a code has its whole place."""
        done = 0
        patterns = []
        if self._tags:
            patterns.append(_TAG.pattern)
        if self._codes:
            patterns.append(_ESCAPE.pattern)
        if patterns:
            for match in re.finditer(
                "|".join(patterns), self.text, re.IGNORECASE | re.DOTALL
            ):
                yield self.text[done : match.start()], done, 0
                is_tag = self._tags and match[0][0] == "<"
                part = "" if is_tag else _decoded(match)
                if self.numbers and part and part in ".,:/()":
                    part = "-"
                yield part, match.start(), match.end()
                done = match.end()
        yield self.text[done:], done, 0

    def _pieces(self) -> Iterator[tuple[str, int, int]]:
        for part, start, end in self._parts():
            if end:
                yield part, start, end
                continue
            for at in range(0, len(part), 500):
                yield part[at : at + 500], start + at, 0

    @cached_property
    def _map(self) -> tuple[array, array, array, str]:
        """For each letter of `plain` the number of its unit, and for each unit where
        it starts and ends. A unit is a letter with the marks that sit on it."""
        owner, starts, ends = array("I"), array("I"), array("I")
        firsts: list[str] = []
        cluster: list[str] = []

        def settle() -> None:
            if cluster:
                owner.extend([len(starts) - 1] * len(_plain("".join(cluster))))
                cluster.clear()

        for part, start, end in self._pieces():
            if not end and part.isascii():
                # Nearly all of a long text, so this has to be quick
                settle()
                first = len(starts)
                starts.extend(range(start, start + len(part)))
                ends.extend(range(start + 1, start + len(part) + 1))
                owner.extend(i for i, c in enumerate(part, first) if c not in _GAPS)
                firsts.append(part)
                continue
            for at, char in enumerate(part, start):
                place = (start, end) if end else (at, at + 1)
                if cluster and unicodedata.combining(char):
                    cluster.append(char)
                    ends[-1] = place[1]
                    continue
                settle()
                starts.append(place[0])
                ends.append(place[1])
                firsts.append(char)
                cluster.append(char)
        settle()
        return owner, starts, ends, "".join(firsts)

    def _edge(self, at: int, secret: str, whole_words: bool) -> bool:
        """May a word start or end before this letter of `plain`?"""
        owner, _, _, chars = self._map
        if at in (0, len(owner)):
            return True
        a, b = owner[at - 1], owner[at]
        if b != a + 1:
            return a != b  # something was left out between them, such as a space
        before, after = chars[a], chars[b]
        if not _is_letter(before) or not _is_letter(after):
            return True
        if _stands_alone(before) or _stands_alone(after):
            return True
        if whole_words:
            return False
        if before.isdigit() != after.isdigit():
            return not secret.isdigit()
        return before.islower() and after.isupper()

    def places(self, secret: Secret, at: int, whole_words: bool) -> tuple | None:
        """The units of a match found at this place of `plain`, if it is one."""
        owner = self._map[0]
        end = at + len(secret.letters)
        if len(owner) != len(self.plain):
            # Marks in an unusual order. Rare, and then the safe answer is the whole
            return None if whole_words else (0, len(self._map[1]) - 1)
        if not self._edge(at, secret.letters[0], whole_words):
            return None
        if not self._edge(end, secret.letters[-1], whole_words):
            return None
        first, last = owner[at], owner[end - 1]
        if whole_words and not secret.single and last - first < len(set(owner[at:end])):
            return None  # Ann Abel is not Annabel
        return first, last

    def spans(self, first: int, last: int) -> list[tuple[int, int]]:
        """Where these units are in the text, without the tags between them."""
        _, starts, ends, _ = self._map
        spans = [(starts[first], ends[first])]
        for unit in range(first + 1, last + 1):
            if starts[unit] <= spans[-1][1]:
                spans[-1] = spans[-1][0], max(ends[unit], spans[-1][1])
            else:
                spans.append((starts[unit], ends[unit]))
        return spans


def _readings(text: str) -> Iterator[_Reading]:
    yield _Reading(text)
    codes = _MAY_ESCAPE.search(text) is not None and _ESCAPE.search(text) is not None
    if codes:
        yield _Reading(text, codes=True)
    markup = _is_markup(text)
    if markup:
        yield _Reading(text, codes=codes, tags=True)
    if codes or _SEPARATOR.search(text):
        yield _Reading(text, codes=codes, tags=markup, numbers=True)


def _is_markup(text: str) -> bool:
    return text[:200].lstrip("\ufeff \t\r\n")[:1] == "<"


def _machinery(text: str) -> list[tuple[int, int]]:
    """Places where an ordinary word is not a remark about anybody. See exempt.py."""
    fixed = [m.span(1) for m in _tag_names(text) if is_known_tag(m[1])]
    if _is_markup(text):
        for match in _tag_names(text):
            name, value = match[1], match[2]
            if value is None:
                continue
            is_space = name.partition(":")[0] == "xmlns"
            known = XML_HOSTS if is_space else XML_DATE if _is_date(name) else None
            if known and known.fullmatch(value[1:-1]):
                fixed.append(match.span(2))
        fixed += [
            element.span(2)
            for element in _ELEMENT.finditer(text)
            if _is_date(element[1]) and XML_DATE.fullmatch(element[2])
        ]
    if "begincmap" in text:
        fixed += [match.span() for match in _CODES.finditer(text)]
        fixed += [
            match.span()
            for match in re.finditer(r"[A-Za-z]+", text)
            if match[0].lower() in LETTER_TABLE
        ]
    if _SCRIPT.search(text):
        fixed += [match.span() for match in COMMANDS.finditer(text)]
    return sorted(fixed)


def _is_date(name: str) -> bool:
    return name.rpartition(":")[2] in XML_DATES


def _tag_names(text: str) -> Iterator[re.Match[str]]:
    """The names in the tags of a text, each with its value if it has one."""
    if _is_markup(text):
        for tag in _TAG.finditer(text):
            if tag[0][:2] != "<!":
                yield from _IN_TAG.finditer(text, *tag.span())


def matches(
    secrets: Iterable[Secret], texts: list[str], whole_words: bool = False
) -> Iterator[tuple[Secret, int, list[tuple[int, int]]]]:
    """Every place where one of the secrets is, as (secret, number of the text, places
    in it). With `whole_words` only where a reader would see exactly these words, which
    nobody can say about words with unknown letters.

    One plain search over everything rules out most of many secrets.
    """
    readings = [(number, r) for number, t in enumerate(texts) for r in _readings(t)]
    everything = "\0".join(reading.plain for _, reading in readings)
    starts, at = [], 0
    for _, reading in readings:
        starts.append(at)
        at += len(reading.plain) + 1
    secrets = [s for s in secrets if not whole_words or UNKNOWN not in s.letters]
    wanted = {secret: [secret] for secret in _possible(secrets, everything)}
    digits = {s for s in wanted if s.letters.isdigit()}
    if not whole_words:
        spelled = _spelled_out(secrets, (reading for _, reading in readings))
        for word, meant in spelled.items():
            wanted.setdefault(Secret(word, True), []).extend(meant)
    fixed: dict[int, list[tuple[int, int]]] = {}
    raw: dict[int, list[tuple[int, int]] | None] = {}
    for secret, meant in wanted.items():
        at = everything.find(secret.letters)
        while at >= 0:
            index = bisect_right(starts, at) - 1
            number, reading = readings[index]
            at, found = everything.find(secret.letters, at + 1), at
            if reading.numbers and secret not in digits:
                continue
            units = reading.places(secret, found - starts[index], whole_words)
            if units is None:
                continue
            spans = reading.spans(*units)
            if secret.single and not whole_words:
                if number not in fixed:
                    text = texts[number]
                    fixed[number] = _machinery(text)
                    raw[number] = _readable_runs(text)
                runs = raw[number]
                length = len(secret.letters)
                if isinstance(texts[number], RawText) and length < PALETTE_LETTERS:
                    continue
                short = length < CHANCE_LETTERS
                if short and runs is not None and not _overlaps(runs, spans[0]):
                    continue
                if any(_overlaps(fixed[number], span) for span in spans):
                    continue
            for original in dict.fromkeys(meant):
                yield original, number, spans


def _readable_runs(text: str) -> list[tuple[int, int]] | None:
    """Where raw data has text in it. None if it is a text altogether."""
    controls = islice(_CONTROL.finditer(text), CHANCE_CONTROLS, None)
    if next(controls, None) is None:
        return None
    return [match.span() for match in CHANCE_RUN.finditer(text)]


def _possible(secrets: list[Secret], everything: str) -> list[Secret]:
    """Leaves out secrets with a run of letters that is nowhere in the text. Looking
    each of them up in a long text takes longer."""
    if len(secrets) < 100:
        return secrets
    wanted = {s.letters[i : i + 5] for s in secrets for i in range(len(s.letters) - 4)}
    ends = range(5, len(everything) + 1)
    runs = {run for end in ends if (run := everything[end - 5 : end]) in wanted}
    return [
        secret
        for secret in secrets
        if all(
            secret.letters[i : i + 5] in runs for i in range(len(secret.letters) - 4)
        )
    ]


_WORD = re.compile(r"[^\s\x00-/:-@\[-`{-\x7f\u2000-\u200b\u2010-\u206f\u3000-\u3002]+")


def _spelled_out(
    secrets: list[Secret], readings: Iterable[_Reading]
) -> dict[str, list]:
    """Words of the texts that could be a secret of which some letters are unknown.

    The known letters have to be in the word in the same order. Up to four others may
    stand anywhere for each unknown one, because a drawing for several letters is often
    painted out of order.
    """
    by_letter: dict[str, list[tuple[Secret, str]]] = {}
    for secret in secrets:
        if UNKNOWN in secret.letters:
            known = secret.letters.replace(UNKNOWN, "")
            starts = "" if secret.letters[0] == UNKNOWN else known[0]
            by_letter.setdefault(starts, []).append((secret, known))
    if not by_letter:
        return {}
    words = {w for r in readings for w in _WORD.findall(r.decoded())}
    found: dict[str, list] = {}
    for word in {_plain(word) for word in words}:
        for secret, known in [*by_letter.get(word[:1], ()), *by_letter.get("", ())]:
            more = len(word) - len(known)
            if 0 <= more <= min(4 * secret.letters.count(UNKNOWN), len(known)):
                letters = iter(word)
                if all(letter in letters for letter in known):
                    found.setdefault(word, []).append(secret)
    return found


def _overlaps(places: list[tuple[int, int]], span: tuple[int, int]) -> bool:
    at = bisect_right(places, span)
    return any(a < span[1] and span[0] < b for a, b in places[max(at - 1, 0) : at + 1])


def found_in(
    secrets: Iterable[Secret], texts: list[str], whole_words: bool = False
) -> list[Secret]:
    """The secrets that are in any of the texts."""
    secrets = list(secrets)
    found = {secret for secret, _, _ in matches(secrets, texts, whole_words)}
    return [secret for secret in secrets if secret in found]


_ADDRESS = re.compile(r"@|://|^www\.", re.IGNORECASE)
_LONGEST_ADDRESS = 200


def address_around(text: str, start: int, end: int) -> str:
    """The mail or web address that this place of a text is in, or nothing."""
    first = max(start - _LONGEST_ADDRESS, 0)
    before = re.split(r"\s", text[first:start])[-1]
    after = re.split(r"\s", text[end : end + _LONGEST_ADDRESS], maxsplit=1)[0]
    found = f"{before}{text[start:end]}{after}".strip("()<>[]{}\"',;:.")
    return "" if re.search(r"\s", found) or not _ADDRESS.search(found) else found


def words_beside_addresses(text: str) -> Iterator[str]:
    for part in text.split():
        if not _ADDRESS.search(part):
            yield from re.findall(r"[^\W\d_]+", part)


def hide(secrets: Iterable[Secret], text: str, blocks: str = BLOCKS) -> str | None:
    """The text with blocks in place of the secrets, or None if there are none in it.
    The name of a tag gets letters, or the text would no longer be XML."""
    places = [spans for _, _, spans in matches(secrets, [text])]
    if not places:
        return None
    names = sorted({match.span(1) for match in _tag_names(text)})
    marked: list[tuple[int, int, str]] = []
    for spans in places:
        for i, (a, b) in enumerate(spans):
            new = "Removed" if _overlaps(names, (a, b)) else blocks
            marked.append((a, b, "" if i else new))
    joined: list[tuple[int, int, str]] = []
    for start, end, new in sorted(marked):
        if joined and start < joined[-1][1]:
            a, b, old = joined[-1]
            joined[-1] = a, max(b, end), old or new
        else:
            joined.append((start, end, new))
    parts, done = [], 0
    for start, end, new in joined:
        parts += [text[done:start], new]
        done = end
    return "".join([*parts, text[done:]])
