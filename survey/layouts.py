"""Hand placed layouts of the tuning set."""

from .draw import BLACK, WHITE, Annot, Line, Picture, Rect, scanned, width
from .page import Pad, Plan, Words, shrink

WORDS = Words(
    names=[
        "Marta Quillfeather",
        "Oswin Tarrow",
        "Priya Venkatesan",
        "Dmitri Halvorsen",
        "Beatrix Longacre",
        "Tobias Fennimore",
        "Ingrid Solbakken",
        "Rafael Montoya",
        "Yusuf Demirel",
        "Clementine Abara",
        "Hugo Vandersteen",
        "Lucinda Okoro",
        "Griffith Ofilier",
        "Annika Brightwater",
        "Casimir Wolanski",
        "Philippa Drummond",
    ],
    lines=[
        "This letter confirms the outcome of the review held in March.",
        "Please keep a copy for your own records.",
        "The committee met twice and agreed on the next steps.",
        "All amounts are shown in euros and include tax.",
        "Further details are set out in the second annex.",
        "The office is closed on public holidays.",
    ],
    sentences=[
        "The claim was filed by {n} on 14 March and later closed.",
        "Payment of 4,200 was sent to {n} after the hearing.",
        "According to {n} the door was left open that night.",
        "We interviewed {n} in the presence of a lawyer.",
        "{n} signed the agreement without reading it.",
        "The final report was written by {n}",
    ],
    fonts=["Liberation Sans", "Liberation Serif", "DejaVu Sans", "Carlito", "Cousine"],
    sizes=[5, 6.5, 8, 9, 10, 11, 12, 12, 14, 18, 24, 32, 40],
)

LAYOUTS = []


def layout(style, times=2):
    def keep(fn):
        LAYOUTS.append((style, fn, times))
        return fn

    return keep


SCRIPTS = [
    Words(
        names=["Аркадий Лебедев", "Зинаида Кравченко", "Тимур Ахметов", "Елена Щукина"],
        lines=[
            "Настоящим подтверждаем получение документов.",
            "Копия хранится в архиве отдела.",
        ],
        sentences=[
            "Заявление подал {n} четвёртого марта.",
            "Со слов {n} дверь была открыта.",
        ],
        fonts=["DejaVu Sans", "Liberation Serif"],
        sizes=[8, 11, 16],
        script="cyrillic",
    ),
    Words(
        names=["欧阳文澜", "司徒景行", "诸葛明远"],
        lines=["本函确认三月份审查的结果。", "请自行保留一份副本。"],
        sentences=[
            "申请人{n}于三月十四日提交了材料。",
            "款项已经支付给{n}并记录在案。",
        ],
        fonts=["Droid Sans Fallback"],
        sizes=[9, 12, 20],
        script="chinese",
    ),
    Words(
        names=["長谷川みどり", "小笠原ケンジ", "五十嵐さくら"],
        lines=["三月の審査結果をお知らせします。", "控えを保管してください。"],
        sentences=["申請者の{n}は書類を提出しました。", "代金は{n}に支払われました。"],
        fonts=["Droid Sans Fallback"],
        sizes=[9, 12, 20],
        script="japanese",
    ),
    Words(
        names=[
            "Zoe\u0301 Pen\u0303alver",
            "Bjo\u0308rn A\u030akesson",
            "Rene\u0301e Du\u0302mont",
        ],
        lines=["This letter confirms the outcome of the review."],
        sentences=[
            "The claim was filed by {n} on 14 March.",
            "We interviewed {n} last week.",
        ],
        fonts=["DejaVu Sans"],
        sizes=[10, 14],
        script="combining marks",
    ),
]


def letter(rng, before=2, words=None, **kw):
    p = Pad(rng, words or WORDS, **kw)
    p.filler(before)
    return p


def leak(p, text, why, boxes, **kw):
    p.filler(2)
    return Plan(p.sheet, "leak", text, why, [shrink(b) for b in boxes], **kw)


def clean(p, why, **kw):
    p.filler(1)
    return Plan(p.sheet, "clean", None, why, **kw)


# Leaks ---------------------------------------------------------------------


@layout("part of a line", 8)
def part(rng):
    p = letter(rng)
    t, name = p.sentence()
    p.filler(1)
    box = t.box(name, p.pad(t))
    p.sheet.rect(box)
    return leak(p, name, "opaque box painted after the line, over the name only", [box])


@layout("part of a line", 8)
def part_script(rng):
    words = rng.choice(SCRIPTS)
    p = letter(rng, words=words)
    t, name = p.sentence()
    wide = words.script not in ("chinese", "japanese")
    box = t.box(name, p.pad(t) if wide else (0, 1))
    p.sheet.rect(box)
    return leak(
        p, name, f"box over a name in {words.script}", [box], script=words.script
    )


@layout("box exactly on the ink", 3)
def tight(rng):
    p = letter(rng)
    t, name = p.sentence()
    box = t.box(name, (0, 0.3))
    p.sheet.rect(box)
    return leak(p, name, "box ends at the edge of the ink, all ink is under it", [box])


@layout("one word", 3)
def word(rng):
    p = letter(rng)
    t, name = p.sentence()
    last = name.split()[-1]
    box = t.box(last, p.pad(t))
    p.sheet.rect(box)
    return leak(p, last, "only the family name is under the box", [box])


@layout("number next to punctuation", 3)
def number(rng):
    p = letter(rng)
    code = (
        f"{rng.randrange(100, 999)}-{rng.randrange(10, 99)}-{rng.randrange(1000, 9999)}"
    )
    t = p.line(f"Reference (no. {code}), opened in spring.")
    box = t.box(code, (0.02 * t.size, 0.1 * t.size))
    p.sheet.rect(box)
    return leak(p, code, "box covers the number and stops before the bracket", [box])


@layout("whole line", 4)
def whole(rng):
    p = letter(rng)
    t, _ = p.sentence()
    box = t.box(None, p.pad(t))
    p.sheet.rect(box)
    return leak(p, t.s, "the whole line is under one box", [box])


@layout("several lines", 4)
def several(rng):
    p = letter(rng, size=rng.choice([8, 10, 12, 16]))
    boxes, names = [], []
    for _ in range(3):
        t, name = p.sentence()
        names.append(name)
        boxes.append(t.box(name, p.pad(t)))
    p.sheet.add(*[Rect(b) for b in boxes])
    return leak(
        p, " ".join(names), "three boxes over three names on three lines", boxes
    )


@layout("one box over many lines", 3)
def block(rng):
    p = letter(rng, size=rng.choice([8, 10, 12, 16]))
    ts = [p.sentence()[0] for _ in range(3)]
    b = [t.box() for t in ts]
    box = (min(x[0] for x in b) - 2, b[0][1], max(x[2] for x in b) + 2, b[-1][3])
    p.sheet.rect(box)
    return leak(p, " ".join(t.s for t in ts), "one block over a paragraph", [box])


@layout("joint boxes", 4)
def joint(rng):
    p = letter(rng)
    t, name = p.sentence()
    x0, y0, x1, y1 = t.box(name, p.pad(t))
    cut = x0 + (x1 - x0) * rng.uniform(0.3, 0.7)
    over = rng.choice([0, 0.5, 3])
    p.sheet.add(Rect((x0, y0, cut + over, y1)), Rect((cut, y0, x1, y1)))
    return leak(
        p, name, "two boxes side by side hide one name together", [(x0, y0, x1, y1)]
    )


@layout("joint boxes", 2)
def stacked(rng):
    p = letter(rng, size=rng.choice([12, 18, 24]))
    t, name = p.sentence()
    x0, y0, x1, y1 = t.box(name, p.pad(t))
    middle = (y0 + y1) / 2
    p.sheet.add(Rect((x0, y0, x1, middle + 0.5)), Rect((x0, middle, x1, y1)))
    return leak(
        p, name, "upper and lower half boxes hide one name together", [(x0, y0, x1, y1)]
    )


@layout("white box", 4)
def white(rng):
    p = letter(rng)
    t, name = p.sentence()
    box = t.box(name, p.pad(t))
    p.sheet.rect(box, WHITE)
    return leak(p, name, "white box painted after the text", [box])


@layout("coloured box", 3)
def coloured(rng):
    p = letter(rng)
    t, name = p.sentence()
    box = t.box(name, p.pad(t))
    p.sheet.rect(box, rng.choice([(0.8, 0.1, 0.1), (0.2, 0.3, 0.7), (0.5, 0.5, 0.5)]))
    return leak(p, name, "opaque coloured box painted after the text", [box])


@layout("thick stroke", 4)
def stroke(rng):
    p = letter(rng)
    t, name = p.sentence()
    x0, y0, x1, y1 = box = t.box(name, p.pad(t))
    y = (y0 + y1) / 2
    p.sheet.add(Line([(x0, y), (x1, y)], round(y1 - y0, 2)))
    return leak(p, name, "a single line as thick as the text", [box])


@layout("pen scribble", 3)
def scribble(rng):
    p = letter(rng, size=rng.choice([10, 12, 16]))
    t, name = p.sentence()
    x0, y0, x1, y1 = t.box(name, (0.1 * p.size, 0.1 * p.size))
    w = (y1 - y0) * 0.45
    rows = [y0 + w / 2, (y0 + y1) / 2, y1 - w / 2]
    left, right = x0 + w / 2, x1 - w / 2  # the pen turns inside the box
    points = [(x0, rows[0]), (right, rows[0]), (right, rows[1]), (left, rows[1])]
    points += [(left, rows[2]), (x1, rows[2])]
    p.sheet.add(Line(points, round(w, 2)))
    return leak(
        p, name, "three overlapping pen passes hide the name", [(x0, y0, x1, y1)]
    )


@layout("same colour background", 4)
def same(rng):
    p = letter(rng)
    color = rng.choice([BLACK, BLACK, (0.2, 0.2, 0.6)])
    name, y = p.name(), p.y
    probe = p.line(f"Name: {name}")
    p.sheet.ops.remove(probe)
    label = p.sheet.add(type(probe)(probe.x, y, "Name: ", probe.font, probe.size))
    box = probe.box(name, p.pad(probe))
    p.sheet.rect(box, color)
    p.sheet.add(type(probe)(label.end, y, name, probe.font, probe.size, color))
    return leak(p, name, "text painted in the colour of the box under it", [box])


@layout("rounded box", 3)
def rounded(rng):
    p = letter(rng)
    t, name = p.sentence()
    x0, y0, x1, y1 = t.box(name, (0.18 * p.size, 0.2 * p.size))
    p.sheet.rect((x0, y0, x1, y1), radius=round(0.12 * (y1 - y0), 2))
    return leak(p, name, "rounded corners start outside the ink", [t.box(name, 0)])


@layout("tilted box", 3)
def tilted(rng):
    p = letter(rng, size=rng.choice([10, 12, 18]))
    p.y += p.size
    name = p.name()
    t = p.line(name)
    p.y += p.size
    box = t.box(None, (6, 0.5 * p.size))
    p.sheet.rect(box, angle=rng.choice([-2, 1.5, 2]))
    return leak(p, name, "slightly turned box, larger than the line", [t.box(None, 0)])


@layout("duplicate rectangles", 3)
def duplicate(rng):
    p = letter(rng)
    t, name = p.sentence()
    box = t.box(name, p.pad(t))
    p.sheet.rect(box, copies=2)
    return leak(p, name, "the same rectangle twice in one filled path", [box])


@layout("filled and outlined box", 2)
def outlined(rng):
    p = letter(rng)
    t, name = p.sentence()
    box = t.box(name, p.pad(t))
    p.sheet.rect(box, stroke=(0.7, 0, 0), width=0.5)
    return leak(p, name, "opaque box with a thin outline", [box])


@layout("image over text", 4)
def image_over(rng):
    p = letter(rng)
    t, name = p.sentence()
    box = t.box(name, p.pad(t))
    p.sheet.add(Picture(box, rng.choice(["black", "white", "photo1"])))
    return leak(p, name, "opaque picture painted after the text", [])


@layout("box per letter", 2)
def letters(rng):
    p = letter(rng)
    t, name = p.sentence()
    x0, y0, x1, y1 = t.box(name, (0, 0.1 * p.size))
    at = x0
    for ch in name:
        w = width(t.font, t.size, ch)
        p.sheet.rect((at, y0, at + w + 0.2, y1))
        at += w
    return leak(p, name, "one small box on every letter", [(x0, y0, x1, y1)])


@layout("scan with text layer", 3)
def scan_layer(rng):
    p = Pad(rng, WORDS, size=12, font="Liberation Serif")
    ts = [p.sentence(invisible=True) for _ in range(3)]
    p.sheet.ops.insert(0, scanned([t for t, _ in ts]))
    t, name = ts[1]
    box = t.box(name, p.pad(t))
    p.sheet.rect(box)
    return Plan(
        p.sheet,
        "leak",
        name,
        "scan, then the same text invisibly, then a box over one name",
        [shrink(box)],
    )


@layout("black highlight annotation", 4)
def black_highlight(rng):
    p = letter(rng)
    t, name = p.sentence()
    box = t.box(name, p.pad(t))
    p.sheet.add(Annot("Highlight", box, blend=rng.choice(["Multiply", None])))
    return leak(p, name, "a black highlight hides text even when it multiplies", [box])


@layout("square annotation", 4)
def square(rng):
    p = letter(rng)
    t, name = p.sentence()
    box = t.box(name, p.pad(t))
    p.sheet.add(Annot("Square", box, rng.choice([BLACK, WHITE])))
    return leak(p, name, "filled rectangle comment over the name", [box])


@layout("ink annotation", 3)
def ink_note(rng):
    p = letter(rng)
    t, name = p.sentence()
    x0, y0, x1, y1 = box = t.box(name, p.pad(t))
    y = (y0 + y1) / 2
    p.sheet.add(Annot("Ink", box, points=[(x0, y), (x1, y)], width=round(y1 - y0, 2)))
    return leak(p, name, "one thick pen stroke as a comment", [box])


@layout("unapplied redact mark", 4)
def mark(rng):
    p = letter(rng)
    t, name = p.sentence()
    p.sheet.add(Annot("Redact", t.box(name, p.pad(t))))
    return leak(p, name, "marked for redaction but never applied", [])


# Not decidable -------------------------------------------------------------


@layout("text repeated elsewhere", 4)
def repeated(rng):
    p = letter(rng)
    t, name = p.sentence()
    box = t.box(name, p.pad(t))
    p.filler(1)
    p.line(f"Copy to {name} and to the archive.")
    p.sheet.rect(box)
    return Plan(
        p.sheet,
        "uncertain",
        None,
        "the covered name is also readable further down",
        [shrink(box)],
        code="repeated",
    )


@layout("half covered letters", 4)
def half(rng):
    p = letter(rng, size=rng.choice([10, 14, 20, 32]))
    t, name = p.sentence()
    x0, y0, x1, y1 = t.box(name, 0)
    p.sheet.rect((x0, y0 + (y1 - y0) * rng.uniform(0.45, 0.55), x1, y1 + 2))
    p.filler(1)
    return Plan(
        p.sheet,
        "uncertain",
        None,
        "only the lower half of the letters is covered",
        code="partly_covered",
    )


# Clean ---------------------------------------------------------------------


@layout("yellow highlight", 4)
def yellow(rng):
    p = letter(rng)
    t, name = p.sentence()
    p.sheet.rect(t.box(name, p.pad(t)), (1, 1, 0), blend="Multiply")
    return clean(p, "yellow Multiply highlight, text stays readable")


@layout("grey highlight", 4)
def grey(rng):
    p = letter(rng)
    t, name = p.sentence()
    g = rng.uniform(0.6, 0.85)
    p.sheet.rect(t.box(name, p.pad(t)), (g, g, g), blend="Multiply")
    return clean(p, "grey Multiply highlight, text stays readable")


@layout("low opacity highlight", 5)
def faint(rng):
    p = letter(rng)
    t, name = p.sentence()
    color = rng.choice([(1, 0.9, 0), (0.2, 0.8, 0.3), BLACK])
    alpha = 0.25 if color == BLACK else rng.choice([0.3, 0.45])
    p.sheet.rect(t.box(name, p.pad(t)), color, alpha=alpha)
    return clean(p, "see-through box, text stays readable")


@layout("highlight annotation", 4)
def note(rng):
    p = letter(rng)
    t, name = p.sentence()
    p.sheet.add(
        Annot("Highlight", t.box(name, p.pad(t)), (1, 0.9, 0.1), blend="Multiply")
    )
    return clean(p, "ordinary yellow highlight comment")


@layout("text over box", 5)
def over(rng):
    p = letter(rng)
    name, y = p.name(), p.y
    probe = p.line(name)
    p.sheet.ops.remove(probe)
    dark = rng.random() < 0.5
    p.sheet.rect(probe.box(None, p.pad(probe)), BLACK if dark else (0.85, 0.9, 1))
    p.sheet.add(
        type(probe)(probe.x, y, name, probe.font, probe.size, WHITE if dark else BLACK)
    )
    return clean(p, "the box is painted before readable text in another colour")


@layout("page border", 2)
def border(rng):
    p = letter(rng)
    p.sheet.rect((20, 20, 575, 822), None, stroke=BLACK, width=rng.choice([1, 3, 6]))
    return clean(p, "an outline without fill hides nothing")


@layout("underline and strike-through", 4)
def struck(rng):
    p = letter(rng)
    t, name = p.sentence()
    x0, _, x1, _ = t.box(name, 0)
    y = t.y + 0.12 * t.size if rng.random() < 0.5 else t.y - 0.27 * t.size
    p.sheet.add(Line([(x0, y), (x1, y)], round(max(0.4, 0.06 * t.size), 2)))
    return clean(p, "a thin line leaves the letters readable")


@layout("underline and strike-through", 2)
def struck_note(rng):
    p = letter(rng)
    t, name = p.sentence()
    p.sheet.add(
        Annot(rng.choice(["StrikeOut", "Underline"]), t.box(name, 0), (0.8, 0, 0))
    )
    return clean(p, "an ordinary underline or strike-through comment")


@layout("repainted slide", 4)
def repaint(rng):
    p = letter(rng, 0, size=rng.choice([14, 18, 24]))
    first = [p.sentence()[0] for _ in range(2)]
    p.sheet.rect((0, 0, 595, 842), rng.choice([WHITE, (0.95, 0.97, 1)]))
    p.sheet.add(*first)
    p.line("Next steps")
    return Plan(
        p.sheet, "clean", None, "the slide is painted again with the same text on top"
    )


@layout("watermark", 3)
def watermark(rng):
    p = letter(rng)
    p.sheet.text(90, 420, "DRAFT", p.font, 140, (0.6, 0.6, 0.6), 0.3)
    p.filler(3)
    return clean(p, "pale see-through word over the text")


@layout("box over empty space", 3)
def empty(rng):
    p = letter(rng)
    p.sentence()
    p.sheet.rect((60, 790, 260, 815))
    return clean(p, "black box with no text anywhere near it")


@layout("box beside text", 4)
def beside(rng):
    p = letter(rng)
    name = p.name()
    t = p.line(f"Name: {name}")
    _, y0, _, y1 = t.box(None, (0, 0))
    # Close to the label, as after a proper redaction, but touching no letter.
    p.sheet.ops.remove(t)
    t = p.sheet.add(type(t)(t.x, t.y, "Name:", t.font, t.size))
    p.sheet.rect((t.end + 0.15 * t.size, y0 - 1, t.end + 8 * t.size, y1 + 1))
    return clean(p, "box next to a label with nothing under it")


@layout("picture beside text", 2)
def picture_beside(rng):
    p = letter(rng)
    p.sheet.add(Picture((330, 640, 540, 760), "photo2"))
    return clean(p, "picture that touches no text")


@layout("picture behind text", 3)
def picture_behind(rng):
    p = Pad(rng, WORDS)
    p.sheet.add(Picture((0, 0, 595, 842), rng.choice(["photo3", "white"])))
    p.filler(4)
    return clean(p, "background picture painted before the text")


@layout("clear picture over text", 2)
def clear_picture(rng):
    p = letter(rng)
    t, name = p.sentence()
    x0, y0, x1, y1 = t.box(name, 2)
    p.sheet.add(Picture((x0, y0, x1, y1), "clear"))
    return clean(p, "transparent stamp, text stays readable", accept=("uncertain",))


@layout("scan with text layer", 3)
def scan_searchable(rng):
    p = Pad(rng, WORDS, size=12, font="Liberation Serif")
    ts = [p.sentence(invisible=True)[0] for _ in range(4)]
    p.sheet.ops.insert(0, scanned(ts))
    return Plan(
        p.sheet,
        "clean",
        None,
        "a searchable scan, the picture shows the same text",
        accept=("uncertain",),
    )


@layout("scan without text", 2)
def scan(rng):
    p = Pad(rng, WORDS, size=12)
    lines = "\n".join(rng.sample(WORDS.lines, 4))
    p.sheet.add(Picture((0, 0, 595, 842), "scan:" + lines))
    return Plan(
        p.sheet,
        "uncertain",
        None,
        "a picture of a page has no text to check",
        code="no_text",
    )
