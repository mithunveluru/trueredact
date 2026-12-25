"""The contract every interface builds on: plain data, one page at a time."""

import json

import pymupdf
import pytest
from fixtures import generate_fixtures as fx

from trueredact.session import EngineError, Session

LIMITS = {"max_pages": 50, "max_bytes": 5_000_000}


def open_session(data, **limits):
    return Session(data, **{**LIMITS, **limits})


def scan(data):
    session = open_session(data)
    for page in range(1, session.info()["page_count"] + 1):
        session.scan_page(page)
    return session.result()


def test_a_leak_is_reported_as_plain_data():
    result = scan(fx.fake_redacted())
    assert json.loads(json.dumps(result)) == result
    assert (result["schema"], result["verdict"], result["hidden_words"]) == (2, "leak", 1)
    assert (result["page_count"], result["pages_checked"]) == (1, 1)
    (finding,) = result["findings"]
    assert set(finding) == {
        "id", "page", "verdict", "code", "text", "words", "boxes", "cover", "fixable", "reason",
    }
    assert (finding["id"], finding["page"], finding["verdict"]) == ("p1-1", 1, "leak")
    assert (finding["code"], finding["text"], finding["fixable"]) == ("covered", fx.SECRET, True)


def test_a_clean_file_has_no_findings_and_still_says_what_was_not_checked():
    result = scan(fx.clean())
    assert (result["verdict"], result["findings"]) == ("clean", [])
    assert "uncovered_names" in result["not_checked"]


def test_pages_never_scanned_keep_the_result_uncertain():
    doc = pymupdf.open("pdf", fx.clean())
    doc.insert_pdf(pymupdf.open("pdf", fx.clean()))
    session = open_session(doc.tobytes())
    page = session.scan_page(1)
    assert (page["page"], page["verdict"], page["findings"]) == (1, "clean", [])
    result = session.result()
    assert (result["verdict"], result["pages_checked"], result["page_count"]) == ("uncertain", 1, 2)
    session.scan_page(2)
    assert session.result()["verdict"] == "clean"


@pytest.mark.parametrize(
    "data, limits, code",
    [
        (b"", {}, "empty"),
        (b"hello", {}, "not_pdf"),
        (fx.encrypted(), {}, "locked"),
        (b"%PDF-1.7\nbroken", {}, "damaged"),
        (fx.clean(), {"max_bytes": 10}, "too_large"),
        (fx.corrupt_middle_page(), {"max_pages": 2}, "too_many_pages"),
    ],
)
def test_a_file_that_cannot_be_checked_says_why(data, limits, code):
    with pytest.raises(EngineError) as caught:
        open_session(data, **limits)
    assert caught.value.code == code


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_boxes_match_the_page_as_displayed(rotation):
    """The black pixels in the picture must be where the cover box says."""
    session = open_session(fx.fake_redacted(rotation=rotation))
    cover = session.scan_page(1)["findings"][0]["cover"][0]
    picture = pymupdf.Pixmap(session.render(1, 400))
    dark = [
        (x, y)
        for x in range(picture.width)
        for y in range(picture.height)
        if sum(picture.pixel(x, y)) < 60
    ]
    seen = [
        min(x for x, _ in dark) / picture.width,
        min(y for _, y in dark) / picture.height,
        (max(x for x, _ in dark) + 1) / picture.width,
        (max(y for _, y in dark) + 1) / picture.height,
    ]
    assert cover == pytest.approx(seen, abs=0.012)


def test_info_gives_displayed_sizes():
    pages = open_session(fx.fake_redacted(rotation=90)).info()["pages"]
    assert pages == [{"page": 1, "width": 300.0, "height": 400.0}]


def test_a_huge_page_still_renders_within_a_bounded_size():
    picture = pymupdf.Pixmap(open_session(fx.unrenderable_page()).render(1, 9000))
    assert picture.width * picture.height <= 16_100_000


def test_close_can_be_called_twice():
    session = open_session(fx.clean())
    session.close()
    session.close()
