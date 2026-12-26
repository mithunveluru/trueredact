"""Writes the test PDFs and the native engine's answer for each, for the browser tests.

Usage: make_files.py OUT_DIR MAX_PAGES MAX_BYTES
"""

import json
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))
sys.path.insert(0, str(ROOT / "src"))

import generate_fixtures

from trueredact.session import EngineError, Session

BLACK = (0, 0, 0)
HOSTILE = "<img src=x onerror=window.hacked=1>"


def _report(pages: int) -> bytes:
    """Full pages of text. Every page has one name under a box."""
    doc = pymupdf.open()
    for number in range(1, pages + 1):
        page = doc.new_page()
        for line in range(44):
            text = f"Line {line} on page {number} of an invented report about a bridge."
            page.insert_text((60, 70 + line * 15), text, fontsize=11)
        page.insert_text((60, 750), "Maria Keller", fontsize=11)
        page.draw_rect((56, 738, 140, 754), color=None, fill=BLACK)
    return doc.tobytes(deflate=True)


def _hostile() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((60, 70), HOSTILE, fontsize=11)
    page.draw_rect((50, 55, 400, 76), color=None, fill=BLACK)
    return doc.tobytes()


def _scanned() -> bytes:
    """A page that is only a picture, as a scanner makes it."""
    source = pymupdf.open(stream=_report(1))
    picture = source[0].get_pixmap(dpi=100).tobytes("png")
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, stream=picture)
    return doc.tobytes()


def _label_under_box() -> bytes:
    """A removal label on a black box, and a second box drawn over both."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((60, 70), "Paid to", fontsize=11)
    page.draw_rect((110, 56, 230, 76), color=None, fill=BLACK)
    page.insert_text((120, 70), "Exemption 6", fontsize=11, color=(1, 1, 1))
    page.draw_rect((105, 54, 235, 78), color=None, fill=BLACK)
    return doc.tobytes()


def _box_at_the_edge() -> bytes:
    """A box much larger than the words under it, up to the edge of the page."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((400, 70), "Maria Keller", fontsize=11)
    page.draw_rect((330, 56, page.rect.width, 76), color=None, fill=BLACK)
    return doc.tobytes()


def _tall_box() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    for line in range(20):
        page.insert_text((60, 170 + line * 15), f"Private line {line}", fontsize=11)
    page.draw_rect((50, 150, 300, 480), color=None, fill=BLACK)
    return doc.tobytes()


def _close_lines() -> bytes:
    """A table of names, each line under a box of its own, close to the next one and
    to the top of the page."""
    doc = pymupdf.open()
    page = doc.new_page()
    for line in range(12):
        y = 22 + line * 15
        page.insert_text((60, y), f"Person {line} Keller", fontsize=11)
        page.insert_text((200, y), "was paid in full", fontsize=11)
        page.draw_rect((56, y - 10, 150, y + 3), color=None, fill=BLACK)
    return doc.tobytes()


def _uncovered_too() -> bytes:
    """A name under a box, and the same name in plain sight on the next page."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((60, 70), "Eleanor Whitcombe", fontsize=11)
    page.draw_rect((56, 58, 170, 74), color=None, fill=BLACK)
    doc.new_page().insert_text((60, 70), "Signed by Eleanor Whitcombe", fontsize=11)
    return doc.tobytes()


def _cropped(pages: int) -> bytes:
    """A name above the visible part of each page, as print marks and notes often are."""
    doc = pymupdf.open()
    for number in range(1, pages + 1):
        page = doc.new_page()
        page.insert_text((60, 30), "Eleanor Whitcombe", fontsize=11)
        page.insert_text((60, 120), f"Form, page {number}", fontsize=11)
        page.set_cropbox(pymupdf.Rect(0, 60, page.rect.width, page.rect.height))
    return doc.tobytes(deflate=True)


def _heavy() -> bytes:
    """A leak, and a page the engine does not start to paint."""
    doc = pymupdf.open("pdf", generate_fixtures.ALL["fake_redacted"]())
    page = doc.new_page()
    page.draw_rect((9, 9, 18, 18), fill=(0, 0, 0))
    doc.update_stream(page.get_contents()[0], b"9 9 9 9 re f " * 400_000)
    return doc.tobytes(deflate=True)


EXTRA = {
    "heavy": _heavy,
    "close_lines": _close_lines,
    "uncovered_too": _uncovered_too,
    "cropped": lambda: _cropped(1),
    "cropped_100": lambda: _cropped(100),
    "ten_pages": lambda: _report(10),
    "hostile": _hostile,
    "scanned": _scanned,
    "label_under_box": _label_under_box,
    "box_at_the_edge": _box_at_the_edge,
    "tall_box": _tall_box,
}


def answer(data: bytes, max_pages: int, max_bytes: int) -> dict:
    try:
        session = Session(data, max_pages=max_pages, max_bytes=max_bytes)
    except EngineError as exc:
        return {"problem": exc.code}
    for page in range(1, session.info()["page_count"] + 1):
        session.scan_page(page)
    return session.result()


def main(out: Path, max_pages: int, max_bytes: int) -> None:
    out.mkdir(parents=True, exist_ok=True)
    files = {name: build() for name, build in (generate_fixtures.ALL | EXTRA).items()}
    for path in sorted((ROOT / "tests" / "fixtures" / "real").glob("*.pdf")):
        files[f"real-{path.stem}"] = path.read_bytes()
    for name, data in files.items():
        (out / f"{name}.pdf").write_bytes(data)
        result = answer(data, max_pages, max_bytes)
        (out / f"{name}.json").write_text(json.dumps(result), encoding="utf-8")

    (out / "sixty_pages.pdf").write_bytes(_report(60))
    blank = pymupdf.open()
    for _ in range(max_pages + 1):
        blank.new_page()
    (out / "too_many_pages.pdf").write_bytes(blank.tobytes())
    (out / "not_pdf.pdf").write_bytes(b"PK\x03\x04 this is a word file")
    (out / "damaged.pdf").write_bytes(b"%PDF-1.7\nnothing else")
    (out / "empty.pdf").write_bytes(b"")
    with (out / "too_large.pdf").open("wb") as large:
        large.write(b"%PDF-1.7\n")
        large.truncate(max_bytes + 1)


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]))
