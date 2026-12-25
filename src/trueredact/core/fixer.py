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
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import pairwise

import pymupdf
import pymupdf.mupdf as _mupdf

from .content import (
    Marked,
    encode_text,
    explicit,
    marked_stretches,
    rewrite_strings,
    without_descriptions,
)
from .detector import detect_page
from .extractor import (
    Glyph,
    all_layers,
    extract_page,
    mark_areas,
    page_images,
    painted_glyphs,
)
from .geometry import BBox, intersect
from .models import Finding, ImageBox, PageContent, Verdict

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
        while after < len(glyphs) and _is_accent(glyphs[after].text):
            wide.add(after)
            after += 1
    return wide


def _is_accent(text: str) -> bool:
    return bool(text) and all(unicodedata.category(c)[0] == "M" for c in text)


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
) -> tuple[set[int], list[BBox], set[int]]:
    """Take the findings out of one page. `kept` are leaks that have to stay.

    Returns the numbers of the glyphs, the areas that may look different now, and the
    marked stretches that lost letters.
    """
    page = doc[number]
    glyphs = _every_glyph(page)
    place = _places(painted_glyphs(page), glyphs)
    pictures = [i for i in page_images(page) if not i.gradient]
    owner: dict[int, str] = {}
    numbers: set[int] = set()
    for name, finding in findings.items():
        for span in finding.covered:
            # A finding on a hidden layer already counts the glyphs of all layers
            layered = finding.code == "hidden_layer"
            named = [n if layered else place[n] for n in span.glyphs]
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
    _clean_annotations(doc, page, glyphs, remover)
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
    _drop_links(doc, page, findings)
    return numbers, blank + painted, silent


# ----------------------------------------------- the same words behind the letters


_Described = tuple[list[Marked], dict[int, bytes]]


def _descriptions(doc: pymupdf.Document, page: pymupdf.Page) -> _Described | None:
    """The described stretches of a page. None if the file has no descriptions."""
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

    if doc.xref_get_key(doc.pdf_catalog(), "StructTreeRoot")[0] == "null" and not any(
        b"ActualText" in (doc.xref_stream(xref) or b"")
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
    after = _descriptions(doc, page)
    if after is None:
        return set()
    marks, streams = after
    if len(marks) == len(before[0]):
        marks = [
            new
            for old, new in zip(before[0], marks, strict=True)
            if old.shown != new.shown
        ]
    for number in {mark.stream for mark in marks}:
        inside = [mark for mark in marks if mark.stream == number]
        clean = without_descriptions(streams[number], inside)
        if clean != streams[number]:
            doc.update_stream(number or page.get_contents()[0], clean)
            if not number:
                doc.xref_set_key(page.xref, "Contents", f"{page.get_contents()[0]} 0 R")
    return {mark.mcid for mark in marks if mark.mcid is not None}


_REFERENCE = re.compile(r"(\d+) 0 R")
_PART = re.compile(r"<<.*?>>")


def _forget_structure(doc: pymupdf.Document, changed: dict[int, set[int]]) -> None:
    """Remove the spoken text of every part of the document structure that contains a
    changed stretch. `changed` has the numbers of the stretches for each page.

    One pass over the file notes who contains what, then it goes up from the touched
    parts. Doing this page by page would be slow in a long document.
    """
    if not any(changed.values()):
        return
    above: dict[int, set[int]] = defaultdict(set)
    touched = []
    for xref in range(1, doc.xref_length()):
        kind, kids = doc.xref_get_key(xref, "K")
        number = doc.xref_get_key(xref, "MCID")
        if kind == "null" and number[0] != "int":
            continue
        if kind == "xref" and doc.xref_object(int(kids.split()[0]))[:1] == "[":
            kind, kids = "array", doc.xref_object(int(kids.split()[0]), compressed=True)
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
        if any(int(n) in changed.get(p, ()) for pages, n in marks for p in pages):
            touched.append(xref)
    done = set(touched)
    while touched:
        xref = touched.pop()
        if doc.xref_get_key(xref, "ActualText")[0] == "string":
            doc.xref_set_key(xref, "ActualText", "null")
        touched += above[xref] - done
        done |= above[xref]


# ------------------------------------------------------------ fields and comments

_HIDDEN_FLAGS = 2 | 32


def _clean_annotations(
    doc: pymupdf.Document, page: pymupdf.Page, glyphs: list[Glyph], remover: _Remover
) -> None:
    """Letters drawn by a form field or a comment are not part of the page content.
    The value behind them has to go as well, or a viewer would draw it again."""
    to_page = _to_page(page)
    items = [*page.annots(), *(w._annot for w in page.widgets())]
    for annot in items:
        waiting = [s for s in remover.spots if s.seen < len(s.remove)]
        if not waiting:
            return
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
) -> None:
    """A link under a cover still knows its address, often a name or an email."""
    covers = [pymupdf.Rect(box) for f in findings.values() for box in f.covers]
    for link in page.get_links():
        area = link["from"]
        if any(
            abs(area & cover) >= 0.9 * abs(area) > 0
            for cover in covers
            if area.intersects(cover)
        ):
            page.delete_link(link)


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

_BLOCKS = "\u2588\u2588\u2588"
_MIN_WEIGHT = 3
_MAX_DRAWINGS = 5000


def readable_text(content: PageContent, findings: list[Finding]) -> str:
    """What a reader can see on a page: everything that no finding calls hidden."""
    hidden = {n for f in findings for c in f.covered for n in c.glyphs}
    letters = sorted(
        (
            x
            for s in content.spans
            for x in s.chars
            if not hidden.intersection(x.glyphs)
        ),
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
) -> bool:
    """Look for the words in every value and every readable stream: bookmarks, notes,
    properties, field values, descriptions. True if any was found. With `change` they
    are replaced by blocks. Attached files are not opened. Page contents are left out:
    MuPDF reads those, and what is still painted there is reported by the scan."""
    if not secrets:
        return False
    values: dict[int, bytes] = {}
    streams: dict[int, tuple[str, str]] = {}
    texts: list[str] = []

    def collect(text: str) -> None:
        texts.append(text)

    for xref in range(1, doc.xref_length()):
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
            stream = doc.xref_stream(xref) or b""
            for code in ("utf-8", "utf-16"):
                try:
                    texts.append(stream.decode(code))
                except UnicodeDecodeError:
                    continue
                streams[xref] = (code, texts[-1])
                break
    patterns = [secret.pattern() for secret in _found_in(secrets, texts)]
    if not patterns:
        return False

    def new_text(text: str) -> str | None:
        new = text
        for pattern in patterns:
            new = pattern.sub(_BLOCKS, new)
        return None if new == text else new

    for xref, raw in values.items() if change else ():
        clean = rewrite_strings(raw, new_text)
        if clean != raw:
            doc.update_object(xref, clean.decode("latin-1"))
    for xref, (code, text) in streams.items() if change else ():
        clean_text = new_text(text)
        if clean_text is not None:
            doc.update_stream(xref, clean_text.encode(code))
    return True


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
            for x in range(1, doc.xref_length())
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
    readable: list[str]
    damaged: set[int]


def _write(job: _Job, todo: dict[str, Finding], manual: dict[str, Finding]):
    """The new file, and for each changed page the glyphs taken out and the areas
    that may look different."""
    pages: dict[int, dict[str, Finding]] = defaultdict(dict)
    for name, finding in todo.items():
        pages[finding.page_number - 1][name] = finding
    failed: set[str] = set()
    changed: dict[int, tuple[set[int], list[BBox]]] = {}
    spoken: dict[int, set[int]] = {}
    doc = pymupdf.open(stream=job.data, filetype="pdf")
    try:
        contents = _contents(doc)
        for number, findings in pages.items():
            kept = [f for f in manual.values() if f.page_number == number + 1]
            try:
                gone, areas, silent = _clean_page(doc, number, findings, kept)
                changed[number] = gone, areas
                spoken[doc.page_xref(number)] = silent
            except _CannotFix as problem:
                failed |= problem.ids or set(findings)
            except Exception:  # noqa: BLE001 - any failure means: not this way
                failed |= set(findings)
        if failed:
            raise _CannotFix(failed)
        _forget_structure(doc, spoken)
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
    failed: set[str] = set()
    before = pymupdf.open(stream=job.data, filetype="pdf")
    after = pymupdf.open(stream=new, filetype="pdf")
    try:
        marks_left = False
        for number in range(before.page_count):
            gone, areas = changed.get(number, (set(), []))
            old, now = _every_glyph(before[number]), _every_glyph(after[number])
            allowed = areas + [old[n].box for n in gone]
            for finding in todo.values():
                if finding.page_number == number + 1:
                    allowed += [span.bbox for span in finding.covered]
            if not _same_letters(old, gone, now) or (
                (number in changed or drawings)
                and not _same_picture(before[number], after[number], allowed)
            ):
                here = {n for n, f in todo.items() if f.page_number == number + 1}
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
                        copy.rescan = False
        if failed:
            raise _CannotFix(failed)
        if marks_left:
            copy.notes.append("marks_left")
        if _is_signed(after):
            copy.notes.append("signature")
        copy.text_gone = not _hide_elsewhere(
            after, secrets, _contents(after), change=False
        )
    finally:
        before.close()
        after.close()
    if drawings and _unpainted_drawings(new, secrets):
        copy.text_gone = False
    return copy


def _is_signed(doc: pymupdf.Document) -> bool:
    """The signature stays in the file, but it is for the original. Any viewer will
    say that the document was changed after signing, and that is the truth."""
    return any(
        doc.xref_get_key(x, "FT")[1] == "/Sig" and doc.xref_get_key(x, "V")[0] != "null"
        for x in range(1, doc.xref_length())
    )


def make_fixed_copy(
    data: bytes, wanted: dict[str, Finding], readable: list[str], damaged: set[int]
) -> FixedCopy:
    """Remove the wanted findings from a copy of the file. The original is only read.

    `readable` is what can be seen on each page. Pages in `damaged` could not be read
    to the end, so writing them again would lose what comes after the damage.
    """
    job = _Job(data, wanted, readable, damaged)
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
            copy = _attempt(job, todo, manual)
        except _CannotFix as problem:
            manual |= {name: wanted[name] for name in problem.ids or todo}
            continue
        if not (copy.rescan and copy.text_gone and copy.neighbours_kept):
            copy.data = None
            copy.removed = []
        return copy
    return FixedCopy(manual=list(wanted), leak_left=bool(wanted))
