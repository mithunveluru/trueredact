"""Damaged and hostile streams must not take time that grows with the square of their
length. The work is counted by how far the search looks, not with a clock alone."""

import time

import pytest

from trueredact.core import content, fonts, leftovers, pictures, workload

PIECES = [
    *(
        b"\\(",
        b"(\\(",
        b"[\\(",
        b"\\\\\\(",
        b"BI ",
        b"BI ID ",
        b"(",
        b"[(",
        b"[(a)",
        b"(()",
    ),
    *(b"((((a))))((((", b"<0 ", b"/a#", b" ID ", b"BT (a", b"%", b"/A 1 Tf "),
]
READERS = {
    "remarks": lambda data: [*content.remarks(data)],
    "tokens": lambda data: [*content.tokens(data)],
    "said": lambda data: [[*texts] for _, texts, _ in leftovers._drawing("", data)],
    "fonts": lambda data: [*fonts._shown(data)],
    "pictures": pictures._INLINE.search,
    "letters": lambda data: [*workload._LETTERS.finditer(data)],
    "work": lambda data: [*workload._TOKENS.finditer(data)],
}


@pytest.mark.parametrize("reader", READERS)
@pytest.mark.parametrize("start", [b"", b"("])
def test_a_long_stream_is_read_once(reader, start):
    """At this length every one of the old faults took more than ten seconds."""
    for piece in PIECES:
        data = start + piece * (400_000 // len(piece))
        started = time.process_time()
        READERS[reader](data)
        assert time.process_time() - started < 6, piece


def said(data):
    return [text for _, texts, _ in leftovers._drawing("", data) for text in texts]


def test_nothing_that_is_said_gets_lost():
    data = rb"(Mary \( Jones) /Span (Carl \\) pop \(x (Ann) [(a) 2 (b)] TJ (c) Tj (end \) of"
    texts = said(data)
    for one in ("Mary ( Jones", "Carl \\", "Ann", "end ) of"):
        assert one in texts
    assert "c" not in texts and "a" not in texts
    assert [w for k, w in content.remarks(data) if k == "text"] == [
        rb"(Mary \( Jones)",
        rb"(Carl \\)",
        b"(Ann)",
    ]


@pytest.mark.parametrize(
    "data",
    [
        b"q BI /W 1 /H 1 ID x EI Q",
        b"BI /CS /BI /W 1 ID x EI",
        b"BI /CS /ABI ID x EI",
        b"BI (BIT Q) BI /W 1\nID x EI",
    ],
)
def test_a_picture_in_the_stream_is_still_found(data):
    assert pictures._INLINE.search(data).end() == data.index(b"x")
