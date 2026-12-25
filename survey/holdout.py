"""The holdout set. If you work on the detection engine, stop reading here.

Its layouts, wording, fonts and seeds differ from the tuning set. It exists to
show how the engine does on files nobody tuned it for.
"""

import random
from itertools import cycle

from .docs import DocPlan
from .draw import BLACK, WHITE, Annot, Line, Picture, Raw, Rect, Text, scanned, width
from .page import Pad, Plan, Words, shrink
from .papers import EVERY, INLINE, MARKS, compose, marked, natural, styled

WORDS = Words(
    names=[
        "Nadia Ferreira",
        "Leopold Achterberg",
        "Sunniva Rask",
        "Ibrahim Toure",
        "Harriet Pemberton",
        "Kaspar Lindqvist",
        "Olena Marchuk",
        "Matteo Bruscolini",
        "Wendeline Fox",
        "Joaquin Etxeberria",
        "Thandiwe Mokoena",
        "Percival Styles",
        "Aoife Gallagher",
        "Milos Radovan",
        "Geraldine Whitlock",
        "Emeka Nwachukwu",
    ],
    lines=[
        "Minutes were taken and circulated on Friday.",
        "Costs above the limit need written approval.",
        "Visitors sign in at the front desk before noon.",
        "Section 7 applies to every contract in the region.",
        "No objection was raised within thirty days.",
        "The archive keeps one paper copy of each form.",
    ],
    sentences=[
        "Witness {n} arrived shortly after nine.",
        "The patient {n} was moved to ward 12 on Sunday.",
        "Our records show that {n} still owes 310 pounds.",
        "Shares held by {n} were sold in June.",
        "{n} has worked here since 2011.",
        "Complaint about {n}",
    ],
    fonts=["Caladea", "Go", "Gentium Basic", "Clear Sans", "Hack"],
    sizes=[5.5, 7, 8.5, 9.5, 10.5, 11.5, 13, 15, 20, 28, 36],
)
SCRIPTS = [
    Words(
        names=["Людмила Осипенко", "Георгий Чавчавадзе", "Фёдор Юрьев"],
        lines=["Протокол составлен в двух экземплярах."],
        sentences=["Свидетель {n} прибыл утром.", "Долг перед {n} погашен полностью."],
        fonts=["Go", "Hack"], sizes=[9.5, 13, 22], script="cyrillic",
    ),
    Words(
        names=["慕容雪梅", "上官志远", "东方明珠"],
        lines=["会议记录已于星期五分发。"],
        sentences=["证人{n}上午九点到达现场。", "病人{n}星期日转入病房。"],
        fonts=["Droid Sans Fallback"], sizes=[8, 13, 26], script="chinese",
    ),
    Words(
        names=["佐々木ハルカ", "東海林まさし", "御手洗ユキ"],
        lines=["議事録は金曜日に配布されました。"],
        sentences=["証人の{n}は九時に到着しました。", "患者{n}は病棟を移りました。"],
        fonts=["Droid Sans Fallback"], sizes=[8, 13, 26], script="japanese",
    ),
    Words(
        names=["Hélène Çelik", "Łukasz Żółw", "Ñusta Ibáñez"],
        lines=["No objection was raised within thirty days."],
        sentences=["Witness {n} arrived shortly after nine.", "Shares held by {n} were sold."],
        fonts=["Gentium Basic", "Clear Sans"], sizes=[9, 15], script="accents",
    ),
]  # fmt: skip

LAYOUTS = []


def layout(style, times=2):
    def keep(fn):
        LAYOUTS.append((style, fn, times))
        return fn

    return keep


def memo(rng, words=WORDS, landscape=False, before=1, **kw):
    p = Pad(rng, words, margin=rng.choice([36, 72]), **kw)
    if landscape:
        p.sheet.size = (842.0, 595.0)
    p.filler(before)
    return p


def leak(p, text, why, boxes=(), **kw):
    p.filler(1)
    return Plan(p.sheet, "leak", text, why, [shrink(b) for b in boxes], **kw)


def clean(p, why, **kw):
    p.filler(2)
    return Plan(p.sheet, "clean", None, why, **kw)


# Leaks ---------------------------------------------------------------------


@layout("part of a line", 7)
def part(rng):
    p = memo(rng, landscape=rng.random() < 0.3)
    t, name = p.sentence()
    box = t.box(name, p.pad(t))
    p.sheet.rect(box)
    return leak(p, name, "box over a name inside a line", [box])


@layout("part of a line", 6)
def part_script(rng):
    words = rng.choice(SCRIPTS)
    p = memo(rng, words)
    t, name = p.sentence()
    box = t.box(name, (0, 1) if words.script in ("chinese", "japanese") else p.pad(t))
    p.sheet.rect(box)
    return leak(p, name, "box over a name inside a line", [box], script=words.script)


@layout("inside a word", 3)
def digits(rng):
    p = memo(rng)
    a, b, c = (str(rng.randrange(1000, 9999)) for _ in range(3))
    t = p.line(f"Account DE{a}{b}{c} was closed.")
    x0, y0, _, y1 = t.box(b, (0, 0.1 * p.size))
    box = (x0, y0, x0 + width(t.font, t.size, b), y1)
    p.sheet.rect(box)
    return leak(p, b, "only the middle digits of a number are covered", [box])


@layout("two columns", 3)
def columns(rng):
    p = memo(rng, size=8, font="Caladea")
    left = [p.sentence()[0] for _ in range(4)]
    p.y = left[0].y
    right = [p.sentence(x=320) for _ in range(4)]
    t, name = right[2]
    box = t.box(name, p.pad(t))
    p.sheet.rect(box)
    return leak(p, name, "one name in the right hand column", [box])


@layout("several lines", 3)
def wrapped(rng):
    p = memo(rng, size=rng.choice([10, 13]))
    first, last = p.name().split()
    a = p.line(f"The hearing on Tuesday was opened by {first}")
    b = p.line(f"{last} who then read the charges.")
    boxes = [a.box(first, p.pad(a)), b.box(last, p.pad(b))]
    p.sheet.add(*[Rect(x) for x in boxes])
    return leak(p, f"{first} {last}", "a name broken over two lines, two boxes", boxes)


@layout("several lines", 3)
def five(rng):
    p = memo(rng, size=rng.choice([7, 9, 11]))
    boxes, names = [], []
    for _ in range(5):
        t, name = p.sentence()
        names.append(name)
        boxes.append(t.box(name, p.pad(t)))
    rng2 = random.Random(rng.random())
    p.sheet.add(*rng2.sample([Rect(b) for b in boxes], 5))
    return leak(p, " ".join(names), "five boxes painted in random order", boxes)


@layout("table cells", 3)
def grid(rng):
    p = memo(rng, size=10)
    names = [p.name() for _ in range(3)]
    boxes = []
    for name in names:
        y = p.y
        p.line("Invoice", x=60)
        p.y = y
        t = p.line(name, x=180)
        p.y = y
        p.line(str(rng.randrange(100, 999)), x=420)
        boxes.append((170, t.y - 11, 400, t.y + 4))
    color = rng.choice([BLACK, (0.3, 0.3, 0.3)])
    p.sheet.add(*[Rect(b, color) for b in boxes])
    return leak(p, " ".join(names), "one column of a table is blacked out", boxes)


@layout("joint boxes", 3)
def three(rng):
    p = memo(rng)
    t, name = p.sentence()
    x0, y0, x1, y1 = t.box(name, p.pad(t))
    w = (x1 - x0) / 3
    order = [
        Rect((x0 + n * w, y0, x0 + (n + 1) * w + 0.3 * (n < 2), y1)) for n in range(3)
    ]
    rng.shuffle(order)
    p.sheet.add(*order)
    return leak(p, name, "three boxes hide one name together", [(x0, y0, x1, y1)])


@layout("white box", 3)
def paper_white(rng):
    p = memo(rng)
    t, name = p.sentence()
    box = t.box(name, p.pad(t))
    p.sheet.rect(box, (0.99, 0.99, 0.98))
    return leak(p, name, "correction fluid in almost white", [box])


@layout("replaced text", 3)
def replaced(rng):
    p = memo(rng, size=rng.choice([11.5, 15]))
    t, name = p.sentence()
    box = t.box(name, p.pad(t))
    p.sheet.rect(box, rng.choice([BLACK, WHITE]))
    color = WHITE if p.sheet.ops[-1].fill == BLACK else BLACK
    p.sheet.add(Text(box[0] + 2, t.y, "[cut]", t.font, t.size * 0.8, color))
    return leak(p, name, "a label is painted on the box, the name stays under it")


@layout("thick stroke", 3)
def marker(rng):
    p = memo(rng)
    t, name = p.sentence()
    x0, y0, x1, y1 = box = t.box(name, p.pad(t))
    h = y1 - y0
    p.sheet.add(
        Line([(x0 + 0.1, y0 + h / 2), (x1, y0 + h / 2)], round(h, 2), (0.1, 0.1, 0.1))
    )
    return leak(p, name, "one marker stroke", [box])


@layout("same colour background", 3)
def tinted(rng):
    p = memo(rng)
    name, y = p.name(), p.y
    t = p.line(name)
    p.sheet.ops.remove(t)
    color = rng.choice([BLACK, (0.5, 0.1, 0.1)])
    box = t.box(None, p.pad(t))
    p.sheet.rect(box, color)
    p.sheet.add(Text(t.x, y, name, t.font, t.size, color))
    return leak(p, name, "text in the colour of its own background", [box])


@layout("rounded box", 2)
def pill(rng):
    p = memo(rng, size=rng.choice([10.5, 15]))
    t, name = p.sentence()
    x0, y0, x1, y1 = t.box(name, (0.2 * p.size, 0.2 * p.size))
    p.sheet.rect(
        (x0, y0, x1, y1), (0.15, 0.15, 0.15), radius=round(0.15 * (y1 - y0), 2)
    )
    return leak(p, name, "rounded grey box", [t.box(name, 0)])


@layout("turned text", 3)
def sideways(rng):
    p = memo(rng, size=11.5)
    name, size = p.name(), 14
    w = width("Liberation Sans", size, name)
    code = f"BT /F0 {size} Tf 0 1 -1 0 500 300 Tm ({name}) Tj ET"
    p.sheet.add(Raw(code))
    p.sheet.rect((486, 542 - w - 3, 505, 542 + 3))
    return leak(p, name, "text written upwards, box on top", only=("hand written",))


@layout("scaled text", 3)
def scaled(rng):
    p = memo(rng, size=11.5)
    name, size = p.name(), rng.choice([9, 16])
    w = width("Liberation Sans", size, name)
    p.sheet.add(Raw(f"{size} 0 0 {size} 80 400 cm BT /F0 1 Tf 0 0 Td ({name}) Tj ET"))
    p.sheet.rect((78, 442 - size, 82 + w, 442 + 0.35 * size))
    return leak(
        p, name, "font size 1 enlarged by the page matrix", only=("hand written",)
    )


@layout("image over text", 3)
def sticker(rng):
    p = memo(rng)
    t, name = p.sentence()
    p.sheet.add(Picture(t.box(name, p.pad(t)), rng.choice(["black", "photo7"])))
    return leak(p, name, "opaque picture painted after the text")


@layout("scan with text layer", 2)
def archive(rng):
    p = Pad(rng, WORDS, size=11, font="Caladea")
    ts = [p.sentence(invisible=True) for _ in range(4)]
    p.sheet.ops.insert(0, scanned([t for t, _ in ts]))
    boxes = [t.box(name, p.pad(t)) for t, name in ts[1:3]]
    p.sheet.add(*[Rect(b) for b in boxes])
    text = f"{ts[1][1]} {ts[2][1]}"
    return Plan(p.sheet, "leak", text, "invisible text layer under two boxes")


@layout("black highlight annotation", 3)
def dark_note(rng):
    p = memo(rng)
    t, name = p.sentence()
    box = t.box(name, p.pad(t))
    p.sheet.add(Annot("Highlight", box, (0.05, 0.05, 0.05), blend="Multiply"))
    return leak(p, name, "nearly black highlight comment", [box])


@layout("shape annotation", 6)
def shape_note(rng):
    p = memo(rng)
    t, name = p.sentence()
    x0, y0, x1, y1 = box = t.box(name, p.pad(t))
    y = (y0 + y1) / 2
    kind = rng.choice(["Polygon", "Line", "Square", "FreeText"])
    points = {
        "Polygon": [(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
        "Line": [(x0, y), (x1, y)],
    }.get(kind)
    thick = round(y1 - y0, 2) if kind == "Line" else 0
    p.sheet.add(Annot(kind, box, points=points, width=thick))
    return leak(p, name, f"opaque {kind} comment", [box])


@layout("unapplied redact mark", 3)
def marks_left(rng):
    p = memo(rng)
    found = [p.sentence() for _ in range(2)]
    for t, name in found:
        p.sheet.add(Annot("Redact", t.box(name, p.pad(t))))
    return leak(p, " ".join(n for _, n in found), "two marks that were never applied")


# Not decidable -------------------------------------------------------------


@layout("text repeated elsewhere", 3)
def footer(rng):
    p = memo(rng)
    t, name = p.sentence()
    p.sheet.rect(t.box(name, p.pad(t)))
    p.sheet.add(Text(60, 800, f"File {name} page 1", p.font, 7))
    return Plan(
        p.sheet,
        "uncertain",
        None,
        "the name is readable in the footer",
        code="repeated",
    )


@layout("half covered letters", 3)
def upper(rng):
    p = memo(rng, size=rng.choice([11.5, 20, 28]))
    t, name = p.sentence()
    x0, y0, x1, y1 = t.box(name, 0)
    p.sheet.rect((x0, y0 - 2, x1, (y0 + y1) / 2))
    return Plan(
        p.sheet,
        "uncertain",
        None,
        "only the upper half is covered",
        code="partly_covered",
    )


# Clean ---------------------------------------------------------------------


@layout("even-odd hole", 2)
def hole(rng):
    p = memo(rng)
    t, name = p.sentence()
    x0, y0, x1, y1 = t.box(name, p.pad(t))
    one = f"{x0:.2f} {842 - y1:.2f} {x1 - x0:.2f} {y1 - y0:.2f} re "
    p.sheet.add(Raw(f"0 g {one}{one}f*"))
    return clean(p, "a doubled rectangle that paints nothing", only=("hand written",))


@layout("clipped box", 2)
def clipped(rng):
    p = memo(rng)
    t, name = p.sentence()
    x0, y0, x1, y1 = t.box(name, p.pad(t))
    p.sheet.add(
        Raw(
            f"20 20 40 20 re W n 0 g {x0:.2f} {842 - y1:.2f} {x1 - x0:.2f} {y1 - y0:.2f} re f"
        )
    )
    return clean(p, "a clip keeps the box off the text", only=("hand written",))


@layout("hidden annotation", 2)
def unseen(rng):
    p = memo(rng)
    t, name = p.sentence()
    p.sheet.add(Annot("Square", t.box(name, p.pad(t)), flags=2))
    return clean(
        p, "the comment is hidden, the text can be read", accept=("uncertain",)
    )


@layout("yellow highlight", 3)
def pastel(rng):
    p = memo(rng)
    t, name = p.sentence()
    color = rng.choice([(1, 0.95, 0.2), (0.6, 1, 0.6), (1, 0.7, 0.85)])
    p.sheet.rect(t.box(name, p.pad(t)), color, blend=rng.choice(["Multiply", "Darken"]))
    return clean(p, "pastel highlighter, text stays readable")


@layout("grey highlight", 3)
def shade(rng):
    p = memo(rng)
    t, _ = p.sentence()
    p.sheet.rect(t.box(None, p.pad(t)), (0.75, 0.75, 0.75), blend="Multiply")
    return clean(p, "grey highlighter over a whole line")


@layout("low opacity highlight", 3)
def glass(rng):
    p = memo(rng)
    t, name = p.sentence()
    p.sheet.rect(
        t.box(name, p.pad(t)), rng.choice([(1, 0, 0), (0, 0.4, 1)]), alpha=0.35
    )
    return clean(p, "coloured glass over the text")


@layout("highlight annotation", 2)
def green_note(rng):
    p = memo(rng)
    t, name = p.sentence()
    p.sheet.add(
        Annot("Highlight", t.box(name, p.pad(t)), (0.5, 1, 0.5), blend="Multiply")
    )
    return clean(p, "green highlight comment")


@layout("text over box", 4)
def label(rng):
    p = memo(rng)
    t, _ = p.sentence()
    fill, ink = rng.choice([((0.1, 0.2, 0.4), WHITE), ((0.9, 0.9, 0.9), BLACK)])
    p.sheet.ops.remove(t)
    p.sheet.rect((20, t.y - t.size, 575, t.y + 0.4 * t.size), fill)
    p.sheet.add(Text(t.x, t.y, t.s, t.font, t.size, ink))
    return clean(p, "a band painted before its text")


@layout("neighbouring band", 4)
def band(rng):
    p = memo(rng, size=rng.choice([9.5, 13, 20]))
    t, _ = p.sentence()
    _, y0, x1, y1 = t.box(None, 0)
    if rng.random() < 0.5:
        p.sheet.rect((30, y1 + 0.4, x1, y1 + 0.4 + p.size * 0.15))
    else:
        p.sheet.rect((30, y0 - 0.4 - p.size * 0.15, x1, y0 - 0.4))
    return clean(p, "a thick rule right next to the ink but touching no letter")


@layout("repainted slide", 3)
def deck(rng):
    p = memo(rng, before=0, size=rng.choice([15, 20]))
    first = [p.sentence()[0] for _ in range(3)]
    for _ in range(2):
        p.sheet.rect((0, 0, 595, 842), (0.1, 0.1, 0.2))
        p.sheet.add(*[Text(t.x, t.y, t.s, t.font, t.size, WHITE) for t in first])
    return Plan(p.sheet, "clean", None, "the slide is painted three times, text last")


@layout("watermark", 2)
def stamp_mark(rng):
    p = memo(rng)
    p.filler(3)
    p.sheet.add(Text(60, 160, "COPY", p.font, 150, (0.9, 0.2, 0.2), 0.2))
    return clean(p, "large pale word over the lines")


@layout("box beside text", 3)
def gap(rng):
    p = memo(rng)
    t = p.line("Seen by")
    top = t.y - 0.8 * t.size
    p.sheet.rect((t.end + 0.2 * t.size, top, t.end + 7 * t.size, t.y + 0.2 * t.size))
    return clean(p, "a proper redaction bar after a label")


@layout("picture behind text", 2)
def backdrop(rng):
    p = Pad(rng, WORDS)
    p.sheet.add(Picture((30, 30, 565, 500), "photo9"))
    p.filler(4)
    return clean(p, "photo painted before the text")


@layout("scan with text layer", 3)
def searchable(rng):
    p = Pad(rng, WORDS, size=10.5, font="Gentium Basic")
    ts = [p.sentence(invisible=True)[0] for _ in range(6)]
    p.sheet.ops.insert(0, scanned(ts))
    return Plan(p.sheet, "clean", None, "searchable scan", accept=("uncertain",))


@layout("scan without text", 2)
def fax(rng):
    p = Pad(rng, WORDS, size=12)
    p.sheet.add(
        Picture((0, 0, 595, 842), "scan:" + "\n".join(rng.sample(WORDS.lines, 3)))
    )
    return Plan(p.sheet, "uncertain", None, "a picture of a page", code="no_text")


# Typeset documents ---------------------------------------------------------

TEXTS = {
    "latin": (WORDS.names, WORDS.sentences, WORDS.lines),
    "ligatures": (
        ["Buffy Affleck", "Sofie Finch", "Flora Pfeiffer"],
        ["Traffic officer {n} filled in the file.", "A brief from {n} was sufficient."],
        ["Efforts to simplify the workflow continue."],
    ),
    "cyrillic": (SCRIPTS[0].names, SCRIPTS[0].sentences, SCRIPTS[0].lines),
    "arabic": (
        ["هدى العبدالله", "طارق البغدادي", "ياسمين فؤاد"],
        ["وصل الشاهد {n} قبل الظهر", "تم نقل المريض {n} يوم الأحد"],
        ["لم يقدم أي اعتراض خلال ثلاثين يوما"],
    ),
    "hindi": (
        ["सुनीता चतुर्वेदी", "विक्रम सिंह", "प्रिया द्विवेदी"],
        ["गवाह {n} सुबह पहुँचे", "रोगी {n} को दूसरे वार्ड में भेजा गया"],
        ["तीस दिनों में कोई आपत्ति नहीं आई"],
    ),
    "chinese": (SCRIPTS[1].names, SCRIPTS[1].sentences, SCRIPTS[1].lines),
    "japanese": (SCRIPTS[2].names, SCRIPTS[2].sentences, SCRIPTS[2].lines),
}
FONT = {
    "latin": ["Caladea", "Gentium Basic", "Clear Sans", "DejaVu Serif"],
    "ligatures": ["Caladea", "Clear Sans", "DejaVu Serif"],
    "cyrillic": ["FreeSerif", "Liberation Sans"],
    "arabic": ["Noto Sans Arabic", "Noto Naskh Arabic"],
    "hindi": ["Noto Serif Devanagari", "Noto Sans Devanagari"],
    "chinese": ["Noto Serif CJK SC"],
    "japanese": ["Noto Serif CJK JP"],
}
CAN = {
    "ligatures": ["Chrome", "pdfTeX", "XeTeX", "Typst", "LibreOffice Writer"],
    "cyrillic": ["Chrome", "XeTeX", "LuaTeX", "Typst", "LibreOffice Draw"],
    "arabic": [
        "Chrome",
        "WeasyPrint",
        "Typst",
        "LibreOffice Writer",
        "LibreOffice Draw",
    ],
    "hindi": ["Chrome", "WeasyPrint", "XeTeX", "Typst", "LibreOffice Draw"],
    "chinese": ["Chrome", "LuaTeX", "Typst", "LibreOffice Draw"],
    "japanese": ["Chrome", "XeTeX", "Typst", "LibreOffice Writer"],
}


def papers(rng):
    stampers = cycle(
        ["pdf-lib", "Cairo", "PyMuPDF", "ReportLab", "hand written", "fpdf2"]
    )
    kw = {"fonts": FONT, "sizes": (8, 9.5, 11, 13, 17)}
    out = []
    marks = cycle([m for m in MARKS if m != "black"])
    looks = cycle(INLINE)
    for producer in EVERY:
        out.append(marked(rng, TEXTS, "latin", producer, "black", **kw))
        out.append(marked(rng, TEXTS, "latin", producer, "black", parts=2, **kw))
        out.append(
            marked(rng, TEXTS, "latin", producer, "applied", "hand written", **kw)
        )
        for _ in range(6):
            mark = next(marks)
            tool = next(stampers)
            if mark == "yellow":
                tool = "Cairo"
            plan = marked(rng, TEXTS, "latin", producer, mark, tool, **kw)
            if mark == "yellow":
                # A stamped Cairo page is an isolated group, so its Multiply never meets
                # the text and the yellow is opaque. First listed as clean, which was wrong:
                # both poppler and MuPDF draw a plain yellow box with no name in it.
                names = [
                    r[0]
                    for line in plan.doc.paragraphs
                    for r in line
                    if isinstance(r, tuple)
                ]
                plan.style, plan.verdict, plan.text = (
                    "opaque highlight",
                    "leak",
                    names[0],
                )
                plan.why = "Multiply inside an isolated group hides the text"
            out.append(plan)
        for _ in range(3):
            look = next(looks)
            if look == "cover" and "Office" in producer:
                continue
            out.append(styled(rng, TEXTS, "latin", producer, look, **kw))
    for script, producers in CAN.items():
        for producer in producers:
            out.append(
                marked(rng, TEXTS, script, producer, "black", next(stampers), **kw)
            )
            out.append(marked(rng, TEXTS, script, producer, "white", **kw))
    for producer in ("Chrome", "Typst", "pdfTeX", "LibreOffice Writer"):
        # Finished files that went through another program afterwards.
        for tool in ("Ghostscript", "poppler cairo"):
            doc, text = compose(rng, TEXTS, "latin", producer, **kw)
            style, verdict, why = MARKS["black"]
            out.append(
                DocPlan(style, producer, doc, verdict, text, f"{why}; rewritten by {tool}",
                        mark="black", tool=next(stampers), rewrite=tool)
            )  # fmt: skip
    return out + list(naturals(rng))


HTML = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Survey</title><style>
@page{size:A4;margin:0}*{-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{margin:0;padding:50pt;font:10pt/1.6 'Clear Sans'}%s</style><body>%s"""


def naturals(rng):
    days = "".join(
        f'<div style="margin-left:{rng.randrange(0, 200)}pt;width:{rng.randrange(80, 200)}pt">'
        f"Phase {n}</div>"
        for n in range(6)
    )
    sheets = [
        ("chart", "div{background:#334;color:#fff;margin:3pt;padding:2pt 6pt;border-radius:9pt}",
         days, "names on the bars of a time plan"),
        ("dark banner", "body{background:#000;color:#eee}pre{background:#222;padding:8pt}",
         "<h1>Night mode</h1><p>Light text on black.<pre>total = 40 + 2</pre>",
         "a page in dark colours"),
        ("shaded table", ("td{padding:5pt;background:#e6e6e6;border:1pt solid #fff}th{background:"
         "#000;color:#fff}"), "<table><tr><th>Item<th>Cost" + "".join(
             f"<tr><td>Part {n}<td>{rng.randrange(10, 99)}" for n in range(7)) + "</table>",
         "cell shading behind the text"),
        ("applied redaction", "i{display:inline-block;background:#000;width:80pt;height:1em}",
         "<p>Witness <i></i> arrived shortly after nine.<p><i></i> has worked here since 2011.",
         "bars with no text inside"),
    ]  # fmt: skip
    for producer in ("Chrome", "WeasyPrint"):
        for style, css, body, why in sheets:
            yield natural(style, producer, HTML % (css, body), why)
    tex = (
        r"\documentclass{article}\usepackage[table]{xcolor}\usepackage{tcolorbox}"
        r"\begin{document}\begin{tcolorbox}[colback=blue!5,colframe=black,title=Important notice]"
        r"Costs above the limit need approval.\end{tcolorbox}"
        r"\begin{tabular}{ll}\rowcolor{black}\color{white}Item&\color{white}Cost\\"
        r"\rowcolor{gray!30}Paper&12\\ \cellcolor{yellow}Ink&40\end{tabular}\end{document}"
    )
    for producer in ("pdfTeX", "LuaTeX"):
        yield natural("text over box", producer, tex, "title bars and coloured cells")
    yield natural(
        "heatmap", "Typst",
        "#grid(columns:5," + ",".join(
            f"grid.cell(fill:rgb({rng.randrange(0, 120)},60,90),inset:8pt)"
            f"[#text(fill:white)[{rng.randrange(10, 99)}]]" for _ in range(25)) + ")",
        "numbers on coloured cells",
    )  # fmt: skip
    yield natural("chart", "matplotlib", pie, "labels on the slices of a pie")
    yield natural("chart", "matplotlib", note, "a note in its own black box on an area")


def pie(fig):
    fig.add_subplot().pie(
        [3, 2, 1], labels=["Rent", "Food", "Fuel"], autopct="%d%%", labeldistance=0.7
    )


def note(fig):
    ax = fig.add_subplot()
    ax.fill_between([0, 1, 2], [3, 1, 2], color="navy")
    ax.text(0.8, 0.5, "Low point", color="white", bbox={"facecolor": "black"})
