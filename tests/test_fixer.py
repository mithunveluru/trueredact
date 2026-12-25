"""The fixed copy: the hidden letters are gone from the file, and nothing else is.

`search` is written apart from the engine on purpose. It opens every stream and every
object of the new file and looks for the words, and for the glyph codes behind them.
"""

import re

import pymupdf
import pytest
import test_covers as covers
from fixtures import generate_fixtures as fx
from test_real_producers import REAL

from trueredact.session import Session

LIMITS = {"max_pages": 50, "max_bytes": 5_000_000}


def fix(data, include=()):
    """The scan of the original and the answer of fix(), for a page or a whole file."""
    session = Session(data, **LIMITS)
    for page in range(1, session.info()["page_count"] + 1):
        session.scan_page(page)
    before = session.result()
    answer = session.fix(list(include))
    assert session.result() == before, "fix() must not change what the session says"
    return before, answer


def scan(data):
    session = Session(data, **LIMITS)
    for page in range(1, session.info()["page_count"] + 1):
        session.scan_page(page)
    return session.result()


def text(data, page=0):
    return " ".join(pymupdf.open("pdf", data)[page].get_text().split())


def letters(data):
    """Every painted letter of the file with its place, in paint order."""
    return [
        (page.number, chr(c[0]), round(c[2][0], 1), round(c[2][1], 1))
        for page in pymupdf.open("pdf", data)
        for span in page.get_texttrace()
        for c in span["chars"]
        if not chr(c[0]).isspace()
    ]


def shown_bytes(stream):
    """The bytes of all strings in a content stream, joined, so that a word cut into
    pieces or written as hex is found as well."""
    out = b""
    for hexed, plain in re.findall(
        rb"<([0-9A-Fa-f\s]*)>|\(((?:\\.|[^\\()])*)\)", stream, re.DOTALL
    ):
        out += bytes.fromhex(re.sub(rb"\s", b"", hexed).decode()) if hexed else plain
    return out


def search(data, *words, codes=()):
    """Places in the file where the words, or the glyph codes for them, still are."""
    doc = pymupdf.open("pdf", data)
    needles = {
        w.encode(e, "ignore")
        for w in words
        for e in ("latin-1", "utf-8", "utf-16-be")
        if len(w.encode(e, "ignore")) >= len(w)
    } | set(codes)
    needles |= {n.hex().encode() for n in needles}
    found = []
    for xref in range(1, doc.xref_length()):
        parts = [doc.xref_object(xref, compressed=True).encode("utf-8", "replace")]
        if doc.xref_is_stream(xref):
            stream = doc.xref_stream(xref) or b""
            parts += [stream, shown_bytes(stream)]
        for part in parts:
            low = part.lower()
            found += [(xref, n) for n in needles if n and n.lower() in low]
    assert data.count(b"%%EOF") == 1, "no older version may be left in the file"
    found += [("raw", n) for n in needles if n in data]
    return found


def codes_of(data, words):
    """The two byte glyph codes that spell the words in this file, as painted."""
    found = set()
    for page in pymupdf.open("pdf", data):
        for span in page.get_texttrace():
            spelled = "".join(chr(c[0]) for c in span["chars"])
            for word in words:
                at = spelled.find(word)
                if at >= 0:
                    glyphs = [c[1] for c in span["chars"][at : at + len(word)]]
                    found.add(b"".join(max(g, 0).to_bytes(2, "big") for g in glyphs))
    return found


def difference(before, after, allowed=()):
    """How many pixels changed on page 1 outside the allowed boxes (page fractions)."""
    a, b = (
        pymupdf.open("pdf", d)[0].get_pixmap(dpi=108, alpha=False)
        for d in (before, after)
    )
    assert (a.width, a.height) == (b.width, b.height)
    if a.samples == b.samples:
        return 0
    inside = [
        (x0 * a.width - 2, y0 * a.height - 2, x1 * a.width + 2, y1 * a.height + 2)
        for x0, y0, x1, y1 in allowed
    ]
    one, two, wide = a.samples, b.samples, a.width * a.n
    count = 0
    for y in range(a.height):
        row = slice(y * a.stride, y * a.stride + wide)
        if one[row] == two[row]:
            continue
        for x in range(a.width):
            at = y * a.stride + x * a.n
            if max(abs(one[at + i] - two[at + i]) for i in range(3)) > 24 and not any(
                box[0] <= x <= box[2] and box[1] <= y <= box[3] for box in inside
            ):
                count += 1
    return count


def boxes_of(result):
    return [box for f in result["findings"] for box in f["boxes"]]


def check(data, include=()):
    """Fix the file and test everything the fixed copy promises."""
    before, answer = fix(data, include)
    assert answer["ok"], answer
    assert answer["checks"] == {
        "rescan": True,
        "text_gone": True,
        "neighbours_kept": True,
    }
    assert answer["manual"] == []
    gone = [f for f in before["findings"] if f["id"] in answer["removed"]]
    assert {f["id"] for f in gone} == {
        f["id"] for f in before["findings"] if f["verdict"] == "leak"
    } | set(include)
    assert scan(answer["data"])["verdict"] != "leak"
    words = [w for f in gone for w in f["text"].split() if len(w) > 2]
    readable = " ".join(
        text(answer["data"], p)
        for p in range(pymupdf.open("pdf", answer["data"]).page_count)
    )
    secret = [w for w in words if w not in readable]
    assert secret or not words or include
    assert search(answer["data"], *secret, codes=codes_of(data, secret)) == []
    old, new = letters(data), letters(answer["data"])
    assert [x for x in new if x not in old] == [], "nothing may move or appear"
    assert len(old) > len(new)
    allowed = boxes_of(before) + [
        box for f in gone if f["code"] == "redact_mark" for box in f["cover"]
    ]
    assert difference(data, answer["data"], allowed) == 0
    return answer["data"]


# ------------------------------------------------------------------ every leak goes

LEAKS = {
    "black box": fx.fake_redacted,
    "turned page": lambda: fx.fake_redacted(rotation=90),
    "upside down page": lambda: fx.fake_redacted(rotation=180),
    "cropped page": fx.cropped_page,
    "tilted box": fx.tilted_cover,
    "form inside a form": fx.nested_xobject,
    "picture as a cover": fx.image_cover,
    "removal mark": fx.redact_annotation,
    "box annotation": fx.square_annotation_cover,
    "overlapping boxes": fx.overlapping_covers,
    "see through box": fx.semi_transparent_cover,
}


@pytest.mark.parametrize("name", LEAKS)
def test_the_hidden_text_is_gone_and_nothing_else(name):
    check(LEAKS[name]())


@pytest.mark.parametrize("name", covers.HIDING)
def test_only_the_covered_part_of_a_line_is_removed(name):
    data = covers.build(covers.HIDING[name], states=covers.STATES)
    fixed = check(data)
    assert text(fixed) == "Dear , hello office"


@pytest.mark.parametrize(
    "name",
    [
        "chrome-part",
        "chrome-styles",
        "chrome-effects",
        "chrome-scripts",
        "libreoffice-part",
        "libreoffice-styles",
        "libreoffice-lines",
        "pdftex-part",
        "pdftex-slides",
    ],
)
def test_files_from_real_programs(name):
    check((REAL / f"{name}.pdf").read_bytes())


def test_the_original_is_never_changed():
    data = fx.fake_redacted()
    kept = bytes(data)
    session = Session(data, **LIMITS)
    session.scan_page(1)
    picture = session.render(1, 300)
    session.fix([])
    assert data == kept
    assert session.render(1, 300) == picture
    assert session.scan_page(1)["verdict"] == "leak"


def test_a_white_cover_stays_white():
    data = covers.build(covers.HIDING["white box on white paper"])
    _, answer = fix(data)
    assert difference(data, answer["data"]) == 0


# ------------------------------------------------------------- what the user chooses


def test_uncertain_spots_are_only_removed_when_asked():
    data = fx.slide_build()
    before, answer = fix(data)
    assert (answer["data"], answer["removed"], answer["ok"]) == (None, [], False)
    (spot,) = before["findings"]
    before, answer = fix(data, [spot["id"]])
    assert answer["ok"] and answer["removed"] == [spot["id"]]
    assert text(answer["data"]) == fx.SECRET, "the readable copy stays"
    assert scan(answer["data"])["verdict"] == "clean"


def test_an_unknown_id_is_an_error():
    with pytest.raises(ValueError, match="p9-9"):
        fix(fx.fake_redacted(), ["p9-9"])


def test_pages_nobody_scanned_are_scanned_before_fixing():
    doc = pymupdf.open("pdf", fx.fake_redacted())
    doc.insert_pdf(pymupdf.open("pdf", fx.fake_redacted()))
    session = Session(doc.tobytes(), **LIMITS)
    session.scan_page(1)
    answer = session.fix([])
    assert answer["removed"] == ["p1-1", "p2-1"]
    assert scan(answer["data"])["verdict"] == "clean"


def test_a_fixed_file_fixed_again_stays_the_same():
    fixed = check(covers.build(covers.HIDING["black box"]))
    _, answer = fix(fixed)
    assert (answer["data"], answer["removed"], answer["manual"]) == (None, [], [])
