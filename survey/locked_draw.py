"""Pages of the locked set, described once and made by many programs.

If you work on the detection engine, do not read this module.

Every page can be made in several states, which is how the answers are checked:
with or without the text that should be hidden, with or without all other text, and
with or without covers. Absent text keeps its room, so nothing else moves.
"""

import base64
import ctypes
import html
import io
import json
import math
import random
import re
import subprocess
import zlib
from ctypes.util import find_library
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

import cairo
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import CACHE
from .locked_words import RTL

BLACK, WHITE = (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
A4 = (595.0, 842.0)
_T = "/usr/share/fonts/truetype"
FILES = {
    "Liberation Sans": f"{_T}/liberation/LiberationSans-Regular.ttf",
    "Liberation Serif": f"{_T}/liberation/LiberationSerif-Regular.ttf",
    "DejaVu Sans": f"{_T}/dejavu/DejaVuSans.ttf",
    "Carlito": f"{_T}/crosextra/Carlito-Regular.ttf",
    "Caladea": f"{_T}/crosextra/Caladea-Regular.ttf",
    "Lato": f"{_T}/lato/Lato-Regular.ttf",
    "Gentium Plus": f"{_T}/gentiumplus/GentiumPlus-Regular.ttf",
    "Droid Sans Fallback": f"{_T}/droid/DroidSansFallbackFull.ttf",
}


@dataclass(frozen=True)
class Show:
    hidden: bool = True
    rest: bool = True
    full: bool = True
    """False leaves out covers, backgrounds and colours."""


@dataclass
class Run:
    s: str
    hide: bool = False
    color: tuple | None = None
    bg: tuple | None = None
    bold: bool = False


@dataclass
class Par:
    runs: list
    size: float = 1.0
    color: tuple = BLACK
    center: bool = False
    after: float = 0.6
    shadow: bool = False


@dataclass
class Cell:
    runs: list
    bg: tuple | None = None
    color: tuple = BLACK


@dataclass
class Table:
    rows: list
    widths: list
    lines: bool = True


@dataclass
class Put:
    """Text at a place, `y` is its base line."""

    x: float
    y: float
    s: str
    size: float
    color: tuple = BLACK
    hide: bool = False
    angle: float = 0
    alpha: float = 1
    invisible: bool = False
    kind: str = "put"


@dataclass
class Box:
    box: tuple
    fill: tuple | None = BLACK
    alpha: float = 1
    stroke: tuple | None = None
    width: float = 1
    radius: float = 0
    angle: float = 0
    blend: str | None = None
    kind: str = "box"


@dataclass
class Path_:
    points: list
    width: float
    color: tuple = BLACK
    alpha: float = 1
    kind: str = "path"


@dataclass
class Grad:
    box: tuple
    top: tuple
    bottom: tuple
    kind: str = "grad"


@dataclass
class Pic:
    box: tuple
    look: str
    words: bool = False
    """The picture shows the readable text, so it goes when that text goes."""
    kind: str = "pic"


@dataclass
class Field:
    box: tuple
    value: str
    size: float
    color: tuple = BLACK
    back: tuple = WHITE
    hide: bool = False
    kind: str = "field"


@dataclass
class Page:
    flow: list = field(default_factory=list)
    under: list = field(default_factory=list)
    over: list = field(default_factory=list)


@dataclass
class Doc:
    lang: str
    font: str
    size: float
    pages: list
    paper: tuple = A4
    margin: float = 56

    @property
    def rtl(self):
        return self.lang in RTL


def ink(item, show, color=BLACK):
    """Colour of a piece of text in this state. None when it is left out."""
    if not (show.hidden if item.hide else show.rest):
        return None
    return (item.color or color) if show.full else BLACK


def shapes(ops, show):
    """What is not text, in this state."""
    return [
        o for o in ops
        if o.kind in ("put", "line", "field") or (show.full and (show.rest or not getattr(o, "words", False)))
    ]  # fmt: skip


def corners(box, angle):
    x0, y0, x1, y1 = box
    cx, cy, a = (x0 + x1) / 2, (y0 + y1) / 2, math.radians(angle)
    return [
        (cx + (x - cx) * math.cos(a) - (y - cy) * math.sin(a),
         cy + (x - cx) * math.sin(a) + (y - cy) * math.cos(a))
        for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    ]  # fmt: skip


def hexed(c):
    return "#" + "".join(f"{round(v * 255):02x}" for v in c)


# Pictures ------------------------------------------------------------------


@lru_cache(64)
def picture(look):
    """PNG bytes. The name says what it shows and gives the same picture each time."""
    kind, _, rest = look.partition(":")
    rng = random.Random(look)
    if kind == "flat":
        im = Image.new("RGB", (24, 12), rest)
    elif kind == "photo":  # hills under a sky, with grain
        im = Image.new("RGB", (220, 110))
        draw = ImageDraw.Draw(im)
        sky = [rng.randrange(90, 220) for _ in range(3)]
        for y in range(110):
            draw.line([(0, y), (220, y)], tuple(int(v * (0.6 + y / 275)) for v in sky))
        for n in range(4):
            high = 45 + 16 * n
            points = [(x, high + rng.randrange(-9, 9)) for x in range(0, 240, 20)]
            shade = tuple(rng.randrange(20, 140) for _ in range(3))
            draw.polygon([*points, (240, 110), (0, 110)], fill=shade)
        noise = Image.effect_noise((220, 110), 22).convert("RGB")
        im = Image.blend(im, noise, 0.12).filter(ImageFilter.SMOOTH)
        im = im.quantize(64)
    elif kind == "logo":
        im = Image.new("RGB", (160, 60), (24, 74, 122))
        draw = ImageDraw.Draw(im)
        draw.ellipse((12, 12, 48, 48), fill=(240, 180, 40))
        draw.rectangle((60, 24, 146, 36), fill=(255, 255, 255))
    elif kind == "paper":  # nearly even, like cardboard or a night sky
        base = [int(v) for v in rest.split(",")]
        im = Image.new("RGB", (200, 120))
        im.putdata([tuple(v + d for v in base) for d in (rng.randrange(-2, 3) for _ in range(24000))])  # fmt: skip
        im = im.quantize(16)
    elif kind == "scan":
        im = _scan(json.loads(rest), rng)
    else:
        raise ValueError(look)
    out = io.BytesIO()
    im.save(out, "PNG", optimize=True)
    return out.getvalue()


def _scan(page, rng):
    """A page as a scanner sees it: grey paper, a little blur, some dust."""
    zoom = 1.9
    im = Image.new("L", (int(595 * zoom), int(842 * zoom)), 246)
    draw = ImageDraw.Draw(im)
    for x, y, s, size, font in page["text"]:
        face = ImageFont.truetype(font, size * zoom)
        draw.text((x * zoom, y * zoom), s, fill=30, font=face, anchor="ls")
    for box in page["bars"]:
        draw.rectangle([v * zoom for v in box], fill=12)
    for x, y, s, size, font in page.get("white", []):
        face = ImageFont.truetype(font, size * zoom)
        draw.text((x * zoom, y * zoom), s, fill=240, font=face, anchor="ls")
    im = im.filter(ImageFilter.GaussianBlur(0.6))
    draw = ImageDraw.Draw(im)
    for _ in range(60):
        x, y = rng.randrange(im.width), rng.randrange(im.height)
        draw.point((x, y), fill=rng.randrange(120, 200))
    return im.quantize(16)


# Measuring and laying out by hand -------------------------------------------


@lru_cache
def _metrics(font):
    tt = TTFont(FILES[font])
    return tt.getBestCmap(), tt["hmtx"], tt["head"].unitsPerEm


def table_width(font, size, s):
    cmap, hmtx, em = _metrics(font)
    return sum(hmtx[cmap[ord(c)]][0] for c in s) * size / em


def fitted(font, s):
    """Wide forms for signs a font lacks. The Chinese font has no narrow digits."""
    if font not in FILES or drawable(font, s):
        return s
    known = _metrics(font)[0]
    wide = lambda c: chr(ord(c) + 0xFEE0) if ord(c) not in known and "!" <= c <= "~" else c  # fmt: skip
    return "".join(map(wide, s))


def drawable(font, s):
    return all(ord(c) in _metrics(font)[0] for c in s)


class _Pango:
    """The few Pango calls needed, without the bridge packages that this lacks."""

    SCALE = 1024

    def __init__(self):
        self.text = ctypes.CDLL(find_library("pango-1.0"))
        self.cairo = ctypes.CDLL(find_library("pangocairo-1.0"))
        self.objects = ctypes.CDLL(find_library("gobject-2.0"))
        for lib, name in (
            (self.text, "pango_layout_get_context"),
            (self.text, "pango_font_description_from_string"),
            (self.cairo, "pango_cairo_create_layout"),
        ):
            getattr(lib, name).restype = ctypes.c_void_p
        self.text.pango_font_description_set_absolute_size.argtypes = [
            ctypes.c_void_p,
            ctypes.c_double,
        ]


_pango = _Pango()


def _inside(thing):
    """The C object that a pycairo object holds right after its Python head."""
    return ctypes.c_void_p.from_address(id(thing) + object.__basicsize__)


class Written:
    """One shaped line of text on a cairo context."""

    def __init__(self, c, font, size, rtl, markup):
        self.c, call = c, _pango.text
        self.it = ctypes.c_void_p(_pango.cairo.pango_cairo_create_layout(_inside(c)))
        options = cairo.FontOptions()
        options.set_hint_metrics(cairo.HINT_METRICS_OFF)
        options.set_hint_style(cairo.HINT_STYLE_NONE)
        context = ctypes.c_void_p(call.pango_layout_get_context(self.it))
        _pango.cairo.pango_cairo_context_set_font_options(context, _inside(options))
        call.pango_context_set_base_dir(context, int(rtl))
        face = ctypes.c_void_p(call.pango_font_description_from_string(font.encode()))
        call.pango_font_description_set_absolute_size(face, size * _pango.SCALE)
        call.pango_layout_set_font_description(self.it, face)
        call.pango_font_description_free(face)
        call.pango_layout_set_auto_dir(self.it, 0)
        call.pango_layout_set_markup(self.it, markup.encode(), -1)

    def __del__(self):
        _pango.objects.g_object_unref(self.it)

    @property
    def wide(self):
        w, h = ctypes.c_int(), ctypes.c_int()
        _pango.text.pango_layout_get_size(self.it, ctypes.byref(w), ctypes.byref(h))
        return w.value / _pango.SCALE

    @property
    def ascent(self):
        return _pango.text.pango_layout_get_baseline(self.it) / _pango.SCALE

    def show(self):
        _pango.cairo.pango_cairo_show_layout(_inside(self.c), self.it)


_board = cairo.Context(cairo.PDFSurface(None, 10, 10))


def _layout(c, runs, font, size, rtl, show, color):
    out = ""
    for r in runs:
        shade = ink(r, show, color)
        look = f'foreground="{hexed(shade)}"' if shade else 'fgalpha="1"'
        if r.bold:
            look += ' weight="bold"'
        if r.bg and show.full:
            look += f' background="{hexed(r.bg)}"'
        out += f"<span {look}>{html.escape(r.s)}</span>"
    return Written(c, font, size, rtl, out)


def pango_width(font, size, s, rtl=False):
    return _layout(_board, [Run(s)], font, size, rtl, Show(), BLACK).wide


@dataclass
class Line:
    x: float
    y: float
    runs: list
    size: float
    color: tuple = BLACK
    angle: float = 0
    alpha: float = 1
    invisible: bool = False
    wide: float = 0
    kind: str = "line"


def lay(doc, page, measure):
    """The page as shapes and single lines at places."""
    ops, y = list(page.under), doc.margin + doc.size
    left, right = doc.margin, doc.paper[0] - doc.margin

    def line(runs, size, x0, x1, at, color, center=False):
        text = "".join(r.s for r in runs)
        wide = measure(doc.font, size, text)
        if wide > x1 - x0:
            size, wide = size * (x1 - x0) / wide, x1 - x0
        x = x1 - wide if doc.rtl else x0
        if center:
            x = (x0 + x1 - wide) / 2
        return Line(round(x, 2), round(at, 2), runs, round(size, 2), color, wide=wide)

    for block in page.flow:
        if isinstance(block, Par):
            size = doc.size * block.size
            y += size * 0.35
            made = line(block.runs, size, left, right, y, block.color, block.center)
            if block.shadow:
                pale = [replace(r, color=(0.72, 0.72, 0.72)) for r in block.runs]
                ops.append(replace(made, x=made.x + 0.9, y=made.y + 0.9, runs=pale))
            ops.append(made)
            y += size * 1.05 + block.after * doc.size
            continue
        high = 1.9 * doc.size
        for row in block.rows:
            x = right if doc.rtl else left
            for cell, wide in zip(row, block.widths, strict=True):
                x0 = x - wide if doc.rtl else x
                x = x0 if doc.rtl else x0 + wide
                box = (x0, y - doc.size, x0 + wide, y - doc.size + high)
                if cell.bg:
                    ops.append(Box(box, cell.bg))
                if block.lines:
                    ops.append(Box(box, None, stroke=(0.3, 0.3, 0.3), width=0.6))
                at = y + 0.32 * doc.size
                ops.append(line(cell.runs, doc.size, x0 + 4, x0 + wide - 4, at, cell.color))  # fmt: skip
            y += high
        y += doc.size
    ops += page.over
    return [
        Line(o.x, o.y, [Run(o.s, o.hide)], o.size, o.color, o.angle, o.alpha,
             o.invisible, measure(doc.font, o.size, o.s))
        if o.kind == "put" else o
        for o in ops
    ]  # fmt: skip


def pieces(line, show, measure):
    """Neighbouring runs that look the same become one text operation, as in real files."""
    out, x = [], line.x
    for r in line.runs:
        shade = ink(r, show, line.color)
        if out and out[-1][2] == shade and out[-1][3] == (r.bg if show.full else None):
            out[-1][1] += r.s
        else:
            out.append([x, r.s, shade, r.bg if show.full else None])
        x += measure(r.s, line.size)
    return out


def boxes_behind(line, show, measure):
    for x, s, _, bg in pieces(line, show, measure):
        if bg:
            wide = measure(s, line.size)
            yield Box((x - 0.5, line.y - 0.95 * line.size, x + wide + 0.5, line.y + 0.28 * line.size), bg)  # fmt: skip


# Libraries -----------------------------------------------------------------


def with_cairo(doc, show):
    out = io.BytesIO()
    surface = cairo.PDFSurface(out, *doc.paper)
    c = cairo.Context(surface)
    measure = lambda f, z, s: pango_width(f, z, s, doc.rtl)
    for page in doc.pages:
        for o in shapes(lay(doc, page, measure), show):
            c.save()
            c.new_path()
            if o.kind == "line":
                line = _layout(c, o.runs, doc.font, o.size, doc.rtl, show, o.color)
                c.translate(o.x, o.y)
                c.rotate(math.radians(o.angle))
                c.move_to(0, -line.ascent)
                if o.alpha < 1:
                    c.push_group()
                line.show()
                if o.alpha < 1:
                    c.pop_group_to_source()
                    c.paint_with_alpha(o.alpha)
            elif o.kind == "box":
                if o.radius:
                    x0, y0, x1, y1 = o.box
                    r, q = o.radius, math.pi / 2
                    for x, y, a in ((x1 - r, y0 + r, -q), (x1 - r, y1 - r, 0),
                                    (x0 + r, y1 - r, q), (x0 + r, y0 + r, 2 * q)):  # fmt: skip
                        c.arc(x, y, r, a, a + q)
                else:
                    for point in corners(o.box, o.angle):
                        c.line_to(*point)
                c.close_path()
                if o.blend:
                    c.set_operator(cairo.OPERATOR_MULTIPLY)
                if o.fill:
                    c.set_source_rgba(*o.fill, o.alpha)
                    c.fill_preserve()
                if o.stroke:
                    c.set_source_rgba(*o.stroke, o.alpha)
                    c.set_line_width(o.width)
                    c.stroke()
            elif o.kind == "path":
                for point in o.points:
                    c.line_to(*point)
                c.set_source_rgba(*o.color, o.alpha)
                c.set_line_width(o.width)
                c.set_line_cap(cairo.LINE_CAP_ROUND)
                c.set_line_join(cairo.LINE_JOIN_ROUND)
                c.stroke()
            elif o.kind == "grad":
                x0, y0, x1, y1 = o.box
                fade = cairo.LinearGradient(0, y0, 0, y1)
                fade.add_color_stop_rgb(0, *o.top)
                fade.add_color_stop_rgb(1, *o.bottom)
                c.rectangle(x0, y0, x1 - x0, y1 - y0)
                c.set_source(fade)
                c.fill()
            elif o.kind == "pic":
                x0, y0, x1, y1 = o.box
                im = cairo.ImageSurface.create_from_png(io.BytesIO(picture(o.look)))
                c.translate(x0, y0)
                c.scale((x1 - x0) / im.get_width(), (y1 - y0) / im.get_height())
                c.set_source_surface(im)
                c.paint()
            c.restore()
        surface.show_page()
    surface.finish()
    return out.getvalue()


def rl_page(c, ops, show, font, high):
    """Draws on a ReportLab canvas. Also used to put covers on other programs' files."""
    from reportlab.lib.colors import Color
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont as Face

    if font not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(Face(font, FILES[font]))
    measure = lambda s, z: pdfmetrics.stringWidth(s, font, z)
    for o in shapes(ops, show):
        c.saveState()
        if o.kind == "line":
            for b in boxes_behind(o, show, measure):
                x0, y0, x1, y1 = b.box
                c.setFillColorRGB(*b.fill)
                c.rect(x0, high - y1, x1 - x0, y1 - y0, stroke=0, fill=1)
            c.translate(o.x, high - o.y)
            c.rotate(-o.angle)
            for x, s, shade, _ in pieces(o, show, measure):
                if shade is None:
                    continue
                c.setFont(font, o.size)
                c.setFillColorRGB(*shade, alpha=o.alpha)
                hidden = o.invisible and show.full
                c.drawString(x - o.x, 0, s, mode=3 if hidden else None)
        elif o.kind == "box":
            x0, y0, x1, y1 = o.box
            if o.blend:
                c.setBlendMode(o.blend)
            if o.fill:
                c.setFillColorRGB(*o.fill, alpha=o.alpha)
            if o.stroke:
                c.setStrokeColorRGB(*o.stroke)
                c.setLineWidth(o.width)
            c.translate((x0 + x1) / 2, high - (y0 + y1) / 2)
            c.rotate(-o.angle)
            w, h = x1 - x0, y1 - y0
            how = {"fill": int(bool(o.fill)), "stroke": int(bool(o.stroke))}
            if o.radius:
                c.roundRect(-w / 2, -h / 2, w, h, o.radius, **how)
            else:
                c.rect(-w / 2, -h / 2, w, h, **how)
        elif o.kind == "path":
            c.setStrokeColorRGB(*o.color, alpha=o.alpha)
            c.setLineWidth(o.width)
            c.setLineCap(1)
            c.setLineJoin(1)
            path = c.beginPath()
            path.moveTo(o.points[0][0], high - o.points[0][1])
            for x, y in o.points[1:]:
                path.lineTo(x, high - y)
            c.drawPath(path, fill=0, stroke=1)
        elif o.kind == "grad":
            x0, y0, x1, y1 = o.box
            path = c.beginPath()
            path.rect(x0, high - y1, x1 - x0, y1 - y0)
            c.clipPath(path, stroke=0)
            c.linearGradient(x0, high - y0, x0, high - y1, (Color(*o.top), Color(*o.bottom)))  # fmt: skip
        elif o.kind == "pic":
            x0, y0, x1, y1 = o.box
            im = ImageReader(io.BytesIO(picture(o.look)))
            c.drawImage(im, x0, high - y1, x1 - x0, y1 - y0)
        elif o.kind == "field":
            shade = ink(o, show)
            x0, y0, x1, y1 = o.box
            if show.full or shade:
                c.acroForm.textfield(
                    value=o.value if shade else "", x=x0, y=high - y1, width=x1 - x0,
                    height=y1 - y0, fontSize=o.size, borderWidth=0, forceBorder=False,
                    fillColor=Color(*(o.back if show.full else WHITE)),
                    textColor=Color(*(shade or BLACK)), name=f"f{round(x0)}_{round(y0)}",
                )  # fmt: skip
        c.restoreState()


def with_reportlab(doc, show):
    from reportlab.pdfgen.canvas import Canvas

    out = io.BytesIO()
    c = Canvas(out, pagesize=doc.paper, invariant=1, pageCompression=1)
    for page in doc.pages:
        rl_page(c, lay(doc, page, table_width), show, doc.font, doc.paper[1])
        c.showPage()
    c.save()
    return out.getvalue()


def with_fpdf2(doc, show):
    from fpdf import FPDF

    pdf = FPDF(unit="pt", format=doc.paper)
    pdf.set_auto_page_break(False)
    pdf.add_font(doc.font, fname=FILES[doc.font])
    whole = lambda color: [round(v * 255) for v in color]
    measure = lambda s, z: table_width(doc.font, z, s)
    for page in doc.pages:
        pdf.add_page()
        for o in shapes(lay(doc, page, table_width), show):
            if o.kind == "line":
                for b in boxes_behind(o, show, measure):
                    x0, y0, x1, y1 = b.box
                    pdf.set_fill_color(*whole(b.fill))
                    pdf.rect(x0, y0, x1 - x0, y1 - y0, style="F")
                pdf.set_font(doc.font, size=o.size)
                mode = "INVISIBLE" if o.invisible and show.full else "FILL"
                for x, s, shade, _ in pieces(o, show, measure):
                    if shade is None:
                        continue
                    pdf.set_text_color(*whole(shade))
                    with (
                        pdf.rotation(-o.angle, o.x, o.y),
                        pdf.local_context(fill_opacity=o.alpha, text_mode=mode),
                    ):
                        pdf.text(x, o.y, s)
            elif o.kind == "box":
                x0, y0, x1, y1 = o.box
                style = ("F" if o.fill else "") + ("D" if o.stroke else "")
                more = {"round_corners": True, "corner_radius": o.radius} if o.radius else {}  # fmt: skip
                with (
                    pdf.local_context(fill_opacity=o.alpha, blend_mode=o.blend or "Normal"),
                    pdf.rotation(-o.angle, (x0 + x1) / 2, (y0 + y1) / 2),
                ):  # fmt: skip
                    if o.fill:
                        pdf.set_fill_color(*whole(o.fill))
                    if o.stroke:
                        pdf.set_draw_color(*whole(o.stroke))
                        pdf.set_line_width(o.width)
                    pdf.rect(x0, y0, x1 - x0, y1 - y0, style=style, **more)
            elif o.kind == "path":
                with pdf.local_context(stroke_opacity=o.alpha):
                    pdf.set_draw_color(*whole(o.color))
                    pdf.set_line_width(o.width)
                    pdf._out("1 J 1 j")
                    pdf.polyline(o.points)
            elif o.kind == "pic":
                x0, y0, x1, y1 = o.box
                pdf.image(io.BytesIO(picture(o.look)), x0, y0, x1 - x0, y1 - y0)
            else:
                raise ValueError(o.kind)
    return bytes(pdf.output())


def _js_ops(ops, show, font):
    measure = lambda s, z: table_width(font, z, s)
    for o in shapes(ops, show):
        if o.kind == "line":
            for b in boxes_behind(o, show, measure):
                yield {"kind": "box", "box": b.box, "fill": b.fill, "alpha": 1}
            for x, s, shade, _ in pieces(o, show, measure):
                if shade is not None:
                    yield {"kind": "text", "x": x, "y": o.y, "s": s, "size": o.size, "alpha": o.alpha,
                           "angle": o.angle, "font": FILES[font], "color": shade}  # fmt: skip
        elif o.kind == "pic":
            yield {"kind": "pic", "box": o.box, "png": base64.b64encode(picture(o.look)).decode()}  # fmt: skip
        elif o.kind == "field":
            shade = ink(o, show)
            if show.full or shade:
                yield {"kind": "field", "box": o.box, "value": o.value if shade else "", "size": o.size,
                       "color": shade or BLACK, "back": o.back if show.full else WHITE,
                       "name": f"f{round(o.box[0])}_{round(o.box[1])}"}  # fmt: skip
        elif o.kind == "box" and (o.radius or o.angle) or o.kind == "grad":
            raise ValueError("pdf-lib draws only plain boxes here")
        else:
            yield dict(vars(o))


@lru_cache
def _node():
    script = Path(__file__).with_name("locked.cjs")
    return subprocess.Popen(
        ["node", script, CACHE / "node/node_modules"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip


def _ask_node(job):
    node = _node()
    node.stdin.write(json.dumps(job) + "\n")
    node.stdin.flush()
    line = node.stdout.readline()
    if not line:
        raise RuntimeError("pdf-lib stopped, see its message above")
    return base64.b64decode(line)


def with_pdflib(doc, show):
    pages = [list(_js_ops(lay(doc, p, table_width), show, doc.font)) for p in doc.pages]
    return _ask_node({"size": doc.paper, "pages": pages})


def with_hand(doc, show):
    """A file written byte by byte, with the built in Helvetica."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    wide = lambda font, size, s: stringWidth(s, "Helvetica", size)
    way = len(doc.pages[0].flow) % 3
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]  # fmt: skip
    kids, high = [], doc.paper[1]
    for page in doc.pages:
        out, states, images = [], {}, []
        for o in shapes(lay(doc, page, wide), show):
            out.append("q")
            key = (getattr(o, "alpha", 1), getattr(o, "blend", None) or "Normal")
            if key != (1, "Normal"):
                out.append(f"/{states.setdefault(key, f'G{len(states)}')} gs")
            if o.kind == "line":
                measure = lambda s, z: wide(None, z, s)
                for b in boxes_behind(o, show, measure):
                    x0, y0, x1, y1 = b.box
                    out.append(f"{_rgb(b.fill)} rg {x0:.2f} {high - y1:.2f} {x1 - x0:.2f} {y1 - y0:.2f} re f")  # fmt: skip
                a = math.radians(-o.angle)
                turn = f"{math.cos(a):.4f} {math.sin(a):.4f} {-math.sin(a):.4f} {math.cos(a):.4f} {o.x:.2f} {high - o.y:.2f}"  # fmt: skip
                out.append(f"{turn} cm")
                for x, s, shade, _ in pieces(o, show, measure):
                    if shade is None:
                        continue
                    mode = 3 if o.invisible and show.full else 0
                    out.append(f"BT {_rgb(shade)} rg {mode} Tr /F1 {o.size} Tf {x - o.x:.2f} 0 Td {_show(s, way)} ET")  # fmt: skip
            elif o.kind == "box":
                spots = " ".join(f"{x:.2f} {high - y:.2f} {'l' if n else 'm'}" for n, (x, y) in enumerate(corners(o.box, o.angle)))  # fmt: skip
                paint = "B" if o.fill and o.stroke else "f" if o.fill else "S"
                if o.fill:
                    out.append(f"{_rgb(o.fill)} rg")
                if o.stroke:
                    out.append(f"{_rgb(o.stroke)} RG {o.width} w")
                out.append(f"{spots} h {paint}")
            elif o.kind == "path":
                spots = " ".join(f"{x:.2f} {high - y:.2f} {'l' if n else 'm'}" for n, (x, y) in enumerate(o.points))  # fmt: skip
                out.append(f"{_rgb(o.color)} RG {o.width} w 1 J 1 j {spots} S")
            elif o.kind == "pic":
                x0, y0, x1, y1 = o.box
                images.append(o.look)
                out.append(f"{x1 - x0:.2f} 0 0 {y1 - y0:.2f} {x0:.2f} {high - y1:.2f} cm /I{len(images)} Do")  # fmt: skip
            else:
                raise ValueError(o.kind)
            out.append("Q")
        refs = ""
        for n, look in enumerate(images, 1):
            im = Image.open(io.BytesIO(picture(look))).convert("RGB")
            data = zlib.compress(im.tobytes())
            head = f"/Type /XObject /Subtype /Image /Width {im.width} /Height {im.height} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode"  # fmt: skip
            objects.append(_stream(head, data))
            refs += f"/I{n} {len(objects)} 0 R "
        looks = " ".join(f"/{name} << /ca {a} /CA {a} /BM /{blend} >>" for (a, blend), name in states.items())  # fmt: skip
        body = "\n".join(out).encode("cp1252")
        objects.append(_stream("/Filter /FlateDecode", zlib.compress(body)) if way else _stream("", body))  # fmt: skip
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {doc.paper[0]:g} {high:g}] /Contents {len(objects)} 0 R "
            f"/Resources << /Font << /F1 3 0 R >> /XObject << {refs}>> /ExtGState << {looks} >> >> >>".encode()
        )  # fmt: skip
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()  # fmt: skip
    data, places = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        places.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    table = "".join(f"{p:010} 00000 n \n" for p in places)
    end = f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{len(data)}\n%%EOF\n"  # fmt: skip
    return data + end.encode()


def _rgb(c):
    return " ".join(f"{v:.3f}" for v in c)


def _stream(head, data):
    return f"<< {head} /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream"  # fmt: skip


def _show(s, way):
    raw = lambda t: re.sub(r"([\\()])", r"\\\1", t)
    if way == 0:
        return f"({raw(s)}) Tj"
    if way == 1:  # letter by letter in one array
        return "[" + " 0 ".join(f"<{c.encode('cp1252').hex()}>" for c in s) + "] TJ"
    return " ".join(f"({raw(w)}) Tj" for w in re.findall(r"\s*\S+\s*", s))


# Chrome --------------------------------------------------------------------


def _css(color):
    return f"color:{hexed(color)}" if color else "color:transparent"


def with_html(doc, show):
    pages = []
    for page in doc.pages:
        out = []
        for block in page.flow:
            if isinstance(block, Par):
                look = f"font-size:{block.size * doc.size:.2f}pt;margin:0 0 {block.after * doc.size:.1f}pt"  # fmt: skip
                look += ";text-align:center" if block.center else ""
                if block.shadow and show.full and show.rest:
                    look += ";text-shadow:.9pt .9pt 0 #b8b8b8"
                out.append(f'<p style="{look}">{_spans(block.runs, show, block.color)}</p>')  # fmt: skip
                continue
            edge = "#4d4d4d" if show.full else "#ffffff"
            rule = f"border:.6pt solid {edge}" if block.lines else ""
            out.append('<table style="border-collapse:collapse;margin-bottom:9pt">')
            for row in block.rows:
                out.append("<tr>")
                for cell, wide in zip(row, block.widths, strict=True):
                    back = f"background:{hexed(cell.bg)}" if cell.bg and show.full else ""  # fmt: skip
                    out.append(f'<td style="width:{wide - 9}pt;padding:3pt 4pt;{rule};{back}">{_spans(cell.runs, show, cell.color)}</td>')  # fmt: skip
                out.append("</tr>")
            out.append("</table>")
        layers = [
            "".join(_div(o, show) for o in shapes(part, show))
            for part in (page.under, page.over)
        ]
        out.insert(0, f'<div style="position:absolute;inset:0;z-index:-1">{layers[0]}</div>')  # fmt: skip
        pages.append(f'<div class="pg">{"".join(out)}{layers[1]}</div>')
    w, h = doc.paper
    return (
        f'<!doctype html><html lang="{doc.lang}" dir="{"rtl" if doc.rtl else "ltr"}"><meta charset="utf-8">'
        f"<title>{html.escape(doc.lang)}</title><style>@page{{size:{w}pt {h}pt;margin:0}}"
        "*{-webkit-print-color-adjust:exact;box-sizing:border-box}"
        f"body{{margin:0;font:{doc.size}pt/1.45 '{doc.font}'}}"
        f".pg{{position:relative;isolation:isolate;width:{w}pt;height:{h - 0.5}pt;padding:{doc.margin}pt;overflow:hidden;break-after:page}}"
        f".pg:last-child{{break-after:auto}}</style><body>{''.join(pages)}"
    )  # fmt: skip


def _spans(runs, show, color):
    out = ""
    for r in runs:
        look = _css(ink(r, show, color))
        if r.bg and show.full:
            look += f";background:{hexed(r.bg)}"
        if r.bold:
            look += ";font-weight:bold"
        out += f'<span style="{look}">{html.escape(r.s)}</span>'
    return out


def _div(o, show):
    if o.kind == "put":
        color = ink(o, show)
        return (
            f'<div dir="auto" style="position:absolute;white-space:pre;left:{o.x:.2f}pt;top:{o.y - 0.86 * o.size:.2f}pt;'
            f"font-size:{o.size}pt;line-height:1;transform:rotate({o.angle}deg);transform-origin:0 86%;"
            f'opacity:{o.alpha};{_css(color)}">{html.escape(o.s)}</div>'
        )  # fmt: skip
    if o.kind == "path":
        d = " ".join(f"{'L' if n else 'M'}{x:.2f} {y:.2f}" for n, (x, y) in enumerate(o.points))  # fmt: skip
        return (
            '<svg viewBox="0 0 1000 1000" style="position:absolute;left:0;top:0;width:1000pt;height:1000pt">'
            f'<path d="{d}" fill="none" stroke="{hexed(o.color)}" stroke-width="{o.width}" '
            f'stroke-linecap="round" stroke-linejoin="round" opacity="{o.alpha}"/></svg>'
        )  # fmt: skip
    x0, y0, x1, y1 = o.box
    look = f"position:absolute;left:{x0:.2f}pt;top:{y0:.2f}pt;width:{x1 - x0:.2f}pt;height:{y1 - y0:.2f}pt;"  # fmt: skip
    if o.kind == "pic":
        data = base64.b64encode(picture(o.look)).decode()
        return f'<img style="{look}" src="data:image/png;base64,{data}">'
    if o.kind == "grad":
        return f'<div style="{look}background:linear-gradient({hexed(o.top)},{hexed(o.bottom)})"></div>'  # fmt: skip
    look += f"background:{hexed(o.fill)};" if o.fill else ""
    look += f"border:{o.width}pt solid {hexed(o.stroke)};" if o.stroke else ""
    look += "mix-blend-mode:multiply;" if o.blend else ""
    return f'<div style="{look}border-radius:{o.radius}pt;opacity:{o.alpha};transform:rotate({o.angle}deg)"></div>'  # fmt: skip


# TeX -----------------------------------------------------------------------

TEX_FONTS = {"Times": "ptm", "Helvetica": "phv", "Latin Modern": "lmr"}


def _tex(s):
    s = s.replace("\\", r"\textbackslash ")
    return re.sub(r"([&%$#_{}])", r"\\\1", s).replace("§", r"\S{}")


def _tc(color):
    return "[rgb]{" + ",".join(f"{v:.3f}" for v in color) + "}"


def with_tex(doc, show, engine, folder):
    """The source, with its pictures written into the folder."""
    if engine == "pdflatex":
        head = rf"\usepackage[T1]{{fontenc}}\usepackage[utf8]{{inputenc}}\usepackage{{lmodern}}\renewcommand{{\rmdefault}}{{{TEX_FONTS[doc.font]}}}"  # fmt: skip
    else:
        script = {"hi": "Devanagari", "ar": "Arabic", "he": "Hebrew"}.get(doc.lang)
        options = [f"Script={script}"] if script else []
        if engine == "lualatex" and script:
            options.append("Renderer=HarfBuzz")
        head = rf"\usepackage{{fontspec}}\setmainfont{{{doc.font}}}[{','.join(options)}]"  # fmt: skip
        if doc.lang in ("zh", "ja"):
            head += r"\XeTeXlinebreaklocale ``zh''" if engine == "xelatex" else ""
            head = head.replace("``zh''", '"zh"')
    turn = (r"\TeXXeTstate=1 ", r"\beginR ", r"\endR ") if doc.rtl else ("", "", "")

    def runs(parts, color):
        out = ""
        for r in parts:
            shade, s = ink(r, show, color), _tex(r.s)
            lead, tail = ("~" if s[:1] == " " else ""), ("~" if s[-1:] == " " else "")
            s = s if r.hide else lead + s.strip(" ") + tail if s.strip() else "~"
            s = rf"\textbf{{{s}}}" if r.bold else s
            if not shade and len(r.s) > 60:
                shade = WHITE  # a phantom cannot be broken into lines
            boxed = (
                doc.rtl and len(r.s) <= 60
            )  # or the colours are set in reverse order
            s = turn[1] + s + turn[2] if boxed else s
            s = rf"\textcolor{_tc(shade)}{{{s}}}" if shade else rf"\phantom{{{s}}}"
            if r.bg:
                s = rf"\colorbox{_tc(r.bg if show.full else WHITE)}{{{s}}}"
            s = rf"\mbox{{\beginL {s}\endL }}" if boxed else s
            out += s
        return out

    def layer(ops):
        out = [r"\begin{tikzpicture}[overlay,x=1bp,y=-1bp,inner sep=0]"]
        for o in shapes(ops, show):
            if o.kind == "put":
                shade = ink(o, show)
                if shade:
                    s = _tex(o.s)
                    if doc.rtl:
                        s = turn[1] + s + turn[2]
                    out.append(rf"\node[anchor=base west,rotate={-o.angle},opacity={o.alpha}] at ({o.x:.2f},{o.y:.2f}) {{\fontsize{{{o.size}bp}}{{{o.size}bp}}\selectfont\textcolor{_tc(shade)}{{{s}}}}};")  # fmt: skip
                continue
            if o.kind == "path":
                spots = " -- ".join(f"({x:.2f},{y:.2f})" for x, y in o.points)
                out.append(rf"\definecolor{{k}}{{rgb}}{{{','.join(f'{v:.3f}' for v in o.color)}}}\draw[k,line width={o.width}bp,line cap=round,line join=round,opacity={o.alpha}] {spots};")  # fmt: skip
                continue
            x0, y0, x1, y1 = o.box
            if o.kind == "pic":
                name = f"p{abs(hash(o.look))}.png"
                (folder / name).write_bytes(picture(o.look))
                out.append(rf"\node[anchor=north west] at ({x0:.2f},{y0:.2f}) {{\includegraphics[width={x1 - x0:.2f}bp,height={y1 - y0:.2f}bp]{{{name}}}}};")  # fmt: skip
            elif o.kind == "grad":
                names = [("ka", o.top), ("kb", o.bottom)]
                colors = "".join(rf"\definecolor{{{n}}}{{rgb}}{{{','.join(f'{v:.3f}' for v in c)}}}" for n, c in names)  # fmt: skip
                out.append(rf"{colors}\shade[top color=ka,bottom color=kb] ({x0:.2f},{y0:.2f}) rectangle ({x1:.2f},{y1:.2f});")  # fmt: skip
            else:
                look = [f"opacity={o.alpha}", f"line width={o.width}bp"]
                look.append(f"rotate around={{{o.angle}:({(x0 + x1) / 2:.2f},{(y0 + y1) / 2:.2f})}}")  # fmt: skip
                look += [f"rounded corners={o.radius}bp"] if o.radius else []
                look += [f"blend mode={o.blend.lower()}"] if o.blend else []
                colors = ""
                for name, key, value in (("fill", "kf", o.fill), ("draw", "kd", o.stroke)):  # fmt: skip
                    if value:
                        colors += rf"\definecolor{{{key}}}{{rgb}}{{{','.join(f'{v:.3f}' for v in value)}}}"  # fmt: skip
                        look.append(f"{name}={key}")
                out.append(rf"{colors}\path[{','.join(look)}] ({x0:.2f},{y0:.2f}) rectangle ({x1:.2f},{y1:.2f});")  # fmt: skip
        return "".join(out) + r"\end{tikzpicture}"

    hooks, body = "", []
    for where, side in (("background", "under"), ("foreground", "over")):
        pick = "".join(rf"\ifnum\value{{page}}={n}\relax{layer(getattr(p, side))}\fi " for n, p in enumerate(doc.pages, 1))  # fmt: skip
        hooks += rf"\AddToHook{{shipout/{where}}}{{\put(0,0){{{pick}}}}}" + "\n"
    for n, page in enumerate(doc.pages):
        body.append((r"\newpage " if n else "") + ("" if page.flow else r"\null"))
        for block in page.flow:
            if isinstance(block, Par):
                size = doc.size * block.size
                line = runs(block.runs, block.color)
                if block.center:
                    line = rf"\hfil {line}"
                body.append(
                    rf"{{\fontsize{{{size:.2f}bp}}{{{size * 1.35:.2f}bp}}\selectfont\noindent {turn[1]}{line}{turn[2]}\par}}\vspace{{{block.after * doc.size:.1f}bp}}"
                )  # fmt: skip
                continue
            bar = "|" if block.lines else ""
            widths = block.widths[::-1] if doc.rtl else block.widths
            columns = bar + bar.join(f"p{{{w - 12:.1f}bp}}" for w in widths) + bar
            rule = r"\hline" if block.lines else ""
            if not show.full:
                rule = rule and r"\arrayrulecolor{white}\hline"
            rows = []
            for row in block.rows:
                cells = []
                for cell in row[::-1] if doc.rtl else row:
                    back = rf"\cellcolor{_tc(cell.bg)}" if cell.bg and show.full else ""
                    cells.append(f"{back}{turn[1]}{runs(cell.runs, cell.color)}{turn[2]}")  # fmt: skip
                rows.append(" & ".join(cells) + r" \\" + rule)
            grey = "" if show.full else r"\arrayrulecolor{white}"
            body.append(
                rf"{{\renewcommand{{\arraystretch}}{{1.35}}{grey}\noindent\begin{{tabular}}{{{columns}}}{rule} "
                + "\n".join(rows) + r"\end{tabular}\par}\vspace{9bp}"
            )  # fmt: skip
    w, h = doc.paper
    return "\n".join([
        r"\documentclass{article}",
        rf"\usepackage[paperwidth={w}bp,paperheight={h}bp,margin={doc.margin}bp]{{geometry}}",
        r"\usepackage{xcolor}\usepackage{colortbl}\usepackage{tikz}\usepackage{graphicx}",
        head, turn[0], r"\pagestyle{empty}\hyphenpenalty=10000\raggedright\fboxsep=1bp",
        r"\setlength{\parindent}{0pt}\setlength{\parskip}{0pt}",
        hooks, rf"\begin{{document}}\fontsize{{{doc.size}bp}}{{{doc.size * 1.35:.1f}bp}}\selectfont",
        "\n".join(body), r"\end{document}",
    ])  # fmt: skip


# LibreOffice ---------------------------------------------------------------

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
        "loext": "urn:org:documentfoundation:names:experimental:office:xmlns:loext:1.0",
    }.items()
)


class Odf:
    """Collects the styles of one flat OpenDocument file."""

    def __init__(self, doc, show):
        self.doc, self.show, self.known, self.fades = doc, show, {}, {}
        self.order = 0

    def style(self, family, props):
        return self.known.setdefault((family, props), f"s{len(self.known)}")

    def font(self, size):
        out = ""
        for tail in ("", "-asian", "-complex"):
            fo = "style" if tail else "fo"
            out += f' {fo}:font-family{tail}="{self.doc.font}" {fo}:font-size{tail}="{size:.2f}pt"'  # fmt: skip
        return out

    def spans(self, runs, size, color, shadow=False, back=None):
        """`back` is for places where letters cannot be see-through."""
        out = ""
        for r in runs:
            shade = ink(r, self.show, color)
            ground = (r.bg if self.show.full else None) or back
            look = f'fo:color="{hexed(shade or ground or BLACK)}"' + self.font(size)
            look += "" if shade or ground else ' loext:opacity="1%"'
            if r.bg and self.show.full:
                look += f' fo:background-color="{hexed(r.bg)}"'
            if r.bold:
                look += ' fo:font-weight="bold" style:font-weight-asian="bold" style:font-weight-complex="bold"'  # fmt: skip
            if shadow and shade and self.show.full:
                look += ' fo:text-shadow="1pt 1pt"'
            name = self.style("text", f"<style:text-properties {look}/>")
            s = re.sub("^ | $", "<text:s/>", html.escape(r.s))
            out += f'<text:span text:style-name="{name}">{s}</text:span>'
        return out

    def par(self, block):
        size = self.doc.size * block.size
        side = ' style:writing-mode="rl-tb"' if self.doc.rtl else ""
        align = "center" if block.center else "end" if self.doc.rtl else "start"
        name = self.style(
            "paragraph",
            f'<style:paragraph-properties fo:margin-top="0pt" fo:margin-bottom="{block.after * self.doc.size:.1f}pt" '
            f'fo:text-align="{align}"{side}/><style:text-properties{self.font(size)}/>',
        )  # fmt: skip
        return f'<text:p text:style-name="{name}">{self.spans(block.runs, size, block.color, block.shadow)}</text:p>'  # fmt: skip

    def table(self, block):
        out = []
        side = ' style:writing-mode="rl-tb"' if self.doc.rtl else ""
        width = sum(block.widths)
        name = self.style("table", f'<style:table-properties style:width="{width}pt" table:align="{"right" if self.doc.rtl else "left"}"{side}/>')  # fmt: skip
        out.append(f'<table:table table:style-name="{name}">')
        for w in block.widths:
            col = self.style("table-column", f'<style:table-column-properties style:column-width="{w}pt"/>')  # fmt: skip
            out.append(f'<table:table-column table:style-name="{col}"/>')
        for row in block.rows:
            out.append("<table:table-row>")
            for cell in row:
                out.append(self.cell(cell, block.lines) + self.par(Par(cell.runs, color=cell.color, after=0)) + "</table:table-cell>")  # fmt: skip
            out.append("</table:table-row>")
        return "".join(out) + "</table:table>"

    def cell(self, cell, lines, calc=""):
        look = 'fo:padding="3pt"'
        if lines:
            edge = "#4d4d4d" if self.show.full else "#ffffff"
            look += f' fo:border="0.6pt solid {edge}"'
        if cell.bg and self.show.full:
            look += f' fo:background-color="{hexed(cell.bg)}"'
        name = self.style("table-cell", f"<style:table-cell-properties {look}/>")
        return f'<table:table-cell table:style-name="{name}"{calc}>'

    def shape(self, o, anchor, behind=False):
        """One thing at a place on the page."""
        self.order += 1
        hold = ('style:run-through="background" ' if behind else 'style:run-through="foreground" ') if anchor else ""  # fmt: skip
        hold += 'style:wrap="run-through" style:number-wrapped-paragraphs="no-limit" style:vertical-pos="from-top" style:vertical-rel="page" style:horizontal-pos="from-left" style:horizontal-rel="page" ' if anchor else ""  # fmt: skip
        look = 'draw:fill="none" draw:stroke="none"'
        if o.kind in ("put", "line"):
            runs = [Run(o.s, o.hide)] if o.kind == "put" else o.runs
            wide = o.wide if o.kind == "line" else pango_width(self.doc.font, o.size, o.s, self.doc.rtl)  # fmt: skip
            up = _ascent(self.doc.font, o.size)
            name = self.style("graphic", f'<style:graphic-properties {hold}{look} fo:border="none" fo:padding-left="0pt" fo:padding-right="0pt" fo:padding-top="0pt" fo:padding-bottom="0pt" fo:wrap-option="no-wrap" draw:auto-grow-width="false" draw:auto-grow-height="true" draw:textarea-vertical-align="top"/>')  # fmt: skip
            side = ' style:writing-mode="rl-tb"' if self.doc.rtl else ""
            par = self.style("paragraph", f'<style:paragraph-properties fo:margin-top="0pt" fo:margin-bottom="0pt" fo:text-align="{"end" if self.doc.rtl else "start"}"{side}/><style:text-properties{self.font(o.size)}/>')  # fmt: skip
            text = f'<text:p text:style-name="{par}">{self.spans(runs, o.size, o.color)}</text:p>'  # fmt: skip
            room = wide + 2 * o.size
            x = o.x - (2 * o.size if self.doc.rtl else 0)
            place = f'svg:x="{x:.2f}pt" svg:y="{o.y - up:.2f}pt" '
            if o.angle:
                a = math.radians(-o.angle)
                dx, dy = up * math.sin(a), up * math.cos(a)
                place = f'draw:transform="rotate({a:.5f}) translate({o.x - dx:.2f}pt,{o.y - dy:.2f}pt)" '  # fmt: skip
            return f'<draw:frame {anchor}draw:z-index="{self.order}" draw:style-name="{name}" {place}svg:width="{room:.2f}pt" svg:height="{o.size * 1.3:.2f}pt"><draw:text-box>{text}</draw:text-box></draw:frame>'  # fmt: skip
        if o.kind == "path":
            xs, ys = zip(*o.points, strict=True)
            x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys) + 0.01
            name = self.style("graphic", f'<style:graphic-properties {hold}draw:fill="none" draw:stroke="solid" svg:stroke-width="{o.width}pt" svg:stroke-color="{hexed(o.color)}" svg:stroke-linecap="round" draw:stroke-linejoin="round"/>')  # fmt: skip
            spots = " ".join(f"{(x - x0) * 100:.0f},{(y - y0) * 100:.0f}" for x, y in o.points)  # fmt: skip
            return f'<draw:polyline {anchor}draw:z-index="{self.order}" draw:style-name="{name}" svg:x="{x0:.2f}pt" svg:y="{y0:.2f}pt" svg:width="{x1 - x0:.2f}pt" svg:height="{y1 - y0:.2f}pt" svg:viewBox="0 0 {(x1 - x0) * 100:.0f} {(y1 - y0) * 100:.0f}" draw:points="{spots}"/>'  # fmt: skip
        x0, y0, x1, y1 = o.box
        size = f'svg:width="{x1 - x0:.2f}pt" svg:height="{y1 - y0:.2f}pt"'
        place = f'svg:x="{x0:.2f}pt" svg:y="{y0:.2f}pt" '
        if o.kind == "pic":
            name = self.style("graphic", f'<style:graphic-properties {hold}{look} fo:border="none" fo:padding="0pt"/>')  # fmt: skip
            data = base64.b64encode(picture(o.look)).decode()
            return f'<draw:frame {anchor}draw:z-index="{self.order}" draw:style-name="{name}" {place}{size}><draw:image draw:mime-type="image/png"><office:binary-data>{data}</office:binary-data></draw:image></draw:frame>'  # fmt: skip
        if o.kind == "grad":
            fade = f"fade{len(self.fades)}"
            self.fades[fade] = f'<draw:gradient draw:name="{fade}" draw:style="linear" draw:start-color="{hexed(o.top)}" draw:end-color="{hexed(o.bottom)}" draw:start-intensity="100%" draw:end-intensity="100%" draw:angle="0" draw:border="0%"/>'  # fmt: skip
            look = f'draw:fill="gradient" draw:fill-gradient-name="{fade}" draw:stroke="none"'  # fmt: skip
        else:
            look = f'draw:fill="solid" draw:fill-color="{hexed(o.fill)}" draw:opacity="{o.alpha:.0%}"' if o.fill else 'draw:fill="none"'  # fmt: skip
            look += f' draw:stroke="solid" svg:stroke-width="{o.width}pt" svg:stroke-color="{hexed(o.stroke)}"' if o.stroke else ' draw:stroke="none"'  # fmt: skip
            if o.angle:
                a, (x, y) = math.radians(-o.angle), corners(o.box, o.angle)[0]
                place = f'draw:transform="rotate({a:.5f}) translate({x:.2f}pt,{y:.2f}pt)" '  # fmt: skip
            if o.radius:
                place += f'draw:corner-radius="{o.radius}pt" '
        name = self.style("graphic", f"<style:graphic-properties {hold}{look}/>")
        return f'<draw:rect {anchor}draw:z-index="{self.order}" draw:style-name="{name}" {place}{size}/>'  # fmt: skip

    def file(self, kind, body):
        mime = {"presentation": "presentation", "drawing": "graphics", "text": "text",
                "spreadsheet": "spreadsheet"}[kind]  # fmt: skip
        w, h = self.doc.paper
        styles = "".join(
            f'<style:style style:name="{name}" style:family="{family}">{props}</style:style>'
            for (family, props), name in self.known.items()
        )
        return (
            f'<?xml version="1.0" encoding="UTF-8"?><office:document {_NS} office:version="1.3" '
            f'office:mimetype="application/vnd.oasis.opendocument.{mime}">'
            f"<office:styles>{''.join(self.fades.values())}</office:styles><office:automatic-styles>"
            f'<style:page-layout style:name="L"><style:page-layout-properties fo:page-width="{w}pt" '
            f'fo:page-height="{h}pt" fo:margin="{self.doc.margin if kind in ("text", "spreadsheet") else 0}pt" '
            f'style:print="objects drawings"/>'
            f"</style:page-layout>{styles}</office:automatic-styles><office:master-styles>"
            '<style:master-page style:name="Standard" style:page-layout-name="L"><style:header style:display="false"/><style:footer style:display="false"/></style:master-page></office:master-styles>'
            f"<office:body><office:{kind}>{body}</office:{kind}></office:body></office:document>"
        )  # fmt: skip


@lru_cache
def _ascent(font, size):
    return _layout(_board, [Run("x")], font, size, False, Show(), BLACK).ascent


def with_writer(doc, show):
    odf, body = Odf(doc, show), ""
    for n, page in enumerate(doc.pages, 1):
        anchor = f'text:anchor-type="page" text:anchor-page-number="{n}" '
        first = ""
        for part, behind in ((page.under, True), (page.over, False)):
            first += "".join(odf.shape(o, anchor, behind) for o in shapes(part, show))
        blocks = [odf.par(b) if isinstance(b, Par) else odf.table(b) for b in page.flow]
        if n > 1:
            jump = odf.style("paragraph", '<style:paragraph-properties fo:break-before="page" fo:margin-top="0pt" fo:margin-bottom="0pt"/><style:text-properties fo:font-size="2pt"/>')  # fmt: skip
            blocks.insert(0, f'<text:p text:style-name="{jump}"/>')
        body += "".join(blocks)
        body = first + body
    return odf.file("text", body)


def with_canvas(kind):
    """Draw and Impress: every line is a text frame, or one frame holds a list of points."""

    def make(doc, show):
        odf, body = Odf(doc, show), ""
        measure = lambda f, z, s: pango_width(f, z, s, doc.rtl)
        for n, page in enumerate(doc.pages, 1):
            one_frame = kind == "presentation" and page.flow and all(isinstance(b, Par) for b in page.flow)  # fmt: skip
            if one_frame:
                look = odf.style("graphic", '<style:graphic-properties draw:fill="none" draw:stroke="none" fo:padding-left="0pt" fo:padding-right="0pt" fo:padding-top="0pt" fo:padding-bottom="0pt" draw:auto-grow-height="true" draw:textarea-vertical-align="top"/>')  # fmt: skip
                frame = (
                    f'<draw:frame draw:style-name="{look}" svg:x="{doc.margin}pt" svg:y="{doc.margin}pt" '
                    f'svg:width="{doc.paper[0] - 2 * doc.margin}pt" svg:height="200pt"><draw:text-box>'
                    + "".join(odf.par(b) for b in page.flow) + "</draw:text-box></draw:frame>"
                )  # fmt: skip
                parts = [*(odf.shape(o, "") for o in shapes(page.under, show)), frame,
                         *(odf.shape(o, "") for o in shapes(page.over, show))]  # fmt: skip
            else:
                parts = [odf.shape(o, "") for o in shapes(lay(doc, page, measure), show)]  # fmt: skip
            body += f'<draw:page draw:name="p{n}" draw:master-page-name="Standard">{"".join(parts)}</draw:page>'  # fmt: skip
        return odf.file(kind, body)

    return make


def with_calc(doc, show):
    """The tables of the first page as one sheet, with paragraphs in their own rows."""
    odf, out = Odf(doc, show), []
    page = doc.pages[0]
    widths = next(b.widths for b in page.flow if isinstance(b, Table))
    side = "rl-tb" if doc.rtl else "lr-tb"
    family = 'table" style:master-page-name="Standard'  # or it prints its own headings
    look = odf.style(family, f'<style:table-properties style:writing-mode="{side}"/>')
    out.append(f'<table:table table:name="Sheet1" table:style-name="{look}">')
    ops = shapes(page.over, show)
    if ops:
        out.append("<table:shapes>" + "".join(odf.shape(_moved(o, -doc.margin), "") for o in ops) + "</table:shapes>")  # fmt: skip
    for w in widths:
        col = odf.style("table-column", f'<style:table-column-properties style:column-width="{w}pt"/>')  # fmt: skip
        out.append(f'<table:table-column table:style-name="{col}"/>')
    high = odf.style("table-row", f'<style:table-row-properties style:row-height="{doc.size * 2}pt" style:use-optimal-row-height="false"/>')  # fmt: skip
    for block in page.flow:
        rows = [[Cell(block.runs, color=block.color)]] if isinstance(block, Par) else block.rows  # fmt: skip
        for row in rows:
            out.append(f'<table:table-row table:style-name="{high}">')
            for cell in row:
                out.append(odf.cell(cell, isinstance(block, Table), ' office:value-type="string"') + f"<text:p>{odf.spans(cell.runs, doc.size, cell.color, back=(cell.bg if show.full else None) or WHITE)}</text:p></table:table-cell>")  # fmt: skip
            out.append("</table:table-row>")
    return odf.file("spreadsheet", "".join(out) + "</table:table>")


def _moved(o, by):
    if o.kind == "put":
        return replace(o, x=o.x + by, y=o.y + by)
    if o.kind == "path":
        return replace(o, points=[(x + by, y + by) for x, y in o.points])
    return replace(o, box=tuple(v + by for v in o.box))


# groff ---------------------------------------------------------------------


def with_groff(doc, show):
    """English letters only."""
    out = [".pl 842p", f".po {doc.margin}p", f".ll {doc.paper[0] - 2 * doc.margin}p",
           ".defcolor white rgb 1f 1f 1f", ".nh", ".na", ".nf", ".kern 0", f".fam {doc.font}",
           f".sp |{doc.margin}p"]  # fmt: skip
    for block in doc.pages[0].flow:
        line = ""
        for r in block.runs:
            s = r.s.replace("\\", r"\e").replace("-", r"\-")
            line += s if ink(r, show) else rf"\m[white]{s}\m[]"
        size = round(doc.size * block.size)
        out += [f".ps {size}", f".vs {size * 1.4:.0f}p", rf"\&{line}", f".sp {block.after * doc.size:.0f}p"]  # fmt: skip
    return "\n".join(out) + "\n"
