"""Drawings that MuPDF's lists of drawings and of paint operations count differently."""

import pymupdf
import pytest

from trueredact.session import Session

NAME = "Priya Nandakumar"
TEXT = "BT /helv 12 Tf 60 145 Td (Priya Nandakumar) Tj ET"
BOX = "0 g 55 138 110 20 re f"

EMPTY = ["0 0 m f", "5 5 m h f", "9 9 m S", "f", "S", "5 5 m B", "5 5 m h b*"]


def drawn(content):
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.insert_font("helv")
    page.insert_text((60, 30), "Second line")
    doc.update_stream(page.get_contents()[0], content.encode())
    return doc.tobytes()


def found(data):
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    session.scan_page(1)
    return [(f["verdict"], f["text"]) for f in session.result()["findings"]]


@pytest.mark.parametrize("empty", EMPTY)
def test_a_path_without_a_line_does_not_move_the_box(empty):
    assert found(drawn(f"{empty} {TEXT} {BOX}")) == [("leak", NAME)]
    assert found(drawn(f"{TEXT} {empty} {BOX}")) == [("leak", NAME)]


@pytest.mark.parametrize("empty", EMPTY)
def test_a_label_on_a_box_stays_clean_after_empty_paths(empty):
    assert not found(drawn(f"{BOX} {empty} {empty} 1 g {TEXT}"))
    assert not found(drawn(f"{empty} {BOX} 1 g {TEXT} {empty}"))


def test_an_outline_drawn_long_after_its_filling_is_on_top():
    """MuPDF's list of drawings joins the two, although text comes between them."""
    line = "60 148 m 170 148 l 170 149 l 60 149 l h"
    data = drawn(f"0 g {line} f {TEXT} 24 w 0 G {line} S")
    assert found(data) == [("leak", NAME)]
