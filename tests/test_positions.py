"""Do the reported boxes sit on the hidden letters? Checked on the page as drawn.

Every real file is drawn twice: as it is, and with nothing left but its text. The
second picture shows where the ink of a hidden letter really is. The first must show
nothing but the cover there. Neither picture knows what the engine measured.
"""

from pathlib import Path
from statistics import median

import pymupdf
import pytest

from trueredact.session import Session

REAL = Path(__file__).parent / "fixtures" / "real"
WITH_LEAKS = [
    "chrome-effects",
    "chrome-part",
    "chrome-scripts",
    "chrome-styles",
    "libreoffice-lines",
    "libreoffice-part",
    "libreoffice-styles",
    "luatex-hindi",
    "pdftex-part",
    "pdftex-slides",
]
WIDTH = 1600
SLACK = 0.08
"""Share of the pixels beside the letters that may show something else, because the
tails of y and g reach out of some covers. A readable name has over 40 percent."""


def may_stick_out(text):
    """Share of the ink that may lie just outside the box. Marks of Hindi letters reach
    a little above the line, and Chinese neighbours touch the box."""
    return 0.05 if max(text) >= "\u0900" else 0.008


def turned(name, rotation, cropped, only_text=False):
    doc = pymupdf.open(REAL / f"{name}.pdf")
    for page in doc:
        if only_text:
            page.add_redact_annot(page.rect, fill=False)
            page.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
                graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                text=pymupdf.PDF_REDACT_TEXT_NONE,
            )
        if cropped:
            box = page.mediabox
            # Uneven on purpose, so that a mixed up side cannot cancel out
            page.set_cropbox(pymupdf.Rect(9, 5, box.width - 14, box.height - 21))
        page.set_rotation(rotation)
    return doc.tobytes()


class Picture:
    """The displayed page in grey, asked in fractions like the reported boxes."""

    def __init__(self, session, page):
        drawn = pymupdf.Pixmap(session.render(page, WIDTH))
        self.grey = pymupdf.Pixmap(pymupdf.csGRAY, drawn)
        size = session.info()["pages"][page - 1]
        self.point = self.grey.width / size["width"]

    def pixels(self, box, grow=0.0):
        """The pixels in a box grown by some points, as {(x, y): grey}."""
        more, picture = grow * self.point, self.grey
        x0, x1 = (
            round(box[i] * picture.width + s * more) for i, s in ((0, -1), (2, 1))
        )
        y0, y1 = (
            round(box[i] * picture.height + s * more) for i, s in ((1, -1), (3, 1))
        )
        data, row = picture.samples_mv, picture.stride
        return {
            (x, y): data[y * row + x]
            for y in range(max(y0, 0), min(y1, picture.height))
            for x in range(max(x0, 0), min(x1, picture.width))
        }


@pytest.mark.parametrize("cropped", [False, True], ids=["whole", "cropped"])
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("name", WITH_LEAKS)
def test_every_box_lies_on_the_cover_and_holds_the_letters(name, rotation, cropped):
    limits = {"max_pages": 50, "max_bytes": 10**7}
    session = Session(turned(name, rotation, cropped), **limits)
    bare = Session(turned(name, rotation, cropped, only_text=True), **limits)
    checked = 0
    for page in range(1, session.info()["page_count"] + 1):
        leaks = [
            f for f in session.scan_page(page)["findings"] if f["verdict"] == "leak"
        ]
        if not leaks:
            continue
        shown, text = Picture(session, page), Picture(bare, page)
        for finding in leaks:
            for box in finding["boxes"]:
                checked += 1
                around = text.pixels(box, grow=1.2)
                ink = {spot for spot, grey in around.items() if grey < 128}
                inside = text.pixels(box, grow=0.5)
                assert ink, "there is no letter at the reported place"
                outside = len(ink - inside.keys())
                assert outside <= may_stick_out(finding["text"]) * len(ink)
                xs, ys = zip(*ink, strict=True)
                space = [
                    min(xs) - box[0] * shown.grey.width,
                    min(ys) - box[1] * shown.grey.height,
                    box[2] * shown.grey.width - max(xs),
                    box[3] * shown.grey.height - max(ys),
                ]
                assert max(space) <= 4 * shown.point, "the box is far too large"
                # The letters and the paper right beside them all show the cover
                near = {
                    (x + i, y + j)
                    for x, y in ink
                    for i in (-2, 0, 2)
                    for j in (-2, 0, 2)
                }
                seen = shown.pixels(box, grow=-0.5)
                greys = [seen[spot] for spot in near if spot in seen]
                usual = median(greys)
                other = sum(abs(grey - usual) > 60 for grey in greys)
                assert other <= SLACK * len(greys), "something else shows at that place"
    assert checked
