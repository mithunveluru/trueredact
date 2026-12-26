"""What a reader can still see of the removed words, and what is left under a box."""

import time

import pymupdf
import pytest
from fixtures.timing import assert_growth
from test_fixer import fix, letters, raw, scan, text, written_by_hand
from test_fixer_pictures import stream
from test_real_producers import REAL

from trueredact.core import fixer, leftovers
from trueredact.core.words import found_in, over_lines, secrets_in

NAME, BANK = "Anna Kowalska", "DE89 3704 0044 0532 0130 00"
NAME_LINE, BANK_LINE = f"Tenant: {NAME}", f"Account: {BANK}"


def contract(pages, title=NAME, later=""):
    """`pages` says for each page whether the name and the number are covered."""
    doc = pymupdf.open()
    for number, covered in enumerate(pages):
        page = doc.new_page(width=400, height=300)
        page.insert_text((40, 60), NAME_LINE)
        page.insert_text((40, 90), BANK_LINE)
        page.insert_text((40, 150), later if number else "The rent is due monthly.")
        for line in (NAME_LINE, BANK_LINE) if covered else ():
            area = page.search_for(line.split(": ")[1])[0]
            page.draw_rect(area, color=0, fill=0)
    doc.set_metadata({"title": f"Lease {title}"})
    return doc.tobytes()


def test_words_that_can_be_read_on_another_page_are_told():
    _, answer = fix(contract([True, False, True]))
    assert answer["ok"]
    told = {entry["text"]: entry["pages"] for entry in answer["elsewhere"]}
    assert told == {NAME: [2], BANK: [2]}
    fixed = pymupdf.open("pdf", answer["data"])
    assert NAME in fixed[1].get_text()
    assert NAME not in fixed[0].get_text() + fixed[2].get_text()


def test_nothing_is_told_when_every_copy_was_covered():
    _, answer = fix(contract([True, True]))
    assert answer["ok"] and answer["elsewhere"] == []


def test_every_page_with_the_words_is_told():
    _, answer = fix(contract([True, False, False, True, False]))
    assert {tuple(e["pages"]) for e in answer["elsewhere"]} == {(2, 3, 5)}


def test_one_word_of_the_name_is_told_as_it_is_shown():
    _, answer = fix(contract([True, True], later="Mrs KOWALSKA pays."))
    assert answer["elsewhere"] == [{"text": "KOWALSKA", "pages": [2]}]


def test_a_page_with_the_whole_name_and_one_with_a_part():
    data = contract([True, False, True], later="Mrs Kowalska pays.")
    told = {e["text"]: e["pages"] for e in fix(data)[1]["elsewhere"]}
    assert told == {NAME: [2], BANK: [2], "Kowalska": [3]}


@pytest.mark.parametrize(
    ("hidden", "shown", "told"),
    [
        ("paid by Wilson", "nothing was paid to them", []),
        ("The Wilson case", "The car and the house and the dog", []),
        ("Rose Wilson", "A Rose came in", ["Rose"]),
        ("room 4711 left", "see 4711", ["4711"]),
        ("ask 田中太郎", "ask 田中太郎", ["田中太郎"]),
    ],
)
def test_ordinary_words_are_not_told(hidden, shown, told):
    doc = pymupdf.open()
    font = "japan" if "田" in hidden else "helv"
    for covered, words in ((True, hidden), (False, shown)):
        page = doc.new_page(width=400, height=300)
        page.insert_text((40, 60), words, fontname=font)
        if covered:
            page.draw_rect((38, 45, 390, 66), color=0, fill=0)
    _, answer = fix(doc.tobytes())
    assert answer["ok"]
    if "田" in hidden:
        assert answer["elsewhere"][0]["pages"] == [2]
        assert told[0] in answer["elsewhere"][0]["text"]
    else:
        assert [e["text"] for e in answer["elsewhere"]] == told


def test_a_copy_nobody_can_see_is_not_told():
    doc = pymupdf.open("pdf", contract([True, False]))
    page = doc.new_page(width=400, height=300)
    page.insert_text((40, 60), NAME_LINE, render_mode=3)
    _, answer = fix(doc.tobytes())
    assert any(NAME in entry["text"] for entry in answer["elsewhere"])
    assert all(3 not in entry["pages"] for entry in answer["elsewhere"])


def test_telling_takes_time_with_the_number_of_pages():
    def seconds(count):
        data = contract([True] + [False] * count)
        start = time.process_time()
        fix(data)
        return time.process_time() - start

    seconds(1)
    small, large = seconds(8), seconds(32)
    assert large < 8 * small + 0.5


# ------------------------------------------------------ what is left under a box


def retyped(old, new, fill="1 1 1 rg"):
    return raw(
        f"BT /helv 12 Tf 50 240 Td ({old}) Tj ET {fill} 48 235 200 16 re f "
        f"0 g BT /helv 12 Tf 50 240 Td ({new}) Tj ET"
    )


def test_a_retyped_value_leaves_no_letters_of_the_old_one():
    data = retyped("EUR 72,500 per year", "EUR 68,000 per year")
    _, answer = fix(data)
    assert text(answer["data"]) == "EUR 68,000 per year"
    assert scan(answer["data"])["verdict"] == "clean"
    left = [x for x in letters(answer["data"]) if x[1] != " "]
    assert len(left) == len("EUR68,000peryear")


@pytest.mark.parametrize("shift", [0.0, 0.4, 3.0, 9.0])
def test_letters_left_under_a_box_are_noticed_after_the_fix(monkeypatch, shift):
    """The check after the fix has its own way to find them."""
    data = raw(
        "BT /helv 12 Tf 50 240 Td (EUR 72,500 per year) Tj ET 1 g 40 235 200 16 re f "
        f"0 g BT /helv 12 Tf {50 + shift} 240 Td (EUR 68,000 per year) Tj ET"
    )
    monkeypatch.setattr(fixer, "_under_covers", lambda *_: set())
    _, answer = fix(data)
    if answer["data"] is None:
        assert answer["manual"] == ["p1-1"]
    else:
        assert text(answer["data"]) == "EUR 68,000 per year"


def test_letters_beside_a_box_stay():
    data = raw(
        "BT /helv 12 Tf 50 240 Td (Dear John Smith and Mary) Tj ET "
        "0 g 78 236 62 14 re f"
    )
    _, answer = fix(data)
    assert answer["ok"]
    assert "Mary" in text(answer["data"]) and "Dear" in text(answer["data"])


def test_a_tilted_box_does_not_take_what_shows_beside_it():
    data = raw(
        "BT /helv 12 Tf 50 240 Td (John Smith) Tj 0 -60 Td (Mary) Tj ET "
        "0 g 40 260 m 130 260 l 130 230 l 40 225 l h f 45 175 m 45 100 l 90 100 l h f"
    )
    _, answer = fix(data)
    assert answer["ok"] and text(answer["data"]) == "Mary"


# ------------------------------------------------ words written in another way

APOSTROPHES = "\u0027\u0060\u00b4\u02b9\u02bb\u02bc\u02bd\u2018\u2019\u201b\u2032\uff07"


@pytest.mark.parametrize(
    "hidden, title",
    [
        *((f"Katarzyna{sign}s", "Katarzyna Nowak") for sign in APOSTROPHES),
        ("SMITH'S", "Smith v. Jones"),
        ("the Smiths' house", "Smith family"),
        ("O'Brien's", "OBrien, Patrick"),
        ("O'Brien", "Brien"),
        ("d'Arcy", "Arcy estate"),
        ("dall'Orso", "Orso"),
        ("L'Or\u00e9al", "Oreal"),
        ("Jean-Luc", "jeanluc.docx"),
        ("Jean-Luc", "Luc"),
        ("Smith-Jones", "SmithJones"),
        ("S\u00f8rensen", "Sorensen file"),
        ("S\u00f8rensen", "Soerensen file"),
        ("\u0141ukasz", "Lukasz file"),
        ("M\u00fcller", "Mueller file"),
        ("M\u00fcller", "MULLER file"),
        ("Stra\u00dfer", "Strasser"),
        ("+1 555 123 4567", "call 5551234567"),
        ("+49 (0)30 1234567", "030 1234567"),
        ("+49 30 1234567", "0301234567"),
        ("030 1234567", "+49 30 1234567"),
        ("DE89 3704 0044 0532 0130 00", "DE89370400440532013000"),
        ("Katar\u00adzyna", "Katarzyna"),
        ("Katar\u2011zyna", "Katarzyna"),
    ],
)
def test_a_name_goes_however_it_is_written(hidden, title):
    assert found_in(secrets_in(hidden), [title])


@pytest.mark.parametrize(
    "hidden, other",
    [
        ("Anna's", "s as t 's Banana"),
        ("don't", "Don asked"),
        ("I'm", "I am, m"),
        ("it's", "it is his"),
        ("O'Neil", "O no"),
        ("rock'n'roll", "n"),
        ("Jean-Luc", "jeans"),
        ("James", "Jame"),
        ("page 12 of 34", "1234 and 34"),
        ("M\u00fcller", "Mull"),
    ],
)
def test_other_words_are_not_searched_for(hidden, other):
    assert found_in(secrets_in(hidden), [other]) == []


@pytest.mark.parametrize("sign", ["-", "\u2010", "\u2011", "\u00ad", "\u2013"])
def test_a_word_cut_at_the_end_of_a_line_is_one_word(sign):
    ways = [
        ([f"for Katar{sign} ", "zyna Nowak"], [], []),
        # Boxes in two columns, and a half that nobody covered
        ([f"Katar{sign}"], ["Mary", "zyna"], []),
        ([f"Katar{sign}"], [], ["zyna came"]),
        (["zyna"], [], [f"to Katar{sign}"]),
    ]
    for way in ways:
        words = [secret for word in over_lines(*way) for secret in secrets_in(word)]
        assert found_in(words, ["Katarzyna"]), way
    assert list(over_lines(["Katar"], [], ["zyna"])) == []


def titled(title, lines, later=""):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    for number, (line, covered) in enumerate(lines):
        page.insert_text((40, 60 + 20 * number), line, fontname="helv")
        if covered:
            page.draw_rect((36, 47 + 20 * number, 200, 64 + 20 * number), fill=0)
    page.insert_text((40, 250), "Statement of the witness")
    if later:
        doc.new_page(width=400, height=300).insert_text((40, 60), later)
    doc.set_metadata({"title": title})
    return doc.tobytes()


def title_of(data):
    return pymupdf.open("pdf", data).metadata["title"]


@pytest.mark.parametrize(
    "title, lines",
    [
        ("Katarzyna Nowak", [("Katarzyna's", True)]),
        ("Katarzyna", [("Katar-", True), ("zyna", True)]),
        ("Katarzyna", [("Katar-", True), ("zyna came", False)]),
    ],
)
def test_the_title_loses_the_name(title, lines):
    _, answer = fix(titled(title, lines))
    assert answer["ok"] and "atarzyna" not in title_of(answer["data"])
    assert answer["left"] == []


def test_a_name_in_an_address_is_told():
    data = titled(
        "Smith and John", [("John Smith", True)], "Ask john.smith@example.com today"
    )
    _, answer = fix(data)
    assert answer["ok"]
    assert answer["elsewhere"] == [{"text": "john.smith@example.com", "pages": [2]}]
    assert "uncovered" in answer["left"]


def test_words_in_an_undecided_place_are_never_called_gone():
    data = raw(
        "BT /helv 12 Tf 50 240 Td (Mary Jones) Tj ET 0 g 40 235 200 16 re f "
        "q 0 0 1 1 re W n BT /helv 12 Tf 50 100 Td (Mary Jones) Tj ET Q"
    )
    _, answer = fix(data)
    assert answer["ok"] and answer["left"] == ["undecided"]


def test_a_real_letter_with_a_title_that_names_the_person():
    """LibreOffice wrote it, with John Smith under a box."""
    doc = pymupdf.open(REAL / "libreoffice-part.pdf")
    doc.set_metadata({"title": "Smith's letter, JohnSmith"})
    _, answer = fix(doc.tobytes())
    assert answer["ok"] and "mith" not in title_of(answer["data"])


# ---------------------------------------------------- small files that take long


@pytest.mark.parametrize(
    "piece",
    ["<a", "<a:", "1.", "1. ", "1 .", "/", "<<", "a.a", "&#", "=C3", "a'", "a-", "\\"],
)
def test_searching_takes_time_with_the_length(piece):
    secrets = secrets_in("John Smith's 555 123 4567")

    def cost(count):
        body = piece * (count // len(piece))
        doc = pymupdf.open()
        doc.new_page()
        doc.set_metadata({"title": body})
        doc.set_xml_metadata(f"<x>{body}")
        started = time.process_time()
        found_in(secrets, [body])
        leftovers.left_in(doc, secrets)
        return time.process_time() - started

    assert_growth(cost, 20_000, 80_000, 8, 0.3)


def test_a_file_that_unpacks_to_a_lot_is_refused_early():
    def bomb(size):
        doc = pymupdf.open("pdf", contract([True]))
        xref = doc.get_new_xref()
        doc.update_object(xref, "<</Kept true>>")
        doc.update_stream(xref, b"a " * (size // 2))
        doc.xref_set_key(doc.pdf_catalog(), "Kept", f"{xref} 0 R")
        return doc.tobytes(deflate=True)

    data = bomb(100_000_000)
    assert len(data) < 200_000
    started = time.process_time()
    _, answer = fix(data)
    assert time.process_time() - started < 6
    assert answer["data"] is None and answer["reason_code"] == "too_heavy"
    assert fix(bomb(1_000_000))[1]["ok"]


# ---------------------------------------------- drawings that nothing on a page shows

CODED = (
    b"BT /C 12 Tf 50 100 Td <" + b"".join(b"%04x" % ord(c) for c in NAME) + b"> Tj ET"
)
C_FONT = b"/Resources<</Font<</C 20 0 R>>>>"
DRAWING = b"/Type/XObject/Subtype/Form/BBox[0 0 400 300]"


def odd_drawing(entries, more=None, root=b"", extra=b""):
    """A covered name, and the name once more in letters only the font can read."""
    content = b"BT /F 12 Tf 50 240 Td (Anna Kowalska) Tj ET 0 g 40 235 200 16 re f "
    objects = {
        1: b"<</Type/Catalog/Pages 2 0 R/Kept[21 0 R]%b>>" % root,
        2: b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        3: b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 300]/Contents 4 0 R/Resources"
        b"<</XObject<</Un 21 0 R>>/Font<</F 5 0 R/C 20 0 R>>>>>>",
        4: stream(b"", content + extra),
        5: b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
        20: b"<</Type/Font/Subtype/Type0/BaseFont/Odd/Encoding/Identity-H"
        b"/DescendantFonts[22 0 R]/ToUnicode 23 0 R>>",
        21: stream(entries, CODED),
        22: b"<</Type/Font/Subtype/CIDFontType2/BaseFont/Odd/DW 600/CIDSystemInfo"
        b"<</Registry(Adobe)/Ordering(Identity)/Supplement 0>>/FontDescriptor 24 0 R>>",
        23: stream(
            b"",
            b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
            b"1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
            b"1 beginbfrange <0020> <007E> <0020> endbfrange\nendcmap end end",
        ),
        24: b"<</Type/FontDescriptor/FontName/Odd/Flags 4/FontBBox[0 -200 1000 900]"
        b"/ItalicAngle 0/Ascent 900/Descent -200/CapHeight 700/StemV 80>>",
    } | (more or {})
    return written_by_hand(objects)


@pytest.mark.parametrize(
    "data",
    [
        odd_drawing(DRAWING + C_FONT),
        odd_drawing(DRAWING),
        odd_drawing(b"/BBox[0 0 400 300]" + C_FONT),
        odd_drawing(
            b"", {30: b"<</CharProcs<</a 21 0 R>>" + C_FONT + b">>"}, b"/More 30 0 R"
        ),
        odd_drawing(b"", {30: b"<</Contents 21 0 R" + C_FONT + b">>"}, b"/More 30 0 R"),
        odd_drawing(DRAWING, extra=CODED.replace(b"/C ", b"/Lost ")),
    ],
    ids=["ordinary", "no fonts", "no kind", "a letter", "a template", "a lost font"],
)
def test_letters_nothing_shows_go_or_there_is_no_new_file(data):
    code = CODED.split(b"<")[1].split(b">")[0]
    assert scan(data)["verdict"] == "leak"
    _, answer = fix(data)
    if answer["data"] is None:
        assert answer["manual"] and answer["reason"]
        return
    new = pymupdf.open("pdf", answer["data"])
    for xref in range(1, new.xref_length()):
        assert code not in (new.xref_stream(xref) or b"").lower()
