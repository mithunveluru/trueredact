"""Names under pictures that have edges, colours or dust of their own.

A picture over text often shows the same text, as every scan with recognised words does.
Something to see at the spot of a letter is still no proof that it is that letter.
"""

import random
import sys
from math import sin

import pymupdf
import pytest

from trueredact.core import extractor
from trueredact.core.extractor import extract_page
from trueredact.core.fixer import _left_beside
from trueredact.core.models import CoveredSpan, Finding, Verdict
from trueredact.session import Session

NAME = "Priya Nandakumar"
LINES = [
    "Minutes of the residents meeting in March",
    f"The complaint was filed by {NAME} on Monday",
    "All prices include tax and delivery to the door",
    "The next meeting is planned for the second week of May",
    "Please send questions to the office before Friday noon",
]
SIZE, LEFT, TOP, STEP = 11, 50, 80, 24
FONT = pymupdf.Font("helv")
BLUE, SUN, WHITE = (26, 77, 122), (240, 180, 41), (255, 255, 255)


def spot(line, words):
    start = LEFT + FONT.text_length(LINES[line].split(words)[0], SIZE)
    base = TOP + line * STEP
    return pymupdf.Rect(
        start, base - 9, start + FONT.text_length(words, SIZE), base + 3
    )


PLACE = spot(1, NAME)


def written(mode=0, size=SIZE):
    doc = pymupdf.open()
    page = doc.new_page(width=420, height=300)
    for number, line in enumerate(LINES):
        at = (LEFT, TOP + number * STEP)
        page.insert_text(at, line, fontsize=size, render_mode=mode)
    return doc


def picture(width, height, colour):
    """Rows of dots from a function that gives the colour of each."""
    dots = bytes(v for y in range(height) for x in range(width) for v in colour(x, y))
    return pymupdf.Pixmap(pymupdf.csRGB, width, height, dots, False)


def logo(x, y):
    if (x - 45) ** 2 + (y - 34) ** 2 < 26**2:
        return SUN
    return WHITE if x > 90 and y > 34 else BLUE


DUST = random.Random(7)


def noise(x, y):
    return tuple(DUST.randrange(256) for _ in range(3))


def covered(colour, wide=200, high=44, grow=4):
    doc = written()
    box = PLACE + (-grow, -grow, grow, grow)
    doc[0].insert_image(box, pixmap=picture(wide, high, colour), keep_proportion=False)
    return doc.tobytes()


def scanned(change, size=SIZE, under=False):
    """A scan of the page, changed dot by dot, with its recognised words."""
    zoom = 3
    pixmap = written()[0].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
    box = pymupdf.IRect(*(round(v * zoom) for v in PLACE + (-2, -1, 2, 1)))
    change(pixmap, box)
    doc = written(3, size)
    doc[0].insert_image(doc[0].rect, pixmap=pixmap, overlay=under)
    return doc.tobytes()


def black(pixmap, box):
    pixmap.set_rect(box, (10, 10, 10))


def scan(data):
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    session.scan_page(1)
    return session, session.result()["findings"]


def leaks(data):
    found = scan(data)[1]
    return " ".join(f["text"] for f in found if f["verdict"] == "leak")


def told(data):
    return " ".join(f["text"] for f in scan(data)[1])


def assert_gone(data):
    """The new file has neither word, or nobody calls it finished."""
    session, _ = scan(data)
    fixed = session.fix([])
    text = pymupdf.open("pdf", fixed["data"])[0].get_text() if fixed["data"] else NAME
    left = [word for word in NAME.split() if word[:3] in text or word[-3:] in text]
    assert not (fixed["ok"] and left), left
    return fixed


def test_a_logo_hides_the_whole_name():
    data = covered(logo)
    assert leaks(data) == NAME
    assert assert_gone(data)["ok"]


@pytest.mark.parametrize("shift", range(0, 100, 20))
def test_an_edge_in_the_picture_is_no_letter(shift):
    data = covered(lambda x, y: SUN if x + y / 2 < 40 + shift else BLUE)
    assert leaks(data) == NAME
    assert assert_gone(data)["ok"]


def test_a_picture_full_of_details_stays_uncertain():
    data = covered(noise)
    assert [f["verdict"] for f in scan(data)[1]] == ["uncertain"]
    assert told(data) == NAME


def test_no_part_of_a_name_stays_under_the_same_picture():
    """Flat over the first word, full of details over the second."""
    data = covered(lambda x, y: BLUE if x < 80 else noise(x, y))
    assert NAME.split()[0] in leaks(data)
    assert set(NAME.split()) <= set(told(data).split())
    assert_gone(data)


def test_a_stamp_with_words_of_its_own():
    words = pymupdf.open().new_page(width=100, height=22)
    words.draw_rect(words.rect, fill=(0.7, 0.1, 0.1))
    words.insert_text((6, 16), "CONFIDENTIAL", fontsize=12, color=(1, 1, 1))
    pixmap = words.get_pixmap(matrix=pymupdf.Matrix(3, 3))
    doc = written()
    doc[0].insert_image(PLACE + (-4, -4, 4, 4), pixmap=pixmap, keep_proportion=False)
    data = doc.tobytes()
    assert set(NAME.split()) <= set(told(data).split())
    assert_gone(data)


@pytest.mark.parametrize("under", [False, True])
def test_a_clean_scan_stays_clean(under):
    data = scanned(lambda pixmap, box: None, under=under)
    assert scan(data)[1] == []


def test_recognised_words_that_sit_loosely_stay_clean():
    assert scan(scanned(lambda pixmap, box: None, size=10.8))[1] == []


@pytest.mark.parametrize("dust", range(8))
def test_dust_in_a_blackened_scan_is_no_letter(dust):
    def change(pixmap, box):
        black(pixmap, box)
        seed = random.Random(dust)
        for _ in range(6):
            x, y = seed.randrange(box.x0, box.x1), seed.randrange(box.y0, box.y1)
            pixmap.set_pixel(x, y, (230, 230, 230))

    data = scanned(change)
    assert leaks(data) == NAME
    assert assert_gone(data)["ok"]


def test_a_blackened_scan_with_a_label_is_not_clean():
    def change(pixmap, box):
        label = pymupdf.open().new_page(width=box.width / 3, height=box.height / 3)
        label.draw_rect(label.rect, fill=(0, 0, 0))
        label.insert_text((12, 11), "REDACTED", fontsize=10, color=(1, 1, 1))
        over = label.get_pixmap(matrix=pymupdf.Matrix(3, 3))
        for y in range(min(over.height, box.height)):
            for x in range(min(over.width, box.width)):
                pixmap.set_pixel(box.x0 + x, box.y0 + y, over.pixel(x, y))

    data = scanned(change)
    assert set(NAME.split()) <= set(told(data).split())
    assert_gone(data)


@pytest.mark.parametrize("step", [5, 8, 12])
def test_a_hatched_scan_is_not_clean(step):
    def change(pixmap, box):
        for y in range(box.y0, box.y1):
            for x in range(box.x0, box.x1):
                on = (x + y) % step < step / 2
                pixmap.set_pixel(x, y, (10, 10, 10) if on else WHITE)

    data = scanned(change)
    assert set(NAME.split()) <= set(told(data).split())


def test_only_the_blackened_half_of_a_word():
    def change(pixmap, box):
        half = spot(1, NAME[: NAME.index("kumar")])
        black(pixmap, pymupdf.IRect(box.x0, box.y0, round(half.x1 * 3), box.y1))

    data = scanned(change)
    found = leaks(data)
    assert found.startswith("Priya Nanda") and "mar" not in found


def left_after(data, removed):
    """What the check of a new file says if only these words had been found."""
    page = pymupdf.open("pdf", data)[0]
    place = CoveredSpan(removed, tuple(spot(1, removed)), 1.0, 0, 0)
    finding = Finding(1, Verdict.FAKE_REDACTION, "", covered=(place,))
    content = extract_page(page, 1)
    itself = {
        n
        for span in content.spans
        for char in span.chars
        if place.bbox[0] <= (char.bbox[0] + char.bbox[2]) / 2 <= place.bbox[2]
        and place.bbox[1] <= char.origin[1] <= place.bbox[3]
        for n in char.glyphs
    }
    return len(_left_beside(content, [finding], []) - itself)


def test_the_check_of_a_fix_sees_a_rest_beside_the_removed_word():
    assert left_after(covered(logo), "Priya") == len("Nandakumar")
    assert left_after(covered(noise), "Priya") == len("Nandakumar")
    assert left_after(scanned(black), "Priya") == len("Nandakumar")


def test_the_check_of_a_fix_accepts_what_a_scan_shows():
    def change(pixmap, box):
        first = spot(1, "Priya")
        black(pixmap, pymupdf.IRect(*(round(v * 3) for v in first)))

    data = scanned(change)
    assert left_after(data, "Priya") == 0
    assert leaks(data) == "Priya"
    fixed = scan(data)[0].fix([])
    text = pymupdf.open("pdf", fixed["data"])[0].get_text()
    assert fixed["ok"] and "Priya" not in text and "Nandakumar" in text


def test_thin_letters_beside_a_box_are_still_there(monkeypatch):
    """The letters of `ill` fill their own boxes, which look as flat as a black box."""

    def change(pixmap, box):
        black(pixmap, pymupdf.IRect(*(round(v * 3) for v in spot(1, "filed"))))

    text = "The complaint was filed illicitly by William Hill on Monday"
    monkeypatch.setattr(sys.modules[__name__], "LINES", [LINES[0], text, *LINES[2:]])
    assert leaks(scanned(change)) == "filed"


def test_a_scribble_over_a_name_in_a_scan_is_not_clean():
    def change(pixmap, box):
        for step in range(260):
            x = box.x0 + 3 + (box.width - 7) * step // 260
            y = (box.y0 + box.y1) // 2 + int((box.height / 2 - 4) * sin(step / 3.1))
            pixmap.set_rect(pymupdf.IRect(x - 3, y - 3, x + 4, y + 4), (15, 15, 60))

    assert set(NAME.split()) <= set(told(scanned(change)).split())


def test_a_pixelated_name_in_a_scan_is_not_clean():
    def change(pixmap, box):
        for y in range(box.y0, box.y1, 9):
            for x in range(box.x0, box.x1, 9):
                tile = pymupdf.IRect(x, y, min(x + 9, box.x1), min(y + 9, box.y1))
                dots = [
                    pixmap.pixel(i, j)[0]
                    for i in range(tile.x0, tile.x1)
                    for j in range(tile.y0, tile.y1)
                ]
                pixmap.set_rect(tile, (sum(dots) // len(dots),) * 3)

    assert set(NAME.split()) <= set(told(scanned(change)).split())


def test_a_name_in_white_on_black_in_a_scan_is_fine():
    def change(pixmap, box):
        for y in range(box.y0, box.y1):
            for x in range(box.x0, box.x1):
                pixmap.set_pixel(x, y, tuple(255 - v for v in pixmap.pixel(x, y)))

    assert scan(scanned(change))[1] == []


@pytest.mark.parametrize(("name", "verdict"), [("Li Wu", "leak"), ("Li", "uncertain")])
def test_a_very_short_name_in_a_blackened_scan(monkeypatch, name, verdict):
    text = f"The complaint was filed by {name} on Monday"
    monkeypatch.setattr(sys.modules[__name__], "LINES", [LINES[0], text, *LINES[2:]])

    def change(pixmap, box):
        place = spot(1, name) + (-1, -1, 1, 1)
        black(pixmap, pymupdf.IRect(*(round(v * 3) for v in place)))

    found = scan(scanned(change))[1]
    assert [(f["verdict"], f["text"]) for f in found] == [(verdict, name)]


def recognised(change, lines=(0, 1, 2, 3, 4)):
    """Like `scanned`, but with the kind of font that recognition programs write: every
    letter is half as wide as high and has no shape."""
    pixmap = written()[0].get_pixmap(matrix=pymupdf.Matrix(3, 3))
    change(pixmap, pymupdf.IRect(*(round(v * 3) for v in PLACE + (-2, -1, 2, 1))))
    doc = pymupdf.open()
    page = doc.new_page(width=420, height=300)
    page.insert_image(page.rect, pixmap=pixmap)
    font, empty, table, text = (doc.get_new_xref() for _ in range(4))
    for xref in (empty, table, text):
        doc.update_object(xref, "<<>>")
    codes = range(32, 127)
    names = " ".join(f"/g{n}" for n in codes)
    shapes = " ".join(f"/g{n} {empty} 0 R" for n in codes)
    doc.update_object(
        font,
        "<</Type/Font/Subtype/Type3/FontBBox[0 0 500 1000]/FontMatrix[.001 0 0 .001 0 0]"
        f"/FirstChar 32/LastChar 126/Widths[{'500 ' * 95}]/CharProcs<<{shapes}>>"
        f"/Encoding<</Type/Encoding/Differences[32 {names}]>>/ToUnicode {table} 0 R>>",
    )
    doc.update_stream(empty, b"500 0 d0")
    pairs = "\n".join(f"<{n:02x}> <{n:04x}>" for n in codes)
    doc.update_stream(
        table,
        f"begincmap 1 begincodespacerange <00> <ff> endcodespacerange 95 beginbfchar\n"
        f"{pairs}\nendbfchar endcmap".encode(),
    )
    words = [
        f"BT /G 11 Tf 3 Tr {100 * (x1 - x0) / (len(word) * 5.5)} Tz "
        f"1 0 0 1 {x0} {303 - y1} Tm ({word}) Tj ET"
        for x0, _, x1, y1, word, *_ in written()[0].get_text("words")
        if round((y1 - TOP) / STEP) in lines
    ]
    doc.update_stream(text, "\n".join(words).encode())
    paint = " ".join(f"{xref} 0 R" for xref in (*page.get_contents(), text))
    doc.xref_set_key(page.xref, "Contents", f"[{paint}]")
    kind, value = doc.xref_get_key(page.xref, "Resources")
    at = int(value.split()[0]) if kind == "xref" else page.xref
    doc.xref_set_key(
        at, "Font" if at != page.xref else "Resources/Font", f"<</G {font} 0 R>>"
    )
    return doc.tobytes()


def by_dot(value):
    """Paints the box, dot by dot."""

    def change(pixmap, box):
        for y in range(box.y0, box.y1):
            for x in range(box.x0, box.x1):
                pixmap.set_pixel(x, y, (value(x, y),) * 3)

    return change


DOTS = random.Random(5)
FILLED = {
    "bars": lambda x, y: 20 if x // 4 % 2 else 235,
    "lines": lambda x, y: 20 if y % 6 < 4 else 235,
    "dots": lambda x, y: 20 if (x % 7 - 3) ** 2 + (y % 7 - 3) ** 2 < 7 else 235,
    "grey noise": lambda x, y: DOTS.randrange(90, 170),
    "black with dust": lambda x, y: 240 if DOTS.random() < 0.03 else 5,
}


@pytest.mark.parametrize("filled", FILLED)
def test_a_covered_name_in_a_font_without_shapes_is_not_clean(filled):
    data = recognised(by_dot(FILLED[filled]))
    assert set(NAME.split()) <= set(told(data).split())
    assert_gone(data)


@pytest.mark.parametrize("filled", FILLED)
def test_too_few_recognised_words_to_compare_are_not_clean(filled):
    """Nobody knows how words usually look on a page with a handful of them."""
    data = recognised(by_dot(FILLED[filled]), lines=[1])
    assert set(NAME.split()) <= set(told(data).split())
    assert_gone(data)


def test_a_few_recognised_words_with_shapes_stay_clean():
    doc = written(3)
    pixmap = written()[0].get_pixmap(matrix=pymupdf.Matrix(3, 3))
    doc[0].add_redact_annot(pymupdf.Rect(0, TOP + 10, 420, 300))
    doc[0].apply_redactions()
    doc[0].insert_image(doc[0].rect, pixmap=pixmap, overlay=False)
    assert scan(doc.tobytes())[1] == []


def test_a_scan_with_a_font_without_shapes_stays_clean():
    assert scan(recognised(lambda pixmap, box: None))[1] == []
    assert leaks(recognised(black)) == NAME
    assert told(recognised(black)) == NAME


def test_the_rest_of_a_name_under_something_else_is_not_forgotten():
    """Half of the name is under a black box and leaks. The other half is under bars that
    leave the scan unsure. Without the second half the file is not finished."""
    page = (doc := written())[0]
    split = spot(1, "Priya Nan").x1
    left = pymupdf.Rect(PLACE.x0 - 3, PLACE.y0 - 3, split, PLACE.y1 + 3)
    right = pymupdf.Rect(split, PLACE.y0 - 3, PLACE.x1 + 3, PLACE.y1 + 3)
    page.draw_rect(left, fill=(0, 0, 0), color=None)
    bars = picture(200, 44, lambda x, y: (200, 20, 20) if x // 4 % 2 else WHITE)
    page.insert_image(right, pixmap=bars, keep_proportion=False)
    data = doc.tobytes()
    assert leaks(data) == "Priya Nan"
    assert "dakumar" in told(data)
    assert not scan(data)[0].fix([])["ok"]
    session, found = scan(data)
    fixed = session.fix([f["id"] for f in found])
    assert fixed["ok"]
    assert "kumar" not in pymupdf.open("pdf", fixed["data"])[0].get_text()


def darkness(data):
    """How much the pictures of the file themselves show at the place of the name."""
    doc = pymupdf.open("pdf", data)
    most = 0
    for info in doc[0].get_image_info(xrefs=True):
        pixmap = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.Pixmap(doc, info["xref"]))
        if pixmap.width < 1000:
            continue  # the cover
        x0, y0, x1, y1 = (round(v * 3) for v in PLACE)
        dots = [pixmap.pixel(x, y)[0] for x in range(x0, x1) for y in range(y0, y1)]
        most = max(most, max(dots) - min(dots))
    return most


@pytest.mark.parametrize("cover", [lambda x, y: (0, 0, 0), lambda x, y: WHITE, logo])
def test_a_scan_below_a_picture_loses_the_name_too(cover):
    doc = pymupdf.open("pdf", scanned(lambda pixmap, box: None))
    page = doc[0]
    place = PLACE + (-3, -3, 3, 3)
    page.insert_image(place, pixmap=picture(200, 44, cover), keep_proportion=False)
    data = doc.tobytes()
    assert darkness(data) > 200
    assert leaks(data) == NAME
    fixed = assert_gone(data)
    assert fixed["ok"]
    assert darkness(fixed["data"]) < 10


@pytest.mark.parametrize("turn", [0, 90])
def test_a_black_picture_over_a_scan_stays_black(turn):
    doc = pymupdf.open("pdf", scanned(lambda pixmap, box: None))
    page = doc[0]
    place = PLACE + (-3, -3, 3, 3)
    bar = picture(200, 44, lambda x, y: (0, 0, 0))
    page.insert_image(place, pixmap=bar, keep_proportion=False)
    page.set_rotation(turn)
    data = assert_gone(doc.tobytes())["data"]
    after = pymupdf.open("pdf", data)[0]
    after.set_rotation(0)
    seen = after.get_pixmap(clip=place + (2, 2, -2, -2), colorspace=pymupdf.csGRAY)
    assert max(seen.samples) < 10


def test_the_letters_are_drawn_only_under_the_lock(monkeypatch):
    data = scanned(black)
    lock, seen = extractor._diagnostics_lock, []
    for name in ("fz_run_display_list", "ll_fz_fill_text"):
        real = getattr(pymupdf.mupdf, name)

        def watched(*args, real=real, name=name):
            seen.append((name, lock.locked()))
            return real(*args)

        monkeypatch.setattr(pymupdf.mupdf, name, watched)
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    session.scan_page(1)
    assert {name for name, _ in seen} == {"fz_run_display_list", "ll_fz_fill_text"}
    assert all(locked for _, locked in seen)
