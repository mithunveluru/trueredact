"""A page that would keep MuPDF busy for minutes or hours must never be started.

Every way a page has to ask for more work than its size shows is built here, small. For
each there is a near one that is ordinary and must stay allowed.
"""

import time

import pymupdf
import pytest

from trueredact.core.models import TOO_MUCH
from trueredact.core.workload import MAX_EFFORT, _Reader, effort, too_much
from trueredact.session import Session

BOX = b"9 9 9 9 re f "


def build(content, resources="", objects=(), annots=""):
    """One page. `@0@` stands for the first of the objects, and so on."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    numbers = [doc.get_new_xref() for _ in (*objects, 0)]

    def linked(source):
        for place, number in enumerate(numbers):
            source = source.replace(f"@{place}@", f"{number} 0 R")
        return source

    for number, (described, stream) in zip(numbers, objects, strict=False):
        doc.update_object(number, linked(described))
        if stream is not None:
            doc.update_stream(number, stream)
    doc.update_object(numbers[-1], "<<>>")
    doc.update_stream(numbers[-1], content)
    doc.xref_set_key(page.xref, "Contents", f"{numbers[-1]} 0 R")
    doc.xref_set_key(page.xref, "Resources", f"<<{linked(resources)}>>")
    if annots:
        doc.xref_set_key(page.xref, "Annots", linked(annots))
    return doc.tobytes(deflate=True)


def drawn_font(content, resources="", first=0):
    """A font (Type 3) whose letter A is a drawing."""
    return [
        (
            (
                "<</Type/Font/Subtype/Type3/FontBBox[0 0 1000 1000]/FontMatrix[.001 0 0 .001 "
                "0 0]/FirstChar 65/LastChar 65/Widths[10]/Encoding<</Type/Encoding"
                f"/Differences[65/A]>>/CharProcs<</A @{first + 1}@>>"
                f"/Resources<<{resources}>>>>"
            ),
            None,
        ),
        ("<<>>", b"1000 0 d0 " + content),
    ]


def nested(depth, first):
    """Drawings that each paint the next one ten times."""
    forms = []
    for level in range(depth):
        last = level == depth - 1
        inner = "" if last else f"/Resources<</XObject<</X @{first + level + 1}@>>>>"
        forms.append(
            (
                f"<</Type/XObject/Subtype/Form/BBox[0 0 600 800]{inner}>>",
                BOX if last else b"/X Do " * 10,
            )
        )
    return forms


F = "/Font<</F @0@>>"
LETTER = b"BT /F 10 Tf 9 9 Td (A) Tj ET"
COMPUTED = "<</FunctionType 4/Domain[0 1 0 1]/Range[0 1 0 1 0 1]>>"
ONE_INPUT = "<</FunctionType 4/Domain[0 1]/Range[0 1 0 1 0 1]>>"
LONG = b"{ " + b"dup pop " * 40_000 + b"dup dup }"


def shading(kind, function):
    where = {
        1: "/Domain[0 1 0 1]/Matrix[600 0 0 800 0 0]",
        2: "/Coords[0 0 600 800]/Extend[true true]",
        3: "/Coords[300 400 0 300 400 400]/Extend[true true]",
    }[kind]
    return f"<</ShadingType {kind}/ColorSpace/DeviceRGB{where}/Function {function}>>"


SIMPLE = "<</FunctionType 2/Domain[0 1]/C0[1 0 0]/C1[0 0 1]/N 1>>"


def tiles(step):
    return [
        (
            (
                "<</PatternType 1/PaintType 1/TilingType 1/BBox[0 0 1 1]/Resources<<>>"
                f"/XStep {step}/YStep {step}>>"
            ),
            b"0 0 .5 .5 re f",
        )
    ]


def picture(width, height, more="/ColorSpace/DeviceGray", data=b"\0"):
    return [
        (
            (
                f"<</Type/XObject/Subtype/Image/Width {width}/Height {height}"
                f"/BitsPerComponent 8{more}>>"
            ),
            data,
        )
    ]


WHOLE = b"600 0 0 800 0 0 cm "
ALPHA = "/Group<</S/Transparency/I true>>"
MASKED = "/ExtGState<</G<</SMask<</S/Luminosity/G @0@>>>>>>"

HEAVY = {
    "a letter painting nested drawings": (
        LETTER,
        F,
        [*drawn_font(b"/X Do", "/XObject<</X @2@>>"), *nested(7, 2)],
    ),
    "a font set by a graphics state": (
        b"BT /G gs 9 9 Td (A) Tj ET",
        "/ExtGState<</G<</Font[@0@ 10]>>>>",
        [*drawn_font(b"/X Do", "/XObject<</X @2@>>"), *nested(7, 2)],
    ),
    "a letter behind the data of a picture": (
        b"BI /W 1 /H 1 /BPC 8 /CS /G ID ( EI " + LETTER,
        F,
        [*drawn_font(b"/X Do", "/XObject<</X @2@>>"), *nested(7, 2)],
    ),
    "letters written as hex": (
        b"BT /F 1 Tf <" + b"41" * 3000 + b"> Tj ET",
        F,
        drawn_font(BOX * 100),
    ),
    "large letters of many fills": (
        b"BT /F 700 Tf 9 9 Td " + b"(A) Tj " * 200 + b"ET",
        F,
        drawn_font(b"9 9 700 700 re f " * 10_000),
    ),
    "a letter in a comment's own look": (
        b"",
        "",
        [
            ("<</Type/Annot/Subtype/Stamp/Rect[9 9 99 99]/F 4/AP<</N @1@>>>>", None),
            ("<</Subtype/Form/BBox[0 0 99 99]/Resources<</Font<</F @2@>>>>>>", LETTER),
            *drawn_font(b"/X Do", "/XObject<</X @4@>>", 2),
            *nested(7, 4),
        ],
        "[@0@]",
    ),
    "gradients": (
        b"/S sh " * 1000,
        f"/Shading<</S {shading(2, SIMPLE)}>>",
    ),
    "gradients with a function for every dot": (
        b"/S sh " * 200,
        f"/Shading<</S {shading(1, '@0@')}>>",
        [(COMPUTED, b"{ sin exch cos dup }")],
    ),
    "gradients as a pattern": (
        b"/Pattern cs /P scn " + b"0 0 600 800 re f " * 1000,
        f"/Pattern<</P<</PatternType 2/Shading {shading(3, SIMPLE)}>>>>",
    ),
    "a gradient with a long function": (
        b"/S sh",
        f"/Shading<</S {shading(1, '@0@')}>>",
        [(COMPUTED, LONG)],
    ),
    "a function with many inputs": (
        b"/S sh",
        f"/Shading<</S {shading(2, '@0@')}>>",
        [
            (
                (
                    f"<</FunctionType 0/Domain[{'0 1 ' * 30}]/Range[0 1 0 1 0 1]"
                    f"/Size[{'2 ' * 30}]/BitsPerSample 1>>"
                ),
                b"\0",
            )
        ],
    ),
    "colours that take long to compute": (
        b"/C cs " + b".5 scn 9 9 9 9 re f " * 20_000,
        "/ColorSpace<</C[/Separation/X/DeviceRGB @0@]>>",
        [(ONE_INPUT, LONG)],
    ),
    "a picture in such a colour": (
        WHOLE + b"/I Do",
        "/XObject<</I @0@>>",
        [
            *picture(300, 300, "/ColorSpace[/Separation/X/DeviceRGB @1@]"),
            (ONE_INPUT, LONG),
        ],
    ),
    "tiny steps between tiles": (
        b"/Pattern cs /P scn 0 0 600 800 re f",
        "/Pattern<</P @0@>>",
        tiles(0.05),
    ),
    "many shapes full of tiles": (
        b"/Pattern cs /P scn " + b"0 0 600 800 re f " * 200,
        "/Pattern<</P @0@>>",
        tiles(1),
    ),
    "a huge picture": (WHOLE + b"/I Do", "/XObject<</I @0@>>", picture(60_000, 60_000)),
    "a picture with a huge mask": (
        WHOLE + b"/I Do",
        "/XObject<</I @0@>>",
        [
            *picture(9, 9, "/ColorSpace/DeviceGray/SMask @1@"),
            *picture(60_000, 60_000),
        ],
    ),
    "a large picture painted often": (
        WHOLE + b"/I Do " * 400,
        "/XObject<</I @0@>>",
        picture(2000, 2000),
    ),
    "short dashes": (b"[.5] 0 d " + b"0 5 m 600 700 l S " * 3000,),
    "fills of the whole page": (b"0 0 600 800 re f " * 20_000,),
    "clips": (b"q 0 0 m 600 0 l 300 700 l h W n " * 2000,),
    "long zigzag lines": (b"0 0 m " + b"600 700 l 0 5 l " * 10_000 + b"S",),
    "wide zigzag clips": (
        (b"q 0 0 m " + b"600 700 l 0 5 l " * 50 + b"h W n Q ") * 300,
    ),
    "see through groups": (
        b"/X Do " * 6000,
        "/XObject<</X @0@>>",
        [(f"<</Subtype/Form/BBox[0 0 600 800]{ALPHA}>>", BOX)],
    ),
    "a mask over every step": (
        b"/G gs " + b"0 0 600 800 re f " * 600,
        MASKED,
        [(f"<</Subtype/Form/BBox[0 0 600 800]{ALPHA}>>", b"1 g 0 0 600 800 re f")],
    ),
}


@pytest.mark.parametrize("name", HEAVY)
def test_a_page_that_asks_for_too_much_is_not_started(name):
    data = build(*HEAVY[name])
    assert len(data) < 200_000
    started = time.process_time()
    session = Session(data, max_pages=9, max_bytes=5_000_000)
    entry = session.scan_page(1)
    assert [f["code"] for f in entry["findings"]] == ["limit"]
    assert session.render(1, 600) is None
    assert time.process_time() - started < 15


REFUSED = {
    "a huge picture inside the content": (
        WHOLE + b"BI /W 60000 /H 60000 /BPC 8 /CS /G /F /RL ID \x80 EI"
    ),
    "numbers without sense": (b"1e38 0 0 1e38 0 0 cm " * 3 + b"0 0 9 9 re f " * 20_000),
}


@pytest.mark.parametrize("name", REFUSED)
def test_what_mupdf_refuses_itself_is_quick_and_never_clean(name):
    started = time.process_time()
    session = Session(build(REFUSED[name]), max_pages=9, max_bytes=5_000_000)
    assert session.scan_page(1)["verdict"] != "clean"
    assert time.process_time() - started < 15


ORDINARY = {
    "a font made of drawings": (
        b"BT /F 10 Tf 9 9 Td (" + b"A" * 3000 + b") Tj ET",
        F,
        drawn_font(b"9 9 700 700 re f " * 30),
    ),
    "a gradient behind the page": (
        b"/S sh",
        f"/Shading<</S {shading(1, '@0@')}>>",
        [(COMPUTED, b"{ sin exch cos dup }")],
    ),
    "a hatched area": (
        b"/Pattern cs /P scn 0 0 600 800 re f",
        "/Pattern<</P @0@>>",
        tiles(4),
    ),
    "a scan": (WHOLE + b"/I Do", "/XObject<</I @0@>>", picture(5000, 7000)),
    "dotted lines": (b"[1 2] 0 d " + b"50 5 m 550 5 l S " * 300,),
    "a grid": (b"0 0 m 600 0 l S 0 0 m 0 800 l S " * 1000,),
    "a map": (b"9 9 m " + b"10 10 l 9 9 l " * 40_000 + b"S",),
    "spot colours": (
        b"/C cs " + b".5 scn 9 9 9 9 re f " * 2000,
        "/ColorSpace<</C[/Separation/X/DeviceRGB @0@]>>",
        [(ONE_INPUT, b"{ dup .3 mul exch dup .5 mul exch .8 mul }")],
    ),
}


@pytest.mark.parametrize("name", ORDINARY)
def test_an_ordinary_page_is_not_refused(name):
    page = pymupdf.open("pdf", build(*ORDINARY[name]))[0]
    assert not too_much(page)
    assert page.get_pixmap()


@pytest.mark.parametrize("name", [*HEAVY, *ORDINARY])
def test_the_measuring_itself_never_fails(name, capfd):
    """An error in it would be swallowed by MuPDF, and the page would seem light."""
    page = pymupdf.open("pdf", build(*(HEAVY | ORDINARY)[name]))[0]
    too_much(page)
    heard = capfd.readouterr()
    assert "Director" not in heard.err + heard.out


def test_a_layer_that_is_switched_off_counts_too():
    doc = pymupdf.open(
        "pdf", build(b"/OC /L BDC " + b"0 0 600 800 re f " * 20_000 + b"EMC")
    )
    layer = doc.add_ocg("later", on=False)
    doc.xref_set_key(doc[0].xref, "Resources", f"<</Properties<</L {layer} 0 R>>>>")
    page = pymupdf.open("pdf", doc.tobytes())[0]
    assert too_much(page)


def test_the_estimate_follows_the_real_time():
    """Not exact, but a page may never take ten times what was estimated."""
    for name in ("clips", "tiny steps between tiles", "long zigzag lines", "gradients"):
        content, *rest = HEAVY[name]
        content = content.replace(b"600 800 re", b"60 80 re")[: len(content) // 20 * 2]
        page = pymupdf.open("pdf", build(content, *rest))[0]
        reader = _Reader()
        reader.page(page)
        guess = effort(page, reader.glyph_steps, reader.program) / 1e6
        started = time.process_time()
        page.get_pixmap(matrix=pymupdf.Matrix(2, 2), colorspace="gray")
        real = time.process_time() - started
        assert real < 10 * guess + 0.2, name


def test_measuring_takes_time_with_the_size_of_the_page():
    def cost(count):
        page = pymupdf.open("pdf", build(BOX * count))[0]
        started = time.process_time()
        assert not too_much(page)
        return time.process_time() - started

    small = min(cost(10_000) for _ in range(2))
    assert cost(40_000) < 6 * small + 0.3


def test_measuring_stops_soon_after_the_limit():
    page = pymupdf.open("pdf", build(b"0 0 600 800 re f " * 90_000))[0]
    assert effort(page) < 1.1 * MAX_EFFORT


def test_the_words_for_such_a_page_do_not_change():
    session = Session(build(*HEAVY["clips"]), max_pages=9, max_bytes=5_000_000)
    assert TOO_MUCH in str(session.scan_page(1))
