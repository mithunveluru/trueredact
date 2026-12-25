"""The set for the one final run. If you work on the detection engine, stop reading here.

Nothing in it, not the seed, wording, names, page sizes, layouts nor covers, is
taken from the other two sets. Its answers were checked with poppler and frozen
before any engine saw a file. `python -m survey` refuses to run it unasked.
"""

import io
import re
from dataclasses import replace
from itertools import cycle

import pikepdf

from . import draw
from .docs import odf
from .draw import (
    BLACK,
    FONTS,
    WHITE,
    Annot,
    Line,
    Picture,
    Rect,
    Sheet,
    Text,
    scanned,
    width,
)
from .page import Plan, shrink
from .papers import EVERY, marked, natural, styled

_T = "/usr/share/fonts/truetype"
FONTS |= {
    "Open Sans": f"{_T}/open-sans/OpenSans-Regular.ttf",
    "Roboto": f"{_T}/roboto/unhinted/RobotoTTF/Roboto-Regular.ttf",
    "Tinos": f"{_T}/croscore/Tinos-Regular.ttf",
    "Comfortaa": f"{_T}/comfortaa/Comfortaa-Regular.ttf",
    "Liberation Sans Narrow": f"{_T}/liberation/LiberationSansNarrow-Regular.ttf",
}
FACES = ["Open Sans", "Roboto", "Tinos", "Comfortaa", "Liberation Sans Narrow"]
PEOPLE = [
    "Rosalind Thackeray", "Anselm Birkholz", "Yewande Balogun", "Cormac Delahunty",
    "Ottoline Marsh", "Vikram Subhedar", "Freja Nyborg", "Gustavo Pereyra",
    "Salome Kvirikashvili", "Bartholomew Quince", "Mei Tanaka", "Ruaridh McPhail",
    "Delphine Aubert", "Kofi Asante", "Zuzanna Pawlak", "Humphrey Oldcastle",
]  # fmt: skip
NOTES = [
    "Refunds are paid within ten working days.",
    "Bring this sheet to your next appointment.",
    "The board will vote again in the autumn.",
    "Keys must be handed back to the caretaker.",
    "Prices are valid until the end of the month.",
    "Copies were sent to both insurers.",
]
PHRASES = [
    "Dear {n}, thank you for your letter.",
    "The keys were given to {n} on Monday.",
    "Driver: {n}, licence checked.",
    "Emergency contact {n}",
    "{n} asked for a refund twice.",
    "A loan to {n} was refused by the bank.",
]
GREEK = ["Ευτυχία Λαμπράκη", "Σταύρος Μανιάτης", "Ζωή Παππά"]
ACCENTS = ["Nguyễn Thị Hạnh", "Ağrı Şükrü Öztürk", "Dóra Szőke"]
SIZES = {
    "letter": (612.0, 792.0), "a5": (420.0, 595.0), "slide": (960.0, 540.0),
    "legal": (612.0, 1008.0), "a3": (1191.0, 842.0), "receipt": (300.0, 640.0),
}  # fmt: skip
INKS = [BLACK, (0.05, 0.05, 0.08), (0.12, 0.2, 0.12), (0.45, 0.0, 0.1)]

LAYOUTS = []


def layout(style, times=2):
    def keep(fn):
        LAYOUTS.append((style, fn, times))
        return fn

    return keep


class Desk:
    """A page to put things on, line by line or anywhere."""

    def __init__(self, rng, size="letter", points=None, font=None, y=90, x=48):
        self.rng, self.sheet = rng, Sheet(size=SIZES[size])
        self.font = font or rng.choice(FACES)
        self.points = points or rng.choice([7.5, 9, 10, 11, 12.5, 16])
        self.x, self.y = x, y
        self.people = rng.sample(PEOPLE, len(PEOPLE))

    def put(self, s, x=None, y=None, size=None, **kw):
        flow = y is None
        x, y, size = (
            self.x if x is None else x,
            self.y if flow else y,
            size or self.points,
        )
        assert draw.has_glyphs(kw.get("font", self.font), s), (self.font, s)
        size = min(
            size, size * (self.sheet.size[0] - 45 - x) / width(self.font, size, s)
        )
        t = self.sheet.add(
            Text(x, round(y, 2), s, kw.pop("font", self.font), round(size, 2), **kw)
        )
        if flow:
            self.y += 1.7 * self.points
        return t

    def notes(self, n):
        for s in self.rng.sample(NOTES, n):
            self.put(s)

    def phrase(self, name=None, **kw):
        name = name or self.people.pop()
        return self.put(self.rng.choice(PHRASES).format(n=name), **kw), name

    def over(self, t, part=None, side=None, tall=None):
        """A cover a little larger than the ink."""
        side = self.rng.uniform(0.02, 0.18) if side is None else side
        tall = self.rng.uniform(0.06, 0.22) if tall is None else tall
        return t.box(part, (side * t.size, tall * t.size))


def leak(d, text, why, boxes=(), **kw):
    return Plan(d.sheet, "leak", text, why, [shrink(b) for b in boxes], **kw)


def clean(d, why, where, **kw):
    return Plan(d.sheet, "clean", None, why, place=where, **kw)


def unsure(d, why, code, where, **kw):
    return Plan(d.sheet, "uncertain", None, why, code=code, place=where, **kw)


# Work on finished files ----------------------------------------------------


def on_layer(sheet, shown, title):
    """Adds a sheet to a file as an optional layer that is on or off."""

    def add(data):
        pdf = pikepdf.open(io.BytesIO(data))
        page = pdf.pages[0]
        over = pikepdf.open(io.BytesIO(draw.draw("ReportLab", sheet)))
        form = pdf.copy_foreign(over.pages[0].as_form_xobject())
        group = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.OCG, Name=title))
        form.OC = group
        page.contents_add(b"q", prepend=True)
        name = page.add_resource(form, pikepdf.Name.XObject)
        page.contents_add(f"Q q {name} Do Q".encode())
        pdf.Root.OCProperties = pikepdf.Dictionary(
            OCGs=[group],
            D=pikepdf.Dictionary(
                Order=[group], ON=[group] if shown else [], OFF=[] if shown else [group]
            ),
        )
        return draw.save(pdf)

    return add


def fields(values, notes=()):
    """Adds text fields with their values, then comments above them."""

    def add(data):
        pdf = pikepdf.open(io.BytesIO(data))
        page = pdf.pages[0]
        high = float(page.mediabox[3])
        helv = pdf.make_indirect(
            pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1,
                               BaseFont=pikepdf.Name.Helvetica,
                               Encoding=pikepdf.Name.WinAnsiEncoding)
        )  # fmt: skip
        made = []
        for n, (box, value) in enumerate(values):
            x0, y0, x1, y1 = box
            look = pdf.make_stream(
                f"/Tx BMC q BT /Helv 11 Tf 0 g 3 {(y1 - y0) / 2 - 4:.2f} Td ({value}) Tj ET Q EMC".encode()
            )
            look.Type, look.Subtype = pikepdf.Name.XObject, pikepdf.Name.Form
            look.BBox = [0, 0, x1 - x0, y1 - y0]
            look.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(Helv=helv))
            made.append(pdf.make_indirect(pikepdf.Dictionary(
                Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Widget, FT=pikepdf.Name.Tx,
                T=f"field{n}", V=value, DA="/Helv 11 Tf 0 g", F=4,
                Rect=[x0, high - y1, x1, high - y0], AP=pikepdf.Dictionary(N=look),
            )))  # fmt: skip
        page.Annots = pdf.make_indirect(pikepdf.Array(made))
        pdf.Root.AcroForm = pikepdf.Dictionary(
            Fields=made, DA="/Helv 11 Tf 0 g",
            DR=pikepdf.Dictionary(Font=pikepdf.Dictionary(Helv=helv)),
        )  # fmt: skip
        return draw.annotate(draw.save(pdf), list(notes))

    return add


# Leaks ---------------------------------------------------------------------


@layout("part of a line", 4)
def mail(rng):
    d = Desk(rng, rng.choice(["letter", "a5"]))
    first, last = d.people.pop().split()
    address = f"{first}.{last}@example.org".lower()
    d.put("Subject: open invoice", size=d.points * 1.3)
    d.y += d.points
    t = d.put(f"From: {address} (sent 08:14)")
    d.sheet.rect(d.over(t, address))
    d.notes(2)
    t2 = d.sheet.ops[-1]
    d.sheet.add(Line([(48, t2.y + 14), (300, t2.y + 14)], 0.5))
    return leak(d, address, "box over an address, drawn before the rest of the page",
                [d.over(t, address, 0, 0)])  # fmt: skip


@layout("part of a line", 3)
def foreign(rng):
    script, names, phrase = rng.choice(
        [("greek", GREEK, "Ο μάρτυρας {n} ήρθε στις εννέα."),
         ("accents", ACCENTS, "The parcel for {n} came back.")]
    )  # fmt: skip
    d = Desk(
        rng,
        "a5",
        font="Open Sans" if script == "accents" else rng.choice(["Tinos", "Roboto"]),
    )
    name = rng.choice(names)
    t = d.put(phrase.format(n=name))
    d.sheet.rect(d.over(t, name), rng.choice(INKS))
    return leak(d, name, "box over a name", [d.over(t, name, 0, 0)], script=script)


@layout("form", 4)
def printed_form(rng):
    d = Desk(rng, "letter", points=10)
    values = [d.people.pop(), f"{rng.randrange(10, 28)}.0{rng.randrange(1, 9)}.19{rng.randrange(50, 99)}",
              f"{rng.randrange(2, 90)} Harbour Lane"]  # fmt: skip
    chosen = sorted(rng.sample(range(3), rng.choice([1, 2])))
    covers = []
    for n, (tag, value) in enumerate(
        zip(("Name", "Born", "Street"), values, strict=True)
    ):
        cell = (150, 100 + 34 * n, 440, 126 + 34 * n)
        d.sheet.rect(cell, None, stroke=(0.4, 0.4, 0.4), width=0.7)
        d.put(tag, y=cell[3] - 8)
        d.put(value, x=156, y=cell[3] - 8)
        if n in chosen:
            covers.append((cell[0] + 2, cell[1] + 3, cell[2] - 2, cell[3] - 3))
    d.sheet.add(*[Rect(c) for c in covers])
    return leak(
        d,
        " ".join(values[n] for n in chosen),
        "whole cells of a form are blacked out",
        covers,
    )


@layout("form field", 3)
def field_covered(rng):
    d = Desk(rng, "letter", points=11)
    d.put("Applicant")
    value, box = d.people.pop(), (150, 120, 420, 142)
    d.put("Signed in the office", y=230)
    inner = Text(153, 135, value, "Liberation Sans", 11)
    note = Annot("Square", (148, 118, 422, 144))
    bare = replace(d.sheet, ops=[*d.sheet.ops, inner])
    return leak(d, value, "a filled comment lies over a form field", place=[inner.box(None, 0)],
                bare=bare, after=fields([(box, value)], [note]))  # fmt: skip


@layout("same colour background", 6)
def camouflage(rng):
    d = Desk(rng, rng.choice(["letter", "a5"]), points=rng.choice([9, 11, 16]))
    d.notes(1)
    name, color = (
        d.people.pop(),
        rng.choice([(0.1, 0.1, 0.1), (0.9, 0.9, 0.85), (0.2, 0.5, 0.3)]),
    )
    near = tuple(min(1, v + rng.choice([0, 0.012])) for v in color)
    kind = rng.choice(["row", "tag", "split"])
    t = Text(120, round(d.y + 20, 2), name, d.font, d.points, near)
    x0, y0, x1, y1 = d.over(t, None, 0.6, 0.35)
    if kind == "row":
        d.sheet.rect((40, y0, d.sheet.size[0] - 40, y1), color)
    elif kind == "tag":
        d.sheet.rect((x0, y0, x1, y1), color)
    else:
        cut = (x0 + x1) / 2
        d.sheet.add(
            Rect((x0, y0, cut + 0.5, y1), color), Rect((cut, y0, x1, y1), color)
        )
    d.sheet.add(t)
    d.y = y1 + 30
    d.notes(2)
    return leak(
        d, name, f"text in the colour of the {kind} behind it", [(x0, y0, x1, y1)]
    )


@layout("image over text", 6)
def pasted(rng):
    d = Desk(rng, rng.choice(["letter", "legal"]))
    d.notes(1)
    t, name = d.phrase()
    look = rng.choice(["black", "white", f"photo{rng.randrange(20, 90)}"])
    d.sheet.add(Picture(d.over(t, name, 0.2, 0.25), look))
    d.notes(2)
    return leak(d, name, f"opaque picture ({look}) pasted over a name")


@layout("slide", 4)
def slide_leak(rng):
    d = Desk(rng, "slide", points=22, y=150)
    back, front = rng.choice([((0.08, 0.1, 0.25), WHITE), ((0.97, 0.95, 0.9), BLACK)])
    d.sheet.rect((0, 0, 960, 540), back)
    d.put("Team changes", y=80, size=34, color=front)
    t, name = d.phrase(color=front)
    d.put("Next review in spring", color=front)
    box = d.over(t, name)
    d.sheet.rect(box, rng.choice([BLACK, back]))
    return leak(d, name, "a box in the slide's own style over a name", [box])


@layout("hidden layer", 2)
def layer_cover(rng):
    d = Desk(rng)
    t, name = d.phrase()
    d.notes(2)
    cover = Sheet([Rect(d.over(t, name))], d.sheet.size)
    return leak(d, name, "the box is on a layer that is switched on",
                after=on_layer(cover, True, "Marks"))  # fmt: skip


@layout("thick outline", 2)
def fat_frame(rng):
    d = Desk(rng, points=rng.choice([10, 14]))
    t, name = d.phrase()
    x0, y0, x1, y1 = box = d.over(t, name)
    half = (y1 - y0) / 4
    d.sheet.rect((x0 + half, y0 + half, x1 - half, y1 - half), None, stroke=BLACK,
                 width=round(2 * half + 0.4, 2))  # fmt: skip
    return leak(d, name, "an outline so thick that it fills itself", [shrink(box, 0.3)])


@layout("hatched box", 2)
def hatch(rng):
    d = Desk(rng, points=rng.choice([11, 16]))
    t, name = d.phrase()
    x0, y0, x1, y1 = box = d.over(t, name)
    count = int((x1 - x0) / 4)
    step = (x1 - x0) / count
    for n in range(count):
        x = x0 + (n + 0.5) * step
        d.sheet.add(Line([(x, y0), (x, y1)], round(step + 0.5, 2)))
    return leak(d, name, "upright strokes that touch each other", [box])


@layout("several lines", 3)
def till(rng):
    d = Desk(rng, "receipt", points=10, x=42)
    d.put("RECEIPT", size=16)
    names, boxes = [], []
    for tag in ("Waiter", "Guest", "Card"):
        name = d.people.pop()
        t = d.put(f"{tag}: {name}")
        box = d.over(t, name, 0.05, 0.1)
        d.sheet.rect(box, rng.choice(INKS))
        d.put(f"{rng.randrange(2, 60)}.50 paid", size=8)
        names.append(name)
        boxes.append(box)
    return leak(d, " ".join(names), "each box painted right after its own line", boxes)


@layout("inside a word", 2)
def phone(rng):
    d = Desk(rng)
    part = f"{rng.randrange(100000, 999999)}"
    t = d.put(f"Call +49{part}77 before noon.")
    box = d.over(t, part, 0, 0.1)
    d.sheet.rect(box, rng.choice(INKS))
    d.notes(1)
    return leak(d, part, "the middle of a phone number", [box])


@layout("replaced text", 2)
def swapped(rng):
    d = Desk(rng, points=rng.choice([11, 12.5]))
    t, name = d.phrase()
    box = d.over(t, name)
    d.sheet.rect(box, (0.93, 0.93, 0.93))
    label = d.sheet.add(
        Text(box[0] + 3, t.y, "Person A", t.font, t.size * 0.7, (0.35, 0.35, 0.35))
    )
    return leak(d, name, "a pale box with another name on it", labels=[label])


@layout("scan with text layer", 3)
def scan_leak(rng):
    d = Desk(rng, "letter", points=11, font="Tinos")
    d.sheet.size = (595.0, 842.0)
    lines = [d.phrase(invisible=True) for _ in range(5)]
    d.sheet.ops.insert(0, scanned([t for t, _ in lines]))
    t, name = lines[rng.randrange(5)]
    box = d.over(t, name, 0.1, 0.25)
    d.sheet.rect(box, rng.choice([BLACK, WHITE]))
    return leak(d, name, "box over one name of a searchable scan", [box])


@layout("unapplied redact mark", 2)
def forgotten(rng):
    d = Desk(rng, "legal")
    t, name = d.phrase()
    d.notes(2)
    d.sheet.add(Annot("Redact", d.over(t, name, 0.05, 0.1), rng.choice([BLACK, WHITE])))
    return leak(d, name, "a mark that was never applied")


@layout("shape annotation", 3)
def comment(rng):
    d = Desk(rng)
    t, name = d.phrase()
    x0, y0, x1, y1 = box = d.over(t, name, 0.1, 0.15)
    if rng.random() < 0.5:
        lean = 2.5
        points = [(x0, y0), (x1 + lean, y0), (x1, y1), (x0 - lean, y1)]
        d.sheet.add(
            Annot(
                "Polygon", (x0 - lean, y0, x1 + lean, y1), (0.3, 0, 0.3), points=points
            )
        )
    else:
        d.sheet.add(Annot("FreeText", box, (0.8, 0.8, 0.8)))
    return leak(d, name, "opaque comment over the name", [box])


@layout("black highlight annotation", 2)
def dark_marker(rng):
    d = Desk(rng)
    t, name = d.phrase()
    d.notes(1)
    d.sheet.add(Annot("Highlight", d.over(t, name), blend="Darken"))
    return leak(
        d, name, "black highlight comment that darkens", [d.over(t, name, 0, 0)]
    )


@layout("one box over many lines", 2)
def address(rng):
    d = Desk(rng, "a5", points=rng.choice([9, 11]))
    lines = [
        d.put(s)
        for s in (d.people.pop(), f"{rng.randrange(3, 99)} Mill Road", "Port Ellery")
    ]
    boxes = [d.over(t, None, 0.2, 0.1) for t in lines]
    box = (boxes[0][0], boxes[0][1], max(b[2] for b in boxes), boxes[-1][3])
    d.y += 10
    d.notes(2)
    d.sheet.rect(box, rng.choice(INKS))
    return leak(d, " ".join(t.s for t in lines), "one box over an address", [box])


@layout("box per word", 2)
def per_word(rng):
    d = Desk(rng, points=rng.choice([10, 16]))
    t, name = d.phrase()
    boxes = [d.over(t, w, 0.03, 0.12) for w in name.split()]
    d.sheet.add(*[Rect(b) for b in reversed(boxes)])
    return leak(d, name, "a box on each word, the last word first", boxes)


# Not decidable -------------------------------------------------------------


@layout("half covered letters", 8)
def partial(rng):
    d = Desk(rng, points=rng.choice([11, 16, 24, 30]))
    t, name = d.phrase()
    x0, y0, x1, y1 = t.box(name, 0)
    third = (y1 - y0) / 3
    where = rng.choice(["upper", "lower", "middle"])
    top, bottom = {"upper": (y0 - 2, y0 + 1.5 * third), "lower": (y0 + 1.5 * third, y1 + 2),
                   "middle": (y0 + 0.95 * third, y0 + 2.05 * third)}[where]  # fmt: skip
    d.sheet.rect((x0, top, x1, bottom), rng.choice([BLACK, WHITE, (0.5, 0.5, 0.5)]))
    d.y += d.points
    d.notes(1)
    return unsure(d, f"only the {where} part of the letters is covered", "partly_covered",
                  [(x0, y0, x1, y1)])  # fmt: skip


@layout("text repeated elsewhere", 2)
def heading(rng):
    d = Desk(rng)
    name = d.people.pop()
    d.put(f"File on {name}", size=20)
    d.y += 12
    t, _ = d.phrase(name)
    d.sheet.rect(d.over(t, name))
    return unsure(d, "the covered name is also the title", "repeated", [t.box(name, 0)])


@layout("hidden layer", 5)
def layer_text(rng):
    d = Desk(rng, rng.choice(["letter", "a5"]))
    d.notes(3)
    t = Text(60, 330, f"Internal note about {d.people.pop()}", "Tinos", d.points)
    bare = replace(d.sheet, ops=[*d.sheet.ops, t])
    return unsure(d, "text on a layer that is switched off", "hidden_layer", [t.box(None, 0)],
                  bare=bare, after=on_layer(Sheet([t], d.sheet.size), False, "Internal"))  # fmt: skip


@layout("scan without text", 1)
def photocopy(rng):
    d = Desk(rng)
    d.sheet.add(Picture((0, 0, 612, 792), "scan:" + "\n".join(rng.sample(NOTES, 4))))
    return unsure(d, "a picture of a page", "no_text", [])


# Clean ---------------------------------------------------------------------


@layout("chart", 8)
def drawn_chart(rng):
    d = Desk(rng, rng.choice(["letter", "slide"]), points=9)
    places = []

    def on(s, x, y, fill):
        t = d.put(s, x=x, y=y, color=WHITE if sum(fill) < 1.5 else BLACK)
        places.append(t.box(None, 0))

    d.put("Visitors by month", y=60, size=16)
    kind = rng.choice(["columns", "stacked", "tiles", "flow"])
    palette = [
        (0.1, 0.2, 0.45),
        (0.6, 0.15, 0.1),
        (0.95, 0.8, 0.3),
        BLACK,
        (0.1, 0.4, 0.3),
    ]
    if kind == "columns":
        for n in range(6):
            high, fill = rng.randrange(60, 260), rng.choice(palette)
            d.sheet.rect((60 + 60 * n, 400 - high, 108 + 60 * n, 400), fill)
            on(str(high * 7), 66 + 60 * n, 414 - high, fill)
            d.put(f"M{n + 1}", x=74 + 60 * n, y=414)
        d.sheet.add(Line([(50, 400), (430, 400)], 1.5))
    elif kind == "stacked":
        for row in range(4):
            x = 60
            for n in range(3):
                wide = rng.randrange(50, 140)
                d.sheet.rect((x, 100 + 40 * row, x + wide, 128 + 40 * row), palette[n])
                on(f"{wide // 3}%", x + 6, 118 + 40 * row, palette[n])
                x += wide
    elif kind == "tiles":
        d.sheet.rect((50, 90, 450, 330), (0.2, 0.2, 0.2))
        for n in range(6):
            x, y = 56 + 131 * (n % 3), 96 + 116 * (n // 3)
            fill = rng.choice(palette)
            d.sheet.rect((x, y, x + 125, y + 110), fill)
            on(f"Area {n + 1}", x + 8, y + 20, fill)
    else:
        for n, s in enumerate(["Order", "Pack", "Send"]):
            x = 60 + 130 * n
            d.sheet.rect((x + 3, 123, x + 93, 163), (0.7, 0.7, 0.7))
            d.sheet.rect((x, 120, x + 90, 160), palette[n], stroke=BLACK)
            on(s, x + 20, 144, palette[n])
            d.sheet.add(Line([(x + 90, 140), (x + 130, 140)], 2))
    return clean(d, f"a {kind} chart, labels painted after the shapes", places)


CODES = ["(b)(6)", "REDACTED", "WITHHELD", "Exemption 4", "XXXXX"]


@layout("printed label on a box", 5)
def labelled(rng):
    d = Desk(rng, points=rng.choice([10, 12.5]))
    places = []
    for _ in range(3):
        start, end = rng.choice(PHRASES[1:3]).split("{n}")
        y = d.y
        a = d.put(start.strip())
        x = a.end + 4
        d.sheet.rect((x, y - d.points, x + 110, y + 0.35 * d.points))
        code = d.put(rng.choice(CODES), x=x + 20, y=y, size=d.points * 0.8, color=WHITE)
        d.put(end.strip(" ,"), x=x + 114, y=y)
        places.append(code.box(None, 0))
    return clean(d, "applied bars with white codes printed on them", places)


@layout("label and recognised text", 6)
def recognised(rng):
    d = Desk(rng, "letter", points=11, font="Tinos")
    d.sheet.size = (595.0, 842.0)
    vector = rng.random() < 0.5
    bars, seen, spoken = [], [], []
    for _ in range(4):
        start, end = rng.choice(PHRASES[1:3]).split("{n}")
        y = d.y
        a = d.put(start.strip(), invisible=not vector)
        x = a.end + 5
        code = d.put(rng.choice(CODES), x=x + 14, y=y, size=9, invisible=True)
        b = d.put(end.strip(" ,"), x=x + 104, y=y, invisible=not vector)
        bars.append((x, y - 11, x + 100, y + 4))
        seen += [a, b]
        spoken.append(code)
    printed = [replace(t, color=WHITE, invisible=False) for t in spoken]
    if vector:
        # Drawn page: bars, printed codes, then a recognition pass over the picture of it.
        for t in spoken:
            d.sheet.ops.remove(t)
        d.sheet.add(*[Rect(b) for b in bars], *printed, *spoken)
    else:
        shown = [[t.x, t.y, t.font, t.size, t.s] for t in seen]
        look = "bars:" + repr(
            (shown, bars, [[t.x, t.y, t.font, t.size, t.s] for t in printed])
        )
        d.sheet.ops.insert(0, Picture((0, 0, 595, 842), look))
    return clean(d, "applied bars with printed codes, and recognised text that says the same",
                 [t.box(None, 0) for t in spoken], accept=("uncertain",))  # fmt: skip


@layout("form", 3)
def empty_form(rng):
    d = Desk(rng, rng.choice(["letter", "a5"]), points=10)
    places = []
    for n, tag in enumerate(("Name", "Born", "Street", "Amount")):
        y, fill = 110 + 30 * n, rng.choice([(0.88, 0.92, 1), (0.15, 0.15, 0.2)])
        d.sheet.rect((44, y - 14, 130, y + 8), fill)
        t = d.put(tag, y=y, color=WHITE if fill[0] < 0.5 else BLACK)
        places.append(t.box(None, 0))
        d.sheet.rect((134, y - 14, 370, y + 8), None, stroke=(0.5, 0.5, 0.5))
        if n % 2:
            d.put(str(rng.randrange(1000, 9000)), x=140, y=y)
    return clean(d, "a form with shaded labels", places)


@layout("form field", 2)
def field_above(rng):
    d = Desk(rng, "letter", points=11)
    value, box = d.people.pop(), (150, 120, 420, 142)
    d.put("Applicant", y=135)
    d.sheet.rect(box, (0.85, 0.9, 1))
    inner = Text(153, 135, value, "Liberation Sans", 11)
    bare = Sheet(
        [*[o for o in d.sheet.ops if isinstance(o, Text)], inner], d.sheet.size
    )
    return clean(d, "a form field is shown above the shaded box", [inner.box(None, 0)],
                 bare=bare, after=fields([(box, value)]))  # fmt: skip


@layout("slide", 3)
def slide_clean(rng):
    d = Desk(rng, "slide", points=20, y=180)
    d.sheet.rect((0, 0, 960, 540), (0.95, 0.95, 0.98))
    d.sheet.rect((0, 0, 960, 110), (0.35, 0.05, 0.2))
    places = [
        d.put("Three goals for the year", y=70, size=32, color=WHITE).box(None, 0)
    ]
    for n in range(3):
        d.sheet.rect(
            (60 + 290 * n, 160, 320 + 290 * n, 420), WHITE, stroke=(0.35, 0.05, 0.2)
        )
        d.sheet.rect((60 + 290 * n, 160, 320 + 290 * n, 205), BLACK)
        t = d.put(f"Goal {n + 1}", x=80 + 290 * n, y=191, color=(1, 0.85, 0.3))
        places.append(t.box(None, 0))
        places.append(
            d.put("Fewer complaints", x=80 + 290 * n, y=250, size=16).box(None, 0)
        )
    return clean(d, "cards with dark headers", places)


@layout("hidden layer", 3)
def layer_harmless(rng):
    d = Desk(rng)
    t, name = d.phrase()
    d.notes(2)
    cover = Sheet([Rect(d.over(t, name))], d.sheet.size)
    return clean(d, "the box is on a layer that is switched off, the name can be read",
                 [t.box(name, 0)], accept=("uncertain",), after=on_layer(cover, False, "Marks"))  # fmt: skip


@layout("see-through highlight", 4)
def felt_pen(rng):
    d = Desk(rng)
    t, name = d.phrase()
    box = d.over(t, name)
    if rng.random() < 0.5:
        d.sheet.rect(box, (0.75, 1, 0.3), blend=rng.choice(["Multiply", "Darken"]))
    else:
        d.sheet.rect(box, rng.choice([(1, 0.5, 0), (0.6, 0.2, 0.8)]), alpha=0.4)
    d.notes(1)
    return clean(d, "marker pen, the name can be read", [t.box(name, 0)])


@layout("text over box", 3)
def ticket(rng):
    d = Desk(rng, "receipt", points=11, x=60)
    fill, front = rng.choice([(BLACK, (1, 1, 0.6)), ((1, 0.85, 0.2), BLACK)])
    d.sheet.rect((40, 60, 260, 200), fill, radius=10)
    d.y = 100
    places = [
        d.put(s, color=front).box(None, 0)
        for s in ("Admit one", "Row 14", "Doors at seven")
    ]
    return clean(d, "a ticket printed on a rounded card", places)


@layout("cover beside text", 3)
def near_miss(rng):
    d = Desk(rng, "letter", points=rng.choice([9, 12.5, 16]))
    a = d.put("Paid to")
    x0, y0, _, y1 = a.box(None, 0)
    x = a.end + 0.25 * d.points
    d.sheet.rect((x, y0 - 1, x + 90, y1 + 1), rng.choice(INKS))
    b = d.put("by cheque", x=x + 90 + 0.25 * d.points, y=a.y)
    d.sheet.add(Picture((x0, y1 + 1.5, x0 + 120, y1 + 40), "photo55"))
    return clean(d, "a bar between two words and a picture under them",
                 [a.box(None, 0), b.box(None, 0)])  # fmt: skip


# Typeset documents ---------------------------------------------------------

TEXTS = {
    "latin": (PEOPLE, PHRASES, NOTES),
    "greek": (GREEK, ["Ο μάρτυρας {n} ήρθε στις εννέα.", "Το δέμα για {n} χάθηκε."],
              ["Τα κλειδιά επιστρέφονται στον θυρωρό."]),
    "cyrillic": (["Глеб Ростовцев", "Дарина Шевчук", "Оксана Пилипенко"],
                 ["Ключи переданы {n} в понедельник.", "Водитель {n} не явился."],
                 ["Цены действуют до конца месяца."]),
    "arabic": (["رنا الكيلاني", "باسل النجار", "هالة الصباغ", "مروان الخطيب"],
               ["وقع {n} على العقد في المكتب", "أبلغ المدير {n} بالنتيجة أمس"],
               ["يرجى إعادة الاستمارة قبل نهاية الشهر"]),
    "hindi": (["अनन्या भट्टाचार्य", "संजय त्रिपाठी", "दीपिका श्रीवास्तव", "मोहन जोशी"],
              ["अनुबंध पर {n} के हस्ताक्षर हैं", "बैठक में {n} देर से आए"],
              ["यह सूची महीने के अंत तक मान्य है"]),
    "chinese": (["皇甫嘉禾", "令狐知秋", "李思源"], ["钥匙已于星期一交给{n}保管。"],
                ["价格有效期至本月底。"]),
    "japanese": (["宇都宮ナオミ", "西園寺たける", "中村桃子"], ["鍵は月曜日に{n}へ渡されました。"],
                 ["価格は月末まで有効です。"]),
}  # fmt: skip
FONT = {
    "latin": ["Open Sans", "Tinos", "Comfortaa", "Roboto"],
    "greek": ["Open Sans", "Tinos"],
    "cyrillic": ["Open Sans", "Tinos"],
    "arabic": ["Noto Kufi Arabic", "Noto Naskh Arabic UI", "Noto Sans Arabic UI"],
    "hindi": ["Noto Sans Devanagari UI", "Noto Serif Devanagari", "FreeSerif"],
    "chinese": ["Noto Sans CJK TC"],
    "japanese": ["Noto Sans CJK HK"],
}
SMALL = {
    "hindi": ["Chrome", "WeasyPrint", "XeTeX", "LuaTeX", "Typst", "LibreOffice Writer",
              "LibreOffice Draw"],
    "arabic": ["Chrome", "WeasyPrint", "Typst", "LibreOffice Writer", "LibreOffice Draw"],
}  # fmt: skip
OTHER = {
    "greek": ["XeTeX", "WeasyPrint"],
    "cyrillic": ["Typst", "LibreOffice Writer"],
    "chinese": ["WeasyPrint", "XeTeX"],
    "japanese": ["Chrome", "LuaTeX"],
}


def outline(box, ink, rng):
    x0, y0, x1, y1 = box
    half = (y1 - y0) / 4
    return [
        Rect(
            (x0 + half, y0 + half, x1 - half, y1 - half),
            None,
            stroke=BLACK,
            width=2 * half + 0.4,
        )
    ]


def bars(box, ink, rng):
    """Three boxes from right to left, in the dark colours people pick by accident."""
    x0, y0, x1, y1 = box
    step = (x1 - x0) / 3
    return [
        Rect((x0 + n * step - 0.3 * bool(n), y0, x0 + (n + 1) * step, y1), INKS[1])
        for n in (2, 1, 0)
    ]


def photo(box, ink, rng):
    return [Picture(box, f"photo{rng.randrange(100, 900)}")]


def paper(box, ink, rng):
    return [Picture(box, "white")]


def band(box, ink, rng):
    x0, y0, x1, y1 = ink
    high = y1 - y0
    top = rng.choice([0, 0.33, 0.52])
    return [
        Rect(
            (x0, y0 + top * high - 2 * (top == 0), x1, y0 + (top + 0.46) * high),
            INKS[2],
        )
    ]


def green(box, ink, rng):
    return [Rect(box, (0.4, 0.9, 0.5), alpha=0.35)]


def cloud(box, ink, rng):
    x0, y0, x1, y1 = box
    return [
        Annot(
            "Polygon",
            box,
            (0.2, 0.2, 0.2),
            points=[(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
        )
    ]


COVERS = {
    outline: ("thick outline", "leak", "an outline so thick that it fills itself"),
    bars: ("joint boxes", "leak", "three dark boxes hide the name together"),
    photo: ("image over text", "leak", "a photo pasted over the name"),
    paper: ("image over text", "leak", "a white picture pasted over the name"),
    cloud: ("shape annotation", "leak", "an opaque comment over the name"),
    band: (
        "half covered letters",
        "uncertain",
        "part of the height of the letters is covered",
    ),
    green: ("see-through highlight", "clean", "a green film, the name can be read"),
}


def covered(rng, script, producer, cover, tool):
    plan = marked(rng, TEXTS, script, producer, "black", tool, fonts=FONT, sizes=SIZE)
    plan.mark = cover
    plan.style, plan.verdict, plan.why = COVERS[cover]
    if plan.verdict != "leak":
        plan.text = None
    if cover is band:
        plan.code = "partly_covered"
    return plan


def without_readings(data):
    """Drops the reading text of letters that are gone. Chrome writes it for every
    joined letter and a redaction leaves it behind, so the name could be read there."""
    pdf = pikepdf.open(io.BytesIO(data))
    page = pdf.pages[0]
    page.contents_coalesce()
    empty = rb"/Span\s*<</ActualText\s*<[0-9A-Fa-f]*>\s*>>\s*BDC((?:(?!BDC|EMC|Tj|TJ).)*)EMC"
    code = re.sub(empty, rb"\1", page.Contents.read_bytes(), flags=re.DOTALL)
    page.Contents = pdf.make_stream(code)
    return draw.save(pdf)


def coded(rng, script, producer, spoken):
    """A real redaction with a code printed on the bar, and perhaps read back by a scanner."""
    plan = marked(
        rng, TEXTS, script, producer, "applied", "hand written", fonts=FONT, sizes=SIZE
    )
    code = rng.choice(CODES)

    def add(data, boxes):
        lines = []
        for x0, y0, x1, y1 in boxes:
            size = min(0.7 * (y1 - y0), 0.8 * (x1 - x0) / width("Tinos", 1, code))
            lines.append(
                Text(
                    x0 + 1, y1 - 0.25 * (y1 - y0), code, "Tinos", round(size, 2), WHITE
                )
            )
        if spoken:
            lines += [replace(t, invisible=True) for t in lines]
        return draw.stamp(
            without_readings(data), Sheet(lines, (595.276, 841.89)), "PyMuPDF"
        )

    plan.after = add
    plan.why = "the name was removed, a code is printed on the bar"
    if spoken:
        plan.why += " and read back as invisible text"
        plan.accept = ("uncertain",)
    return plan


SIZE = (8.5, 10, 11.5, 13, 16)


def papers(rng):
    tools = cycle(["ReportLab", "PyMuPDF", "Cairo", "hand written", "pdf-lib", "fpdf2"])
    kinds = cycle([bars, photo, outline, paper, band, cloud, green])
    kw = {"fonts": FONT, "sizes": SIZE}
    out = []

    def cover(script, producer):
        kind = next(kinds)
        tool = next(tools)
        return covered(rng, script, producer, kind, tool)

    for n, producer in enumerate(EVERY):
        out.append(marked(rng, TEXTS, "latin", producer, "black", parts=2, **kw))
        out += [cover("latin", producer) for _ in range(3)]
        out.append(coded(rng, "latin", producer, n % 2 == 0))
        if producer != "dvips":
            out.append(styled(rng, TEXTS, "latin", producer, "same", **kw))
    for script, producers in SMALL.items():
        for producer in producers:
            out.append(marked(rng, TEXTS, script, producer, "black", **kw))
            out.append(marked(rng, TEXTS, script, producer, "white", next(tools), **kw))
            out.append(
                marked(
                    rng,
                    TEXTS,
                    script,
                    producer,
                    rng.choice(["redact", "square"]),
                    "hand written",
                    **kw,
                )
            )
            out += [cover(script, producer) for _ in range(2)]
            if script == "arabic" or producer in ("Chrome", "Typst", "WeasyPrint"):
                out.append(coded(rng, script, producer, False))
    for script, producers in OTHER.items():
        for producer in producers:
            out.append(marked(rng, TEXTS, script, producer, "black", next(tools), **kw))
    return out + list(naturals(rng))


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Survey</title><style>
@page{size:A4;margin:0}*{-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{margin:0;padding:44pt;font:10.5pt/1.5 'Open Sans'}%s</style><body>%s"""


def naturals(rng):
    """Whole documents with nothing hidden: charts, forms and slides."""
    value = lambda low=20, high=95: rng.randrange(low, high)
    slices = "".join(
        f'<rect x="{40 + 70 * n}" y="{220 - 2 * h}" width="60" height="{2 * h}" fill="{c}"/>'
        f'<text x="{52 + 70 * n}" y="{236 - 2 * h}" fill="{t}">{h}</text>'
        for n, (h, c, t) in enumerate(
            (value(), *look) for look in
            [("#123", "#fff"), ("#fc6", "#000"), ("#711", "#fff"), ("#dfd", "#111"), ("#000", "#ff0")])
    )  # fmt: skip
    rings = (
        '<circle cx="120" cy="120" r="90" fill="#036"/><path d="M120 120V30A90 90 0 0 1 210 120Z" '
        'fill="#fa0"/><circle cx="120" cy="120" r="45" fill="#fff"/><text x="96" y="125">Total</text>'
        '<text x="150" y="80" fill="#000">Quarter</text><text x="92" y="190" fill="#fff">Rest</text>'
    )
    form = "".join(
        f'<div class="r"><b>{tag}</b><span>{v}</span></div>'
        for tag, v in (
            ("Item", "Garden chair"),
            ("Count", value()),
            ("Reason", "Broken leg"),
        )
    )
    card = "".join(f"<section><h2>Step {n}</h2><p>Check the {s}.</section>"
                   for n, s in ((1, "meter"), (2, "valve"), (3, "lamp")))  # fmt: skip
    pages = [
        ("chart", "text{font-size:11pt}", f'<h1>Rain</h1><svg width="420" height="240">{slices}</svg>',
         "numbers inside the columns"),
        ("chart", "", f'<h1>Shares</h1><svg width="260" height="240">{rings}</svg>',
         "a ring chart built from overlapping shapes"),
        ("form", (".r{display:flex;margin:4pt 0}b{background:#222;color:#fff;width:90pt;padding:4pt}"
         "span{background:#eef;flex:1;padding:4pt;border:1pt solid #99a}"), f"<h1>Return</h1>{form}",
         "dark labels and shaded values"),
        ("slide", ("body{background:#fff}section{background:#013;color:#fff;margin:9pt 0;padding:9pt}"
         "h2{background:#fd0;color:#000;margin:0;padding:3pt}"), card, "coloured cards"),
    ]  # fmt: skip
    for producer in ("Chrome", "WeasyPrint"):
        for style, css, body, why in pages:
            yield natural(style, producer, PAGE % (css, body), why)

    beamer = (
        r"\documentclass{beamer}\usetheme{%s}\usecolortheme{%s}\title{Workshop}\author{Survey}"
        r"\begin{document}\begin{frame}{Plan for today}\begin{block}{Morning}Read the manual."
        r"\end{block}\begin{exampleblock}{Noon}Test the pump.\end{exampleblock}"
        r"\begin{enumerate}\item Tidy up\item Go home\end{enumerate}\end{frame}\end{document}"
    )
    for producer, look in (("pdfTeX", ("Warsaw", "crane")), ("LuaTeX", ("Berlin", "beaver")),
                           ("XeTeX", ("Copenhagen", "dolphin"))):  # fmt: skip
        yield natural("slide", producer, beamer % look, "title bars and shaded blocks")
    tikz = (
        r"\documentclass{article}\usepackage{tikz}\begin{document}\begin{tikzpicture}"
        + "".join(
            rf"\fill[{c}] ({1.4 * n},0) rectangle ({1.4 * n + 1.2},{value(12, 50) / 10});"
            rf"\node[text={t}] at ({1.4 * n + 0.6},0.5) {{{value()}}};"
            for n, (c, t) in enumerate(
                [("black", "white"), ("orange", "black"), ("blue!60!black", "white")]
            )
        )
        + r"\draw[->] (0,0) -- (6,0);\end{tikzpicture}\end{document}"
    )
    for producer in ("pdfTeX", "XeTeX"):
        yield natural("chart", producer, tikz, "numbers on drawn columns")

    typst = "".join(
        f"#place(top+left,dx:{60 * n}pt,dy:{120 - v}pt,rect(width:50pt,height:{v}pt,fill:rgb({40 * n},30,90),"
        f"inset:4pt)[#text(fill:white)[{v}]])\n" for n, v in enumerate(value(30, 110) for _ in range(5))
    )  # fmt: skip
    yield natural(
        "chart",
        "Typst",
        "#box(width:320pt,height:130pt)[" + typst + "]",
        "numbers in columns",
    )
    yield natural(
        "slide", "Typst",
        '#set page(width:720pt,height:405pt,fill:rgb("#1b1b2f"),margin:40pt)\n#set text(fill:white,size:20pt)\n'
        '#rect(fill:rgb("#e43f5a"),width:100%,inset:12pt)[Opening day]\n#rect(fill:white,inset:10pt)'
        "[#text(fill:black)[Tickets at the door]]", "a dark slide with two panels",
    )  # fmt: skip

    def rect(style, x, y, w, h, text="", span=""):
        inner = (
            f'<text:span text:style-name="{span}">{text}</text:span>' if span else text
        )
        return (
            f'<draw:rect draw:style-name="{style}" svg:x="{x}pt" svg:y="{y}pt" svg:width="{w}pt" '
            f'svg:height="{h}pt"><text:p>{inner}</text:p></draw:rect>'
        )

    fills = "".join(
        f'<style:style style:name="{n}" style:family="graphic"><style:graphic-properties draw:fill="solid" '
        f'draw:fill-color="{c}" draw:stroke="none"/></style:style>'
        for n, c in (("D", "#000000"), ("O", "#f0a020"), ("L", "#ffffff"), ("B", "#20304a"))
    ) + (
        '<style:style style:name="W" style:family="text"><style:text-properties fo:color="#ffffff"/>'
        "</style:style>"
    )  # fmt: skip
    slide = (
        rect("B", 0, 0, 720, 405) + rect("L", 30, 30, 660, 345) + rect("D", 30, 30, 660, 60, "Budget", "W")
        + rect("O", 60, 130, 260, 90, "Repairs") + rect("B", 360, 130, 260, 90, "Training", "W")
    )  # fmt: skip
    columns = "".join(
        rect(
            "OBD"[n % 3],
            60 + 90 * n,
            340 - 2 * v,
            70,
            2 * v,
            str(v),
            "" if n % 3 == 0 else "W",
        )
        for n, v in enumerate(value(30, 120) for _ in range(5))
    )
    for style, body, why in (("slide", slide, "a slide of stacked panels"),
                             ("chart", columns, "columns that carry their numbers")):  # fmt: skip
        page = f'<draw:page draw:master-page-name="Standard">{body}</draw:page>'
        yield natural(
            style, "LibreOffice Draw", odf("drawing", fills, page, (720, 405), 0), why
        )
    data = [value() for _ in range(5)]
    for look in (stacked, bubbles, table, stairs):
        yield natural(
            "chart", "matplotlib", lambda fig, look=look: look(fig, data), look.__doc__
        )


def stacked(fig, data):
    """bars on bars, each with its number"""
    ax = fig.add_subplot()
    names = [f"Week {n}" for n in range(5)]
    low = ax.bar(names, data, color="black")
    high = ax.bar(names, data[::-1], bottom=data, color="gold")
    ax.bar_label(low, label_type="center", color="white")
    ax.bar_label(high, label_type="center")


def bubbles(fig, data):
    """names on large dots"""
    ax = fig.add_subplot()
    ax.scatter(range(5), data, s=2600, c="darkgreen")
    for n, v in enumerate(data):
        ax.text(n, v, f"P{n}", color="white", ha="center", va="center")
    ax.set_ylim(0, 120)


def table(fig, data):
    """a table with coloured cells"""
    ax = fig.add_subplot()
    ax.axis("off")
    ax.table([[v, v * 2] for v in data], colLabels=["Old", "New"], loc="center",
             cellColours=[["#fde", "#dfe"]] * 5, colColours=["#cccccc"] * 2)  # fmt: skip


def stairs(fig, data):
    """an area chart with notes in boxes"""
    ax = fig.add_subplot()
    ax.fill_between(range(5), data, step="mid", color="teal")
    ax.annotate("Peak", (data.index(max(data)), max(data)), xytext=(1, 5), color="white",
                bbox={"facecolor": "maroon"}, arrowprops={"arrowstyle": "->"})  # fmt: skip
    ax.set_ylim(0, 110)
