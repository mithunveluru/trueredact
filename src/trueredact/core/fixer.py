"""A new file without the hidden letters, and proof that nothing else is missing.

Which letters go is decided by the detector and nobody else: a finding lists the
painted glyphs it is made of, and exactly those are taken out. MuPDF does the removal
with the content filter its own redaction is built on. The filter asks about every
glyph it is about to write; `_Remover` answers. The usual way, one rectangle per
word, removes whatever the rectangle touches, also a label typed on the box.

Covers stay as they are, because they are not text. After saving, the new file is
opened again and compared with the original, glyph by glyph and pixel by pixel. A
page that fails goes back to how it was and its findings are listed for a manual fix.
"""

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from itertools import count, pairwise

import pymupdf
import pymupdf.mupdf as _mupdf

from .content import (
    DESCRIPTIONS,
    Marked,
    encode_text,
    explicit,
    marked_stretches,
    rewrite_properties,
    rewrite_strings,
    without_descriptions,
)
from .detector import detect_page
from .extractor import (
    Glyph,
    _glyphs,
    _rough_letters,
    _span,
    all_layers,
    extract_page,
    mark_areas,
    page_images,
    painted_glyphs,
)
from .geometry import BBox, intersect
from .models import (
    Char,
    CoveredSpan,
    Finding,
    ImageBox,
    PageContent,
    TextSpan,
    Verdict,
)

_MAX_ROUNDS = 4
_MAX_PIXELS = 4_000_000
_SCALE = 1.5
_PIXEL_STEP = 32
"""Grey steps out of 255. Rewritten numbers move an edge by a hair at most."""

_STRAY_PIXELS = 6

_SAVE = {"garbage": 1, "deflate": True, "encryption": pymupdf.PDF_ENCRYPT_KEEP}
"""A full rewrite without anything that is no longer used, old versions included.

Not garbage 2 or more, as is often advised. That also gives objects new numbers, and
after the content filter some objects exist twice in memory, so MuPDF 1.28 numbers
them twice. References then point at the wrong object: on a slide with soft shadows
the shadows turned into black bars."""


@dataclass(slots=True)
class FixedCopy:
    data: bytes | None = None
    """The new file, only if everything in `removed` is gone and nothing else is."""
    removed: list[str] = field(default_factory=list)
    manual: list[str] = field(default_factory=list)
    rescan: bool = False
    text_gone: bool = False
    neighbours_kept: bool = False
    leak_left: bool = False
    notes: list[str] = field(default_factory=list)
    """signature: it is no longer valid. marks_left: removal marks without covered
    text under them are still marks."""


class _CannotFix(Exception):
    """These findings cannot be removed without harm."""

    def __init__(self, ids) -> None:
        super().__init__(", ".join(ids))
        self.ids = set(ids)


def _objects(doc: pymupdf.Document) -> Iterator[int]:
    """Every object the file has. Some programs leave numbers out of the table, and
    MuPDF raises an error for those instead of reading them as empty. An object that
    is in the table and still cannot be read raises an error, and that is right: it
    could hold the hidden words."""
    pdf = pymupdf._as_pdf_document(doc)
    return (x for x in range(1, doc.xref_length()) if _mupdf.pdf_object_exists(pdf, x))


def _drop_keys(
    doc: pymupdf.Document, xref: int, keys: Iterable[str], inside: str = ""
) -> None:
    """Take entries out of an object, or out of the dictionary `inside` it."""
    held = _mupdf.pdf_load_object(pymupdf._as_pdf_document(doc), xref)
    if inside:
        held = _mupdf.pdf_dict_getp(held, inside)
    for key in keys if _mupdf.pdf_is_dict(held) else ():
        _mupdf.pdf_dict_dels(held, key)


# --------------------------------------------------------- letters nobody mentioned


class _Names:
    """Gives every letter a name of its own. Only a letter painted again at the very
    same place keeps the name of the first one: such a copy tells nothing new."""

    def __init__(self) -> None:
        self._count = count()
        self._known: dict[tuple[str, int, int], str] = {}

    def new(self, text: str) -> str:
        return f"{text}#{next(self._count)}"

    def of(self, char: Char, size: float) -> str:
        if "\ufffd" in char.text:
            return self.new(char.text)
        reach = max(0.1 * size, 0.1)
        x, y = (int(v // reach) for v in char.origin)
        around = [(char.text, x + dx, y + dy) for dx in (0, -1, 1) for dy in (0, -1, 1)]
        name = next((self._known[key] for key in around if key in self._known), None)
        return self._known.setdefault(around[0], name or self.new(char.text))


def _read_closely(page: pymupdf.Page, content: PageContent) -> PageContent:
    """The same page for a second look, in which every painted glyph is a letter and
    no two letters are the same.

    A scan names what it is sure of. It takes a hidden letter for a harmless copy if
    the same letter can be read right beside it. Letters whose names the file does not
    tell all look the same, so the ends of a hidden word get lost that way. It also
    skips glyphs without any name. A finding may leave those out, a fixed copy not.
    """
    names = _Names()
    owner = {n: char for s in content.spans for char in s.chars for n in char.glyphs}
    spans = [
        replace(
            span,
            chars=tuple(
                replace(char, text=names.of(char, span.size), order=char.order * 1000)
                for char in span.chars
            ),
        )
        for span in content.spans
    ]
    counted = place = 0
    before = None
    for raw in page.get_texttrace():
        for _, glyph in _glyphs(raw["chars"]):
            if counted in owner:
                before, place = owner[counted], 0
            elif not 0 <= glyph[0] <= 0x10FFFF or (
                unicodedata.category(chr(glyph[0])) != "Zs"
            ):
                place += 1
                for char in _rough_letters(raw, [("\ufffd", glyph)]):
                    letter = replace(
                        char,
                        text=names.new("\ufffd"),
                        order=(before.order * 1000 if before else 0) + place,
                        line=before.line if before else 0,
                        glyphs=(counted,),
                    )
                    spans.append(_span(raw, letter.text, (letter,)))
            counted += 1
    return replace(content, spans=tuple(spans))


def _leaks(page: pymupdf.Page, content: PageContent) -> list[Finding]:
    if content.skimmed:
        return []
    return [
        f
        for f in detect_page(_read_closely(page, content))
        if f.verdict is Verdict.FAKE_REDACTION
    ]


def _completed(
    findings: dict[str, Finding], others: list[Finding], leaks: list[Finding]
) -> dict[str, Finding]:
    """The findings together with the letters they left out: those of `leaks` that lie
    under the same cover or belong to the same words, and to no other finding."""
    known = {
        n
        for f in (*findings.values(), *others)
        if f.code != "hidden_layer"
        for c in f.covered
        for n in c.glyphs
    }
    done = dict(findings)
    for leak in leaks:
        glyphs = {n for c in leak.covered for n in c.glyphs}
        for name, finding in findings.items():
            if finding.code != "hidden_layer" and (
                set(finding.covers) & set(leak.covers)
                or any(glyphs.intersection(c.glyphs) for c in finding.covered)
            ):
                more = [
                    replace(
                        c, text="", glyphs=tuple(n for n in c.glyphs if n not in known)
                    )
                    for c in leak.covered
                ]
                extra: tuple[CoveredSpan, ...] = tuple(c for c in more if c.glyphs)
                done[name] = replace(done[name], covered=(*done[name].covered, *extra))
                known |= glyphs
                break
    return done


# ------------------------------------------------------------- taking letters out


@dataclass(slots=True)
class _Spot:
    """One place on the page with at least one glyph to remove."""

    x: float
    y: float
    reach: float
    numbers: list[int]
    remove: list[bool]
    seen: int = 0


class _Remover(_mupdf.PdfSanitizeFilterOptions2):
    """Answers MuPDF for every glyph: does this one stay?

    Glyphs are recognised by place. Several can share one place, like the old and the
    new number on a slide, so there they are told apart by the order they are painted.
    """

    _CELL = 2.0

    def __init__(self, glyphs: list[Glyph], numbers: set[int], to_page) -> None:
        super().__init__()
        self.use_virtual_text_filter()
        self.to_page = tuple(to_page)
        """Set anew for every form field and comment, which have their own space."""
        self.taken: list[int] = []
        self.cells: dict[tuple[int, int], list[_Spot]] = defaultdict(list)
        self.spots: list[_Spot] = []
        near: dict[tuple[int, int], list[int]] = defaultdict(list)
        for number, glyph in enumerate(glyphs):
            near[self._cell(*glyph.origin)].append(number)
        done: set[int] = set()
        for number in sorted(numbers):
            if number in done:
                continue
            x, y = glyphs[number].origin
            reach = min(0.05, 0.02 * glyphs[number].size)
            around = {
                self._cell(x + dx, y + dy)
                for dx in (-reach, reach)
                for dy in (-reach, reach)
            }
            here = sorted(
                n
                for cell in around
                for n in near.get(cell, ())
                if abs(glyphs[n].origin[0] - x) <= reach
                and abs(glyphs[n].origin[1] - y) <= reach
            )
            done.update(here)
            spot = _Spot(x, y, reach, here, [n in numbers for n in here])
            self.spots.append(spot)
            for cell in around:
                self.cells[cell].append(spot)

    def _cell(self, x: float, y: float) -> tuple[int, int]:
        return int(x // self._CELL), int(y // self._CELL)

    def text_filter(self, ctx, ucsbuf, ucslen, trm, ctm, bbox, tr, ca, CA) -> int:
        a, b, c, d, e, f = self.to_page
        x = trm.e * ctm.a + trm.f * ctm.c + ctm.e
        y = trm.e * ctm.b + trm.f * ctm.d + ctm.f
        x, y = x * a + y * c + e, x * b + y * d + f
        for spot in self.cells.get(self._cell(x, y), ()):
            if abs(spot.x - x) <= spot.reach and abs(spot.y - y) <= spot.reach:
                place = spot.seen
                spot.seen += 1
                if place >= len(spot.remove):
                    return int(all(spot.remove))
                if spot.remove[place]:
                    self.taken.append(spot.numbers[place])
                    return 1
                return 0
        return 0

    def unsure(self) -> set[int]:
        """Glyphs that were not met, or not told apart from others at their place."""
        return {
            number
            for spot in self.spots
            if spot.seen != len(spot.remove) and not (spot.seen and all(spot.remove))
            for number, remove in zip(spot.numbers, spot.remove, strict=True)
            if remove
        }


def _every_glyph(page: pymupdf.Page) -> list[Glyph]:
    """Glyphs of all layers. MuPDF's filter meets them all, so the count has to."""
    with all_layers(page.parent):
        return painted_glyphs(page)


def _places(shown: list[Glyph], every: list[Glyph]) -> list[int]:
    """For each glyph on the page as shown, its number among those of all layers."""
    if len(shown) == len(every):
        return list(range(len(shown)))
    places, at = [], 0
    for glyph in shown:
        while (every[at].text, every[at].origin) != (glyph.text, glyph.origin):
            at += 1
        places.append(at)
        at += 1
    return places


def _filter_options(remover: _Remover):
    return pymupdf._make_PdfFilterOptions(
        recurse=1, instance_forms=1, sanitize=1, sopts=remover
    )


def _widen(glyphs: list[Glyph], numbers: set[int]) -> set[int]:
    """Add what belongs to the letters: spaces between them, and accents on them."""
    wide = set(numbers)
    ordered = sorted(numbers)
    for left, right in pairwise(ordered):
        between = range(left + 1, right)
        if len(between) < 50 and all(not glyphs[n].text.strip() for n in between):
            wide.update(between)
    for number in ordered:
        after = number + 1
        while after < len(glyphs) and _is_accent(glyphs[after]):
            wide.add(after)
            after += 1
    return wide


def _is_accent(glyph: Glyph) -> bool:
    """Also one the file has no name for, if it does not move the pen."""
    text, box = glyph.text, glyph.box
    if text in ("", "\ufffd"):
        return box[0] == box[2] or box[1] == box[3]
    return all(unicodedata.category(c)[0] == "M" for c in text)


def _prepare(doc: pymupdf.Document, page: pymupdf.Page) -> None:
    contents = page.get_contents()
    before = page.read_contents()
    after = explicit(before)
    if after != before:
        doc.update_stream(contents[0], after)
        doc.xref_set_key(page.xref, "Contents", f"{contents[0]} 0 R")
    for xref, *_ in page.get_xobjects():
        before = doc.xref_stream(xref) or b""
        after = explicit(before)
        if after != before:
            doc.update_stream(xref, after)


def _to_page(page: pymupdf.Page) -> pymupdf.Matrix:
    """From the numbers in the file to page space. PyMuPDF has a matrix for this, but
    it is wrong on pages that are both cropped and turned."""
    box, matrix = _mupdf.FzRect(), _mupdf.FzMatrix()
    _mupdf.pdf_page_transform(pymupdf._as_pdf_page(page), box, matrix)
    shown = pymupdf.Matrix(*(getattr(matrix, k) for k in "abcdef"))
    return shown * page.derotation_matrix


def _clean_page(
    doc: pymupdf.Document,
    number: int,
    findings: dict[str, Finding],
    kept: list[Finding],
    others: list[Finding],
) -> "_Changed":
    """Take the findings out of one page. `kept` are leaks that have to stay, and
    `others` are findings nobody asked to remove."""
    page = doc[number]
    glyphs = _every_glyph(page)
    place = _places(painted_glyphs(page), glyphs)
    leaks = _leaks(page, extract_page(page, number + 1))
    findings = _completed(findings, [*kept, *others], leaks)
    hidden = {place[n] for f in leaks for c in f.covered for n in c.glyphs}
    pictures = [i for i in page_images(page) if not i.gradient]
    owner: dict[int, str] = {}
    numbers: set[int] = set()
    for name, finding in findings.items():
        # A finding on a hidden layer already counts the glyphs of all layers
        layered = finding.code == "hidden_layer"
        found = [n for span in finding.covered for n in span.glyphs]
        named = found if layered else [place[n] for n in found]
        owner |= dict.fromkeys(named, name)
        numbers |= _widen(glyphs, set(named))
    _prepare(doc, page)
    page = doc.reload_page(page)
    described = _descriptions(doc, page)
    remover = _Remover(glyphs, numbers, _to_page(page))
    _mupdf.pdf_filter_page_contents(
        pymupdf._as_pdf_document(doc),
        pymupdf._as_pdf_page(page),
        _filter_options(remover),
    )
    page = doc.reload_page(page)
    silent = _forget_descriptions(doc, page, described)
    objects = _clean_annotations(doc, page, glyphs, remover)
    unsure = remover.unsure()
    if unsure:
        raise _CannotFix({owner[n] for n in unsure if n in owner} or set(findings))
    page = doc.reload_page(page)
    blank = [
        area
        for finding in findings.values()
        for area in _hidden_picture_areas(finding, pictures)
    ]
    if blank:
        page = _blank_pictures(doc, page, blank)
    painted = _finish_marks(page, findings, kept)
    objects |= _drop_links(doc, page, findings)
    return _Changed(numbers, blank + painted, hidden - numbers, silent, objects)


@dataclass(slots=True)
class _Changed:
    """What happened to one page."""

    gone: set[int]
    """Numbers of the glyphs taken out."""
    areas: list[BBox]
    """Where the page may look different now."""
    hidden: set[int]
    """Glyphs that are hidden and stay, because nobody asked to remove them."""
    silent: set[int]
    """Marked stretches that lost letters."""
    objects: set[int]
    """Links that were removed, and fields and comments that lost their text."""


# ----------------------------------------------- the same words behind the letters


_Described = tuple[list[Marked], dict[int, bytes]]


def _descriptions(doc: pymupdf.Document, page: pymupdf.Page) -> _Described | None:
    """The marked stretches of a page. None if there are none that say anything."""
    streams = {0: page.read_contents()}

    def form(owner: int, name: bytes) -> tuple[int, bytes] | None:
        holder = owner or page.xref
        while holder:
            kind, value = doc.xref_get_key(
                holder, f"Resources/XObject/{name.decode('latin-1')}"
            )
            if kind == "xref":
                xref = int(value.split()[0])
                if doc.xref_get_key(xref, "Subtype")[1] != "/Form":
                    return None
                streams[xref] = doc.xref_stream(xref) or b""
                return xref, streams[xref]
            up = doc.xref_get_key(holder, "Parent") if not owner else ("null", "")
            holder = int(up[1].split()[0]) if up[0] == "xref" else 0
        return None

    if not any(
        b"BDC" in (doc.xref_stream(xref) or b"")
        for xref in (*page.get_contents(), *(x[0] for x in page.get_xobjects()))
    ):
        return None
    return marked_stretches(streams[0], 0, form), streams


def _forget_descriptions(
    doc: pymupdf.Document, page: pymupdf.Page, before: _Described | None
) -> set[int]:
    """Remove what a screen reader would say for stretches that lost letters. MuPDF
    leaves it in place. Returns the numbers of these stretches, because the document
    structure can describe them once more."""
    if before is None:
        return set()
    # MuPDF drops a stretch that lost all its letters, so they cannot be counted off.
    # One that is still there exactly as it was has lost nothing
    new, streams = _descriptions(doc, page) or ([], {})
    old = Counter(mark.key for mark in before[0])
    still = Counter(mark.key for mark in new)
    marks: list[Marked] = []
    lost: list[Marked] = []
    for found, other, these in ((new, old, marks), (before[0], still, lost)):
        for mark in found:
            if other[mark.key] > 0:
                other[mark.key] -= 1
            else:
                these.append(mark)
    for number in {mark.stream for mark in marks}:
        inside = [mark for mark in marks if mark.stream == number]
        for name in {mark.name for mark in inside} - {""}:
            # Kept with the resources and only named in the content
            where = f"Resources/Properties/{name}"
            _drop_keys(doc, number or page.xref, DESCRIPTIONS, where)
        clean = without_descriptions(streams[number], inside)
        if clean != streams[number]:
            doc.update_stream(number or page.get_contents()[0], clean)
            if not number:
                doc.xref_set_key(page.xref, "Contents", f"{page.get_contents()[0]} 0 R")
    return {mark.mcid for mark in (*marks, *lost) if mark.mcid is not None}


_REFERENCE = re.compile(r"(\d+) 0 R")
_PART = re.compile(r"<<.*?>>")
_OBJECT = re.compile(r"/Obj (\d+) 0 R")


def _forget_structure(
    doc: pymupdf.Document, changed: dict[int, set[int]], objects: set[int]
) -> None:
    """Remove the spoken text of every part of the document structure that contains a
    changed stretch or one of these links and fields. `changed` has the numbers of the
    stretches for each page. The title of a part goes too, but not that of a chapter
    it is in.

    One pass over the file notes who contains what, then it goes up from the touched
    parts. Doing this page by page would be slow in a long document.
    """
    if not objects and not any(changed.values()):
        return
    above: dict[int, set[int]] = defaultdict(set)
    touched = []
    there_are = set(_objects(doc))
    for xref in there_are:
        kind, kids = doc.xref_get_key(xref, "K")
        number = doc.xref_get_key(xref, "MCID")
        shown = doc.xref_get_key(xref, "Obj")
        if kind == "null" and number[0] != "int" and shown[0] != "xref":
            continue
        if kind == "xref" and int(kids.split()[0]) in there_are:
            listed = doc.xref_object(int(kids.split()[0]), compressed=True)
            if listed[:1] == "[":
                kind, kids = "array", listed
        for kid in _REFERENCE.findall(_PART.sub(" ", kids)):
            above[int(kid)].add(xref)
        page = doc.xref_get_key(xref, "Pg")
        own = {int(page[1].split()[0])} if page[0] == "xref" else set(changed)
        marks = [(own, number[1])] if number[0] == "int" else []
        for part in _PART.findall(kids):
            there = re.search(r"/Pg (\d+) 0 R", part)
            inside = re.search(r"/MCID (\d+)", part)
            if inside:
                marks.append(({int(there[1])} if there else own, inside[1]))
        if kind in ("int", "array"):
            plain = _REFERENCE.sub(" ", _PART.sub(" ", kids))
            marks += [(own, n) for n in re.findall(r"\d+", plain)]
        named = _OBJECT.findall(f"/Obj {shown[1]}" if shown[0] == "xref" else kids)
        if any(
            int(n) in changed.get(p, ()) for pages, n in marks for p in pages
        ) or not objects.isdisjoint(map(int, named)):
            touched.append(xref)
            _drop_keys(doc, xref, ["T"])
    done = set(touched)
    while touched:
        xref = touched.pop()
        _drop_keys(doc, xref, DESCRIPTIONS)
        touched += above[xref] - done
        done |= above[xref]


# ------------------------------------------------------------ fields and comments

_HIDDEN_FLAGS = 2 | 32


def _clean_annotations(
    doc: pymupdf.Document, page: pymupdf.Page, glyphs: list[Glyph], remover: _Remover
) -> set[int]:
    """Letters drawn by a form field or a comment are not part of the page content.
    The value behind them has to go as well, or a viewer would draw it again. Returns
    the fields and comments that lost letters."""
    changed: set[int] = set()
    to_page = _to_page(page)
    items = [*page.annots(), *(w._annot for w in page.widgets())]
    for annot in items:
        waiting = [s for s in remover.spots if s.seen < len(s.remove)]
        if not waiting:
            break
        area = annot.rect + (-2, -2, 2, 2)
        if (
            annot.flags & _HIDDEN_FLAGS
            or annot.type[0] in (pymupdf.PDF_ANNOT_REDACT, pymupdf.PDF_ANNOT_POPUP)
            or not any(pymupdf.Point(s.x, s.y) in area for s in waiting)
        ):
            continue
        kind, value = doc.xref_get_key(annot.xref, "AP/N")
        if kind != "xref" or not doc.xref_is_stream(int(value.split()[0])):
            continue
        drawing = int(value.split()[0])
        plain = explicit(doc.xref_stream(drawing) or b"")
        if plain != doc.xref_stream(drawing):
            doc.update_stream(drawing, plain)
        shown = _mupdf.pdf_annot_transform(annot.this)
        remover.to_page = tuple(
            pymupdf.Matrix(*(getattr(shown, k) for k in "abcdef")) * to_page
        )
        remover.taken = []
        _mupdf.pdf_filter_annot_contents(
            pymupdf._as_pdf_document(doc), annot.this, _filter_options(remover)
        )
        if remover.taken:
            _forget_value(doc, annot.xref, [glyphs[n].text for n in remover.taken])
            changed.add(annot.xref)
    return changed


def _forget_value(doc: pymupdf.Document, xref: int, letters: list[str]) -> None:
    holder = xref
    keys: tuple[str, ...] = ("Contents", "RC")
    if doc.xref_get_key(xref, "Subtype")[1] == "/Widget":
        keys = ("V", "DV", "RV", "I")
        kinds = {doc.xref_get_key(xref, "FT")[1]}
        while doc.xref_get_key(holder, "Parent")[0] == "xref":
            holder = int(doc.xref_get_key(holder, "Parent")[1].split()[0])
            kinds.add(doc.xref_get_key(holder, "FT")[1])
            shared = len(_REFERENCE.findall(doc.xref_get_key(holder, "Kids")[1])) > 1
            if doc.xref_get_key(holder, "V")[0] != "null":
                if shared:
                    raise _CannotFix(())
                break
        else:
            holder = xref
        if not kinds & {"/Tx", "/Ch"}:
            raise _CannotFix(())
    gone = [re.escape(x) for text in letters for x in text if not x.isspace()]
    words = re.compile(r"\s*".join(gone))
    for key in keys:
        kind, value = doc.xref_get_key(holder, key)
        if kind == "string":
            left = words.sub("", value, count=1)
            if left == value:
                raise _CannotFix(())
            doc.xref_set_key(holder, key, encode_text(left.strip()).decode())
        elif kind != "null":
            # A value of another kind, such as a list of chosen lines or a stream
            doc.xref_set_key(holder, key, "null")


def _drop_links(
    doc: pymupdf.Document, page: pymupdf.Page, findings: dict[str, Finding]
) -> set[int]:
    """A link under a cover still knows its address, often a name or an email."""
    dropped = set()
    covers = [pymupdf.Rect(box) for f in findings.values() for box in f.covers]
    for link in page.get_links():
        area = link["from"]
        if any(
            abs(area & cover) >= 0.9 * abs(area) > 0
            for cover in covers
            if area.intersects(cover)
        ):
            dropped.add(link["xref"])
            page.delete_link(link)
    return dropped


# ----------------------------------------------------------- pictures under a cover


def _hidden_picture_areas(finding: Finding, pictures: list[ImageBox]) -> list[BBox]:
    """Where a picture below the cover may show the same words, as every scan does."""
    shape = finding.shape
    marked = finding.code == "redact_mark"
    if not marked and (
        shape is None or any(c.paint_order > shape.paint_order for c in finding.covered)
    ):
        return []
    if marked or (shape is not None and shape.region is None and not shape.clips):
        areas = list(finding.covers)
    else:
        areas = [
            (
                x0 - (y1 - y0) / 3,
                y0 - (y1 - y0) / 4,
                x1 + (y1 - y0) / 3,
                y1 + (y1 - y0) / 4,
            )
            for x0, y0, x1, y1 in (c.bbox for c in finding.covered)
        ]
    below = [
        picture.bbox
        for picture in pictures
        if marked
        or shape is None
        or picture.paint_order is None
        or picture.paint_order < shape.paint_order
    ]
    return [area for area in areas if any(intersect(area, box) for box in below)]


def _blank_pictures(
    doc: pymupdf.Document, page: pymupdf.Page, areas: list[BBox]
) -> pymupdf.Page:
    """Blank the pixels of all pictures in these areas, and nothing else."""
    others = [a.xref for a in page.annots(types=[pymupdf.PDF_ANNOT_REDACT])]
    for xref in others:
        doc.xref_set_key(xref, "Subtype", "/Square")  # MuPDF carries out every mark
    page = doc.reload_page(page)
    for area in areas:
        page.add_redact_annot(pymupdf.Rect(area), fill=False, cross_out=False)
    page.apply_redactions(
        images=_mupdf.PDF_REDACT_IMAGE_PIXELS,
        graphics=_mupdf.PDF_REDACT_LINE_ART_NONE,
        text=_mupdf.PDF_REDACT_TEXT_NONE,
    )
    for xref in others:
        doc.xref_set_key(xref, "Subtype", "/Redact")
    return doc.reload_page(page)


# ------------------------------------------------------------------ removal marks


def _finish_marks(
    page: pymupdf.Page, findings: dict[str, Finding], kept: list[Finding]
) -> list[BBox]:
    """Turn the marks whose text is now gone into solid boxes. Others stay marks."""
    used = {box for f in findings.values() for box in f.covers}
    open_boxes = {box for f in kept for box in f.covers}
    boxes: list[tuple[BBox, tuple]] = []
    done = []
    changed: list[BBox] = []
    for annot in page.annots(types=[pymupdf.PDF_ANNOT_REDACT]):
        areas = mark_areas(annot)
        if not used.intersection(areas):
            continue
        color = tuple(annot.colors.get("fill") or (0.0, 0.0, 0.0))
        if open_boxes.intersection(areas):
            areas = [area for area in areas if area in used - open_boxes]
        else:
            done.append(annot.xref)
            # Its own drawing goes too, and that can be larger than its lines
            changed.append(tuple(annot.rect))
        boxes += [(area, color) for area in areas]
    for xref in done:
        page.delete_annot(page.load_annot(xref))
    if boxes:
        to_file = ~_to_page(page)
        parts = []
        for area, color in boxes:
            rect = pymupdf.Rect(area) * to_file
            paint = {1: "g", 3: "rg", 4: "k"}[len(color)]
            parts.append(
                f"{' '.join(f'{c:.4f}' for c in color)} {paint} {rect.x0:.3f} "
                f"{rect.y0:.3f} {rect.width:.3f} {rect.height:.3f} re f"
            )
        pymupdf.TOOLS._insert_contents(
            page, ("q " + " ".join(parts) + " Q").encode(), True
        )
    return changed + [area for area, _ in boxes]


# ------------------------------------------------------- the same words elsewhere

_PREVIEW = re.compile(rb"<(/?)(?:\w+:)?(?:Thumbnails|PageInfo)\b[^<>]*>")


def _without_previews(metadata: bytes) -> bytes:
    """Metadata (XMP) without the small page pictures some programs put in it."""
    out: list[bytes] = []
    done = depth = 0
    for tag in _PREVIEW.finditer(metadata):
        if tag[0].endswith(b"/>"):
            continue
        if tag[1]:
            depth -= 1
            if depth == 0:
                done = tag.end()
        else:
            if depth <= 0:
                out.append(metadata[done : tag.start()])
                depth = 0
            depth += 1
    return b"".join(out) if depth > 0 else b"".join([*out, metadata[done:]])


def _forget_previews(doc: pymupdf.Document, pages: Iterable[int]) -> None:
    """Pictures of the changed pages from before, and the private copies some drawing
    programs keep of the whole file. Neither can be corrected, and nobody reads them."""
    for number in pages:
        _drop_keys(doc, doc.page_xref(number), ["Thumb"])
    for xref in _objects(doc):
        _drop_keys(doc, xref, ["PieceInfo"])
        if doc.xref_get_key(xref, "Subtype")[1] == "/XML" and doc.xref_is_stream(xref):
            before = doc.xref_stream(xref) or b""
            after = _without_previews(before)
            if after != before:
                doc.update_stream(xref, after)


_BLOCKS = "\u2588\u2588\u2588"
_MIN_WEIGHT = 3
_MAX_DRAWINGS = 5000


def readable_text(spans: Iterable[TextSpan], findings: list[Finding]) -> str:
    """What a reader can see on a page: everything that no finding calls hidden."""
    hidden = {n for f in findings for c in f.covered for n in c.glyphs}
    letters = sorted(
        (x for s in spans for x in s.chars if not hidden.intersection(x.glyphs)),
        key=lambda x: x.order,
    )
    parts, line = [], None
    for letter in letters:
        gap = "\n" if letter.line != line else " " if letter.space_before else ""
        parts.append(gap + letter.text)
        line = letter.line
    return "".join(parts)


def _painted_text(page: pymupdf.Page) -> str:
    """All letters of a page or drawing in paint order, hidden ones included."""
    parts = []
    last = None
    for glyph in _every_glyph(page):
        if last is not None:
            across, down = (
                b - a for a, b in zip(last.origin, glyph.origin, strict=True)
            )
            if abs(down) > 0.5 * glyph.size or not 0 <= across <= 3 * glyph.size:
                parts.append("\n")
        parts.append(glyph.text)
        last = glyph
    return "".join(parts)


def _squash(text: str) -> str:
    return "".join(text.split()).casefold()


@dataclass(frozen=True, slots=True)
class _Secret:
    """Removed words that must not be found anywhere else in the file."""

    letters: str

    @classmethod
    def of(cls, text: str) -> "_Secret | None":
        """None for very short words, which would match everywhere."""
        letters = _squash(text)
        weight = sum(2 if ord(c) >= 0x2E80 else c.isalnum() for c in letters)
        return cls(letters) if weight >= _MIN_WEIGHT else None

    def pattern(self) -> re.Pattern[str]:
        """Finds whole words, however they are spaced."""
        first, last = self.letters[0], self.letters[-1]
        before = r"(?<![^\W_])" if first.isalnum() and ord(first) < 0x2E80 else ""
        after = r"(?![^\W_])" if last.isalnum() and ord(last) < 0x2E80 else ""
        joined = r"\s*".join(map(re.escape, self.letters))
        return re.compile(before + joined + after, re.IGNORECASE)


def _found_in(secrets: list[_Secret], texts: list[str]) -> list[_Secret]:
    """The secrets that appear in any of the texts. Quick for many secrets, because
    a plain search over one long string rules out nearly all of them."""
    everything = "\n".join(map(_squash, texts))
    return [
        secret
        for secret in secrets
        if secret.letters in everything and any(map(secret.pattern().search, texts))
    ]


def _secrets(findings, readable: list[str]) -> list[_Secret]:
    """The removed words. Those that a reader can still see on some page are no
    secret, so they may stay in a bookmark or the title."""
    every = {s: None for f in findings for c in f.covered if (s := _Secret.of(c.text))}
    seen = set(_found_in(list(every), readable))
    return [secret for secret in every if secret not in seen]


def _contents(doc: pymupdf.Document) -> set[int]:
    return {xref for page in doc for xref in page.get_contents()}


def _hide_elsewhere(
    doc: pymupdf.Document, secrets: list[_Secret], contents: set[int], change: bool
) -> list[_Secret]:
    """Look for the words in every value and every readable stream: bookmarks, notes,
    properties, field values, descriptions. Returns those that were found. With
    `change` they are replaced by blocks. Attached files are not opened. Of page
    contents only the marks are read here: MuPDF reads what they paint, and what is
    still painted there is reported by the scan."""
    if not secrets:
        return []
    values: dict[int, bytes] = {}
    streams: dict[int, tuple[str, str]] = {}
    marked: list[tuple[int, int, bytes]] = []
    """Stream, page it is the content of or 0, and the content."""
    texts: list[str] = []

    def collect(text: str) -> None:
        texts.append(text)

    def collect_marks(xref: int, page: int, data: bytes) -> None:
        count = len(texts)
        rewrite_properties(data, collect)
        if len(texts) > count:
            marked.append((xref, page, data))

    for page in doc:
        if page.get_contents():
            collect_marks(page.get_contents()[0], page.xref, page.read_contents())
    for xref in _objects(doc):
        described = doc.xref_object(xref, compressed=True, ascii=True)
        if "(" in described or re.search(r"(?<!<)<[^<]", described):
            count = len(texts)
            raw = described.encode("latin-1", "replace")
            rewrite_strings(raw, collect)
            if len(texts) > count:
                values[xref] = raw
        if xref in contents or not doc.xref_is_stream(xref):
            continue
        if _may_hold_words(described):
            streams[xref] = _decoded(doc.xref_stream(xref) or b"")
            texts.append(streams[xref][1])
        elif re.search(r"/Subtype/Form|/PatternType", described):
            collect_marks(xref, 0, doc.xref_stream(xref) or b"")
    found = _found_in(secrets, texts)
    patterns = [secret.pattern() for secret in found]
    if not patterns or not change:
        return found

    def new_text(text: str) -> str | None:
        new = text
        for pattern in patterns:
            new = pattern.sub(_BLOCKS, new)
        return None if new == text else new

    for xref, raw in values.items():
        clean = rewrite_strings(raw, new_text)
        if clean != raw:
            doc.update_object(xref, clean.decode("latin-1"))
    for xref, (code, text) in streams.items():
        clean_text = new_text(text)
        if clean_text is not None:
            doc.update_stream(xref, clean_text.encode(code, "replace"))
    for xref, owner, data in marked:
        clean = rewrite_properties(data, new_text)
        if clean != data:
            doc.update_stream(xref, clean)
            if owner:
                doc.xref_set_key(owner, "Contents", f"{xref} 0 R")
    return found


def _decoded(stream: bytes) -> tuple[str, str]:
    """How a stream is written, and its text. Every stream can be read as latin-1."""
    marked = stream[:2] in (b"\xfe\xff", b"\xff\xfe")
    for code in ("utf-16", "utf-8") if marked else ("utf-8",):
        try:
            return code, stream.decode(code)
        except UnicodeDecodeError:
            continue
    return "latin-1", stream.decode("latin-1")


def _may_hold_words(described: str) -> bool:
    """Leaves out pictures, fonts, attached files, and drawings, which are painted
    and read by MuPDF instead."""
    return not re.search(
        r"/Subtype/(Image|Form|Type1C|CIDFontType0C|OpenType)|/Length1 |/EmbeddedFile"
        r"|/PatternType|/FunctionType|/ShadingType|/Type/(ObjStm|XRef)",
        described,
    )


def _unpainted_drawings(data: bytes, secrets: list[_Secret]) -> set[int]:
    """Drawings that hold the words although no page shows them. Each one is painted
    on a page of its own in a throwaway copy, so glyph codes are read by the font."""
    if not secrets:
        return set()
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        forms = [
            x
            for x in _objects(doc)
            if doc.xref_is_stream(x) and doc.xref_get_key(x, "Subtype")[1] == "/Form"
        ]
        if not forms:
            return set()
        if len(forms) > _MAX_DRAWINGS:
            raise _CannotFix(())
        known = set(_found_in(secrets, [_painted_text(page) for page in doc]))
        wanted = [secret for secret in secrets if secret not in known]
        found = set()
        contents = doc.get_new_xref()
        doc.update_object(contents, "<<>>")
        doc.update_stream(contents, b"/X Do")
        page = doc.new_page()
        doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
        for xref in forms:
            doc.xref_set_key(page.xref, "Resources", f"<</XObject<</X {xref} 0 R>>>>")
            page = doc.reload_page(page)
            if _found_in(wanted, [_painted_text(page)]):
                found.add(xref)
        return found
    finally:
        doc.close()


# ------------------------------------------------------------- is it really right


def _same_letters(before: list[Glyph], removed: set[int], after: list[Glyph]) -> bool:
    kept = [glyph for n, glyph in enumerate(before) if n not in removed]
    if len(kept) != len(after):
        return False
    return all(
        a.text == b.text
        and abs(a.origin[0] - b.origin[0]) < 0.1
        and abs(a.origin[1] - b.origin[1]) < 0.1
        and abs(a.size - b.size) < 0.1
        and a.look[0] == b.look[0]
        for a, b in zip(kept, after, strict=True)
    )


def _same_picture(
    before: pymupdf.Page, after: pymupdf.Page, allowed: list[BBox]
) -> bool:
    """Do both pages look alike outside the allowed boxes?"""
    size = max(before.rect.width * before.rect.height, 1.0)
    scale = min(_SCALE, (_MAX_PIXELS / size) ** 0.5)
    matrix = before.derotation_matrix * pymupdf.Matrix(scale, scale)
    a, b = (
        p.get_pixmap(matrix=matrix, colorspace=pymupdf.csGRAY, alpha=False)
        for p in (before, after)
    )
    if (a.width, a.height, a.stride) != (b.width, b.height, b.stride):
        return False
    if a.samples == b.samples:
        return True
    one, two = bytearray(a.samples), bytearray(b.samples)
    for x0, y0, x1, y1 in allowed:
        left = min(max(int(x0 * scale) - a.x - 1, 0), a.width)
        right = min(max(int(x1 * scale) - a.x + 2, left), a.width)
        blank = bytes(right - left)
        top = max(int(y0 * scale) - a.y - 1, 0)
        for y in range(top, min(int(y1 * scale) - a.y + 2, a.height)):
            row = slice(y * a.stride + left, y * a.stride + right)
            one[row] = two[row] = blank
    stray = 0
    for start in range(0, len(one), a.stride):
        row_a, row_b = one[start : start + a.stride], two[start : start + a.stride]
        if row_a != row_b:
            stray += sum(
                abs(p - q) > _PIXEL_STEP for p, q in zip(row_a, row_b, strict=True)
            )
            if stray > _STRAY_PIXELS:
                return False
    return True


@dataclass(slots=True)
class _Job:
    """What stays the same over all rounds."""

    data: bytes
    wanted: dict[str, Finding]
    others: list[Finding]
    readable: list[str]
    damaged: set[int]


def _write(
    job: _Job, todo: dict[str, Finding], manual: dict[str, Finding]
) -> tuple[bytes, dict[int, _Changed]]:
    """The new file, and what happened to each changed page."""
    pages: dict[int, dict[str, Finding]] = defaultdict(dict)
    for name, finding in todo.items():
        pages[finding.page_number - 1][name] = finding
    failed: set[str] = set()
    changed: dict[int, _Changed] = {}
    doc = pymupdf.open(stream=job.data, filetype="pdf")
    try:
        contents = _contents(doc)
        for number, findings in pages.items():
            kept = [f for f in manual.values() if f.page_number == number + 1]
            others = [f for f in job.others if f.page_number == number + 1]
            try:
                changed[number] = _clean_page(doc, number, findings, kept, others)
            except _CannotFix as problem:
                failed |= problem.ids or set(findings)
            except Exception:  # noqa: BLE001 - any failure means: not this way
                failed |= set(findings)
        if failed:
            raise _CannotFix(failed)
        _forget_structure(
            doc,
            {doc.page_xref(n): change.silent for n, change in changed.items()},
            {xref for change in changed.values() for xref in change.objects},
        )
        _forget_previews(doc, changed)
        contents |= _contents(doc)
        secrets = _secrets(todo.values(), job.readable)
        _hide_elsewhere(doc, secrets, contents, change=True)
        return doc.tobytes(**_SAVE), changed
    finally:
        doc.close()


def _empty_drawings(data: bytes, drawings: set[int]) -> bytes:
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        for xref in drawings:
            doc.update_stream(xref, b" ")
        return doc.tobytes(**_SAVE)
    finally:
        doc.close()


def _attempt(
    job: _Job, todo: dict[str, Finding], manual: dict[str, Finding]
) -> FixedCopy:
    """Remove everything in `todo`, or raise _CannotFix with what to leave out."""
    new, changed = _write(job, todo, manual)
    secrets = _secrets(todo.values(), job.readable)
    drawings = _unpainted_drawings(new, secrets)
    if drawings:
        new = _empty_drawings(new, drawings)
    # From here on the new file is only looked at, never changed
    copy = FixedCopy(
        new, list(todo), [n for n in job.wanted if n in manual], True, True, True
    )
    unchanged = _Changed(set(), [], set(), set(), set())
    failed: set[str] = set()
    before = pymupdf.open(stream=job.data, filetype="pdf")
    after = pymupdf.open(stream=new, filetype="pdf")
    try:
        marks_left = False
        for number in range(before.page_count):
            here = {n for n, f in todo.items() if f.page_number == number + 1}
            change = changed.get(number, unchanged)
            gone = change.gone
            old, now = _every_glyph(before[number]), _every_glyph(after[number])
            allowed = change.areas + [old[n].box for n in gone]
            for finding in todo.values():
                if finding.page_number == number + 1:
                    allowed += [span.bbox for span in finding.covered]
            if not _same_letters(old, gone, now) or (
                (number in changed or drawings)
                and not _same_picture(before[number], after[number], allowed)
            ):
                failed |= here or set(todo)
                continue
            known = {
                span.text
                for f in manual.values()
                if f.page_number == number + 1
                for span in f.covered
            }
            content = extract_page(after[number], number + 1)
            if content.error and number + 1 not in job.damaged:
                failed |= set(todo)
                continue
            marks_left = marks_left or bool(content.redactions)
            for finding in detect_page(content):
                if finding.verdict is Verdict.FAKE_REDACTION:
                    copy.leak_left = True
                    if not all(span.text in known for span in finding.covered):
                        failed |= here or set(todo)
            if number in changed:
                stay = [n for n in range(len(old)) if n not in gone]
                place = _places(painted_glyphs(after[number]), now)
                if any(
                    stay[place[n]] not in change.hidden
                    for f in _leaks(after[number], content)
                    for c in f.covered
                    for n in c.glyphs
                ):
                    failed |= here
        if failed:
            raise _CannotFix(failed)
        if marks_left:
            copy.notes.append("marks_left")
        if _is_signed(after):
            copy.notes.append("signature")
        left = _hide_elsewhere(after, secrets, _contents(after), change=False)
        if drawings and _unpainted_drawings(new, secrets):
            left = secrets
        if left:
            raise _CannotFix(
                name
                for name, f in todo.items()
                if any(_Secret.of(c.text) in left for c in f.covered)
            )
    finally:
        before.close()
        after.close()
    return copy


def _is_signed(doc: pymupdf.Document) -> bool:
    """The signature stays in the file, but it is for the original. Any viewer will
    say that the document was changed after signing, and that is the truth."""
    return any(
        doc.xref_get_key(x, "FT")[1] == "/Sig" and doc.xref_get_key(x, "V")[0] != "null"
        for x in _objects(doc)
    )


def make_fixed_copy(
    data: bytes,
    wanted: dict[str, Finding],
    others: list[Finding],
    readable: list[str],
    damaged: set[int],
) -> FixedCopy:
    """Remove the wanted findings from a copy of the file. The original is only read.
    A finding that cannot be removed, or whose removal cannot be checked to the end,
    is listed for a manual fix.

    `others` are the findings nobody asked to remove. `readable` is what can be seen
    on each page. Pages in `damaged` could not be read
    to the end, so writing them again would lose what comes after the damage.
    """
    job = _Job(data, wanted, others, readable, damaged)
    manual = {
        name: f
        for name, f in wanted.items()
        if not f.covered or f.page_number in damaged
    }
    for _ in range(_MAX_ROUNDS):
        todo = {name: f for name, f in wanted.items() if name not in manual}
        if not todo:
            break
        try:
            return _attempt(job, todo, manual)
        except _CannotFix as problem:
            manual |= {name: wanted[name] for name in problem.ids or todo}
        except Exception:  # noqa: BLE001 - a new file nobody could check is no answer
            break
    return FixedCopy(manual=list(wanted), leak_left=bool(wanted))
