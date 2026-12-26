"""Builds the small PDFs in this folder with the programs people really use.

The PDFs are checked in, so the tests run without these programs. Every name in
them is invented. Run `python tests/fixtures/real/make.py` to build them again; it
needs soffice, google-chrome, pdflatex and lualatex.
"""

import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).parent

CHROME_STYLE = """<!doctype html><meta charset="utf-8"><style>
@page{size:420px 420px;margin:20px} body{font:16px serif} b{font-weight:normal}
p{margin:0 0 14px} .c{position:relative}
.c:after{content:"";position:absolute;left:-1px;right:-1px;top:0;bottom:0;background:#000}
.r:after{border-radius:5px} .w:after{background:#fff}
.m:after{background:#ff0;mix-blend-mode:multiply} .h:after{background:#ff08}
.t{display:inline-block;transform:rotate(12deg);margin:12px}
</style>"""

CHROME = {
    "chrome-part": '<p>Dear <b class="c">John Smith</b>, your file is ready.</p>',
    "chrome-styles": """
<p>Round <b class="c r">Mary Jones</b> here.</p>
<p>White <b class="c w">Peter Brown</b> here.</p>
<p>Same <b style="background:#000;color:#000">Clara Stone</b> here.</p>
<p>Tilted <b class="t c">Oliver Marsh</b> here.</p>""",
    "chrome-highlight": """
<p>Bright <b class="c m">Anna Green</b> here.</p>
<p>Glass <b class="c h">Henry Woods</b> here.</p>
<p>Under <b style="background:#ff0">Laura Banks</b> here.</p>
<p>On top <b style="background:#000;color:#fff">Simon Hale</b> here.</p>""",
    "chrome-scripts": """
<p>The <b class="c">office efficient</b> waffle</p>
<p lang="ar" dir="rtl">السيد <b class="c">محمد الأحمد</b> وصل اليوم</p>
<p lang="hi">श्री <b class="c">राहुल शर्मा</b> आज आए</p>
<p lang="ja">山田<b class="c">太郎</b>様は本日到着</p>
<p lang="zh">客户<b class="c">王小明</b>已经到达</p>
<p lang="ru">Господин <b class="c">Иван Петров</b> прибыл</p>
<p lang="he" dir="rtl">מר <b class="c">דוד כהן 42</b> הגיע</p>""",
}

CHROME["chrome-effects"] = """<style>i{position:absolute;inset:0}</style>
<div style="box-shadow:0 2px 8px #0003;border-radius:8px;padding:8px">Card with a shadow</div>
<p style="background:linear-gradient(90deg,#036,#9cf);color:#fff">Banner on a gradient</p>
<p>Fade <span style="position:relative">Ruth Fox<i
 style="background:linear-gradient(#000,#333)"></i></span> here.</p>
<div style="writing-mode:vertical-rl;height:120px">客様<span style="position:relative">山田太郎<i
 style="background:#000"></i></span>です</div>"""

# Hidden without any plain box, and a heading cut out of a gradient that hides nothing
CHROME["chrome-tricks"] = """<style>
.o{position:relative} .o svg,.o i{position:absolute;left:-2px;top:0;width:110%;height:100%}
</style>
<h2 style="background:linear-gradient(90deg,#036,#c30);-webkit-background-clip:text;
 color:transparent">Summer party</h2>
<p>Hatched <span class="o">Ruth Fox<svg><defs><pattern id="p" width="4" height="4"
 patternUnits="userSpaceOnUse"><path d="M0 1h4M0 3h4" stroke="#000" stroke-width="2.1"/>
 </pattern></defs><rect width="100%" height="100%" fill="url(#p)"/></svg></span> here.</p>
<p>Scribbled <span class="o">Henry Woods<svg viewBox="0 0 100 20"
 preserveAspectRatio="none"><path fill="none" stroke="#000" stroke-width="2" d="M0 1H100V2H0
 V4H100V6H0V8H100V10H0V12H100V14H0V16H100V18H0V20H100"/></svg></span> here.</p>
<p style="background:linear-gradient(#036,#036);color:#036">Clara Stone left</p>
<p>Paid <span class="o">5500<i style="background:#fff;width:70px"></i><i
 style="left:-3px;font-style:normal">55000</i></span></p>"""

SLIDES = r"""\documentclass{beamer}\usetheme{Warsaw}\usepackage{tikz}\begin{document}
\begin{frame}{Results of the year}\begin{itemize}\item<1-> First \item<2-> Second\end{itemize}
\begin{block}{A block with a soft shadow}Plain text\end{block}\end{frame}
\begin{frame}{Drawing}\begin{tikzpicture}\node[rotate=45] (a) at (0,0){Hidden diagonal};
\fill[rotate=45] (-1.6,-.3) rectangle (1.6,.3);\node[rotate=45] at (4,0){Open diagonal};
\end{tikzpicture}\end{frame}\end{document}"""

TEX = r"""\documentclass{article}\usepackage[T1]{fontenc}\usepackage{lmodern,xcolor}
\usepackage[paperwidth=12cm,paperheight=8cm,margin=1cm]{geometry}\pagestyle{empty}
\newcommand{\cover}[1]{\leavevmode\setbox0=\hbox{#1}\rlap{\copy0}%
\rlap{\rule[-\dp0]{\wd0}{\dimexpr\ht0+\dp0}}\hskip\wd0\relax}
\begin{document}\noindent
Dear \cover{Griffin Affleck}, your office file is fine.\par\medskip\noindent
The \fcolorbox{black}{yellow}{Nora Field} box is only a frame.\par\medskip\noindent
$x^2 + \frac{a}{b}$ and \underline{Tom Reed} are plain.
\end{document}"""

# LuaTeX moves the pen between words and writes no space
HINDI = r"""\documentclass{article}\usepackage{fontspec,xcolor}
\usepackage[paperwidth=12cm,paperheight=4cm,margin=1cm]{geometry}\pagestyle{empty}
\setmainfont{Noto Sans Devanagari}[Renderer=HarfBuzz,Script=Devanagari]
\newcommand{\cover}[1]{\leavevmode\setbox0=\hbox{#1}\rlap{\copy0}%
\rlap{\rule[-\dp0]{\wd0}{\dimexpr\ht0+\dp0}}\hskip\wd0\relax}
\begin{document}\noindent
श्री \cover{कविता शर्मा} आज आए।
\end{document}"""

ODF = """<?xml version="1.0" encoding="UTF-8"?>
<office:document xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
 xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
 xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"
 office:version="1.3" office:mimetype="application/vnd.oasis.opendocument.graphics">
<office:automatic-styles>
<style:page-layout style:name="L"><style:page-layout-properties fo:page-width="12cm"
 fo:page-height="9cm" fo:margin="0cm"/></style:page-layout>
<style:style style:name="Black" style:family="graphic"><style:graphic-properties
 draw:stroke="none" draw:fill="solid" draw:fill-color="#000000"/></style:style>
<style:style style:name="Pen" style:family="graphic"><style:graphic-properties
 draw:stroke="solid" svg:stroke-width="0.5cm" svg:stroke-color="#000000"/></style:style>
<style:style style:name="Glass" style:family="graphic"><style:graphic-properties
 draw:stroke="none" draw:fill="solid" draw:fill-color="#ffff00" draw:opacity="30%%"/></style:style>
<style:style style:name="Text" style:family="graphic"><style:graphic-properties
 draw:stroke="none" draw:fill="none" fo:padding="0cm" draw:auto-grow-width="true"/></style:style>
<style:style style:name="T" style:family="text"><style:text-properties
 style:font-name="Liberation Mono" fo:font-family="'Liberation Mono'" fo:font-size="12pt"/>
</style:style></office:automatic-styles>
<office:master-styles><style:master-page style:name="M" style:page-layout-name="L"/>
</office:master-styles><office:body><office:drawing>
<draw:page draw:master-page-name="M">%s</draw:page></office:drawing></office:body>
</office:document>"""

LETTER = 0.254  # cm, one 12 pt letter of this typewriter font
START = 1.25  # cm, a text frame at 1 cm has this much padding


def _line(y: float, text: str) -> str:
    return (
        f'<draw:frame draw:style-name="Text" svg:x="1cm" svg:y="{y}cm" svg:width="10cm" '
        f'svg:height="0.5cm"><draw:text-box><text:p><text:span text:style-name="T">{text}'
        f"</text:span></text:p></draw:text-box></draw:frame>"
    )


def _box(y: float, first: int, count: int, style: str = "Black") -> str:
    x, wide = START + first * LETTER, count * LETTER
    return (
        f'<draw:rect draw:style-name="{style}" svg:x="{x:.3f}cm" svg:y="{y}cm" '
        f'svg:width="{wide:.3f}cm" svg:height="0.5cm"/>'
    )


def _pen(y: float, first: int, count: int) -> str:
    x0, x1 = START + first * LETTER, START + (first + count) * LETTER
    return (
        f'<draw:line draw:style-name="Pen" svg:x1="{x0:.3f}cm" svg:y1="{y + 0.25}cm" '
        f'svg:x2="{x1:.3f}cm" svg:y2="{y + 0.25}cm"/>'
    )


LIBREOFFICE = {
    "libreoffice-part": _line(1, "Dear John Smith, your file is ready.")
    + _box(1, 5, 10),
    "libreoffice-styles": _line(1, "Pen over Mary Jones here")
    + _pen(1, 9, 10)
    + _line(3, "Two boxes Peter Brown here")
    + _box(3, 10, 6)
    + _box(3, 16, 5)
    + _line(5, "Glass over Anna Green here")
    + _box(5, 11, 10, "Glass"),
    "libreoffice-lines": "".join(
        _line(1 + i * 0.5, f"Line {i} {name} is here")
        for i, name in enumerate(["Mary Jones", "Carl Young", "Nina Drake"])
    )
    + "".join(_box(1 + i * 0.5, 7, 10) for i in range(3)),
}


def _run(*command: str, cwd: str) -> None:
    subprocess.run(command, cwd=cwd, check=True, capture_output=True, timeout=120)


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name, body in CHROME.items():
            (work / f"{name}.html").write_text(CHROME_STYLE + body, encoding="utf-8")
            _run(
                "google-chrome",
                "--headless",
                "--no-pdf-header-footer",
                f"--user-data-dir={tmp}/chrome",
                f"--print-to-pdf={HERE / name}.pdf",
                f"{name}.html",
                cwd=tmp,
            )
        for name, source in {"pdftex-part": TEX, "pdftex-slides": SLIDES}.items():
            (work / f"{name}.tex").write_text(source, encoding="utf-8")
            for _ in range(2):
                _run("pdflatex", "-interaction=batchmode", f"{name}.tex", cwd=tmp)
            (HERE / f"{name}.pdf").write_bytes((work / f"{name}.pdf").read_bytes())
        (work / "luatex-hindi.tex").write_text(HINDI, encoding="utf-8")
        _run("lualatex", "-interaction=batchmode", "luatex-hindi.tex", cwd=tmp)
        made = (work / "luatex-hindi.pdf").read_bytes()
        (HERE / "luatex-hindi.pdf").write_bytes(made)
        for name, body in LIBREOFFICE.items():
            (work / f"{name}.fodg").write_text(ODF % body, encoding="utf-8")
            _run(
                "soffice",
                f"-env:UserInstallation=file://{tmp}/office",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(HERE),
                f"{name}.fodg",
                cwd=tmp,
            )


if __name__ == "__main__":
    main()
