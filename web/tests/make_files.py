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


EXTRA = {
    "ten_pages": lambda: _report(10),
    "hostile": _hostile,
    "scanned": _scanned,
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
