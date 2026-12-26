"""Domain types shared by extraction and detection.

This module deliberately imports nothing from PyMuPDF. The detector consumes only
these types, which is what makes the highest-risk logic in the project testable
with plain Python objects and no PDF parsing.

All coordinates are **unrotated, CropBox-relative page space**. PyMuPDF's
`get_texttrace()` and `get_drawings()` both report in that space: they ignore
`/Rotate`, and they measure from the crop origin rather than the media one. Text
and shapes are therefore directly comparable without any transform — but painting
one of these boxes onto a *rendered* page does need the rotation applied. See
docs/spike-notes.md and `core/report_html.py`.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol

from .geometry import BBox, Point, Region

Color = tuple[float, float, float]
"""RGB in 0..1."""
# BBox is x0, y0, x1, y1 normalized so x0 <= x1 and y0 <= y1, in unrotated,
# CropBox-relative page space.


ALIKE = 0.5
"""`Pixels.likeness` from which a word surely is the one the page shows. The same type
gives 0.6 to 1, another type in the scan than in the recognised words about 0.3 to 0.7,
and a word under a box, a photo or a pattern stays below 0.3."""


class Pixels(Protocol):
    """What the detector may ask about the rendered page. See core/pixels.py."""

    size: tuple[float, float]

    def look(self, box: BBox) -> tuple[bool, int, int] | None: ...

    def on_page(self, box: BBox) -> bool: ...

    def all_show(self, boxes: list[BBox]) -> bool: ...

    def shows_through(self, box: BBox) -> bool | None: ...

    def stands_out(self, box: BBox, color: "Color") -> bool | None: ...

    def grey_of(self, color: "Color") -> int: ...

    def grey(self, x: float, y: float) -> int | None: ...

    def is_flat(self, box: BBox) -> bool: ...

    def lost(
        self, boxes: list[BBox], doubtful: Sequence[int] = ()
    ) -> list[float | None]: ...

    def faint(self, boxes: list[BBox]) -> list[int]: ...

    def veiled(self, boxes: list[BBox]) -> list[bool]: ...

    def contrasts(self, boxes: list[BBox]) -> list[int | None]: ...

    def is_closed(self, box: BBox) -> bool: ...

    def only_lines(self, box: BBox) -> bool: ...

    def has_strokes(self, box: BBox) -> bool | None: ...

    def likeness(self, box: BBox, enough: float = ALIKE) -> float | None: ...
    def texture(self, box: BBox) -> tuple[float, float, float] | None: ...

    def release(self) -> None: ...


@dataclass(frozen=True, slots=True)
class Char:
    """One painted letter. `text` can be longer than one character: a ligature glyph
    stands for all the letters a reader sees in it. Spaces are not kept as letters."""

    text: str
    bbox: BBox
    """The inked part, not the tall font box, which reaches into the next line."""
    origin: Point
    space_before: bool = False
    order: int = 0
    """Position in reading order on the page."""
    line: int = 0
    corners: tuple[Point, Point, Point, Point] | None = None
    """Set only for tilted text, where the box would include empty corners."""
    glyphs: tuple[int, ...] = ()
    """Which painted glyphs this letter is, counted over the whole page in paint
    order. The fixed copy removes exactly these."""


@dataclass(frozen=True, slots=True)
class TextSpan:
    bbox: BBox
    text: str
    paint_order: int
    render_mode: int
    """PDF text rendering mode. 0 = filled/visible, 3 = invisible, 7 = only used to
    cut out what is painted next.

    Mode 3 text is invisible when rendered but still extractable, so it is still
    a leak when it sits under a redaction shape — kept, not filtered.
    """
    opacity: float
    chars: tuple[Char, ...] = ()
    """Empty on a skimmed page. In objects built by hand without letters the detector
    spreads `text` evenly."""
    size: float = 0.0
    direction: Point = (1.0, 0.0)
    color: Color | None = None


@dataclass(frozen=True, slots=True)
class ShapeObject:
    """Something painted that can hide text: a filled path or a thick stroke."""

    bbox: BBox
    """The painted area after clipping."""
    fill_color: Color | None
    """RGB in 0..1, or None for an outline too thin to hide anything."""
    alpha: float | None
    """Opacity in 0..1. None means not stated, which PDF reads as fully opaque."""
    paint_order: int
    region: Region | None = None
    """The exact inside, or None when it is simply the whole of `bbox`."""
    clips: tuple[Region, ...] = ()
    blend: str = "Normal"

    def paints(self, x: float, y: float) -> bool:
        box = self.bbox
        return (
            box[0] <= x <= box[2]
            and box[1] <= y <= box[3]
            and (self.region is None or self.region.contains(x, y))
            and all(clip.contains(x, y) for clip in self.clips)
        )


@dataclass(frozen=True, slots=True)
class ImageBox:
    """A raster image or gradient placed on the page."""

    bbox: BBox
    paint_order: int | None = None
    """Position in the page's list of paint operations, the same count text and
    shapes use. None when it could not be matched up."""
    gradient: bool = False
    """Gradients report no usable box, so theirs is the whole page."""


CUTS_ONLY = 7
"""The render mode of letters that only cut out what is painted next."""

TOO_MUCH = "there is too much on this page to check it"
"""The error of a page that was not even started."""


@dataclass(frozen=True, slots=True)
class PageContent:
    """Everything the detector needs about one page.

    `paint_order` values are only comparable *within* one page — PyMuPDF's sequence
    counter resets on every page.
    """

    page_number: int
    spans: tuple[TextSpan, ...] = ()
    shapes: tuple[ShapeObject, ...] = ()
    images: tuple[ImageBox, ...] = ()
    redactions: tuple[BBox, ...] = ()
    """Bboxes of `/Redact` annotations still present on the page.

    Bare boxes, with no paint order and no fill: annotations paint after the whole
    content stream, so one is above the page's text by definition, and a `/Redact`
    annotation paints nothing at all. Its mere presence is the evidence."""
    painted: tuple[BBox, ...] = ()
    """The box of every paint operation, indexed by paint order."""
    fields: frozenset[int] = frozenset()
    """The paint orders of form fields, where some viewers paint all fields last."""
    colourless: frozenset[int] = frozenset()
    """The paint orders of shapes in the colour None. The standard says that it leaves no
    mark, but some viewers paint it."""
    hidden_layers: tuple[TextSpan, ...] = ()
    """Text on layers that are switched off, which the page as shown does not have."""
    hidden_notes: tuple[tuple[str, BBox], ...] = ()
    """The words of comments and form fields that are set to be hidden."""
    skimmed: bool = False
    """Set where nothing on the page could hide any text. Reading single letters is slow,
    so the spans then hold whole runs, and rough letters only for light text."""
    pixels: Pixels | None = field(default=None, compare=False, repr=False)
    other: "PageContent | None" = None
    """The same page with the layers that some viewers show and most do not."""
    disputed: bool = False
    """Is it hard to say which of the two looks is the usual one?"""
    error: str | None = None
    """Set when extraction failed. Keeps "we could not read this page" distinct
    from "this page was empty" — the former must never be reported as clean."""


class Verdict(str, Enum):
    CLEAN = "clean"
    FAKE_REDACTION = "fake_redaction"
    UNCERTAIN = "uncertain"
    """Used wherever the evidence genuinely does not settle the question: a page we
    could not parse, a page with no text layer to audit, an ambiguous paint order,
    or text under an image. Never a hedge on a case we can actually decide."""


@dataclass(frozen=True, slots=True)
class CoveredSpan:
    """A piece of one line found hidden, with the arithmetic that proves it."""

    text: str
    bbox: BBox
    coverage: float
    """Smallest covered fraction among its letters, 0..1."""
    paint_order: int
    render_mode: int
    glyphs: tuple[int, ...] = ()
    """The painted glyphs behind `text`, copies at the same spot included."""


@dataclass(frozen=True, slots=True)
class Finding:
    """One verdict about one spot on one page, carrying the evidence behind it.

    There is deliberately no `confidence` score. Every number here is a measured
    structural fact a reader can re-derive from the file by hand; a weighted
    heuristic collapsed into a single 0..1 value would read as a calibrated
    probability while being nothing of the sort. See DECISIONS.md.
    """

    page_number: int
    verdict: Verdict
    reason: str
    shape: ShapeObject | None = None
    """The main covering shape, when one is implicated."""
    covered: tuple[CoveredSpan, ...] = ()
    code: str = ""
    """The kind of finding, for interfaces that bring their own words: covered,
    redact_mark, partly_covered, repeated, image_over, order_unknown,
    blend_unknown, hidden_layer, not_shown, no_text, unreadable or limit. Empty for a
    clean page."""
    covers: tuple[BBox, ...] = ()
    """Every box that takes part in hiding the text, marks included."""

    @property
    def recovered_text(self) -> str | None:
        """The hidden text in reading order, one piece per line."""
        if not self.covered:
            return None
        return " ".join(span.text for span in self.covered)


@dataclass(frozen=True, slots=True)
class ScanReport:
    file_path: str
    page_count: int
    findings: tuple[Finding, ...]
    generated_at: str
    """ISO 8601, UTC."""

    @property
    def has_leak(self) -> bool:
        return any(f.verdict is Verdict.FAKE_REDACTION for f in self.findings)

    @property
    def has_uncertainty(self) -> bool:
        return any(f.verdict is Verdict.UNCERTAIN for f in self.findings)

    def of_verdict(self, verdict: Verdict) -> list[Finding]:
        return [f for f in self.findings if f.verdict is verdict]
