"""Builds the generated sets. Runs inside the survey's own environment."""

import argparse
import hashlib
import importlib
import io
import json
import random
import re
import shutil
import subprocess
import tempfile
import threading
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

from . import CACHE, docs, draw
from .sets import SETS, fingerprint

STAMPING = threading.Lock()  # pdf-lib answers one job at a time, PyMuPDF has no threads


def marks(kind, parts, size, rng, script):
    """Drawing operations over measured ink. Boxes keep clear of the neighbours."""
    ops, hidden = [], []
    tight = script in ("chinese", "japanese")
    for lines in parts.values():
        for x0, y0, x1, y1 in lines:
            px = 0.1 if tight else rng.uniform(0.04, 0.16) * size
            py = rng.uniform(0.05, 0.16) * size
            box = (x0 - px, y0 - py, x1 + px, y1 + py)
            mid = (y0 + y1) / 2
            hidden.append((x0, y0, x1, y1))
            if kind in ("black", "white", "applied"):
                ops.append(
                    draw.Rect(box, draw.WHITE if kind == "white" else draw.BLACK)
                )
            elif kind == "joint":
                cut = x0 + (x1 - x0) * rng.uniform(0.3, 0.7)
                ops.append(draw.Rect((box[0], box[1], cut + 0.4, box[3])))
                ops.append(draw.Rect((cut, box[1], box[2], box[3])))
            elif kind == "stroke":
                ops.append(
                    draw.Line([(box[0], mid), (box[2], mid)], round(box[3] - box[1], 2))
                )
            elif kind == "half":
                ops.append(draw.Rect((x0, mid, x1, box[3])))
            elif kind == "yellow":
                ops.append(draw.Rect(box, (1, 1, 0), blend="Multiply"))
            elif kind == "faint":
                ops.append(draw.Rect(box, (0.2, 0.6, 1), alpha=0.3))
            elif kind == "picture":
                ops.append(draw.Picture(box, "black"))
            elif kind == "redact":
                ops.append(draw.Annot("Redact", box))
            elif kind == "square":
                ops.append(draw.Annot("Square", box))
            elif kind == "highlight":
                ops.append(draw.Annot("Highlight", box, blend="Multiply"))
            elif kind == "yellow note":
                ops.append(draw.Annot("Highlight", box, (1, 1, 0), blend="Multiply"))
            else:
                raise ValueError(kind)
    return ops, hidden


def apply_redactions(data, ops):
    import pymupdf

    doc = pymupdf.open("pdf", data)
    for op in ops:
        doc[0].add_redact_annot(pymupdf.Rect(op.box), fill=(0, 0, 0))
    doc[0].apply_redactions()
    return doc.tobytes(garbage=3, deflate=True)


# Independent checks, with poppler ------------------------------------------


def flat(s):
    return re.sub(r"[\s\u00ad\u200b-\u200f]", "", unicodedata.normalize("NFKC", s))


def reading(data, text):
    """How well poppler, a second opinion, can read the hidden text from the file."""
    out = subprocess.run(
        ["pdftotext", "-raw", "-", "-"], input=data, capture_output=True, check=False
    ).stdout
    page, words = flat(out.decode(errors="replace")), [flat(w) for w in text.split()]
    if all(w in page for w in words):
        return "whole"
    return "damaged" if set("".join(words)) & set(page) else "absent"


def looks_hidden(data, boxes):
    """Whether every hidden area is one flat colour on the rendered page."""
    picture = subprocess.run(
        ["pdftoppm", "-r", "144", "-f", "1", "-l", "1", "-"],
        input=data, capture_output=True, check=True,
    ).stdout  # fmt: skip
    page = Image.open(io.BytesIO(picture)).convert("RGB")
    for x0, y0, x1, y1 in boxes:
        area = page.crop((int(x0 * 2 + 1), int(y0 * 2 + 1), int(x1 * 2), int(y1 * 2)))
        if any(high - low > 40 for low, high in area.getextrema()):
            return False
    return True


# Sets ----------------------------------------------------------------------


class Folder:
    def __init__(self, name):
        self.name, self.path = name, CACHE / name
        shutil.rmtree(self.path, ignore_errors=True)
        self.path.mkdir(parents=True)
        self.cases = []

    def add(self, data, plan, producer, page=1, extra="", hide=()):
        checks = []
        if plan.verdict == "leak":
            stored = reading(data, plan.text)
            if stored != "whole":
                checks.append(f"text {stored} for poppler")
            if hide and not looks_hidden(data, hide):
                checks.append("hidden area is not flat")
        if plan.verdict == "clean" and hide and looks_hidden(data, hide):
            checks.append("text cannot be seen")
        slug = re.sub(r"\W+", "-", f"{producer} {plan.style}").strip("-").lower()
        name = f"{len(self.cases):04d}-{slug}.pdf"
        (self.path / name).write_bytes(data)
        self.cases.append(
            {
                "file": name, "set": self.name, "producer": producer, "style": plan.style,
                "page": page, "verdict": plan.verdict, "accept": list(plan.accept),
                "text": plan.text, "why": plan.why + extra, "code": plan.code,
                "script": plan.script, "checks": checks,
            }
        )  # fmt: skip


def sheets(folder, module, rng):
    """Every layout, several times, by two libraries that can express it."""
    turn = 0
    names = list(draw.BACKENDS)
    for style, make, times in module.LAYOUTS:
        for n in range(times):
            plan = make(random.Random(rng.random()))
            plan.style = style
            able = [b for b in (plan.only or names) if draw.can_draw(b, plan.sheet)]
            for _ in range(min(2, len(able))):
                turn += 1
                backend = able[turn % len(able)]
                data = draw.draw(backend, plan.sheet)
                hide = plan.hide
                if plan.verdict == "leak" and hide and not looks_hidden(data, hide):
                    print(f"  not flat: {backend}, {style}")
                page, extra = 1, ""
                change = turn % 11
                if change == 1:
                    angle = rng.choice([90, 180, 270])
                    data, extra = draw.rotate(data, angle), f"; page turned by {angle}"
                elif change == 2:
                    data, extra = draw.crop(data, 30, 20, 10, 40), "; cropped page"
                elif change == 3:
                    data, extra = draw.nest(data), "; content in nested forms"
                elif change == 4 and "scan" not in style:
                    front = draw.Sheet()
                    front.text(60, 90, "Cover sheet", "Liberation Sans", 14)
                    data = draw.join(draw.draw("ReportLab", front), data)
                    page, extra = 2, "; second page"
                folder.add(data, plan, backend, page, extra)


def papers(folder, module, rng, tmp):
    """Typeset documents, in batches because some programs start slowly."""
    batches = defaultdict(list)
    for plan in module.papers(random.Random(rng.random())):
        batches[plan.producer].append(plan)
    jobs = [
        (name, plans, random.Random(rng.random()), tmp)
        for name, plans in batches.items()
    ]
    with ThreadPoolExecutor(3) as pool:
        for made in pool.map(lambda job: typeset(*job), jobs):
            for data, plan, extra, hide in made:
                folder.add(data, plan, plan.producer, extra=extra, hide=hide)


def typeset(producer, plans, rng, tmp):
    """One program's documents: coloured once to find the names, then for real."""
    source, run = docs.PRODUCERS[producer]

    def convert(sources):
        """Typeset pages are kept, so changing one layout does not repeat them all."""
        kept = CACHE / "typeset"
        kept.mkdir(exist_ok=True)
        paths = [
            kept / (hashlib.sha256(f"{producer}\n{s}".encode()).hexdigest() + ".pdf")
            if isinstance(s, str)
            else None
            for s in sources
        ]
        todo = [n for n, path in enumerate(paths) if not (path and path.exists())]
        fresh = {}
        if todo:
            with tempfile.TemporaryDirectory(dir=tmp) as work:
                fresh = dict(
                    zip(todo, run(work, [sources[n] for n in todo]), strict=True)
                )
        for n, data in fresh.items():
            if paths[n]:
                paths[n].write_bytes(data)
        return [
            fresh[n] if n in fresh else paths[n].read_bytes()
            for n in range(len(sources))
        ]

    measured = [p for p in plans if p.mark]
    probes = convert([source(p.doc, True, p.inline, []) for p in measured])
    ink = {}
    for plan, data in zip(measured, probes, strict=True):
        count = sum(
            not isinstance(r, str) for line in plan.doc.paragraphs for r in line
        )
        parts = docs.measure(data, count, plan.doc.size)
        ink[id(plan)] = marks(plan.mark, parts, plan.doc.size, rng, plan.script)
    sources = []
    for plan in plans:
        if plan.source:
            sources.append(plan.source)
            continue
        boxes = []
        if plan.mark and plan.tool == "native":
            boxes = [
                (op.box, "#ffffff" if op.fill == draw.WHITE else "#000000")
                for op in ink[id(plan)][0]
            ]
        sources.append(source(plan.doc, False, plan.inline, boxes))
    made = []
    for plan, data in zip(plans, convert(sources), strict=True):
        hide = ()
        if plan.mark:
            ops, hidden = ink[id(plan)]
            if plan.mark == "applied":
                with STAMPING:
                    data = apply_redactions(data, ops)
            elif plan.tool != "native":
                with STAMPING:
                    data = draw.stamp(data, draw.Sheet(ops, docs.A4), plan.tool)
            if plan.mark not in ("redact", "half", "applied"):
                hide = hidden
        extra = "" if plan.tool == "native" else f"; mark added with {plan.tool}"
        if plan.rewrite:
            data = draw.rewrite(data, plan.rewrite, tmp)
        made.append((data, plan, extra, hide))
    print(f"  {producer}: {len(plans)}", flush=True)
    return made


def rewrites(folder, tmp, every):
    """Some finished files again, after a trip through another program."""
    tools = ["Ghostscript", "poppler cairo", "mutool"]
    originals = [
        c
        for c in folder.cases
        if "annotation" not in c["style"] and "mark" not in c["style"]
    ]
    for n, case in enumerate(originals[::every]):
        tool = tools[n % len(tools)]
        data = draw.rewrite((folder.path / case["file"]).read_bytes(), tool, tmp)
        name = f"{len(folder.cases):04d}-{tool.replace(' ', '-').lower()}-{case['file'][5:]}"
        (folder.path / name).write_bytes(data)
        stored = reading(data, case["text"]) if case["verdict"] == "leak" else "whole"
        if stored == "absent":
            print(f"  left out, {tool} dropped the hidden text of a file")
            continue
        checks = [] if stored == "whole" else [f"text {stored} for poppler"]
        folder.cases.append(
            case | {"file": name, "producer": f"{tool} rewrite", "checks": checks,
                    "why": f"{case['why']}; rewritten from {case['producer']}"}
        )  # fmt: skip


def build(name):
    seed, sheet_module, paper_module = SETS[name]
    rng = random.Random(seed)
    folder = Folder(name)
    print(f"building {name}", flush=True)
    sheets(folder, importlib.import_module(f"survey.{sheet_module}"), rng)
    print(f"  sheets: {len(folder.cases)}", flush=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        papers(folder, importlib.import_module(f"survey.{paper_module}"), rng, tmp)
        rewrites(folder, tmp, 7 if name == "tuning" else 6)
    manifest = {"fingerprint": fingerprint(name), "cases": folder.cases}
    (folder.path / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1)
    )
    doubtful = [c for c in folder.cases if c["checks"]]
    print(f"  {len(folder.cases)} files, {len(doubtful)} not confirmed by poppler")
    if name == "tuning":
        for c in doubtful:
            print("   ", c["file"], c["checks"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("sets", nargs="+", choices=SETS)
    for each in parser.parse_args().sets:
        build(each)
