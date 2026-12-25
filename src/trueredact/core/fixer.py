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

from collections import defaultdict
from dataclasses import dataclass, field
from itertools import pairwise

import pymupdf
import pymupdf.mupdf as _mupdf

from .content import explicit
from .detector import detect_page
from .extractor import Glyph, extract_page, mark_areas, painted_glyphs
from .geometry import BBox
from .models import Finding, Verdict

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
        self._to_page = tuple(to_page)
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
        a, b, c, d, e, f = self._to_page
        x = trm.e * ctm.a + trm.f * ctm.c + ctm.e
        y = trm.e * ctm.b + trm.f * ctm.d + ctm.f
        x, y = x * a + y * c + e, x * b + y * d + f
        for spot in self.cells.get(self._cell(x, y), ()):
            if abs(spot.x - x) <= spot.reach and abs(spot.y - y) <= spot.reach:
                place = spot.seen
                spot.seen += 1
                if place < len(spot.remove):
                    return int(spot.remove[place])
                return int(all(spot.remove))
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
    return wide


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


def _clean_page(
    doc: pymupdf.Document, number: int, findings: dict[str, Finding]
) -> set[int]:
    """Take the findings out of one page. Returns the numbers of the glyphs."""
    page = doc[number]
    glyphs = painted_glyphs(page)
    owner = {n: i for i, f in findings.items() for c in f.covered for n in c.glyphs}
    numbers: set[int] = set()
    for finding in findings.values():
        for span in finding.covered:
            numbers |= _widen(glyphs, set(span.glyphs))
    _prepare(doc, page)
    page = doc.reload_page(page)
    remover = _Remover(glyphs, numbers, page.transformation_matrix)
    _mupdf.pdf_filter_page_contents(
        pymupdf._as_pdf_document(doc),
        pymupdf._as_pdf_page(page),
        _filter_options(remover),
    )
    unsure = remover.unsure()
    if unsure:
        raise _CannotFix({owner[n] for n in unsure if n in owner} or set(findings))
    _finish_marks(doc, doc.reload_page(page), findings)
    return numbers


# ------------------------------------------------------------------ removal marks


def _finish_marks(
    doc: pymupdf.Document, page: pymupdf.Page, findings: dict[str, Finding]
) -> None:
    """Turn the marks whose text is now gone into solid boxes. Others stay marks."""
    used = {box for f in findings.values() for box in f.covers}
    boxes = []
    done = []
    for annot in page.annots(types=[pymupdf.PDF_ANNOT_REDACT]):
        areas = mark_areas(annot)
        if used.intersection(areas):
            color = annot.colors.get("fill") or (0.0, 0.0, 0.0)
            boxes += [(area, color) for area in areas]
            done.append(annot.xref)
    for xref in done:
        page.delete_annot(page.load_annot(xref))
    if boxes:
        to_pdf = ~page.transformation_matrix
        parts = []
        for area, color in boxes:
            rect = pymupdf.Rect(area) * to_pdf
            paint = {1: "g", 3: "rg", 4: "k"}[len(color)]
            parts.append(
                f"{' '.join(f'{c:.4f}' for c in color)} {paint} {rect.x0:.3f} "
                f"{rect.y0:.3f} {rect.width:.3f} {rect.height:.3f} re f"
            )
        pymupdf.TOOLS._insert_contents(
            page, ("q " + " ".join(parts) + " Q").encode(), True
        )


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


def _allowed(findings, glyphs: list[Glyph], removed: set[int]) -> list[BBox]:
    """Where the page may look different: under the removed letters, and on a mark."""
    boxes = [glyphs[n].box for n in removed]
    for finding in findings:
        boxes += [span.bbox for span in finding.covered]
        if finding.code == "redact_mark":
            boxes += finding.covers
    return boxes


def _attempt(
    data: bytes, wanted: dict[str, Finding], manual: dict[str, Finding]
) -> FixedCopy:
    """Remove everything in `wanted`, or raise _CannotFix with what to leave out."""
    pages: dict[int, dict[str, Finding]] = defaultdict(dict)
    for name, finding in wanted.items():
        pages[finding.page_number - 1][name] = finding
    failed: set[str] = set()
    removed: dict[int, set[int]] = {}
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        for number, findings in pages.items():
            try:
                removed[number] = _clean_page(doc, number, findings)
            except _CannotFix as problem:
                failed |= problem.ids
            except Exception:  # noqa: BLE001 - any failure means: not this way
                failed |= set(findings)
        if failed:
            raise _CannotFix(failed)
        new = doc.tobytes(**_SAVE)
    finally:
        doc.close()

    before = pymupdf.open(stream=data, filetype="pdf")
    after = pymupdf.open(stream=new, filetype="pdf")
    try:
        copy = FixedCopy(new, list(wanted), list(manual), True, True, True)
        for number in range(before.page_count):
            findings = pages.get(number, {})
            old = painted_glyphs(before[number])
            gone = removed.get(number, set())
            if not _same_letters(old, gone, painted_glyphs(after[number])) or (
                findings
                and not _same_picture(
                    before[number],
                    after[number],
                    _allowed(findings.values(), old, gone),
                )
            ):
                failed |= set(findings) or set(wanted)
                continue
            known = {
                span.text
                for f in manual.values()
                if f.page_number == number + 1
                for span in f.covered
            }
            for finding in detect_page(extract_page(after[number], number + 1)):
                if finding.verdict is Verdict.FAKE_REDACTION:
                    copy.leak_left = True
                    if not all(span.text in known for span in finding.covered):
                        copy.rescan = False
        if failed:
            raise _CannotFix(failed)
        return copy
    finally:
        before.close()
        after.close()


def make_fixed_copy(data: bytes, wanted: dict[str, Finding]) -> FixedCopy:
    """Remove the wanted findings from a copy of the file. The original is not used
    again and never written to."""
    manual = {name: f for name, f in wanted.items() if not f.covered}
    for _ in range(_MAX_ROUNDS):
        todo = {name: f for name, f in wanted.items() if name not in manual}
        if not todo:
            break
        try:
            copy = _attempt(data, todo, manual)
        except _CannotFix as problem:
            manual |= {name: wanted[name] for name in problem.ids}
            continue
        if not (copy.rescan and copy.text_gone and copy.neighbours_kept):
            copy.data = None
            copy.removed = []
        return copy
    return FixedCopy(manual=[name for name in wanted])
