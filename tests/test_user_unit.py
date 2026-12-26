"""Pages with a scale of their own, as programs for plans write them (`/UserUnit`)."""

from pathlib import Path

import pymupdf
import pytest

from trueredact.session import Session

LINES = ["Report on the harbour", "Mary Jones", "Signed by the clerk", "Carl Young"]
REAL = Path(__file__).parent / "fixtures" / "real" / "chrome-part.pdf"


def scaled(unit, turn, crop):
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    for i, line in enumerate(LINES):
        page.insert_text((60, 60 + 60 * i), line, fontsize=12)
    page.draw_rect((55, 108, 130, 124), fill=0)
    page.draw_rect((55, 228, 130, 244), fill=0)
    if crop:
        page.set_cropbox((20, 30, 390, 280))
    page.set_rotation(turn)
    doc.xref_set_key(page.xref, "UserUnit", str(unit))
    return doc.tobytes()


def look(data):
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    session.scan_page(1)
    return session, session.result()["findings"]


@pytest.mark.parametrize("crop", [False, True])
@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_a_page_with_a_scale_is_judged_like_one_without(turn, crop):
    _, plain = look(scaled(1, turn, crop))
    assert [f["text"] for f in plain] == ["Mary Jones", "Carl Young"]
    for unit in (0.5, 2, 4):
        session, found = look(scaled(unit, turn, crop))
        assert found == plain
        answer = session.fix([])
        assert answer["ok"], answer["reason"]
        after = pymupdf.open("pdf", answer["data"])
        assert float(after.xref_get_key(after[0].xref, "UserUnit")[1]) == unit
        assert after[0].get_text().split() == " ".join(LINES[::2]).split()


def test_a_scale_on_a_page_of_a_real_program():
    doc = pymupdf.open(REAL)
    _, plain = look(doc.tobytes())
    doc.xref_set_key(doc[0].xref, "UserUnit", "3")
    doc[0].set_rotation(90)
    session, found = look(doc.tobytes())
    assert [f["text"] for f in found] == [f["text"] for f in plain] == ["John Smith"]
    assert session.fix([])["ok"]
