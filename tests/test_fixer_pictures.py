"""Every way in which a file can name the picture of a page once more. The part of it
under the box must be gone from the whole file, or the answer has to say where it still
is, or there is no new file.

The picture is noise, so its rows are found again in any stream, whatever names it.
"""

import random
import zlib

import pymupdf
import pytest
from fixtures.timing import assert_growth
from test_fixer import fix, scan

from trueredact.core import fixer, pictures

WIDE, HIGH = 400, 300
_noise = random.Random(7)
NOISE = bytes(_noise.randrange(256) for _ in range(WIDE * HIGH))
SECRET = NOISE[40 * WIDE + 60 : 40 * WIDE + 90]
"""A piece of a row under the box."""
KEPT = NOISE[200 * WIDE + 10 : 200 * WIDE + 40]


def stream(entries, data):
    return b"<<%b/Length %d>>stream\n%b\nendstream" % (entries, len(data), data)


def picture(data=NOISE, more=b"", packed=True):
    entries = (
        b"/Type/XObject/Subtype/Image/Width 400/Height 300/BitsPerComponent 8"
        b"/ColorSpace/DeviceGray" + more
    )
    if packed:
        return stream(entries + b"/Filter/FlateDecode", zlib.compress(data))
    return stream(entries, data)


def form(content, resources=b"<</XObject<</Im 20 0 R>>>>", more=b""):
    entries = b"/Type/XObject/Subtype/Form/BBox[0 0 400 300]/Resources" + resources
    return stream(entries + more, content)


PAINT = b"q 400 0 0 300 0 0 cm /Im Do Q\n"
HIDDEN = b"BT 3 Tr /F 12 Tf 50 250 Td (Mary Jones) Tj ET 0 g 40 240 130 30 re f\n"
OTHER = b"BT /F 12 Tf 50 100 Td (Second page) Tj ET\n"
INLINE = (
    b"q 400 0 0 300 0 0 cm BI /W 400 /H 300 /BPC 8 /CS /G /F /AHx ID "
    + NOISE.hex().encode()
    + b"> EI Q\n"
)


def pages(first, second=OTHER, xobject=b"/Im 20 0 R", res=b"", more=None, page=b""):
    """Two pages that share their resources."""
    objects = {
        1: b"<</Type/Catalog/Pages 2 0 R>>",
        2: b"<</Type/Pages/Kids[3 0 R 6 0 R]/Count 2/MediaBox[0 0 400 300]"
        b"/Resources 7 0 R>>",
        3: b"<</Type/Page/Parent 2 0 R/Contents 4 0 R%b>>" % page,
        4: stream(b"", first),
        5: b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
        6: b"<</Type/Page/Parent 2 0 R/Contents 8 0 R>>",
        7: b"<</Font<</F 5 0 R>>/XObject<<%b>>%b>>" % (xobject, res),
        8: stream(b"", second),
        20: picture(),
    } | (more or {})
    out, places = b"%PDF-1.7\n", {}
    for number, body in objects.items():
        places[number] = len(out)
        out += b"%d 0 obj\n%b\nendobj\n" % (number, body)
    table = b"xref\n0 1\n0000000000 65535 f \n"
    for number in sorted(places):
        table += b"%d 1\n%010d 00000 n \n" % (number, places[number])
    end = b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n"
    return out + table + end % (max(places) + 1, len(out))


def holding(data, piece):
    """Objects that have this piece of the picture, packed or not."""
    doc = pymupdf.open("pdf", data)
    found = []
    for xref in range(1, doc.xref_length()):
        if doc.xref_is_stream(xref):
            held = doc.xref_stream(xref) or b""
            if piece in held or piece.hex().encode() in held.lower():
                found.append(xref)
    return found


def looks_the_same(before, after):
    """Page 2, but for the last bit of a shade."""
    a, b = (pymupdf.open("pdf", d)[1].get_pixmap().samples for d in (before, after))
    return max(abs(x - y) for x, y in zip(a, b, strict=True)) < 3


GONE = {
    "shared resources": pages(PAINT + HIDDEN),
    "shared resources and another picture": pages(
        PAINT + HIDDEN,
        PAINT.replace(b"/Im", b"/Jm"),
        b"/Im 20 0 R/Jm 21 0 R",
        more={21: picture(bytes(WIDE * HIGH))},
    ),
    "a name in codes": pages(PAINT.replace(b"/Im", b"/#49m") + HIDDEN),
    "a drawing nobody else shows": pages(
        b"/Fm Do " + HIDDEN, xobject=b"/Fm 21 0 R", more={21: form(PAINT)}
    ),
    "a drawing in a drawing": pages(
        b"/Fm Do " + HIDDEN,
        xobject=b"/Fm 22 0 R",
        more={
            21: form(PAINT),
            22: form(b"/Fm Do", b"<</XObject<</Fm 21 0 R>>>>"),
        },
    ),
    "named by the catalog": pages(
        PAINT + HIDDEN, more={1: b"<</Type/Catalog/Pages 2 0 R/Kept[20 0 R]>>"}
    ),
    "a second object with the same data": pages(
        PAINT + HIDDEN,
        more={1: b"<</Type/Catalog/Pages 2 0 R/Kept[21 0 R]>>", 21: picture()},
    ),
    "a larger version": pages(
        PAINT + HIDDEN,
        more={
            1: b"<</Type/Catalog/Pages 2 0 R/Kept[21 0 R]>>",
            20: picture(more=b"/Alternates[<</Image 21 0 R>>]"),
            21: picture(NOISE + bytes(WIDE * HIGH)).replace(b"ht 300", b"ht 600"),
        },
    ),
    "the small picture of the page": pages(
        PAINT + HIDDEN,
        page=b"/Thumb 21 0 R",
        more={
            1: b"<</Type/Catalog/Pages 2 0 R/Kept[21 0 R]>>",
            21: picture(NOISE + bytes(WIDE * HIGH)).replace(b"ht 300", b"ht 600"),
        },
    ),
    "a mask that has the words": pages(
        PAINT + HIDDEN,
        xobject=b"/Im 21 0 R/Mask 20 0 R",
        more={21: picture(bytes(WIDE * HIGH), b"/SMask 20 0 R")},
    ),
    "not packed": pages(PAINT + HIDDEN, more={20: picture(packed=False)}),
    "in the content": pages(INLINE + HIDDEN, xobject=b""),
    "in the content of a drawing named twice": pages(
        b"/Fm Do " + HIDDEN, xobject=b"/Fm 21 0 R", more={21: form(INLINE, b"<<>>")}
    ),
}


@pytest.mark.parametrize("way", GONE)
def test_the_old_picture_is_gone_from_the_whole_file(way):
    data = GONE[way]
    assert holding(data, SECRET)
    _, answer = fix(data)
    assert answer["ok"], (answer["manual"], answer["reason"])
    assert holding(answer["data"], SECRET) == []
    assert holding(answer["data"], KEPT) or "in the content" in way
    assert answer["pictures"] == [] and "picture" not in answer["left"]
    assert looks_the_same(data, answer["data"]), "the other page looks as it did"


SHOWN = {
    "the picture itself": (pages(PAINT + HIDDEN, PAINT), [2]),
    "a drawing": (
        pages(
            b"/Fm Do " + HIDDEN,
            b"/Fm Do",
            b"/Fm 21 0 R",
            more={21: form(PAINT)},
        ),
        [2],
    ),
    "a second object": (
        pages(
            PAINT + HIDDEN,
            PAINT.replace(b"/Im", b"/Jm"),
            b"/Im 20 0 R/Jm 21 0 R",
            more={21: picture()},
        ),
        [2],
    ),
    "a pattern": (
        pages(
            PAINT + HIDDEN,
            b"/Pattern cs /P scn 0 0 400 300 re f",
            res=b"/Pattern<</P 21 0 R>>",
            more={
                21: form(
                    PAINT,
                    more=b"/PatternType 1/PaintType 1/TilingType 1/XStep 400/YStep 300",
                )
            },
        ),
        [2],
    ),
    "the same page": (
        pages(PAINT + HIDDEN + b"q .1 0 0 .1 300 9 cm " + PAINT + b"Q"),
        [1],
    ),
    "in the content": (
        pages(
            b"/Fm Do " + HIDDEN,
            b"/Fm Do",
            b"/Fm 21 0 R",
            more={21: form(INLINE, b"<<>>")},
        ),
        [2],
    ),
    "a comment": (
        pages(
            PAINT + HIDDEN,
            more={
                6: b"<</Type/Page/Parent 2 0 R/Contents 8 0 R/Annots[22 0 R]>>",
                22: b"<</Type/Annot/Subtype/Stamp/Rect[0 0 400 300]/F 4"
                b"/AP<</N 21 0 R>>>>",
                21: form(PAINT),
            },
        ),
        [2],
    ),
}


@pytest.mark.parametrize("way", SHOWN)
def test_a_picture_another_place_shows_stays_there_and_is_told(way):
    data, told = SHOWN[way]
    _, answer = fix(data)
    assert answer["ok"], (answer["manual"], answer["reason"])
    assert looks_the_same(data, answer["data"]), "nobody loses a picture"
    assert answer["pictures"] == told
    assert "picture" in answer["left"]


def pattern(size):
    more = b"/PatternType 1/PaintType 1/TilingType 1/XStep %d/YStep %d" % size
    return pages(
        b"/Pattern cs /P scn 0 0 400 300 re f " + HIDDEN,
        xobject=b"",
        res=b"/Pattern<</P 21 0 R>>",
        more={21: form(PAINT, more=more)},
    )


NOT_BLANKED = {
    "a pattern": pattern((400, 300)),
    "a mask of everything painted": pages(
        b"q /G gs 1 0 0 rg 0 0 400 300 re f Q " + HIDDEN,
        res=b"/ExtGState<</G<</SMask<</S/Luminosity/G 21 0 R>>>>>>",
        more={21: form(PAINT, more=b"/Group<</S/Transparency/CS/DeviceGray>>")},
    ),
}


@pytest.mark.parametrize("way", NOT_BLANKED)
def test_a_picture_that_cannot_be_blanked_means_no_new_file(way):
    _, answer = fix(NOT_BLANKED[way])
    if answer["data"] is None:
        assert answer["manual"] == ["p1-1"] and not answer["ok"]
    else:
        assert holding(answer["data"], SECRET) == []


def test_the_check_does_not_trust_the_removal(monkeypatch):
    """With the removal switched off, no old picture gets through."""
    monkeypatch.setattr(fixer, "forget", lambda *_: {})
    drawing = "in the content of a drawing named twice"
    for way in (
        *("shared resources", "not packed", "a mask that has the words"),
        *("a second object with the same data", drawing),
    ):
        _, answer = fix(GONE[way])
        assert answer["data"] is None and answer["manual"] == ["p1-1"], way
        assert "picture" in answer["reason"]
    monkeypatch.undo()
    monkeypatch.setattr(fixer, "_blank_pictures", lambda doc, page, areas: page)
    _, answer = fix(GONE["shared resources"])
    assert answer["data"] is None and answer["manual"] == ["p1-1"]


@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_turned_pages(turn):
    data = pages(PAINT + HIDDEN, page=b"/Rotate %d" % turn)
    _, answer = fix(data)
    assert answer["ok"], (answer["manual"], answer["reason"])
    assert holding(answer["data"], SECRET) == []


@pytest.mark.parametrize(
    "matrix", ["1 0 0 1 0 0", "-1 0 0 -1 400 300", "0 .75 -1.333 0 400 0"]
)
def test_what_is_left_of_a_tilted_picture_is_seen(matrix):
    """An even part and an uneven one, for a picture laid on the page in any way."""
    grey = bytearray(b"\x80" * (WIDE * HIGH))
    for y in range(100, 200):
        grey[y * WIDE + 100 : y * WIDE + 300] = NOISE[y * WIDE + 100 : y * WIDE + 300]
    data = pages(matrix.encode() + b" cm " + PAINT, more={20: picture(bytes(grey))})
    page = pymupdf.open("pdf", data)[0]
    middle = [(180.0, 130.0, 220.0, 170.0)]
    corner = [(5.0, 5.0, 60.0, 40.0)]
    assert pictures.shows_below(page, middle) == (True, False)
    assert pictures.shows_below(page, corner) == (False, False)


def test_a_background_that_repeats_is_no_reason_to_refuse():
    small = b"q 20 0 0 20 0 0 cm /Im Do Q"
    more = b"/PatternType 1/PaintType 1/TilingType 1/XStep 20/YStep 20"
    data = pages(
        b"/Pattern cs /P scn 0 0 400 300 re f " + HIDDEN,
        xobject=b"",
        res=b"/Pattern<</P 21 0 R>>",
        more={21: form(small, more=more)},
    )
    assert scan(data)["verdict"] == "leak"
    _, answer = fix(data)
    assert answer["ok"] and answer["pictures"] == []


def test_looking_for_pictures_takes_time_with_the_number_of_pages():
    import time

    def cost(count):
        doc = pymupdf.open("pdf", pages(PAINT + HIDDEN))
        doc.xref_set_key(doc[0].xref, "Contents", "8 0 R")
        for _ in range(count):
            page = doc.new_page(width=400, height=300)
            doc.xref_set_key(page.xref, "Resources", "7 0 R")
        started = time.process_time()
        old = pictures.Blanked({20})
        assert pictures.forget(doc, old, range(1, doc.xref_length())) == {}
        return time.process_time() - started

    assert_growth(cost, 100, 400, 6, 0.3)
