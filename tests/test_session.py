"""The contract every interface builds on: plain data, one page at a time."""

import json
import time

import pymupdf
import pytest
from fixtures import generate_fixtures as fx
from fixtures.timing import assert_growth

from trueredact.core.detector import detect_document
from trueredact.core.extractor import extract_document
from trueredact.core.workload import too_much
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
    assert (result["schema"], result["verdict"], result["hidden_words"]) == (
        2,
        "leak",
        1,
    )
    assert (result["page_count"], result["pages_checked"]) == (1, 1)
    (finding,) = result["findings"]
    assert set(finding) == {
        "id",
        "page",
        "verdict",
        "code",
        "text",
        "words",
        "boxes",
        "cover",
        "fixable",
        "reason",
    }
    assert (finding["id"], finding["page"], finding["verdict"]) == ("p1-1", 1, "leak")
    assert (finding["code"], finding["text"], finding["fixable"]) == (
        "covered",
        fx.SECRET,
        True,
    )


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
    assert (result["verdict"], result["pages_checked"], result["page_count"]) == (
        "uncertain",
        1,
        2,
    )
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
    # The bytes of a locked file differ every time, so they cannot name the test
    ids=["empty", "not_pdf", "locked", "damaged", "too_large", "too_many_pages"],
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


def test_a_mark_is_named_as_one_and_shows_where_it_is():
    (finding,) = scan(fx.redact_annotation())["findings"]
    assert finding["code"] == "redact_mark"
    assert len(finding["cover"]) == len(finding["boxes"]) == 1


@pytest.mark.parametrize(
    "data, code",
    [
        (fx.slide_build(), "repeated"),
        (fx.photo_over_text(), "image_over"),
    ],
    ids=["repeated", "image_over"],
)
def test_uncertain_spots_keep_their_text_and_can_be_fixed_by_choice(data, code):
    result = scan(data)
    (finding,) = result["findings"]
    assert (result["verdict"], result["hidden_words"]) == ("uncertain", 0)
    assert (finding["code"], finding["text"], finding["fixable"]) == (
        code,
        fx.SECRET,
        True,
    )


def test_a_page_that_cannot_be_read_stays_next_to_the_leaks():
    result = scan(fx.corrupt_middle_page())
    assert result["verdict"] == "leak"
    assert [(f["page"], f["code"]) for f in result["findings"]] == [
        (1, "covered"),
        (2, "unreadable"),
        (3, "covered"),
    ]


def test_a_page_with_only_a_picture_is_uncertain():
    doc = pymupdf.open()
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 10, 10))
    pixmap.clear_with(120)
    doc.new_page().insert_image(pymupdf.Rect(0, 0, 500, 500), pixmap=pixmap)
    result = scan(doc.tobytes())
    assert [f["code"] for f in result["findings"]] == ["no_text"]
    assert result["not_checked"][0] == "pictures"


# ----------------------------------------------------- pages with too much on them


def heavy(content, drawings=()):
    """A covered name on page 1 and this content on page 2. Every drawing can paint the
    next one, which it calls /X."""
    doc = pymupdf.open("pdf", fx.fake_redacted())
    page = doc.new_page(width=400, height=300)
    numbers = [doc.get_new_xref() for _ in drawings]
    for i, stream in enumerate(drawings):
        below = f"/XObject<</X {numbers[i + 1]} 0 R>>" if stream != drawings[-1] else ""
        doc.update_object(
            numbers[i],
            "<</Type/XObject/Subtype/Form/BBox[0 0 400 300]/PatternType 1/PaintType 1"
            f"/TilingType 1/XStep 400/YStep 300/Resources<<{below}>>>>",
        )
        doc.update_stream(numbers[i], stream)
    contents = doc.get_new_xref()
    doc.update_object(contents, "<<>>")
    doc.update_stream(contents, content)
    doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
    if numbers:
        first = f"<</X {numbers[0]} 0 R>>"
        doc.xref_set_key(
            page.xref,
            "Resources",
            f"<</XObject{first}/Pattern{first}/ExtGState<</X<</SMask"
            f"<</S/Luminosity/G {numbers[0]} 0 R>>>>>>>>",
        )
    return doc.tobytes(deflate=True)


BOX = b"9 9 9 9 re f "
NESTED = [b"/X Do " * 10 + b"% " + bytes([65 + i]) for i in range(10)] + [BOX]
HEAVY = {
    "nested": (b"/X Do", NESTED),
    "a comment between": (b"/X % /Y\n Do", NESTED),
    "after a picture that looks like text": (b"BI /W 1 ID ( EI /X Do )", NESTED),
    "in a pattern": (b"/Pattern cs /X scn 0 0 90 90 re f", NESTED),
    "in a mask": (b"/X gs 0 0 90 90 re f", NESTED),
    "a chain": (b"/X Do", [b"/X Do %" + b"x" * i for i in range(60)] + [BOX]),
    "rectangles": (BOX * 400_000, ()),
    "letters": (b"BT 9 9 Td (" + b"abcdefg " * 300_000 + b") Tj ET", ()),
}


@pytest.mark.parametrize("case", HEAVY)
def test_a_page_with_far_too_much_is_not_started(case):
    data = heavy(*HEAVY[case])
    assert len(data) < 60_000
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    started = time.process_time()
    assert session.scan_page(1)["verdict"] == "leak"
    page = session.scan_page(2)
    assert (page["verdict"], page["findings"][0]["code"]) == ("uncertain", "limit")
    answer = session.fix([])
    assert (answer["ok"], answer["data"], answer["manual"]) == (False, None, ["p1-1"])
    assert "too much" in answer["reason"]
    assert answer["reason_code"] == "too_heavy"
    assert session.render(2, 300) is None
    assert Session(data, max_pages=9, max_bytes=10_000_000).render(2, 300) is None
    assert time.process_time() - started < 5
    found = detect_document(extract_document(pymupdf.open("pdf", data)))
    codes = [f.code for f in found if f.page_number == 2]
    assert codes == ["limit"], "the command line says the same"


def test_a_busy_page_is_still_read():
    """Twice as much as on the largest official page we know, and a shared drawing."""
    data = heavy(BOX * 20_000 + b"/X Do " * 2_000, [BOX * 5 + b"BT ET"])
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    assert session.scan_page(2)["findings"] == []


def test_a_broken_drawing_nobody_paints_changes_nothing():
    doc = pymupdf.open("pdf", heavy(b"9 9 9 9 re f", [BOX]))
    form = next(
        x
        for x in range(1, doc.xref_length())
        if doc.xref_get_key(x, "Subtype")[1] == "/Form"
    )
    doc.update_stream(form, b"\x01\x02 broken", compress=False)
    doc.xref_set_key(form, "Filter", "/FlateDecode")
    session = Session(doc.tobytes(), max_pages=9, max_bytes=10_000_000)
    assert session.scan_page(2)["findings"] == []


def test_counting_takes_time_with_the_size_of_the_file():
    def cost(count):
        page = pymupdf.open("pdf", heavy(BOX * count + b"/X Do", [b"/X Do " * count]))[
            1
        ]
        started = time.process_time()
        for _ in range(3):
            too_much(page)
        return time.process_time() - started

    assert_growth(cost, 20_000, 80_000, 6, 0.2)


def test_a_fix_tells_how_far_it_is():
    doc = pymupdf.open("pdf", fx.fake_redacted())
    for _ in range(3):
        doc.insert_pdf(pymupdf.open("pdf", fx.fake_redacted()))
        doc.insert_pdf(pymupdf.open("pdf", fx.clean()))
    calls = []
    answer = open_session(doc.tobytes()).fix([], lambda *step: calls.append(step))
    assert answer["ok"]
    assert (answer["reason_code"], answer["elsewhere"]) == (
        "",
        [{"text": fx.SECRET, "pages": [3, 5, 7]}],
    )
    done = [d for d, _ in calls]
    assert done == list(range(1, len(calls) + 1))
    assert calls[-1][0] == calls[-1][1], "it ends at the end"
    shares = [d / total for d, total in calls]
    assert shares == sorted(shares), "it never goes back"
    assert len(calls) >= 2 * 7


def test_a_file_behind_a_paperclip_is_named_before_and_after_a_fix():
    doc = pymupdf.open("pdf", fx.fake_redacted())
    doc[0].add_file_annot((300, 200), b"hello", "notes.txt")
    assert doc.embfile_count() == 0, "the list of attached files does not have it"
    result = scan(doc.tobytes())
    assert "attachments" in result["not_checked"]
    assert "attachments" not in scan(fx.fake_redacted())["not_checked"]
    answer = open_session(doc.tobytes()).fix([])
    assert answer["ok"]
    assert "attachments" in scan(answer["data"])["not_checked"]
