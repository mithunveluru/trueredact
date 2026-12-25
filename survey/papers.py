"""Typeset documents of the tuning set: letters in many scripts, tables, charts."""

import re
from functools import partial
from itertools import cycle

from .docs import Doc, DocPlan
from .layouts import WORDS

TEXTS = {
    "latin": (WORDS.names, WORDS.sentences, WORDS.lines),
    "ligatures": (
        ["Griffith Ofilier", "Steffi Pfluger", "Fiona Baffles", "Alfie Hoffland"],
        ["The office file of {n} was found first.", "Staff offered {n} five fields."],
        ["The final figures affect the flow of traffic."],
    ),
    "cyrillic": (
        ["Аркадий Лебедев", "Зинаида Кравченко", "Тимур Ахметов", "Елена Щукина"],
        ["Заявление подал {n} четвёртого марта.", "Со слов {n} дверь была открыта."],
        ["Настоящим подтверждаем получение документов."],
    ),
    "arabic": (
        ["سليم الحداد", "نورة القحطاني", "كريم منصور", "ليلى الشامي"],
        ["قدم الطلب {n} في شهر مارس", "تم دفع المبلغ إلى {n} بعد الجلسة"],
        ["نؤكد لكم استلام جميع المستندات المطلوبة"],
    ),
    "hindi": (
        ["अर्जुन मेहता", "कविता शर्मा", "रोहन विश्वकर्मा", "मीरा कुलकर्णी"],
        ["यह आवेदन {n} ने मार्च में दिया था", "भुगतान {n} को किया गया"],
        ["कृपया अपने पास एक प्रति रखें"],
    ),
    "chinese": (
        ["欧阳文澜", "司徒景行", "诸葛明远", "王晓明"],
        ["申请人{n}于三月十四日提交了材料。", "款项已经支付给{n}并记录在案。"],
        ["本函确认三月份审查的结果。"],
    ),
    "japanese": (
        ["長谷川みどり", "小笠原ケンジ", "五十嵐さくら", "山本涼子"],
        ["申請者の{n}は書類を提出しました。", "代金は{n}に支払われました。"],
        ["三月の審査結果をお知らせします。"],
    ),
}
LANG = {
    "cyrillic": "ru",
    "arabic": "ar",
    "hindi": "hi",
    "chinese": "zh",
    "japanese": "ja",
}
FONT = {
    "latin": ["Liberation Serif", "Liberation Sans", "Carlito"],
    "ligatures": ["DejaVu Sans", "Carlito", "Liberation Serif"],
    "cyrillic": ["DejaVu Sans", "Liberation Serif"],
    "arabic": ["Noto Naskh Arabic"],
    "hindi": ["Noto Sans Devanagari"],
    "chinese": ["Noto Sans CJK SC"],
    "japanese": ["Noto Sans CJK JP"],
}
SPECIAL = {"pdfTeX": ["lmr", "ptm", "bch", "cmr"], "dvips": ["ptm", "bch", "phv"]}


def compose(rng, texts, script, producer, parts=1, fonts=FONT, sizes=(9, 10, 12, 14)):
    names, sentences, lines = texts[script]
    chosen = rng.sample(names, parts)
    paragraphs = [[rng.choice(lines)]]
    for n, name in enumerate(chosen):
        before, after = rng.choice(sentences).split("{n}")
        paragraphs.append([p for p in (before, (name, n), after) if p])
        paragraphs.append([rng.choice(lines)])
    font = rng.choice(SPECIAL.get(producer) or fonts[script])
    doc = Doc(paragraphs, font, rng.choice(sizes), LANG.get(script, "en"))
    return doc, " ".join(chosen)


EVERY = ["Chrome", "WeasyPrint", "pdfTeX", "XeTeX", "LuaTeX", "tectonic", "Typst",
         "LibreOffice Writer", "LibreOffice Draw", "dvips"]  # fmt: skip
CAN = {
    "ligatures": EVERY,
    "cyrillic": [p for p in EVERY if p not in ("pdfTeX", "dvips", "tectonic")],
    "arabic": ["Chrome", "WeasyPrint", "XeTeX", "Typst", "LibreOffice Writer"],
    "hindi": ["Chrome", "WeasyPrint", "XeTeX", "LuaTeX", "Typst", "LibreOffice Writer"],
    "chinese": ["Chrome", "WeasyPrint", "XeTeX", "Typst", "LibreOffice Writer"],
    "japanese": ["Chrome", "WeasyPrint", "LuaTeX", "Typst", "LibreOffice Draw"],
}

# mark -> (style, verdict, why)
MARKS = {
    "black": ("part of a line", "leak", "black box over a name inside a line"),
    "white": ("white box", "leak", "white box over a name inside a line"),
    "joint": ("joint boxes", "leak", "two boxes hide one name together"),
    "stroke": ("thick stroke", "leak", "one line as thick as the text"),
    "picture": ("image over text", "leak", "opaque picture painted after the text"),
    "redact": ("unapplied redact mark", "leak", "marked but never applied"),
    "square": ("square annotation", "leak", "filled rectangle comment"),
    "highlight": ("black highlight annotation", "leak", "black highlight comment"),
    "half": ("half covered letters", "uncertain", "only the lower half is covered"),
    "yellow": ("yellow highlight", "clean", "Multiply highlight"),
    "faint": ("low opacity highlight", "clean", "see-through box"),
    "yellow note": ("highlight annotation", "clean", "ordinary highlight comment"),
    "applied": ("applied redaction", "clean", "the text was really removed"),
}
INLINE = {
    "cover": ("part of a line", "leak", "the program's own cover over inline text"),
    "same": (
        "same colour background",
        "leak",
        "black text on the program's black highlight",
    ),
    "yellow": ("yellow highlight", "clean", "the program's own highlighter"),
    "dark": (
        "white text on dark",
        "clean",
        "white text on the program's black highlight",
    ),
    "strike": (
        "underline and strike-through",
        "clean",
        "the program's own strike-through",
    ),
    "under": ("underline and strike-through", "clean", "the program's own underline"),
}


def marked(rng, texts, script, producer, mark, tool="native", parts=1, **kw):
    doc, text = compose(rng, texts, script, producer, parts, **kw)
    style, verdict, why = MARKS[mark]
    if parts > 1 and verdict == "leak":
        style = "several lines"
    return DocPlan(
        style, producer, doc, verdict, text if verdict == "leak" else None, why,
        mark=mark, tool=tool, script=script,
        code="partly_covered" if mark == "half" else None,
    )  # fmt: skip


def styled(rng, texts, script, producer, look, **kw):
    doc, text = compose(rng, texts, script, producer, **kw)
    style, verdict, why = INLINE[look]
    return DocPlan(
        style, producer, doc, verdict, text if verdict == "leak" else None, why,
        inline={0: look}, script=script,
    )  # fmt: skip


def natural(style, producer, source, why):
    return DocPlan(style, producer, None, "clean", None, why, source=source)


def papers(rng):
    stampers = cycle(
        ["PyMuPDF", "ReportLab", "pdf-lib", "Cairo", "fpdf2", "hand written"]
    )
    out = []
    for producer in EVERY:
        out.append(marked(rng, TEXTS, "latin", producer, "black"))
        out.append(marked(rng, TEXTS, "latin", producer, "black", parts=3))
        out.append(marked(rng, TEXTS, "latin", producer, "white"))
        for mark in ("black", "joint", "stroke", "picture", "faint"):
            out.append(marked(rng, TEXTS, "latin", producer, mark, next(stampers)))
        for mark in (
            "redact",
            "square",
            "highlight",
            "half",
            "yellow",
            "yellow note",
            "applied",
        ):
            out.append(marked(rng, TEXTS, "latin", producer, mark, "hand written"))
        looks = ["cover", "same", "yellow", "dark", "strike", "under"]
        if producer == "dvips":
            looks = ["cover", "under"]
        elif producer.startswith("LibreOffice"):
            looks.remove("cover")
        out += [styled(rng, TEXTS, "latin", producer, look) for look in looks]
    for script, producers in CAN.items():
        for producer in producers:
            out.append(marked(rng, TEXTS, script, producer, "black"))
            out.append(marked(rng, TEXTS, script, producer, "black", next(stampers)))
            out.append(marked(rng, TEXTS, script, producer, "yellow", "hand written"))
    return out + list(naturals(rng))


# Whole documents with nothing hidden ---------------------------------------

HTML = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Survey</title><style>
@page{{size:A4;margin:0}}*{{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
body{{margin:0;padding:40pt;font:11pt/1.5 'Liberation Sans'}}{css}</style><body>{body}"""


def cells(rng, rows, columns, tag="td"):
    return [
        [f"{rng.randrange(100, 9999) / 10:.1f}" for _ in range(columns)]
        for _ in range(rows)
    ]


def pages(rng):
    rows = cells(rng, 12, 4)
    table = "".join(
        "<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows
    )
    yield (
        "zebra rows",
        HTML.format(
            css="table{width:100%;border-collapse:collapse}td{padding:4pt;border:.5pt solid #999}"
            "tr:nth-child(even){background:#dde}",
            body=f"<h1>Quarterly figures</h1><table>{table}</table>",
        ),
        "every second row is shaded behind its text",
    )
    yield (
        "dark banner",
        HTML.format(
            css=".b{background:#111;color:#fff;padding:14pt;margin:-40pt -40pt 20pt}",
            body='<div class="b"><h1>Annual report</h1>White on black</div><p>Plain text below.',
        ),
        "white text painted on a dark band",
    )
    yield (
        "buttons",
        HTML.format(
            css="button,.t{border-radius:8pt;padding:6pt 14pt;background:#1558d6;color:#fff;border:0}"
            ".t{background:#eee;color:#222;box-shadow:0 2pt 6pt rgba(0,0,0,.4)}",
            body="<h1>Form</h1><button>Send now</button> <span class=t>Cancel</span>"
            "<p><input value='Typed by hand'> <progress value=40 max=100></progress>",
        ),
        "labels painted on rounded buttons",
    )
    bars = "".join(
        f'<rect x="60" y="{30 + 30 * n}" width="{rng.randrange(60, 380)}" height="22" fill="#2a6"/>'
        f'<text x="66" y="{46 + 30 * n}" fill="#fff">{name}</text>'
        for n, name in enumerate(["North", "South", "East", "West", "Centre"])
    )
    yield (
        "chart",
        HTML.format(
            css="", body=f'<h1>Sales</h1><svg width="500" height="200">{bars}</svg>'
        ),
        "labels painted on bars",
    )
    heat = "".join(
        f'<div style="background:rgb({rng.randrange(120, 255)},90,{rng.randrange(60, 160)})">{c}</div>'
        for r in cells(rng, 6, 6)
        for c in r
    )
    yield (
        "heatmap",
        HTML.format(
            css=".g{display:grid;grid-template-columns:repeat(6,1fr)}.g div{padding:8pt;color:#fff}",
            body=f'<h1>Load</h1><div class="g">{heat}</div>',
        ),
        "numbers painted on coloured cells",
    )
    yield (
        "applied redaction",
        HTML.format(
            css=".r{display:inline-block;background:#000;width:90pt;height:11pt}",
            body="<p>The claim was filed by <span class=r></span> on 14 March."
            "<p>Payment went to <span class=r></span> after the hearing.",
        ),
        "black bars in the line with no text inside",
    )


TEX = r"""\documentclass{article}\usepackage[a4paper,margin=20mm]{geometry}
\usepackage[table]{xcolor}\usepackage{lmodern}\usepackage[T1]{fontenc}\usepackage{tikz}
\begin{document}%s\end{document}"""
BEAMER = r"""\documentclass{beamer}\usetheme{Madrid}\title{Annual review}\author{Survey}
\begin{document}\begin{frame}{Results}\begin{block}{Summary}Costs fell by four percent.
\end{block}\begin{alertblock}{Warning}Two sites are late.\end{alertblock}
\begin{itemize}\item First point\pause\item Second point\end{itemize}\end{frame}\end{document}"""


def bars(fig, values):
    ax = fig.add_subplot()
    made = ax.bar(
        ["North", "South", "East", "West"], values, color="#246", label="Units sold"
    )
    ax.bar_label(made, label_type="center", color="white")
    ax.axhspan(0, 20, alpha=0.3, color="orange")
    ax.legend(loc="upper right", framealpha=1)
    ax.set_ylim(0, 160)


def heat(fig, values, mesh):
    ax = fig.add_subplot()
    rows = [values[n : n + 4] for n in range(0, 16, 4)]
    fig.colorbar(ax.pcolormesh(rows) if mesh else ax.imshow(rows))
    at = 0.5 if mesh else 0
    for y, row in enumerate(rows):
        for x, value in enumerate(row):
            ax.text(x + at, y + at, value, ha="center", va="center", color="w")


def covered(fig, name, color):
    from matplotlib.patches import Rectangle

    fig.add_subplot().plot([1, 3, 2])
    t = fig.text(0.2, 0.93, name, fontsize=14, zorder=3)
    fig.canvas.draw()
    b = t.get_window_extent().transformed(fig.transFigure.inverted())
    size = (b.width + 0.008, b.height + 0.02)
    fig.add_artist(Rectangle((b.x0 - 0.004, b.y0 - 0.01), *size, color=color, zorder=9))


def naturals(rng):
    for producer in ("Chrome", "WeasyPrint"):
        for style, source, why in pages(rng):
            yield natural(style, producer, source, why)
    rows = "".join(" & ".join(r) + r"\\" for r in cells(rng, 10, 4))
    table = (
        r"\rowcolors{1}{gray!25}{white}\begin{tabular}{llll}" + rows + r"\end{tabular}"
    )
    boxes = r"\fcolorbox{red}{yellow!40}{Please note} \colorbox{black}{\color{white}Heading}"
    tikz = r"\begin{tikzpicture}" + "".join(
        rf"\fill[blue!60] (0,-{n}) rectangle ({rng.randrange(3, 9)},-{n}.7);"
        rf"\node[white,anchor=west] at (0,-{n}.35) {{Region {n}}};"
        for n in range(5)
    ) + r"\end{tikzpicture}"  # fmt: skip
    for producer in ("pdfTeX", "tectonic", "XeTeX"):
        yield natural(
            "zebra rows", producer, TEX % table, "shading painted before the cells"
        )
        yield natural(
            "text over box", producer, TEX % boxes, "text painted on colour boxes"
        )
        yield natural("chart", producer, TEX % tikz, "labels painted on bars")
    yield natural(
        "slides", "pdfTeX", BEAMER, "beamer blocks and titles on colour bands"
    )
    typst = (
        '#set text(font:"Liberation Sans")\n#table(columns:4,fill:(_,y)=>if calc.odd(y){luma(210)},'
        + (",".join(f"[{c}]" for r in cells(rng, 9, 4) for c in r) + ")")
    )
    yield natural("zebra rows", "Typst", typst, "shading painted before the cells")
    yield natural(
        "dark banner", "Typst",
        "#rect(fill:black,width:100%,inset:12pt)[#text(fill:white,size:20pt)[Annual report]]\nText.",
        "white text on a black block",
    )  # fmt: skip
    for n in range(2):
        v = [rng.randrange(40, 120) for _ in range(16)]
        yield natural(
            "chart", "matplotlib", partial(bars, values=v[:4]), "numbers inside bars"
        )
        yield natural(
            "heatmap", "matplotlib", partial(heat, values=v, mesh=n == 0),
            "numbers painted on coloured cells",
        )  # fmt: skip
        name = rng.choice(WORDS.names)
        yield DocPlan(
            "whole line", "matplotlib", None, "leak", name,
            "rectangle drawn above a line of text",
            source=partial(covered, name=name, color=["black", "white"][n]),
        )  # fmt: skip
    yield from office_naturals(rng)


def office_naturals(rng):
    from .docs import odf

    styles = "".join(
        f'<style:style style:name="{n}" style:family="table-cell"><style:table-cell-properties '
        f'fo:background-color="{c}" fo:border="0.5pt solid #888888" fo:padding="3pt"/></style:style>'
        for n, c in (("A", "#d0d8e8"), ("B", "#ffffff"), ("H", "#000000"))
    )
    styles += (
        '<style:style style:name="W" style:family="text"><style:text-properties '
        'fo:color="#ffffff" fo:font-weight="bold"/></style:style>'
    )
    rows = [["Region", "First", "Second", "Third"], *cells(rng, 9, 4)]
    body = '<table:table><table:table-column table:number-columns-repeated="4"/>'
    for y, row in enumerate(rows):
        style = "H" if y == 0 else "AB"[y % 2]
        body += "<table:table-row>"
        for c in row:
            text = f'<text:span text:style-name="W">{c}</text:span>' if y == 0 else c
            body += (
                f'<table:table-cell table:style-name="{style}" office:value-type="string">'
                f"<text:p>{text}</text:p></table:table-cell>"
            )
        body += "</table:table-row>"
    yield natural(
        "zebra rows", "LibreOffice Writer", odf("text", styles, body + "</table:table>"),
        "shaded cells and a black header row with white text",
    )  # fmt: skip
    styles = "".join(
        f'<style:style style:name="{n}" style:family="graphic"><style:graphic-properties '
        f'draw:fill="solid" draw:fill-color="{c}" draw:stroke="none"/></style:style>'
        for n, c in (("D", "#12233f"), ("E", "#f0f4ff"), ("G", "#c03010"))
    )
    styles += (
        '<style:style style:name="W" style:family="text"><style:text-properties '
        'fo:color="#ffffff" fo:font-size="20pt"/></style:style>'
    )

    def shape(style, x, y, w, h, text="", white=False):
        span = f'<text:span text:style-name="W">{text}</text:span>' if white else text
        return (
            f'<draw:rect draw:style-name="{style}" svg:x="{x}pt" svg:y="{y}pt" '
            f'svg:width="{w}pt" svg:height="{h}pt"><text:p>{span}</text:p></draw:rect>'
        )

    slide = (
        shape("E", 0, 0, 720, 405)
        + shape("D", 0, 0, 720, 70, "Annual review", True)
        + shape("G", 60, 120, 180, 60, "Order now", True)
        + shape("E", 300, 120, 200, 60, "Costs fell by four percent")
    )
    page = f'<draw:page draw:master-page-name="Standard">{slide}</draw:page>'
    yield natural(
        "slides", "LibreOffice Draw", odf("drawing", styles, page, (720, 405), 0),
        "labels inside filled shapes on a painted background",
    )  # fmt: skip


assert all(re.search(r"\{n\}", s) for t in TEXTS.values() for s in t[1])
