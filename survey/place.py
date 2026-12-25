"""Where the hidden text was drawn, as fractions of the page as shown.

Hand placed sheets know it from the font's own measures, typeset documents from
the coloured ink. Everything else is looked up with poppler, never with the
library the engine uses.
"""

import html
import re
import subprocess
import unicodedata


def flat(s):
    return re.sub(r"[\s\u00ad\u200b-\u200f]", "", unicodedata.normalize("NFKC", s))


def displayed(box, size, crop=(0, 0, 0, 0), angle=0):
    """Points from the top left of the sheet to fractions of the shown page."""
    left, top, right, bottom = crop
    wide, high = size[0] - left - right, size[1] - top - bottom
    corners = []
    for x, y in ((box[0], box[1]), (box[2], box[3])):
        x, y = (x - left) / wide, (y - top) / high
        corners.append({0: (x, y), 90: (1 - y, x), 180: (1 - x, 1 - y), 270: (y, 1 - x)}[angle])  # fmt: skip
    (a, b), (c, d) = corners
    return [round(v, 4) for v in (min(a, c), min(b, d), max(a, c), max(b, d))]


def pieces(text, find):
    """Splits the text into the longest runs of words that `find` knows a place for."""
    words, found = text.split(), []
    while words:
        for n in range(len(words), 0, -1):
            boxes = find(" ".join(words[:n]))
            if boxes:
                found += boxes
                words = words[n:]
                break
        else:
            return []
    return found


def on_sheet(sheet, text):
    """Boxes of the hidden text on a hand placed sheet."""
    lines = [op for op in sheet.ops if op.kind == "text"]
    return pieces(text, lambda s: [t.box(s, 0) for t in lines if s in t.s][:1])


def turned(data, page):
    """Whether a page is shown lying on its side."""
    out = subprocess.run(
        ["pdfinfo", "-f", str(page), "-l", str(page), "-"], input=data, capture_output=True, check=False
    ).stdout  # fmt: skip
    return bool(re.search(rb"rot: +(90|270)", out))


def words(data, page=1):
    """Every word poppler reads on a page, with its box."""
    out = subprocess.run(
        ["pdftotext", "-bbox", "-cropbox", "-f", str(page), "-l", str(page), "-", "-"],
        input=data, capture_output=True, check=False,
    ).stdout.decode(errors="replace")  # fmt: skip
    size = re.search(r'<page width="([\d.]+)" height="([\d.]+)"', out)
    if not size:
        return []
    wide, high = (float(v) for v in size.groups())
    if turned(data, page):
        wide, high = high, wide  # words are placed on the turned page, the size is not
    found = re.findall(
        r'<word xMin="([-\d.]+)" yMin="([-\d.]+)" xMax="([-\d.]+)" yMax="([-\d.]+)">(.*?)</word>',
        out,
    )
    return [
        (flat(html.unescape(w)), [round(float(a) / wide, 4), round(float(b) / high, 4),
                                  round(float(c) / wide, 4), round(float(d) / high, 4)])
        for a, b, c, d, w in found
    ]  # fmt: skip


def in_file(data, text, page=1):
    """Boxes of the words of the hidden text, as poppler sees them in the finished file."""
    seen = words(data, page)

    def find(s):
        wanted = [flat(w) for w in s.split()]
        for i in range(len(seen) - len(wanted) + 1):
            run = seen[i : i + len(wanted)]
            if all(w in got for w, (got, _) in zip(wanted, run, strict=True)):
                return [box for _, box in run]
        return []

    return pieces(text, find)
