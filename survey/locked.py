"""The locked set: what is in it and how much of each kind.

If you work on the detection engine, stop reading here.

It replaces the set `final`, which is spent because the engine changed after its run.
This one is wider and closer to what people do by hand. The counts below were written
down before the first file was made. Nothing is taken from the older sets.
"""

from dataclasses import dataclass, field, replace

from .locked_draw import (
    A4,
    BLACK,
    WHITE,
    Box,
    Cell,
    Doc,
    Field,
    Grad,
    Page,
    Par,
    Path_,
    Pic,
    Put,
    Run,
    Table,
    corners,
    drawable,
    table_width,
)
from .locked_words import FILL, LANGS, LATIN, LONG, RTL, SAY, SHAPED, SPACELESS, TITLES

OFFICE = ["LibreOffice Writer", "LibreOffice Draw", "LibreOffice Impress"]
TEX = ["pdfTeX", "XeTeX", "LuaTeX"]
LIBS = ["Cairo", "ReportLab", "fpdf2", "pdf-lib", "hand written"]
MOST = ["Chrome", "LibreOffice Writer", "pdfTeX", "Cairo", "XeTeX", "ReportLab",
        "LibreOffice Draw", "fpdf2", "LuaTeX", "pdf-lib", "Chrome", "hand written", "groff"]  # fmt: skip
CAN = {
    "pdfTeX": LATIN,
    "LuaTeX": [c for c in LANGS if c not in RTL],
    "ReportLab": [c for c in LANGS if c not in SHAPED],
    "fpdf2": [c for c in LANGS if c not in SHAPED],
    "pdf-lib": [*LATIN, "el", "ru"],
    "hand written": ["en", "de", "fr", "es", "pt"],
    "groff": ["en"],
}
"""Languages a program can write. The others can write all of them."""
FACES = {
    "latin": ["Liberation Sans", "Liberation Serif", "DejaVu Sans", "Carlito", "Caladea", "Lato", "Gentium Plus"],
    "el": ["Liberation Sans", "Liberation Serif", "DejaVu Sans", "Gentium Plus"],
    "ru": ["Liberation Sans", "Liberation Serif", "DejaVu Sans", "Gentium Plus"],
    "hi": ["Noto Sans Devanagari", "Noto Serif Devanagari"],
    "ar": ["Noto Naskh Arabic", "Noto Sans Arabic", "DejaVu Sans"],
    "he": ["Liberation Sans", "DejaVu Sans", "Noto Sans Hebrew"],
    "zh": ["Noto Sans CJK SC"],
    "ja": ["Noto Sans CJK JP"],
}  # fmt: skip


@dataclass
class Note:
    """A comment added to the finished file."""

    subtype: str
    box: tuple
    color: tuple = BLACK
    alpha: float = 1
    blend: str | None = None
    points: list | None = None
    width: float = 1
    text: list = field(default_factory=list)
    kind: str = "note"


@dataclass
class Case:
    verdict: str
    doc: Doc
    why: str
    cover: object = None
    """Gets the boxes of the marked text and returns what is drawn over the page."""
    tool: str = "native"
    """Who draws the cover: the same program, or another one on the finished file."""
    page: int = 1
    after: list = field(default_factory=list)
    code: str | None = None
    gone: float = 12
    """Largest difference in shade, out of 255, that still counts as not visible."""
    finished: bool = False
    """The marked text is left out of the file, as after a real redaction."""
    repeats: bool = False
    """The program stores the same visible text twice."""
    kind: str = ""
    maker: str = ""
    rewrite: str | None = None


KINDS = []


def kind(name, verdict, times, makers):
    def keep(fn):
        KINDS.append((name, verdict, times, makers, fn))
        return fn

    return keep


# Building blocks -----------------------------------------------------------


class Desk:
    def __init__(self, rng, lang, maker, sizes=(9, 10, 11, 12, 14)):
        self.rng, self.lang, self.maker, self.words = rng, lang, maker, LANGS[lang]
        if lang == "en":
            say = rng.sample([*self.words.say, *SAY], 5)
            fill = rng.sample([*self.words.fill, *FILL], 5)
            self.words = replace(self.words, title=rng.choice(TITLES), say=say, fill=fill)  # fmt: skip
        faces = FACES["latin" if lang in LATIN else lang]
        if maker == "pdfTeX":
            faces = ["Times", "Helvetica", "Latin Modern"]
        elif maker == "groff":
            faces = ["T", "H", "P"]
        elif maker == "hand written":
            faces = ["Liberation Sans"]
        elif lang in SPACELESS and maker in ("ReportLab", "fpdf2"):
            faces = ["Droid Sans Fallback"]
        elif maker == "pdf-lib":
            faces = [
                f for f in faces if f != "Carlito"
            ]  # it loses letters of this font
        self.font, self.size = rng.choice(faces), rng.choice(sizes)
        self.names = rng.sample(self.words.names, len(self.words.names))
        self.says = rng.sample(self.words.say, len(self.words.say))
        self.fills = rng.sample(self.words.fill, len(self.words.fill))

    def name(self):
        return self.names.pop()

    def say(self, name=None, hide=True, look=None):
        """A sentence with a name in it, the name on its own."""
        before, after = self.says.pop().split("{n}")
        name = name or self.name()
        parts = [Run(before), replace(look or Run("", hide), s=name), Run(after)]
        return Par([r for r in parts if r.s])

    def fill(self, n=1):
        return [Par([Run(self.fills.pop())]) for _ in range(min(n, len(self.fills)))]

    def title(self, text=None):
        bold = self.maker in ("Chrome", "LibreOffice Writer", "LibreOffice Impress", *TEX, "Cairo")  # fmt: skip
        bold = bold and self.lang != "he" and self.rng.random() < 0.6
        return Par([Run(text or self.words.title, bold=bold)], 1.5, after=1.0)

    def money(self):
        return self.words.money.format(self.rng.randrange(20000, 990000) / 100)

    def day(self):
        r = self.rng
        return self.words.day.format(d=r.randrange(10, 28), m=r.randrange(10, 13), y=r.randrange(1961, 2025))  # fmt: skip

    def doc(self, flow=(), under=(), over=(), paper=None, margin=56):
        paper = paper or self.rng.choice([A4, A4, (612.0, 792.0)])
        page = Page(list(flow), list(under), list(over))
        return Doc(self.lang, self.font, self.size, [page], paper, margin)

    def letter(self, *middle):
        flow = [self.title(), *self.fill(self.rng.choice([1, 2])), *middle]
        return self.doc([*flow, *self.fill(self.rng.choice([1, 2]))])

    def tools(self, *extra, text=False):
        """Who draws the cover. People often use a second program for it."""
        others = ["annotation", "ReportLab", "pdf-lib"]
        if text and self.lang in SHAPED:
            others = []
        if text:
            others = [t for t in others if t != "annotation" and (self.lang in CAN[t])]
        if self.maker in ("groff", "LibreOffice Calc"):
            return self.rng.choice([*others, *extra])
        return self.rng.choice(["native", "native", *others, *extra])


DARK = [BLACK, BLACK, BLACK, (0.1, 0.1, 0.12), (0.05, 0.1, 0.3), (0.35, 0.35, 0.35), (0.45, 0.05, 0.05)]  # fmt: skip


def grown(rng, box, size, side=(0.03, 0.11), tall=(0.08, 0.2)):
    x0, y0, x1, y1 = box
    a, b = (rng.uniform(*side) * size for _ in range(2))
    c, d = (rng.uniform(*tall) * size for _ in range(2))
    return (round(x0 - a, 2), round(y0 - c, 2), round(x1 + b, 2), round(y1 + d, 2))


def boxes(rng, size, lang="en", fill=None, plain=False):
    """Boxes as people draw them, one style per page."""
    fill = fill or rng.choice(DARK)
    way = "plain" if plain else rng.choice(["plain", "plain", "round", "two", "words"])
    side = (0.012, 0.035) if lang in SPACELESS else (0.03, 0.11)

    def cover(places):
        out = []
        for p in places:
            x0, y0, x1, y1 = box = grown(rng, p, size, side)
            if way == "two":
                cut = x0 + (x1 - x0) * rng.uniform(0.35, 0.65)
                out += [Box((x0, y0, cut + 1, y1), fill), Box((cut, y0 - 0.5, x1, y1), fill)]  # fmt: skip
            elif way == "round":
                more = (x0, y0 - 0.12 * size, x1, y1 + 0.12 * size)
                out.append(Box(more, fill, radius=1.2))
            elif way == "words":  # painted twice, as after an impatient click
                out += [Box(box, fill), Box(box, fill)]
            else:
                out.append(Box(box, fill))
        return out

    return cover


def whole(places):
    return (min(p[0] for p in places), min(p[1] for p in places),
            max(p[2] for p in places), max(p[3] for p in places))  # fmt: skip


def simple(maker, tool):
    """pdf-lib is only asked for plain boxes."""
    return "pdf-lib" in (maker if tool == "native" else tool)


# Leaks ---------------------------------------------------------------------


@kind("part of a line", "leak", 44, MOST)
def part(rng, lang, maker):
    d = Desk(rng, lang, maker)
    middle = [d.say()]
    if rng.random() < 0.35 and lang != "en":
        middle += [*d.fill(1), d.say()]
    elif rng.random() < 0.3:
        middle.append(d.say(hide=False))
    tool = d.tools("PyMuPDF") if lang == "en" else d.tools()
    cover = boxes(rng, d.size, lang, plain=simple(maker, tool) or tool == "annotation")
    return Case("leak", d.letter(*middle), "a box over a name in a sentence", cover, tool)  # fmt: skip


@kind("several lines", "leak", 20, MOST)
def several(rng, lang, maker):
    d = Desk(rng, lang, maker)
    flows = maker in ("Chrome", "LibreOffice Writer", *TEX)
    tool = d.tools()
    if lang == "en" and flows and rng.random() < 0.7:
        block = [Par([Run(rng.choice(LONG), True)])]
        why = "a whole paragraph is covered"
    else:
        lines = [d.name(), *rng.choice(d.words.places)]
        block = [Par([Run(s, True)], after=0.1) for s in lines]
        why = "an address is covered"
    one = rng.random() < 0.5
    fill = rng.choice(DARK)

    def cover(places):
        if one:
            return [Box(grown(rng, whole(places), d.size, (0.1, 0.5)), fill)]
        return [Box(grown(rng, p, d.size), fill) for p in places]

    why += " by one box" if one else " line by line"
    return Case("leak", d.letter(*block, *d.fill(1)), why, cover, tool)


def people_table(d, hide, rows=4, shade=None, look=None):
    """A table. `hide` says which cells matter, by row and column."""
    w = d.words
    head = (0.85, 0.88, 0.92) if shade is None else shade
    out = [[Cell([Run(c)], head) for c in w.cols[:3]]]
    for r in range(rows):
        values = [d.name() if len(d.names) else d.day(), d.day(), d.money()]
        row = []
        for c, value in enumerate(values):
            if hide(r, c):
                row.append(Cell([Run(value, True)]) if not look else look(value))
            else:
                row.append(Cell([Run(value)]))
        out.append(row)
    return Table(out, [170, 120, 120])


@kind("table", "leak", 20, ["LibreOffice Calc", "Chrome", "LibreOffice Writer", "LibreOffice Calc", "Cairo",
                            "pdfTeX", "ReportLab", "XeTeX", "fpdf2", "LibreOffice Calc", "hand written"])  # fmt: skip
def table(rng, lang, maker):
    d = Desk(rng, lang, maker, (9, 10, 11))
    way = rng.choice(["column", "cells", "row", "black cells"])
    chosen, col = rng.sample(range(4), 2), rng.choice([0, 2])
    pick = {
        "column": lambda r, c: c == col,
        "cells": lambda r, c: r in chosen and c == col,
        "row": lambda r, c: r == chosen[0],
        "black cells": lambda r, c: r in chosen and c == col,
    }[way]
    if way == "black cells":
        black = lambda v: Cell([Run(v, True, BLACK)], BLACK, BLACK)
        grid = people_table(d, pick, look=black)
        return Case("leak", d.doc([d.title(), grid]), "cells filled with black behind black text")  # fmt: skip
    grid = people_table(d, pick)
    fill, tool = rng.choice(DARK), d.tools()

    def cover(places):
        if way == "column":
            return [Box(grown(rng, whole(places), d.size), fill)]
        return [Box(grown(rng, p, d.size), fill) for p in places]

    return Case("leak", d.doc([d.title(), grid]), f"covered {way} of a table", cover, tool)  # fmt: skip


def paper_form(d, hidden, values=None):
    """Labels on the left, frames with values beside them."""
    w = d.words
    values = values or [d.name(), d.day(), d.money(), " ".join(d.rng.choice(w.places))]
    under, over = [], []
    for n, (tag, value) in enumerate(zip(w.cols, values, strict=True)):
        y = 130 + 34 * n
        under.append(Box((190, y - 16, 470, y + 8), None, stroke=(0.4, 0.4, 0.4), width=0.7))  # fmt: skip
        x_tag, x_value = (60, 198) if d.lang not in RTL else (480, 330)
        over += [Put(x_tag, y, tag, d.size), Put(x_value, y, value, d.size, hide=n in hidden)]  # fmt: skip
    over.append(Put(60, 90, w.title, d.size * 1.4))
    return under, over


@kind("printed form", "leak", 16, ["Chrome", "LibreOffice Draw", "Cairo", "ReportLab", "LibreOffice Writer",
                                   "fpdf2", "pdf-lib", "XeTeX", "hand written"])  # fmt: skip
def form(rng, lang, maker):
    d = Desk(rng, lang, maker, (10, 11, 12))
    hidden = sorted(rng.sample(range(4), rng.choice([1, 2, 3])))
    under, over = paper_form(d, hidden)
    fill, tool = rng.choice([*DARK, WHITE]), d.tools()

    def cover(places):
        return [Box((192, p[1] - 3, 468, p[3] + 2.5), fill) for p in places]

    return Case("leak", d.doc((), under, over, A4), "whole fields of a printed form are covered", cover, tool)  # fmt: skip


@kind("stamp", "leak", 14, ["Chrome", "Cairo", "LibreOffice Writer", "ReportLab", "XeTeX", "LibreOffice Draw",
                            "fpdf2", "LibreOffice Impress"])  # fmt: skip
def stamp(rng, lang, maker):
    d = Desk(rng, lang, maker, (10, 11, 12))
    alone = Par([Run(d.name(), True)], after=3.5)
    flow = [d.title(), *d.fill(1), Par([Run("")] if 0 else [Run(d.words.cols[0])], after=3.5), alone, *d.fill(2)]  # fmt: skip
    red, angle = (0.75, 0.1, 0.1), rng.choice([0, -4, 3, 6])
    back = rng.choice([WHITE, (1, 0.93, 0.9), red])
    tool = d.tools(text=True)
    if tool == "pdf-lib":
        angle = 0

    def cover(places):
        x0, y0, x1, y1 = places[0]
        size, word = 15, d.words.stamp
        wide = max(x1 - x0 + 14, len(word) * size * 0.95)
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        x = min(max(x, wide / 2 + 30), 565 - wide / 2)
        box = (x - wide / 2, y - 14, x + wide / 2, y + 14)
        sheet = Box(box, back, stroke=red, width=2, angle=angle)
        shift = len(word) * size * (0.33 if lang not in SPACELESS else 0.5)
        front = WHITE if back == red else red
        return [sheet, Put(x - shift, y + 5, word, size, front, angle=angle)]

    return Case("leak", d.doc(flow), "an opaque stamp on the name", cover, tool)


@kind("new text on a white box", "leak", 36, ["Chrome", "LibreOffice Writer", "ReportLab", "pdfTeX", "Cairo", "pdf-lib",
                                              "LibreOffice Draw", "fpdf2", "XeTeX", "groff", "LibreOffice Calc",
                                              "LibreOffice Impress", "hand written", "LuaTeX"])  # fmt: skip
def retyped(rng, lang, maker):
    d = Desk(rng, lang, maker)
    what = rng.choice(["name", "amount", "date"])
    if maker == "LibreOffice Calc" or (what != "name" and maker not in ("groff", "LibreOffice Draw", "LibreOffice Impress")):  # fmt: skip
        col = {"name": 0, "date": 1, "amount": 2}[what]
        row = rng.randrange(4)
        doc = d.doc([d.title(), people_table(d, lambda r, c: (r, c) == (row, col))])
    elif what == "name":
        doc = d.letter(d.say())
    else:
        value = d.money() if what == "amount" else d.day()
        doc = d.letter(Par([Run(d.words.cols[{"date": 1, "amount": 2}[what]] + ": "), Run(value, True)]))  # fmt: skip
    new = {"name": d.name if d.names else d.day, "amount": d.money, "date": d.day}[what]()  # fmt: skip
    tool = d.tools(text=True)

    def cover(places):
        x0, _, x1, y1 = places[0]
        box = grown(rng, places[0], d.size, (0.012, 0.035) if lang in SPACELESS else (0.03, 0.09))  # fmt: skip
        face = d.font if d.font in ("Droid Sans Fallback",) else "DejaVu Sans"
        room = table_width(face, 10, new) if drawable(face, new) else len(new) * 10
        size = round(min(d.size, 10 * (x1 - x0) / room), 2)
        return [Box(box, WHITE), Put(round(x0 + 0.3, 2), round(y1 - 0.12 * d.size, 2), new, size)]  # fmt: skip

    return Case("leak", doc, f"another {what} typed on a white box", cover, tool)


@kind("black marker", "leak", 22, ["LibreOffice Writer", "Chrome", "pdfTeX", "LibreOffice Calc", "XeTeX", "Cairo",
                                   "LibreOffice Impress", "LuaTeX", "ReportLab", "groff", "fpdf2"])  # fmt: skip
def marker(rng, lang, maker):
    d = Desk(rng, lang, maker)
    ways = ["background", "background", "comment", "stroke"]
    way = "comment" if maker == "groff" else rng.choice(ways)
    if way == "background" or maker == "LibreOffice Calc":
        shade = rng.choice([BLACK, BLACK, (0.1, 0.1, 0.1)])
        look = Run("", True, color=shade, bg=shade)
        doc = d.doc([d.title(), people_table(d, lambda r, c: c == 0 and r in (1, 2), look=lambda v: Cell([Run(v, True, BLACK)], BLACK))]) if maker == "LibreOffice Calc" else d.letter(d.say(look=look))  # fmt: skip
        return Case("leak", doc, "text marker set to black, text left black")
    if way == "comment":
        cover = lambda places: [Note("Highlight", grown(rng, p, d.size), BLACK, blend=rng.choice([None, "Multiply"])) for p in places]  # fmt: skip
        return Case("leak", d.letter(d.say()), "black highlight comment", cover, "annotation")  # fmt: skip

    def cover(places):
        out = []
        for x0, y0, x1, y1 in places:
            high = y1 - y0 + 0.3 * d.size
            inset = high / 2 - 0.05 * d.size  # round ends must not reach the neighbours
            out.append(Path_([(x0 + inset, (y0 + y1) / 2), (x1 - inset, (y0 + y1) / 2)], round(high, 2)))  # fmt: skip
            out.append(Box((x0 - 0.04 * d.size, y0, x1 + 0.04 * d.size, y1)))
        return out

    return Case("leak", d.letter(d.say()), "a felt pen line as thick as the letters", cover)  # fmt: skip


@kind("picture on top", "leak", 18, ["LibreOffice Writer", "Chrome", "Cairo", "ReportLab", "LibreOffice Draw", "pdf-lib",
                                     "XeTeX", "LibreOffice Impress", "fpdf2", "hand written", "pdfTeX"])  # fmt: skip
def pasted(rng, lang, maker):
    d = Desk(rng, lang, maker)
    look = rng.choice(["flat:black", "flat:white", "logo:a", f"photo:{rng.random():.4f}", f"photo:{rng.random():.4f}"])  # fmt: skip
    if look[:4] == "flat" or rng.random() < 0.4:
        doc = d.letter(d.say())
        cover = lambda places: [Pic(grown(rng, p, d.size), look) for p in places]
    else:  # a larger picture over a line of its own
        flow = [d.title(), *d.fill(1), Par([Run(d.name(), True)], after=4.5)]
        doc = d.doc([*flow, *d.fill(2)])
        cover = lambda places: [Pic((places[0][0] - 2, places[0][1] - 3, places[0][2] + 30, places[0][3] + 3.2 * d.size), look)]  # fmt: skip
    tool = d.tools()
    tool = "ReportLab" if tool == "annotation" else tool
    return Case("leak", doc, f"a picture ({look.split(':')[0]}) lies on the name", cover, tool)  # fmt: skip


def panel(d, under, color, why, gone=12):
    """Hidden words in the colour of what is behind them, and readable ones beside."""
    name = d.name()
    front = WHITE if sum(color) < 1.5 else BLACK
    x = 80 if d.lang not in RTL else 260
    over = [Put(x, 150, d.words.fill[0], 11, front), Put(x, 186, name, d.rng.choice([10, 13, 18]), color, True)]  # fmt: skip
    flow = [d.title()]
    return Case("leak", d.doc(flow, under, over, A4), why, gone=gone)


@kind("same colour text, plain", "leak", 10, ["Chrome", "LibreOffice Writer", "pdfTeX", "LibreOffice Calc", "ReportLab",
                                              "XeTeX", "Cairo", "fpdf2", "LibreOffice Impress", "hand written"])  # fmt: skip
def white_text(rng, lang, maker):
    d = Desk(rng, lang, maker)
    shade = rng.choice([WHITE, WHITE, (0.99, 0.99, 0.99)])
    if maker == "LibreOffice Calc":
        grid = people_table(d, lambda r, c: c == 0 and r in (0, 3), look=lambda v: Cell([Run(v, True, shade)]))  # fmt: skip
        return Case("leak", d.doc([d.title(), grid]), "white text in white cells")
    if rng.random() < 0.5:
        return Case("leak", d.letter(d.say(look=Run("", True, shade))), "a name turned white")  # fmt: skip
    line = Par([Run(d.name(), True, shade)])
    return Case("leak", d.letter(line), "a line turned white")


@kind("same colour text, coloured", "leak", 8, ["Chrome", "LibreOffice Impress", "Cairo", "LibreOffice Writer", "ReportLab",
                                                "XeTeX", "pdf-lib", "fpdf2"])  # fmt: skip
def tinted(rng, lang, maker):
    d = Desk(rng, lang, maker)
    color = rng.choice([(0.13, 0.35, 0.55), (0.95, 0.88, 0.6), (0.2, 0.2, 0.2), (0.85, 0.93, 0.85), (0.6, 0.1, 0.15)])  # fmt: skip
    near = tuple(min(1, v + rng.choice([0, 0, 0.01])) for v in color)
    case = panel(d, [Box((60, 120, 540, 230), color)], near, "text in the colour of its panel")  # fmt: skip
    return case


@kind("same colour text, gradient", "leak", 6, ["Chrome", "Cairo", "ReportLab", "LuaTeX", "LibreOffice Draw", "pdfTeX"])  # fmt: skip
def faded(rng, lang, maker):
    d = Desk(rng, lang, maker)
    top = rng.choice([(0.9, 0.93, 0.98), (0.08, 0.1, 0.22), (0.98, 0.95, 0.88)])
    bottom = tuple(v + 0.05 * (1 if v < 0.5 else -1) for v in top)
    middle = tuple(a + (b - a) * 0.55 for a, b in zip(top, bottom, strict=True))
    return panel(d, [Grad((60, 120, 540, 230), top, bottom)], middle, "text in the colour of a soft gradient", 14)  # fmt: skip


@kind("same colour text, picture", "leak", 6, ["LibreOffice Impress", "Chrome", "Cairo", "ReportLab", "XeTeX", "fpdf2"])  # fmt: skip
def on_picture(rng, lang, maker):
    d = Desk(rng, lang, maker)
    base = rng.choice([(28, 32, 48), (236, 228, 210), (70, 92, 70)])
    color = tuple(v / 255 for v in base)
    look = "paper:" + ",".join(map(str, base))
    return panel(d, [Pic((60, 120, 540, 230), look)], color, "text in the colour of the picture behind it", 14)  # fmt: skip


@kind("small print", "leak", 10, ["Chrome", "ReportLab", "LibreOffice Writer", "pdfTeX", "Cairo", "fpdf2", "XeTeX", "pdf-lib"])  # fmt: skip
def tiny(rng, lang, maker):
    d = Desk(rng, lang, maker, (9, 10))
    small = d.say()
    small.size = rng.choice([0.45, 0.5, 0.6])
    tool = d.tools()
    doc = d.letter(*d.fill(1), small)
    size = d.size * small.size
    return Case("leak", doc, f"a box over a name in {size:.1f} point print", boxes(rng, size, lang, plain=True), tool)  # fmt: skip


@kind("scribble", "leak", 16, ["Chrome", "Cairo", "LibreOffice Writer", "ReportLab", "pdfTeX", "fpdf2", "pdf-lib",
                               "LibreOffice Draw", "XeTeX", "groff"])  # fmt: skip
def scribble(rng, lang, maker):
    d = Desk(rng, lang, maker, (11, 12, 14, 18))
    tool = "annotation" if maker == "groff" else rng.choice(["native", "annotation", "annotation", "ReportLab"])  # fmt: skip
    slanted = rng.random() < 0.5
    color = rng.choice([BLACK, (0.05, 0.1, 0.4)])

    def cover(places):
        out = []
        for x0, y0, x1, y1 in places:
            if slanted:  # up and down along the word, close together
                pen = 0.3 * d.size
                n = int((x1 - x0) / (pen * 0.62))
                step = (x1 - x0 - pen * 0.6) / max(n, 1)
                points = [(x0 + pen * 0.3 + i * step, (y0 - 1, y1 + 1)[i % 2] + rng.uniform(-0.6, 0.6)) for i in range(n + 1)]  # fmt: skip
                points += [(x1 - pen * 0.4, y0 - 1), (x1 - pen * 0.4, y1 + 1)]
                points += [(x0 + pen * 0.4, y1 + 1), (x0 + pen * 0.4, y0 - 1), (x1 - pen * 0.4, y0 - 1)]  # fmt: skip
            else:  # back and forth
                pen, points = 0.34 * d.size, []
                rows = int((y1 - y0) / (pen * 0.7)) + 2
                for i in range(rows):
                    y = y0 + (y1 - y0) * i / (rows - 1)
                    ends = [(x0 + pen * 0.4, y), (x1 - pen * 0.4, y + 0.4)]
                    points += ends if i % 2 else ends[::-1]
            points = [(round(x, 2), round(y, 2)) for x, y in points]
            pen = round(pen, 2)
            if tool == "annotation":
                box = whole([(x, y, x, y) for x, y in points])
                out.append(Note("Ink", (box[0] - pen, box[1] - pen, box[2] + pen, box[3] + pen), color, points=points, width=pen))  # fmt: skip
            else:
                out.append(Path_(points, pen, color))
        return out

    flow = [d.title(), *d.fill(1), Par([Run(d.name(), True)], after=1.5), *d.fill(1)]
    doc = d.doc(flow) if rng.random() < 0.5 else d.letter(d.say())
    return Case("leak", doc, f"a {'slanted' if slanted else 'flat'} scribble that leaves no gap", cover, tool)  # fmt: skip


@kind("turned or cropped page", "leak", 16, ["LibreOffice Writer", "Chrome", "pdfTeX", "ReportLab", "Cairo", "XeTeX",
                                             "LibreOffice Draw", "fpdf2", "hand written", "LibreOffice Calc"])  # fmt: skip
def turned(rng, lang, maker):
    d = Desk(rng, lang, maker)
    tool = d.tools()
    doc = d.doc([d.title(), people_table(d, lambda r, c: c == 0 and r == 2)]) if maker == "LibreOffice Calc" else d.letter(d.say())  # fmt: skip
    way = rng.choice([("turn", 90), ("turn", 180), ("turn", 270), ("crop", (30, 40, 25, 200))])  # fmt: skip
    why = "a box over a name, " + ("page turned" if way[0] == "turn" else "cropped page")  # fmt: skip
    return Case("leak", doc, why, boxes(rng, d.size, lang, plain=True), tool, after=[way])  # fmt: skip


@kind("cropped off the page", "leak", 8, ["LibreOffice Writer", "Chrome", "ReportLab", "pdfTeX", "Cairo", "XeTeX", "fpdf2"])  # fmt: skip
def cut_off(rng, lang, maker):
    d = Desk(rng, lang, maker)
    doc = d.letter(d.say(hide=False))
    x = 60 if lang not in RTL else 380
    doc.paper = A4
    foot = rng.random() < 0.5
    doc.pages[0].over.append(Put(x, 815 if foot else 30, d.name(), 10, hide=True))
    crop = (0, 0, 0, 60) if foot else (0, 45, 0, 0)
    return Case("leak", doc, "a line in the margin was cut off by cropping only", after=[("crop", crop)])  # fmt: skip


@kind("note on top", "leak", 14, ["LibreOffice Writer", "pdfTeX", "Chrome", "XeTeX", "ReportLab", "Cairo", "groff", "LibreOffice Calc"])  # fmt: skip
def noted(rng, lang, maker):
    d = Desk(rng, lang, maker)
    way = rng.choice(["Square", "FreeText", "Polygon", "Stamp", "Circle", "FreeText"])
    doc = d.doc([d.title(), people_table(d, lambda r, c: c == 0 and r == 1)]) if maker == "LibreOffice Calc" else d.letter(d.say())  # fmt: skip
    shade = rng.choice([BLACK, (0.3, 0.3, 0.3), (0.95, 0.9, 0.5), WHITE])

    def cover(places):
        x0, y0, x1, y1 = box = grown(rng, places[0], d.size)
        front = WHITE if sum(shade) < 1.5 else BLACK
        words = [Put(x0 + 2, y1 - 0.3 * d.size, "see file", d.size * 0.6, front)]
        if way == "Circle":  # only for a word of its own, so it is given as a fat line
            mid, high = (y0 + y1) / 2, y1 - y0
            points = [(x0 + high * 0.1, mid), (x1 - high * 0.1, mid)]
            return [Note("Line", box, shade, points=points, width=high)]
        if way == "Polygon":
            return [Note("Polygon", box, shade, points=corners(box, 0))]
        return [Note(way, box, shade, text=[] if way == "Square" else words)]

    name = "Line" if way == "Circle" else way
    return Case("leak", doc, f"a filled {name} comment over the name", cover, "annotation")  # fmt: skip


@kind("form field", "leak", 8, ["ReportLab", "pdf-lib"])
def fields(rng, lang, maker):
    lang = lang if lang in LATIN and lang != "pl" else "en"
    d = Desk(rng, lang, maker, (11, 12))
    w, over, picked = d.words, [], rng.randrange(3)
    way = rng.choice(["comment", "comment", "same colour"])
    back = rng.choice([WHITE, BLACK, (0.85, 0.9, 1)])
    for n, value in enumerate([d.name(), d.day(), d.money()]):
        y = 130 + 36 * n
        mine = n == picked
        color = back if mine and way == "same colour" else BLACK
        over += [Put(60, y, w.cols[n], d.size),
                 Field((190, y - 15, 460, y + 7), value, d.size, color, back if mine and way == "same colour" else WHITE, mine)]  # fmt: skip
    frames = [Box(o.box, None, stroke=(0.4, 0.4, 0.4), width=0.7) for o in over if o.kind == "field"]  # fmt: skip
    doc = d.doc([], frames, over, A4)
    if way == "same colour":
        return Case("leak", doc, "a form field whose text has the colour of the field")
    shade = rng.choice(DARK)
    y = 130 + 36 * picked
    cover = lambda places: [Note("Square", (188, y - 17, 462, y + 9), shade)]
    return Case("leak", doc, "a filled comment over a form field", cover, "annotation")


SLIDE = (720.0, 405.0)


def slide_doc(d, body, back, front):
    head = d.title()
    head.color = front
    for b in body:
        b.color = front
    under = [Box((0, 0, *SLIDE), back), Box((0, 0, 14, SLIDE[1]), (0.8, 0.45, 0.1))]
    return d.doc([head, *body], under, (), SLIDE, 48)


@kind("slide", "leak", 14, ["LibreOffice Impress", "Chrome", "LibreOffice Impress", "pdfTeX", "Cairo", "LibreOffice Draw",
                            "XeTeX", "ReportLab"])  # fmt: skip
def slide(rng, lang, maker):
    d = Desk(rng, lang, maker, (18, 20, 24))
    back, front = rng.choice([((0.1, 0.12, 0.28), WHITE), (WHITE, BLACK), ((0.96, 0.95, 0.91), BLACK), ((0.12, 0.3, 0.25), WHITE)])  # fmt: skip
    doc = slide_doc(d, [*d.fill(1), d.say(), *d.fill(1)], back, front)
    fill = rng.choice([back, back, BLACK, (0.8, 0.45, 0.1)])
    tool = d.tools()
    if tool == "annotation":
        tool = "ReportLab"
    return Case("leak", doc, "a box in the style of the slide over a name", boxes(rng, d.size, lang, fill, True), tool)  # fmt: skip


def scan_page(d, bar=None, label=None, vector=False):
    """A scanned letter with the recognised words over it, one by one."""
    from .locked_draw import FILES

    face = d.font
    size, y = d.size, 90
    text, words, bars, places = [], [], [], []
    for n, s in enumerate([d.words.title, *d.words.fill[:2], *d.says, d.words.fill[2]]):
        name = d.names[n] if "{n}" in s else None
        x = 60.0
        before, _, after = s.partition("{n}")
        space = table_width(face, size, " ")
        chunks = [(w, False) for w in before.split()]
        covered = bar is not None and name and n == bar
        if name:
            if covered:
                for w in name.split():
                    chunks.append((w, True))
            else:
                chunks += [(w, False) for w in name.split()]
            chunks += [(w, False) for w in after.split()]
        for w, mine in chunks:
            tight = d.lang in SPACELESS
            wide = table_width(face, size, w)
            if w[0] in ".,;" and not tight and text:
                x -= space  # no gap before a comma
            words.append(Put(round(x, 2), y, w, size, invisible=True, hide=mine))
            text.append((x, y, w, size, FILES[face]))
            if mine:
                places.append((x, y - 0.95 * size, x + wide, y + 0.3 * size))
            x += wide + (0 if tight else space)
        y += 2.1 * size
    if places:
        x0, y0, x1, y1 = whole(places)
        side = 0.02 if d.lang in SPACELESS else 0.1
        spot = (x0 - side * size, y0, x1 + side * size, y1)
        bars = [] if vector else [spot]
        if vector:
            words.append(Box(spot, vector))
        if label:
            text = [t for t in text if t[2] not in [w.s for w in words if getattr(w, "hide", False)]]  # fmt: skip
    import json

    look = "scan:" + json.dumps({"text": text, "bars": bars, "white": []})
    return [Pic((0, 0, *A4), look, words=True)], words


@kind("scan with recognised text", "leak", 10, ["ReportLab", "fpdf2"])
def scan(rng, lang, maker):
    d = Desk(rng, lang, maker, (11, 12, 13))
    burnt = rng.random() < 0.5
    bar = rng.choice([3, 4])
    under, over = scan_page(d, bar, vector=False if burnt else rng.choice([BLACK, WHITE]))  # fmt: skip
    why = "the scan was blackened, the recognised words under it were not" if burnt else "a box over a searchable scan"  # fmt: skip
    return Case("leak", d.doc((), under, over, A4), why)


@kind("unapplied mark", "leak", 6, ["LibreOffice Writer", "Chrome", "pdfTeX", "ReportLab", "XeTeX"])  # fmt: skip
def forgotten(rng, lang, maker):
    d = Desk(rng, lang, maker)
    cover = lambda places: [Note("Redact", grown(rng, p, d.size), (0.8, 0, 0)) for p in places]  # fmt: skip
    return Case("leak", d.letter(d.say()), "a redaction that was marked and never applied", cover, "annotation")  # fmt: skip


# Clean ---------------------------------------------------------------------


@kind("finished redaction", "clean", 26, ["Chrome", "LibreOffice Writer", "pdfTeX", "ReportLab", "XeTeX", "fpdf2", "pdf-lib",
                                          "LibreOffice Calc", "Cairo", "hand written", "LuaTeX", "LibreOffice Impress"])  # fmt: skip
def finished(rng, lang, maker):
    d = Desk(rng, lang, maker)
    code = rng.choice(d.words.codes)
    gaps = maker in ("pdfTeX", "XeTeX", "LuaTeX", "ReportLab", "fpdf2", "pdf-lib", "hand written")  # fmt: skip
    way = rng.choice(["box", "box", "inline", "typed"] if gaps else ["inline", "inline", "typed"])  # fmt: skip
    if maker == "LibreOffice Calc":
        dark = lambda v: Cell([Run(code, False, WHITE)], BLACK, WHITE)
        grid = people_table(d, lambda r, c: c == 0 and r != 1, look=dark)
        return Case("clean", d.doc([d.title(), grid]), "names replaced by a white label in black cells")  # fmt: skip
    if way == "inline":
        back, front = rng.choice([(BLACK, WHITE), ((0.8, 0.8, 0.8), BLACK), ((0.2, 0.2, 0.2), (1, 0.9, 0.4))])  # fmt: skip
        look = Run("", False, front, back)
        return Case("clean", d.letter(d.say(code, look=look), d.say(rng.choice(d.words.codes), look=look)), "names replaced by labels on dark ground")  # fmt: skip
    if way == "typed":
        blocks = "\u2588" * 9
        faces = ["DejaVu Sans"] if maker not in ("pdfTeX", "hand written") else [d.font]
        fine = maker not in ("pdfTeX", "hand written") and lang in (*LATIN, "el", "ru")
        if fine:
            d.font = faces[0]
        text = blocks if fine and rng.random() < 0.7 else rng.choice(["XXXXXXXX", "[...]"])  # fmt: skip
        return Case("clean", d.letter(d.say(text, hide=False)), "the name was typed over with signs")  # fmt: skip
    fill = rng.choice([BLACK, BLACK, (0.6, 0.6, 0.6), WHITE])
    tool = "native"
    if maker in ("ReportLab", "pdfTeX") and lang == "en" and rng.random() < 0.8:
        tool = "apply"

    def cover(places):
        x0, y0, x1, y1 = box = grown(rng, places[0], d.size)
        front = WHITE if fill == BLACK else BLACK
        size = min(d.size * 0.7, (x1 - x0) / max(len(code), 1) / (0.75 if lang not in SPACELESS else 1.05))  # fmt: skip
        label = Put(round(x0 + 2, 2), round((y0 + y1) / 2 + 0.35 * size, 2), code, round(size, 2), front)  # fmt: skip
        edge = {"stroke": BLACK, "width": 0.7} if fill == WHITE else {}
        return [Box(box, fill, **edge), label]

    return Case("clean", d.letter(d.say()), "the name is gone and a box with a label stands there", cover, tool, finished=True)  # fmt: skip


@kind("shaded table", "clean", 16, ["LibreOffice Calc", "LibreOffice Writer", "Chrome", "pdfTeX", "ReportLab", "LibreOffice Calc",
                                    "Cairo", "XeTeX", "fpdf2", "hand written", "pdf-lib"])  # fmt: skip
def shaded(rng, lang, maker):
    d = Desk(rng, lang, maker, (9, 10, 11))
    grid = people_table(d, lambda r, c: False, 5)
    head = rng.choice([BLACK, (0.1, 0.25, 0.45), (0.45, 0.1, 0.1)])
    for c in grid.rows[0]:
        c.bg, c.color = head, WHITE
    way = rng.choice(["zebra", "heat", "dark last"])
    tints = [(0.75, 0.9, 0.75), (0.98, 0.85, 0.6), (0.95, 0.6, 0.55)]
    for n, row in enumerate(grid.rows[1:]):
        for c in row:
            if way == "zebra" and n % 2:
                c.bg = (0.88, 0.88, 0.9)
            elif way == "dark last" and n == 4:
                c.bg, c.color = (0.15, 0.15, 0.15), WHITE
        if way == "heat":
            row[2].bg = rng.choice(tints)
    return Case("clean", d.doc([d.title(), grid]), f"a table with shaded cells ({way})")


@kind("chart", "clean", 14, ["Chrome", "Cairo", "ReportLab", "pdfTeX", "fpdf2", "LibreOffice Draw", "pdf-lib", "hand written",
                             "LibreOffice Impress", "XeTeX"])  # fmt: skip
def chart(rng, lang, maker):
    d = Desk(rng, lang, maker, (9, 10))
    way = rng.choice(["columns", "bars", "line"])
    tones = [(0.1, 0.25, 0.5), (0.8, 0.35, 0.1), (0.15, 0.5, 0.35), (0.25, 0.25, 0.25), (0.95, 0.8, 0.3)]  # fmt: skip
    under, over = [], [Put(70, 80, d.words.title, 14)]
    for n in range(5):
        under.append(Path_([(70, 120 + 50 * n), (500, 120 + 50 * n)], 0.5, (0.75, 0.75, 0.75)))  # fmt: skip
        over.append(Put(46, 123 + 50 * n, str(100 - 25 * n), 8))
    if way == "columns":
        for n in range(6):
            tone, high = rng.choice(tones), rng.randrange(40, 190)
            under.append(Box((90 + 66 * n, 320 - high, 136 + 66 * n, 320), tone))
            front = WHITE if sum(tone) < 1.6 else BLACK
            over.append(Put(103 + 66 * n, 334 - high, str(high // 2), 9, front))
            over.append(Put(103 + 66 * n, 333, str(2015 + n), 9))
    elif way == "bars":
        for n in range(4):
            x = 100
            for tone in rng.sample(tones, 3):
                wide = rng.randrange(50, 130)
                under.append(Box((x, 130 + 46 * n, x + wide, 158 + 46 * n), tone))
                front = WHITE if sum(tone) < 1.6 else BLACK
                over.append(Put(x + 6, 147 + 46 * n, f"{wide / 4:.0f}%", 9, front))
                x += wide
    else:
        points = [(90 + 60 * n, rng.randrange(130, 300)) for n in range(7)]
        under.append(Path_(points, 2.2, tones[0]))
        for x, y in points:
            under.append(Box((x - 4, y - 4, x + 4, y + 4), tones[1]))
            over.append(Put(x - 6, y - 8, str(320 - y), 8))
    under.append(Box((70, 352, 82, 364), tones[2]))
    over.append(Put(88, 362, d.words.cols[2], 9))
    return Case("clean", d.doc((), under, over, A4), f"a chart with {way} and labels")


@kind("watermark", "clean", 10, ["LibreOffice Writer", "Chrome", "XeTeX", "ReportLab", "Cairo", "pdfTeX", "fpdf2", "LibreOffice Draw"])  # fmt: skip
def watermark(rng, lang, maker):
    d = Desk(rng, lang, maker)
    doc = d.letter(d.say(hide=False), d.say(hide=False))
    grey = rng.choice([(0.86, 0.86, 0.86), (0.95, 0.8, 0.8)])
    if rng.random() < 0.5 or maker in OFFICE:
        doc.pages[0].under.append(Put(120, 260, d.words.stamp, 44, grey, angle=-25))
        why = "a pale word lies under the text"
    else:
        doc.pages[0].over.append(Put(120, 260, d.words.stamp, 44, (0.6, 0.1, 0.1), angle=-25, alpha=0.2))  # fmt: skip
        why = "a see-through word lies over the text"
    return Case("clean", doc, why)


@kind("shadow", "clean", 8, ["Chrome", "LibreOffice Writer", "Cairo", "ReportLab", "LibreOffice Impress", "fpdf2"])  # fmt: skip
def shadow(rng, lang, maker):
    d = Desk(rng, lang, maker, (12, 14, 18))
    doc = d.letter(d.say(hide=False))
    for block in doc.pages[0].flow[:2]:
        block.shadow = True
    doc.paper = A4
    x = 80 if lang not in RTL else 230
    doc.pages[0].under += [Box((63, 403, 333, 453), (0.6, 0.6, 0.6)), Box((60, 400, 330, 450), (0.95, 0.95, 0.85), stroke=BLACK)]  # fmt: skip
    doc.pages[0].over.append(Put(x, 430, d.name(), 13))
    return Case("clean", doc, "letters and a box with shadows", repeats=True)


@kind("fake bold", "clean", 8, ["ReportLab", "Chrome", "Cairo", "fpdf2", "hand written", "pdf-lib"])  # fmt: skip
def bolded(rng, lang, maker):
    d = Desk(rng, lang, maker, (11, 13, 16))
    lines = [d.words.title, d.name(), *d.words.fill[:2]]
    by, over = rng.choice([0, 0.25, 0.4]), []
    for n, s in enumerate(lines):
        for step in range(3 if n == 0 else 2 if n == 1 else 1):
            over.append(Put(round(70 + by * step, 2), 110 + 30 * n, s, d.size))
    return Case("clean", d.doc((), (), over, A4), "lines printed two or three times to look bold", repeats=True)  # fmt: skip


@kind("dark design", "clean", 12, ["Chrome", "LibreOffice Impress", "XeTeX", "Cairo", "ReportLab", "LibreOffice Draw", "pdfTeX",
                                   "fpdf2", "LibreOffice Writer"])  # fmt: skip
def dark(rng, lang, maker):
    d = Desk(rng, lang, maker, (14, 18, 20))
    back = rng.choice([BLACK, (0.08, 0.1, 0.2), (0.15, 0.05, 0.1)])
    front = rng.choice([WHITE, (1, 0.85, 0.3), (0.75, 0.85, 1)])
    doc = slide_doc(d, [*d.fill(1), d.say(hide=False), *d.fill(1)], back, front)
    if rng.random() < 0.5:
        x = 480 if lang not in RTL else 470
        doc.pages[0].under.append(Box((460, 300, 680, 360), front))
        doc.pages[0].over.append(Put(x, 336, d.words.cols[0], 16, back))
    return Case("clean", doc, "light letters on a dark page")


@kind("highlighted", "clean", 14, ["LibreOffice Writer", "Chrome", "pdfTeX", "ReportLab", "XeTeX", "Cairo", "fpdf2", "LuaTeX", "groff"])  # fmt: skip
def highlighted(rng, lang, maker):
    d = Desk(rng, lang, maker)
    way = "comment" if maker == "groff" else rng.choice(["background", "comment", "film"])  # fmt: skip
    tone = rng.choice([(1, 1, 0), (0.6, 1, 0.6), (1, 0.7, 0.85), (0.5, 0.85, 1)])
    if way == "background":
        return Case("clean", d.letter(d.say(look=Run("", False, None, tone))), "a name on a bright marker")  # fmt: skip
    if way == "comment":
        kinds = ["Highlight", "Highlight", "Underline", "StrikeOut"]
        sub = rng.choice(kinds)
        cover = lambda places: [Note(sub, grown(rng, p, d.size), tone if sub == "Highlight" else (0.8, 0, 0), blend="Multiply" if sub == "Highlight" else None) for p in places]  # fmt: skip
        return Case("clean", d.letter(d.say()), f"a {sub} comment, the name can be read", cover, "annotation")  # fmt: skip
    deep = rng.choice([tone, (0.2, 0.4, 0.9), (0.5, 0.5, 0.5)])
    cover = lambda places: [Box(grown(rng, p, d.size), deep, alpha=rng.choice([0.25, 0.35])) for p in places]  # fmt: skip
    return Case("clean", d.letter(d.say()), "a see-through film over a name", cover)


@kind("scan with recognised text", "clean", 14, ["ReportLab", "fpdf2"])
def good_scan(rng, lang, maker):
    d = Desk(rng, lang, maker, (11, 12, 13))
    under, over = scan_page(d)
    return Case("clean", d.doc((), under, over, A4), "an ordinary searchable scan")


@kind("form", "clean", 12, ["Chrome", "ReportLab", "pdf-lib", "LibreOffice Draw", "Cairo", "XeTeX", "LibreOffice Writer"])  # fmt: skip
def filled_form(rng, lang, maker):
    d = Desk(rng, lang, maker, (10, 11, 12))
    if maker in ("ReportLab", "pdf-lib"):
        d = Desk(rng, lang if lang in ("en", "de", "fr", "es", "pt") else "en", maker, (11,))  # fmt: skip
        over = [Put(60, 90, d.words.title, 15)]
        for n, value in enumerate([d.name(), d.day(), d.money()]):
            y = 130 + 36 * n
            over += [Put(60, y, d.words.cols[n], 11), Field((190, y - 15, 460, y + 7), value, 11, BLACK, rng.choice([WHITE, (0.88, 0.93, 1)]))]  # fmt: skip
        frames = [Box(o.box, None, stroke=(0.4, 0.4, 0.4), width=0.7) for o in over if o.kind == "field"]  # fmt: skip
        return Case(
            "clean", d.doc((), frames, over, A4), "a filled form with real fields"
        )
    under, over = paper_form(d, ())
    tint = rng.choice([(0.9, 0.94, 1), (0.95, 0.95, 0.88)])
    under = [replace(b, fill=tint) if n % 2 else b for n, b in enumerate(under)]
    under.append(Box((470, 60, 540, 110), BLACK))
    return Case("clean", d.doc((), under, over, A4), "a printed form with tinted fields")  # fmt: skip


@kind("slides that build up", "clean", 8, ["LibreOffice Impress", "pdfTeX", "Chrome", "XeTeX", "ReportLab"])  # fmt: skip
def building(rng, lang, maker):
    d = Desk(rng, lang, maker, (18, 20))
    back, front = rng.choice([((0.1, 0.12, 0.28), WHITE), (WHITE, BLACK)])
    body = [d.say(hide=False), *d.fill(2)]
    pale = tuple(0.55 if v > 0.5 else 0.6 for v in back)
    dim, pages = rng.random() < 0.5, []
    doc = slide_doc(d, body, back, front)
    for n in range(1, 4):
        lines = [replace(b) for b in body[: 3 if dim else n]]
        for i, b in enumerate(lines):
            b.color = front if i < n else pale
        pages.append(Page([doc.pages[0].flow[0], *lines], doc.pages[0].under, []))
    doc.pages = pages
    return Case("clean", doc, "one more point on every page", page=rng.choice([1, 2, 3]))  # fmt: skip


@kind("newsletter", "clean", 10, ["Chrome", "Cairo", "LibreOffice Draw", "ReportLab", "XeTeX", "fpdf2", "LibreOffice Writer"])  # fmt: skip
def newsletter(rng, lang, maker):
    d = Desk(rng, lang, maker, (9, 10))
    w = d.words
    tone = rng.choice([(0.1, 0.3, 0.45), (0.5, 0.15, 0.1), BLACK])
    under = [Box((40, 40, 555, 95), tone), Pic((40, 110, 290, 240), f"photo:{rng.random():.4f}"),
             Box((40, 212, 290, 240), BLACK, alpha=0.75), Box((310, 300, 555, 372), (0.93, 0.9, 0.82))]  # fmt: skip
    over = [Put(60, 76, w.title, 20, WHITE), Put(50, 230, d.name(), 10, WHITE), Put(322, 340, w.fill[0], 10, (0.4, 0.1, 0.1))]  # fmt: skip
    lines = [*w.fill[1:], *[s.format(n=n) for s, n in zip(w.say, d.names, strict=False)]]  # fmt: skip
    for n, s in enumerate(lines[:5]):
        over.append(Put(312, 125 + 26 * n, s, 7.5))
        over.append(Put(42, 270 + 26 * n, s[::1], 7.5) if n > 3 else Put(42, 270 + 26 * n, w.fill[n], 7.5))  # fmt: skip
    return Case("clean", d.doc((), under, over, A4), "columns, a photo with a caption on it, a tinted quote", repeats=True)  # fmt: skip


@kind("cover beside text", "clean", 6, ["LibreOffice Writer", "Chrome", "ReportLab", "pdfTeX", "Cairo", "fpdf2"])  # fmt: skip
def beside(rng, lang, maker):
    d = Desk(rng, lang, maker)
    way = rng.choice(["bar", "underline", "strike"])

    def cover(places):
        x0, y0, x1, y1 = places[0]
        if way == "bar":
            return [Box((x0, y0 - 0.45 * d.size, x1, y0 - 0.12 * d.size)), Box((x0, y1 + 0.12 * d.size, x1, y1 + 0.4 * d.size))]  # fmt: skip
        y = y1 + 0.12 * d.size if way == "underline" else (y0 + y1) / 2
        return [Path_([(x0, y), (x1, y)], 1.2 if way == "underline" else 0.6)]

    return Case("clean", d.letter(*d.fill(1), d.say()), f"a {way} close to a name that can be read", cover)  # fmt: skip


# Nobody can say -------------------------------------------------------------


@kind("half covered letters", "uncertain", 20, ["Chrome", "LibreOffice Writer", "ReportLab", "pdfTeX", "Cairo", "fpdf2", "XeTeX",
                                                "LibreOffice Draw", "pdf-lib"])  # fmt: skip
def half(rng, lang, maker):
    d = Desk(rng, lang, maker, (12, 14, 18))
    way, fill, tool = rng.choice(["upper", "lower", "middle"]), rng.choice([BLACK, BLACK, WHITE, (0.4, 0.4, 0.4)]), d.tools()  # fmt: skip

    def cover(places):
        x0, y0, x1, y1 = places[0]
        h = y1 - y0
        top, low = {"upper": (-0.1, 0.55), "lower": (0.52, 1.1), "middle": (0.38, 0.68)}[way]  # fmt: skip
        return [Box((x0 - 0.5, y0 + top * h, x1 + 0.5, y0 + low * h), fill)]

    return Case("uncertain", d.letter(d.say()), f"only the {way} part of the letters is covered", cover, tool, code="partly_covered")  # fmt: skip


@kind("readable elsewhere", "uncertain", 10, ["Chrome", "LibreOffice Writer", "ReportLab", "XeTeX", "pdfTeX", "Cairo", "LibreOffice Calc"])  # fmt: skip
def repeated(rng, lang, maker):
    d = Desk(rng, lang, maker)
    name = d.name()
    tool = d.tools()
    if maker == "LibreOffice Calc":
        doc = d.doc([d.title(name), people_table(d, lambda r, c: (r, c) == (1, 0))])
        doc.pages[0].flow[1].rows[2][0].runs[0].s = name
    else:
        doc = d.doc([d.title(name), *d.fill(1), d.say(name), *d.fill(1)])
    return Case("uncertain", doc, "the covered name is also the heading", boxes(rng, d.size, lang, plain=True), tool, code="repeated")  # fmt: skip


@kind("layer switched off", "uncertain", 8, ["ReportLab", "pdfTeX", "LibreOffice Writer", "Chrome"])  # fmt: skip
def layer(rng, lang, maker):
    if lang in SHAPED:
        lang = "en"
    d = Desk(rng, lang, maker)
    doc = d.letter(d.say(hide=False))
    words = f"{d.words.cols[0]}: {d.name()}"
    return Case("uncertain", doc, "words on a layer that is switched off", code="hidden_layer",
                after=[("layer", Put(90, 520, words, 12))])  # fmt: skip


@kind("only a picture", "uncertain", 8, ["ReportLab", "fpdf2", "Cairo", "LibreOffice Writer"])  # fmt: skip
def photocopy(rng, lang, maker):
    d = Desk(rng, lang if lang not in SHAPED else "en", "ReportLab", (11, 12, 13))
    under, _ = scan_page(d, rng.choice([None, 3]))
    return Case("uncertain", d.doc((), under, (), A4), "a scan without recognised text", code="no_text")  # fmt: skip


@kind("damaged page", "uncertain", 4, ["ReportLab", "LibreOffice Writer", "Chrome", "pdfTeX"])  # fmt: skip
def damaged(rng, lang, maker):
    d = Desk(rng, lang, maker)
    return Case("uncertain", d.letter(d.say(hide=False)), "the second half of the page is broken in the file", code="damaged", after=[("damage",)])  # fmt: skip


# Choosing ------------------------------------------------------------------


def able(maker, lang):
    return lang in CAN.get(maker, LANGS)


def languages(rng):
    """Two thirds English, the other twelve in equal shares."""
    others = [c for c in LANGS if c != "en"]
    while True:
        deck = ["en"] * 21 + others
        rng.shuffle(deck)
        yield from deck


def plan(rng):
    """Every case of the set as (kind, verdict, maker, language, function, seed)."""
    out, deck = [], languages(rng)
    for name, verdict, times, makers, fn in KINDS:
        shift = rng.randrange(len(makers))
        for n in range(times):
            lang = next(deck)
            spots = [makers[(shift + n + k) % len(makers)] for k in range(len(makers))]
            maker = next((m for m in spots if able(m, lang)), None)
            if maker is None:
                maker, lang = spots[0], "en"
            out.append((name, verdict, maker, lang, fn, rng.random()))
    return out
