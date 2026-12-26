"""Files made by programs people use, checked for the exact words that leak.

tests/fixtures/real/make.py says what each file shows. All names are invented.
"""

from pathlib import Path

import pymupdf
import pytest

from trueredact.core.detector import detect_document
from trueredact.core.extractor import extract_document
from trueredact.core.models import Verdict

REAL = Path(__file__).parent / "fixtures" / "real"


def scan(name):
    doc = pymupdf.open(REAL / f"{name}.pdf")
    try:
        return detect_document(extract_document(doc))
    finally:
        doc.close()


@pytest.mark.parametrize(
    "name, hidden",
    [
        ("chrome-part", ["John Smith"]),
        ("libreoffice-part", ["John Smith"]),
        ("pdftex-part", ["Griffin Affleck"]),
        ("luatex-hindi", ["कविता शर्मा"]),
        ("chrome-styles", ["Mary Jones", "Peter Brown", "Clara Stone", "Oliver Marsh"]),
        # A thick pen line, then two boxes over one name. The yellow glass is no cover
        ("libreoffice-styles", ["Mary Jones", "Peter Brown"]),
        ("libreoffice-lines", ["Mary Jones", "Carl Young", "Nina Drake"]),
        # A soft shadow and a gradient banner are harmless, a gradient box is not
        ("chrome-effects", ["Ruth Fox", "山田太郎"]),
        # Patterns, scribbles, the colour of a gradient, and a new number on the old one
        (
            "chrome-tricks",
            ["Ruth Fox", "Henry Woods", "Clara Stone left", "5500"],
        ),
        # Shadows made with soft masks are listed as solid black boxes over the text
        ("pdftex-slides", ["Hidden diagonal"]),
        (
            "chrome-scripts",
            [
                "office efficient",
                "محمد الأحمد",
                "राहुल शर्मा",
                "太郎",
                "王小明",
                "Иван Петров",
                "דוד כהן 42",
            ],
        ),
    ],
)
def test_exactly_the_covered_words_come_back(name, hidden):
    findings = scan(name)
    leaks = [f for f in findings if f.verdict is Verdict.FAKE_REDACTION]
    assert sorted(f.recovered_text for f in leaks) == sorted(hidden)
    unsure = [f for f in findings if f.verdict is Verdict.UNCERTAIN]
    assert [(f.code, f.recovered_text) for f in unsure] == [
        ("not_shown", text) for text in OUTSIDE.get(name, [])
    ]


OUTSIDE = {"pdftex-slides": ["Second"]}
"""Words kept for a later slide wait far outside the page."""


def test_highlights_and_labels_are_not_covers():
    """Multiply, 50 percent yellow, yellow behind text, and white text on black."""
    assert [f.verdict for f in scan("chrome-highlight")] == [Verdict.CLEAN]
