"""What the fonts of a fixed copy still say about the removed text.

Many programs put only the letters of the document into a font. Some number them in the
order in which they came up, so the table of a font can spell a covered name.
"""

import re
import time
from itertools import pairwise
from pathlib import Path

import pymupdf
import pytest

from trueredact.core.fixer import _in_use
from trueredact.core.fonts import _shown, letters_of
from trueredact.session import Session

REAL = Path(__file__).parent / "fixtures" / "real"
FILES = sorted(p.name for p in REAL.glob("*.pdf") if p.name != "chrome-highlight.pdf")


def fix(data):
    session = Session(data, max_pages=99, max_bytes=50_000_000)
    with pymupdf.open("pdf", data) as doc:
        count = doc.page_count
    for number in range(1, count + 1):
        session.scan_page(number)
    return session.fix([])


def tables(doc):
    """For each table of a font the characters it names, in the order of the codes."""
    found = {}
    for xref in range(1, doc.xref_length()):
        if doc.xref_is_stream(xref) and b"beginbf" in (data := doc.xref_stream(xref)):
            parts = re.findall(rb"beginbfchar(.*?)endbfchar", data, re.DOTALL)
            pairs = re.findall(rb"<(\w+)>\s*<(\w+)>", b"".join(parts))
            found[xref] = "".join(
                bytes.fromhex(text.decode()).decode("utf-16-be") for _, text in pairs
            )
    return found


def outlines(program):
    """The numbers of the letters that a TrueType font can draw, and those that have
    a width."""
    held = {}
    for i in range(int.from_bytes(program[4:6])):
        entry = program[12 + 16 * i : 28 + 16 * i]
        start, size = int.from_bytes(entry[8:12]), int.from_bytes(entry[12:])
        held[entry[:4]] = program[start : start + size]
    size = 4 if held[b"head"][51] else 2
    where = held[b"loca"]
    places = [
        int.from_bytes(where[i : i + size]) for i in range(0, len(where) - 1, size)
    ]
    drawn = {i for i, (a, b) in enumerate(pairwise(places)) if b > a}
    count = int.from_bytes(held[b"hhea"][34:36])
    wide = {i for i in range(count) if any(held[b"hmtx"][4 * i : 4 * i + 2])}
    return drawn, wide


def programs(doc):
    streams = (x for x in range(1, doc.xref_length()) if doc.xref_is_stream(x))
    return [
        data
        for x in streams
        if (data := doc.xref_stream(x))[:4] in (b"\0\1\0\0", b"true")
    ]


def test_the_table_of_a_font_does_not_spell_the_name():
    answer = fix((REAL / "libreoffice-part.pdf").read_bytes())
    assert answer["ok"]
    after = pymupdf.open("pdf", answer["data"])
    assert after[0].get_text().split()[:2] == ["Dear", ","]
    (letters,) = tables(after).values()
    assert not set("JhnSmt") & set(letters)
    # These two come up again later, and they keep their numbers
    assert letters.startswith("Dear oi,")
    assert answer["notes"] == ["letter_order"]


@pytest.mark.parametrize("name", FILES)
def test_a_font_has_only_the_letters_that_are_left(name):
    before = pymupdf.open(REAL / name)
    answer = fix(before.tobytes())
    assert answer["ok"]
    after = pymupdf.open("pdf", answer["data"])
    had = letters_of(before, _in_use(before))
    has = letters_of(after, _in_use(after))
    removed = {code for x in had.uses for code in had.uses[x]}
    assert removed - {code for x in has.uses for code in has.uses[x]}
    for old, new in zip(before, after, strict=True):
        assert set(new.get_text()) <= set(old.get_text())
    for font in has.fonts.values():
        used = has.uses[font.xref]
        lost = [c for x in had.uses for c in had.uses[x] if x == font.xref]
        for code in lost:
            if code not in used and font.table:
                line = rb"<%0*X><" % (4 if font.wide else 2, code)
                assert not re.search(line, after.xref_stream(font.table))
    if name.startswith("pdftex"):
        return  # Such fonts stay whole, and their order says nothing
    pairs = [*zip(programs(before), programs(after), strict=True)]
    for old, new in pairs:
        assert outlines(new)[1] <= outlines(old)[1]
    assert any(len(outlines(n)[0]) < len(outlines(o)[0]) for o, n in pairs)


def test_a_letter_that_only_another_look_of_a_button_shows_stays():
    """Nobody sees it on the page, but it is still needed."""
    doc = pymupdf.open(REAL / "libreoffice-part.pdf")
    page = doc[0]
    font = next(f[0] for f in page.get_fonts())
    drawing = doc.get_new_xref()
    doc.update_object(
        drawing,
        "<</Type/XObject/Subtype/Form/BBox[0 0 90 20]"
        f"/Resources<</Font<</F1 {font} 0 R>>>>>>",
    )
    doc.update_stream(drawing, b"BT /F1 12 Tf 5 5 Td <06> Tj ET")
    empty = doc.get_new_xref()
    doc.update_object(empty, "<</Type/XObject/Subtype/Form/BBox[0 0 90 20]>>")
    doc.update_stream(empty, b" ")
    button = doc.get_new_xref()
    doc.update_object(
        button,
        "<</Type/Annot/Subtype/Widget/FT/Btn/T(ok)/F 4/Rect[300 300 390 320]/AS/Off"
        f"/AP<</N<</Off {empty} 0 R/On {drawing} 0 R>>>>>>",
    )
    doc.xref_set_key(page.xref, "Annots", f"[{button} 0 R]")
    answer = fix(doc.tobytes())
    assert answer["ok"], answer["reason"]
    after = pymupdf.open("pdf", answer["data"])
    (letters,) = tables(after).values()
    assert "J" in letters
    assert not set("hnSmt") & set(letters)
    for x in range(1, after.xref_length()):
        if after.xref_get_key(x, "FT")[1] == "/Btn":
            after.xref_set_key(x, "AS", "/On")
    after = pymupdf.open("pdf", after.tobytes())
    ink = after[0].get_pixmap(clip=(300, 500, 400, 560), colorspace="gray")
    assert min(ink.samples) < 100


@pytest.mark.parametrize("stream", ["BT /F1 12 Tf (never closed Tj ET", "/G gs"])
def test_what_nobody_can_read_leaves_the_font_as_it_is(stream):
    doc = pymupdf.open(REAL / "libreoffice-part.pdf")
    held = doc.get_new_xref()
    doc.update_object(
        held,
        "<</Type/XObject/Subtype/Form/BBox[0 0 9 9]/Resources<</ExtGState"
        "<</G<</Type/ExtGState/Font[5 0 R 9]>>>>>>>>",
    )
    doc.update_stream(held, stream.encode())
    doc.xref_set_key(doc[0].xref, "PieceInfo", f"<</X {held} 0 R>>")
    answer = fix(doc.tobytes())
    assert "letter_order" in answer["notes"] or not answer["ok"]


@pytest.mark.parametrize("built_in", ["helv", "cjk"])
def test_other_kinds_of_font_programs(built_in):
    """Neither a font that is a set of curves nor a very large one keeps the letters."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    page.insert_font("F1", fontbuffer=pymupdf.Font(built_in).buffer)
    page.insert_text((50, 60), "Dear reader of this note", fontname="F1")
    page.insert_text((50, 90), "Wim Quark", fontname="F1")
    page.draw_rect((45, 78, 150, 95), fill=0)
    answer = fix(doc.tobytes())
    assert answer["ok"], answer["reason"]
    after = pymupdf.open("pdf", answer["data"])
    held = letters_of(after, _in_use(after))
    (font,) = held.fonts.values()
    whole = pymupdf.Font(built_in)
    for letter in "Dern":
        assert whole.has_glyph(ord(letter)) in held.uses[font.xref]
    assert len(after.xref_stream(font.program)) < len(whole.buffer) / 2


def test_a_plain_font_written_into_a_comment_is_no_obstacle():
    doc = pymupdf.open(REAL / "chrome-part.pdf")
    drawing = doc.get_new_xref()
    doc.update_object(
        drawing,
        "<</Type/XObject/Subtype/Form/BBox[0 0 90 20]/Resources<</Font"
        "<</Helv<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>>>",
    )
    doc.update_stream(drawing, b"BT /Helv 12 Tf 5 5 Td (note) Tj ET")
    note = doc.get_new_xref()
    doc.update_object(
        note,
        "<</Type/Annot/Subtype/FreeText/F 4/Rect[300 300 390 320]/Contents(note)"
        f"/DA(/Helv 12 Tf)/AP<</N {drawing} 0 R>>>>",
    )
    doc.xref_set_key(doc[0].xref, "Annots", f"[{note} 0 R]")
    answer = fix(doc.tobytes())
    assert answer["ok"]
    assert answer["notes"] == []


def test_the_codes_are_those_of_the_font_that_is_set():
    data = (
        b"BT /A 9 Tf (a\\)\\101) Tj q /B 9 Tf [<4243> -20 (\\(d)] TJ Q (e) ' ET "
        b"/Span <</ActualText (secret)>> BDC % (f) Tj\n"
        b'BI /W 1 ID (((( EI /C#41 1 Tf 1 2 (g) " (no) pop'
    )
    assert [*_shown(data)] == [
        (b"A", b"a)A"),
        (b"B", b"BC"),
        (b"B", b"(d"),
        (b"A", b"e"),
        (b"CA", b"g"),
    ]
    assert [*_shown(b"(a) Tj /A 9 Tf (b")] == [(None, b"a"), (b"A", None)]


def test_reading_the_codes_takes_time_that_grows_with_the_length():
    def cost(piece, count):
        started = time.process_time()
        for _ in _shown(piece * count):
            pass
        return time.process_time() - started

    for piece in (b"(\\(", b"BI ID ", b"/F 1 ", b"<", b"(((a)) ", b"q ", b"1 2 l "):
        assert cost(piece, 200_000) < 4, piece


def test_the_order_does_not_matter_where_letters_have_fixed_numbers():
    for name in ("chrome-part.pdf", "pdftex-part.pdf", "luatex-hindi.pdf"):
        assert "letter_order" not in fix((REAL / name).read_bytes())["notes"]


def test_names_and_widths_of_letters_go_as_well():
    """A font that has a drawing and a name for each letter."""
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    names = ["J", "o", "e", "h", "i"]
    drawings = []
    for i in range(len(names)):
        x = doc.get_new_xref()
        doc.update_object(x, "<<>>")
        doc.update_stream(x, b"600 0 0 0 600 700 d1 50 0 %d 700 re f" % (300 + 40 * i))
        drawings.append(x)
    font = doc.get_new_xref()
    procs = "".join(f"/{n} {x} 0 R" for n, x in zip(names, drawings, strict=True))
    listed = "".join(f"/{n}" for n in names)
    doc.update_object(
        font,
        "<</Type/Font/Subtype/Type3/FontBBox[0 0 600 700]/FontMatrix[.001 0 0 .001 0 0]"
        f"/FirstChar 1/LastChar 5/Widths[600 600 600 610 600]/CharProcs<<{procs}>>"
        f"/Encoding<</Type/Encoding/Differences[1{listed}]>>>>",
    )
    contents = doc.get_new_xref()
    doc.update_object(contents, "<<>>")
    text = b"BT /F 20 Tf 50 100 Td <010203> Tj 0 40 Td <04050405> Tj ET "
    doc.update_stream(contents, text + b"0 g 45 135 60 30 re f")
    doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
    doc.xref_set_key(page.xref, "Resources", f"<</Font<</F {font} 0 R>>>>")
    answer = fix(doc.tobytes())
    assert answer["ok"], answer["reason"]
    after = pymupdf.open("pdf", answer["data"])
    (left,) = after[0].get_fonts()
    described = after.xref_object(left[0], compressed=True)
    assert "/J/o/e/.notdef/.notdef" in described
    assert "/Widths[600 600 600 0 0]" in described
    assert not re.search(r"/[hi]\b", described)
