"""Boxes and names on layers that some viewers show and others do not.

Poppler and Ghostscript go by the plain settings. MuPDF also hides a layer whose note says
so, and shows whatever a formula is about.
"""

import pymupdf
import pytest

from trueredact.core import layers
from trueredact.core.detector import detect_page
from trueredact.core.extractor import extract_page
from trueredact.session import Session

NAME = "Quillan Varnsworth"
TEXT = f"BT /helv 14 Tf 60 145 Td ({NAME}) Tj ET"
BOX = "0 g 55 139 140 20 re f"
UNUSED = "/Usage<</View<</ViewState/OFF>>/Print<</PrintState/ON>>>>"
USED = "/Usage<</View<</ViewState/ON>>>>"
ASKED = "/AS[<</Event/View/OCGs[A]/Category[/View]>>]"


def layered(content, usage=UNUSED, config="", group=""):
    """One page with the layers L and B, and M for what `group` says about them."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    page.insert_font("helv")
    page.insert_text((60, 30), "Minutes of the meeting")
    first, second, both, drawing = (doc.get_new_xref() for _ in range(4))

    def named(text):
        return text.replace("A]", f"{first} 0 R]").replace("B]", f"{second} 0 R]")

    doc.update_object(first, f"<</Type/OCG/Name(A){usage}>>")
    doc.update_object(second, "<</Type/OCG/Name(B)>>")
    doc.update_object(both, f"<</Type/OCMD/OCGs[{first} 0 R]{named(group)}>>")
    doc.update_object(
        drawing, f"<</Type/XObject/Subtype/Form/BBox[0 0 400 200]/OC {first} 0 R>>"
    )
    doc.update_stream(drawing, BOX.encode())
    held = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
    doc.xref_set_key(
        held, "Properties", f"<</L {first} 0 R/B {second} 0 R/M {both} 0 R>>"
    )
    doc.xref_set_key(held, "XObject", f"<</X {drawing} 0 R>>")
    doc.xref_set_key(
        doc.pdf_catalog(),
        "OCProperties",
        f"<</OCGs[{first} 0 R {second} 0 R]/D<<{named(config)}>>>>",
    )
    doc.update_stream(page.get_contents()[0], content.encode())
    return doc.tobytes()


def on(layer, content):
    return f"/OC /{layer} BDC {content} EMC"


def found(data):
    session = Session(data, max_pages=9, max_bytes=10_000_000)
    session.scan_page(1)
    return session, [
        (f["verdict"], f["code"], f["text"]) for f in session.result()["findings"]
    ]


LEAK = [("leak", "covered", NAME)]
UNSURE = [("uncertain", "order_unknown", NAME)]
HIDDEN = [("uncertain", "hidden_layer", NAME)]
COVERED = f"{TEXT} {on('L', BOX)}"
GROUPED = f"{TEXT} {on('M', BOX)}"

CASES = {
    "a box on a layer that is on": (LEAK, COVERED, {}),
    "switched on by name": (LEAK, COVERED, {"config": "/BaseState/OFF/ON[A]"}),
    "a drawing on that layer": (LEAK, f"{TEXT} /X Do", {}),
    "a box on a layer that is off": ([], COVERED, {"config": "/OFF[A]"}),
    "off, with a note to show it": ([], COVERED, {"config": "/OFF[A]", "usage": USED}),
    "shown by a rule": (
        *(UNSURE, COVERED),
        {"config": f"/OFF[A]{ASKED}", "usage": USED},
    ),
    "off by a rule": (UNSURE, COVERED, {"config": ASKED}),
    "a name that is off": (HIDDEN, on("L", TEXT), {"config": "/OFF[A]"}),
    "a name off by its note": (HIDDEN, on("L", TEXT), {}),
    "a name off by a rule": (HIDDEN, on("L", TEXT), {"config": f"/OFF[A]{ASKED}"}),
    "a name for when a layer is off": (HIDDEN, on("M", TEXT), {"group": "/P/AllOff"}),
    "a formula that hides the box": (
        *(UNSURE, GROUPED),
        {"config": "/OFF[B]", "group": "/VE[/Not[/Not B]]", "usage": ""},
    ),
    "a formula that shows the box": (
        *(LEAK, GROUPED),
        {"config": "/OFF[B]", "group": "/VE[/Not B]", "usage": ""},
    ),
    "a formula that hides the name": (
        *(HIDDEN, on("M", TEXT)),
        {"group": "/VE[/Not B]", "usage": ""},
    ),
    "the box is on no layer": (LEAK, f"{TEXT} {BOX} {on('L', '1 1 1 1 re f')}", {}),
}


@pytest.mark.parametrize("case", CASES)
def test_layers_that_viewers_do_not_agree_on(case):
    expected, content, how = CASES[case]
    session, told = found(layered(content, **how))
    assert told == expected
    fixed = session.fix(["p1-1"] if expected and expected != LEAK else [])
    if not expected:
        return
    assert fixed["ok"], (fixed["manual"], fixed["reason"])
    after = pymupdf.open("pdf", fixed["data"])
    assert not found(fixed["data"])[1]
    raw = b"".join(
        after.xref_stream(x) or b""
        for x in range(1, after.xref_length())
        if after.xref_is_stream(x)
    )
    assert b"Quillan" not in raw
    kept = "".join(
        after.xref_object(x, compressed=True) for x in range(1, after.xref_length())
    )
    assert how.get("usage", UNUSED) in kept  # the note is not ours to change
    assert "/VE" in kept or "/VE" not in how.get("group", "")


def test_a_formula_without_an_end_is_no_problem():
    data = pymupdf.open("pdf", layered(GROUPED, group="/VE[/Not B]", usage=""))
    xref = data.get_new_xref()
    parts = " ".join([f"{xref} 0 R"] * 40)
    data.update_object(xref, f"[/And {parts}]")
    for x in range(1, xref):
        if "/OCMD" in data.xref_object(x, compressed=True):
            data.xref_set_key(x, "VE", f"{xref} 0 R")
    assert layers.layers_of(data).disputed


@pytest.mark.parametrize("ink", ["None", "Black"])
def test_a_box_in_a_colour_that_leaves_no_mark(ink):
    doc = pymupdf.open("pdf", layered(f"{TEXT} /C cs 1 scn {BOX[4:]}"))
    held = int(doc.xref_get_key(doc[0].xref, "Resources")[1].split()[0])
    how = "<</FunctionType 2/Domain[0 1]/C0[1]/C1[0]/N 1>>"
    doc.xref_set_key(held, "ColorSpace", f"<</C[/Separation/{ink}/DeviceGray {how}]>>")
    told = found(doc.tobytes())[1]
    assert told == (LEAK if ink == "Black" else [("uncertain", "blend_unknown", NAME)])


def test_the_layers_are_judged_after_the_file_is_closed():
    doc = pymupdf.open("pdf", layered(COVERED, config=ASKED))
    content = extract_page(doc[0], 1)
    doc.close()
    assert [f.code for f in detect_page(content)] == ["order_unknown"]
