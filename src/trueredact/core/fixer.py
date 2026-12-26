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
from collections.abc import Callable, Iterable, Iterator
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
    name_bytes,
    name_value,
    remarks,
    rewrite_properties,
    rewrite_strings,
    stream_readings,
    string_readings,
    string_value,
    tokens,
    without_descriptions,
)
from .detector import (
    _HALF_LOST,
    UNLIKE,
    _invisible,
    _letter,
    _patch,
    coverage,
    detect_page,
    is_legible,
)
from .exempt import is_common_face, pdf_words
from .extractor import (
    Glyph,
    _diagnostics_lock,
    _glyphs,
    _mupdf_errors,
    _rough_letters,
    _span,
    drawings,
    extract_page,
    mark_areas,
    page_images,
    painted_glyphs,
    read_letters,
    text_trace,
)
from .fonts import fonts_of, inherited, letters_of
from .geometry import BBox, intersect, union
from .layers import all_layers, layers_of
from .leftovers import holding, left_in
from .models import (
    ALIKE,
    Char,
    CoveredSpan,
    Finding,
    ImageBox,
    PageContent,
    Pixels,
    ShapeObject,
    TextSpan,
    Verdict,
)
from .order import PaintOrder
from .pictures import (
    Blanked,
    Used,
    forget,
    hidden_in,
    old_left,
    replaced,
    showing_below,
    shows_below,
)
from .pixels import PagePixels
from .words import (
    UNKNOWN,
    Secret,
    address_around,
    found_in,
    hide,
    is_nameless,
    matches,
    over_lines,
    secrets_in,
    words_beside_addresses,
)
from .workload import too_much

_MAX_READINGS = 6
"""How often one text may be changed, each time in another encoding."""
_MAX_ROUNDS = 4
_MAX_PIXELS = 4_000_000
_SCALE = 1.5
_PIXEL_STEP = 32
"""Grey steps out of 255. Rewritten numbers move an edge by a hair at most."""

_STRAY_PIXELS = 6

_SOLID = 0.99
"""Opacity from which nothing shows through a cover."""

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
    text under them are still marks. letter_order: a font numbers the letters in the
    order in which they came up, so it still says something about the removed text."""
    reason: str = ""
    """Why there is no new file, if the spots in `manual` are not the reason."""
    reason_code: str = ""
    """The same for a program: unsearchable_font, unreadable_object, too_heavy or
    check_failed."""
    elsewhere: list[dict] = field(default_factory=list)
    """Removed words that a reader can still see: {"text": str, "pages": [int]}."""
    pictures: list[int] = field(default_factory=list)
    """Pages that still show a picture of which a part was blanked in another place."""
    left: list[str] = field(default_factory=list)
    """Why it would be wrong to say that nothing of the removed text is left: uncovered,
    ordinary, undecided or picture."""


class _CannotFix(Exception):
    """These findings cannot be removed without harm."""

    def __init__(self, ids, reason: str = "") -> None:
        self.ids = set(ids)
        self.reason = reason
        super().__init__(", ".join(self.ids))


class _Unreadable(Exception):
    """Part of the file cannot be read, so nobody can say what is in it."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


class Progress:
    """Tells how far the work is. A second try adds to the total."""

    def __init__(self, tell: Callable[[int, int], object] | None = None) -> None:
        self._tell = tell
        self.done = self.total = 0

    def step(self) -> None:
        self.done += 1
        self.total = max(self.total, self.done)
        if self._tell is not None:
            self._tell(self.done, self.total)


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


def _left_hidden(
    page: pymupdf.Page, content: PageContent, fixed: list[Finding]
) -> set[int]:
    """Numbers of the letters nobody can see now: all that leak, and at the places that
    were fixed also those the detector is only unsure about."""
    if content.skimmed:
        return set()
    places = [box for f in fixed for box in (*f.covers, *(c.bbox for c in f.covered))]
    return {
        n
        for f in detect_page(_read_closely(page, content))
        if f.code != "hidden_layer"
        for c in f.covered
        if f.verdict is Verdict.FAKE_REDACTION
        or any(coverage(c.bbox, box) >= 0.5 for box in places)
        for n in c.glyphs
    }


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


_SAME = 0.1
_PAINTS_PATH = (
    _mupdf.FZ_CULL_PATH_FILL,
    _mupdf.FZ_CULL_PATH_STROKE,
    _mupdf.FZ_CULL_PATH_FILL_STROKE,
)


_Part = tuple[BBox, bool]
"""The box of one part of a path, and is it drawn as a line?"""


class _Remover(_mupdf.PdfSanitizeFilterOptions2):
    """Answers MuPDF for every glyph: does this one stay?

    Glyphs are recognised by place. Several can share one place, like the old and the
    new number on a slide, so there they are told apart by the order they are painted.
    """

    _CELL = 2.0

    def __init__(
        self, glyphs: list[Glyph], numbers: set[int], to_page, drawn: list[_Part]
    ) -> None:
        """`drawn` are parts of paths that have to go as well."""
        super().__init__()
        self.use_virtual_text_filter()
        if drawn:
            self.use_virtual_culler()
        self.drawn: dict[tuple[int, int], set[_Part]] = {}
        for box, stroked in drawn:
            x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            for dx in (-_SAME, _SAME):
                for dy in (-_SAME, _SAME):
                    cell = self._cell(x + dx, y + dy)
                    self.drawn.setdefault(cell, set()).add((box, stroked))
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

    def culler(self, ctx, bbox, kind) -> int:
        """Asked for every part of a path. The box of a line is larger than the line on
        all sides, by a number that depends on its width and corners."""
        if kind not in _PAINTS_PATH:
            return 0
        rect = pymupdf.Rect(bbox.x0, bbox.y0, bbox.x1, bbox.y1)
        a, b, c, d = rect * pymupdf.Matrix(self.to_page)
        for one, stroked in self.drawn.get(self._cell((a + c) / 2, (b + d) / 2), ()):
            if stroked != (kind != _mupdf.FZ_CULL_PATH_FILL):
                continue
            sides = (one[0] - a, one[1] - b, c - one[2], d - one[3])
            more = max(sides[0], 0.0) if stroked else 0.0
            if all(abs(side - more) <= _SAME for side in sides):
                return 1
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
    content = extract_page(page, number + 1)
    leaks = _leaks(page, content)
    findings = _completed(findings, [*kept, *others], leaks)
    reported = {
        n if f.code == "hidden_layer" else place[n]
        for f in (*kept, *others)
        for c in f.covered
        for n in c.glyphs
    }
    hidden = {place[n] for f in leaks for c in f.covered for n in c.glyphs}
    pictures = [i for i in page_images(page) if not i.gradient]
    blank = [
        area
        for finding in findings.values()
        for area in _hidden_picture_areas(finding, pictures)
    ]
    stacked = showing_below(
        page,
        [
            area
            for finding in findings.values()
            if finding.shape is None and finding.code in ("covered", "image_over")
            for area in _below_picture(finding, pictures)
        ],
    )
    blank += stacked
    copied: list[BBox] = []
    if pictures:
        # Whatever else covers a picture, such as a pattern or a hundred lines
        for name, finding in findings.items():
            places = [
                x
                for x in _letter_places(finding, margin=True)
                if not any(coverage(x, area) > 0.99 for area in blank)
            ]
            (copied if _is_copy(name) else blank).extend(hidden_in(page, places))
    original = Used(doc).by(page) if blank or copied else None
    owner: dict[int, str] = {}
    numbers: set[int] = set()
    looks: list[BBox] = []
    nameless: dict[str, str] = {}
    for name, finding in findings.items():
        # A finding on a hidden layer already counts the glyphs of all layers
        layered = finding.code == "hidden_layer"
        found = [n for span in finding.covered for n in span.glyphs]
        named = found if layered else [place[n] for n in found]
        owner |= dict.fromkeys(named, name)
        wide = _widen(glyphs, set(named))
        numbers |= wide
        said = _spelled(glyphs, wide)
        if UNKNOWN in said:
            nameless[name] = said
        if not _is_copy(name):
            # Nobody could see the letters of a copy, so nothing may look different there
            looks += [glyphs[n].box for n in wide]
            looks += [span.bbox for span in finding.covered]
    under = _under_covers(content, findings.values())
    numbers |= _widen(glyphs, {place[n] for n in under} - reported)
    _prepare(doc, page)
    page = doc.reload_page(page)
    described = _descriptions(doc, page)
    drawn, _ = _drawn_below(page, content, findings)
    remover = _Remover(glyphs, numbers, _to_page(page), drawn)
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
    old = Blanked()
    if original:
        before = Used(doc).by(page)
        page = _blank_pictures(doc, page, blank + copied, stacked)
        old = replaced(doc, original, before, Used(doc).by(page))
    painted = _finish_marks(page, findings, kept)
    objects |= _drop_links(doc, page, findings)
    looks += blank + painted
    return _Changed(
        numbers,
        looks,
        hidden - numbers,
        reported,
        silent,
        objects,
        nameless,
        blank + copied,
        old,
    )


class _Bands:
    """Boxes by their height on the page, so that a letter is compared with the few
    beside it and not with all of a page full of covers."""

    def __init__(self, items: Iterable[tuple[BBox, object]]) -> None:
        self._bands: dict[int, list] = defaultdict(list)
        for box, item in items:
            for band in range(self._band(box[1] - 1), self._band(box[3] + 1) + 1):
                self._bands[band].append(item)

    @staticmethod
    def _band(y: float) -> int:
        return int(min(max(y, -1000.0), 20_000.0) // 20)

    def at(self, y: float) -> list:
        return self._bands.get(self._band(y), [])

    def touching(self, box: BBox) -> list:
        """Everything in the same bands. Something can be in more than one."""
        first, last = self._band(box[1]), self._band(box[3])
        if last - first >= len(self._bands):
            bands = [b for b in self._bands if first <= b <= last]
        else:
            bands = [*range(first, last + 1)]
        found = [item for band in bands for item in self._bands.get(band, ())]
        return [*dict.fromkeys(found)]


def _under_covers(content: PageContent, findings: Iterable[Finding]) -> set[int]:
    """Numbers of all glyphs painted before a solid cover of these findings and wholly
    inside it. A finding leaves out those that look like harmless copies, such as the
    EUR of an old price below the new one. Nothing on the page may look different
    without them, and the caller checks that."""
    boxes = {box for f in findings for box in f.covers}
    solid = _Bands(
        (shape.bbox, shape)
        for shape in content.shapes
        if shape.bbox in boxes
        and (shape.alpha is None or shape.alpha >= _SOLID)
        and shape.blend == "Normal"
    )
    return {
        n
        for span in content.spans
        for char in span.chars
        for shape in solid.at(char.bbox[1])
        if span.paint_order < shape.paint_order and _is_inside(char.bbox, shape)
        for n in char.glyphs
    }


_FEW_LINES = 6
"""A frame or a line below the words has fewer. Letters have more."""


def _drawn_below(
    page: pymupdf.Page, content: PageContent, findings: dict[str, Finding]
) -> tuple[list[_Part], set[str]]:
    """Paths under the covers of these findings, at the place of the words. They can be
    the same words once more, drawn as shapes. First the boxes of those that lie wholly
    under a cover, then the findings that have something like letters there."""
    boxes = {box for f in findings.values() for box in f.covers}
    if not boxes:
        return [], set()
    solid: dict[BBox, int] = {}
    for shape in content.shapes:
        if (
            shape.bbox in boxes
            and (shape.alpha is None or shape.alpha >= _SOLID)
            and shape.blend == "Normal"
        ):
            solid[shape.bbox] = max(shape.paint_order, solid.get(shape.bbox, 0))
    for image in content.images:
        if image.bbox in boxes and image.paint_order is not None:
            solid[image.bbox] = max(image.paint_order, solid.get(image.bbox, 0))
    places = [
        (name, place, finding)
        for name, finding in findings.items()
        if finding.covers
        for place in _letter_places(finding, margin=True)
    ]
    near = _Bands((place, i) for i, (_, place, _) in enumerate(places))
    whole: list[_Part] = []
    stay: list[_Part] = []
    like_letters: set[str] = set()
    for order, path in drawings(page):
        box = tuple(path["rect"])
        for name, place, finding in (places[i] for i in near.touching(box)):
            if not _touch(box, place):
                continue
            if finding.code == "redact_mark":
                over = [*finding.covers]
            elif solid.keys().isdisjoint(finding.covers):
                # Nobody knows what covers it, so the page has to tell
                flat = content.pixels is not None and content.pixels.is_flat(place)
                over = [place] if flat else []
            else:
                over = [
                    cover
                    for cover in finding.covers
                    if solid.get(cover, -1) > order and _touch(cover, place)
                ]
            lines, parts = _lines_and_parts(path["items"])
            stroked = "s" in path["type"]
            wide = 0.75 * (path.get("width") or 0.0) if stroked else 0.0
            painted = (box[0] - wide, box[1] - wide, box[2] + wide, box[3] + wide)
            hidden = any(_holds(cover, painted) for cover in over)
            (whole if hidden else stay).extend((part, stroked) for part in parts)
            if over and sum(_holds(place, line) for line in lines) >= _FEW_LINES:
                like_letters.add(name)
    # A cover can be as large as something below it, and only the box tells them apart
    return _without(whole, stay), like_letters


def _without(parts: list[_Part], others: list[_Part]) -> list[_Part]:
    """Those that cannot be taken for one of the others. A line is told by its middle."""
    near: dict[tuple[int, int], set[_Part]] = defaultdict(set)

    def middle(box: BBox) -> tuple[float, float]:
        return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2

    def alike(one: _Part, other: _Part) -> bool:
        a, b = (
            (one[0], other[0])
            if one[1] != other[1] or not one[1]
            else (
                middle(one[0]),
                middle(other[0]),
            )
        )
        return all(abs(x - y) < 0.5 for x, y in zip(a, b, strict=True))

    for other in others:
        x, y = middle(other[0])
        near[int(x), int(y)].add(other)
    kept = []
    for part in set(parts):
        x, y = middle(part[0])
        around = (
            other
            for i in (-1, 0, 1)
            for j in (-1, 0, 1)
            for other in near.get((int(x) + i, int(y) + j), ())
        )
        if not any(alike(part, other) for other in around):
            kept.append(part)
    return kept


def _lines_and_parts(items: list[tuple]) -> tuple[list[BBox], list[BBox]]:
    """The boxes of the lines and curves, and of the closed parts they make."""
    lines: list[BBox] = []
    parts: list[BBox] = []
    end = None
    for kind, *points in items:
        if kind == "re":
            parts.append(tuple(points[0]))
            end = None
            continue
        points = [tuple(p) for p in (points[0] if kind == "qu" else points)]
        xs, ys = zip(*points, strict=True)
        box = (min(xs), min(ys), max(xs), max(ys))
        if kind == "qu":
            parts.append(box)
            end = None
            continue
        lines.append(box)
        if end == points[0]:
            parts[-1] = union((parts[-1], box))
        else:
            parts.append(box)
        end = points[-1]
    return lines, parts


def _touch(a: BBox, b: BBox) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _holds(outer: BBox, inner: BBox) -> bool:
    return (
        inner[0] >= outer[0] - 0.5
        and inner[1] >= outer[1] - 0.5
        and inner[2] <= outer[2] + 0.5
        and inner[3] <= outer[3] + 0.5
    )


def _is_inside(box: BBox, shape: ShapeObject) -> bool:
    x0, y0, x1, y1 = box
    return all(
        shape.paints(x, y)
        for x, y in (
            *((x0, y0), (x1, y0), (x0, y1), (x1, y1)),
            ((x0 + x1) / 2, (y0 + y1) / 2),
        )
    )


def _spelled(glyphs: list[Glyph], numbers: set[int]) -> str:
    """The text of these glyphs as painted. Accents without a name are left out: the
    letter below them has one. Gaps are no help here, because the pieces of an Indic
    syllable are painted out of order."""
    parts: list[str] = []
    last = -1
    for number in sorted(numbers):
        if number != last + 1:
            parts.append(" ")
        last = number
        if glyphs[number].text != UNKNOWN or not _is_accent(glyphs[number]):
            parts.append(glyphs[number].text)
    return "".join(parts)


@dataclass(slots=True)
class _Changed:
    """What happened to one page."""

    gone: set[int]
    """Numbers of the glyphs taken out."""
    areas: list[BBox]
    """Where the page may look different now."""
    hidden: set[int]
    """Glyphs that are hidden and stay, because nobody asked to remove them."""
    reported: set[int]
    """Glyphs of the findings that stay."""
    silent: set[int]
    """Marked stretches that lost letters."""
    objects: set[int]
    """Links that were removed, and fields and comments that lost their text."""
    nameless: dict[str, str]
    """What each finding says as painted, if it has letters without a name. The scan
    leaves some of those out."""
    blank: list[BBox]
    """Where the pictures of the page were blanked."""
    old: Blanked
    """The pictures from before."""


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


_REFERENCE = re.compile(r"(?<!\d)(\d++) 0 R")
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
        # Without an end, each of many beginnings would be read to the end of the text
        end = kids.rfind(">>") + 2
        parts, rest = _PART.findall(kids, 0, end), _PART.sub(" ", kids[:end])
        rest += kids[end:]
        for kid in _REFERENCE.findall(rest):
            above[int(kid)].add(xref)
        page = doc.xref_get_key(xref, "Pg")
        own = {int(page[1].split()[0])} if page[0] == "xref" else set(changed)
        marks = [(own, number[1])] if number[0] == "int" else []
        for part in parts:
            there = re.search(r"/Pg (\d+) 0 R", part)
            inside = re.search(r"/MCID (\d+)", part)
            if inside:
                marks.append(({int(there[1])} if there else own, inside[1]))
        if kind in ("int", "array"):
            plain = _REFERENCE.sub(" ", rest)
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
    remover.drawn = {}  # Their boxes stay. MuPDF paints fields above comments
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
    gone = "".join(x for text in letters for x in text if not x.isspace())
    for key in keys:
        kind, value = doc.xref_get_key(holder, key)
        if kind == "string":
            places = [n for n, x in enumerate(value) if not x.isspace()]
            at = "".join(value[n] for n in places).find(gone)
            if at < 0 or not gone:
                raise _CannotFix(())
            left = value[: places[at]] + value[places[at + len(gone) - 1] + 1 :]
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


def _below_picture(finding: Finding, pictures: list[ImageBox]) -> list[BBox]:
    """The letters that a picture hides, with a margin that stays under the picture."""
    areas = []
    for x0, y0, x1, y1 in (c.bbox for c in finding.covered):
        wide, high = (y1 - y0) / 3, (y1 - y0) / 4
        over = [p.bbox for p in pictures if coverage((x0, y0, x1, y1), p.bbox) > 0.9]
        if len(over) > 1:
            a, b, c, d = over[-1]
            areas.append(
                (
                    max(x0 - wide, a),
                    max(y0 - high, b),
                    min(x1 + wide, c),
                    min(y1 + high, d),
                )
            )
    return areas


def _letter_places(finding: Finding, margin: bool = False) -> list[BBox]:
    """Where the letters of a finding are, as far as its plain covers go. Recognised
    words sit loosely on a scan, so to blank it a margin is added."""
    places = []
    plain = [] if finding.shape is None or finding.shape.region else finding.covers
    for x0, y0, x1, y1 in (c.bbox for c in finding.covered):
        wide, high = ((y1 - y0) / 3, (y1 - y0) / 4) if margin else (0.0, 0.0)
        box = (x0 - wide, y0 - high, x1 + wide, y1 + high)
        parts = [part for cover in plain if (part := intersect(box, cover))]
        # Of a cover made of many lines only those are known that were needed to tell
        places.append(union(parts) if 0 < len(parts) < 3 else box)
    return places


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
    doc: pymupdf.Document, page: pymupdf.Page, areas: list[BBox], stacked: list[BBox]
) -> pymupdf.Page:
    """Blank the pixels of all pictures in these areas, and nothing else. Where one of
    them is the cover, in the `stacked` areas, it loses its pixels too, so the place gets
    the colour that most of it had."""
    colours = {
        area: page.get_pixmap(
            clip=pymupdf.Rect(area) * page.rotation_matrix, alpha=False
        ).color_topusage()[1]
        for area in stacked
    }
    others = [a.xref for a in page.annots(types=[pymupdf.PDF_ANNOT_REDACT])]
    for xref in others:
        doc.xref_set_key(xref, "Subtype", "/Square")  # MuPDF carries out every mark
    page = doc.reload_page(page)
    for area in areas:
        colour = colours.get(area)
        fill = [value / 255 for value in colour] if colour else False
        page.add_redact_annot(pymupdf.Rect(area), fill=fill, cross_out=False)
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


def _forget_previews(doc: pymupdf.Document, pages: Iterable[int], old: Blanked) -> None:
    """Pictures of the changed pages from before, and the private copies some drawing
    programs keep of the whole file. Neither can be corrected, and nobody reads them.
    The pictures are added to `old`, because something else may name them too."""
    for number in pages:
        small = doc.xref_get_key(doc.page_xref(number), "Thumb")
        if small[0] == "xref":
            old.numbers.add(int(small[1].split()[0]))
        _drop_keys(doc, doc.page_xref(number), ["Thumb"])
    for xref in _objects(doc):
        _drop_keys(doc, xref, ["PieceInfo"])
        if doc.xref_get_key(xref, "Subtype")[1] == "/XML" and doc.xref_is_stream(xref):
            before = _Budget(doc).drawing(xref)
            after = _without_previews(before)
            if after != before:
                doc.update_stream(xref, after)


_MAX_DRAWINGS = 5000


def readable_text(spans: Iterable[TextSpan], findings: list[Finding]) -> str:
    """The text of a page without what a finding calls hidden. Some of it may still be
    out of sight, which `_copies` finds out for the few words that matter."""
    hidden = {n for f in findings for c in f.covered for n in c.glyphs}
    letters = (x for s in spans for x in s.chars if not hidden.intersection(x.glyphs))
    return _as_text(sorted(letters, key=lambda x: x.order))[0]


def _painted_text(page: pymupdf.Page) -> str:
    """All letters of a page or drawing in paint order, hidden ones included."""
    return _in_lines(_every_glyph(page))


def _in_lines(glyphs: list[Glyph]) -> str:
    parts = []
    last = None
    for glyph in glyphs:
        if last is not None:
            across, down = (
                b - a for a, b in zip(last.origin, glyph.origin, strict=True)
            )
            if abs(down) > 0.5 * glyph.size or not 0 <= across <= 3 * glyph.size:
                parts.append("\n")
        parts.append(glyph.text)
        last = glyph
    return "".join(parts)


_SHOWS = frozenset((b"Tj", b"TJ", b"'", b'"'))


# Removed words that are somewhere else on a page


def _is_copy(name: str) -> bool:
    return name.endswith("+copy")


def _owners(names: Iterable[str]) -> set[str]:
    return {name.removesuffix("+copy") for name in names}


@dataclass(slots=True)
class _Copy:
    """The same words somewhere else on a page, where nobody can see them."""

    secret: Secret
    page: int
    text: str
    letters: list[Char]


def _copies(
    doc: pymupdf.Document,
    secrets: list[Secret],
    texts: dict[int, str],
    reported: Callable[[int], set[int]],
    progress: Progress,
) -> tuple[set[Secret], list[_Copy]]:
    """The secrets a reader can plainly see on some page, and the places where the
    others are without being seen: cropped away, beside the page, in the colour of the
    paper, or too small to read.

    `texts` has a first idea of the text of each page. Only pages where it mentions a
    secret that nobody saw yet are looked at closely. `reported` gives the numbers of
    the glyphs on a page that belong to a finding.
    """
    seen: set[Secret] = set()
    copies: list[_Copy] = []
    for number, text in sorted(texts.items()):
        progress.step()
        asked = found_in([s for s in secrets if s not in seen], [text])
        if not asked:
            continue
        page = doc[number]
        view = _View(doc, page, reported(number))
        for secret, _, places in matches(asked, [view.text], whole_words=True):
            if secret not in seen and view.shows(places):
                seen.add(secret)
        for secret, _, places in matches(asked, [view.text]):
            if secret not in seen and not view.shows(places):
                found = [view.letters[i][0] for i in view.inside(places)]
                copies.append(_Copy(secret, number, secret.letters, found))
    return seen, [copy for copy in copies if copy.secret not in seen]


def _still_readable(
    doc: pymupdf.Document,
    secrets: list[Secret],
    texts: dict[int, str],
    reported: dict[int, set[int]],
    readable: dict[int, str],
) -> list[dict]:
    """Removed words that a reader can still see, as they are shown, with the numbers
    of the pages, and whole mail and web addresses that have one in them. A word is left
    out on pages that have the whole phrase, and where it is an ordinary one: written
    small and without digits, or elsewhere in the document mostly written small, such
    as The."""
    small = Counter[str]()
    large = Counter[str]()
    for text in readable.values():
        for word in words_beside_addresses(text):
            (small if word.islower() else large)[word.casefold()] += 1
    # Reading a page again takes long, so not for words that are left out anyway
    secrets = [
        s for s in secrets if not s.single or small[s.letters] <= large[s.letters]
    ]
    found: dict[Secret, dict[int, str]] = defaultdict(dict)
    """What each page shows: an address the word is in, or nothing for the word."""
    shown: dict[Secret, str] = {}
    for number, text in sorted(texts.items()):
        asked = found_in(secrets, [text])
        if not asked:
            continue
        view = _View(doc, doc[number], reported[number])
        for secret, _, places in matches(asked, [view.text]):
            if number + 1 in found[secret]:
                continue
            start, end = places[0][0], places[-1][1]
            here = " ".join(view.text[start:end].split())
            address = address_around(view.text, start, end)
            if not address and here.islower() and here.isalpha():
                continue  # an ordinary word, or a part of one, as Ann Abel in annabel
            if not address and not secret.single and here[1:].islower():
                continue  # Annabel
            if view.shows(places):
                found[secret][number + 1] = address
                if not address:
                    shown.setdefault(secret, here)
    told: dict[str, list[int]] = {}
    whole: list[Secret] = []
    for secret in sorted(found, key=lambda s: (s.single, -len(s.letters))):
        text = shown.get(secret, "")
        ordinary = secret.single and small[text.casefold()] > large[text.casefold()]
        with_it = {p for w in whole if secret.letters in w.letters for p in found[w]}
        for page, address in found[secret].items():
            if page not in with_it and (address or not ordinary):
                pages = told.setdefault(address or text, [])
                if page not in pages:
                    pages.append(page)
        if not ordinary:
            whole.append(secret)
    return [{"text": text, "pages": sorted(pages)} for text, pages in told.items()]


class _View:
    """The letters of a page that belong to no finding, and which of them show."""

    def __init__(self, doc: pymupdf.Document, page: pymupdf.Page, skip: set[int]):
        self.letters = sorted(
            (
                (char, span)
                for span in read_letters(page, text_trace(page))
                for char in span.chars
                if not skip.intersection(char.glyphs)
            ),
            key=lambda pair: pair[0].order,
        )
        self.text, self._owner = _as_text([char for char, _ in self.letters])
        self._pixels = PagePixels(doc, (page.number or 0) + 1, _diagnostics_lock)
        self._known: dict[int, bool] = {}

    def inside(self, places: list[tuple[int, int]]) -> list[int]:
        return sorted({self._owner[i] for a, b in places for i in range(a, b)} - {-1})

    def shows(self, places: list[tuple[int, int]]) -> bool:
        letters = self.inside(places)
        self._look([n for n in letters if n not in self._known])
        lines: dict[int, list[BBox]] = defaultdict(list)
        for number in letters:
            char, _ = self.letters[number]
            lines[char.line].append(char.bbox)
        if not all(map(is_legible, lines.values())):
            return False
        return sum(self._known[n] for n in letters) >= 0.8 * len(letters)

    def _look(self, numbers: list[int]) -> None:
        """Does the letter itself change the page? Invisible ones only show if they
        lie on a picture of the same text, as on a scan. Lines are no such picture."""
        painted = []
        for number in numbers:
            char, span = self.letters[number]
            box = char.bbox
            middle = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2, box[2], box[3]
            letter = _letter(char, span)
            self._known[number] = False
            if not self._pixels.on_page(middle):
                continue
            if letter is None:
                self._known[number] = True
            elif _invisible(span):
                patch = _patch(letter)
                look = self._pixels.look(patch)
                self._known[number] = (
                    look is not None
                    and not look[0]
                    and not self._pixels.only_lines(patch)
                )
            else:
                painted.append(number)
        shares = self._pixels.lost([self.letters[n][0].bbox for n in painted])
        for number, lost in zip(painted, shares, strict=True):
            self._known[number] = lost is not None and lost < _HALF_LOST


def _as_text(letters: list[Char]) -> tuple[str, list[int]]:
    """Letters in reading order as text, and for each character of it the number of
    its letter, or -1 for a space."""
    parts: list[str] = []
    owner: list[int] = []
    line = None
    for number, letter in enumerate(letters):
        gap = "\n" if letter.line != line else " " if letter.space_before else ""
        parts += [gap, letter.text]
        owner += [-1] * len(gap) + [number] * len(letter.text)
        line = letter.line
    return "".join(parts), owner


def _contents(doc: pymupdf.Document) -> set[int]:
    return {xref for page in doc for xref in page.get_contents()}


def _stream(doc: pymupdf.Document, xref: int) -> bytes:
    """What a stream says, or _Unreadable. MuPDF gives back nothing, or the bytes as
    they are, when it cannot decode one, and other programs might do better."""
    with _mupdf_errors() as errors:
        data = doc.xref_stream(xref)
    filters = doc.xref_get_key(xref, "Filter")[1]
    if errors or data is None or not _FILTERS.issuperset(re.findall(r"/\w+", filters)):
        raise _Unreadable(
            "a part of the file cannot be read, so it could still hold the hidden "
            f"words: object {xref} cannot be decoded",
            "unreadable_object",
        )
    return data


_MAX_TEXT = 30_000_000
"""Bytes of a plain text that would take as long to search as everything in the file, in
seconds about 30. A small file can hold gigabytes when it is unpacked. The largest of 49
official documents comes to less than half of this."""


_TOO_LONG = (
    "there is too much text in the file to search all of it for the hidden words"
)


class _Budget:
    """Takes what is read off the limit, and stops before too much is unpacked."""

    def __init__(self, doc: pymupdf.Document) -> None:
        self._doc = doc
        self._left = float(_MAX_TEXT)

    def spend(self, cost: float) -> None:
        self._left -= cost
        if self._left < 0:
            raise _Unreadable(_TOO_LONG, "too_heavy")

    def drawing(self, xref: int) -> bytes:
        # Painted text is left out, and that is most of a page
        self.spend(self._size(xref) / 2)
        return _stream(self._doc, xref)

    def text(self, xref: int) -> bytes:
        size = self._size(xref)
        self.spend(size)
        data = _stream(self._doc, xref)
        self.spend(size * (_ways_to_read(data) - 1))
        return data

    def _size(self, xref: int) -> int:
        pdf = pymupdf._as_pdf_document(self._doc)
        try:
            stream = _mupdf.pdf_open_stream_number(pdf, xref)
            return int(_mupdf.fz_skip(stream, 2 * int(self._left) + 2))
        except Exception:  # noqa: BLE001 - `_stream` says what is wrong with it
            return 0


def _ways_to_read(data: bytes) -> int:
    """How much longer than a plain text of this length it takes. Measured."""
    if data[:200].lstrip()[:1] == b"<" or b"\0" in data:
        return 4
    try:
        data.decode()
    except UnicodeDecodeError:
        return 20  # it may be in any of the old codes
    return 1


_FILTERS = {
    "/FlateDecode", "/Fl", "/LZWDecode", "/LZW", "/ASCII85Decode", "/A85",
    "/ASCIIHexDecode", "/AHx", "/RunLengthDecode", "/RL", "/BrotliDecode",
}  # fmt: skip


def _hide_elsewhere(
    doc: pymupdf.Document,
    secrets: list[Secret],
    contents: set[int],
    change: bool,
    drawings: list[int] | None = None,
) -> list[Secret]:
    """Look for the words in every text, name, comment and readable stream of the file.
    `exempt` lists the few things that are left alone. Returns the words that were
    found. With `change` they are replaced by blocks, in one way of reading each text,
    so it takes another call to see whether other ways have more. Attached files are
    not opened. Painted text is not read here, because only MuPDF knows what its codes
    mean: what is still painted is looked for in `_copies`. What is found here and
    cannot be changed safely is left, and then the check of the new file stops it.
    `drawings` gets the numbers of the streams with a new name or text in them."""
    if not secrets:
        return []
    file = _read_file(doc, contents)
    texts: list[str] = []

    def collect(text: str) -> None:
        texts.append(text)

    for raw in file.objects.values():
        if b"(" in raw or _HAS_CODED.search(raw):
            rewrite_strings(raw, collect)
    names = set(file.names)
    for data in file.drawings.values():
        for kind, word in remarks(data):
            if kind == "name":
                names.add(name_bytes(word))
            else:
                value = string_value(word) if kind == "text" else word[1:]
                texts += [text for text, _ in string_readings(value)]
    streams = {xref: stream_readings(data) for xref, data in file.texts.items()}
    texts += [text for ways in streams.values() for text, _ in ways]
    found = set(found_in(secrets, texts))
    dirty = {texts[number] for _, number, _ in matches(found, texts)}
    given = {
        name: hits
        for name in names
        if (hits := _said_in_name(name, secrets, name in file.typefaces))
    }
    found.update(secret for hits in given.values() for secret in hits)
    if not found or not change:
        return [secret for secret in secrets if secret in found]
    free = (b"Removed%d" % n for n in count() if b"Removed%d" % n not in names)
    renamed = {name: b"/" + next(free) for name in sorted(given)}
    if renamed and drawings is not None:
        drawings.append(0)

    def new_text(text: str) -> str | None:
        return hide(found, text) if text in dirty else None

    for xref, raw in file.objects.items():
        clean = rewrite_strings(raw, new_text, {} if xref in file.letters else renamed)
        if clean != raw:
            _write_object(doc, xref, clean)
    for xref, ways in streams.items():
        for text, encode in ways:
            new = new_text(text)
            if new is not None:
                doc.update_stream(xref, encode(new))
                break
    for xref, data in file.drawings.items():
        clean = rewrite_properties(data, new_text, renamed)
        if clean != data:
            if drawings is not None:
                drawings.append(xref)
            doc.update_stream(xref, clean)
            for page in file.pages.get(xref, ()):
                doc.xref_set_key(page, "Contents", f"{xref} 0 R")
    return [secret for secret in secrets if secret in found]


_HAS_CODED = re.compile(rb"(?<!<)<[^<]")
_NAMES = re.compile(rb"/([^\s/()<>\[\]{}%]+)")
_FACES = re.compile(rb"/(?:BaseFont|FontName)\s*/([^\s/()<>\[\]{}%]+)")
_LETTER_LISTS = re.compile(rb"/Differences\s*\[[^\[\]]*\]|/CharProcs\s*<<[^<>]*>>")
_LETTER_REF = re.compile(rb"/CharProcs\s*(\d+) 0 R")
_REF = re.compile(rb"(?<!\d)(\d++) 0 R")


@dataclass(slots=True)
class _File:
    """Everything in a file that can say something."""

    objects: dict[int, bytes] = field(default_factory=dict)
    """Every object as text. The trailer has number -1."""
    texts: dict[int, bytes] = field(default_factory=dict)
    drawings: dict[int, bytes] = field(default_factory=dict)
    """Streams that paint. A page in several parts is held by its first."""
    pages: dict[int, list[int]] = field(default_factory=dict)
    """The pages that a drawing is the content of."""
    names: set[bytes] = field(default_factory=set)
    typefaces: set[bytes] = field(default_factory=set)
    letters: set[int] = field(default_factory=set)
    """Lists of the letters of a font."""


def _in_use(doc: pymupdf.Document) -> dict[int, bytes]:
    """Every object that something names, as text. The others are left out when the file
    is written, such as the private copy of a drawing program that nothing names now."""
    found: dict[int, bytes] = {}
    there_are = {*_objects(doc), -1}
    waiting = [-1]
    while waiting:
        xref = waiting.pop()
        if xref in there_are:
            there_are.remove(xref)
            described = doc.xref_object(xref, compressed=True, ascii=True)
            found[xref] = described.encode("latin-1", "replace")
            waiting += map(int, _REF.findall(found[xref]))
    return dict(sorted(found.items(), key=lambda item: (item[0] < 0, item[0])))


def _read_file(doc: pymupdf.Document, contents: set[int]) -> _File:
    file = _File()
    budget = _Budget(doc)
    for page in doc:
        if parts := page.get_contents():
            for part in parts:
                budget.drawing(part)
            file.drawings[parts[0]] = page.read_contents()
            file.pages.setdefault(parts[0], []).append(page.xref)
    drawn: set[int] = set()
    no_words: set[int] = set()
    for xref, raw in _in_use(doc).items():
        budget.spend(len(raw))
        described = raw.decode("latin-1")
        file.objects[xref] = raw
        file.letters.update(map(int, _LETTER_REF.findall(raw)))
        if b"/CharProcs" in raw:
            lists = b"".join(re.findall(rb"/CharProcs\s*<<[^<>]*>>", raw))
            drawn.update(map(int, _REF.findall(lists)))
        no_words.update(map(int, _NO_WORDS.findall(described)))
    encrypt = doc.xref_get_key(-1, "Encrypt")
    if encrypt[0] == "xref":
        # Its texts are keys. With one of them changed nobody could open the file
        file.objects.pop(int(encrypt[1].split()[0]), None)
    for xref in file.letters & file.objects.keys():
        drawn.update(map(int, _REF.findall(file.objects[xref])))
    for xref, raw in file.objects.items():
        faces = {name_bytes(b"/" + name) for name in _FACES.findall(raw)}
        file.typefaces |= faces
        if xref not in file.letters:
            plain = _LETTER_LISTS.sub(b" ", raw) if b"[" in raw or b"<<" in raw else raw
            file.names.update(name_bytes(b"/" + n) for n in _NAMES.findall(plain))
        if xref < 0 or xref in contents or not doc.xref_is_stream(xref):
            continue
        described = raw.decode("latin-1")
        if xref in drawn or re.search(
            r"/Subtype/Form|/PatternType|/FunctionType 4", described
        ):
            file.drawings[xref] = budget.drawing(xref)
        elif xref not in no_words and _may_hold_words(described):
            file.texts[xref] = budget.text(xref)
    return file


def _said_in_name(name: bytes, secrets: list[Secret], typeface: bool) -> list[Secret]:
    """The words in a name. A word of PDF itself is none, but only on its own."""
    value = name.decode("latin-1")
    if typeface and is_common_face(value):
        return []
    if value in pdf_words():
        return [s for s in found_in(secrets, [value]) if not s.single]
    ways = [name_value(b"/" + name), *(text for text, _ in string_readings(name))]
    return [secret for secret in found_in(secrets, ways)]


def _write_object(doc: pymupdf.Document, xref: int, described: bytes) -> None:
    if xref > 0:
        doc.update_object(xref, described.decode("latin-1"))
        return
    # The trailer has no number, so its new entries are read as another object first
    spare = doc.get_new_xref()
    doc.update_object(spare, described.decode("latin-1"))
    pdf = pymupdf._as_pdf_document(doc)
    trailer, new = _mupdf.pdf_trailer(pdf), _mupdf.pdf_load_object(pdf, spare)
    for held, copy in ((trailer, False), (new, True)):
        for i in range(_mupdf.pdf_dict_len(held) - 1, -1, -1):
            name = _mupdf.pdf_to_name(_mupdf.pdf_dict_get_key(held, i))
            if name in ("Size", "Root", "Prev", "Encrypt", "XRefStm"):
                continue
            if copy:
                _mupdf.pdf_dict_puts(trailer, name, _mupdf.pdf_dict_get_val(new, i))
            else:
                _mupdf.pdf_dict_dels(trailer, name)
    doc.update_object(spare, "null")


_NO_WORDS = re.compile(r"/(?:FontFile[23]?|ICCBased|DestOutputProfile) ?(\d+) 0 R")
"""Font programs and colour profiles, which can be megabytes of numbers."""


def _may_hold_words(described: str) -> bool:
    """Leaves out pictures, fonts, attached files, and drawings, which are painted
    and read by MuPDF instead."""
    return not re.search(
        r"/Subtype/(Image|Type1C|CIDFontType0C|OpenType)|/Length1 |/EmbeddedFile"
        r"|/FunctionType|/ShadingType|/Type/(ObjStm|XRef)",
        described,
    )


def _unpainted(data: bytes, original: bytes, secrets: list[Secret]) -> set[int]:
    """Contents that hold the words although no page of the document shows them:
    drawings, patterns, and pages kept only as templates. Each one is painted on a page
    of its own in a throwaway copy, so glyph codes are read by the font. Text without a
    font of its own, which only a program that knows more could paint, is read with
    every font of the original, because the new file no longer has those it lost."""
    if not secrets:
        return set()
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        listed = {doc.page_xref(n) for n in range(doc.page_count)}
        drawings, pages, others = [], [], []
        for xref in _objects(doc):
            if not doc.xref_is_stream(xref):
                kind = doc.xref_get_key(xref, "Type")[1]
                if kind in ("/Page", "/Template") and xref not in listed:
                    pages.append(xref)
            elif (
                doc.xref_get_key(xref, "Subtype")[1] == "/Form"
                or doc.xref_get_key(xref, "PatternType")[1] == "1"
            ):
                drawings.append(xref)
            else:
                others.append(xref)
        lost = _without_font(doc, drawings, others)
        if not drawings and not pages and not lost:
            return set()
        if len(drawings) + len(pages) > _MAX_DRAWINGS:
            raise _TOO_MANY
        known = set(found_in(secrets, [_painted_text(page) for page in doc]))
        wanted = [secret for secret in secrets if secret not in known]
        found = _in_any_font(original, lost, wanted)
        contents = doc.get_new_xref()
        doc.update_object(contents, "<<>>")
        doc.update_stream(contents, b"/X Do")
        page = doc.new_page()
        doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
        for xref in drawings:
            doc.xref_set_key(xref, "Subtype", "/Form")
            doc.xref_set_key(page.xref, "Resources", f"<</XObject<</X {xref} 0 R>>>>")
            page = doc.reload_page(page)
            if found_in(wanted, [_text_if_light(page)]):
                found.add(xref)
        for xref in pages:
            for key in ("Contents", "Resources", "MediaBox", "Annots"):
                doc.xref_set_key(page.xref, key, inherited(doc, xref, key))
            page = doc.reload_page(page)
            # Nobody sees such a page, so here it does not matter who can read the words
            if found_in(secrets, [_text_if_light(page)]):
                found |= set(page.get_contents())
        return found
    finally:
        doc.close()


_TOO_MANY = _Unreadable(
    "the file has too many drawings to look at each of them", "too_heavy"
)


def _text_if_light(page: pymupdf.Page) -> str:
    if too_much(page):
        raise _Unreadable(
            "the file has a drawing that no page shows and that would take too long to "
            "read",
            "too_heavy",
        )
    return _painted_text(page)


_SETS_FONT = re.compile(rb"/([^\s\0/()<>\[\]{}%]+)[\s\0]+[-+.\d]+[\s\0]+Tf\b")
_BEGINS_TEXT = re.compile(rb"(?<![^\s\0])BT(?![^\s\0/(<\[])")
_SHOWS_TEXT = re.compile(rb"[)>\]][\s\0]*(?:T[jJ]\b|['\"])")


def _without_font(
    doc: pymupdf.Document, drawings: list[int], others: list[int]
) -> dict[int, bytes]:
    """Streams that show text in a font MuPDF would not find: those that are neither a
    page nor a drawing, and those that name a font their resources do not have. The
    content of a page has the negative number of the page."""
    lost: dict[int, bytes] = {}

    def look(number: int, data: bytes, fonts: str) -> None:
        names = {name_bytes(b"/" + name) for name in _SETS_FONT.findall(data)}
        have = {name_bytes(b"/" + n.encode()) for n in _FONT_NAMES.findall(fonts)}
        if not names and not _BEGINS_TEXT.search(data):
            return  # Any binary data has a sign that shows text
        if _SHOWS_TEXT.search(data) and (not names or names - have):
            lost[number] = data

    painted: set[int] = set()
    for page in doc:
        painted.update(page.get_contents())
        look(-page.xref, page.read_contents(), fonts_of(doc, page.xref))
    for xref in drawings:
        look(xref, _stream(doc, xref), fonts_of(doc, xref))
    for xref in others:
        described = doc.xref_object(xref, compressed=True, ascii=True)
        if xref not in painted and _may_hold_words(described):
            look(xref, _stream(doc, xref), "")
    return lost


_FONT_NAMES = re.compile(r"/([^\s/()<>\[\]{}%]+)\s*(?:<<|\d+ \d+ R)")


_MAX_VALUES = 20_000


def _said_without_font(data: bytes) -> list[str]:
    values = [
        string_value(data[start:end])
        for kind, start, end in tokens(data)
        if kind in ("string", "hex")
    ]
    if len(values) > _MAX_VALUES:
        raise _TOO_MANY
    return [
        text
        for value in dict.fromkeys((*values, b"".join(values)))
        for text, _ in string_readings(value)
    ]


def _in_any_font(
    original: bytes, lost: dict[int, bytes], secrets: list[Secret]
) -> set[int]:
    """Which of these streams say one of the words in one of the fonts of the file, or
    in codes that need none?"""
    if not lost or not secrets:
        return set()
    doc = pymupdf.open(stream=original, filetype="pdf")
    fonts = [
        x
        for x in _objects(doc)
        if doc.xref_get_key(x, "Type")[1] == "/Font"
        and not doc.xref_get_key(x, "Subtype")[1].startswith("/CIDFont")
    ]
    if len(lost) * len(fonts) > _MAX_DRAWINGS:
        raise _TOO_MANY
    page = doc.new_page()
    try:
        contents = doc.get_new_xref()
        doc.update_object(contents, "<<>>")
        doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
        found: set[int] = set()
        for xref, data in lost.items():
            if found_in(secrets, _said_without_font(data)):
                found.add(xref)
                continue
            parts, texts = [b"BT /F 9 Tf 9 9 Td"], []
            for kind, start, end in tokens(data):
                if kind in ("string", "hex"):
                    texts.append(data[start:end] + b" Tj")
                elif kind == "word":
                    if data[start:end] in _SHOWS and texts:
                        parts += [*texts, b"0 20 Td"]
                    texts = []
            doc.update_stream(contents, b"\n".join([*parts, b"ET"]))
            for font in fonts:
                doc.xref_set_key(page.xref, "Resources", f"<</Font<</F {font} 0 R>>>>")
                page = doc.reload_page(page)
                text = _text_if_light(page)
                # Letters painted one by one are a word, too
                if found_in(secrets, [text, text.replace("\n", "")]):
                    found.add(xref)
                    break
    finally:
        doc.close()
    if any(xref < 0 for xref in found):
        raise _Unreadable(
            "a page holds the hidden words in a font that the file does not have, so "
            "they cannot be taken out safely",
            "unreadable_object",
        )
    return found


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


def _left_below(page: pymupdf.Page, findings: list[Finding]) -> set[int]:
    """Numbers of the letters that are still under a plain solid cover. Asks MuPDF's
    list of paint operations and nothing the removal has used."""
    boxes = _Bands(
        (f.shape.bbox, f.shape.bbox)
        for f in findings
        if f.shape is not None
        and f.shape.region is None
        and not f.shape.clips
        and f.shape.blend == "Normal"
        and (f.shape.alpha is None or f.shape.alpha >= _SOLID)
    )
    operations = page.get_bboxlog()
    place = PaintOrder(page, len(operations))
    covers = _Bands(
        (box, (place[number], *box))
        for number, (kind, box, *_) in enumerate(operations)
        if kind == "fill-path"
        and any(
            max(abs(a - b) for a, b in zip(box, known, strict=True)) < 0.5
            for known in boxes.at(box[1])
        )
    )
    left: set[int] = set()
    number = 0
    for span in page.get_texttrace():
        level = abs(span["dir"][0]) > 0.7
        for text, char in _glyphs(span["chars"]):
            x0, y0, x1, y1 = char[3]
            # A font box is taller than its letter, but not wider
            if level:
                y0, y1 = y0 + 0.3 * (y1 - y0), y1 - 0.3 * (y1 - y0)
            else:
                x0, x1 = x0 + 0.3 * (x1 - x0), x1 - 0.3 * (x1 - x0)
            if text.strip() and any(
                order > place[span["seqno"]]
                and (a <= x0 and b <= y0 and x1 <= c and y1 <= d)
                for order, a, b, c, d in covers.at(y0)
            ):
                left.add(number)
            number += 1
    return left


def _left_beside(
    content: PageContent, findings: list[Finding], now: list[Finding]
) -> set[int]:
    """Numbers of the letters beside a removed name, on its line, that a picture does not
    show. A scan does show them. The first look at the file may have been unsure about
    them, or silent, but here they are taken for a rest of the name. `now` is what is
    found in the new file."""
    pixels = content.pixels
    pictures = [i.bbox for i in content.images if not i.gradient]
    if pixels is None or not pictures:
        return set()
    unsure = {
        n for f in now if f.code == "image_over" for c in f.covered for n in c.glyphs
    }
    lines: dict[int, list[Char]] = defaultdict(list)
    for span in content.spans:
        for char in span.chars:
            if char.text[0].isalnum():
                lines[char.line].append(char)
    places = _Bands((c.bbox, c.bbox) for f in findings for c in f.covered)
    left: set[int] = set()
    for line in lines.values():
        line.sort(key=lambda char: char.order)
        words: list[list[Char]] = []
        for char in line:
            if not words or char.space_before:
                words.append([])
            words[-1].append(char)
        for word in words:
            box = union(char.bbox for char in word)
            high = box[3] - box[1]
            near = (box[0] - high, box[1] + 0.3 * high, box[2] + high, box[3])
            beside = [x for x in places.at(box[1]) if intersect(near, x)]
            letters = {n for char in word for n in char.glyphs}
            if not beside:
                continue
            if letters & unsure or (
                any(
                    coverage(box, picture) > 0.9 and coverage(place, picture) > 0.9
                    for picture in pictures
                    for place in beside
                )
                and not _is_seen(word, box, pixels)
            ):
                left |= letters
    return left


def _is_seen(word: list[Char], box: BBox, pixels: Pixels) -> bool:
    like = pixels.likeness(box)
    if like is not None and like >= ALIKE:
        return True
    marks = [pixels.has_strokes(char.bbox) for char in word]
    return 2 * marks.count(False) < len(marks) and (like is None or like >= UNLIKE)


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
    texts: dict[int, str]
    """The text of each page, counted from 0, without what the findings call hidden."""
    damaged: set[int]
    seen: set[Secret] = field(default_factory=set)
    copies: list[_Copy] = field(default_factory=list)
    nameless: dict[str, str] = field(default_factory=dict)
    rewritten: list[int] = field(default_factory=list)
    """Drawings that changed outside of the painted text, 0 for names."""
    spelled: bool = False
    """Does a font still tell in which order the removed letters came up?"""
    progress: Progress = field(default_factory=Progress)
    said: dict[str, list[Secret]] = field(default_factory=dict)
    """What each wanted finding says."""

    def listen(self) -> None:
        lines = {name: _lines_of(finding) for name, finding in self.wanted.items()}
        names = list(lines)
        for place, name in enumerate(names):
            page = self.wanted[name].page_number
            after = [
                line
                for other in names[place + 1 : place + 4]
                if self.wanted[other].page_number <= page + 1
                for line in lines[other][:3]
            ]
            shown = self.texts.get(page - 1, "").splitlines()
            whole = " ".join(lines[name])
            texts = [*lines[name], *over_lines(lines[name], after, shown)]
            if len(lines[name]) > 1 and len(whole) <= _LONG:
                texts.append(whole)
            self.said[name] = list(
                dict.fromkeys(secret for text in texts for secret in secrets_in(text))
            )

    def look_around(self) -> None:
        """Which of the words can a reader still see, and where are the others?"""
        self.listen()
        secrets = list(dict.fromkeys(s for said in self.said.values() for s in said))
        findings = [*self.wanted.values(), *self.others]
        doc = pymupdf.open(stream=self.data, filetype="pdf")
        layers_of(doc)
        try:
            self.seen, self.copies = _copies(
                doc,
                secrets,
                self.texts,
                lambda n: _glyphs_of(findings, n),
                self.progress,
            )
        finally:
            doc.close()

    def secrets(self, todo: dict[str, Finding]) -> dict[Secret, list[str]]:
        """The words that have to go, each with the findings it comes from."""
        secrets: dict[Secret, list[str]] = defaultdict(list)
        for name in todo:
            for secret in self.said[name]:
                if secret not in self.seen:
                    secrets[secret].append(name)
            for secret in secrets_in(self.nameless.get(name, "")):
                if UNKNOWN in secret.letters and name not in secrets[secret]:
                    secrets[secret].append(name)
        return secrets

    def check_names(self, todo: dict[str, Finding]) -> None:
        """Without the names of the letters nobody can look for the words in titles,
        so nobody can say that they are gone."""
        said = [span.text for f in todo.values() for span in f.covered]
        said += [self.nameless.get(name, "") for name in todo]
        if any(map(is_nameless, said)):
            raise _Unreadable(
                "a font in the file does not name its letters, so nobody can look for "
                "the hidden words in the title and other places",
                "unsearchable_font",
            )

    def on_pages(self, todo: dict[str, Finding]) -> dict[int, dict[str, Finding]]:
        """What to remove from each page, copies nobody can see included."""
        pages: dict[int, dict[str, Finding]] = defaultdict(dict)
        for name, finding in todo.items():
            pages[finding.page_number - 1][name] = finding
        secrets = self.secrets(todo)
        for copy in self.copies:
            for name in secrets.get(copy.secret, ())[:1]:
                box = union(letter.bbox for letter in copy.letters)
                numbers = tuple(n for x in copy.letters for n in x.glyphs)
                span = CoveredSpan(copy.text, box, 1.0, 0, 0, numbers)
                here = pages[copy.page].setdefault(
                    f"{name}+copy",
                    Finding(copy.page + 1, Verdict.FAKE_REDACTION, "", code="copy"),
                )
                pages[copy.page][f"{name}+copy"] = replace(
                    here, covered=(*here.covered, span)
                )
        return pages


_LONG = 300
"""Letters of a finding that is searched for as one text over all its lines."""


def _lines_of(finding: Finding) -> list[str]:
    return [span.text for span in finding.covered]


def _glyphs_of(findings: Iterable[Finding], number: int) -> set[int]:
    return {
        n
        for f in findings
        if f.page_number == number + 1 and f.code != "hidden_layer"
        for c in f.covered
        for n in c.glyphs
    }


def _write(
    job: _Job, todo: dict[str, Finding], manual: dict[str, Finding]
) -> tuple[bytes, dict[int, _Changed], dict[int, set[int]]]:
    """The new file, what happened to each changed page, and the old pictures that
    other places still show, with the pages."""
    failed: set[str] = set()
    changed: dict[int, _Changed] = {}
    doc = pymupdf.open(stream=job.data, filetype="pdf")
    try:
        contents = _contents(doc)
        letters = letters_of(doc, _in_use(doc))
        layers = layers_of(doc)
        for number, findings in job.on_pages(todo).items():
            kept = [f for f in manual.values() if f.page_number == number + 1]
            others = [f for f in job.others if f.page_number == number + 1]
            try:
                changed[number] = _clean_page(doc, number, findings, kept, others)
            except _CannotFix as problem:
                failed |= _owners(problem.ids or findings)
            except Exception:  # noqa: BLE001 - any failure means: not this way
                failed |= _owners(findings)
            else:
                job.nameless |= changed[number].nameless
            job.progress.step()
        if failed:
            raise _CannotFix(failed)
        layers.restore()  # from here on this is the file that is saved
        job.check_names(todo)
        _forget_structure(
            doc,
            {doc.page_xref(n): change.silent for n, change in changed.items()},
            {xref for change in changed.values() for xref in change.objects},
        )
        old = Blanked(
            {x for change in changed.values() for x in change.old.numbers},
            {x for change in changed.values() for x in change.old.inline},
        )
        _forget_previews(doc, changed, old)
        contents |= _contents(doc)
        secrets = list(job.secrets(todo))
        for _ in range(_MAX_READINGS):
            if not _hide_elsewhere(doc, secrets, contents, True, job.rewritten):
                break
        _empty_binary_values(doc, secrets)
        shown = forget(doc, old, _objects(doc))
        now = letters_of(doc, _in_use(doc))
        job.spelled = not letters or not now or letters.forget(doc, now)
        return _saved(doc, secrets), changed, shown
    finally:
        doc.close()


def _file_numbers(data: bytes) -> list[bytes]:
    end = data[data.rfind(b"\ntrailer") + 8 :]
    at, found = end.find(b"/ID"), []
    for kind, start, stop in tokens(end[at:]) if at >= 0 else ():
        if kind in ("string", "hex"):
            found.append(string_value(end[at + start : at + stop]))
        elif found:
            break
    return found


def _saved(doc: pymupdf.Document, secrets: list[Secret]) -> bytes:
    """Each copy gets a new random number at its end, beside one from the first version
    of the file. Both can spell a short name by chance. Then the file is written again
    without them, which gives it two new ones. In most encrypted files the first number
    has to stay, because it is a part of the key. The check stays as it is."""
    for _ in range(_MAX_READINGS):
        data: bytes = doc.tobytes(**_SAVE)
        unlucky = holding(_file_numbers(data), secrets)
        if not unlucky or any(number.isascii() for number in unlucky):
            break  # Plain text is no chance, so the check has to see it
        if doc.xref_get_key(-1, "Encrypt/V")[1] in ("null", "5"):
            doc.xref_set_key(-1, "ID", "null")
    return data


_BINARY = re.compile(rb"[\0-\x08\x0e-\x17]")


def _empty_binary_values(doc: pymupdf.Document, secrets: list[Secret]) -> None:
    """A signature, a checksum or a number for the file is random, so a short name is in
    one of them by chance. The check of the new file also sees it with signs between the
    letters, where nothing can be replaced. The value goes as a whole: what it was for
    ended when the file was changed."""
    locked = re.findall(r"^\d+", doc.xref_get_key(-1, "Encrypt")[1])
    places: dict[bytes, set[int]] = {}
    objects = _in_use(doc)
    for xref, raw in objects.items():
        if xref < 0 or str(xref) in locked or b"/Indexed" in raw:
            continue
        for kind, start, end in tokens(raw):
            if kind in ("string", "hex"):
                value = string_value(raw[start:end])
                if _BINARY.search(value) and value[:2] not in (
                    b"\xfe\xff",
                    b"\xff\xfe",
                ):
                    places.setdefault(value, set()).add(xref)
    bad = set(holding(list(places), secrets))
    for xref in sorted({xref for value in bad for xref in places[value]}):
        raw = objects[xref]
        out, done = [], 0
        for kind, start, end in tokens(raw):
            if kind in ("string", "hex") and string_value(raw[start:end]) in bad:
                out += [raw[done:start], b"<>"]
                done = end
        _write_object(doc, xref, b"".join([*out, raw[done:]]))


def _emptied(data: bytes, drawings: set[int], secrets: list[Secret]) -> bytes:
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        for xref in drawings:
            doc.update_stream(xref, b" ")
        return _saved(doc, secrets)
    finally:
        doc.close()


def _attempt(
    job: _Job, todo: dict[str, Finding], manual: dict[str, Finding]
) -> FixedCopy:
    """Remove everything in `todo`, or raise _CannotFix with what to leave out."""
    new, changed, shown = _write(job, todo, manual)
    job.progress.step()
    secrets = job.secrets(todo)
    drawings = _unpainted(new, job.data, list(secrets))
    job.progress.step()
    if drawings:
        new = _emptied(new, drawings, list(secrets))
    # From here on the new file is only looked at, never changed
    copy = FixedCopy(
        new, list(todo), [n for n in job.wanted if n in manual], True, True, True
    )
    pages = job.on_pages(todo)
    texts: dict[int, str] = {}
    reported: dict[int, set[int]] = {}
    failed: set[str] = set()
    showing = {number for numbers in shown.values() for number in numbers}
    before = pymupdf.open(stream=job.data, filetype="pdf")
    after = pymupdf.open(stream=new, filetype="pdf")
    layers_of(before), layers_of(after)
    try:
        marks_left = False
        for number in range(before.page_count):
            job.progress.step()
            here = _owners(pages.get(number, ()))
            change = changed.get(number)
            gone = change.gone if change else set()
            old, now = _every_glyph(before[number]), _every_glyph(after[number])
            if not _same_letters(old, gone, now) or (
                (change or drawings or job.rewritten)
                and not _same_picture(
                    before[number], after[number], change.areas if change else []
                )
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
            found_now = detect_page(content)
            for finding in found_now:
                if finding.verdict is Verdict.FAKE_REDACTION:
                    copy.leak_left = True
                    if not all(span.text in known for span in finding.covered):
                        failed |= here or set(todo)
            line = "".join(glyph.text for glyph in now)
            texts[number] = f"{line}\n{line[::-1]}\n{_in_lines(now)}"
            reported[number] = _glyphs_of([*manual.values(), *job.others], number)
            if change:
                stay = [n for n in range(len(old)) if n not in gone]
                place = _places(painted_glyphs(after[number]), now)
                reported[number] = {
                    n for n, at in enumerate(place) if stay[at] in change.reported
                }
                fixed = [f for name, f in pages[number].items() if name in todo]
                if any(
                    n not in reported[number] and stay[place[n]] not in change.hidden
                    for n in _left_hidden(after[number], content, fixed)
                ):
                    failed |= here
                if _left_below(after[number], fixed) - reported[number]:
                    failed |= here
                failed |= _owners(
                    _drawn_below(after[number], content, pages[number])[1]
                )
                if _left_beside(content, fixed, found_now):
                    failed |= here
                if change.blank:
                    still_there, repeated = shows_below(after[number], change.blank)
                    if still_there:
                        failed |= here
                    if repeated:
                        showing.add(number)
                if content.images and hidden_in(
                    after[number],
                    [x for f in pages[number].values() for x in _letter_places(f)],
                ):
                    failed |= here
        if failed:
            raise _CannotFix(failed)
        if marks_left:
            copy.notes.append("marks_left")
        if _is_signed(after):
            copy.notes.append("signature")
        if job.spelled:
            copy.notes.append("letter_order")
        blank = {number: c.blank for number, c in changed.items() if c.blank}
        if old_left(before, after, blank, shown):
            raise _CannotFix(
                {name for number in blank for name in _owners(pages[number])},
                "a picture that shows the hidden words is still in the file",
            )
        found = left_in(after, secrets)
        if found:
            raise _CannotFix(
                {name for secret, _ in found for name in secrets[secret]},
                "the hidden words are also in a part of the file that cannot be "
                f"changed safely: {found[0][1]}",
            )
        # Words with unknown letters are beyond that check
        fuzzy = [secret for secret in secrets if UNKNOWN in secret.letters]
        left = _hide_elsewhere(after, fuzzy, _contents(after), change=False)
        job.progress.step()
        said = list(dict.fromkeys(s for name in todo for s in job.said[name]))
        copy.elsewhere = _still_readable(after, said, texts, reported, job.texts)
        seen, copies = _copies(
            after, list(secrets), texts, reported.__getitem__, job.progress
        )
        left += [*seen, *(copy.secret for copy in copies)]
        if drawings and _unpainted(new, job.data, list(secrets)):
            left = list(secrets)
        if left:
            raise _CannotFix(name for secret in left for name in secrets[secret])
        copy.pictures = sorted(number + 1 for number in showing)
        copy.left = _reasons(
            copy,
            said,
            [s for s in job.seen if s in said],
            [*manual.values(), *job.others],
        )
    finally:
        before.close()
        after.close()
    return copy


def _reasons(
    copy: FixedCopy, said: list[Secret], seen: list[Secret], stay: list[Finding]
) -> list[str]:
    """Why some of the removed text is still in the new file, as far as we know."""
    told = [entry["text"] for entry in copy.elsewhere]
    texts = [span.text for finding in stay for span in finding.covered]
    reasons = {
        "uncovered": bool(told),
        "ordinary": len(found_in(seen, told)) < len(seen),
        "undecided": bool(found_in(said, texts)),
        "picture": bool(copy.pictures),
    }
    return [reason for reason, there in reasons.items() if there]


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
    texts: dict[int, str],
    damaged: set[int],
    progress: Progress | None = None,
) -> FixedCopy:
    """Remove the wanted findings from a copy of the file. The original is only read.
    A finding that cannot be removed, or whose removal cannot be checked to the end,
    is listed for a manual fix.

    `others` are the findings nobody asked to remove. `texts` has the `readable_text`
    of each page, counted from 0. Pages in `damaged` could not be read to the end, so
    writing them again would lose what comes after the damage.
    """
    job = _Job(data, wanted, others, texts, damaged, progress=progress or Progress())
    manual = {
        name: f
        for name, f in wanted.items()
        if not f.covered or f.page_number in damaged
    }
    reason = code = ""
    for round_ in range(_MAX_ROUNDS):
        todo = {name: f for name, f in wanted.items() if name not in manual}
        if not todo:
            break
        changed = len({f.page_number for f in todo.values()})
        # Each page is read before and after, and compared. Three more steps are for
        # the words outside of the pages
        rounds = (2 if round_ else 3) * len(texts)
        job.progress.total = job.progress.done + changed + rounds + 3
        try:
            if not round_:
                job.look_around()
            return _attempt(job, todo, manual)
        except _CannotFix as problem:
            manual |= {name: wanted[name] for name in problem.ids or todo}
            if problem.reason:
                reason, code = problem.reason, "check_failed"
        except _Unreadable as problem:
            reason, code = str(problem), problem.code
            break
        except Exception as problem:  # noqa: BLE001 - nobody could check the new file
            reason = f"the new file could not be checked: {type(problem).__name__}"
            code = "check_failed"
            break
    return FixedCopy(
        manual=list(wanted), leak_left=bool(wanted), reason=reason, reason_code=code
    )
