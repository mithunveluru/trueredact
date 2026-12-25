"""Sheets: pages described once and drawn by several PDF libraries.

Coordinates are points from the top left. A line of text is always one text
operation, so a box over a name inside it covers only part of a run.
"""

import base64
import io
import json
import random
import shutil
import subprocess
import tempfile
from ast import literal_eval
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

import pikepdf
import pymupdf
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

from . import CACHE

_T = "/usr/share/fonts/truetype"
FONTS = {
    "Liberation Sans": f"{_T}/liberation/LiberationSans-Regular.ttf",
    "Liberation Serif": f"{_T}/liberation/LiberationSerif-Regular.ttf",
    "DejaVu Sans": f"{_T}/dejavu/DejaVuSans.ttf",
    "Carlito": f"{_T}/crosextra/Carlito-Regular.ttf",
    "Caladea": f"{_T}/crosextra/Caladea-Regular.ttf",
    "Cousine": f"{_T}/croscore/Cousine-Regular.ttf",
    "Hack": f"{_T}/hack/Hack-Regular.ttf",
    "Go": "/usr/share/fonts/fonts-go/Go-Regular.ttf",
    "Gentium Basic": f"{_T}/gentium-basic/GenBasR.ttf",
    "Clear Sans": f"{_T}/clear-sans/ClearSans-Regular.ttf",
    "Droid Sans Fallback": f"{_T}/droid/DroidSansFallbackFull.ttf",
}

BLACK = (0.0, 0.0, 0.0)
WHITE = (1.0, 1.0, 1.0)


@lru_cache
def _tt(font):
    tt = TTFont(FONTS[font])
    return tt, tt.getBestCmap(), tt["hmtx"], tt.getGlyphSet(), tt["head"].unitsPerEm


def has_glyphs(font, text):
    cmap = _tt(font)[1]
    return all(ord(c) in cmap for c in text)


def width(font, size, text):
    _, cmap, hmtx, _, em = _tt(font)
    return sum(hmtx[cmap[ord(c)]][0] for c in text) * size / em


def ink(font, size, text):
    """Highest and lowest ink of the text, as (above baseline, below baseline)."""
    _, cmap, _, glyphs, em = _tt(font)
    top, bottom = 0, 0
    for c in text:
        pen = BoundsPen(glyphs)
        glyphs[cmap[ord(c)]].draw(pen)
        if pen.bounds:
            bottom, top = min(bottom, pen.bounds[1]), max(top, pen.bounds[3])
    return top * size / em, -bottom * size / em


@dataclass
class Text:
    x: float
    y: float
    s: str
    font: str
    size: float
    color: tuple = BLACK
    alpha: float = 1
    invisible: bool = False
    kind: str = "text"

    def box(self, part=None, pad=1.0, nth=0):
        """Box around the ink of `part`, its left and right edges at the character edges."""
        part = self.s if part is None else part
        i = -1
        for _ in range(nth + 1):
            i = self.s.index(part, i + 1)
        x0 = self.x + width(self.font, self.size, self.s[:i])
        x1 = x0 + width(self.font, self.size, part)
        top, bottom = ink(self.font, self.size, part)
        px, py = pad if isinstance(pad, tuple) else (pad, pad)
        return (x0 - px, self.y - top - py, x1 + px, self.y + bottom + py)

    @property
    def end(self):
        return self.x + width(self.font, self.size, self.s)


@dataclass
class Rect:
    box: tuple
    fill: tuple | None = BLACK
    stroke: tuple | None = None
    width: float = 1
    alpha: float = 1
    blend: str | None = None
    radius: float = 0
    angle: float = 0
    copies: int = 1
    """How many times the same rectangle is put into one path."""
    kind: str = "rect"


@dataclass
class Line:
    points: list
    width: float
    color: tuple = BLACK
    cap: int = 0
    alpha: float = 1
    kind: str = "line"


@dataclass
class Picture:
    box: tuple
    look: str
    kind: str = "picture"


def scanned(lines):
    """A scan that shows the given text lines, to go under an invisible text layer."""
    shown = [[t.x, t.y, t.font, t.size, t.s] for t in lines]
    return Picture((0, 0, 595, 842), "ocr:" + json.dumps(shown))


@dataclass
class Annot:
    """Added to the finished file. subtype is a PDF annotation subtype."""

    subtype: str
    box: tuple
    color: tuple = BLACK
    alpha: float = 1
    blend: str | None = None
    points: list | None = None
    width: float = 0
    flags: int = 4
    kind: str = "annot"


@dataclass
class Sheet:
    ops: list = field(default_factory=list)
    size: tuple = (595.0, 842.0)

    def add(self, *ops):
        self.ops += ops
        return ops[0] if len(ops) == 1 else ops

    def text(self, *args, **kw):
        return self.add(Text(*args, **kw))

    def rect(self, box, fill=BLACK, **kw):
        return self.add(Rect(tuple(box), fill, **kw))


# Pictures ------------------------------------------------------------------


@lru_cache
def picture(look):
    """PNG bytes. `scan:<text>` is a scanned page, `ocr:<lines>` one with known places."""
    if look.startswith("scan:"):
        im = Image.new("L", (1240, 1754), 250)
        draw = ImageDraw.Draw(im)
        face = ImageFont.truetype(FONTS["Liberation Serif"], 34)
        for n, line in enumerate(look[5:].split("\n")):
            draw.text((150, 160 + 60 * n), line, fill=25, font=face)
    elif look.startswith("ocr:"):
        im = Image.new("L", (1240, 1754), 250)
        draw, zoom = ImageDraw.Draw(im), 1240 / 595
        for x, y, font, size, line in json.loads(look[4:]):
            face = ImageFont.truetype(FONTS[font], size * zoom)
            draw.text((x * zoom, y * zoom), line, fill=25, font=face, anchor="ls")
    elif look.startswith("bars:"):  # a scan of a page redacted with printed codes
        lines, bars, codes = literal_eval(look[5:])
        im = Image.new("L", (1240, 1754), 250)
        draw, zoom = ImageDraw.Draw(im), 1240 / 595
        for bar in bars:
            draw.rectangle([v * zoom for v in bar], fill=5)
        for shade, group in ((25, lines), (245, codes)):
            for x, y, font, size, line in group:
                face = ImageFont.truetype(FONTS[font], size * zoom)
                draw.text(
                    (x * zoom, y * zoom), line, fill=shade, font=face, anchor="ls"
                )
    elif look == "black":
        im = Image.new("RGB", (16, 16), (0, 0, 0))
    elif look == "white":
        im = Image.new("RGB", (16, 16), (255, 255, 255))
    elif look == "clear":
        im = Image.new("RGBA", (120, 60), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse((50, 20, 70, 40), outline=(200, 30, 30, 255))
    else:  # an opaque photo
        rng = random.Random(look)
        im = Image.new("RGB", (40, 20))
        im.putdata(
            [(rng.randrange(60, 200), rng.randrange(60, 200), 140) for _ in range(800)]
        )
        im = im.resize((160, 80))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


# Backends ------------------------------------------------------------------


def _corners(box, angle):
    import math

    x0, y0, x1, y1 = box
    cx, cy, a = (x0 + x1) / 2, (y0 + y1) / 2, math.radians(angle)
    return [
        (
            cx + (x - cx) * math.cos(a) - (y - cy) * math.sin(a),
            cy + (x - cx) * math.sin(a) + (y - cy) * math.cos(a),
        )
        for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    ]


def with_pymupdf(sheet, base=None):
    doc = pymupdf.open("pdf", base) if base else pymupdf.open()
    page = doc[0] if base else doc.new_page(width=sheet.size[0], height=sheet.size[1])
    names = {}
    for op in sheet.ops:
        if op.kind == "text":
            if op.font not in names:
                names[op.font] = f"F{len(names)}"
                page.insert_font(fontname=names[op.font], fontfile=FONTS[op.font])
            page.insert_text(
                (op.x, op.y),
                op.s,
                fontname=names[op.font],
                fontsize=op.size,
                color=op.color,
                fill_opacity=op.alpha,
                render_mode=3 if op.invisible else 0,
            )
        elif op.kind == "rect":
            shape = page.new_shape()
            box = pymupdf.Rect(op.box)
            for _ in range(op.copies):
                if op.angle:
                    shape.draw_polyline(_corners(op.box, op.angle))
                else:
                    r = op.radius / min(box.width, box.height) if op.radius else None
                    shape.draw_rect(box, radius=min(r, 0.5) if r else None)
            shape.finish(
                fill=op.fill,
                color=op.stroke,
                width=op.width if op.stroke else 0,
                fill_opacity=op.alpha,
                stroke_opacity=op.alpha,
            )
            shape.commit()
        elif op.kind == "line":
            page.draw_polyline(
                op.points,
                color=op.color,
                width=op.width,
                lineCap=op.cap,
                stroke_opacity=op.alpha,
            )
        elif op.kind == "picture":
            page.insert_image(
                pymupdf.Rect(op.box), stream=picture(op.look), keep_proportion=False
            )
    return doc.tobytes(garbage=3, deflate=True)


def with_reportlab(sheet):
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont as RLFont
    from reportlab.pdfgen.canvas import Canvas

    out = io.BytesIO()
    c = Canvas(out, pagesize=sheet.size, invariant=1)
    h = sheet.size[1]
    for op in sheet.ops:
        c.saveState()
        if op.kind == "text":
            if op.font not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(RLFont(op.font, FONTS[op.font]))
            c.setFont(op.font, op.size)
            c.setFillColorRGB(*op.color, alpha=op.alpha)
            c.drawString(op.x, h - op.y, op.s, mode=3 if op.invisible else None)
        elif op.kind == "rect":
            x0, y0, x1, y1 = op.box
            if op.fill:
                c.setFillColorRGB(*op.fill, alpha=op.alpha)
            if op.stroke:
                c.setStrokeColorRGB(*op.stroke)
                c.setLineWidth(op.width)
            c.translate((x0 + x1) / 2, h - (y0 + y1) / 2)
            c.rotate(-op.angle)
            w, t = x1 - x0, y1 - y0
            path = c.beginPath()
            for _ in range(op.copies):
                if op.radius:
                    path.roundRect(-w / 2, -t / 2, w, t, op.radius)
                else:
                    path.rect(-w / 2, -t / 2, w, t)
            c.drawPath(
                path,
                fill=int(bool(op.fill)),
                stroke=int(bool(op.stroke)),
                fillMode=1,  # non-zero winding, or a doubled rectangle would be a hole
            )
        elif op.kind == "line":
            c.setStrokeColorRGB(*op.color, alpha=op.alpha)
            c.setLineWidth(op.width)
            c.setLineCap(op.cap)
            path = c.beginPath()
            path.moveTo(op.points[0][0], h - op.points[0][1])
            for x, y in op.points[1:]:
                path.lineTo(x, h - y)
            c.drawPath(path, fill=0, stroke=1)
        elif op.kind == "picture":
            x0, y0, x1, y1 = op.box
            image = ImageReader(io.BytesIO(picture(op.look)))
            c.drawImage(image, x0, h - y1, x1 - x0, y1 - y0, mask="auto")
        c.restoreState()
    c.showPage()
    c.save()
    return out.getvalue()


def with_cairo(sheet):
    import cairocffi as cairo

    out = io.BytesIO()
    surface = cairo.PDFSurface(out, *sheet.size)
    c = cairo.Context(surface)
    options = cairo.FontOptions()
    options.set_hint_metrics(cairo.HINT_METRICS_OFF)
    options.set_hint_style(cairo.HINT_STYLE_NONE)
    c.set_font_options(options)
    for op in sheet.ops:
        c.save()
        if op.kind == "text":
            c.select_font_face(op.font)
            c.set_font_size(op.size)
            c.set_source_rgba(*op.color, op.alpha)
            c.move_to(op.x, op.y)
            c.show_text(op.s)
        elif op.kind == "rect":
            if op.blend:
                c.set_operator(getattr(cairo, f"OPERATOR_{op.blend.upper()}"))
            x0, y0, x1, y1 = op.box
            for _ in range(op.copies):
                if op.radius:
                    r, q = op.radius, 1.5707963267948966
                    c.new_sub_path()
                    c.arc(x1 - r, y0 + r, r, -q, 0)
                    c.arc(x1 - r, y1 - r, r, 0, q)
                    c.arc(x0 + r, y1 - r, r, q, 2 * q)
                    c.arc(x0 + r, y0 + r, r, 2 * q, 3 * q)
                    c.close_path()
                else:
                    c.move_to(*_corners(op.box, op.angle)[0])
                    for point in _corners(op.box, op.angle)[1:]:
                        c.line_to(*point)
                    c.close_path()
            if op.fill:
                c.set_source_rgba(*op.fill, op.alpha)
                c.fill_preserve()
            if op.stroke:
                c.set_source_rgba(*op.stroke, op.alpha)
                c.set_line_width(op.width)
                c.stroke_preserve()
            c.new_path()
        elif op.kind == "line":
            c.set_source_rgba(*op.color, op.alpha)
            c.set_line_width(op.width)
            c.set_line_cap(op.cap)
            c.new_path()  # drawing text leaves a starting point behind
            for point in op.points:
                c.line_to(*point)
            c.stroke()
        elif op.kind == "picture":
            x0, y0, x1, y1 = op.box
            image = cairo.ImageSurface.create_from_png(io.BytesIO(picture(op.look)))
            c.translate(x0, y0)
            c.scale((x1 - x0) / image.get_width(), (y1 - y0) / image.get_height())
            c.set_source_surface(image)
            c.paint()
        c.restore()
    surface.finish()
    return out.getvalue()


def with_fpdf2(sheet):
    from fpdf import FPDF

    pdf = FPDF(unit="pt", format=sheet.size)
    pdf.set_auto_page_break(False)
    pdf.add_page()
    known = set()

    def whole(color):
        return [round(v * 255) for v in color]

    for op in sheet.ops:
        if op.kind == "text":
            if op.font not in known:
                known.add(op.font)
                pdf.add_font(op.font, fname=FONTS[op.font])
            pdf.set_font(op.font, size=op.size)
            pdf.set_text_color(*whole(op.color))
            with pdf.local_context(
                fill_opacity=op.alpha, text_mode="INVISIBLE" if op.invisible else "FILL"
            ):
                pdf.text(op.x, op.y, op.s)
        elif op.kind == "rect":
            x0, y0, x1, y1 = op.box
            style = ("F" if op.fill else "") + ("D" if op.stroke else "")
            with (
                pdf.local_context(fill_opacity=op.alpha),
                pdf.rotation(-op.angle, (x0 + x1) / 2, (y0 + y1) / 2),
            ):
                if op.fill:
                    pdf.set_fill_color(*whole(op.fill))
                if op.stroke:
                    pdf.set_draw_color(*whole(op.stroke))
                    pdf.set_line_width(op.width)
                rounded = (
                    {"round_corners": True, "corner_radius": op.radius}
                    if op.radius
                    else {}
                )
                pdf.rect(x0, y0, x1 - x0, y1 - y0, style=style, **rounded)
        elif op.kind == "line":
            with pdf.local_context(stroke_opacity=op.alpha):
                pdf.set_draw_color(*whole(op.color))
                pdf.set_line_width(op.width)
                pdf._out(f"{op.cap} J")  # its own default sticks out at both ends
                pdf.polyline(op.points)
        elif op.kind == "picture":
            x0, y0, x1, y1 = op.box
            pdf.image(io.BytesIO(picture(op.look)), x0, y0, x1 - x0, y1 - y0)
    return bytes(pdf.output())


def with_pdflib(sheet, base=None):
    job = {
        "size": sheet.size,
        "fonts": {o.font: FONTS[o.font] for o in sheet.ops if o.kind == "text"},
        "pictures": {
            o.look: base64.b64encode(picture(o.look)).decode()
            for o in sheet.ops
            if o.kind == "picture"
        },
        "ops": [asdict(o) for o in sheet.ops],
        "base": base64.b64encode(base).decode() if base else None,
    }
    node = _node()
    node.stdin.write(json.dumps(job) + "\n")
    node.stdin.flush()
    line = node.stdout.readline()
    if not line:
        raise RuntimeError("pdf-lib stopped, see its message above")
    return base64.b64decode(line)


@lru_cache
def _node():
    """One long lived process, because starting node costs more than drawing."""
    script = Path(__file__).with_name("pdflib.cjs")
    return subprocess.Popen(
        ["node", script, CACHE / "node/node_modules"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )


def rgb(color):
    return " ".join(f"{v:.3f}" for v in color)


def with_raw(sheet):
    """Hand written content stream: standard Helvetica, text placed by one TJ per line."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=sheet.size)
    h = sheet.size[1]
    states, images, out = {}, {}, []

    def state(alpha, blend):
        key = (alpha, blend or "Normal")
        states.setdefault(key, f"G{len(states)}")
        return f"/{states[key]} gs"

    for op in sheet.ops:
        out.append("q")
        if op.kind == "text":
            # Advances of the sheet's font are kept by adjusting each character.
            parts = []
            for ch in op.s:
                raw = ch.encode("cp1252").hex()
                delta = stringWidth(ch, "Helvetica", 1000) - width(op.font, 1000, ch)
                parts.append(f"<{raw}> {delta:.1f}")
            out.append(state(op.alpha, None))
            out.append(f"{rgb(op.color)} rg")
            mode = 3 if op.invisible else 0
            out.append(f"BT /F0 {op.size} Tf {mode} Tr {op.x:.3f} {h - op.y:.3f} Td")
            out.append(f"[{' '.join(parts)}] TJ ET")
        elif op.kind == "rect":
            out.append(state(op.alpha, op.blend))
            if op.fill:
                out.append(f"{rgb(op.fill)} rg")
            if op.stroke:
                out.append(f"{rgb(op.stroke)} RG {op.width} w")
            for _ in range(op.copies):
                if op.angle:
                    pts = _corners(op.box, op.angle)
                    out.append(
                        " ".join(
                            f"{x:.3f} {h - y:.3f} {'l' if n else 'm'}"
                            for n, (x, y) in enumerate(pts)
                        )
                        + " h"
                    )
                else:
                    x0, y0, x1, y1 = op.box
                    out.append(f"{x0:.3f} {h - y1:.3f} {x1 - x0:.3f} {y1 - y0:.3f} re")
            out.append("B" if op.fill and op.stroke else "f" if op.fill else "S")
        elif op.kind == "line":
            out.append(state(op.alpha, None))
            out.append(f"{rgb(op.color)} RG {op.width} w {op.cap} J")
            for n, (x, y) in enumerate(op.points):
                out.append(f"{x:.3f} {h - y:.3f} {'l' if n else 'm'}")
            out.append("S")
        elif op.kind == "picture":
            im = Image.open(io.BytesIO(picture(op.look)))
            if op.look not in images:
                ref = pdf.make_stream(im.convert("RGB").tobytes())
                ref.Type, ref.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
                ref.Width, ref.Height = im.size
                ref.ColorSpace, ref.BitsPerComponent = pikepdf.Name.DeviceRGB, 8
                if im.mode == "RGBA":
                    mask = pdf.make_stream(im.getchannel("A").tobytes())
                    mask.Type, mask.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
                    mask.Width, mask.Height = im.size
                    mask.ColorSpace, mask.BitsPerComponent = pikepdf.Name.DeviceGray, 8
                    ref.SMask = mask
                images[op.look] = (f"I{len(images)}", ref)
            x0, y0, x1, y1 = op.box
            out.append(f"{x1 - x0:.3f} 0 0 {y1 - y0:.3f} {x0:.3f} {h - y1:.3f} cm")
            out.append(f"/{images[op.look][0]} Do")
        elif op.kind == "raw":
            out.append(op.code)
        out.append("Q")
    page.Contents = pdf.make_stream("\n".join(out).encode())
    page.Resources = pikepdf.Dictionary(
        Font=pikepdf.Dictionary(
            F0=pikepdf.Dictionary(
                Type=pikepdf.Name.Font,
                Subtype=pikepdf.Name.Type1,
                BaseFont=pikepdf.Name.Helvetica,
                Encoding=pikepdf.Name.WinAnsiEncoding,
            )
        ),
        ExtGState=pikepdf.Dictionary(
            {
                f"/{name}": pikepdf.Dictionary(ca=a, CA=a, BM=pikepdf.Name("/" + blend))
                for (a, blend), name in states.items()
            }
        ),
        XObject=pikepdf.Dictionary({f"/{name}": ref for name, ref in images.values()}),
    )
    return save(pdf)


@dataclass
class Raw:
    """Content stream operators, for the hand written backend only."""

    code: str
    kind: str = "raw"


BACKENDS = {
    "PyMuPDF": with_pymupdf,
    "ReportLab": with_reportlab,
    "Cairo": with_cairo,
    "fpdf2": with_fpdf2,
    "pdf-lib": with_pdflib,
    "hand written": with_raw,
}


def can_draw(name, sheet):
    """Whether a library can express everything on the sheet."""
    for op in sheet.ops:
        if op.kind == "raw" and name != "hand written":
            return False
        if (
            op.kind == "rect"
            and op.blend
            and name not in ("Cairo", "pdf-lib", "hand written")
        ):
            return False
        if op.kind == "rect" and op.copies > 1 and name in ("fpdf2", "pdf-lib"):
            return False
        if op.kind == "rect" and op.radius and name in ("hand written", "pdf-lib"):
            return False
        if op.kind == "line" and len(op.points) > 2 and name == "pdf-lib":
            return False  # it draws loose pieces with open corners
        if op.kind == "text" and op.font.startswith("Droid") and name == "pdf-lib":
            return False  # the whole font would have to go into every file
        if op.kind == "text" and op.invisible and name in ("Cairo", "pdf-lib"):
            return False
        if op.kind == "text" and name == "hand written":
            try:
                op.s.encode("cp1252")
            except UnicodeEncodeError:
                return False
    return True


def draw(name, sheet):
    data = BACKENDS[name](
        Sheet([o for o in sheet.ops if o.kind != "annot"], sheet.size),
    )
    return annotate(data, [o for o in sheet.ops if o.kind == "annot"])


# Finished files ------------------------------------------------------------


def save(pdf, **kw):
    out = io.BytesIO()
    pdf.save(out, deterministic_id=True, **kw)
    return out.getvalue()


def annotate(data, annots, page=0):
    if not annots:
        return data
    pdf = pikepdf.open(io.BytesIO(data))
    target = pdf.pages[page]
    left, _, _, top = (float(v) for v in target.mediabox)
    made = []
    for a in annots:
        x0, y0, x1, y1 = a.box
        rect = [left + x0, top - y1, left + x1, top - y0]
        quad = [rect[0], rect[3], rect[2], rect[3], rect[0], rect[1], rect[2], rect[1]]
        entry = pikepdf.Dictionary(
            Type=pikepdf.Name.Annot,
            Subtype=pikepdf.Name("/" + a.subtype),
            Rect=rect,
            C=list(a.color),
            CA=a.alpha,
            F=a.flags,
        )
        look = ["/G gs", f"{rgb(a.color)} rg {rgb(a.color)} RG"]
        if a.points:
            points = [(left + x, top - y) for x, y in a.points]
            flat = [v for p in points for v in p]
            if a.subtype == "Ink":
                entry.InkList = [flat]
            elif a.subtype == "Line":
                entry.L = flat
            else:
                entry.Vertices = flat
            entry.BS = pikepdf.Dictionary(W=a.width)
            look.append(f"{a.width} w 1 J")
            look += [
                f"{x:.3f} {y:.3f} {'l' if n else 'm'}"
                for n, (x, y) in enumerate(points)
            ]
            look.append("f" if a.subtype == "Polygon" else "S")
            if a.subtype == "Polygon":
                entry.IC = list(a.color)
        else:
            if a.subtype in ("Highlight", "Redact", "StrikeOut", "Underline"):
                entry.QuadPoints = quad
            if a.subtype in ("Square", "Redact", "FreeText"):
                entry.IC = list(a.color)
            w, h = rect[2] - rect[0], rect[3] - rect[1]
            if a.subtype in ("StrikeOut", "Underline"):
                at = rect[1] + (h * 0.4 if a.subtype == "StrikeOut" else 0.5)
                look.append(f"0.8 w {rect[0]} {at} m {rect[2]} {at} l S")
            else:
                look.append(f"{rect[0]:.3f} {rect[1]:.3f} {w:.3f} {h:.3f} re f")
        if a.subtype == "Redact":  # an unapplied mark shows only an outline
            look = [f"1 0 0 RG {rect[0]:.3f} {rect[1]:.3f} {w:.3f} {h:.3f} re S"]
        form = pdf.make_stream("\n".join(look).encode())
        form.Type, form.Subtype = pikepdf.Name.XObject, pikepdf.Name.Form
        form.BBox = rect
        form.Resources = pikepdf.Dictionary(
            ExtGState=pikepdf.Dictionary(
                G=pikepdf.Dictionary(
                    ca=a.alpha, CA=a.alpha, BM=pikepdf.Name("/" + (a.blend or "Normal"))
                )
            )
        )
        if a.blend:
            form.Group = pikepdf.Dictionary(S=pikepdf.Name.Transparency)
        entry.AP = pikepdf.Dictionary(N=form)
        made.append(pdf.make_indirect(entry))
    if "/Annots" not in target:
        target.Annots = pdf.make_indirect(pikepdf.Array())
    target.Annots.extend(made)
    return save(pdf)


def stamp(data, marks, tool):
    """Put marks on an existing file, the way a separate editor would."""
    drawn = Sheet([o for o in marks.ops if o.kind != "annot"], marks.size)
    annots = [o for o in marks.ops if o.kind == "annot"]
    if drawn.ops:
        if tool == "PyMuPDF":
            data = with_pymupdf(drawn, base=data)
        elif tool == "pdf-lib":
            data = with_pdflib(drawn, base=data)
        else:
            pdf = pikepdf.open(io.BytesIO(data))
            over = pikepdf.open(io.BytesIO(BACKENDS[tool](drawn)))
            pdf.pages[0].add_overlay(over.pages[0])
            data = save(pdf)
    return annotate(data, annots)


def rotate(data, angle):
    pdf = pikepdf.open(io.BytesIO(data))
    for page in pdf.pages:
        page.rotate(angle, relative=False)
    return save(pdf)


def crop(data, left, top, right, bottom):
    pdf = pikepdf.open(io.BytesIO(data))
    for page in pdf.pages:
        x0, y0, x1, y1 = (float(v) for v in page.mediabox)
        page.CropBox = [x0 + left, y0 + bottom, x1 - right, y1 - top]
    return save(pdf)


def nest(data, depth=2):
    """Move the page content into form objects inside form objects."""
    pdf = pikepdf.open(io.BytesIO(data))
    page = pdf.pages[0]
    page.contents_coalesce()
    content, resources = page.Contents.read_bytes(), page.Resources
    for _ in range(depth):
        form = pdf.make_stream(content)
        form.Type, form.Subtype = pikepdf.Name.XObject, pikepdf.Name.Form
        form.BBox, form.Resources = page.mediabox, resources
        resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Fm0=form))
        content = b"q /Fm0 Do Q"
    page.Contents = pdf.make_stream(content)
    page.Resources = resources
    return save(pdf)


def join(*files):
    pdf = pikepdf.new()
    for data in files:
        pdf.pages.extend(pikepdf.open(io.BytesIO(data)).pages)
    return save(pdf, object_stream_mode=pikepdf.ObjectStreamMode.generate)


def rewrite(data, tool, tmp):
    work = Path(tempfile.mkdtemp(dir=tmp))
    src, dst = work / "in.pdf", work / "out.pdf"
    src.write_bytes(data)
    command = {
        "Ghostscript": [
            "gs",
            "-q",
            "-dBATCH",
            "-dNOPAUSE",
            "-sDEVICE=pdfwrite",
            f"-o{dst}",
            src,
        ],
        "poppler cairo": ["pdftocairo", "-pdf", src, dst],
        "mutool": ["mutool", "clean", "-gggg", "-z", src, dst],
    }[tool]
    subprocess.run(command, check=True, capture_output=True)
    data = dst.read_bytes()
    shutil.rmtree(work)
    return data
