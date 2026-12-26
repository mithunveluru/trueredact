"""The fixed copy: the hidden letters are gone from the file, and nothing else is.

`search` is written apart from the engine on purpose. It opens every stream and every
object of the new file and looks for the words, and for the glyph codes behind them.
"""

import base64
import html
import json
import re
import time
import unicodedata
from urllib.parse import quote, quote_plus

import pymupdf
import pytest
import test_covers as covers
from fixtures import generate_fixtures as fx
from fixtures.timing import assert_growth
from test_real_producers import REAL

from trueredact.core import fixer, leftovers
from trueredact.core.content import rewrite_properties, stream_readings
from trueredact.core.extractor import Glyph, painted_glyphs
from trueredact.core.words import found_in, is_nameless, secrets_in
from trueredact.session import Session

LIMITS = {"max_pages": 50, "max_bytes": 5_000_000}


def fix(data, include=()):
    """The scan of the original and the answer of fix(), for a page or a whole file."""
    session = Session(data, **LIMITS)
    for page in range(1, session.info()["page_count"] + 1):
        session.scan_page(page)
    before = session.result()
    answer = session.fix(list(include))
    assert session.result() == before, "fix() must not change what the session says"
    return before, answer


def scan(data):
    session = Session(data, **LIMITS)
    for page in range(1, session.info()["page_count"] + 1):
        session.scan_page(page)
    return session.result()


def text(data, page=0):
    return " ".join(pymupdf.open("pdf", data)[page].get_text().split())


def letters(data):
    """Every painted letter of the file with its place, in paint order."""
    return [
        (page.number, chr(c[0]), round(c[2][0], 1), round(c[2][1], 1))
        for page in pymupdf.open("pdf", data)
        for span in page.get_texttrace()
        for c in span["chars"]
        if not chr(c[0]).isspace()
    ]


def shown_bytes(stream):
    """The bytes of all strings in a content stream, joined, so that a word cut into
    pieces or written as hex is found as well."""
    out = b""
    for hexed, plain in re.findall(
        rb"<([0-9A-Fa-f\s]*)>|\(((?:\\.|[^\\()])*)\)", stream, re.DOTALL
    ):
        digits = re.sub(rb"\s", b"", hexed).decode()
        digits += "0" * (len(digits) % 2)  # as the PDF rules say
        out += bytes.fromhex(digits) if hexed else plain
    return out


def search(data, *words, codes=()):
    """Places in the file where the words, or the glyph codes for them, still are."""
    doc = pymupdf.open("pdf", data)
    needles = {
        w.encode(e, "ignore")
        for w in words
        for e in ("latin-1", "utf-8", "utf-16-be")
        if len(w.encode(e, "ignore")) >= len(w)
    } | set(codes)
    needles |= {n.hex().encode() for n in needles}
    found = []
    for xref in range(1, doc.xref_length()):
        parts = [doc.xref_object(xref, compressed=True).encode("utf-8", "replace")]
        if doc.xref_is_stream(xref):
            stream = doc.xref_stream(xref) or b""
            parts += [stream, shown_bytes(stream)]
        for part in parts:
            low = part.lower()
            found += [(xref, n) for n in needles if n and n.lower() in low]
    assert data.count(b"%%EOF") == 1, "no older version may be left in the file"
    found += [("raw", n) for n in needles if n in data]
    return found


def codes_of(data, words):
    """The two byte glyph codes that spell the words in this file, as painted."""
    found = set()
    for page in pymupdf.open("pdf", data):
        for span in page.get_texttrace():
            spelled = "".join(chr(c[0]) for c in span["chars"])
            for word in words:
                at = spelled.find(word)
                if at >= 0:
                    glyphs = [c[1] for c in span["chars"][at : at + len(word)]]
                    found.add(b"".join(max(g, 0).to_bytes(2, "big") for g in glyphs))
    return found


def difference(before, after, allowed=()):
    """How many pixels changed on page 1 outside the allowed boxes (page fractions)."""
    a, b = (
        pymupdf.open("pdf", d)[0].get_pixmap(dpi=108, alpha=False)
        for d in (before, after)
    )
    assert (a.width, a.height) == (b.width, b.height)
    if a.samples == b.samples:
        return 0
    inside = [
        (x0 * a.width - 2, y0 * a.height - 2, x1 * a.width + 2, y1 * a.height + 2)
        for x0, y0, x1, y1 in allowed
    ]
    one, two, wide = a.samples, b.samples, a.width * a.n
    count = 0
    for y in range(a.height):
        row = slice(y * a.stride, y * a.stride + wide)
        if one[row] == two[row]:
            continue
        for x in range(a.width):
            at = y * a.stride + x * a.n
            if max(abs(one[at + i] - two[at + i]) for i in range(3)) > 24 and not any(
                box[0] <= x <= box[2] and box[1] <= y <= box[3] for box in inside
            ):
                count += 1
    return count


def boxes_of(result):
    return [box for f in result["findings"] for box in f["boxes"]]


def check(data, include=()):
    """Fix the file and test everything the fixed copy promises."""
    before, answer = fix(data, include)
    assert answer["ok"], answer
    assert answer["checks"] == {
        "rescan": True,
        "text_gone": True,
        "neighbours_kept": True,
    }
    assert answer["manual"] == []
    gone = [f for f in before["findings"] if f["id"] in answer["removed"]]
    assert {f["id"] for f in gone} == {
        f["id"] for f in before["findings"] if f["verdict"] == "leak"
    } | set(include)
    assert scan(answer["data"])["verdict"] != "leak"
    words = [w for f in gone for w in f["text"].split() if len(w) > 2]
    readable = " ".join(
        text(answer["data"], p)
        for p in range(pymupdf.open("pdf", answer["data"]).page_count)
    )
    secret = [w for w in words if w not in readable]
    assert secret or not words or include
    assert search(answer["data"], *secret, codes=codes_of(data, secret)) == []
    old, new = letters(data), letters(answer["data"])
    assert [x for x in new if x not in old] == [], "nothing may move or appear"
    assert len(old) > len(new) or {f["code"] for f in gone} == {"hidden_layer"}
    allowed = boxes_of(before) + [
        box for f in gone if f["code"] == "redact_mark" for box in f["cover"]
    ]
    assert difference(data, answer["data"], allowed) == 0
    return answer["data"]


# ------------------------------------------------------------------ every leak goes

LEAKS = {
    "black box": fx.fake_redacted,
    "turned page": lambda: fx.fake_redacted(rotation=90),
    "upside down page": lambda: fx.fake_redacted(rotation=180),
    "cropped page": fx.cropped_page,
    "tilted box": fx.tilted_cover,
    "form inside a form": fx.nested_xobject,
    "picture as a cover": fx.image_cover,
    "removal mark": fx.redact_annotation,
    "box annotation": fx.square_annotation_cover,
    "overlapping boxes": fx.overlapping_covers,
    "see through box": fx.semi_transparent_cover,
}


@pytest.mark.parametrize("name", LEAKS)
def test_the_hidden_text_is_gone_and_nothing_else(name):
    check(LEAKS[name]())


@pytest.mark.parametrize("name", covers.HIDING)
def test_only_the_covered_part_of_a_line_is_removed(name):
    data = covers.build(covers.HIDING[name], states=covers.STATES)
    fixed = check(data)
    assert text(fixed) == "Dear , hello office"


@pytest.mark.parametrize(
    "name",
    [
        "chrome-part",
        "chrome-styles",
        "chrome-effects",
        "chrome-scripts",
        "libreoffice-part",
        "libreoffice-styles",
        "libreoffice-lines",
        "pdftex-part",
        "pdftex-slides",
    ],
)
def test_files_from_real_programs(name):
    check((REAL / f"{name}.pdf").read_bytes())


def test_the_original_is_never_changed():
    data = fx.fake_redacted()
    kept = bytes(data)
    session = Session(data, **LIMITS)
    session.scan_page(1)
    picture = session.render(1, 300)
    session.fix([])
    assert data == kept
    assert session.render(1, 300) == picture
    assert session.scan_page(1)["verdict"] == "leak"


def test_a_white_cover_stays_white():
    data = covers.build(covers.HIDING["white box on white paper"])
    _, answer = fix(data)
    assert difference(data, answer["data"]) == 0


# ------------------------------------------------------------- what the user chooses


def test_uncertain_spots_are_only_removed_when_asked():
    data = fx.slide_build()
    before, answer = fix(data)
    assert (answer["data"], answer["removed"], answer["ok"]) == (None, [], False)
    (spot,) = before["findings"]
    before, answer = fix(data, [spot["id"]])
    assert answer["ok"] and answer["removed"] == [spot["id"]]
    assert text(answer["data"]) == fx.SECRET, "the readable copy stays"
    assert scan(answer["data"])["verdict"] == "clean"


def test_an_unknown_id_is_an_error():
    with pytest.raises(ValueError, match="p9-9"):
        fix(fx.fake_redacted(), ["p9-9"])


def test_pages_nobody_scanned_are_scanned_before_fixing():
    doc = pymupdf.open("pdf", fx.fake_redacted())
    doc.insert_pdf(pymupdf.open("pdf", fx.fake_redacted()))
    session = Session(doc.tobytes(), **LIMITS)
    session.scan_page(1)
    answer = session.fix([])
    assert answer["removed"] == ["p1-1", "p2-1"]
    assert scan(answer["data"])["verdict"] == "clean"


def test_a_fixed_file_fixed_again_stays_the_same():
    fixed = check(covers.build(covers.HIDING["black box"]))
    _, answer = fix(fixed)
    assert (answer["data"], answer["removed"], answer["manual"]) == (None, [], [])


# ---------------------------------------------------- how the letters are written

NAME_BOX = covers.HIDING["black box"]


def raw(stream, extra=None):
    """A page 400 by 300 with this content. `extra` may change the document."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_font(fontname="helv")
    page.insert_text((0, 0), " ")
    doc.update_stream(page.get_contents()[0], stream.encode("latin-1"))
    if extra:
        extra(doc, page)
    return doc.tobytes()


def bar(y, left=50.0, right=200.0):
    return f" 0 g {left} {y - 4} {right - left} 14 re f"


@pytest.mark.parametrize(
    "lines",
    [
        "14 TL 50 240 Td (Dear Ann) Tj (Mary Jones) ' (Best wishes) ' (Tom) '",
        "14 TL 50 254 Td (Dear Ann) ' (Mary Jones) ' (Best wishes) '",
        "50 240 TD (Dear Ann) Tj 0 -14 TD (Mary Jones) Tj T* (Best wishes) Tj",
        "14 TL 50 240 Td (Dear Ann) Tj 1 .5 (Mary Jones) \" (Best wishes) '",
        "50 240 Td 14 TL (Dear Ann) Tj T* [(Ma) 20 (ry ) -90 (Jones)] TJ T* [(Be) 9 (st)] TJ",
        "14 TL 50 240 Td (Dear Ann) Tj 0 -14 Td <4d617279204a6f6e6573> Tj (Best \\(old\\)) '",
    ],
)
def test_lines_stay_in_place_however_they_are_written(lines):
    data = raw(f"BT /helv 12 Tf {lines} ET{bar(226)}")
    fixed = check(data)
    assert "Dear Ann" in text(fixed) and "Best" in text(fixed)
    assert "Mary" not in text(fixed)


def test_letters_of_a_font_made_of_drawings():
    def type3(doc, page):
        glyph, font = doc.get_new_xref(), doc.get_new_xref()
        doc.update_object(glyph, "<<>>")
        doc.update_stream(glyph, b"600 0 0 0 500 700 d1 0 0 500 700 re f")
        codes = " ".join(f"/{c}" for c in "ABCDEF")
        procs = " ".join(f"/{c} {glyph} 0 R" for c in "ABCDEF")
        doc.update_object(
            font,
            "<</Type/Font/Subtype/Type3/FontBBox[0 0 600 700]/FontMatrix[.001 0 0 .001 0 0]"
            f"/FirstChar 65/LastChar 70/Widths[600 600 600 600 600 600]/CharProcs<<{procs}>>"
            f"/Encoding<</Type/Encoding/Differences[65 {codes}]>>/Resources<<>>>>",
        )
        kind, value = doc.xref_get_key(page.xref, "Resources")
        owner = int(value.split()[0]) if kind == "xref" else page.xref
        key = "Font/T3" if kind == "xref" else "Resources/Font/T3"
        doc.xref_set_key(owner, key, f"{font} 0 R")

    data = raw(
        "BT /T3 20 Tf 50 240 Td (ABCDEF) Tj ET 0 0 1 rg 73.5 235 24 25 re f", type3
    )
    before, answer = fix(data)
    assert [f["text"] for f in before["findings"]] == ["CD"]
    assert answer["ok"]
    assert text(answer["data"]).replace(" ", "") == "ABEF"
    assert difference(data, answer["data"]) == 0


def test_one_drawing_used_by_two_pages():
    """The name is hidden on the first page only. The second one keeps it."""
    source = pymupdf.open(
        "pdf", raw("BT /helv 12 Tf 50 240 Td (Dear Mary Jones) Tj ET")
    )
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=400, height=300)
    for page in doc:
        page.show_pdf_page(page.rect, source, 0)
    doc[0].draw_rect(pymupdf.Rect(78, 45, 200, 66), color=None, fill=(0, 0, 0))
    data = doc.tobytes(garbage=4)
    _, answer = fix(data)
    assert answer["ok"]
    assert (text(answer["data"]), text(answer["data"], 1)) == (
        "Dear",
        "Dear Mary Jones",
    )
    doc[1].draw_rect(pymupdf.Rect(78, 45, 200, 66), color=None, fill=(0, 0, 0))
    check(doc.tobytes(garbage=4))


def test_a_label_typed_on_the_box_stays():
    label = f"1 g BT /helv 8 Tf {covers.LEFT + 5} 240 Td (REMOVED) Tj ET"
    fixed = check(covers.build(f"{NAME_BOX} {label}"))
    assert text(fixed) == "Dear , hello office REMOVED"


def test_an_old_number_goes_and_the_new_one_at_the_same_place_stays():
    data = raw(
        "BT /helv 12 Tf 50 240 Td (Total 5) Tj ET 1 g 0 0 400 300 re f "
        "0 g BT /helv 12 Tf 50 240 Td (Total 7) Tj ET"
    )
    # The covered word Total was painted again at the same place. It is no secret, but
    # nobody expects letters below a box that was fixed
    assert text(check(data)) == "Total 7"


def test_a_name_painted_twice_to_look_bold_goes_twice():
    twin = "BT /helv 12 Tf 50.3 240 Td (Dear John Smith, hello office) Tj ET"
    assert "Smith" not in text(check(covers.build(NAME_BOX, before=twin)))


@pytest.mark.parametrize("rotation", [0, 90, 270])
def test_turned_and_cropped_pages(rotation):
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    doc[0].set_cropbox(pymupdf.Rect(20, 20, 380, 280))
    doc[0].set_rotation(rotation)
    check(doc.tobytes())


def test_vertical_japanese():
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    font = page.insert_font(fontname="japan")
    page.insert_text((0, 0), " ")
    doc.update_stream(
        page.get_contents()[0],
        b"BT /japan 14 Tf 200 250 Td <5c717530592a90ce> Tj ET 0 g 190 190 30 30 re f",
    )
    kind, value = doc.xref_get_key(font, "Encoding")
    doc.xref_set_key(font, "Encoding", "/UniJIS-UTF16-V")
    data = doc.tobytes()
    before = scan(data)
    assert before["hidden_words"], (kind, value, before)
    _, answer = fix(data)
    assert answer["ok"], answer


# ------------------------------------------------- the same words in other places


def tagged(content, *elements):
    """A page whose text is described again for screen readers."""

    def add(doc, page):
        tree = doc.get_new_xref()
        xrefs = [doc.get_new_xref() for _ in elements]
        for xref, element in zip(xrefs, elements, strict=True):
            element = element.replace("PAGE", f"{page.xref} 0 R")
            for index, other in enumerate(xrefs):
                element = element.replace(f"ELEMENT{index}", f"{other} 0 R")
            doc.update_object(xref, f"<</Type/StructElem/P {tree} 0 R {element}>>")
        doc.update_object(tree, f"<</Type/StructTreeRoot/K[{xrefs[0]} 0 R]>>")
        doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{tree} 0 R")

    return raw(content, add)


def test_the_text_kept_for_screen_readers_goes_too():
    data = tagged(
        "/Span <</MCID 0/ActualText (Mary Jones)>> BDC BT /helv 12 Tf 50 240 Td "
        "(Mary Jones) Tj ET EMC /P <</MCID 1/ActualText (Hello)>> BDC BT /helv 12 Tf "
        f"50 200 Td (Hello) Tj ET EMC{bar(240)}",
        "/S/P/K[ELEMENT1 ELEMENT2]/Alt(A letter to Mary Jones)",
        "/S/Span/Pg PAGE/K 0/ActualText(Mary Jones)/E<feff004d0061007200790020004a006f006e00650073>",
        "/S/P/Pg PAGE/K 1/ActualText(Hello)",
    )
    fixed = check(data)
    doc = pymupdf.open("pdf", fixed)
    objects = [doc.xref_object(x, compressed=True) for x in range(1, doc.xref_length())]
    assert any("/ActualText(Hello)" in o for o in objects), "other descriptions stay"


def test_a_description_is_removed_even_if_the_letters_have_no_names():
    """Pictures of letters with made up codes: only the description says what they are."""
    data = tagged(
        "/Span <</ActualText (Mary Jones)/MCID 0>> BDC BT /helv 12 Tf 50 240 Td "
        f"(Xq7#b) Tj ET EMC{bar(240)}",
        "/S/P/K[ELEMENT1]",
        "/S/Span/Pg PAGE/K 0/ActualText(Mary Jones)",
    )
    _, answer = fix(data)
    assert answer["ok"], answer
    assert search(answer["data"], "Mary", "Jones") == []


def test_a_form_field_under_a_box_loses_its_value():
    def add(page):
        for name, top, value in (("name", 100, "Mary Jones"), ("town", 150, "Leeds")):
            field = pymupdf.Widget()
            field.field_name, field.field_value = name, value
            field.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
            field.rect = pymupdf.Rect(50, top, 200, top + 20)
            page.add_widget(field)
        annot = page.add_rect_annot(pymupdf.Rect(45, 95, 205, 125))
        annot.set_colors(stroke=(0, 0, 0), fill=(0, 0, 0))
        annot.update()

    data = covers.build(annotate=add)
    fixed = check(data)
    fields = {
        w.field_name: w.field_value for w in pymupdf.open("pdf", fixed)[0].widgets()
    }
    assert fields == {"name": "", "town": "Leeds"}


def test_a_typed_comment_under_a_box_goes():
    def add(page):
        for top, words in ((100, "Mary Jones"), (150, "Looks good")):
            page.add_freetext_annot(
                pymupdf.Rect(50, top, 200, top + 20), words, fontsize=11
            )
        annot = page.add_rect_annot(pymupdf.Rect(45, 95, 205, 125))
        annot.set_colors(stroke=(0, 0, 0), fill=(0, 0, 0))
        annot.update()

    assert "Looks good" in text(check(covers.build(annotate=add)))


def test_bookmarks_notes_and_properties_do_not_keep_the_name():
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    doc.set_toc([[1, "Letter to John Smith", 1], [1, "Office", 1]])
    doc.set_metadata({"title": "john smith file", "author": "Ann Lee"})
    doc.set_xml_metadata(
        "<x:xmpmeta xmlns:x='adobe:ns:meta/'><t>John Smith</t></x:xmpmeta>"
    )
    doc[0].add_text_annot((300, 200), "Ask John Smith about this")
    fixed = pymupdf.open("pdf", check(doc.tobytes()))
    assert fixed.metadata["author"] == "Ann Lee"
    assert "file" in fixed.metadata["title"]
    titles = [title for _, title, _ in fixed.get_toc()]
    assert titles[1] == "Office" and titles[0].startswith("Letter to")


def test_a_name_that_can_be_read_elsewhere_may_stay_in_the_bookmarks():
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    doc.new_page().insert_text((50, 60), "Signed by John Smith")
    doc.set_toc([[1, "Letter to John Smith", 1]])
    _, answer = fix(doc.tobytes())
    assert answer["ok"]
    assert pymupdf.open("pdf", answer["data"]).get_toc()[0][1] == "Letter to John Smith"


def test_older_versions_in_the_file_are_dropped(tmp_path):
    path = tmp_path / "a.pdf"
    path.write_bytes(raw("BT /helv 12 Tf 50 240 Td (Mary Jones) Tj ET"))
    doc = pymupdf.open(path)
    doc[0].draw_rect(pymupdf.Rect(45, 45, 200, 66), color=None, fill=(0, 0, 0))
    doc.saveIncr()
    doc.close()
    data = path.read_bytes()
    assert data.count(b"%%EOF") == 2
    check(data)


def test_a_drawing_nobody_uses_does_not_keep_the_name():
    """Left in the list of resources, so a normal clean up does not drop it."""

    def add(doc, page):
        form = doc.get_new_xref()
        font = doc.get_page_fonts(0)[0][0]
        doc.update_object(
            form,
            "<</Type/XObject/Subtype/Form/BBox[0 0 400 300]"
            f"/Resources<</Font<</F {font} 0 R>>>>>>",
        )
        doc.update_stream(form, b"BT /F 12 Tf 9 9 Td [(Ma)3(ry Jo)3(nes)] TJ ET")
        kind, value = doc.xref_get_key(page.xref, "Resources")
        owner = int(value.split()[0]) if kind == "xref" else page.xref
        key = "XObject" if kind == "xref" else "Resources/XObject"
        doc.xref_set_key(owner, key, f"<</Old {form} 0 R>>")

    check(raw(f"BT /helv 12 Tf 50 240 Td (Mary Jones) Tj ET{bar(240)}", add))


# ------------------------------------------------------------- pictures and marks


def photo(width=100, height=60):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height))
    for x in range(width):
        for y in range(height):
            pix.set_pixel(x, y, (x * 73 % 256, y * 51 % 256, 150))
    return pix


def picture_page(cover, later=None):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_image(
        pymupdf.Rect(40, 30, 240, 150), pixmap=photo(), keep_proportion=False
    )
    page.insert_text((50, 60), "Mary Jones", fontsize=12, render_mode=3)
    cover(page)
    if later:
        later(doc, page)
    return doc.tobytes()


SPOT = pymupdf.Rect(45, 46, 130, 66)


@pytest.mark.parametrize(
    "cover",
    [
        pytest.param(lambda p: p.add_redact_annot(SPOT), id="mark"),
        pytest.param(lambda p: p.draw_rect(SPOT, color=None, fill=(0, 0, 0)), id="box"),
    ],
)
def test_a_scan_under_the_box_does_not_keep_a_picture_of_the_name(cover):
    data = picture_page(cover)
    before, answer = fix(data)
    assert answer["ok"], answer
    doc = pymupdf.open("pdf", answer["data"])
    (info,) = doc[0].get_image_info(xrefs=True)
    left = pymupdf.Pixmap(doc, info["xref"])
    old = photo()
    assert (left.width, left.height) == (old.width, old.height)
    inside = {left.pixel(x, y) for x in range(4, 43) for y in range(9, 17)}
    assert len(inside) == 1, "the picture still shows what the box hides"
    kept = [(x, y) for x in range(50, 100, 7) for y in range(0, 60, 5)]
    assert all(
        max(abs(a - b) for a, b in zip(left.pixel(*p), old.pixel(*p), strict=True)) < 12
        for p in kept
    )
    allowed = [box for f in before["findings"] for box in f["cover"]]
    assert difference(data, answer["data"], allowed) == 0


def test_a_picture_used_on_another_page_is_not_changed_there():
    def again(doc, page):
        xref = page.get_images()[0][0]
        doc.new_page(width=400, height=300).insert_image(
            pymupdf.Rect(40, 30, 240, 150), xref=xref, keep_proportion=False
        )

    data = picture_page(lambda p: p.add_redact_annot(SPOT), again)
    _, answer = fix(data)
    assert answer["ok"]
    a, b = (pymupdf.open("pdf", d)[1].get_pixmap() for d in (data, answer["data"]))
    assert a.samples == b.samples


def test_a_picture_that_covers_text_stays_as_it_is():
    data = fx.photo_over_text()
    fixed = check(data, include=["p1-1"])
    assert difference(data, fixed) == 0


def test_marks_of_other_people_stay_marks():
    """One mark lies over a name. The other lies over a picture, and is still a mark
    afterwards: neither carried out without a word nor lost."""

    def marks(doc, page):
        page.add_redact_annot(pymupdf.Rect(150, 100, 200, 140))

    data = picture_page(lambda p: p.add_redact_annot(SPOT), marks)
    _, answer = fix(data)
    assert answer["ok"]
    doc = pymupdf.open("pdf", answer["data"])
    page = doc[0]
    left = list(page.annots())
    assert [a.type[1] for a in left] == ["Redact"]
    assert tuple(left[0].rect) == (150, 100, 200, 140)
    assert "marks_left" in answer["notes"]


def test_a_mark_becomes_a_solid_box():
    fixed = pymupdf.open("pdf", check(fx.redact_annotation()))
    assert list(fixed[0].annots()) == []
    middle = pymupdf.Point(150, 56)
    assert any(middle in d["rect"] and d["fill"] for d in fixed[0].get_drawings())


# ------------------------------------------------------------- what cannot be done


def broken_leak():
    """A leak on a page whose content stops making sense halfway."""
    return raw(f"BT /helv 12 Tf 50 240 Td (Mary Jones) Tj ET{bar(240)} (((( << 1 2 [")


def test_a_page_that_cannot_be_read_is_left_for_a_manual_fix():
    doc = pymupdf.open("pdf", fx.fake_redacted())
    doc.insert_pdf(pymupdf.open("pdf", broken_leak()))
    before, answer = fix(doc.tobytes())
    codes = {f["id"]: f["code"] for f in before["findings"]}
    assert "unreadable" in codes.values(), codes
    leaks = [f["id"] for f in before["findings"] if f["verdict"] == "leak"]
    assert leaks == ["p1-1", "p2-1"]
    assert (answer["removed"], answer["manual"], answer["ok"]) == (
        ["p1-1"],
        ["p2-1"],
        False,
    )
    assert all(answer["checks"].values()), "true for everything in `removed`"
    assert search(answer["data"], fx.SECRET) == []


def test_a_field_shown_in_two_places_is_left_for_a_manual_fix():
    """Its value cannot be emptied here without emptying it there."""

    def add(page):
        field = pymupdf.Widget()
        field.field_name, field.field_value = "name", "Mary Jones"
        field.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        field.rect = pymupdf.Rect(50, 100, 200, 120)
        page.add_widget(field)
        annot = page.add_rect_annot(pymupdf.Rect(45, 95, 205, 125))
        annot.set_colors(stroke=(0, 0, 0), fill=(0, 0, 0))
        annot.update()

    doc = pymupdf.open("pdf", covers.build(annotate=add))
    first = next(iter(doc[0].widgets())).xref
    parent, twin = doc.get_new_xref(), doc.get_new_xref()
    doc.update_object(
        parent, f"<</FT/Tx/T(name)/V(Mary Jones)/Kids[{first} 0 R {twin} 0 R]>>"
    )
    for key in ("FT", "T", "V"):
        doc.xref_set_key(first, key, "null")
    doc.xref_set_key(first, "Parent", f"{parent} 0 R")
    doc.update_object(twin, doc.xref_object(first).replace("180 200 200", "20 200 40"))
    _, answer = fix(doc.tobytes())
    assert (answer["data"], answer["manual"], answer["ok"]) == (None, ["p1-1"], False)


# ---------------------------------------------------- locked, signed, and very full


def test_a_file_that_only_forbids_changes_can_be_fixed():
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    data = doc.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner",
        permissions=pymupdf.PDF_PERM_PRINT,
    )
    _, answer = fix(data)
    assert answer["ok"]
    fixed = pymupdf.open("pdf", answer["data"])
    assert "Smith" not in fixed[0].get_text()
    assert fixed.permissions == pymupdf.open("pdf", data).permissions


def test_a_signature_is_reported_as_no_longer_valid():
    def sign(doc, page):
        value, field = doc.get_new_xref(), doc.get_new_xref()
        doc.update_object(
            value, "<</Type/Sig/Filter/Adobe.PPKLite/ByteRange[0 1 2 3]/Contents<00>>>"
        )
        doc.update_object(
            field,
            f"<</Type/Annot/Subtype/Widget/FT/Sig/T(s)/Rect[0 0 0 0]/V {value} 0 R>>",
        )
        doc.xref_set_key(page.xref, "Annots", f"[{field} 0 R]")
        doc.xref_set_key(
            doc.pdf_catalog(), "AcroForm", f"<</Fields[{field} 0 R]/SigFlags 3>>"
        )

    _, answer = fix(raw(f"BT /helv 12 Tf 50 240 Td (Mary Jones) Tj ET{bar(240)}", sign))
    assert answer["ok"]
    assert answer["notes"] == ["signature"]
    assert fix(fx.fake_redacted())[1]["notes"] == []


def test_the_cost_grows_with_the_page_and_not_faster():
    def cost(count):
        session = Session(covers.dense(count), **LIMITS)
        session.scan_page(1)
        started = time.process_time()
        answer = session.fix([])
        assert answer["ok"] and len(answer["removed"]) == count
        return time.process_time() - started

    assert_growth(cost, 250, 500, 3, 0.5)


def test_the_same_name_in_a_spot_nobody_ticked_is_left_alone():
    """Half covered on page 2, so it stays there and is still reported."""
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    half = f"0 g {covers.LEFT} 240 {covers.WIDE} 4 re f"
    doc.insert_pdf(pymupdf.open("pdf", covers.build(half)))
    before, answer = fix(doc.tobytes())
    assert [f["code"] for f in before["findings"]] == ["covered", "partly_covered"]
    assert (answer["ok"], answer["removed"]) == (True, ["p1-1"])
    assert text(answer["data"], 1) == covers.LINE
    assert [f["code"] for f in scan(answer["data"])["findings"]] == ["partly_covered"]


def test_text_on_a_hidden_layer_goes_when_asked_and_only_then():
    data = covers.layered()
    _, answer = fix(data)
    assert answer["data"] is None
    fixed = check(data, include=["p1-1"])
    assert scan(fixed)["verdict"] == "clean"
    assert text(fixed) == "Dear reader"
    assert difference(data, fixed) == 0


def test_a_hidden_layer_does_not_get_in_the_way_of_a_leak():
    """The layer has other words at the very place where the name is covered."""
    doc = pymupdf.open("pdf", covers.layered())
    doc[0].insert_text((50, 90), "John Smith", fontsize=12)
    doc[0].draw_rect(pymupdf.Rect(45, 78, 200, 95), color=None, fill=(0, 0, 0))
    before, answer = fix(doc.tobytes())
    assert [f["code"] for f in before["findings"]] == ["covered", "hidden_layer"]
    assert (answer["ok"], answer["removed"]) == (True, ["p1-1"])
    assert [f["text"] for f in scan(answer["data"])["findings"]] == [
        "Mary Jones Carl Young"
    ]


# --------------------------------------------------------------- more odd cases


def test_a_link_under_the_box_does_not_give_the_address_away():
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    place = pymupdf.Rect(covers.LEFT, 50, covers.RIGHT, 64)
    for area, address in (
        (place, "mailto:j.smith@example.com"),
        (place + (0, 100, 0, 100), "https://example.com/help"),
    ):
        doc[0].insert_link({"kind": pymupdf.LINK_URI, "from": area, "uri": address})
    fixed = check(doc.tobytes())
    left = [link["uri"] for link in pymupdf.open("pdf", fixed)[0].get_links()]
    assert left == ["https://example.com/help"]
    assert search(fixed, "j.smith") == []


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_marks_on_turned_and_cropped_pages(rotation):
    doc = pymupdf.open("pdf", covers.build())
    page = doc[0]
    page.set_cropbox(pymupdf.Rect(20, 20, 380, 280))
    page.add_redact_annot(
        pymupdf.Rect(covers.LEFT - 20, 28, covers.RIGHT - 20, 44), fill=(0, 0, 0)
    )
    page.set_rotation(rotation)
    data = doc.tobytes()
    fixed = check(data)
    assert text(fixed) == "Dear , hello office"
    cover = scan(data)["findings"][0]["cover"][0]
    picture = pymupdf.open("pdf", fixed)[0].get_pixmap(dpi=144, alpha=False)
    x = (cover[0] + cover[2]) / 2 * picture.width
    y = (cover[1] + cover[3]) / 2 * picture.height
    assert picture.pixel(int(x), int(y)) == (0, 0, 0)


def test_one_mark_over_three_lines():
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    names = ["Mary Jones", "Carl Young", "Nina Drake"]
    page.insert_text((50, 60), [f"Line {n} here" for n in names], fontsize=12)
    quads = [page.search_for(name, quads=True)[0] for name in names]
    annot = page.add_redact_annot(quads[0], fill=(0, 0, 0))
    height = page.rect.height
    points = [
        value
        for q in quads
        for p in (q.ul, q.ur, q.ll, q.lr)
        for value in (p.x, height - p.y)
    ]
    numbers = " ".join(f"{value:.2f}" for value in points)
    doc.xref_set_key(annot.xref, "QuadPoints", f"[{numbers}]")
    box = pymupdf.Rect(quads[0].rect | quads[2].rect)
    place = f"[{box.x0} {height - box.y1} {box.x1} {height - box.y0}]"
    doc.xref_set_key(annot.xref, "Rect", place)
    fixed = check(doc.tobytes())
    assert text(fixed) == "Line here Line here Line here"


@pytest.mark.parametrize("rotation", [0, 90])
def test_a_form_field_on_a_turned_page(rotation):
    def add(page):
        field = pymupdf.Widget()
        field.field_name, field.field_value = "name", "Mary Jones"
        field.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        field.rect = pymupdf.Rect(50, 100, 200, 120)
        page.add_widget(field)
        annot = page.add_rect_annot(pymupdf.Rect(45, 95, 205, 125))
        annot.set_colors(stroke=(0, 0, 0), fill=(0, 0, 0))
        annot.update()
        page.set_rotation(rotation)

    check(covers.build(annotate=add))


def test_a_page_written_in_several_parts():
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    page = doc[0]
    second = doc.get_new_xref()
    doc.update_object(second, "<<>>")
    doc.update_stream(second, b"BT /helv 12 Tf 14 TL 50 200 Td (One) Tj")
    third = doc.get_new_xref()
    doc.update_object(third, "<<>>")
    doc.update_stream(third, b"(Two) ' (Three) ' ET")
    first = page.get_contents()[0]
    doc.xref_set_key(page.xref, "Contents", f"[{first} 0 R {second} 0 R {third} 0 R]")
    assert text(check(doc.tobytes())).endswith("One Two Three")


def test_the_data_behind_a_form_and_scripts_do_not_keep_the_name():
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    data, script = doc.get_new_xref(), doc.get_new_xref()
    doc.update_object(data, "<<>>")
    doc.update_stream(data, b"<xfa:data><name>John Smith</name></xfa:data>")
    doc.update_object(script, "<</S/JavaScript/JS(var who = 'John Smith')>>")
    root = doc.pdf_catalog()
    doc.xref_set_key(root, "AcroForm", f"<</Fields[]/XFA {data} 0 R>>")
    doc.xref_set_key(root, "OpenAction", f"{script} 0 R")
    check(doc.tobytes())


def test_a_page_full_of_drawings_that_share_one_form():
    """The same stamp is painted four times and covered once."""
    source = pymupdf.open("pdf", raw("BT /helv 12 Tf 5 285 Td (Mary Jones) Tj ET"))
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    for row in range(4):
        area = pymupdf.Rect(50, 50 + row * 40, 250, 200 + row * 40)
        page.show_pdf_page(area, source, 0)
    seen = page.search_for("Mary Jones")
    page.draw_rect(seen[1] + (-2, -2, 2, 2), color=None, fill=(0, 0, 0))
    before, answer = fix(doc.tobytes())
    assert [f["code"] for f in before["findings"]] == ["repeated"]
    _, answer = fix(doc.tobytes(), ["p1-1"])
    assert answer["ok"]
    assert text(answer["data"]).count("Mary Jones") == 3
    assert difference(doc.tobytes(), answer["data"]) == 0


def boxed_html(html, word):
    """A page set by a real layout engine, with a box over one word."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_htmlbox((30, 30, 370, 270), html)
    place = page.get_text("words")[word][:4]
    page.draw_rect(pymupdf.Rect(place), color=None, fill=(0, 0, 0))
    return doc.tobytes()


@pytest.mark.parametrize(
    "html, word, left",
    [
        ("<p>Dear Zoe\u0301 Smith</p>", 1, "Dear Smith"),
        (
            "<p>\u0928\u092e \u0930\u093e\u092e \u0915\u0943 \u0906\u091c</p>",
            2,
            "\u0928\u092e \u0930\u093e\u092e \u0906\u091c",
        ),
        ("<p>the office staff</p>", 1, "the staff"),
        (
            "<p dir='rtl'>\u05e9\u05dc\u05d5\u05dd \u05d3\u05d5\u05d3 \u05db\u05d4\u05df</p>",
            1,
            "\u05e9\u05dc\u05d5\u05dd \u05db\u05d4\u05df",
        ),
    ],
    ids=["accent", "hindi", "ligature", "hebrew"],
)
def test_no_accent_or_part_of_a_letter_is_left_behind(html, word, left):
    fixed = check(boxed_html(html, word))
    page = pymupdf.open("pdf", fixed)[0]
    painted = "".join(glyph.text for glyph in painted_glyphs(page))
    assert " ".join(painted.split()) == left


def test_a_description_far_above_the_letters_goes_too():
    """The part and its list of children are objects of their own, as Word writes it."""

    def nested(doc):
        page = doc[0]
        section, listed, part, piece = (doc.get_new_xref() for _ in range(4))
        doc.update_object(section, f"<</S/Sect/K {listed} 0 R/ActualText(Xq7#b)>>")
        doc.update_object(listed, f"[{part} 0 R]")
        doc.update_object(part, f"<</S/P/K[{piece} 0 R]/ActualText(Xq7#b)>>")
        doc.update_object(piece, f"<</Type/MCR/Pg {page.xref} 0 R/MCID 0>>")
        other = doc.get_new_xref()
        doc.update_object(other, "<</S/P/K 7/ActualText(Other)>>")
        doc.xref_set_key(
            doc.pdf_catalog(),
            "StructTreeRoot",
            f"<</K[{section} 0 R {other} 0 R]>>",
        )

    doc = pymupdf.open(
        "pdf",
        raw(
            "/Span <</MCID 0>> BDC BT /helv 12 Tf 50 240 Td (Mary Jones) Tj ET EMC"
            f"{bar(240)}"
        ),
    )
    nested(doc)
    _, answer = fix(doc.tobytes())
    assert answer["ok"], answer
    after = pymupdf.open("pdf", answer["data"])
    left = [
        after.xref_object(x, compressed=True) for x in range(1, after.xref_length())
    ]
    assert not any("Xq7" in described for described in left)
    assert any("(Other)" in described for described in left)


def test_the_cost_grows_with_the_pages_and_not_faster():
    """Every page has a leak and every line has its own structure element."""

    def book(pages, lines=25):
        doc = pymupdf.open()
        kids = []
        root = doc.get_new_xref()
        for number in range(pages):
            page = doc.new_page()
            for line in range(lines):
                page.insert_text((50, 40 + 25 * line), f"Name {number} x {line}")
            page.draw_rect(pymupdf.Rect(48, 28, 140, 45), color=None, fill=(0, 0, 0))
            first = page.get_contents()[0]
            body = b"/P <</MCID 0>> BDC\n" + page.read_contents() + b"\nEMC"
            doc.update_stream(first, body)
            doc.xref_set_key(page.xref, "Contents", f"{first} 0 R")
            for line in range(4 * lines):
                kid = doc.get_new_xref()
                doc.update_object(
                    kid, f"<</S/P/Pg {page.xref} 0 R/K {line}/ActualText(a)>>"
                )
                kids.append(f"{kid} 0 R")
        doc.update_object(root, f"<</K[{' '.join(kids)}]>>")
        doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
        return doc.tobytes()

    def cost(pages):
        session = Session(book(pages), **LIMITS)
        for page in range(1, pages + 1):
            session.scan_page(page)
        started = time.process_time()
        assert len(session.fix([])["removed"]) == pages
        return time.process_time() - started

    assert_growth(cost, 8, 32, 5.5, 0.5)


# ------------------------------------------------- files with something missing


def written_by_hand(objects):
    """A file made of these objects. Other numbers are not in its table."""
    out, places = b"%PDF-1.7\n", {}
    for number, body in objects.items():
        places[number] = len(out)
        out += b"%d 0 obj\n%b\nendobj\n" % (number, body)
    table = b"xref\n0 1\n0000000000 65535 f \n"
    for number in sorted(places):
        table += b"%d 1\n%010d 00000 n \n" % (number, places[number])
    size = max(places) + 1
    end = b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n"
    return out + table + end % (size, len(out))


def leaky(**more):
    """Objects of a page with a covered name. Numbers 6 and 7 are not used."""
    content = f"BT /F 12 Tf 50 240 Td (Mary Jones) Tj ET{bar(240)}".encode()
    return {
        1: b"<</Type/Catalog/Pages 2 0 R%b>>" % more.get("root", b""),
        2: b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        3: b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 300]/Contents 4 0 R"
        b"/Resources<</Font<</F 5 0 R>>>>%b>>" % more.get("page", b""),
        4: b"<</Length %d>>stream\n%b\nendstream" % (len(content), content),
        5: b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
        8: b"<</Note(Mary Jones)>>",
        9: b"<</Kept 8 0 R>>",
    }


def test_numbers_the_file_does_not_use_are_no_problem():
    """TeX files changed by other programs leave numbers out of the table, here 6 and
    7. MuPDF raises an error for those instead of reading them as empty."""
    data = written_by_hand(leaky(root=b"/Extra 9 0 R/Lost 6 0 R"))
    with pytest.raises(Exception, match="cannot find object"):
        pymupdf.open("pdf", data).xref_object(6)
    check(data)


def test_a_structure_that_points_nowhere_is_no_problem():
    data = written_by_hand(
        leaky(root=b"/StructTreeRoot 10 0 R")
        | {
            10: b"<</Type/StructTreeRoot/K[11 0 R 6 0 R]>>",
            11: b"<</S/P/Pg 3 0 R/K 7 0 R/Alt(Something)>>",
        }
    )
    check(data)


def test_an_object_that_cannot_be_read_is_never_passed_over(monkeypatch):
    """The words could be in it, so nobody can say that they are gone."""
    data = written_by_hand(leaky(root=b"/Extra 9 0 R"))
    whole = pymupdf.Document.xref_object

    def broken(doc, xref, *args, **kwargs):
        if xref == 9:
            raise RuntimeError("code=7: broken object")
        return whole(doc, xref, *args, **kwargs)

    monkeypatch.setattr(pymupdf.Document, "xref_object", broken)
    _, answer = fix(data)
    assert (answer["ok"], answer["data"], answer["manual"]) == (False, None, ["p1-1"])


@pytest.mark.parametrize(
    "step",
    ["_write", "_unpainted", "_every_glyph", "_same_picture", "detect_page"]
    + ["_hide_elsewhere", "_forget_structure", "_is_signed", "_copies"],
)
def test_no_step_can_fail_without_an_answer(monkeypatch, step):
    def fails(*args, **kwargs):
        raise MemoryError("made up")

    monkeypatch.setattr(fixer, step, fails)
    _, answer = fix(fx.fake_redacted())
    assert (answer["ok"], answer["data"], answer["manual"]) == (False, None, ["p1-1"])
    assert answer["removed"] == []
    assert not any(answer["checks"].values())


def test_a_check_that_fails_names_the_spots(monkeypatch):
    """Never a refusal without a reason or a place."""
    detect = fixer.detect_page

    def sees_more(content):
        return detect(fx_content) if content.page_number == 1 else detect(content)

    leak = pymupdf.open("pdf", covers.build(NAME_BOX))
    fx_content = fixer.extract_page(leak[0], 1)
    monkeypatch.setattr(fixer, "detect_page", sees_more)
    _, answer = fix(fx.fake_redacted())
    assert (answer["ok"], answer["data"], answer["manual"]) == (False, None, ["p1-1"])


def test_a_chosen_page_that_cannot_be_opened_is_named():
    session = Session(fx.fake_redacted(), **LIMITS)
    load = session._doc.load_page
    session._doc.load_page = lambda number: load(99)
    (finding,) = session.scan_page(1)["findings"]
    assert finding["code"] == "unreadable"
    answer = session.fix([finding["id"]])
    assert (answer["ok"], answer["data"], answer["manual"]) == (False, None, ["p1-1"])


# --------------------------------------- hidden letters that the scan leaves out


def narrow():
    """A font with one narrow letter, a bar, like the l in ill."""

    def add(doc, page):
        glyph, font = doc.get_new_xref(), doc.get_new_xref()
        doc.update_object(glyph, "<<>>")
        doc.update_stream(glyph, b"250 0 0 0 200 700 d1 0 0 200 700 re f")
        doc.update_object(
            font,
            "<</Type/Font/Subtype/Type3/FontBBox[0 0 250 700]/FontMatrix[.001 0 0 .001 0 0]"
            f"/FirstChar 65/LastChar 65/Widths[250]/CharProcs<</A {glyph} 0 R>>"
            "/Encoding<</Type/Encoding/Differences[65 /A]>>/Resources<<>>>>",
        )
        owner = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
        doc.xref_set_key(owner, "Font/T3", f"{font} 0 R")

    return add


def test_a_covered_letter_beside_the_same_readable_one_goes_too():
    """The scan takes it for a harmless copy, painted again a little further on."""
    data = raw(
        "BT /T3 20 Tf 50 240 Td (AAAAAAAA) Tj ET 0 0 1 rg 59.8 235 20.2 25 re f",
        narrow(),
    )
    before, answer = fix(data)
    assert before["findings"][0]["words"] == 1
    assert answer["ok"], answer
    codes = shown_bytes(pymupdf.open("pdf", answer["data"])[0].read_contents())
    assert codes == b"AAAA"


def test_a_real_file_without_letter_names_keeps_nothing_under_the_box(monkeypatch):
    """Such a file gets no answer, see `test_words_nobody_can_name...`. Without that
    rule, taking the letters out has to work all the same."""
    monkeypatch.setattr(fixer, "is_nameless", lambda text: False)
    doc = pymupdf.open("pdf", (REAL / "chrome-part.pdf").read_bytes())
    for xref in range(1, doc.xref_length()):
        if doc.xref_get_key(xref, "ToUnicode")[0] != "null":
            doc.xref_set_key(xref, "ToUnicode", "null")
    data = doc.tobytes()
    before, answer = fix(data)
    assert answer["ok"], answer
    after = pymupdf.open("pdf", answer["data"])[0]
    covers_ = [pymupdf.Rect(d["rect"]) for d in after.get_drawings() if d["fill"]]
    left = [
        c["origin"]
        for block in after.get_text("rawdict")["blocks"]
        for line in block.get("lines", ())
        for span in line["spans"]
        for c in span["chars"]
        if not c["c"].isspace()
        and any(
            box.x0 < (c["bbox"][0] + c["bbox"][2]) / 2 < box.x1
            and box.y0 < c["origin"][1] - 0.25 * span["size"] < box.y1
            for box in covers_
        )
    ]
    assert before["verdict"] == "leak"
    assert left == []


def test_a_glyph_the_file_calls_nothing_goes_with_its_word():
    """Cairo and LibreOffice say with an empty text that a glyph belongs to the one
    before. The scan skips it, and it stayed under the box."""
    data = raw(
        "BT /helv 12 Tf 50 240 Td (Mary ) Tj /Span <</ActualText <feff>>> BDC (Q) Tj "
        f"EMC ( Jones) Tj ET{bar(240)} "
        "BT /helv 12 Tf 50 200 Td (Dear ) Tj /Span <</ActualText <feff>>> BDC (Z) Tj "
        "EMC ( Ann) Tj ET"
    )
    _, answer = fix(data)
    assert answer["ok"], answer
    content = pymupdf.open("pdf", answer["data"])[0].read_contents()
    assert shown_bytes(content).replace(b"\xfe\xff", b"") == b"Dear Z Ann"


# --------------------------------------------- descriptions, previews, old copies


def test_every_kind_of_description_goes_with_the_letters():
    said = " ".join(f"/{key} (Mary, sales)" for key in ("ActualText", "Alt", "E"))
    data = tagged(
        f"/Span <</MCID 0 {said}>> BDC BT /helv 12 Tf 50 240 Td (Mary Jones) Tj ET EMC "
        f"/P <</MCID 1 /Alt (Greeting)>> BDC BT /helv 12 Tf 50 200 Td (Hello) Tj ET EMC"
        f"{bar(240)}",
        "/S/P/K[ELEMENT1 ELEMENT2]/T(Chapter)",
        f"/S/Span/Pg PAGE/K 0 /T(Mary, sales) {said}",
        "/S/P/Pg PAGE/K 1/Alt(Greeting)/T(Second)",
    )
    fixed = check(data)
    assert search(fixed, "Mary", "sales") == []
    for kept in ("Greeting", "Chapter", "Second"):
        assert search(fixed, kept), kept


def test_a_description_goes_when_only_part_of_its_letters_do():
    data = raw(
        "/Span <</Alt (Dear Mary J)>> BDC BT /helv 12 Tf 50 240 Td (Dear Mary Jones) "
        "Tj ET EMC 0 g 78 236 100 14 re f"
    )
    assert search(check(data), "Mary") == []


def test_a_description_kept_with_the_resources_goes_too():
    def add(doc, page):
        owner = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
        far = doc.get_new_xref()
        doc.update_object(far, "<</Alt(Mary, sales)/MCID 4>>")
        said = f"/A <</ActualText(Mary, sales)>>/B {far} 0 R/C <</Alt(Greeting)>>"
        doc.xref_set_key(owner, "Properties", f"<<{said}>>")

    data = raw(
        "BT /helv 12 Tf 50 240 Td /Span /A BDC (Dear Mary) Tj EMC /Span /B BDC "
        "( Jones and) Tj EMC ET 0 g 78 236 65 14 re f "
        "BT /helv 12 Tf 50 200 Td /Span /C BDC (Hello) Tj EMC ET",
        add,
    )
    fixed = check(data)
    assert search(fixed, "sales") == []
    assert search(fixed, "Greeting")


def test_a_description_somewhere_else_does_not_say_the_name():
    """The letters of this one stay, so only the name is taken out of it."""
    data = raw(
        f"BT /helv 12 Tf 50 240 Td (Mary Jones) Tj ET{bar(240)} "
        "/Figure <</Alt (Signed by Mary Jones \\(sales\\))/MCID 3>> BDC 9 9 20 20 re f "
        "EMC /Note <</Contents (mary jones)>> DP"
    )
    fixed = check(data)
    assert search(fixed, "Mary", "mary") == []
    content = pymupdf.open("pdf", fixed)[0].read_contents().lower()
    assert "igned by".encode("utf-16-be").hex().encode() in content


def test_descriptions_of_words_beside_the_box_stay():
    """Hindi needs them: without its description a glyph reads as a wrong letter."""
    data = raw(
        "BT /helv 12 Tf 50 240 Td /Span <</ActualText <feff0915>>> BDC (Q) Tj EMC "
        "/Span <</ActualText (Mary)>> BDC (Mary) Tj EMC ET 0 g 60 236 60 14 re f "
        "BT /helv 12 Tf 50 200 Td /Span <</ActualText <feff0924 093f>/X 1.50>> BDC "
        "(Z) Tj EMC ET"
    )
    before, answer = fix(data)
    assert answer["ok"], (before, answer)
    assert text(answer["data"]).split() == ["\u0915", "\u0924\u093f"]


def test_the_description_of_a_link_under_the_box_goes():
    def add(doc, page):
        page.insert_link(
            {
                "kind": pymupdf.LINK_URI,
                "from": pymupdf.Rect(50, 50, 120, 62),
                "uri": "mailto:mj@example.org",
            }
        )
        link = doc.xref_get_key(page.xref, "Annots")[1].strip("[]").split()[0]
        doc.xref_set_key(
            doc.pdf_catalog(),
            "StructTreeRoot",
            f"<</K<</S/Link/K<</Type/OBJR/Obj {link} 0 R>>>>>>",
        )
        element = doc.get_new_xref()
        doc.update_object(
            element, f"<</S/Link/K[<</Type/OBJR/Obj {link} 0 R>>]/Alt(Mail to MJ)>>"
        )
        doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"<</K {element} 0 R>>")

    data = raw(f"BT /helv 12 Tf 50 240 Td (Mary Jones) Tj ET{bar(240)}", add)
    assert search(check(data), "Mail to", "mj@") == []


def test_old_pictures_and_private_copies_of_the_page_go():
    data = written_by_hand(
        leaky(
            root=b"/Metadata 11 0 R/PieceInfo<</Draw<</Private 10 0 R>>>>",
            page=b"/Thumb 10 0 R/PieceInfo<</Draw<</Private 10 0 R>>>>",
        )
        | {
            10: b"<</Subtype/Image/Width 2/Height 2/BitsPerComponent 8/ColorSpace"
            b"/DeviceGray/Length 4>>stream\nWXYZ\nendstream",
            11: b"<</Type/Metadata/Subtype/XML/Length 103>>stream\n<x><xmp:Thumbnails>"
            b"<a><xmpGImg:image>OLDPAGE</xmpGImg:image></a></xmp:Thumbnails><t>Kept"
            b"</t><xmp:Thumbnails/></x>\nendstream",
        }
    )
    fixed = check(data)
    assert search(fixed, "WXYZ", "OLDPAGE", "/Thumb ", "PieceInfo") == []
    assert search(fixed, "Kept")


def test_a_stream_in_an_old_encoding_is_read_too():
    def add(doc, page):
        script = doc.get_new_xref()
        doc.update_object(script, "<<>>")
        doc.update_stream(script, "var café = 'Mary Jones';".encode("latin-1"))
        doc.xref_set_key(
            doc.pdf_catalog(), "OpenAction", f"<</S/JavaScript/JS {script} 0 R>>"
        )

    check(raw(f"BT /helv 12 Tf 50 240 Td (Mary Jones) Tj ET{bar(240)}", add))


def test_marks_in_the_content_are_read_in_time():
    """Openings without an end must not make the search start over again and again."""

    def cost(count):
        started = time.process_time()
        for part in (b"<<", b"<</A(", b"<</A(x) ", b"<</A(x)>> BDC ", b"(a << b) Tj "):
            rewrite_properties(part * count, lambda text: None)
        return time.process_time() - started

    assert_growth(cost, 20_000, 80_000, 6, 0.2)


# ------------------------------------------- the same words written in another way


def hidden_name(name):
    """A page with a covered name in any script, and a line that stays."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_htmlbox((30, 30, 370, 60), "<p>Kept line</p>")
    page.insert_htmlbox((30, 100, 370, 140), f"<p>{html.escape(name)}</p>")
    page.draw_rect(pymupdf.Rect(28, 98, 372, 142), color=None, fill=(0, 0, 0))
    return doc


def add_stream(doc, body, entries="<<>>"):
    xref = doc.get_new_xref()
    doc.update_object(xref, entries)
    doc.update_stream(xref, body)
    return xref


def pdf_text(value):
    return f"<{(chr(0xFEFF) + value).encode('utf-16-be').hex()}>"


def pdf_name(value):
    return "".join(
        chr(b) if chr(b).isalnum() and b < 128 else f"#{b:02X}" for b in value.encode()
    )


def written_everywhere(doc, name):
    """The name in every place of a file that has room for words."""
    catalog = doc.pdf_catalog()
    title = f"Case of {name} file"
    doc.set_metadata({"title": title, "keywords": name.replace(" ", "_") + "_v2.docx"})
    markup = html.escape(name).replace("&#x27;", "&apos;")
    coded = "".join(f"&#x{ord(c):X};" for c in name)
    doc.set_xml_metadata(
        f"<x:xmpmeta xmlns:x='adobe:ns:meta/'><t a='{markup}'>Case of {markup} file</t>"
        f"<u>Case of {coded} file</u></x:xmpmeta>"
    )
    doc.set_toc([[1, title, 1]])
    script = f"var kept = 1; var who = {json.dumps(title)};"
    first = add_stream(doc, script.encode())
    second = add_stream(doc, f"app.alert('{title}');".encode())
    doc.xref_set_key(
        catalog,
        "OpenAction",
        f"<</S/JavaScript/JS {first} 0 R/Next<</S/JavaScript/JS {second} 0 R>>>>",
    )
    page = doc[0].xref
    doc.xref_set_key(catalog, "Dests", f"<</{pdf_name(name)}[{page} 0 R/Fit]>>")
    link = doc.get_new_xref()
    doc.update_object(
        link,
        "<</Type/Annot/Subtype/Link/Rect[30 5 90 20]/Border[0 0 0]"
        f"/Dest/{pdf_name(name)}>>",
    )
    note = doc.get_new_xref()
    doc.update_object(
        note,
        "<</Type/Annot/Subtype/Text/F 2/Rect[200 5 210 15]/Contents"
        f"{pdf_text(title)}>>",
    )
    doc.xref_set_key(page, "Annots", f"[{link} 0 R {note} 0 R]")
    root, part = doc.get_new_xref(), doc.get_new_xref()
    doc.update_object(root, f"<</Type/StructTreeRoot/K {part} 0 R>>")
    doc.update_object(part, f"<</S/Figure/P {root} 0 R/Alt{pdf_text(title)}>>")
    doc.xref_set_key(catalog, "StructTreeRoot", f"{root} 0 R")
    field = doc.get_new_xref()
    doc.update_object(field, f"<</FT/Tx/T(Who)/V{pdf_text(title)}>>")
    doc.xref_set_key(catalog, "AcroForm", f"<</Fields[{field} 0 R]>>")
    doc.embfile_add(f"{name}.txt", b"unrelated", filename=f"{name}.txt")


def decoded_once(value):
    """What people and programs read behind the codes. Written apart from the engine."""
    value = html.unescape(value)
    value = re.sub(r"#([0-9A-Fa-f]{2})", lambda m: chr(int(m[1], 16)), value)
    return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m[1], 16)), value)


def bare(value):
    """Letters and digits only, without case and accents."""
    value = unicodedata.normalize("NFKD", value).casefold()
    # \u0640 only makes an Arabic word wider
    return "".join(
        c for c in value if unicodedata.category(c)[0] in "LN" and c != "\u0640"
    )


def every_word_of(data):
    """All strings, names and text streams of a file, with codes read."""
    doc = pymupdf.open("pdf", data)
    out = []
    for xref in range(1, doc.xref_length()):
        described = doc.xref_object(xref, compressed=True, ascii=True)
        for hexed in re.findall(r"<([0-9A-Fa-f]+)>", described):
            raw = bytes.fromhex(hexed + "0" * (len(hexed) % 2))
            out += [raw.decode("latin-1"), raw.decode("utf-16-be", "ignore")]
        plain = decoded_once(described)
        out += [plain, plain.encode("latin-1", "ignore").decode("utf-8", "ignore")]
        if doc.xref_is_stream(xref) and "/FontFile" not in described:
            stream = doc.xref_stream(xref) or b""
            if b"\0" not in stream:
                out.append(decoded_once(stream.decode("utf-8", "ignore")))
    return out


SPELLINGS = {
    "sharp s": ("Anna Weiß", ["Anna Weiß", "ANNA WEISS", "anna weiss"]),
    "accents": ("José Piña", ["José Piña", "Jose\u0301 Pin\u0303a", "Jose Pina"]),
    "apostrophe": ("Pat O’Brien", ["Pat O'Brien", "Pat O’Brien", "PAT O‘BRIEN"]),
    "hyphen": ("Lea Kern\u2010Wolf", ["Lea Kern-Wolf", "Lea Kern\u2011Wolf"]),
    "ligature": ("Steffi Fink", ["Ste\ufb03 \ufb01nk", "Steffi Fink"]),
    "gaps": (
        "John Smith",
        ["john_smith", "John\u00a0Smith", "John-Smith", "JohnSmith"],
    ),
    "hindi": ("मीरा कुलकर्णी", ["मीरा कुलकर्णी", "मीरा\u200c कुलकर्णी"]),
    "arabic": ("محمد الخطيب", ["محمد الخطيب", "مُحَمَّد الخطيب", "محمـد الخطيب"]),
    "number": ("555-123-4567", ["555-123-4567", "555 123 4567", "5551234567"]),
}


@pytest.mark.parametrize("case", SPELLINGS)
def test_a_name_goes_however_it_is_written(case):
    name, spellings = SPELLINGS[case]
    for spelling in spellings:
        doc = hidden_name(name)
        written_everywhere(doc, spelling)
        data = doc.tobytes()
        parts = [bare(name)] + [bare(w) for w in name.split() if len(bare(w)) > 2]
        assert sum(bare(name) in bare(t) for t in every_word_of(data)) >= 10
        _, answer = fix(data)
        assert answer["ok"], (spelling, answer["manual"], answer["reason"])
        left = [
            t for t in every_word_of(answer["data"]) if any(p in bare(t) for p in parts)
        ]
        assert left == [], spelling
        fixed = pymupdf.open("pdf", answer["data"])
        title = fixed.metadata["title"]
        assert title.startswith("Case of ") and title.endswith(" file"), title
        assert "Kept line" in text(answer["data"])
        assert fixed[0].get_links()[0]["page"] == 0, "the link still works"


@pytest.mark.parametrize(
    ("title", "stays"),
    [
        ("Smith contract", " contract"),
        ("john_smith_contract.docx", "contract.docx"),
        ("JohnSmithContract", "Contract"),
        ("About J. SMITH, 2024", ", 2024"),
        ("Blacksmith Johnson", "Blacksmith Johnson"),
    ],
)
def test_one_word_of_the_name_goes_too_but_not_inside_other_words(title, stays):
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    doc.set_metadata({"title": title})
    _, answer = fix(doc.tobytes())
    assert answer["ok"]
    now = pymupdf.open("pdf", answer["data"]).metadata["title"]
    assert now.endswith(stays)
    assert (now == title) == (title == stays)


def test_a_word_people_can_still_read_stays():
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    doc.new_page().insert_text((50, 60), "The Smith family")
    doc.set_metadata({"title": "Smith and John"})
    _, answer = fix(doc.tobytes())
    assert answer["ok"]
    title = pymupdf.open("pdf", answer["data"]).metadata["title"]
    assert title.startswith("Smith and ") and "John" not in title


@pytest.mark.parametrize(
    "filters", ["/FooDecode", "/FlateDecode", "[/Crypt/FooDecode]"]
)
def test_a_stream_nobody_can_read_means_no_clean_answer(filters):
    """Another program may be able to read it, and find the name in it."""
    entries = f"/Type/Metadata/Subtype/XML/Filter{filters}/Length 12".encode()
    data = written_by_hand(
        leaky(root=b"/Metadata 11 0 R")
        | {11: b"<<" + entries + b">>stream\n\x01\x02Mary Jones\nendstream"}
    )
    _, answer = fix(data)
    assert (answer["ok"], answer["data"], answer["manual"]) == (False, None, ["p1-1"])
    assert not answer["checks"]["text_gone"]
    assert "cannot be read" in answer["reason"]
    assert answer["reason_code"] == "unreadable_object"


# ------------------------------------------------ copies of the words nobody can see


def out_of_sight(how):
    """The name once more on page 2, where a reader cannot see it."""
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    page = doc.new_page(width=400, height=300)
    page.insert_text((50, 260), "Second page", fontsize=12)
    where, more = (50, 60), {}
    if how == "cropped":
        page.set_cropbox(pymupdf.Rect(0, 100, 400, 300))
    elif how == "beside":
        where = (500, 60)
    elif how == "tiny":
        more = {"fontsize": 0.5}
    elif how == "invisible":
        more = {"render_mode": 3}
    elif how == "white":
        more = {"color": (1, 1, 1)}
    at = pymupdf.Point(*where)
    if how == "cropped":
        at = pymupdf.Point(50, -40)
    page.insert_text(at, "John Smith", **more)
    if how == "under a photo":
        pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 4, 4), False)
        pix.set_rect(pix.irect, (90,))
        page.insert_image(pymupdf.Rect(40, 40, 200, 70), pixmap=pix)
    doc.set_metadata({"title": "Case of John Smith"})
    return doc.tobytes()


@pytest.mark.parametrize(
    "how", ["cropped", "beside", "tiny", "invisible", "white", "under a photo"]
)
def test_a_copy_nobody_can_see_is_no_reason_to_keep_the_name(how):
    data = out_of_sight(how)
    assert any(c[1] == "J" for c in letters(data) if c[0] == 1)
    before, answer = fix(data)
    named = {f["id"] for f in before["findings"]}
    if not answer["ok"]:
        assert set(answer["manual"]) <= named and answer["manual"]
        assert not answer["checks"]["text_gone"]
        return
    left = "".join(c[1] for c in letters(answer["data"]) if c[0] == 1)
    elsewhere = [f for f in before["findings"] if f["page"] == 2]
    assert "JohnSmith" not in left or elsewhere, "gone, or shown to the reader"
    assert "Secondpage" in left
    title = pymupdf.open("pdf", answer["data"]).metadata["title"]
    assert "John" not in title and "Smith" not in title


def test_a_small_but_readable_copy_counts():
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    doc.new_page().insert_text((50, 60), "John Smith", fontsize=6)
    doc.set_metadata({"title": "Case of John Smith"})
    _, answer = fix(doc.tobytes())
    assert answer["ok"]
    fixed = pymupdf.open("pdf", answer["data"])
    assert fixed.metadata["title"] == "Case of John Smith"


@pytest.mark.parametrize("kind", ["template", "pattern"])
def test_words_in_glyph_codes_on_no_page_go_too(kind):
    """Kept as a template or as a pattern, both painted by nobody."""
    codes = "<" + "".join(f"{ord(c) - 29:04x}" for c in "Mary Jones") + ">"
    unicode_map = (
        b"/CIDInit/ProcSet findresource begin 12 dict begin begincmap /CMapName/A def "
        b"1 begincodespacerange<0000><ffff>endcodespacerange 1 beginbfrange"
        b"<0003><0060><0020>endbfrange endcmap end end"
    )
    content = f"BT /G 12 Tf 9 9 Td {codes} Tj ET".encode()
    font = b"<</Font<</G 12 0 R>>>>"
    where = (
        b"<</Type/Template/MediaBox[0 0 400 300]/Resources"
        + font
        + b"/Contents 11 0 R>>"
        if kind == "template"
        else b"<</Kept 11 0 R>>"
    )
    entries = (
        b""
        if kind == "template"
        else b"/PatternType 1/PaintType 1/TilingType 1/BBox[0 0 400 300]/XStep 400"
        b"/YStep 300/Resources" + font
    )
    root = b"/Names<</Templates<</Names[(One) 10 0 R]>>>>"
    data = written_by_hand(
        leaky(root=root if kind == "template" else b"/Kept 10 0 R")
        | {
            10: where,
            11: b"<<%b/Length %d>>stream\n%b\nendstream"
            % (entries, len(content), content),
            12: b"<</Type/Font/Subtype/Type0/BaseFont/A/Encoding/Identity-H"
            b"/DescendantFonts[13 0 R]/ToUnicode 14 0 R>>",
            13: b"<</Type/Font/Subtype/CIDFontType2/BaseFont/A/CIDSystemInfo<<"
            b"/Registry(Adobe)/Ordering(Identity)/Supplement 0>>/DW 500/FontDescriptor 15 0 R>>",
            14: b"<</Length %d>>stream\n%b\nendstream"
            % (len(unicode_map), unicode_map),
            15: b"<</Type/FontDescriptor/FontName/A/Flags 32/FontBBox[0 0 1000 1000]"
            b"/ItalicAngle 0/Ascent 800/Descent -200/CapHeight 700/StemV 80>>",
        }
    )
    assert codes.encode() in data
    fixed = check(data)
    assert search(fixed, codes=[bytes.fromhex(codes[1:-1])]) == []


# --------------------------------------------- the same words in raw bytes and in codes


def literal(value):
    """Bytes as a PDF string, with everything unusual as octal numbers."""
    return (
        "("
        + "".join(
            chr(b) if 32 <= b < 127 and b not in b"()\\" else f"\\{b:03o}"
            for b in value
        )
        + ")"
    )


def held_by(doc, string, stream):
    """The string in every place of a file that holds one, and a stream."""
    new = doc.get_new_xref
    catalog, page = doc.pdf_catalog(), doc[0].xref
    info, outline, item, root, part, field, layer, spec = (new() for _ in range(8))
    note, link, action, jump, file = (new() for _ in range(5))
    doc.update_object(info, f"<</Title{string}/Keywords{string}>>")
    doc.xref_set_key(-1, "Info", f"{info} 0 R")
    doc.update_object(outline, f"<</First {item} 0 R/Last {item} 0 R/Count 1>>")
    doc.update_object(item, f"<</Title{string}/Parent {outline} 0 R/Dest{string}>>")
    doc.update_object(root, f"<</Type/StructTreeRoot/K {part} 0 R>>")
    doc.update_object(part, f"<</S/Figure/P {root} 0 R/Alt{string}/E{string}>>")
    doc.update_object(field, f"<</FT/Tx/T{string}/TU{string}/V{string}/DV{string}>>")
    doc.update_object(layer, f"<</Type/OCG/Name{string}>>")
    doc.update_object(file, "<<>>")
    doc.update_stream(file, b"unrelated")
    doc.update_object(
        spec,
        f"<</Type/Filespec/F{string}/UF{string}/Desc{string}/EF<</F {file} 0 R>>>>",
    )
    rect = "/Type/Annot/Border[0 0 0]/Rect"
    doc.update_object(
        note,
        f"<<{rect}[200 5 210 15]/Subtype/Text/F 2/T{string}/Contents{string}/RC{string}>>",
    )
    doc.update_object(
        link, f"<<{rect}[30 5 90 20]/Subtype/Link/A<</S/URI/URI{string}>>/Alt{string}>>"
    )
    doc.update_object(
        action, f"<<{rect}[30 25 90 28]/Subtype/Link/A<</S/Launch/F{string}>>>>"
    )
    doc.update_object(
        jump, f"<<{rect}[95 5 99 20]/Subtype/Link/A<</S/GoTo/D{string}>>>>"
    )
    doc.xref_set_key(page, "Annots", f"[{note} 0 R {link} 0 R {action} 0 R {jump} 0 R]")
    script = add_stream(doc, stream)
    for key, value in {
        "Outlines": f"{outline} 0 R",
        "StructTreeRoot": f"{root} 0 R",
        "AcroForm": f"<</Fields[{field} 0 R]>>",
        "OCProperties": f"<</OCGs[{layer} 0 R]/D<</Name{string}>>>>",
        "PageLabels": f"<</Nums[0<</P{string}>>]>>",
        "OpenAction": f"<</S/JavaScript/JS {script} 0 R/Next<</S/JavaScript/JS{string}>>>>",
        "Names": f"<</Dests<</Names[{string}[{page} 0 R/Fit]]>>"
        f"/EmbeddedFiles<</Names[{string}{spec} 0 R]>>>>",
    }.items():
        doc.xref_set_key(catalog, key, value)


def punycode_host(name):
    label = bare_label(name).encode("idna").decode()
    return f"https://{label}.example.org/x"


def bare_label(name):
    return "".join(name.split()).lower()


ACCENTED = ["José Piña", "Łukasz Żak", "Анна Котова", "मीरा कुलकर्णी", "田中 太郎"]
WRITTEN = {
    "utf-8": str.encode,
    "utf-8 in an address": lambda n: f"https://a.org/File%20{n}".encode(),
    "utf-8 beside latin-1": lambda n: b"caf\xe9 " + n.encode(),
    "utf-16 without a mark": lambda n: n.encode("utf-16-be"),
    "utf-16 little end first": lambda n: n.encode("utf-16-le"),
    "percent": lambda n: f"https://a.org/?q={quote(n)}&p=1".encode(),
    "percent twice": lambda n: quote(quote(n)).encode(),
    "form": lambda n: f"https://a.org/?q={quote_plus(n)}&p=1".encode(),
    "old script": lambda n: "".join(
        c if c.isascii() else f"%u{ord(c):04X}" for c in n
    ).encode(),
    "bytes in a script": lambda n: "".join(f"\\x{b:02x}" for b in n.encode()).encode(),
    "rich text": lambda n: (
        "<body><p>" + "".join(f"&#{ord(c)};" for c in n) + "</p></body>"
    ).encode(),
    "rich text twice": lambda n: "".join(f"&amp;#x{ord(c):x};" for c in n).encode(),
    "host": lambda n: punycode_host(n).encode(),
    "data address": lambda n: (
        b"data:text/plain;base64," + base64.b64encode(f"About {n} here".encode())
    ),
    "mail": lambda n: "".join(
        c if c.isascii() else "".join(f"={b:02X}" for b in c.encode()) for c in n
    ).encode(),
}
OLD = [
    ("José Piña", "cp1252"),
    ("Łukasz Żak", "cp1250"),
    ("Łukasz Żak", "iso8859-2"),
    ("Анна Котова", "cp1251"),
    ("Анна Котова", "koi8-r"),
    ("田中 太郎", "shift_jis"),
    ("田中 太郎", "euc_jp"),
    ("张伟 王小明", "gbk"),
    ("陳大文 王小明", "big5"),
    ("김철수 이영희", "euc_kr"),
    ("Γιάννης Παππάς", "cp1253"),
    ("İpek Çağlar", "cp1254"),
    ("דוד כהן", "cp1255"),
    ("محمد الخطيب", "cp1256"),
]


def goes_everywhere(name, value, *parts):
    """`parts` are single words in the same way of writing."""
    doc = hidden_name(name)
    held_by(doc, literal(value), value)
    data = doc.tobytes()
    assert count_of(data, value) >= 20
    before, answer = fix(data)
    assert before["verdict"] == "leak"
    assert answer["ok"], (answer["manual"], answer["reason"])
    for left in (value, *parts):
        assert count_of(answer["data"], left) == 0, left
    after = pymupdf.open("pdf", answer["data"])
    assert after[0].get_text().strip() == "Kept line"
    return answer["data"]


def count_of(data, value):
    """How many strings and streams hold these bytes, found without the engine."""
    doc = pymupdf.open("pdf", data)
    count = 0
    for xref in range(1, doc.xref_length()):
        described = doc.xref_object(xref, compressed=True, ascii=True)
        count += (
            value in (doc.xref_stream(xref) or b"") if doc.xref_is_stream(xref) else 0
        )
        for hexed, plain in re.findall(
            r"<([0-9A-Fa-f]+)>|\(((?:\\.|[^\\()])*)\)", described, re.DOTALL
        ):
            raw_ = bytes.fromhex(hexed + "0" * (len(hexed) % 2))
            if not hexed:
                raw_ = re.sub(
                    rb"\\([0-7]{3}|.)",
                    lambda m: bytes([int(m[1], 8)]) if len(m[1]) == 3 else m[1],
                    plain.encode("latin-1"),
                    flags=re.DOTALL,
                )
            count += value in raw_
    return count


@pytest.mark.parametrize("name", ACCENTED)
@pytest.mark.parametrize("way", WRITTEN)
def test_a_name_goes_in_raw_bytes_and_codes(way, name):
    simple = way.startswith("utf-") or way in ("percent", "old script", "mail")
    parts = [name.split()[0]] if simple else []
    code = {
        "utf-16 without a mark": "utf-16-be",
        "utf-16 little end first": "utf-16-le",
    }
    write = WRITTEN[way] if way in ("old script", "mail") else None
    if way == "percent":
        parts = [quote(part).encode() for part in parts]
    else:
        parts = [write(p) if write else p.encode(code.get(way, "utf-8")) for p in parts]
    goes_everywhere(name, WRITTEN[way](name), *parts)


@pytest.mark.parametrize(("name", "code"), OLD, ids=[c for _, c in OLD])
def test_a_name_in_an_old_encoding_goes(name, code):
    goes_everywhere(name, name.encode(code), *(w.encode(code) for w in name.split()))


def test_the_marked_text_of_a_pdf_has_letters_of_its_own():
    goes_everywhere("Łukasz Żak", b"\x95ukasz")


def test_an_address_stays_an_address():
    fixed = goes_everywhere(
        "José Piña", "https://example.org/File%20José%20Piña/José Piña?x=1".encode()
    )
    link = next(x for x in pymupdf.open("pdf", fixed)[0].get_links() if "uri" in x)
    assert link["uri"].startswith("https://example.org/File%20")
    assert link["uri"].endswith("?x=1") and link["uri"].isascii()


def without_names(data):
    doc = pymupdf.open("pdf", data)
    for xref in range(1, doc.xref_length()):
        if doc.xref_get_key(xref, "ToUnicode")[0] != "null":
            doc.xref_set_key(xref, "ToUnicode", "null")
    return doc.tobytes()


def test_words_nobody_can_name_are_no_clean_answer():
    """The name could be in the title, and nobody could tell."""
    data = without_names((REAL / "chrome-part.pdf").read_bytes())
    before, answer = fix(data)
    leaks = [f["id"] for f in before["findings"] if f["verdict"] == "leak"]
    assert leaks
    assert (answer["ok"], answer["data"], answer["manual"]) == (False, None, leaks)
    assert not answer["checks"]["text_gone"]
    assert "font" in answer["reason"]
    assert answer["reason_code"] == "unsearchable_font"


@pytest.mark.parametrize(
    "part",
    [b"\x01\x80\xff\0~", "żółw idzie ".encode("cp1250"), b"&amp;", b"%25", b"xn--a-"]
    + [b"base64,QUFB", b"=C3", b"\\303", b"\\u", b"(<<"],
    ids=repr,
)
def test_reading_a_stream_in_every_way_takes_time_with_its_size(part):
    names = [s for i in range(150) for s in secrets_in(f"Zoltan{i} Żak{i}")]

    def cost(size):
        data = part * (size // len(part))
        started = time.process_time()
        found_in(names, [text for text, _ in stream_readings(data)])
        return time.process_time() - started

    assert_growth(cost, 50_000, 200_000, 6, 0.3)


def test_a_single_sign_without_a_name_is_no_word():
    """Bullets and logos often have none."""
    data = raw(
        f"BT /T3 12 Tf 50 240 Td (A) Tj /helv 12 Tf ( Mary Jones) Tj ET{bar(240)}",
        narrow(),
    )
    check(data)


@pytest.mark.parametrize(
    "pieces",
    [
        ["A", ("\ufffd", 0), "k", "e", "s"],
        ["\u0915\u0943", "\ufffd", ("", 0), ("\u0932", 9), "\u0915\u0943\u0930\u094d"],
    ],
    ids=["accent", "hindi"],
)
def test_pieces_of_a_letter_that_has_a_name_need_none(pieces):
    """pdf-lib paints the ring of an A on its own, and LibreOffice paints a syllable in
    several pieces, out of order. Both files can be fixed."""
    x, glyphs = 50.0, []
    for piece in pieces:
        text, width = piece if isinstance(piece, tuple) else (piece, 6)
        glyphs.append(Glyph(text, (x, 50.0), (x, 40.0, x + width, 52.0), 12.0, ()))
        x += width + (6 if width == 9 else 0)
    said = fixer._spelled(glyphs, set(range(len(glyphs))))
    assert not is_nameless(said)


def test_a_file_number_that_spells_the_name_by_chance_is_drawn_again(monkeypatch):
    """The program makes the number of 16 random bytes for each copy it writes."""
    data = hidden_name("Łukasz Żak").tobytes()
    save, saved = pymupdf.Document.tobytes, []

    def unlucky(doc, *args, **kwargs):
        new = save(doc, *args, **kwargs)
        if not saved:
            number = b"\x01\x02 zak \x03" + bytes(range(128, 136))
            at = new.rindex(b"/ID")
            # Some numbers are written as a string in round brackets
            places = [x for x in fixer.tokens(new[at:]) if x[0] in ("string", "hex")]
            _, start, end = places[1]
            random = b"<" + number.hex().encode() + b">"
            new = new[: at + start] + random + new[at + end :]
        saved.append(new)
        return new

    monkeypatch.setattr(pymupdf.Document, "tobytes", unlucky)
    _, answer = fix(data)
    assert answer["ok"], answer["reason"]
    assert len(saved) >= 2


UNLUCKY = "617B5AC2A7C39406191FC3882236C29C"
"""Read as UTF-8 this is "a{Z", a sign, "\u00d4", controls, "\u00c8". A CI run drew it."""


@pytest.mark.parametrize(
    "first, second",
    [
        (UNLUCKY, "AB9A52DC507045BC9371541936F84292"),
        ("AB9A52DC507045BC9371541936F84292", UNLUCKY),
        (b"file of zoe smith".hex(), b"file of zoe smith".hex()),
    ],
)
@pytest.mark.parametrize("locked", ["", "aes"])
def test_the_old_file_number_does_not_stop_a_good_copy(first, second, locked):
    doc = pymupdf.open("pdf", boxed_html("<p>Dear Zoe\u0301 Smith</p>", 1))
    how = {"encryption": pymupdf.PDF_ENCRYPT_AES_256, "owner_pw": "x"} if locked else {}
    data = doc.tobytes(**how)
    at = data.rindex(b"/ID")
    texts = [
        end for kind, _, end in fixer.tokens(data[at:]) if kind in ("string", "hex")
    ]
    new = data[:at] + f"/ID[<{first}><{second}>".encode() + data[at + texts[1] :]
    assert new != data and len(pymupdf.open("pdf", new)) == 1
    _, answer = fix(new)
    assert answer["ok"], answer["reason"]
    end = answer["data"][-600:].lower()
    assert UNLUCKY.lower().encode() not in end and b"zoe".hex().encode() not in end
    assert pymupdf.open("pdf", answer["data"]).is_encrypted is False


def test_random_values_with_the_name_by_chance_do_not_stop_a_good_copy():
    """A signature is thousands of random bytes, a checksum is sixteen."""
    doc = pymupdf.open("pdf", boxed_html("<p>Dear Zoe\u0301 Smith</p>", 1))
    holder, other = doc.get_new_xref(), doc.get_new_xref()
    number, good = UNLUCKY + "00" * 40, "AB9A52DC507045BC9371541936F84292"
    doc.update_object(
        holder,
        f"<</Contents<{number}>/Params<</CheckSum<{UNLUCKY}>/Kept(Weather)>>"
        f"/Other<{good}>>>",
    )
    doc.update_object(other, f"[/Indexed/DeviceGray 15<{UNLUCKY}>]")
    doc.xref_set_key(doc.pdf_catalog(), "More", f"[{holder} 0 R {other} 0 R]")
    _, answer = fix(doc.tobytes())
    assert answer["ok"], answer["reason"]
    new = pymupdf.open("pdf", answer["data"])
    said = " ".join(new.xref_object(x) for x in range(1, new.xref_length()))
    held = said.upper().replace(" ", "")
    assert "WEATHER" in held and good in held
    assert held.count(UNLUCKY) <= 1, "only the colours keep it"


@pytest.mark.parametrize("name", ["OE", "Perms"])
def test_the_keys_of_an_encrypted_copy_are_no_text(monkeypatch, name):
    """They are random and stand at the end of the new file."""
    doc = pymupdf.open("pdf", raw("BT /helv 12 Tf 50 240 Td (Weather) Tj ET"))
    secrets = secrets_in("Zoe\u0301")
    for number, found in ((UNLUCKY, False), (b"file of zoe smith".hex()[:32], True)):
        end = f"<</Root 1 0 R/Encrypt<</Filter/Standard/{name}<{number}>>>>>".encode()
        monkeypatch.setattr(
            leftovers,
            "_described",
            lambda doc, xref, end=end: end if xref < 0 else b"null",
        )
        assert bool(leftovers.left_in(doc, secrets)) == found
