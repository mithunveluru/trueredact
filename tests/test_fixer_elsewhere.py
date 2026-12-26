"""What a reader can still see of the removed words, and what is left under a box."""

import time

import pymupdf
import pytest
from test_fixer import fix, letters, raw, scan, text

from trueredact.core import fixer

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
