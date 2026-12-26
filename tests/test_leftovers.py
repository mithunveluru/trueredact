"""Removed words in odd corners of a file. Everything is searched, apart from a few
places that each have a reason and a test here.
"""

import re

import pymupdf
import pytest
import test_covers as covers
from test_fixer import NAME_BOX, REAL, add_stream, bar, fix, hidden_name, raw, text

from trueredact.core import fixer
from trueredact.core.leftovers import left_in
from trueredact.core.words import secrets_in

NAME = "Eva Kowalski"


def start(name=NAME):
    return pymupdf.open("pdf", hidden_name(name).tobytes())


def everything(data):
    """The whole file as one text: objects, trailer and streams, page contents too."""
    doc = pymupdf.open("pdf", data)
    parts = []
    for xref in [*range(1, doc.xref_length()), -1]:
        described = doc.xref_object(xref, compressed=True)
        parts.append(described)
        parts += [
            bytes.fromhex(h if len(h) % 2 == 0 else h + "0").decode(
                "utf-16-be", "ignore"
            )
            for h in re.findall(r"<([0-9A-Fa-f]{4,})>", described)
        ]
        if xref > 0 and doc.xref_is_stream(xref) and "/FontFile" not in described:
            parts.append((doc.xref_stream(xref) or b"").decode("latin-1"))
    return "\n".join(parts)


def gone(doc, *words):
    """Fix the file and see that none of the words is left anywhere."""
    data = doc.tobytes()
    before = everything(data)
    assert all(word in before for word in words)
    _, answer = fix(data)
    assert answer["ok"], (answer["manual"], answer["reason"])
    after = everything(answer["data"])
    assert [word for word in words if word in after] == []
    return pymupdf.open("pdf", answer["data"])


def xmp(inside):
    return (
        "<?xpacket begin='' id='W5M0MpCehiHzreSzNTczkc9d'?><x:xmpmeta "
        "xmlns:x='adobe:ns:meta/'><rdf:RDF xmlns:rdf="
        "'http://www.w3.org/1999/02/22-rdf-syntax-ns#'>"
        f"{inside}</rdf:RDF></x:xmpmeta><?xpacket end='w'?>"
    )


METADATA = {
    "a path": '<rdf:Description rdf:about="" xmlns:stRef="http://ns.adobe.com/xap/1.0/'
    'sType/ResourceRef#" stRef:filePath="file:///C:/Cases/Kowalski/scan.pdf"/>',
    "rdf:about": '<rdf:Description rdf:about="uuid:Kowalski"/>',
    "a tag of its own": '<rdf:Description xmlns:pdfx="http://ns.adobe.com/pdfx/1.3/">'
    "<pdfx:Kowalski>yes</pdfx:Kowalski></rdf:Description>",
    "a namespace": '<rdf:Description xmlns:k="http://kowalski.example.org/Kowalski/">'
    "<k:a>1</k:a></rdf:Description>",
    "a comment": "<!-- for Kowalski -->",
}


@pytest.mark.parametrize("place", METADATA)
def test_metadata_is_searched_everywhere(place):
    doc = start()
    doc.set_xml_metadata(xmp(METADATA[place]))
    fixed = gone(doc, "Kowalski")
    import xml.etree.ElementTree as ET

    assert ET.fromstring(fixed.get_xml_metadata()) is not None, "still valid XML"


@pytest.mark.parametrize(
    "title",
    [
        "(Letter to Smith\\000)",
        "<feff001b0065006e001b" + "Letter to Smith".encode("utf-16-be").hex() + ">",
        "(Letter\\001\\002\\003\\004 to Smith)",
        "(\\001\\002\\003\\004\\005\\006 Letter to Smith)",
    ],
)
def test_a_short_name_beside_control_characters_goes(title):
    doc = pymupdf.open("pdf", covers.build(NAME_BOX))
    info = doc.get_new_xref()
    doc.update_object(info, f"<</Title{title}>>")
    doc.xref_set_key(-1, "Info", f"{info} 0 R")
    _, answer = fix(doc.tobytes())
    assert answer["ok"]
    left = pymupdf.open("pdf", answer["data"]).metadata["title"]
    assert "Letter" in left and "Smith" not in left


@pytest.mark.parametrize(
    ("hidden", "written"),
    [
        ("$48,500", "48500"),
        ("48500", "48,500"),
        ("12/03/1985", "12.03.1985"),
        ("12.03.1985", "12-03-1985"),
        ("12/03/1985", "12031985"),
        ("48,500.00", "48500.00"),
        ("EUR 48.500,00", "48,500.00"),
        ("48,500.00", "48500"),
        ("(555) 123-4567", "555.123.4567"),
        ("+49 171 / 234 56 78", "+491712345678"),
        ("4711-0815", "4711/0815"),
        ("12/03/1985", "https://a.org/?born=12%2F03%2F1985"),
    ],
)
def test_a_number_goes_however_it_is_written(hidden, written):
    doc = start(hidden)
    doc.set_metadata({"title": f"About {written} here"})
    _, answer = fix(doc.tobytes())
    assert answer["ok"], answer
    title = pymupdf.open("pdf", answer["data"]).metadata["title"]
    assert title.startswith("About ") and title.endswith(" here")
    assert not re.search(r"\d{3}", title.replace("born", "")), title


def test_other_numbers_stay():
    doc = start("48,500")
    doc.set_metadata({"title": "Room 148500 and 4,850 and 12/03/1985"})
    _, answer = fix(doc.tobytes())
    title = pymupdf.open("pdf", answer["data"]).metadata["title"]
    assert title == "Room 148500 and 4,850 and 12/03/1985"


# ------------------------------------------------------------------- odd corners


def the_part(doc, entries):
    root, part = doc.get_new_xref(), doc.get_new_xref()
    doc.update_object(
        root,
        f"<</Type/StructTreeRoot/K {part} 0 R/ClassMap<</Kowalski<</O/Layout>>>>>>",
    )
    doc.update_object(part, f"<</S/P/P {root} 0 R{entries}>>")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")


def note(doc, entries):
    xref = doc.get_new_xref()
    doc.update_object(
        xref, f"<</Type/Annot/Subtype/Text/F 2/Rect[200 5 210 15]{entries}>>"
    )
    doc.xref_set_key(doc[0].xref, "Annots", f"[{xref} 0 R]")
    return xref


def radio(doc):
    looks = []
    for color in ("1 0 0", "0 0 1"):
        look = add_stream(
            doc,
            f"{color} rg 0 0 20 20 re f".encode(),
            "<</Type/XObject/Subtype/Form/BBox[0 0 20 20]>>",
        )
        looks.append(look)
    group, button = doc.get_new_xref(), doc.get_new_xref()
    doc.update_object(
        group, f"<</FT/Btn/Ff 32768/T(who)/V/Kowalski/Kids[{button} 0 R]>>"
    )
    doc.update_object(
        button,
        f"<</Type/Annot/Subtype/Widget/F 4/Rect[300 5 320 25]/Parent {group} 0 R"
        f"/AS/Kowalski/AP<</N<</Kowalski {looks[0]} 0 R/Off {looks[1]} 0 R>>>>>>",
    )
    doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"<</Fields[{group} 0 R]>>")
    doc.xref_set_key(doc[0].xref, "Annots", f"[{button} 0 R]")


def second_page(doc, content, resources="<<>>"):
    """Contents of a page that needs no other change."""
    page = doc.new_page(width=400, height=300)
    doc.xref_set_key(page.xref, "Contents", f"{add_stream(doc, content)} 0 R")
    doc.xref_set_key(page.xref, "Resources", resources)


def named_drawing(doc):
    form = add_stream(
        doc,
        b"0 1 0 rg 50 50 90 90 re f",
        "<</Type/XObject/Subtype/Form/BBox[0 0 400 300]/Name/Kowalski>>",
    )
    second_page(doc, b"q /Kowalski Do Q", f"<</XObject<</Kowalski {form} 0 R>>>>")


def named_font(doc):
    second_page(
        doc,
        b"BT /EvaKowalski 20 Tf 50 50 Td (Hello) Tj ET",
        "<</Font<</EvaKowalski<</Type/Font/Subtype/Type1/BaseFont/Helvetica"
        "/Name/EvaKowalski>>>>>>",
    )


def own_font_name(doc):
    for xref in range(1, doc.xref_length()):
        for key in ("BaseFont", "FontName"):
            if doc.xref_get_key(xref, key)[0] == "name":
                doc.xref_set_key(xref, key, "/AAAAAA+Kowalski-Regular")


def set_info(doc, entries):
    doc.xref_set_key(-1, "Info", f"<<{entries}>>")


CORNERS = {
    "id of a part": lambda d: the_part(d, "/ID(Kowalski)"),
    "class of a part": lambda d: the_part(d, "/C/Kowalski"),
    "type of a part": lambda d: the_part(d, "/S/Kowalski"),
    "owner of an attribute": lambda d: the_part(d, "/A<</O(Kowalski)>>"),
    "date that is none": lambda d: note(d, "/M(seen by Kowalski)"),
    "creation date that is none": lambda d: note(d, "/CreationDate(D:2024 Kowalski)"),
    "language": lambda d: note(d, "/Lang(Kowalski)"),
    "a key nobody knows": lambda d: note(d, "/Kowalski 1"),
    "a radio button": radio,
    "comment in the content": lambda d: second_page(
        d, b"% drawn for Kowalski\n0 1 0 rg 9 9 90 90 re f % Kowalski"
    ),
    "a text nobody paints": lambda d: second_page(
        d, b"0 1 0 rg (Kowalski) pop 9 9 90 90 re f <4b6f77616c736b69> foo"
    ),
    "a mark in the content": lambda d: second_page(
        d, b"/Kowalski BMC 0 1 0 rg 9 9 90 90 re f EMC /P <</Who(Kowalski)>> BDC EMC"
    ),
    "name of a drawing": named_drawing,
    "name of a font": named_font,
    "typeface": own_font_name,
    "info in the trailer": lambda d: set_info(d, "/Title(Kowalski)/Kowalski(yes)"),
    "id of the file": lambda d: d.xref_set_key(-1, "ID", "[(Kowalski)(Kowalski)]"),
    "comment in a function": lambda d: add_stream(
        d,
        b"% Kowalski\n{ dup }",
        "<</FunctionType 4/Domain[0 1]/Range[0 1 0 1]>>",
    ),
    "letter table": lambda d: add_stream(
        d,
        b"%%Title: (Kowalski)\n/CIDInit /ProcSet findresource begin begincmap endcmap",
    ),
    "comment in a letter": lambda d: d.update_object(
        d.get_new_xref(),
        "<</Type/Font/Subtype/Type3/CharProcs<</a "
        + str(add_stream(d, b"% Kowalski\n500 0 d0 0 0 9 9 re f"))
        + " 0 R>>>>",
    ),
    "address in a link": lambda d: note(d, "/A<</S/URI/URI(mailto:kowalski@a.org)>>"),
    "a name in capitals": lambda d: note(d, "/Kow(KOWALSKI)"),
    "an ink name": lambda d: note(d, "/X[/Separation/Kowalski#20Red/DeviceRGB 1 0 R]"),
}


@pytest.mark.parametrize("corner", CORNERS)
def test_every_corner_is_searched(corner):
    doc = start()
    CORNERS[corner](doc)
    # Saved once, so that nothing nobody uses is dropped by us and called removed
    doc.xref_set_key(
        doc.pdf_catalog(),
        "Kept",
        f"[{' '.join(f'{x} 0 R' for x in range(1, doc.xref_length()))}]",
    )
    word = "KOWALSKI" if "capitals" in corner else "owalski"
    data = doc.tobytes()
    assert word in everything(data) or "a text" in corner
    before = [p.get_pixmap().samples for p in pymupdf.open("pdf", data)]
    _, answer = fix(data)
    assert answer["ok"], (answer["manual"], answer["reason"])
    assert word not in everything(answer["data"]).replace("kowalski", "owalski")
    assert "4b6f77616c" not in everything(answer["data"])
    fixed = pymupdf.open("pdf", answer["data"])
    assert fixed[-1].get_pixmap().samples == before[-1]
    assert fixed.page_count == len(before)


def test_a_radio_button_still_shows_its_state():
    doc = start()
    radio(doc)
    fixed = gone(doc, "Kowalski")
    button = next(iter(fixed[0].widgets()))
    state = fixed.xref_get_key(button.xref, "AS")[1]
    assert state != "/Off"
    assert fixed.xref_get_key(button.xref, f"AP/N{state}")[0] == "xref"
    assert button.field_value == state[1:]


def test_a_real_file_with_the_name_in_odd_corners():
    doc = pymupdf.open("pdf", (REAL / "chrome-part.pdf").read_bytes())
    before, _ = fix(doc.tobytes())
    word = max(before["findings"][0]["text"].split(), key=len)
    second_page(doc, f"% {word}\n(x{word}) pop 9 9 20 20 re f".encode())
    second_page(doc, f"/{word} BMC EMC % for {word}".encode())
    doc.set_xml_metadata(xmp(f'<rdf:Description rdf:about="file:///{word}/a"/>'))
    gone(doc, word)


# ------------------------------------------------------------------- what is exempt


def stays(doc, part, count=1):
    data = doc.tobytes()
    assert everything(data).count(part) >= count, part
    _, answer = fix(data)
    assert answer["ok"], (answer["manual"], answer["reason"])
    assert part in everything(answer["data"])
    return pymupdf.open("pdf", answer["data"])


def test_words_of_pdf_itself_stay():
    """A page is not named after Mr Page."""
    fixed = stays(start("Mark Page"), "/Type/Page")
    assert fixed.page_count == 1


def test_words_of_the_metadata_language_stay():
    doc = start("Ann Description")
    doc.set_xml_metadata(xmp('<rdf:Description rdf:about=""/>'))
    stays(doc, "<rdf:Description rdf:about")


def test_dates_of_the_file_stay():
    doc = start("20240312")
    doc.set_metadata({"modDate": "D:20240312101010Z", "title": "on 20240312"})
    fixed = stays(doc, "D:20240312101010Z")
    assert "2024" not in fixed.metadata["title"]


def test_names_of_common_typefaces_stay():
    doc = start("Georgia Bold")
    for xref in range(1, doc.xref_length()):
        for key in ("BaseFont", "FontName"):
            if doc.xref_get_key(xref, key)[0] == "name":
                doc.xref_set_key(xref, key, "/AAAAAA+Georgia-Bold")
    stays(doc, "+Georgia-Bold")


def test_letter_tables_of_fonts_stay():
    doc = start("0041 Adobe")
    table = add_stream(
        doc,
        b"/CIDInit /ProcSet findresource begin begincmap /CIDSystemInfo "
        b"<</Registry (Adobe)/Ordering (UCS)>> def 1 beginbfchar <0041> <0041> "
        b"endbfchar endcmap",
    )
    doc.xref_set_key(doc.pdf_catalog(), "Kept", f"{table} 0 R")
    stays(doc, "<0041> <0041>")
    stays(doc, "/Registry (Adobe)")


def test_names_of_letters_in_a_font_stay():
    doc = start("Alpha Beta")
    second_page(
        doc,
        b"BT /F1 20 Tf 50 50 Td (AB) Tj ET",
        "<</Font<</F1<</Type/Font/Subtype/Type1/BaseFont/Symbol/Encoding"
        "<</Differences[65/Alpha/Beta]>>>>>>>>",
    )
    stays(doc, "/Alpha/Beta")


def test_colours_of_a_palette_stay():
    doc = start("abc xyz")
    kept = doc.get_new_xref()
    doc.update_object(kept, "[/Indexed/DeviceRGB 1(abcdef)]")
    doc.xref_set_key(doc.pdf_catalog(), "Kept", f"{kept} 0 R")
    stays(doc, "(abcdef)")


def test_painted_text_is_read_by_its_font_and_not_here():
    """The codes spell the name, but the font shows other letters."""
    codes = raw(f"BT /helv 12 Tf 50 240 Td (Eva Kowalski) Tj ET{bar(240)}")
    doc = pymupdf.open("pdf", codes)
    page = doc.new_page(width=400, height=300)
    page.insert_text((50, 50), "Kowalski", fontname="symb")
    _, answer = fix(doc.tobytes())
    assert answer["ok"]
    assert len(text(answer["data"], 1)) == len("Kowalski")


def test_a_name_that_only_pdf_may_use_means_no_new_file():
    """The state is called Black, like the person, and so is the ink of printers."""
    doc = start("Conrad Black")
    note(doc, "/AS/Black/X[/DeviceN[/Cyan/Black]/DeviceCMYK 1 0 R]")
    _, answer = fix(doc.tobytes())
    assert answer["data"] is None and answer["manual"]
    assert "cannot be changed" in answer["reason"]


# --------------------------------------------- the check does not trust the removal


@pytest.mark.parametrize("corner", CORNERS)
def test_the_check_finds_what_the_removal_would_leave(corner, monkeypatch):
    """With the removal switched off, the check has to notice every corner."""
    doc = start()
    CORNERS[corner](doc)
    doc.xref_set_key(
        doc.pdf_catalog(),
        "Kept",
        f"[{' '.join(f'{x} 0 R' for x in range(1, doc.xref_length()))}]",
    )
    monkeypatch.setattr(fixer, "_hide_elsewhere", lambda *_, **__: [])
    _, answer = fix(doc.tobytes())
    assert answer["data"] is None and answer["manual"] == ["p1-1"]
    assert "cannot be changed" in answer["reason"]


def test_the_check_has_its_own_code():
    import inspect

    from trueredact.core import leftovers

    source = inspect.getsource(leftovers)
    for taken in ("matches", "found_in", "hide", "rewrite", "tokens", "_readings"):
        assert not re.search(rf"\b{taken}\b\(", source), taken


@pytest.mark.parametrize(
    "way",
    [
        "Kowalski",
        "KOWALSKI",
        "K o w a l s k i",
        "Kow&#97;lski",
        "Kow%61lski",
        "Kow\\u0061lski",
        "Kow\u00adalski",
        "S293YWxza2kgd2FzIGhlcmU=",
        "=?UTF-8?B?S293YWxza2kgd2FzIGhlcmU=?=",
        "Ko\u0301walski",
    ],
)
def test_ways_of_writing_that_the_check_knows(way):
    doc = pymupdf.open()
    doc.new_page()
    doc.set_metadata({"title": f"x {way} y"})
    found = left_in(doc, secrets_in(NAME))
    assert found and found[0][0].letters == "kowalski"


def test_the_check_does_not_see_names_inside_other_words():
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 50), "channel")
    doc.set_metadata({"title": "The channel, annual, Annabel; planner"})
    assert left_in(doc, secrets_in("Ann Lan")) == []


def test_the_check_takes_time_with_the_size_of_the_file():
    import time

    secrets = [s for i in range(100) for s in secrets_in(f"Zoltan{i} Berg{i}")]

    def cost(count):
        doc = pymupdf.open()
        doc.new_page()
        for i in range(count):
            add_stream(doc, b"some words (and more) <</A(b)>> % and so on\n" * 200)
        started = time.process_time()
        assert left_in(doc, secrets) == []
        return time.process_time() - started

    small = min(cost(20) for _ in range(2))
    assert cost(80) < 6 * small + 0.3


def test_a_drawing_that_looks_different_afterwards_is_no_new_file(monkeypatch):
    """Names and texts in a drawing change on pages without a finding too."""
    doc = start()
    page = doc.new_page()
    content = add_stream(doc, b"/Kowalski gs 1 0 0 rg 50 50 99 99 re f")
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    doc.xref_set_key(page.xref, "Resources", "<</ExtGState<</Kowalski<</CA 1>>>>>>")
    data = doc.tobytes()
    assert fix(data)[1]["ok"]
    rewrite = fixer.rewrite_properties

    def careless(data, *rest):
        return rewrite(data, *rest).replace(b"1 0 0 rg", b"0 1 0 rg")

    monkeypatch.setattr(fixer, "rewrite_properties", careless)
    assert not fix(data)[1]["ok"]


def test_lists_without_an_end_take_time_with_their_length():
    import time

    from trueredact.core import leftovers

    def cost(count):
        started = time.process_time()
        for part in (b"/Differences[", b"/CharProcs<<", b"/Indexed[", b"[(a)", b"(("):
            for _ in leftovers._values("here", part * count, False):
                pass
            for _ in leftovers._drawing("here", part * count):
                pass
        return time.process_time() - started

    small = min(cost(5_000) for _ in range(2))
    assert cost(20_000) < 6 * small + 0.3
