"""Comments over form fields, and fields over comments.

Most viewers paint comments and fields in the order of the file. MuPDF paints all fields
last, so a black comment over a filled field looks harmless to it.
"""

import pymupdf
import pytest

from trueredact.core import extractor, order
from trueredact.core.detector import detect_page
from trueredact.core.fixer import _left_below
from trueredact.session import Session

NAME = "Jerome Pickard"
SPOT = (100, 100, 260, 120)
WIDE = (98, 98, 262, 122)
BLACK = "0 g 0 0 {w} {h} re f"
SHOWN = "q BT /Helv 12 Tf 0 g 2 6 Td ({text}) Tj ET Q"
FILLED = "1 g 0 0 {w} {h} re f " + SHOWN


def note(kind, box, look, more="", flags=4):
    return {"kind": kind, "box": box, "look": look, "more": more, "flags": flags}


def field(text=NAME, box=SPOT, look=FILLED, kind="Tx", more="", flags=4):
    value = f"/FT/{kind}/T(f{box[1]})/DA(/Helv 12 Tf 0 g)/V({text})/DV({text})"
    look = look and look.replace("{text}", text)
    return note("Widget", box, look, value + more, flags)


def cover(kind="Square", box=WIDE, look=BLACK, more="", flags=4):
    return note(kind, box, look, more, flags)


def build(*notes, content="", need=False, direct=False):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((40, 40), "Form 12")
    pages_font = doc.get_new_xref()
    doc.update_object(
        pages_font, "<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Name/Helv>>"
    )
    listed, fields = [], []
    for item in notes:
        x0, y0, x1, y1 = item["box"]
        w, h = x1 - x0, y1 - y0
        looks = ""
        if item["look"]:
            form = doc.get_new_xref()
            doc.update_object(
                form,
                f"<</Type/XObject/Subtype/Form/BBox[0 0 {w} {h}]"
                f"/Resources<</Font<</Helv {pages_font} 0 R>>"
                "/ExtGState<</Mul<</BM/Multiply>>>>>>>>",
            )
            look = item["look"].replace("{w}", str(w)).replace("{h}", str(h))
            doc.update_stream(form, look.encode("latin-1"), new=True)
            looks = f"/AP<</N {form} 0 R>>"
        said = (
            f"<</Type/Annot/Subtype/{item['kind']}/Rect[{x0} {300 - y1} {x1} {300 - y0}]"
            f"/F {item['flags']}{looks}{item['more']}>>"
        )
        if direct:
            listed.append(said)
            continue
        xref = doc.get_new_xref()
        doc.update_object(xref, said)
        listed.append(f"{xref} 0 R")
        if item["kind"] == "Widget":
            fields.append(f"{xref} 0 R")
    doc.xref_set_key(page.xref, "Annots", f"[{' '.join(listed)}]")
    doc.xref_set_key(
        doc.pdf_catalog(),
        "AcroForm",
        f"<</Fields[{' '.join(fields)}]/DR<</Font<</Helv {pages_font} 0 R>>>>"
        f"/DA(/Helv 12 Tf 0 g){'/NeedAppearances true' if need else ''}>>",
    )
    if content:
        first = page.get_contents()[0]
        doc.update_stream(first, doc.xref_stream(first) + content.encode())
    return doc.tobytes()


def scan(data):
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    session.scan_page(1)
    return session, session.result()["findings"]


def answer(data):
    return [(f["verdict"], f["code"], f["text"]) for f in scan(data)[1]]


def everything(data):
    doc = pymupdf.open("pdf", data)
    return "".join(
        doc.xref_object(x) + (doc.xref_stream(x) or b"").decode("latin-1")
        for x in range(1, doc.xref_length())
    )


LEAK = [("leak", "covered", NAME)]

COVERS = {
    "square": cover(),
    "free text": cover("FreeText", more="/DA(/Helv 12 Tf 0 g)/Contents()"),
    "stamp": cover("Stamp"),
    "polygon": cover("Polygon", more="/Vertices[0 0 9 0 9 9]"),
    "line": cover("Line", look="0 G 24 w 0 12 m {w} 12 l S", more="/L[98 190 262 190]"),
    "ink": cover(
        "Ink",
        look="0 G 9 w 0 4 m {w} 4 l 0 12 m {w} 12 l 0 20 m {w} 20 l S",
        more="/InkList[[98 190 262 190]]",
    ),
    "black highlight": cover(
        "Highlight",
        look="/Mul gs " + BLACK,
        more="/QuadPoints[98 202 262 202 98 178 262 178]",
    ),
}


@pytest.mark.parametrize("look", [FILLED, SHOWN])
@pytest.mark.parametrize("kind", COVERS)
def test_a_comment_after_the_field_hides_its_value(kind, look):
    data = build(field(look=look), COVERS[kind])
    session, findings = scan(data)
    assert [(f["verdict"], f["code"], f["text"]) for f in findings] == LEAK
    fixed = session.fix([])
    assert fixed["ok"], fixed
    assert "Jerome" not in everything(fixed["data"])
    assert "Pickard" not in everything(fixed["data"])
    assert answer(fixed["data"]) == []


@pytest.mark.parametrize("look", [SHOWN, FILLED])
def test_a_field_after_the_comment_lies_on_top(look):
    white = look.replace(" 0 g 2 6", " 1 g 2 6") if look == SHOWN else look
    assert answer(build(cover(), field(look=white))) == []


def test_a_box_of_the_page_lies_under_every_field():
    box = " q .8 g 98 178 164 24 re f Q"
    assert answer(build(field(), content=box)) == []
    far = cover(box=(10, 200, 30, 220))
    assert answer(build(field(), far, content=box)) == []


def test_only_the_covered_fields_are_told():
    data = build(
        field("Ann Lee", (100, 60, 260, 80)),
        field(),
        field("Tom Ray", (100, 140, 260, 160)),
        cover(),
    )
    session, findings = scan(data)
    assert [f["text"] for f in findings] == [NAME]
    fixed = session.fix([])
    text = everything(fixed["data"])
    assert fixed["ok"] and "Ann Lee" in text and "Tom Ray" in text


def test_a_half_covered_value_is_told_with_its_covered_part():
    [(verdict, _, text)] = answer(build(field(), cover(box=(140, 98, 262, 122))))
    assert verdict == "leak" and "Pickard" in text


def test_a_list_field():
    chosen = field(kind="Ch", more="/Ff 131072/Opt[(Jerome Pickard)(Ann Lee)]")
    assert answer(build(chosen, cover())) == LEAK


def signature(name, signed):
    value = "/V<</Type/Sig/Filter/F/ByteRange[0 1 2 3]/Contents<00>>>" if signed else ""
    look = SHOWN.replace("{text}", name) if name else None
    return note("Widget", SPOT, look, "/FT/Sig/T(s)" + value)


def test_a_signature_under_a_comment():
    assert answer(build(signature(NAME, True), cover())) == LEAK
    # MuPDF draws the word SIGN there, which the file does not have
    assert answer(build(signature("", False), cover())) == []
    assert answer(build(signature(NAME, False), cover())) != []


def test_a_ticked_box_under_a_comment_is_not_clean():
    tick = field("Yes", (100, 100, 120, 120), "BT /Helv 14 Tf 3 4 Td (X) Tj ET", "Btn")
    findings = answer(build(tick, cover(box=(98, 98, 122, 122))))
    assert [f[2] for f in findings] == ["X"]


@pytest.mark.parametrize("need", [False, True])
def test_a_field_without_a_drawing(need):
    """Viewers draw the value themselves."""
    [(verdict, _, text)] = answer(build(field(look=None), cover(), need=need))
    assert text == NAME and verdict in ("leak", "uncertain")
    assert answer(build(field(look=None), need=need)) == []


@pytest.mark.parametrize("flags", [2, 32])
def test_a_comment_nobody_sees_hides_nothing(flags):
    assert answer(build(field(), cover(flags=flags))) == []


def test_a_cover_that_is_not_printed_still_hides():
    assert answer(build(field(), cover(flags=0))) == LEAK


@pytest.mark.parametrize("flags", [2, 32])
def test_a_field_nobody_sees_is_uncertain(flags):
    findings = answer(build(field(flags=flags), cover()))
    assert findings == [("uncertain", "not_shown", NAME)]


def test_a_comment_typed_over_a_filled_field_is_uncertain():
    """On top in most viewers, and under the field where all fields come last."""
    typed = cover("FreeText", SPOT, SHOWN.replace("{text}", "Ann Lee"))
    empty = field("", look="1 1 .8 rg 0 0 {w} {h} re f")
    assert answer(build(empty, typed)) == [("uncertain", "order_unknown", "Ann Lee")]
    assert answer(build(field("", look="q Q"), typed)) == []


def test_entries_without_a_drawing_do_not_shift_the_order():
    link = note("Link", (300, 10, 320, 20), None)
    popup = note("Popup", (300, 10, 320, 20), None)
    data = build(link, popup, field(), link, popup, cover(), link)
    assert answer(data) == LEAK
    assert answer(build(link, field(), popup, cover(), direct=True)) == LEAK


@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_turned_and_cropped_pages(turn):
    doc = pymupdf.open("pdf", build(field(), cover()))
    doc[0].set_cropbox(pymupdf.Rect(20, 20, 390, 280))
    doc[0].set_rotation(turn)
    data = doc.tobytes()
    session, findings = scan(data)
    assert [f["text"] for f in findings] == [NAME]
    assert session.fix([])["ok"]


def test_a_see_through_comment_hides_nothing():
    yellow = cover("Highlight", look="/Mul gs 1 1 0 rg 0 0 {w} {h} re f")
    assert answer(build(field(), yellow)) == []


def test_the_page_is_drawn_in_the_order_of_the_file():
    def inside(*notes):
        page = pymupdf.open("pdf", build(*notes))[0]
        drawn = order.display_list(page).get_pixmap(clip=SPOT)
        return drawn.color_topusage()

    share, colour = inside(field(look=FILLED), cover())
    assert (share, colour) == (1.0, b"\0\0\0")
    assert inside(cover(), field(look=FILLED))[1] == b"\xff\xff\xff"


def test_the_cost_grows_with_the_fields_and_not_faster(monkeypatch):
    runs = []
    real = order._mupdf.pdf_run_annot
    monkeypatch.setattr(
        order._mupdf, "pdf_run_annot", lambda *args: (runs.append(1), real(*args))
    )
    many = [field(f"N{i}", (100, i, 200, i + 1)) for i in range(200)]
    page = pymupdf.open("pdf", build(*many, cover()))[0]
    extractor.extract_page(page, 1)
    assert len(runs) <= 5 * 201


def test_the_second_check_of_a_fix_knows_the_order():
    """It counts letters still under a box, without help of the detector."""
    data = build(field(), cover())
    page = pymupdf.open("pdf", data)[0]
    findings = detect_page(extractor.extract_page(page, 1))
    assert len(_left_below(page, findings)) == len(NAME) - 1


def test_a_box_that_viewers_draw_themselves():
    plain = cover(look=None, more="/IC[0 0 0]/C[0 0 0]/BS<</W 0>>")
    assert answer(build(field(), plain)) == LEAK


def test_a_scan_paints_notes_only_under_the_lock(monkeypatch):
    unlocked, runs = [], []
    for name in ("pdf_run_annot", "pdf_run_page_contents"):
        real = getattr(order._mupdf, name)

        def watched(*args, name=name, real=real):
            runs.append(name)
            if not extractor._diagnostics_lock.locked():
                unlocked.append(name)
            return real(*args)

        monkeypatch.setattr(order._mupdf, name, watched)
    scan(build(field(), cover()))
    assert runs and unlocked == []


def test_the_picture_of_a_page_shows_the_comment_over_the_field():
    data = build(field(), cover())
    session = Session(data, max_pages=9, max_bytes=10**7)
    picture = pymupdf.Pixmap(session.render(1, 600))
    page = pymupdf.open("pdf", data)[0]
    scale = picture.width / page.rect.width
    x0, y0, x1, y1 = SPOT
    seen = {
        picture.pixel(int(x * scale), int(y * scale))
        for x in range(x0 + 2, x1 - 2)
        for y in range(y0 + 2, y1 - 2)
    }
    assert seen == {(0, 0, 0)}, "the value must not show on top of the box"
