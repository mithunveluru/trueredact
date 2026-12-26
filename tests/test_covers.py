"""Ways to hide text, and things that only look like it, on real PDF pages.

Each page holds the line `Dear John Smith, hello office` and something drawn after
it. The drawing is written as PDF operators so that every case is exact.
"""

import json
import time

import pymupdf
import pytest
from fixtures.timing import assert_growth

from trueredact.core import report_json
from trueredact.core.detector import detect_document
from trueredact.core.extractor import extract_document, extract_page
from trueredact.core.models import ScanReport, Verdict

LINE = "Dear John Smith, hello office"
X, Y = 50.0, 60.0
NAME = (
    X + pymupdf.get_text_length("Dear ", fontsize=12),
    X + pymupdf.get_text_length("Dear John Smith", fontsize=12),
)
LEFT, RIGHT = NAME
WIDE = RIGHT - LEFT
# PDF space counts upwards from the bottom of a page 300 pt high
LOW, HIGH = 300 - Y - 4, 300 - Y + 10
BOX = f"{LEFT} {LOW} {WIDE} {HIGH - LOW} re"


def build(drawing="", *, before="", states="", annotate=None, extra=(), line=LINE):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_font(fontname="helv")
    escaped = line.replace("(", "\\(").replace(")", "\\)")
    text = f"BT /helv 12 Tf {X} {300 - Y} Td ({escaped}) Tj ET"
    page.insert_text((0, 0), " ")
    xref = page.get_contents()[0]
    doc.update_stream(xref, f"q {before} Q q {text} Q q {drawing} Q".encode("latin-1"))
    if states:
        kind, value = doc.xref_get_key(page.xref, "Resources")
        owner = int(value.split()[0]) if kind == "xref" else page.xref
        prefix = "" if kind == "xref" else "Resources/"
        doc.xref_set_key(owner, prefix + "ExtGState", f"<<{states}>>")
    for origin, words in extra:
        page.insert_text(origin, words, fontsize=12)
    if annotate:
        annotate(page)
    data = doc.tobytes()
    doc.close()
    return data


def scan(data):
    doc = pymupdf.open("pdf", data)
    try:
        return detect_document(extract_document(doc))
    finally:
        doc.close()


def answer(data):
    return [
        (f.code, f.recovered_text) for f in scan(data) if f.verdict is not Verdict.CLEAN
    ]


def box(**colors):
    """An annotation drawn over the name."""

    def add(page):
        annot = page.add_rect_annot(pymupdf.Rect(LEFT, 300 - HIGH, RIGHT, 300 - LOW))
        annot.set_colors(**colors)
        annot.update()

    return add


# ------------------------------------------------------------- styles that hide

ROUND = (
    f"{LEFT} {LOW + 3} m {LEFT} {HIGH - 3} l {LEFT} {HIGH} {LEFT} {HIGH} {LEFT + 3} {HIGH} c "
    f"{RIGHT - 3} {HIGH} l {RIGHT} {HIGH} {RIGHT} {HIGH} {RIGHT} {HIGH - 3} c "
    f"{RIGHT} {LOW + 3} l {RIGHT} {LOW} {RIGHT} {LOW} {RIGHT - 3} {LOW} c "
    f"{LEFT + 3} {LOW} l {LEFT} {LOW} {LEFT} {LOW} {LEFT} {LOW + 3} c f"
)
MIDDLE = (LOW + HIGH) / 2
HALF = LEFT + WIDE * 0.45
SCRIBBLE = (
    "3 w 1 J 1 j "
    + f"{LEFT} {LOW} m "
    + " ".join(
        f"{LEFT + i * 1.2} {HIGH if i % 2 else LOW} l"
        for i in range(1, int(WIDE / 1.2) + 1)
    )
)

HIDING = {
    "black box": f"0 g {BOX} f",
    "white box on white paper": f"1 g {BOX} f",
    "blue box": f"0.1 0.2 0.6 rg {BOX} f",
    "same box twice in one path": f"0 g {BOX} {BOX} f",
    "rounded box": f"0 g {ROUND}",
    "thick line": f"0 G 14 w {LEFT} {MIDDLE} m {RIGHT} {MIDDLE} l S",
    "thick line in a scaled space": (
        f"0 G 2 0 0 2 0 0 cm 7 w {LEFT / 2} {MIDDLE / 2} m {RIGHT / 2} {MIDDLE / 2} l S"
    ),
    "scribble": f"0 G {SCRIBBLE} S",
    "two boxes side by side": (
        f"0 g {LEFT} {LOW} {HALF - LEFT} 14 re f {HALF} {LOW} {RIGHT - HALF} 14 re f"
    ),
    "two boxes above each other": (
        f"0 g {LEFT} {LOW} {WIDE} 7 re f {LEFT} {LOW + 7} {WIDE} 7 re f"
    ),
    "large fill cut to a box": f"{BOX} W n 0 g 0 0 400 300 re f",
    "large fill cut to a box drawn as lines": (
        f"{LEFT} {LOW} m {RIGHT} {LOW} l {RIGHT} {HIGH} l {LEFT} {HIGH} l h W n "
        "0 g 0 0 400 300 re f"
    ),
    "black multiply": f"/M gs 0 g {BOX} f",
    "black at 60 percent": f"/Dark gs 0 g {BOX} f",
    "picture of plain black": (
        f"{WIDE} 0 0 {HIGH - LOW} {LEFT} {LOW} cm BI /W 1 /H 1 /CS /G /BPC 8 ID \x00 EI"
    ),
}
STATES = "/M <</BM/Multiply>> /Dark <</ca 0.6>> /Thin <</ca 0.3>> /Half <</ca 0.6>>"


@pytest.mark.parametrize("name", HIDING)
def test_part_of_a_line_returns_only_the_covered_characters(name):
    assert answer(build(HIDING[name], states=STATES)) == [("covered", "John Smith")]


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_turned_pages_give_the_same_answer(rotation):
    doc = pymupdf.open("pdf", build(HIDING["picture of plain black"]))
    doc[0].set_rotation(rotation)
    assert answer(doc.tobytes()) == [("covered", "John Smith")]


@pytest.mark.parametrize(
    "annotate",
    [
        pytest.param(box(stroke=(0, 0, 0), fill=(0, 0, 0)), id="square"),
        pytest.param(
            lambda page: _highlight(page, (0, 0, 0)),
            id="black highlight",
        ),
        pytest.param(lambda page: _ink(page), id="ink"),
    ],
)
def test_annotations_that_hide(annotate):
    assert answer(build(annotate=annotate)) == [("covered", "John Smith")]


def _highlight(page, color):
    # The ends of a highlight bulge out by about a quarter of its height
    annot = page.add_highlight_annot(
        pymupdf.Rect(LEFT + 3, 300 - HIGH, RIGHT - 3, 300 - LOW)
    )
    annot.set_colors(stroke=color)
    annot.update()


def _ink(page):
    y = 300 - MIDDLE
    annot = page.add_ink_annot([[(LEFT + 4, y), (RIGHT - 4, y)]])
    annot.set_border(width=14)
    annot.set_colors(stroke=(0, 0, 0))
    annot.update()


def test_text_in_the_colour_of_its_background():
    data = build(before=f"0 g {X - 2} {LOW} 300 {HIGH - LOW} re f")
    assert answer(data) == [("covered", LINE)]
    white = pymupdf.open("pdf", build())
    white[0].insert_text((50, 100), "Mary Jones", fontsize=12, color=(1, 1, 1))
    assert answer(white.tobytes()) == [("covered", "Mary Jones")]


def on_paper(fill, picture=False):
    """White words on a cell of this colour, drawn as a shape or as a picture."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    cell = pymupdf.Rect(40, 40, 300, 70)
    if picture:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), False)
        pix.set_rect(pix.irect, tuple(round(255 * c) for c in fill))
        page.insert_image(cell, pixmap=pix, keep_proportion=False)
    else:
        page.draw_rect(cell, color=None, fill=fill)
    page.insert_text((50, 60), "Total 117", fontsize=12, color=(1, 1, 1))
    return doc.tobytes()


@pytest.mark.parametrize("picture", [False, True])
@pytest.mark.parametrize(
    "fill", [(0.99, 0.91, 0.14), (1, 1, 0), (0, 1, 1)], ids=["heat", "yellow", "cyan"]
)
def test_white_text_on_a_bright_colour_is_readable(fill, picture):
    """In grey these colours are as light as the paper. A reader sees colour."""
    assert answer(on_paper(fill, picture)) == []


@pytest.mark.parametrize("picture", [False, True])
@pytest.mark.parametrize(
    "fill", [(1, 1, 1), (1, 1, 0.88), (1, 0.99, 0.82), (0.94, 0.94, 0.94)]
)
def test_white_text_on_tinted_paper_is_hidden(fill, picture):
    assert answer(on_paper(fill, picture)) == [("covered", "Total 117")]


@pytest.mark.parametrize("size", [12, 40, 90, 200])
def test_large_white_numbers_on_their_shadow_picture_are_readable(size):
    """A letter 90 pt high is mostly plain area. Its outline still shows it."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=300)
    page.draw_rect(page.rect, color=None, fill=(0.9, 0.1, 0.15))
    shade = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 8, 8), False)
    shade.set_rect(shade.irect, (200, 25, 35))
    page.insert_image(pymupdf.Rect(20, 20, 580, 280), pixmap=shade)
    page.insert_text((60, 250), "7.25", fontsize=size, color=(1, 1, 1))
    assert answer(doc.tobytes()) == []


@pytest.mark.parametrize("size", [12, 90])
def test_large_white_text_on_white_paper_is_hidden(size):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=300)
    page.insert_text((60, 250), "7.25", fontsize=size, color=(1, 1, 1))
    assert answer(doc.tobytes()) == [("covered", "7.25")]


def test_a_highlight_that_ends_a_hair_before_the_last_letter():
    """Seen with LibreOffice: black on a black highlight, 0.08 pt short of the r."""
    end = X + pymupdf.get_text_length("Annika Brightwater", fontsize=12)
    before = f"0 g {X} {LOW} {end - 0.5 - X} {HIGH - LOW} re f"
    data = build(before=before, line="Annika Brightwater")
    assert answer(data) == [("covered", "Annika Brightwater")]


def test_white_text_on_a_dark_bar_is_readable():
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.draw_rect(pymupdf.Rect(40, 40, 300, 70), color=None, fill=(0, 0, 0.4))
    page.insert_text((50, 60), "Quarterly report", fontsize=12, color=(1, 1, 1))
    assert answer(doc.tobytes()) == []


# ------------------------------------------------------- things that hide nothing

HARMLESS = {
    "yellow multiply": f"/M gs 1 1 0 rg {BOX} f",
    "thin tint": f"/Thin gs 0 g {BOX} f",
    "yellow at 60 percent": f"/Half gs 1 1 0 rg {BOX} f",
    "outline": f"0 G 1 w {BOX} S",
    "underline": f"0 g {LEFT} {300 - Y - 2} {WIDE} 1 re f",
    "strike through": f"0 g {LEFT} {300 - Y + 3} {WIDE} 1 re f",
    "box in the line below": f"0 g {LEFT} {LOW - 14} {WIDE} 13 re f",
    "frame": f"0 g 10 10 380 280 re 40 {LOW} 300 14 re f*",
    "frame drawn the other way round": f"0 g 10 10 380 280 re 340 {LOW} -300 14 re f",
    "even odd pair": f"0 g {BOX} {BOX} f*",
    "cut away": f"0 0 20 20 re W n 0 g {BOX} f",
    "cut away twice": f"{BOX} W n 0 0 20 20 re W n 0 g 0 0 400 300 re f",
}


@pytest.mark.parametrize("name", HARMLESS)
def test_things_that_hide_nothing_are_clean(name):
    assert answer(build(HARMLESS[name], states=STATES)) == []


def test_a_yellow_highlight_annotation_is_clean():
    assert answer(build(annotate=lambda page: _highlight(page, (1, 1, 0)))) == []


def test_a_box_beside_a_letter_does_not_name_the_neighbour():
    """The box starts and ends exactly where the neighbours do."""
    comma = X + pymupdf.get_text_length("Dear John Smith,", fontsize=12)
    drawing = f"0 g {RIGHT} {LOW} {comma - RIGHT} 14 re f"
    assert answer(build(drawing)) == []


def test_a_fill_cut_to_letter_shapes_does_not_accuse_the_page():
    drawing = "BT /helv 40 Tf 7 Tr 200 100 Td (ABC) Tj ET 0 g 0 0 400 300 re f"
    assert answer(build(drawing)) == []


def test_a_soft_mask_is_not_taken_for_a_page_sized_box():
    doc = pymupdf.open("pdf", build(f"/G gs 0 g {BOX} f", states="/G <<>>"))
    mask = doc.get_new_xref()
    doc.update_object(
        mask,
        "<</Type/XObject/Subtype/Form/BBox[0 0 400 300]/Resources<<>>"
        "/Group<</S/Transparency/CS/DeviceGray>>>>",
    )
    doc.update_stream(mask, b".1 g 0 0 400 300 re f")
    kind, value = doc.xref_get_key(doc[0].xref, "Resources")
    owner = int(value.split()[0]) if kind == "xref" else doc[0].xref
    key = "ExtGState" if kind == "xref" else "Resources/ExtGState"
    doc.xref_set_key(owner, key, f"<</G <</SMask<</S/Luminosity/G {mask} 0 R>>>>>>")
    assert answer(doc.tobytes()) == []


# --------------------------------------------------- partly covered, and repeated


def test_a_line_covered_halfway_up_is_uncertain():
    drawing = f"0 g {LEFT} {300 - Y} {WIDE} 4 re f"
    assert answer(build(drawing)) == [("partly_covered", "John Smith")]


@pytest.mark.parametrize("up", [3.5, 4.4, 5.4])
def test_a_box_over_the_lower_half_leaves_a_readable_name(up):
    """The box hides up to 86 percent of a small letter and half of a tall one. The
    upper half of a line is the part people read by."""
    drawing = f"0 g {LEFT} {LOW} {WIDE} {300 - Y + up - LOW} re f"
    assert answer(build(drawing)) == [("partly_covered", "John Smith")]


def test_a_box_that_leaves_only_the_tips_of_tall_letters_is_a_leak():
    drawing = f"0 g {LEFT} {LOW} {WIDE} {300 - Y + 6.6 - LOW} re f"
    assert answer(build(drawing)) == [("covered", "John Smith")]


@pytest.mark.parametrize("bottom", [0, 0.6])
def test_a_box_that_leaves_only_the_tails_is_a_leak(bottom):
    line = "Dear Peggy Quigley, hello office"
    end = X + pymupdf.get_text_length("Dear Peggy Quigley", fontsize=12)
    drawing = f"0 g {LEFT} {300 - Y + bottom} {end - LEFT} 10 re f"
    assert answer(build(drawing, line=line)) == [("covered", "Peggy Quigley")]


def test_one_whole_box_and_one_half_box_are_judged_apart():
    half = LEFT + pymupdf.get_text_length("John ", fontsize=12)
    drawing = (
        f"0 g {LEFT} {LOW} {half - 1 - LEFT} 14 re f "
        f"{half} {LOW} {RIGHT - half} {300 - Y + 4 - LOW} re f"
    )
    assert answer(build(drawing)) == [("covered", "John"), ("partly_covered", "Smith")]


def test_the_same_name_readable_elsewhere_is_uncertain():
    (finding,) = scan(
        build(HIDING["black box"], extra=[((50, 200), "Signed: John Smith.")])
    )
    assert (finding.verdict, finding.code) == (Verdict.UNCERTAIN, "repeated")
    assert finding.recovered_text == "John Smith"
    assert "elsewhere" in finding.reason


@pytest.mark.parametrize("words", ["Johnny Smithson", "John A Smith", "Smith John"])
def test_a_different_name_elsewhere_does_not_excuse_the_leak(words):
    assert answer(build(HIDING["black box"], extra=[((50, 200), words)])) == [
        ("covered", "John Smith")
    ]


def test_text_painted_again_on_top_is_not_hidden():
    assert (
        answer(build(HIDING["white box on white paper"], extra=[((X, Y), LINE)])) == []
    )


def test_a_number_replaced_on_a_slide_gives_back_the_old_one():
    data = build(
        f"1 g 0 0 400 300 re f 0 g BT /helv 12 Tf {X} {300 - Y} Td (Total 7) Tj ET",
        line="Total 5",
    )
    assert answer(data) == [("covered", "5")]


def applied_twice(first="Personal Privacy", second="Ongoing Matter", tall=16.0):
    """The name is really gone. A removal box with its label was drawn there, and then
    a second removal drew its own box and label over the first, as in the public
    report `justice-dl`."""
    doc = pymupdf.open("pdf", build(line="Dear"))
    page = doc[0]
    for words, grow in ((first, 0), (second, 1)):
        rect = pymupdf.Rect(LEFT, Y - 11, RIGHT + 50 + 20 * grow, Y - 11 + tall)
        page.draw_rect(rect, color=None, fill=(0, 0, 0))
        spot = (LEFT, Y + 3 * grow)
        page.insert_text(spot, words, fontname="hebo", fontsize=11, color=(1, 1, 0))
    return doc.tobytes()


def test_the_label_of_an_earlier_box_is_not_called_a_leak():
    (finding,) = scan(applied_twice())
    assert (finding.verdict, finding.code) == (Verdict.UNCERTAIN, "covered")
    assert "label" in finding.reason


def test_text_in_a_dark_table_under_a_box_is_still_a_leak():
    """The dark area is the design of the page, not one box for one line."""
    assert {f.verdict for f in scan(applied_twice(tall=60.0))} == {
        Verdict.FAKE_REDACTION
    }


def recognised_label(shown):
    """An applied box, then recognised text laid invisibly over the finished page."""
    doc = pymupdf.open("pdf", build(f"0 g {BOX} f", line="Dear"))
    if shown:
        doc[0].insert_text((LEFT + 2, Y), "HOM (b)(6)", fontsize=10, color=(1, 1, 1))
    doc[0].insert_text((LEFT + 3, Y), "HOM (b)(6)", fontsize=10, render_mode=3)
    return doc.tobytes()


def test_invisible_text_that_repeats_the_printed_label_is_clean():
    assert answer(recognised_label(shown=True)) == []
    assert answer(recognised_label(shown=False)) == [("covered", "HOM (b)(6)")]


def test_text_typed_on_the_box_is_not_part_of_the_answer():
    data = build(
        f"0 g {BOX} f 1 g BT /helv 8 Tf {LEFT + 5} {300 - Y} Td (REMOVED) Tj ET"
    )
    assert answer(data) == [("covered", "John Smith")]


# ------------------------------------------------------------------------- marks


def test_a_mark_over_part_of_a_line_is_a_leak():
    def mark(page):
        page.add_redact_annot(pymupdf.Rect(LEFT, 300 - HIGH, RIGHT, 300 - LOW))

    assert answer(build(annotate=mark)) == [("redact_mark", "John Smith")]


def test_marks_and_boxes_over_three_lines_give_three_findings():
    names = ["Mary Jones", "Carl Young", "Nina Drake"]
    for marks in (True, False):
        doc = pymupdf.open()
        page = doc.new_page(width=400, height=300)
        page.insert_text((50, 60), [f"Line {n} here" for n in names], fontsize=12)
        start = 50 + pymupdf.get_text_length("Line ", fontsize=12)
        lines = [span["bbox"] for span in page.get_texttrace()]
        origins = sorted({c[2][1] for s in page.get_texttrace() for c in s["chars"]})
        assert lines and len(origins) == 3
        for name, y in zip(names, origins, strict=True):
            end = start + pymupdf.get_text_length(name, fontsize=12)
            rect = pymupdf.Rect(start, y - 10, end, y + 3)
            if marks:
                page.add_redact_annot(rect)
            else:
                page.draw_rect(rect, color=None, fill=(0, 0, 0))
        code = "redact_mark" if marks else "covered"
        assert answer(doc.tobytes()) == [(code, name) for name in names]


# ---------------------------------------------------------------------- pictures


def picture(kind):
    alpha = kind == "stamp"
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 30), alpha)
    if alpha:
        pix.clear_with()  # nothing painted anywhere, not even white
        for x in range(100):
            pix.set_pixel(x, 28, (200, 0, 0, 255))
    else:
        pix.clear_with(255)
    if kind in ("photo", "scan"):
        for x in range(100):
            for y in range(30):
                grey = (x * 73 + y * 151) % 256
                pix.set_pixel(x, y, (grey, grey, grey))
    return pix


def under_picture(kind, **text):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((50, 60), "John Smith", fontsize=12, **text)
    page.insert_image(
        pymupdf.Rect(40, 40, 200, 70), pixmap=picture(kind), keep_proportion=False
    )
    return doc.tobytes()


def test_a_plain_picture_painted_later_hides_the_text():
    assert answer(under_picture("white")) == [("covered", "John Smith")]


def test_a_busy_picture_over_text_is_uncertain():
    (finding,) = scan(under_picture("photo"))
    assert (finding.code, finding.recovered_text) == ("image_over", "John Smith")
    assert "A scan with its recognised text" in finding.reason
    assert "does not prove" in finding.reason


@pytest.mark.parametrize("size", [20, 120, 300])
def test_letters_of_any_size_show_through_a_thin_tint(size):
    """The outline of a large letter is a small part of its area, like noise."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((40, 400), "71", fontsize=size)
    page.draw_rect(
        (20, 100, 590, 480), color=None, fill=(0.8, 0.2, 0.2), fill_opacity=0.3
    )
    assert answer(doc.tobytes()) == []


def test_a_transparent_stamp_over_text_hides_nothing():
    assert answer(under_picture("stamp")) == []


def test_recognised_text_under_its_own_scan_is_not_hidden():
    seen, doc = pymupdf.open(), pymupdf.open()
    seen.new_page(width=400, height=300).insert_text(
        (50, 60), "John Smith", fontsize=12
    )
    page = doc.new_page(width=400, height=300)
    page.insert_text((50, 60), "John Smith", fontsize=12, render_mode=3)
    page.insert_image(page.rect, pixmap=seen[0].get_pixmap(dpi=200))
    assert answer(doc.tobytes()) == []


def test_recognised_text_under_dots_that_do_not_show_it_is_uncertain():
    assert answer(under_picture("scan", render_mode=3)) == [
        ("image_over", "John Smith")
    ]


def test_recognised_text_where_the_scan_is_blacked_out_is_a_leak():
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(0)
    page.insert_image(page.rect, pixmap=pix, keep_proportion=False)
    page.insert_text((50, 60), "John Smith", fontsize=12, render_mode=3)
    assert answer(doc.tobytes()) == [("covered", "John Smith")]


def test_text_on_top_of_a_picture_is_readable():
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_image(
        pymupdf.Rect(0, 0, 400, 300), pixmap=picture("white"), keep_proportion=False
    )
    page.insert_text((50, 60), "John Smith", fontsize=12)
    assert answer(doc.tobytes()) == []


def test_pictures_text_and_shapes_share_one_paint_order():
    """The whole picture rule rests on this. It is MuPDF behaviour, so it is pinned:
    a number reported for text or a shape is its place in the list of operations."""
    doc = pymupdf.open("pdf", under_picture("white"))
    page = doc[0]
    page.draw_rect(pymupdf.Rect(10, 100, 60, 120), color=None, fill=(1, 0, 0))
    page.insert_text((50, 150), "after", fontsize=12)
    page.insert_image(pymupdf.Rect(200, 200, 220, 220), pixmap=picture("photo"))
    page.draw_rect(pymupdf.Rect(10, 200, 60, 220), color=(0, 0, 0), fill=(0, 1, 0))
    page.insert_text((50, 250), "last", fontsize=12)
    doc = pymupdf.open("pdf", doc.tobytes())
    operations = [kind for kind, *_ in doc[0].get_bboxlog()]
    assert operations == [
        "fill-text",
        "fill-image",
        "fill-path",
        "fill-text",
        "fill-image",
        "fill-path",
        "stroke-path",
        "fill-text",
    ]
    assert [s["seqno"] for s in doc[0].get_texttrace()] == [0, 3, 7]
    assert [d["seqno"] for d in doc[0].get_drawings()] == [2, 5]
    content = extract_page(doc[0], 1)
    assert [image.paint_order for image in content.images] == [1, 4]


# --------------------------------------------------------- odd text, and big pages


@pytest.mark.parametrize("angle", [17, 45, 90, 135, 180, 270])
def test_text_and_box_at_any_angle(angle):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    turn = (pymupdf.Point(200, 150), pymupdf.Matrix(angle))
    page.insert_text((200, 150), LINE, fontsize=12, morph=turn)
    rect = pymupdf.Rect(150 + LEFT, 140, 150 + RIGHT, 154)
    page.draw_rect(rect, color=None, fill=(0, 0, 0), morph=turn)
    assert answer(doc.tobytes()) == [("covered", "John Smith")]


def test_text_painted_twice_to_look_bold_comes_back_once():
    data = build(
        HIDING["black box"],
        before=(f"BT /helv 12 Tf {X + 0.3} {300 - Y} Td ({LINE}) Tj ET"),
    )
    assert answer(data) == [("covered", "John Smith")]


def test_tiny_text_is_still_text():
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((50, 50), "John Smith", fontsize=0.8)
    page.draw_rect(pymupdf.Rect(45, 45, 60, 55), color=None, fill=(0, 0, 0))
    assert answer(doc.tobytes()) == [("covered", "John Smith")]


def test_a_filled_in_form_field_under_a_box_annotation():
    """Viewers paint fields after boxes, so black typing lands on a black box."""

    def add(page):
        field = pymupdf.Widget()
        field.field_name = "name"
        field.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        field.rect = pymupdf.Rect(50, 100, 200, 120)
        field.field_value = "Mary Jones"
        page.add_widget(field)
        annot = page.add_rect_annot(pymupdf.Rect(45, 95, 205, 125))
        annot.set_colors(stroke=(0, 0, 0), fill=(0, 0, 0))
        annot.update()

    assert answer(build(annotate=add)) == [("covered", "Mary Jones")]


def test_malformed_unicode_survives_the_json_report(tmp_path):
    doc = pymupdf.open("pdf", build(HIDING["black box"]))
    font = next(
        x
        for x in range(1, doc.xref_length())
        if "/Type/Font" in doc.xref_object(x, compressed=True)
    )
    cmap = doc.get_new_xref()
    doc.update_object(cmap, "<<>>")
    doc.update_stream(
        cmap,
        b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
        b"1 begincodespacerange <00> <FF> endcodespacerange\n"
        b"1 beginbfchar <4A> <D800> endbfchar\nendcmap end end",
    )
    doc.xref_set_key(font, "ToUnicode", f"{cmap} 0 R")
    findings = scan(doc.tobytes())
    assert findings[0].verdict is Verdict.FAKE_REDACTION
    out = tmp_path / "report.json"
    out.write_bytes(
        report_json.to_bytes(ScanReport("a.pdf", 1, tuple(findings), "now"))
    )
    assert json.loads(out.read_text(encoding="utf-8"))["has_leak"] is True


def test_letters_are_only_read_where_something_could_hide_them():
    """Reading single letters is most of the work, so plain pages go without."""

    def letters(data):
        doc = pymupdf.open("pdf", data)
        return sum(len(span.chars) for span in extract_page(doc[0], 1).spans)

    assert letters(build(HARMLESS["underline"])) == 0
    assert letters(build(f"0 g 0 {HIGH + 4} 400 20 re f")) == 0
    assert letters(build(HIDING["black box"])) == len(LINE.replace(" ", ""))
    assert letters(build(annotate=lambda page: _highlight(page, (1, 1, 0)))) > 0


def test_a_box_made_of_thin_lines_is_found():
    lines = " ".join(f"{LEFT} {LOW + i / 2} {WIDE} 0.52 re f" for i in range(28))
    assert answer(build(f"0 g {lines}")) == [("covered", "John Smith")]


def dense(count, crossing=False):
    """As many boxes as lines of text. The file stays tiny, the work must too."""
    parts = []
    for i in range(count):
        x, y = 10 + (i // 100) * 28, 780 - (i % 100) * 7.5
        if crossing:
            x, y = 50, 693
        parts.append(f"BT /helv 4 Tf {x} {y} Td (Secret{i}) Tj ET")
    for i in range(count):
        if crossing:
            parts.append(f"{40 - i * 0.01} 690 m 200 690 l 200 701 l 40 701 l f")
        else:
            parts.append(f"{8 + (i // 100) * 28} {778 - (i % 100) * 7.5} 27 7 re f")
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    page.insert_font(fontname="helv")
    page.insert_text((0, 0), " ")
    doc.update_stream(page.get_contents()[0], "\n".join(parts).encode())
    return doc.tobytes(deflate=True)


def test_a_thousand_boxes_over_a_thousand_lines_is_quick():
    """Processor time, so that a busy machine cannot change the answer. The engine
    uses one thread, so on an idle machine this is also the time a person waits."""
    started = time.process_time()
    findings = scan(dense(1000))
    took = time.process_time() - started
    assert len(findings) == 1000
    assert took < 5, f"took {took:.1f} s"


def test_twice_the_page_costs_at_most_about_three_times_as_much():
    def cost(count):
        started = time.process_time()
        scan(dense(count))
        return time.process_time() - started

    assert_growth(cost, 500, 1000, 3, 0.3)


def test_too_much_work_is_said_out_loud_and_keeps_what_was_found():
    started = time.process_time()
    findings = scan(dense(1000, crossing=True))
    assert time.process_time() - started < 15
    assert findings[-1].code == "limit"
    assert findings[-1].verdict is Verdict.UNCERTAIN
    assert findings[0].verdict is Verdict.FAKE_REDACTION


# ------------------------------------------------------------------------- layers


def layered(on=False):
    """The name is on a layer of its own. Switched off, no viewer shows it."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((50, 60), "Dear reader", fontsize=12)
    layer = doc.add_ocg("Draft", on=on)
    page.insert_text((50, 90), "Mary Jones", fontsize=12, oc=layer)
    page.insert_text((50, 120), "Carl Young", fontsize=12, oc=layer)
    return doc.tobytes()


def test_text_on_a_switched_off_layer_is_uncertain():
    (finding,) = scan(layered())
    assert (finding.verdict, finding.code) == (Verdict.UNCERTAIN, "hidden_layer")
    assert finding.recovered_text == "Mary Jones Carl Young"
    assert [round(c.bbox[0]) for c in finding.covered] == [50, 50]


def test_text_on_a_layer_that_is_shown_is_clean():
    assert answer(layered(on=True)) == []


def test_looking_at_hidden_layers_does_not_switch_them_on():
    doc = pymupdf.open("pdf", layered())
    before = doc[0].get_pixmap().samples
    extract_document(doc)
    assert doc[0].get_pixmap().samples == before
    assert "Mary" not in doc[0].get_text()


# ------------------------------------------------------------------ spaced letters


@pytest.mark.parametrize(
    "text, spacing, expected",
    [
        ("Dear John Smith", 6, "Dear John Smith"),
        ("SECRET", 8, "SECRET"),
        ("Dear John Smith", 0, "Dear John Smith"),
        ("Plan A B C", 0, "Plan A B C"),
    ],
)
def test_letters_set_far_apart_are_still_words(text, spacing, expected):
    drawing = "0 g 40 220 350 40 re f"
    spaced = build(drawing, line=text)
    doc = pymupdf.open("pdf", spaced)
    xref = doc[0].get_contents()[0]
    stream = doc.xref_stream(xref).replace(b" Tf ", b" Tf %d Tc " % spacing)
    doc.update_stream(xref, stream)
    assert answer(doc.tobytes()) == [("covered", expected)]


def on_a_grid(text, step, spaces=True):
    """Every letter starts one even step after the last, whatever its width, as on a
    form or a typewriter. Narrow letters leave wide gaps, which are not spaces."""
    parts = [
        f"BT /helv 12 Tf {50 + i * step} 240 Td ({letter}) Tj ET"
        for i, letter in enumerate(text)
        if spaces or letter != " "
    ]
    return build("0 g 40 220 350 40 re f", before=" ".join(parts), line=" ")


@pytest.mark.parametrize("name", ["Priya Venkatesan", "Dmitri Halvorsen"])
@pytest.mark.parametrize("step", [7.2, 10])
@pytest.mark.parametrize("spaces", [True, False])
def test_letters_on_an_even_grid_keep_their_words_whole(name, step, spaces):
    assert answer(on_a_grid(name, step, spaces)) == [("covered", name)]


def test_gaps_between_words_survive_without_a_space_in_the_file():
    """Every letter is placed by hand, 6 pt apart, and the words 14 pt."""
    x, parts = 50.0, []
    for word in ("Dear", "John", "Smith"):
        for letter in word:
            parts.append(f"BT /helv 12 Tf {x} 240 Td ({letter}) Tj ET")
            x += pymupdf.get_text_length(letter, fontsize=12) + 6
        x += 8
    data = build("0 g 40 220 350 40 re f", before=" ".join(parts), line=" ")
    assert answer(data) == [("covered", "Dear John Smith")]


# -------------------------------------------------------- the rounded end of a mark


def test_a_comma_that_can_still_be_seen_is_not_part_of_the_name():
    """The round end of a highlight reaches over the comma by a fraction."""

    def add(reach):
        def highlight(page):
            annot = page.add_highlight_annot(
                pymupdf.Rect(LEFT, 300 - HIGH, RIGHT + reach, 300 - LOW)
            )
            annot.set_colors(stroke=(0, 0, 0))
            annot.update()

        return highlight

    assert answer(build(annotate=add(-3))) == [("covered", "John Smith")]
    assert answer(build(annotate=add(0))) == [("covered", "John Smith")]
    assert answer(build(annotate=add(3.4))) == [("covered", "John Smith,")]
