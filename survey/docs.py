"""Documents written once and typeset by several programs.

A document is a list of paragraphs. Parts that matter are marked with a number.
To learn where a part lands, the document is first typeset with that part in
colour and the coloured ink is measured on the rendered page. The final document
has no trace of this, so a box over a name covers part of an ordinary line, and
no text extraction is involved in deciding what the box hides.
"""

import html
import io
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

PROBE = {0: "#ff0000", 1: "#0000ff", 2: "#00c800"}
A4 = (595.276, 841.89)
MARGIN = 50


@dataclass
class Doc:
    paragraphs: list
    """Each is a list of plain strings and (string, number) pairs."""
    font: str
    size: float
    lang: str = "en"

    @property
    def rtl(self):
        return self.lang == "ar"


@dataclass
class DocPlan:
    style: str
    producer: str
    doc: Doc | None
    verdict: str
    text: str | None
    why: str
    inline: dict = field(default_factory=dict)
    """How the program itself styles a numbered part."""
    mark: str | None = None
    """Kind of mark placed over every numbered part, see `marks` in build.py, or a
    function that returns drawing operations."""
    tool: str = "native"
    """native: the same program draws the mark. Otherwise the library that stamps it on."""
    source: object = None
    """A complete source file, for documents that need tables or charts. For
    matplotlib, a function that draws on a figure."""
    accept: tuple = ()
    script: str = "latin"
    code: str | None = None
    rewrite: str | None = None
    after: object = None
    """Work on the marked file, given the file and the measured boxes."""


def _runs(doc, probe, style):
    for paragraph in doc.paragraphs:
        yield [
            (run, None)
            if isinstance(run, str)
            else (run[0], "probe" if probe else style.get(run[1]))
            for run in paragraph
        ]


# Sources -------------------------------------------------------------------


def _color(n):
    return PROBE[n]


def html_source(doc, probe, inline, boxes):
    css = {
        "cover": "position:relative;display:inline-block",
        "same": "background:#000;color:#000",
        "yellow": "background:#ffef5e",
        "dark": "background:#000;color:#fff",
        "strike": "text-decoration:line-through",
        "under": "text-decoration:underline",
    }
    out = [
        (
            f'<!doctype html><html lang="{doc.lang}" dir="{"rtl" if doc.rtl else "ltr"}">'
            '<meta charset="utf-8"><title>Survey</title><style>'
            "@page{size:595.276pt 841.89pt;margin:0}"
            "*{-webkit-print-color-adjust:exact;print-color-adjust:exact}"
            f"body{{margin:0;padding:{MARGIN}pt;font:{doc.size}pt/1.5 '{doc.font}'}}"
            "p{margin:0 0 6pt}"
            ".c::after{content:'';position:absolute;inset:-1pt;background:#000}"
            ".b{position:absolute}</style><body>"
        )
    ]
    for paragraph in doc.paragraphs:
        out.append("<p>")
        for run in paragraph:
            if isinstance(run, str):
                out.append(html.escape(run))
                continue
            s, n = html.escape(run[0]), run[1]
            if probe:
                out.append(f'<span style="color:{_color(n)}">{s}</span>')
            elif n in inline:
                extra = ' class="c"' if inline[n] == "cover" else ""
                out.append(f'<span{extra} style="{css[inline[n]]}">{s}</span>')
            else:
                out.append(s)
        out.append("</p>")
    for (x0, y0, x1, y1), fill in boxes:
        out.append(
            f'<div class="b" style="left:{x0:.2f}pt;top:{y0:.2f}pt;width:{x1 - x0:.2f}pt;'
            f'height:{y1 - y0:.2f}pt;background:{fill}"></div>'
        )
    return "".join(out)


def tex_source(doc, probe, inline, boxes, engine):
    esc = lambda s: re.sub(r"([&%$#_{}])", r"\\\1", s)
    if engine == "pdflatex":
        enc = "T2A" if doc.lang == "ru" else "T1"
        fonts = rf"\usepackage[utf8]{{inputenc}}\usepackage[{enc}]{{fontenc}}"
        fonts += {"lmr": r"\usepackage{lmodern}", "cmr": ""}.get(
            doc.font, rf"\renewcommand{{\rmdefault}}{{{doc.font}}}"
        )
    else:
        script = {"hi": "Devanagari"}.get(doc.lang)
        options = [f"Script={script}"] if script else []
        if engine == "lualatex" and script:
            options.append("Renderer=HarfBuzz")
        fonts = (
            rf"\usepackage{{fontspec}}\setmainfont{{{doc.font}}}[{','.join(options)}]"
        )
    out = [
        r"\documentclass{article}",
        rf"\usepackage[paperwidth=595.276bp,paperheight=841.89bp,margin={MARGIN}bp]{{geometry}}",
        r"\usepackage{xcolor}\usepackage[absolute,overlay]{textpos}",
        fonts,
        r"\setlength{\TPHorizModule}{1bp}\setlength{\TPVertModule}{1bp}",
        r"\textblockorigin{0bp}{0bp}\pagestyle{empty}\hyphenpenalty=10000",
        r"\setlength{\parindent}{0pt}\setlength{\parskip}{6bp}\raggedright",
        (
            r"\newcommand\cover[1]{\setbox0=\hbox{#1}\rlap{\copy0}"
            r"\rule[-\dimexpr\dp0+1pt]{\wd0}{\dimexpr\ht0+\dp0+2pt}}"
        ),
        r"\newcommand\barred[2]{\setbox0=\hbox{#2}\rlap{\rule[#1]{\wd0}{0.5pt}}\box0}",
        rf"\begin{{document}}\fontsize{{{doc.size}bp}}{{{doc.size * 1.4:.1f}bp}}\selectfont",
    ]
    look = {
        "cover": r"\leavevmode\cover{%s}",
        "same": r"\colorbox{black}{\textcolor{black}{%s}}",
        "yellow": r"\colorbox{yellow}{%s}",
        "dark": r"\colorbox{black}{\textcolor{white}{%s}}",
        "strike": r"\leavevmode\barred{0.6ex}{%s}",
        "under": r"\leavevmode\barred{-2pt}{%s}",
    }
    for paragraph in doc.paragraphs:
        line = []
        for run in paragraph:
            if isinstance(run, str):
                line.append(esc(run))
            elif probe:
                line.append(
                    rf"\textcolor[HTML]{{{_color(run[1])[1:]}}}{{{esc(run[0])}}}"
                )
            elif run[1] in inline:
                line.append(look[inline[run[1]]] % esc(run[0]))
            else:
                line.append(esc(run[0]))
        body = "".join(line)
        out.append(body + "\n")
    for (x0, y0, x1, y1), fill in boxes:
        out.append(
            rf"\begin{{textblock}}{{{x1 - x0:.2f}}}({x0:.2f},{y0:.2f})\noindent"
            rf"\textcolor[HTML]{{{fill[1:]}}}{{\rule{{{x1 - x0:.2f}bp}}{{{y1 - y0:.2f}bp}}}}"
            r"\end{textblock}"
        )
    out.append(r"\end{document}")
    return "\n".join(out)


def typst_source(doc, probe, inline, boxes):
    esc = lambda s: re.sub(r"([\\#\[\]*_$@<>`/~=+-])", r"\\\1", s)
    marks = "".join(
        f"#place(top+left,dx:{x0:.2f}pt,dy:{y0:.2f}pt,rect(width:{x1 - x0:.2f}pt,"
        f'height:{y1 - y0:.2f}pt,fill:rgb("{fill}")))'
        for (x0, y0, x1, y1), fill in boxes
    )
    out = [
        (
            f"#set page(width:595.276pt,height:841.89pt,margin:{MARGIN}pt,foreground:[{marks}])\n"
            f'#set text(font:"{doc.font}",size:{doc.size}pt,lang:"{doc.lang}",hyphenate:false)\n'
            "#let cover(b)=context{let m=measure(b);box({b;place(top+left,dx:-1pt,dy:-1pt,"
            "rect(width:m.width+2pt,height:m.height+4pt,fill:black))})}\n"
        )
    ]
    look = {
        "cover": "#cover[%s]",
        "same": "#highlight(fill:black)[#text(fill:black)[%s]]",
        "yellow": "#highlight[%s]",
        "dark": "#highlight(fill:black)[#text(fill:white)[%s]]",
        "strike": "#strike[%s]",
        "under": "#underline[%s]",
    }
    for paragraph in doc.paragraphs:
        for run in paragraph:
            if isinstance(run, str):
                out.append(esc(run))
            elif probe:
                out.append(f'#text(fill:rgb("{_color(run[1])}"))[{esc(run[0])}]')
            elif run[1] in inline:
                out.append(look[inline[run[1]]] % esc(run[0]))
            else:
                out.append(esc(run[0]))
        out.append("\n\n")
    return "".join(out)


_NS = " ".join(
    f'xmlns:{k}="{v}"'
    for k, v in {
        "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
        "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
        "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
        "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
        "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
        "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
        "svg": "urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0",
        "presentation": "urn:oasis:names:tc:opendocument:xmlns:presentation:1.0",
    }.items()
)


def odf(kind, styles, body, page=A4, margin=MARGIN):
    """A flat OpenDocument file of one kind: text or drawing."""
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><office:document {_NS} office:version="1.3" '
        f'office:mimetype="application/vnd.oasis.opendocument.{"text" if kind == "text" else "graphics"}">'
        "<office:automatic-styles>"
        f'<style:page-layout style:name="L"><style:page-layout-properties '
        f'fo:page-width="{page[0]}pt" fo:page-height="{page[1]}pt" fo:margin="{margin}pt"/>'
        f"</style:page-layout>{styles}</office:automatic-styles>"
        '<office:master-styles><style:master-page style:name="Standard" '
        'style:page-layout-name="L"/></office:master-styles>'
        f"<office:body><office:{kind}>{body}</office:{kind}></office:body></office:document>"
    )


def _odf_parts(doc, probe, inline, boxes):
    font = "".join(
        f' {a}="{doc.font}"'
        for a in (
            "fo:font-family",
            "style:font-family-asian",
            "style:font-family-complex",
        )
    ) + "".join(
        f' {a}="{doc.size}pt"'
        for a in ("fo:font-size", "style:font-size-asian", "style:font-size-complex")
    )
    side = ' style:writing-mode="rl-tb" fo:text-align="start"' if doc.rtl else ""
    styles = (
        '<style:style style:name="P" style:family="paragraph"><style:paragraph-properties '
        f'fo:margin-bottom="6pt"{side}/><style:text-properties{font}/></style:style>'
    )
    look = {
        "same": 'fo:color="#000000" fo:background-color="#000000"',
        "yellow": 'fo:background-color="#ffff00"',
        "dark": 'fo:color="#ffffff" fo:background-color="#000000"',
        "strike": 'style:text-line-through-style="solid" style:text-line-through-type="single"',
        "under": 'style:text-underline-style="solid" style:text-underline-width="auto"',
    }
    look |= {f"probe{n}": f'fo:color="{c}"' for n, c in PROBE.items()}
    for name, props in look.items():
        styles += (
            f'<style:style style:name="{name}" style:family="text">'
            f"<style:text-properties {props}/></style:style>"
        )
    body = ""
    for paragraph in doc.paragraphs:
        body += '<text:p text:style-name="P">'
        for run in paragraph:
            if isinstance(run, str):
                body += html.escape(run)
            else:
                name = f"probe{run[1]}" if probe else inline.get(run[1])
                s = html.escape(run[0])
                body += (
                    f'<text:span text:style-name="{name}">{s}</text:span>'
                    if name
                    else s
                )
        body += "</text:p>"
    shapes = ""
    for n, ((x0, y0, x1, y1), fill) in enumerate(boxes):
        styles += (
            f'<style:style style:name="B{n}" style:family="graphic"><style:graphic-properties '
            f'draw:fill="solid" draw:fill-color="{fill}" draw:stroke="none" '
            'style:run-through="foreground" style:wrap="run-through" '
            'style:vertical-pos="from-top" style:vertical-rel="page" '
            'style:horizontal-pos="from-left" style:horizontal-rel="page"/></style:style>'
        )
        shapes += (
            f'<draw:rect ANCHOR draw:z-index="{n + 5}" draw:style-name="B{n}" svg:x="{x0:.2f}pt" '
            f'svg:y="{y0:.2f}pt" svg:width="{x1 - x0:.2f}pt" svg:height="{y1 - y0:.2f}pt"/>'
        )
    return styles, body, shapes


def writer_source(doc, probe, inline, boxes):
    styles, body, shapes = _odf_parts(doc, probe, inline, boxes)
    anchor = 'text:anchor-type="page" text:anchor-page-number="1"'
    return odf("text", styles, shapes.replace("ANCHOR", anchor) + body)


def draw_source(doc, probe, inline, boxes):
    styles, body, shapes = _odf_parts(doc, probe, inline, boxes)
    styles += (
        '<style:style style:name="F" style:family="graphic"><style:graphic-properties '
        'draw:fill="none" draw:stroke="none" fo:padding="0pt" draw:auto-grow-height="true" '
        'draw:textarea-vertical-align="top"/></style:style>'
    )
    frame = (
        f'<draw:frame draw:style-name="F" svg:x="{MARGIN}pt" svg:y="{MARGIN}pt" svg:width="495pt" '
        f'svg:height="300pt"><draw:text-box>{body}</draw:text-box></draw:frame>'
    )
    page = f'<draw:page draw:master-page-name="Standard">{frame}{shapes.replace("ANCHOR", "")}</draw:page>'
    return odf("drawing", styles, page)


# Programs ------------------------------------------------------------------

_ENV = {**os.environ, "SOURCE_DATE_EPOCH": "0", "FORCE_SOURCE_DATE": "1"}


def _each(tmp, sources, suffix, command, workers=3, **kw):
    """Run one command per source file, a few at a time."""

    def one(item):
        n, source = item
        folder = Path(tmp) / f"{n}"
        folder.mkdir()
        src, dst = folder / f"a{suffix}", folder / "a.pdf"
        src.write_text(source, encoding="utf-8")
        run = subprocess.run(
            command(src, dst),
            cwd=folder,
            env=_ENV,
            capture_output=True,
            timeout=600,
            check=False,
            **kw,
        )
        if not dst.exists():
            raise RuntimeError(
                f"{command(src, dst)[0]}: {(run.stdout + run.stderr)[-1500:].decode(errors='replace')}"
            )
        return dst.read_bytes()

    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(one, enumerate(sources)))


def chrome(tmp, sources):
    return _each(
        tmp,
        sources,
        ".html",
        lambda src, dst: [
            "google-chrome",
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            f"--user-data-dir={src.parent}/profile",
            "--no-pdf-header-footer",
            f"--print-to-pdf={dst}",
            src.as_uri(),
        ],
    )


def weasyprint(tmp, sources):
    import weasyprint as wp

    return [wp.HTML(string=s).write_pdf() for s in sources]


def tex(engine):
    def run(tmp, sources):
        if engine == "tectonic":
            command = lambda src, dst: ["tectonic", "-X", "compile", src]
        elif engine == "dvips":
            steps = "latex -interaction=nonstopmode a.tex; dvips -q a.dvi && ps2pdf a.ps a.pdf"
            command = lambda src, dst: ["sh", "-c", steps]
        else:
            command = lambda src, dst: [engine, "-interaction=nonstopmode", src]
        return _each(tmp, sources, ".tex", command)

    return run


def typst(tmp, sources):
    import typst as program

    compiler = program.Compiler(root=str(tmp))  # reads the installed fonts once
    out = []
    for n, source in enumerate(sources):
        path = Path(tmp) / f"{n}.typ"
        path.write_text(source, encoding="utf-8")
        out.append(compiler.compile(input=str(path)))
    return out


def office(suffix):
    def run(tmp, sources):
        tmp = Path(tmp)
        for n, source in enumerate(sources):
            (tmp / f"{n}{suffix}").write_text(source, encoding="utf-8")
        files = [tmp / f"{n}{suffix}" for n in range(len(sources))]
        subprocess.run(
            ["soffice", f"-env:UserInstallation=file://{tmp}/profile", "--headless",
             "--convert-to", "pdf", "--outdir", tmp / "out", *files],
            check=True, capture_output=True, timeout=600,
        )  # fmt: skip
        shutil.rmtree(tmp / "profile", ignore_errors=True)
        return [(tmp / "out" / f"{n}.pdf").read_bytes() for n in range(len(sources))]

    return run


def matplotlib(tmp, sources):
    """Sources are functions that draw on a figure."""
    import matplotlib as mpl

    mpl.use("pdf")
    import matplotlib.pyplot as plt

    out = []
    for source in sources:
        fig = plt.figure(figsize=(7, 5))
        source(fig)
        buffer = io.BytesIO()
        fig.savefig(buffer, format="pdf", metadata={"CreationDate": None})
        plt.close(fig)
        out.append(buffer.getvalue())
    return out


PRODUCERS = {
    "Chrome": (html_source, chrome),
    "WeasyPrint": (html_source, weasyprint),
    "pdfTeX": (lambda *a: tex_source(*a, "pdflatex"), tex("pdflatex")),
    "XeTeX": (lambda *a: tex_source(*a, "xelatex"), tex("xelatex")),
    "LuaTeX": (lambda *a: tex_source(*a, "lualatex"), tex("lualatex")),
    "tectonic": (lambda *a: tex_source(*a, "tectonic"), tex("tectonic")),
    "Typst": (typst_source, typst),
    "LibreOffice Writer": (writer_source, office(".fodt")),
    "LibreOffice Draw": (draw_source, office(".fodg")),
    "dvips": (lambda *a: tex_source(*a, "pdflatex"), tex("dvips")),
    "matplotlib": (None, matplotlib),
}


# Measuring -----------------------------------------------------------------


def measure(data, count, size):
    """Boxes around the ink of each numbered part, one per line it occupies."""
    dpi = 216
    picture = subprocess.run(
        ["pdftoppm", "-r", str(dpi), "-f", "1", "-l", "1", "-"],
        input=data, capture_output=True, check=True,
    ).stdout  # fmt: skip
    pixels = np.asarray(Image.open(io.BytesIO(picture)).convert("RGB")).astype(int)
    found = {}
    for n in range(count):
        main = [0, 2, 1][n]
        others = np.delete(pixels, main, axis=2).max(axis=2)
        mask = pixels[:, :, main] - others > 50
        rows = np.flatnonzero(mask.any(axis=1))
        if not len(rows):
            raise RuntimeError(f"part {n} is not on the page")
        found[n] = []
        for band in np.split(
            rows, np.flatnonzero(np.diff(rows) > size * 0.3 * dpi / 72) + 1
        ):
            top, bottom = band[0], band[-1] + 1
            columns = np.flatnonzero(mask[top:bottom].any(axis=0))
            box = (columns[0], top, columns[-1] + 1, bottom)
            found[n].append(tuple(float(v) * 72 / dpi for v in box))
    return found
