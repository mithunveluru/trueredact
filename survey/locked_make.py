"""Builds the locked set, checks every answer without TrueRedact, and freezes it.

If you work on the detection engine, do not read this module.

    python -m survey.locked_make             build into the cache
    python -m survey.locked_make --wrong     hand the check wrong answers, count what it notices
    python -m survey.locked_make --freeze    hash files and answers, print the seal

It needs a Python with pypdf 6, reportlab 5, fpdf2, fontTools, Pillow, pycairo and
the Pango library, the node packages of the older sets, and the programs named in PROGRAMS.
Nothing here imports TrueRedact.
"""

import argparse
import copy
import hashlib
import io
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter

from . import CACHE, locked, rawtext
from . import locked_draw as draw
from .freeze import digest
from .locked_draw import BLACK, Par, Run, Show
from .locked_words import SHAPED
from .place import displayed, flat

SEED = 907_152_33
FOLDER = CACHE / "locked"
TMP = Path(os.environ.get("TMPDIR", "/tmp"))
WORKERS = 3
FULL, ONLY, REST, ALL = Show(), Show(True, False, False), Show(False, True, False), Show(full=False)  # fmt: skip
WITHOUT, NO_REST, BARE = Show(False), Show(True, False), Show(False, False)
"""States of a page. ONLY, REST and ALL are black text on white paper without covers."""


def room():
    """Stops before the disk gets full."""
    while shutil.disk_usage(TMP).free < 60 * 1024 * 1024:
        print("less than 60 MB free, waiting", flush=True)
        time.sleep(30)


# Programs ------------------------------------------------------------------


def _run(command, folder, wanted):
    env = {**os.environ, "SOURCE_DATE_EPOCH": "0", "FORCE_SOURCE_DATE": "1"}
    done = subprocess.run(command, cwd=folder, env=env, capture_output=True, timeout=300, check=False)  # fmt: skip
    if not (folder / wanted).exists():
        text = (done.stdout + done.stderr).decode(errors="replace")
        raise RuntimeError(f"{command[0]}: {text[-1200:]}")
    return (folder / wanted).read_bytes()


def _each(make):
    """One run of the program per page state, a few at a time."""

    def run(jobs):
        def one(job):
            room()
            with tempfile.TemporaryDirectory(dir=TMP) as folder:
                return make(*job, Path(folder))

        with ThreadPoolExecutor(WORKERS) as pool:
            return list(pool.map(one, jobs))

    return run


def _chrome(doc, show, folder):
    (folder / "a.html").write_text(draw.with_html(doc, show), encoding="utf-8")
    return _run(["google-chrome", "--headless=new", "--disable-gpu", "--no-first-run",
                 "--disable-background-networking", "--disable-component-update",
                 f"--user-data-dir={folder}/profile", "--no-pdf-header-footer",
                 "--print-to-pdf=a.pdf", (folder / "a.html").as_uri()], folder, "a.pdf")  # fmt: skip


def _tex(engine):
    def make(doc, show, folder):
        source = draw.with_tex(doc, show, engine, folder)
        (folder / "a.tex").write_text(source, encoding="utf-8")
        data = _run([engine, "-interaction=nonstopmode", "a.tex"], folder, "a.pdf")
        log = (folder / "a.log").read_text(errors="replace")
        found = re.search(r"^! .*|Missing character.*", log, re.MULTILINE)
        if found:
            raise RuntimeError(f"{engine}: {found[0]}")
        return data

    return make


def _groff(doc, show, folder):
    (folder / "a.tr").write_text(draw.with_groff(doc, show))
    w, h = doc.paper
    steps = (
        f"groff -Tps -P-p{h / 72:.3f}i,{w / 72:.3f}i a.tr > a.ps && "
        f"ps2pdf -dDEVICEWIDTHPOINTS={w} -dDEVICEHEIGHTPOINTS={h} -dFIXEDMEDIA a.ps a.pdf"
    )
    return _run(["sh", "-c", steps], folder, "a.pdf")


def _office(source, suffix):
    def run(jobs):
        room()
        with tempfile.TemporaryDirectory(dir=TMP) as tmp:
            tmp, out = Path(tmp), []
            for n, (doc, show) in enumerate(jobs):
                (tmp / f"{n}{suffix}").write_text(source(doc, show), encoding="utf-8")
            for start in range(0, len(jobs), 40):
                names = [f"{n}{suffix}" for n in range(start, min(start + 40, len(jobs)))]  # fmt: skip
                subprocess.run(
                    ["soffice", f"-env:UserInstallation=file://{tmp}/profile", "--headless",
                     "--convert-to", "pdf", "--outdir", tmp / "out", *names],
                    cwd=tmp, check=True, capture_output=True, timeout=900,
                )  # fmt: skip
                for name in names:
                    path = tmp / "out" / (name.split(".")[0] + ".pdf")
                    out.append(path.read_bytes())
                    path.unlink()
                    (tmp / name).unlink()
            return out

    return run


PROGRAMS = {
    "Chrome": _each(_chrome),
    "pdfTeX": _each(_tex("pdflatex")),
    "XeTeX": _each(_tex("xelatex")),
    "LuaTeX": _each(_tex("lualatex")),
    "groff": _each(_groff),
    "LibreOffice Writer": _office(draw.with_writer, ".fodt"),
    "LibreOffice Draw": _office(draw.with_canvas("drawing"), ".fodg"),
    "LibreOffice Impress": _office(draw.with_canvas("presentation"), ".fodp"),
    "LibreOffice Calc": _office(draw.with_calc, ".fods"),
}
LIBRARIES = {
    "Cairo": draw.with_cairo,
    "ReportLab": draw.with_reportlab,
    "fpdf2": draw.with_fpdf2,
    "pdf-lib": draw.with_pdflib,
    "hand written": draw.with_hand,
}


def produce(jobs):
    """Finished files for (maker, doc, show), grouped so slow programs start seldom."""
    out = {}
    for maker in sorted({m for m, _, _ in jobs}):
        mine = [n for n, job in enumerate(jobs) if job[0] == maker]
        start = time.time()
        if maker in PROGRAMS:
            made = PROGRAMS[maker]([jobs[n][1:] for n in mine])
        else:
            made = [LIBRARIES[maker](*jobs[n][1:]) for n in mine]
        out |= dict(zip(mine, made, strict=True))
        print(f"  {maker}: {len(mine)} pages in {time.time() - start:.0f} s", flush=True)  # fmt: skip
    return [out[n] for n in range(len(jobs))]


# Work on finished files ----------------------------------------------------


def _reader(data):
    import pypdf

    return pypdf.PdfReader(io.BytesIO(data))


def _save(writer):
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def overlay(data, ops, show, doc, page):
    """A second page drawn by ReportLab and laid over the first, by pypdf."""
    import pypdf
    from reportlab.pdfgen.canvas import Canvas

    reader = _reader(data)
    w, h = (float(v) for v in reader.pages[page - 1].mediabox[2:])
    font = "Droid Sans Fallback" if doc.lang in ("zh", "ja") else "DejaVu Sans"
    lines = [
        draw.Line(o.x, o.y, [Run(draw.fitted(font, o.s), o.hide)], o.size, o.color, o.angle, o.alpha)
        if o.kind == "put" else o
        for o in ops
    ]  # fmt: skip
    out = io.BytesIO()
    canvas = Canvas(out, pagesize=(w, h), invariant=1, pageCompression=1)
    draw.rl_page(canvas, lines, show, font, h)
    canvas.showPage()
    canvas.save()
    writer = pypdf.PdfWriter(clone_from=reader)
    writer.pages[page - 1].merge_page(_reader(out.getvalue()).pages[0])
    return _save(writer)


def with_pdflib(data, ops, show, doc, page):
    lines = [draw.Line(o.x, o.y, [Run(o.s, o.hide)], o.size, o.color, o.angle, o.alpha) if o.kind == "put" else o for o in ops]  # fmt: skip
    jobs = list(draw._js_ops(lines, show, "DejaVu Sans"))
    if not jobs:
        return data
    return draw._ask_node({"base": __import__("base64").b64encode(data).decode(), "at": page - 1, "pages": [jobs]})  # fmt: skip


MUPDF = """
import json, sys, pymupdf
job = json.load(sys.stdin)
doc = pymupdf.open(job["path"])
page = doc[job["page"] - 1]
for box, fill in job["boxes"]:
    if job["apply"]:
        page.add_redact_annot(pymupdf.Rect(box), fill=fill)
    else:
        page.draw_rect(pymupdf.Rect(box), color=None, fill=fill, width=0)
if job["apply"]:
    page.apply_redactions()
doc.save(job["to"], garbage=3, deflate=True)
"""


def with_pymupdf(data, ops, page, apply):
    python = Path(__file__).resolve().parents[1] / ".venv/bin/python"
    with tempfile.TemporaryDirectory(dir=TMP) as folder:
        path = Path(folder) / "a.pdf"
        path.write_bytes(data)
        job = {"path": str(path), "to": f"{folder}/b.pdf", "page": page, "apply": apply,
               "boxes": [(o.box, o.fill) for o in ops if o.kind == "box"]}  # fmt: skip
        subprocess.run([python, "-c", MUPDF], input=json.dumps(job), text=True, check=True)  # fmt: skip
        return Path(folder, "b.pdf").read_bytes()


def as_note(o):
    """What a box or a pen line becomes when a reader program draws it as a comment."""
    if o.kind == "box":
        return locked.Note("Square", o.box, o.fill)
    return o


def annotate(data, notes, show, page):
    """Comments with their own look, added at the end of the file as readers do it."""
    import pypdf
    from pypdf.generic import (
        ArrayObject,
        DecodedStreamObject,
        DictionaryObject,
        FloatObject,
        NameObject,
        NumberObject,
        TextStringObject,
    )

    name, num = NameObject, FloatObject
    many = lambda values: ArrayObject(num(round(v, 2)) for v in values)
    writer = pypdf.PdfWriter(io.BytesIO(data), incremental=True)
    target = writer.pages[page - 1]
    high = float(target.mediabox[3])
    helv = DictionaryObject({name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"), name("/BaseFont"): name("/Helvetica")})  # fmt: skip
    if "/Annots" not in target:
        target[name("/Annots")] = ArrayObject()
    for a in notes:
        x0, y0, x1, y1 = a.box
        rect = [x0, high - y1, x1, high - y0]
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        entry = DictionaryObject({
            name("/Type"): name("/Annot"), name("/Subtype"): name("/" + a.subtype),
            name("/Rect"): many(rect), name("/F"): NumberObject(4),
            name("/C"): many(a.color), name("/CA"): num(a.alpha),
        })  # fmt: skip
        look = ["/G gs", f"{draw._rgb(a.color)} rg {draw._rgb(a.color)} RG"]
        fill = f"{rect[0]:.2f} {rect[1]:.2f} {w:.2f} {h:.2f} re f"
        spots = [(x, high - y) for x, y in a.points or []]
        line = " ".join(f"{x:.2f} {y:.2f} {'l' if n else 'm'}" for n, (x, y) in enumerate(spots))  # fmt: skip
        flat_spots = [v for p in spots for v in p]
        if a.subtype in ("Highlight", "Underline", "StrikeOut"):
            entry[name("/QuadPoints")] = many([rect[0], rect[3], rect[2], rect[3], rect[0], rect[1], rect[2], rect[1]])  # fmt: skip
            at = rect[1] + (0.45 * h if a.subtype == "StrikeOut" else 1)
            look.append(fill if a.subtype == "Highlight" else f"1 w {rect[0]:.2f} {at:.2f} m {rect[2]:.2f} {at:.2f} l S")  # fmt: skip
        elif a.subtype == "Redact":
            entry[name("/IC")] = many(BLACK)
            look.append(f"1 w {rect[0]:.2f} {rect[1]:.2f} {w:.2f} {h:.2f} re S")
        elif a.subtype in ("Ink", "Line"):
            key, value = ("/InkList", ArrayObject([many(flat_spots)])) if a.subtype == "Ink" else ("/L", many(flat_spots))  # fmt: skip
            entry[name(key)] = value
            entry[name("/BS")] = DictionaryObject({name("/W"): num(round(a.width, 2))})
            cap = 1 if a.subtype == "Ink" else 0
            look.append(f"{a.width:.2f} w {cap} J 1 j {line} S")
        else:
            if a.subtype == "Polygon":
                entry[name("/Vertices")] = many(flat_spots)
            entry[name("/IC")] = many(a.color)
            entry[name("/BS")] = DictionaryObject({name("/W"): num(0)})
            look.append(fill)
        if a.subtype == "FreeText":
            entry[name("/DA")] = TextStringObject("/Helv 8 Tf 0 g")
        if a.text:
            entry[name("/Contents")] = TextStringObject(a.text[0].s)
            for t in a.text:
                if show.rest:
                    look.append(f"BT {draw._rgb(t.color)} rg /Helv {t.size:.2f} Tf {t.x:.2f} {high - t.y:.2f} Td ({t.s}) Tj ET")  # fmt: skip
        form = DecodedStreamObject()
        form.set_data("\n".join(look).encode())
        form.update({
            name("/Type"): name("/XObject"), name("/Subtype"): name("/Form"), name("/BBox"): many(rect),
            name("/Resources"): DictionaryObject({
                name("/Font"): DictionaryObject({name("/Helv"): helv}),
                name("/ExtGState"): DictionaryObject({name("/G"): DictionaryObject({
                    name("/ca"): num(a.alpha), name("/CA"): num(a.alpha),
                    name("/BM"): name("/" + (a.blend or "Normal")),
                })}),
            }),
        })  # fmt: skip
        entry[name("/AP")] = DictionaryObject({name("/N"): writer._add_object(form)})
        target[name("/Annots")].append(writer._add_object(entry))
    return _save(writer)


def stamp(data, case, ops, show):
    """The cover, drawn on the finished file by another program."""
    if case.tool == "annotation":
        notes = [as_note(o) for o in ops]
        notes = [replace(n, box=n.box) for n in notes]
        return annotate(data, notes, show, case.page) if show.full and notes else data
    if case.tool == "apply":
        if show.full:
            data = with_pymupdf(data, ops, case.page, True)
        return overlay(data, [o for o in ops if o.kind == "put"], show, case.doc, case.page)  # fmt: skip
    if case.tool == "PyMuPDF":
        return with_pymupdf(data, ops, case.page, False) if show.full else data
    put = overlay if case.tool == "ReportLab" else with_pdflib
    return put(data, ops, show, case.doc, case.page)


def change(data, case, show, answer=False):
    """Turning, cropping, a switched off layer, damage."""
    import pypdf
    from pypdf.generic import (
        ArrayObject,
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
        RectangleObject,
        TextStringObject,
    )

    for step in case.after:
        if step[0] == "damage":
            if show.full and not answer:
                data = damage(data, case.page)
            continue
        writer = pypdf.PdfWriter(clone_from=_reader(data))
        page = writer.pages[case.page - 1]
        if step[0] == "turn":
            page.rotate(step[1])
        elif step[0] == "crop":
            left, top, right, bottom = step[1]
            x0, y0, x1, y1 = (float(v) for v in page.mediabox)
            page.cropbox = RectangleObject([x0 + left, y0 + bottom, x1 - right, y1 - top])  # fmt: skip
        elif step[0] == "layer" and show.full:
            put = step[1]
            words = io.BytesIO()
            from reportlab.pdfgen.canvas import Canvas

            canvas = Canvas(words, pagesize=A4, invariant=1, pageCompression=1)
            line = draw.Line(put.x, put.y, [Run(put.s)], put.size)
            font = "Droid Sans Fallback" if case.doc.lang in ("zh", "ja") else "DejaVu Sans"  # fmt: skip
            draw.rl_page(canvas, [line], show, font, A4[1])
            canvas.showPage()
            canvas.save()
            over = _reader(words.getvalue()).pages[0]
            group = writer._add_object(DictionaryObject({NameObject("/Type"): NameObject("/OCG"), NameObject("/Name"): TextStringObject("Internal")}))  # fmt: skip
            form = DecodedStreamObject()
            form.set_data(over.get_contents().get_data())
            form.update({
                NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
                NameObject("/BBox"): RectangleObject([0, 0, *A4]), NameObject("/OC"): group,
                NameObject("/Resources"): over["/Resources"].clone(writer),
            })  # fmt: skip
            res = page["/Resources"].get_object()
            if "/XObject" not in res:
                res[NameObject("/XObject")] = DictionaryObject()
            res["/XObject"].get_object()[NameObject("/Internal")] = writer._add_object(form.flate_encode())  # fmt: skip
            start, tail = DecodedStreamObject(), DecodedStreamObject()
            start.set_data(b"q\n")
            tail.set_data(b"\nQ q /Internal Do Q")
            old = page.raw_get("/Contents") if hasattr(page, "raw_get") else page["/Contents"]  # fmt: skip
            old = old.get_object() if isinstance(old.get_object(), ArrayObject) else [old]  # fmt: skip
            page[NameObject("/Contents")] = ArrayObject([writer._add_object(start), *old, writer._add_object(tail)])  # fmt: skip
            writer._root_object[NameObject("/OCProperties")] = DictionaryObject({
                NameObject("/OCGs"): ArrayObject([group]),
                NameObject("/D"): DictionaryObject({NameObject("/Order"): ArrayObject([group]),
                                                    NameObject("/ON"): ArrayObject(), NameObject("/OFF"): ArrayObject([group])}),
            })  # fmt: skip
        data = _save(writer)
    return data


A4 = draw.A4


def damage(data, page):
    """Overwrites the second half of the packed page content in place."""
    ref = _reader(data).pages[page - 1].raw_get("/Contents")
    found = re.search(rb"(?<!\d)%d 0 obj.*?stream\r?\n" % ref.idnum, data, re.DOTALL)
    end = data.index(b"endstream", found.end())
    half = found.end() + (end - found.end()) // 2
    return data[:half] + b"\xff" * (end - half - 2) + data[end - 2 :]


def rewrite(data, tool):
    with tempfile.TemporaryDirectory(dir=TMP) as folder:
        src, dst = Path(folder) / "a.pdf", Path(folder) / "b.pdf"
        src.write_bytes(data)
        steps = {
            "Ghostscript": [["gs", "-q", "-dBATCH", "-dNOPAUSE", "-dSAFER", "-sDEVICE=pdfwrite", f"-o{dst}", src]],
            "poppler": [["pdftocairo", "-pdf", src, dst]],
            "PostScript": [["pdftops", src, f"{folder}/a.ps"], ["ps2pdf", f"{folder}/a.ps", dst]],
        }[tool]  # fmt: skip
        for step in steps:
            subprocess.run(step, check=True, capture_output=True)
        return dst.read_bytes()


# Looking at pages ----------------------------------------------------------


def render(data, page, dpi, program="poppler"):
    if program == "poppler":
        command = ["pdftoppm", "-r", str(dpi), "-cropbox", "-f", str(page), "-l", str(page), "-"]  # fmt: skip
    else:
        with tempfile.NamedTemporaryFile(dir=TMP, suffix=".pdf") as src:
            src.write(data)
            src.flush()
            out = subprocess.run(
                ["gs", "-q", "-dBATCH", "-dNOPAUSE", "-dSAFER", "-dUseCropBox", f"-r{dpi}", "-sDEVICE=ppmraw",
                 "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4", f"-dFirstPage={page}", f"-dLastPage={page}",
                 "-sOutputFile=%stdout", "-sstdout=%stderr", src.name],
                capture_output=True, check=True,
            ).stdout  # fmt: skip
        return Image.open(io.BytesIO(out)).convert("RGB")
    out = subprocess.run(command, input=data, capture_output=True, check=True).stdout
    return Image.open(io.BytesIO(out)).convert("RGB")


def spread(one, other):
    """Largest difference of the three colours, as a grey picture."""
    if one.size != other.size:
        other = other.resize(one.size)
    r, g, b = ImageChops.difference(one, other).split()
    return ImageChops.lighter(ImageChops.lighter(r, g), b)


def mask(im, low, high=255):
    return im.point([255 if low <= v <= high else 0 for v in range(256)])


def dots(im):
    return im.histogram()[255]


def runs_of(line, gap):
    """Stretches of a projection, joined across small gaps."""
    out = []
    for n, on in enumerate(line):
        if not on:
            continue
        if out and n - out[-1][1] <= gap:
            out[-1][1] = n + 1
        else:
            out.append([n, n + 1])
    return out


def lines_of(ink, size, dpi, split=1.2):
    """Boxes in points around the ink, one for each piece of a line."""
    zoom, found = dpi / 72, []
    for y0, y1 in runs_of(ink.getprojection()[1], 0.12 * size * zoom):
        band = ink.crop((0, y0, ink.width, y1))
        for x0, x1 in runs_of(band.getprojection()[0], split * size * zoom):
            part = band.crop((x0, 0, x1, y1 - y0)).getprojection()[1]
            top = part.index(1)
            low = len(part) - part[::-1].index(1)
            found.append(tuple(v / zoom for v in (x0, y0 + top, x1, y0 + low)))
    # An accent far above its letter belongs to the line below it.
    out = []
    for box in found:
        last = out[-1] if out else None
        near = last and box[1] - last[3] < 0.3 * size and last[3] - last[1] < 0.35 * size  # fmt: skip
        if near and min(last[2], box[2]) - max(last[0], box[0]) > 0:
            out[-1] = locked.whole([last, box])
        else:
            out.append(box)
    return out


# Checking the answer -------------------------------------------------------


def texts(doc):
    """All text of the document as (words, hidden, page)."""
    for n, page in enumerate(doc.pages, 1):
        for o in page.under:
            if o.kind == "put":
                yield o.s, o.hide, n
        for block in page.flow:
            cells = [block] if isinstance(block, Par) else [c for row in block.rows for c in row]  # fmt: skip
            for c in cells:
                for r in c.runs:
                    yield r.s, r.hide, n
        for o in page.over:
            if o.kind in ("put", "field"):
                yield (o.s if o.kind == "put" else o.value), o.hide, n


def spoken(data):
    out = subprocess.run(["pdftotext", "-raw", "-", "-"], input=data, capture_output=True, check=False).stdout  # fmt: skip
    return flat(out.decode(errors="replace"))


def look(case, made, program, dpi):
    """What is wrong with the answer, seen on rendered pages. Empty when it holds."""
    out = []
    see = lambda state: render(made[state], case.page, dpi, program)
    grey = lambda state: see(state).convert("L")
    scan = "scan" in case.kind
    shown = see("file")
    if case.code == "damaged":
        return out if dots(mask(spread(shown, see("whole")), 60)) else ["damage changes nothing"]  # fmt: skip
    if case.code == "no_text":
        return out if dots(mask(shown.convert("L"), 0, 120)) > 500 else ["empty page"]
    rest = mask(grey("rest"), 0, 90)
    effect = spread(shown, see("no rest"))
    seen = mask(effect, 26)
    near = seen.filter(ImageFilter.MaxFilter(5 if scan else 3))  # half a point of play
    lost = dots(ImageChops.subtract(rest, near))
    lined = case.kind == "cover beside text" or "Out comment" in case.why or "Underline" in case.why  # fmt: skip
    if lost > (0.15 * dots(rest) if scan else 0.02 * dots(rest) if lined else 4):
        spot = ImageChops.subtract(rest, seen).getbbox()
        out.append(f"{lost} dots of other text cannot be seen, near {spot}")
    if not case.has_mark or case.finished:
        return out
    marked = grey("only")
    if case.kind == "cropped off the page":
        return out + (["the cut text can be seen"] if dots(mask(marked, 0, 200)) else [])  # fmt: skip
    core, soft = mask(marked, 0, 90), mask(marked, 0, 225)
    if dots(core) < 20:
        return [*out, "no marked letters found"]
    effect = spread(shown, see("without"))
    if case.verdict == "leak" and case.kind != "unapplied mark" or case.code == "repeated":  # fmt: skip
        still = dots(ImageChops.multiply(soft, mask(effect, int(case.gone) + 1)))
        if still > 3:
            out.append(f"{still} dots of the hidden text can be seen")
    elif case.code == "partly_covered":
        shares = clusters(core, mask(effect, 26))
        whole = [s for s in shares if s < 0.06]
        clear = [s for s in shares if s > 0.94]
        if whole or len(clear) > 0.34 * len(shares) or not shares:
            out.append(f"{len(whole)} letters fully covered, {len(clear)} not at all, of {len(shares)}")  # fmt: skip
    else:
        gone = dots(ImageChops.subtract(core, mask(effect, 26)))
        if gone > (0.25 * dots(core) if lined else 12):
            out.append(f"{gone} dots of the marked text cannot be seen")
    return out


def clusters(core, seen):
    """For every letter or joined group: the share of its ink that can be seen."""
    shares = []
    x0, y0, x1, y1 = core.getbbox()
    core, seen = core.crop((x0, y0, x1, y1)), seen.crop((x0, y0, x1, y1))
    for a, b in runs_of(core.getprojection()[0], 0):
        part = core.crop((a, 0, b, core.height))
        both = ImageChops.multiply(part, seen.crop((a, 0, b, core.height)))
        if dots(part) > 12:
            shares.append(dots(both) / dots(part))
    return shares


def reading(case, data, ops):
    """Compares the text poppler and a plain byte reader find with what was put in."""
    out, notes = [], []
    put_in = [(s, h) for s, h, _ in texts(case.doc)]
    for o in ops:
        put_in += [(t.s, False) for t in ([o] if o.kind == "put" else getattr(o, "text", []))]  # fmt: skip
    hidden = [w for s, h in put_in if h for w in s.split()]
    page = spoken(data)
    thin = (
        case.maker == "pdfTeX" and case.lang == "pl"
    )  # accents are signs of their own
    if case.code == "damaged":
        return out, notes
    if case.code == "no_text":
        return (["there is text"] if page else []), notes
    if case.finished:
        raw = rawtext.everything(data)
        left = [w for w in hidden if flat(w) in page or rawtext.holds(raw, w)]
        out += [f"{w} is still in the file" for w in left]
        put_in = [(s, h) for s, h in put_in if not h]
    elif hidden:
        if not all(flat(w) in page for w in hidden):
            notes.append("text damaged for poppler")
        elif case.verdict == "leak" and not all(rawtext.holds(rawtext.everything(data), w) for w in hidden):  # fmt: skip
            notes.append("plain byte reader cannot read it")
    if case.verdict in ("leak", "uncertain") and hidden and case.code != "repeated":
        others = flat(" ".join(s for s, h in put_in if not h))
        parts = [s for s, h in put_in if h]
        out += [f"{s} is also readable elsewhere" for s in parts if flat(s) in others]
    if not (case.lang in SHAPED or case.repeats or case.rewrite or notes or thin):
        want = Counter(flat("".join(s for s, _ in put_in)))
        if case.code == "hidden_layer":
            want += Counter()  # poppler does not read a layer that is off
        got = Counter(page)
        if want != got:
            out.append(f"text differs, missing {dict(want - got)}, extra {dict(got - want)}"[:200])  # fmt: skip
    return out, notes


def check(job):
    """Everything against one case. Runs in its own process."""
    case, made, ops = job
    small = min([case.doc.size * b.size for p in case.doc.pages for b in p.flow if isinstance(b, Par)] or [10])  # fmt: skip
    dpi = 400 if small < 8 else 220
    out, notes = reading(case, made["file"], ops)
    for program in ("poppler", "Ghostscript"):
        if program == "Ghostscript" and case.code == "damaged":
            continue
        out += [f"{program}: {p}" for p in look(case, made, program, dpi if program == "poppler" else min(dpi, 300))]  # fmt: skip
    if case.kind == "unapplied mark" and b"/Redact" not in made["file"]:
        out.append("no mark in the file")
    if case.code == "hidden_layer" and not rawtext.holds(rawtext.everything(made["file"]), case.after[0][1].s.split()[-1]):  # fmt: skip
        out.append("the layer is empty")
    return out, notes


# Building ------------------------------------------------------------------


def draft(entry, attempt=0):
    name, verdict, maker, lang, fn, seed = entry
    rng = random.Random(f"{seed}/{attempt}")
    case = fn(rng, lang, maker)
    if case.verdict != verdict:
        raise ValueError(name)
    case.kind, case.maker, case.lang = name, maker, case.doc.lang
    fit(case.doc)
    case.has_mark = any(h for _, h, _ in texts(case.doc))
    calm = case.tool != "annotation" and not case.after and name not in ("form field", "form", "note on top")  # fmt: skip
    if calm and rng.random() < 0.19 and "scan" not in name:
        case.rewrite = rng.choice(["Ghostscript", "Ghostscript", "poppler", "PostScript"])  # fmt: skip
    return case


def fit(doc, ops=()):
    """Swaps signs that the font of the document does not have."""
    puts = [o for p in doc.pages for o in (*p.under, *p.over)] + list(ops)
    for page in doc.pages:
        for block in page.flow:
            cells = [block] if isinstance(block, Par) else [c for row in block.rows for c in row]  # fmt: skip
            puts += [r for c in cells for r in c.runs]
    for o in puts:
        if hasattr(o, "s"):
            o.s = draw.fitted(doc.font, o.s)


def finish(case, data, show, ops):
    if ops and case.tool != "native":
        data = stamp(data, case, ops, show)
    if case.rewrite:
        data = rewrite(data, case.rewrite)
    return change(data, case, show)


def build(cases):
    """Finished files in every state the check needs, with the cover ops and places."""
    marked = [c for c in cases if c.has_mark]
    first = produce([(c.maker, c.doc, ONLY) for c in marked])
    places = {}
    for case, data in zip(marked, first, strict=True):
        im = render(data, case.page, 216).convert("L")
        size = case.doc.size
        where = lines_of(mask(im, 0, 200), size, 216)
        places[id(case)] = (where, data)
    jobs, plans = [], []
    for case in cases:
        where, only = places.get(id(case), ([], None))
        ops = case.cover(where) if case.cover and where else []
        doc = case.doc
        fit(doc, ops)
        if ops and case.tool == "native":
            doc = copy.deepcopy(doc)
            doc.pages[case.page - 1].over += ops
        states = {"file": WITHOUT if case.finished else FULL, "rest": REST if case.has_mark and case.verdict != "clean" or case.finished else ALL,
                  "no rest": NO_REST if not case.finished else BARE}  # fmt: skip
        if case.verdict == "clean" and not case.finished:
            states["no rest"] = BARE
        if case.tool == "apply":
            states["file"] = FULL
        if case.has_mark and not case.finished:
            states["without"] = WITHOUT
        plans.append((case, where, only, ops, list(states)))
        jobs += [(case.maker, doc, show) for show in states.values()]
        case.states, case.ops = states, ops
    made, files = produce(jobs), []
    for case, where, only, ops, names in plans:
        mine = {}
        for name in names:
            mine[name] = finish(case, made.pop(0), case.states[name], ops)
        if only and not case.finished:
            mine["only"] = change(only, case, ONLY)
        if case.code == "damaged":
            mine["whole"] = made_whole(case)
        files.append((case, mine, ops, where))
    return files


def made_whole(case):
    return produce([(case.maker, case.doc, FULL)])[0]


def answer(case, where):
    """The entry for the list of cases, except its file name and checks."""
    crop, angle = (0, 0, 0, 0), 0
    for step in case.after:
        if step[0] == "turn":
            angle = step[1]
        elif step[0] == "crop":
            crop = step[1]
    leak = case.verdict == "leak"
    hidden = " ".join(s.strip() for s, h, _ in texts(case.doc) if h)
    why = case.why + ("" if case.tool in ("native", "apply") else f"; cover added by {case.tool}")  # fmt: skip
    return {
        "set": "locked", "producer": case.maker, "style": case.kind, "page": case.page,
        "verdict": case.verdict, "accept": [], "text": hidden if leak else None,
        "why": why + (f"; rewritten by {case.rewrite}" if case.rewrite else ""),
        "code": case.code, "script": case.lang, "tool": case.tool, "rewrite": case.rewrite,
        "place": [displayed(b, case.doc.paper, crop, angle) for b in where] if leak else [],
    }  # fmt: skip


def rounds(entries, tries, say=print):
    """Builds and checks. A page whose answer cannot be confirmed is drawn again."""
    todo, done = {n: e for n, e in enumerate(entries)}, {}
    for attempt in range(tries):
        cases = {n: draft(e, attempt) for n, e in todo.items()}
        files = build(list(cases.values()))
        with ProcessPoolExecutor(WORKERS) as pool:
            verdicts = list(pool.map(check, [(slim(c), m, o) for c, m, o, _ in files]))
        failed = {}
        for n, (case, made, _, where), (wrong, notes) in zip(cases, files, verdicts, strict=True):  # fmt: skip
            if wrong:
                failed[n] = todo[n]
                say(f"  again {n} {case.maker} {case.lang} {case.kind} [{case.tool} {case.rewrite}]: {wrong}")  # fmt: skip
            if not wrong or attempt == tries - 1:
                done[n] = (case, made, where, wrong, notes, attempt)
        todo = failed
        say(f"round {attempt}: {len(files) - len(failed)} confirmed, {len(failed)} not")
        if not todo:
            break
    return [done[n] for n in sorted(done)]


def slim(case):
    """The case without functions, so another process can take it."""
    out = copy.copy(case)
    out.cover = None
    return out


def write(folder, made):
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    cases = []
    for n, (case, files, where, wrong, notes, attempt) in enumerate(made):
        slug = re.sub(r"\W+", "-", f"{case.kind} {case.maker} {case.lang}").lower()
        name = f"{n:04d}-{slug}.pdf"
        (folder / name).write_bytes(files["file"])
        cases.append({"file": name, **answer(case, where), "checks": wrong + notes, "attempt": attempt})  # fmt: skip
    text = json.dumps({"cases": cases}, ensure_ascii=False, indent=1)
    (folder / "manifest.json").write_text(text)
    return cases


def entries(only=None):
    out = locked.plan(random.Random(SEED))
    return [e for e in out if not only or e[0] in only]


# Wrong answers on purpose --------------------------------------------------


def falsify(case, way):
    """The same page with a wrong answer. None when this way does not fit."""
    wrong = copy.deepcopy(slim(case))
    if way == "verdict":
        if case.verdict == "leak" and case.kind not in ("cropped off the page", "unapplied mark"):  # fmt: skip
            wrong.verdict, wrong.kind = "clean", "turned round"
        elif case.verdict == "clean" and case.has_mark and not case.finished:
            wrong.verdict = "leak"
        elif case.code == "partly_covered":
            wrong.verdict, wrong.code = "leak", None
        else:
            return None
        return wrong
    for page in wrong.doc.pages:
        for block in page.flow:
            if not isinstance(block, Par):
                continue
            for a, b in zip(block.runs, block.runs[1:], strict=False):
                if way == "one more" and a.hide and b.s.strip():
                    n = len(b.s) - len(b.s.lstrip()) + 1
                    a.s, b.s = a.s + b.s[:n], b.s[n:]
                    return wrong
                if way == "one less" and a.hide and b.s.strip():
                    a.s, b.s = a.s[:-1], a.s[-1] + b.s
                    return wrong
    return None


def test_wrong(count):
    """Gives the check answers that are wrong in a known way."""
    pick = random.Random(5)
    chosen = pick.sample([e for e in entries() if e[1] == "leak" or e[0] in ("highlighted", "half covered letters", "cover beside text")], count)  # fmt: skip
    good = rounds(chosen, 3, say=lambda *_: None)
    noticed, asked = Counter(), Counter()
    for case, made, _, wrong, _, _ in good:
        if wrong:
            continue
        for way in ("verdict", "one more", "one less"):
            if way != "verdict" and (case.verdict != "leak" or case.lang in SHAPED or case.kind == "unapplied mark" or case.rewrite):  # fmt: skip
                continue
            other = falsify(case, way)
            if other is None:
                continue
            files, ops = dict(made), case.ops
            if way != "verdict":
                doc = copy.deepcopy(other.doc)
                if case.tool == "native":
                    doc.pages[case.page - 1].over += ops
                fit(doc, ops)
                states = {"only": ONLY, "rest": REST, "without": WITHOUT, "no rest": NO_REST}  # fmt: skip
                bare = {"only", "rest"}
                drawn = produce([(case.maker, other.doc if n in bare else doc, s) for n, s in states.items()])  # fmt: skip
                for (name, show), data in zip(states.items(), drawn, strict=True):
                    files[name] = change(data, case, show) if name in bare else finish(case, data, show, ops)  # fmt: skip
            asked[way] += 1
            found = [p for q in ("poppler", "Ghostscript") for p in look(other, files, q, 220)]  # fmt: skip
            noticed[way] += bool(found)
            if not found:
                print(f"  not noticed: {way}, {case.maker} {case.lang} {case.kind}, {case.why}")  # fmt: skip
    for way in asked:
        print(f"wrong answer, {way}: noticed {noticed[way]} of {asked[way]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", action="append", help="one kind, for trying things")
    parser.add_argument("--to", type=Path, default=FOLDER)
    parser.add_argument("--tries", type=int, default=6)
    parser.add_argument("--wrong", type=int, nargs="?", const=60)
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args()
    if args.freeze:
        print(freeze(args.to))
        return
    if args.wrong:
        test_wrong(args.wrong)
        return
    if (args.to / "frozen").exists():
        raise SystemExit("This set is frozen. It is not built again.")
    cases = write(args.to, rounds(entries(args.only), args.tries))
    print(f"{len(cases)} files, {sum(bool(c['checks']) for c in cases)} with a remark")


def freeze(folder):
    """Adds the hash of every file to the list and returns the seal of the whole list."""
    path = folder / "manifest.json"
    cases = json.loads(path.read_text())["cases"]
    for c in cases:
        c["sha256"] = hashlib.sha256((folder / c["file"]).read_bytes()).hexdigest()
    path.write_text(json.dumps({"cases": cases}, ensure_ascii=False, indent=1))
    (folder / "frozen").touch(exist_ok=False)
    return digest(cases)


if __name__ == "__main__":
    main()
