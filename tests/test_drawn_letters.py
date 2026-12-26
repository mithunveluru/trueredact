"""Letters that are drawn as shapes as well as written as text.

Some programs draw the letters and put the text over them unseen, others do both. The
shapes stay under a box after the text is gone, and whoever moves the box can read them.
"""

from pathlib import Path

import pymupdf
import pytest

from trueredact.session import Session

NAME = "Priya Nandakumar"
REAL = Path(__file__).parent / "fixtures" / "real"


def outlined(text, x, y, size=14):
    """The outlines of the letters, for a page that is 300 high."""
    font = pymupdf.Font("helv")
    commands = []

    class Pen(pymupdf.mupdf.FzPathWalker2):
        def __init__(self):
            super().__init__()
            self.use_virtual_moveto()
            self.use_virtual_lineto()
            self.use_virtual_curveto()
            self.use_virtual_closepath()

        def _at(self, *numbers):
            points = zip(numbers[::2], numbers[1::2], strict=True)
            return " ".join(f"{x + a * size:.3f} {y + b * size:.3f}" for a, b in points)

        def moveto(self, ctx, a, b):
            commands.append(f"{self._at(a, b)} m")

        def lineto(self, ctx, a, b):
            commands.append(f"{self._at(a, b)} l")

        def curveto(self, ctx, a, b, c, d, e, f):
            commands.append(f"{self._at(a, b, c, d, e, f)} c")

        def closepath(self, ctx):
            commands.append("h")

    letters = []
    for letter in text:
        glyph = font.has_glyph(ord(letter))
        path = pymupdf.mupdf.fz_outline_glyph(
            font.this, glyph, pymupdf.mupdf.FzMatrix()
        )
        commands.clear()
        if path.m_internal:
            pen = Pen()
            pymupdf.mupdf.fz_walk_path(path, pen, pen.m_internal)
        letters.append(" ".join(commands))
        x += font.glyph_advance(ord(letter)) * size
    return letters


BOX = "0 g 55 140 140 22 re f"


def page_with(drawing, cover=BOX, text=True):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((60, 60), "Minutes of the meeting", fontsize=12)
    if text:
        page.insert_text((60, 154), NAME, fontsize=14)
    contents = doc.get_new_xref()
    doc.update_object(contents, "<<>>")
    doc.update_stream(contents, f"0.2 g {drawing} {cover}".encode())
    parts = [*page.get_contents(), contents]
    doc.xref_set_key(page.xref, "Contents", f"[{' '.join(f'{x} 0 R' for x in parts)}]")
    return doc.tobytes()


def fix(data):
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    session.scan_page(1)
    return session.result()["findings"], session.fix([])


def under_the_box(data):
    """How many lines and curves are at the place of the name."""
    page = pymupdf.open("pdf", data)[0]
    return sum(
        len(path["items"])
        for path in page.get_drawings()
        if path["rect"].intersects((60, 140, 180, 160)) and path["items"][0][0] != "re"
    )


LETTERS = outlined(NAME, 60, 146)
WAYS = {
    "one shape for each letter": " ".join(f"{one} f" for one in LETTERS),
    "one shape for the word": f"{' '.join(LETTERS)} f",
    "only outlines": f"0.4 w 0.2 G {' '.join(LETTERS)} S",
    "filled and outlined": f"0.4 w {' '.join(LETTERS)} B",
    "in a moved space": f"q 2 0 0 2 10 20 cm .5 0 0 .5 -5 -10 cm {LETTERS[0]} f Q",
}


@pytest.mark.parametrize("way", WAYS)
def test_the_shapes_of_the_letters_go_with_the_text(way):
    data = page_with(WAYS[way])
    assert under_the_box(data) > 9
    found, answer = fix(data)
    assert [f["text"] for f in found] == [NAME]
    assert answer["ok"], answer["reason"]
    assert under_the_box(answer["data"]) == 0
    before, after = (pymupdf.open("pdf", d)[0] for d in (data, answer["data"]))
    assert before.get_pixmap().samples == after.get_pixmap().samples


def test_shapes_that_reach_out_of_the_box_need_a_person():
    """Part of it is seen, so it cannot be taken out."""
    more = outlined("and others", 210, 146)
    found, answer = fix(page_with(f"{' '.join(LETTERS + more)} f"))
    assert [f["text"] for f in found] == [NAME]
    assert not answer["ok"]
    assert answer["manual"] == [found[0]["id"]]


def test_shapes_on_top_of_the_box_stay():
    over = " ".join(outlined("removed", 90, 146))
    data = page_with(" ".join(LETTERS) + " f", f"{BOX} 1 g {over} f")
    _, answer = fix(data)
    assert answer["ok"], answer["reason"]
    before, after = (pymupdf.open("pdf", d)[0] for d in (data, answer["data"]))
    assert before.get_pixmap().samples == after.get_pixmap().samples


def test_lines_and_boxes_below_the_words_are_no_letters():
    """A table and a line below the words go on outside of the box."""
    table = "0.5 w 20 138 m 380 138 l S 20 150 m 380 150 l S 20 120 360 60 re S"
    frame = "20 120 m 380 120 l 380 180 l 20 180 l h 40 120 m 40 180 l S"
    _, answer = fix(page_with(f"{table} {frame}"))
    assert answer["ok"], answer["reason"]


def test_a_thick_line_below_the_box_is_seen_at_its_edge():
    """A black marker is a line as thick as the words, and a box over it is smaller."""
    thick = "14 w 0 G 1 J 62 150 m 170 150 l S"
    data = page_with(thick, "0 g 60 145 112 10 re f")
    _, answer = fix(data)
    assert answer["ok"], answer["reason"]
    after = pymupdf.open("pdf", answer["data"])[0]
    assert any(path.get("width") == 14 for path in after.get_drawings())


def test_letters_under_a_removal_mark():
    doc = pymupdf.open("pdf", page_with(WAYS["one shape for the word"], cover=""))
    doc[0].add_redact_annot((55, 138, 195, 160), fill=(0, 0, 0))
    _, answer = fix(doc.tobytes())
    assert answer["ok"], answer["reason"]
    assert under_the_box(answer["data"]) == 0


def test_a_page_of_a_real_program():
    doc = pymupdf.open(REAL / "chrome-part.pdf")
    page = doc[0]
    (place,) = page.search_for("John Smith")
    high = page.rect.height
    letters = outlined("John Smith", place.x0, high - place.y1 + 4, place.height * 0.7)
    contents = doc.get_new_xref()
    doc.update_object(contents, "<<>>")
    doc.update_stream(contents, f"q {' '.join(letters)} f Q".encode())
    parts = [contents, *page.get_contents()]
    doc.xref_set_key(page.xref, "Contents", f"[{' '.join(f'{x} 0 R' for x in parts)}]")
    _, answer = fix(doc.tobytes())
    assert answer["ok"], answer["reason"]
    after = pymupdf.open("pdf", answer["data"])[0]
    assert not any(len(path["items"]) > 9 for path in after.get_drawings())
