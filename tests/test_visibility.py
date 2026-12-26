"""Does every letter in the file also show on the page? Tricks that no rule names, and
harmless pages that look a little like them.

Uses the line `Dear John Smith, hello office` of test_covers, with something drawn
after it, and checks the fixed copy of the same page as well.
"""

import time

import pymupdf
import pytest
import test_covers as covers
from test_covers import BOX, HIGH, LEFT, LOW, RIGHT, WIDE, answer, build, picture

from trueredact.core import extractor
from trueredact.session import Session

TALL = HIGH - LOW
NAME = "John Smith"
AGAIN = f"BT /helv 12 Tf {LEFT} {LOW + 4} Td"


def resource(kind, name, body, stream=None):
    """An `annotate` step that adds a pattern or a drawing to the page's resources."""

    def add(page):
        doc = page.parent
        new = doc.get_new_xref()
        doc.update_object(new, body)
        if stream is not None:
            doc.update_stream(new, stream)
        found, value = doc.xref_get_key(page.xref, "Resources")
        owner = int(value.split()[0]) if found == "xref" else page.xref
        prefix = "" if found == "xref" else "Resources/"
        doc.xref_set_key(owner, f"{prefix}{kind}", f"<</{name} {new} 0 R>>")

    return add


def pattern(paint, step=4):
    return resource(
        "Pattern",
        "P1",
        f"<</Type/Pattern/PatternType 1/PaintType 1/TilingType 1/BBox[0 0 {step} {step}]"
        f"/XStep {step}/YStep {step}/Resources<<>>>>",
        paint,
    )


def gradient(first="0 0 0", last="0 0 0"):
    return resource(
        "Pattern",
        "P1",
        "<</Type/Pattern/PatternType 2/Shading<</ShadingType 2/ColorSpace/DeviceRGB"
        f"/Coords[{LEFT} 0 {RIGHT} 0]/Extend[true true]/Function<</FunctionType 2"
        f"/Domain[0 1]/N 1/C0[{first}]/C1[{last}]>>>>>>",
    )


def pictures(*areas, kind="black"):
    def add(page):
        for x0, x1 in areas:
            page.insert_image(
                pymupdf.Rect(x0, 300 - HIGH, x1, 300 - LOW),
                pixmap=picture(kind),
                keep_proportion=False,
            )

    return add


def lines(gap, width, dash=""):
    rows = "".join(
        f"{LEFT - 1} {LOW + i * gap} m {RIGHT + 1} {LOW + i * gap} l "
        for i in range(int(TALL / gap) + 1)
    )
    return f"{dash} {width} w 0 G {rows} S"


HALF = (LEFT + RIGHT) / 2
FILL = f"/Pattern cs /P1 scn {BOX} f"

HIDING = {
    "a pattern of solid tiles": {
        "drawing": FILL,
        "annotate": pattern(b"0 g 0 0 4 4 re f"),
    },
    "a pattern of dense stripes": {
        "drawing": FILL,
        "annotate": pattern(b"0 g 0 0 4 3.8 re f"),
    },
    "a gradient of one colour": {"drawing": FILL, "annotate": gradient()},
    "lines a point wide": {"drawing": lines(1, 1.1)},
    "a hundred thin lines": {"drawing": lines(0.25, 0.3)},
    "dashes without gaps": {"drawing": lines(1.2, 1.3, "[9 .001] 0 d")},
    "a pen that goes to and fro": {
        "drawing": f"1.4 w 0 G {LEFT - 1} {LOW} m "
        + "".join(
            f"{(RIGHT + 1, LEFT - 1)[i % 2]} {LOW + i * 0.9:.2f} l " for i in range(18)
        )
        + "S"
    },
    "two pictures side by side": {
        "annotate": pictures((LEFT - 1, HALF), (HALF - 1, RIGHT + 1))
    },
    "eight narrow pictures": {
        "annotate": pictures(
            *((LEFT + i * WIDE / 8, LEFT + (i + 1) * WIDE / 8 + 0.5) for i in range(8))
        )
    },
    "a picture and a box": {
        "drawing": f"0 g {LEFT} {LOW} {WIDE / 2} {TALL} re f",
        "annotate": pictures((HALF - 1, RIGHT + 1)),
    },
}


def check(data, secret=NAME):
    """The scan says exactly the secret, and nothing of it is left in the fixed copy."""
    assert answer(data) == [("covered", secret)]
    fixed = fix(data)
    assert answer(fixed) == []
    left = "".join(pymupdf.open("pdf", fixed)[0].get_text().split())
    assert "".join(secret.split()) not in left
    return fixed


def fix(data):
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    for page in range(1, session.info()["page_count"] + 1):
        session.scan_page(page)
    result = session.fix([])
    assert result["ok"], result
    return result["data"]


def turned(data, rotation=0, crop=None):
    doc = pymupdf.open("pdf", data)
    if crop:
        doc[0].set_cropbox(pymupdf.Rect(crop))
    doc[0].set_rotation(rotation)
    return doc.tobytes()


@pytest.mark.parametrize("name", HIDING)
def test_whatever_covers_the_name_is_found_and_fixed(name):
    check(build(**HIDING[name]))


@pytest.mark.parametrize("rotation", [90, 180, 270])
@pytest.mark.parametrize("name", list(HIDING)[:3] + list(HIDING)[-3:])
def test_the_same_on_turned_and_cropped_pages(name, rotation):
    data = turned(build(**HIDING[name]), rotation, crop=(30, 20, 330, 200))
    assert answer(data) == [("covered", NAME)]


# ------------------------------------------------------------- text like its background


@pytest.mark.parametrize(
    "before, annotate, color",
    [
        ("/Pattern cs /P1 scn 0 200 400 100 re f", gradient(), "0 g"),
        (
            "/Pattern cs /P1 scn 0 200 400 100 re f",
            gradient(".1 .2 .6", ".12 .22 .62"),
            ".11 .21 .61 rg",
        ),
        (
            "/Pattern cs /P1 scn 0 200 400 100 re f",
            pattern(b".2 .4 .2 rg 0 0 4 4 re f"),
            ".2 .4 .2 rg",
        ),
        # Written with many small boxes, none of them behind a whole letter
        (
            "".join(f"0 0 .5 rg {x} 220 1.5 40 re f " for x in range(40, 250)),
            None,
            "0 0 .5 rg",
        ),
    ],
)
def test_text_in_the_colour_of_whatever_lies_behind_it(before, annotate, color):
    data = build(
        f"{color} BT /helv 12 Tf 50 230 Td (Mary Jones) Tj ET",
        before=before,
        annotate=annotate,
        extra=[((300, 150), "CV")],
        line="",
    )
    check(data, "Mary Jones")


def test_the_same_letters_in_another_colour_are_readable():
    data = build(
        "1 1 0 rg BT /helv 12 Tf 50 230 Td (Mary Jones) Tj ET",
        before="/Pattern cs /P1 scn 0 200 400 100 re f",
        annotate=gradient(),
        line="",
    )
    assert answer(data) == []


@pytest.mark.parametrize("size", [0.5, 1, 2, 3, 5, 8])
def test_small_white_text_comes_back_whole(size):
    words = "Mary Jones will fill it"
    check(build(f"1 g BT /helv {size} Tf 50 200 Td ({words}) Tj ET", line="CV"), words)


# ----------------------------------------------------------- lines one can see through


def test_a_hatch_that_leaves_the_letters_readable_is_clean():
    assert answer(build(lines(3, 0.4))) == []


def test_hairlines_that_only_some_programs_draw_thin_are_uncertain():
    assert [code for code, _ in answer(build(lines(0.8, 0)))] == ["partly_covered"]


def test_letters_half_lost_between_lines_are_uncertain():
    codes = {code for code, _ in answer(build(lines(2, 1.3)))}
    assert codes == {"partly_covered"}


# ---------------------------------------------------------------- a new value on top


@pytest.mark.parametrize(
    "old, new, shift",
    [
        ("5500", "55000", 0),
        ("5500", "55000", -3.3),
        ("1000", "10000", 0),
        ("110", "1100", -3.3),
        ("72,500", "68,000", 0),
        ("1 250 000", "1 350 000", 0),
        ("Harriet Quill", "Martin Quinn", 0),
        ("Marian Quill", "Martin Tanner", 0),
        ("Anna", "Annabel", 0),
        ("-500", "500", 0),
    ],
)
def test_the_old_value_comes_back_whole(old, new, shift):
    wide = pymupdf.get_text_length(old, fontsize=12)
    data = build(
        f"1 g 48 236 {wide + 14} 14 re f 0 g "
        f"BT /helv 12 Tf {50 + shift} 240 Td ({new}) Tj ET",
        line=old,
    )
    found = answer(data)
    # A word that both have is a harmless copy
    assert [code for code, _ in found] == ["covered"]
    assert found[0][1] == old.removesuffix("" if new[:3] != old[:3] else "\0")
    left = pymupdf.open("pdf", fix(data))[0].get_text().split()
    assert left == new.split()


def test_a_price_retyped_between_the_same_words():
    data = build(
        "1 g 48 236 200 14 re f 0 g BT /helv 12 Tf 50 240 Td (EUR 68,000 per year) Tj ET",
        line="EUR 72,500 per year",
    )
    assert answer(data) == [("covered", "72,500")]
    fixed = pymupdf.open("pdf", fix(data))[0].get_text().split()
    assert fixed == ["EUR", "68,000", "per", "year"]


def test_the_same_words_painted_again_are_no_secret():
    again = f"1 g {BOX} f 0 g {AGAIN} (John Smith) Tj ET"
    assert answer(build(again)) == []


@pytest.mark.parametrize("shift", [0.3, 1])
def test_shadows_and_fake_bold_are_harmless(shift):
    bold = f"0 g BT /helv 12 Tf {50 + shift} {240 - shift} Td ({covers.LINE}) Tj ET"
    assert answer(build(bold)) == []


# ------------------------------------------------------------- letters without paint


def test_letters_that_only_cut_are_found_under_a_box_and_without_one():
    cut = f"q BT 7 Tr /helv 12 Tf {LEFT} 240 Td (Peter Kowalski) Tj ET Q"
    assert answer(build(cut, line="Dear")) == [("covered", "Peter Kowalski")]
    boxed = f"{cut} 0 g {LEFT} {LOW} 100 {TALL} re f"
    check(build(boxed, line="Dear"), "Peter Kowalski")


def test_letters_cut_out_of_a_bright_picture_are_readable():
    cut = (
        "q BT 7 Tr /helv 40 Tf 50 140 Td (Summer) Tj ET "
        "/Pattern cs /P1 scn 0 100 400 100 re f Q"
    )
    data = build(cut, annotate=gradient("1 0 0", "0 0 1"), line="Dear")
    assert answer(data) == []


def test_text_cut_away_is_uncertain():
    data = build(
        "q 300 20 10 10 re W n BT /helv 12 Tf 50 200 Td (Peter Kowalski) Tj ET Q",
        line="Dear",
    )
    assert answer(data) == [("not_shown", "Peter Kowalski")]


def test_black_squares_typed_over_a_name():
    squares = "0 g BT /ZaDb 17 Tf " + " ".join(
        f"1 0 0 1 {LEFT - 2 + i * 9} {LOW + 1} Tm (n) Tj" for i in range(8)
    )
    data = build(
        squares + " ET",
        annotate=lambda page: page.insert_font(fontname="ZaDb"),
    )
    found = answer(data)
    assert [code for code, _ in found] == ["covered"]
    assert NAME in found[0][1]


# --------------------------------------------------------------------- hidden notes


@pytest.mark.parametrize(
    "flag", [pymupdf.PDF_ANNOT_IS_HIDDEN, pymupdf.PDF_ANNOT_IS_NO_VIEW]
)
def test_a_hidden_comment_is_uncertain(flag):
    def add(page):
        note = page.add_text_annot((100, 100), "Peter Kowalski")
        note.set_flags(flag)

    assert answer(build(annotate=add)) == [("not_shown", "Peter Kowalski")]


def test_a_shown_comment_and_an_empty_hidden_one_are_fine():
    def add(page):
        page.add_text_annot((100, 100), "Peter Kowalski")
        page.add_text_annot((150, 100), "").set_flags(pymupdf.PDF_ANNOT_IS_HIDDEN)

    assert answer(build(annotate=add)) == []


# ------------------------------------------------- copies that are not readable copies

FLAT = {
    "squashed letters": "0.1 Tz 50 100 Td",
    "a squashed page": "0.001 0 0 1 50 100 Tm",
    "letters without height": "1 0 0 0.05 50 100 Tm",
}


@pytest.mark.parametrize("how", FLAT)
def test_a_copy_nobody_can_read_is_no_excuse(how):
    data = build(f"0 g {BOX} f BT /helv 12 Tf {FLAT[how]} (John Smith) Tj ET")
    assert ("covered", NAME) in answer(data)
    # The dots it leaves are on view, so removing them is left to a person
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    session.scan_page(1)
    result = session.fix([])
    assert (result["ok"], result["manual"]) == (False, ["p1-1"])


def text_of(data):
    return pymupdf.open("pdf", data)[0].get_text()


def test_a_copy_that_is_cut_away_or_off_the_page_is_no_excuse():
    for hidden in (
        "q 300 20 10 10 re W n BT /helv 12 Tf 50 200 Td (John Smith) Tj ET Q",
        "BT /helv 12 Tf 50 -50 Td (John Smith) Tj ET",
        "1 g BT /helv 12 Tf 50 200 Td (John Smith) Tj ET",
    ):
        data = build(f"0 g {BOX} f {hidden}")
        assert ("covered", NAME) in answer(data), hidden
        # What is still there is told, never silently left behind
        fixed = fix(data)
        assert "Smith" not in text_of(fixed)
        assert answer(fixed) in ([], [("not_shown", NAME)])


def test_an_invisible_copy_over_lines_goes_with_the_name():
    rows = "".join(f"40 {y} m 300 {y} l " for y in range(190, 220, 5))
    copy = "BT 3 Tr /helv 12 Tf 50 200 Td (John Smith) Tj ET"
    fixed = fix(build(f"0 g {BOX} f 0.5 w 0 G {rows} S {copy}"))
    assert "Smith" not in text_of(fixed)


def test_a_readable_copy_on_the_page_is_still_told():
    data = build(f"0 g {BOX} f BT /helv 12 Tf 50 100 Td (John Smith) Tj ET")
    assert answer(data) == [("repeated", NAME)]


def test_invisible_words_over_the_lines_of_a_table_are_hidden():
    rows = "".join(f"40 {y} m 300 {y} l " for y in range(190, 220, 5))
    data = build(f"0.5 w 0 G {rows} S BT 3 Tr /helv 12 Tf 50 200 Td (Mary Jones) Tj ET")
    assert answer(data) == [("covered", "Mary Jones")]


# ------------------------------------------------------------------- other scripts


@pytest.mark.parametrize("words", ["कविता शर्मा", "محمد الأحمد", "王小明太郎"])
@pytest.mark.parametrize("how", ["lines", "white"])
def test_other_scripts(words, how):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    color = "white" if how == "white" else "black"
    page.insert_htmlbox(
        (50, 50, 350, 90), f"<p style='color:{color};font-size:20px'>{words}</p>"
    )
    page.insert_text((50, 200), "Witness")
    if how == "lines":
        for y in range(80):
            page.draw_line((40, 45 + y * 0.6), (360, 45 + y * 0.6), width=0.7)
    data = doc.tobytes()
    # The font leaves some joined letters without a name, so not every one comes back
    found = answer(data)
    assert {code for code, _ in found} == {"covered"}
    known = [c for _, text in found for c in text if c.isalpha()]
    assert len(known) >= 0.6 * sum(c.isalpha() for c in words)
    if "�" in "".join(text for _, text in found):
        return  # and then nobody can look for the words, so a fix is refused
    left = pymupdf.open("pdf", fix(data))[0].get_text().split()
    assert left == ["Witness"]


# --------------------------------------------------------------------------- cost


def test_twice_the_letters_cost_at_most_about_three_times_as_much():
    def cost(count):
        words = "".join(
            f"1 0 0 1 {20 + i % 20 * 18} {290 - i // 20 * 3} Tm (Ann) Tj "
            for i in range(count)
        )
        data = build(f"1 g BT /helv 3 Tf {words} ET", line="CV")
        started = time.process_time()
        assert answer(data)
        return time.process_time() - started

    small = min(cost(700) for _ in range(2))
    assert cost(1400) < 3 * small + 0.5


def test_mupdf_reads_a_page_only_under_the_lock(monkeypatch):
    """Its error log is shared. Unlocked, a broken page in one thread made a good page
    in another thread look unreadable."""
    lock, unlocked = extractor._diagnostics_lock, []

    def watch(owner, name):
        real = getattr(owner, name)

        def watched(*args, **kwargs):
            if not lock.locked():
                unlocked.append(name)
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, watched)

    watch(extractor, "too_much")
    watch(pymupdf.Page, "get_displaylist")
    for name in ("fz_run_page", "fz_run_display_list"):
        watch(pymupdf.mupdf, name)
    assert ("covered", NAME) in answer(build(f"0 g {BOX} f"))
    assert unlocked == []


def cropped(content, box, turn=0):
    doc = pymupdf.open("pdf", build(content))
    doc[0].set_cropbox(pymupdf.Rect(box))
    doc[0].set_rotation(turn)
    return doc.tobytes()


def scanned(data):
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    session.scan_page(1)
    return session, session.result()["findings"]


@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_words_outside_the_visible_page_are_told_and_go_when_asked(turn):
    data = cropped(
        "BT /helv 12 Tf 60 150 Td (All is well) Tj 0 -110 Td (Clara Stone) Tj "
        "0 -14 Td (Ruth Fox) Tj ET",
        (0, 0, 300, 220),
        turn,
    )
    session, findings = scanned(data)
    assert [(f["verdict"], f["code"]) for f in findings] == [("uncertain", "not_shown")]
    finding = findings[0]
    assert finding["text"].split() == ["Clara", "Stone", "Ruth", "Fox"]
    assert finding["boxes"] == [] and finding["fixable"]
    assert "outside the visible page" in finding["reason"]
    assert not session.fix([])["ok"]
    result = session.fix([finding["id"]])
    assert result["ok"], result
    raw = pymupdf.open("pdf", result["data"])
    raw[0].set_cropbox(raw[0].mediabox)
    text = raw[0].get_text()
    assert "All is well" in text and "hello office" in text
    assert not {"Clara", "Stone", "Ruth", "Fox"} & set(text.split())
    assert answer(result["data"]) == []


def test_a_name_cut_by_the_edge_of_the_page_is_told():
    data = cropped("BT /helv 12 Tf 60 150 Td (John Smith) Tj ET", (0, 0, 97, 300))
    [(code, text)] = answer(data)
    assert code == "not_shown" and "mith" in text.split() and "John" not in text


def test_only_a_mark_outside_the_page_is_no_text():
    data = cropped(
        "BT /helv 12 Tf 60 150 Td (Well) Tj 0 -110 Td (. -) Tj ET", (0, 0, 300, 220)
    )
    assert answer(data) == []


def marked(text_color, over, strength=0.4):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    page.insert_text((40, 100), "Harriet Quill 1111 illicit", color=text_color)
    page.draw_rect((38, 88, 250, 104), fill=over, color=None, fill_opacity=strength)
    return doc.tobytes()


@pytest.mark.parametrize("over", [(1, 1, 0), (1, 0.9, 0), (0.6, 1, 0.6)])
@pytest.mark.parametrize("grey", [0.6, 0.7, 0.75, 0.8, 0.85, 0.9])
def test_pale_print_under_a_marker_is_no_leak(grey, over):
    findings = scanned(marked((grey,) * 3, over))[1]
    assert {f["verdict"] for f in findings} <= {"uncertain"}


@pytest.mark.parametrize("ink", [(0, 0, 0), (0.3, 0.3, 0.3), (1, 1, 1)])
@pytest.mark.parametrize("over", [(1, 1, 1), (1, 1, 0), (0, 0, 0)])
def test_a_nearly_solid_box_still_hides(ink, over):
    findings = scanned(marked(ink, over, 0.93))[1]
    assert [f["verdict"] for f in findings] == ["leak"]
