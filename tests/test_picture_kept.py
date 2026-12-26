"""A scan with recognised words, and every kind of cover over a name in it.

The words are easy to take out. The picture below the cover has the name as well, and
other programs take it out of the file without the cover.
"""

import pymupdf
import pytest
from test_pictures_over import NAME, PLACE, WHITE, picture, written

from trueredact.core import fixer
from trueredact.session import Session

HIGH = 300
X0, Y0, X1, Y1 = PLACE + (-2, -1, 2, 1)
RECT = f"{X0:.2f} {HIGH - Y1:.2f} {X1 - X0:.2f} {Y1 - Y0:.2f} re"


def lines(width, step):
    rows = int((Y1 - Y0) / step) + 1
    level = [HIGH - Y1 + i * step for i in range(rows)]
    drawn = " ".join(f"{X0:.2f} {y:.2f} m {X1:.2f} {y:.2f} l S" for y in level)
    return f"{width} w 0 G {drawn}"


COVERS = {
    "a box": f"0 g {RECT} f",
    "a gradient": f"{RECT} W n /Sh sh",
    "a pattern of dots": f"/Pattern cs /P scn {RECT} f",
    "thin lines": lines(0.6, 0.5),
    "lines of two points": lines(2, 1),
    "a box after empty paths": f"0 g {RECT} f",
}
KEPT = "Monday"
SHADE = (
    "<</ShadingType 2/ColorSpace/DeviceGray/Coords[0 0 400 0]/Extend[true true]"
    "/Function<</FunctionType 2/Domain[0 1]/C0[0]/C1[0.1]/N 1>>>>"
)
DOTS = (
    "<</PatternType 1/PaintType 1/TilingType 1/BBox[0 0 4 4]/XStep 4/YStep 4"
    "/Resources<<>>>>"
)


def covered_scan(cover, turn=0, crop=None):
    """The page as a scanner leaves it, with something painted over the name."""
    paint = COVERS.get(cover, "")
    scan = written()[0].get_pixmap(matrix=pymupdf.Matrix(3, 3))
    doc = written(3)
    page = doc[0]
    page.insert_image(page.rect, pixmap=scan, overlay=False)
    dots = doc.get_new_xref()
    doc.update_object(dots, DOTS)
    doc.update_stream(dots, b"0 g -1 -1 6 6 re f 0.2 g 1 1 1 1 re f")
    held = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
    doc.xref_set_key(held, "Shading", f"<</Sh {SHADE}>>")
    doc.xref_set_key(held, "Pattern", f"<</P {dots} 0 R>>")
    over = doc.get_new_xref()
    doc.update_object(over, "<<>>")
    doc.update_stream(over, f"q {paint} Q".encode())
    streams = [*page.get_contents(), over]
    if cover == "a box after empty paths":
        empty = doc.get_new_xref()
        doc.update_object(empty, "<<>>")
        doc.update_stream(empty, b"0 0 m f 9 9 m S " * 9)
        streams.insert(0, empty)
    streams = " ".join(f"{x} 0 R" for x in streams)
    doc.xref_set_key(page.xref, "Contents", f"[{streams}]")
    if crop:
        page.set_cropbox(pymupdf.Rect(crop))
    page.set_rotation(turn)
    return doc.tobytes()


def contrast(data, place):
    """How much the pictures of the file show there, taken out as they are."""
    doc = pymupdf.open("pdf", data)
    most = 0
    for xref, *_ in doc[0].get_images():
        pixmap = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.Pixmap(doc, xref))
        if pixmap.width < 1000:
            continue
        part = [
            pixmap.pixel(x, y)[0]
            for x in range(int(place[0] * 3) + 1, int(place[2] * 3))
            for y in range(int(place[1] * 3) + 1, int(place[3] * 3))
        ]
        most = max(most, max(part) - min(part))
    return most


def fix(data, include=()):
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    session.scan_page(1)
    return session.result(), session.fix(list(include))


@pytest.mark.parametrize("turn", [0, 90])
@pytest.mark.parametrize("cover", COVERS)
def test_the_scan_below_any_cover_loses_the_name(cover, turn):
    data = covered_scan(cover, turn)
    assert contrast(data, PLACE) > 200
    result, fixed = fix(data)
    hidden = " ".join(f["text"] for f in result["findings"] if f["verdict"] == "leak")
    assert hidden == NAME
    assert fixed["ok"], (fixed["manual"], fixed["reason"])
    assert contrast(fixed["data"], PLACE) < 10
    others = (PLACE[2] + 6, PLACE[1], PLACE[2] + 60, PLACE[3])
    assert contrast(fixed["data"], others) > 200  # the words beside it are still there
    said = pymupdf.open("pdf", fixed["data"])[0].get_text()
    assert KEPT in said and "Priya" not in said and "kumar" not in said


@pytest.mark.parametrize("cover", COVERS)
def test_no_copy_is_finished_while_the_scan_still_shows_the_name(cover, monkeypatch):
    """The check does not depend on what the removal planned."""
    monkeypatch.setattr(fixer, "_blank_pictures", lambda doc, page, *_: page)
    _, fixed = fix(covered_scan(cover))
    assert not fixed["ok"] and fixed["manual"]


def test_a_name_cut_off_the_page_goes_from_the_scan_too():
    data = covered_scan("", crop=(0, 112, 420, 300))
    result, _ = fix(data)
    told = [f["id"] for f in result["findings"]]
    assert "Priya" in " ".join(f["text"] for f in result["findings"])
    _, fixed = fix(data, told)
    assert not fixed["ok"] or contrast(fixed["data"], PLACE) < 10


def test_a_picture_the_reader_sees_is_not_touched():
    """White words nobody sees on a photo of something else, with a frame around all."""
    doc = pymupdf.open()
    page = doc.new_page(width=420, height=300)
    photo = picture(1260, 900, lambda x, y: WHITE if x < 700 else (x % 256, 0, y % 256))
    page.insert_image(page.rect, pixmap=photo)
    page.insert_text((50, 100), NAME, color=(1, 1, 1))
    page.draw_rect(page.rect + (5, 5, -5, -5), color=(0, 0, 0), width=3)
    data = doc.tobytes()
    result, fixed = fix(data)
    assert [f["verdict"] for f in result["findings"]] == ["leak"]
    assert fixed["ok"]
    before, after = (
        pymupdf.open("pdf", d)[0].get_pixmap() for d in (data, fixed["data"])
    )
    assert before.samples == after.samples


@pytest.mark.parametrize("width", [0.1, 0.3])
def test_a_hatch_that_only_some_programs_draw_solid_is_undecided(width, monkeypatch):
    monkeypatch.setitem(COVERS, "a hatch", lines(width, 0.5))
    data = covered_scan("a hatch")
    result, _ = fix(data)
    assert [(f["verdict"], f["text"]) for f in result["findings"]] == [
        ("uncertain", NAME)
    ]
    _, fixed = fix(data, ["p1-1"])
    assert fixed["ok"] and contrast(fixed["data"], PLACE) < 10


@pytest.mark.parametrize("line", ["1 w 180 200 m 280 200 l S", f"1 w {RECT} S"])
def test_a_line_through_a_name_or_around_it_hides_nothing(line, monkeypatch):
    monkeypatch.setitem(COVERS, "a line", f"0 G {line}")
    assert fix(covered_scan("a line"))[0]["findings"] == []
