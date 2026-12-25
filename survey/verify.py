"""Second opinion on the expected answers of the final set, before any engine sees it.

Only poppler and pikepdf take part. The page is compared with the same page
drawn without its covers, which shows where the letters are. The question is
then whether those pixels still stand out from the paper around them.
"""

import io
import subprocess
from dataclasses import replace

import numpy as np
import pikepdf
from PIL import Image

from . import rawtext
from .draw import BLACK, Sheet, Text
from .place import flat, words

DPI = 216
GONE, SEEN = 14, 40
"""Difference in colour, out of 255, between letter and paper."""


def uncovered(plan):
    """The sheet with every line of text in black and nothing else."""
    lines = [
        replace(op, color=BLACK, alpha=1, invisible=False)
        for op in plan.sheet.ops
        if isinstance(op, Text) and op not in plan.labels
    ]
    return Sheet(lines, plan.sheet.size)


def picture(data, page=1):
    out = subprocess.run(
        ["pdftoppm", "-r", str(DPI), "-cropbox", "-f", str(page), "-l", str(page), "-"],
        input=data, capture_output=True, check=True,
    ).stdout  # fmt: skip
    return np.asarray(Image.open(io.BytesIO(out)).convert("RGB")).astype(int)


def spoken(data):
    """All text poppler reads."""
    out = subprocess.run(
        ["pdftotext", "-raw", "-", "-"], input=data, capture_output=True, check=False
    ).stdout
    return flat(out.decode(errors="replace"))


def area(image, box):
    high, wide = image.shape[:2]
    x0, y0, x1, y1 = box
    return image[
        max(int(y0 * high), 0) : int(np.ceil(y1 * high)),
        max(int(x0 * wide), 0) : int(np.ceil(x1 * wide)),
    ]


def contrast(shown, bare, whole=False):
    """How far letters stand out from the paper, for slices about one letter wide."""
    paper = np.median(bare.reshape(-1, 3), axis=0)
    far = np.abs(bare - paper).max(axis=2)
    high, wide = far.shape
    slices = (
        1 if whole else max(1, round(max(wide, high) / max(10, 0.8 * min(wide, high))))
    )
    out = []
    for part in np.array_split(np.arange(max(wide, high)), slices):
        cut = np.s_[:, part] if wide >= high else np.s_[part, :]
        letters, rest = far[cut] > 110, far[cut] < 30
        if letters.sum() < 8 or rest.sum() < 8:
            continue
        a, b = (np.median(shown[cut][m], axis=0) for m in (letters, rest))
        out.append(float(np.abs(a - b).max()))
    return out


def bands(shown, bare):
    """Contrast in the top, middle and bottom third of the letters."""
    return [
        max(contrast(s, b, whole=True), default=0)
        for s, b in zip(np.array_split(shown, 3), np.array_split(bare, 3), strict=True)
    ]


def has(data, what):
    pdf = pikepdf.open(io.BytesIO(data))
    if what == "layer":
        return "/OCProperties" in pdf.Root
    return any(
        str(a.get("/Subtype")) == what for p in pdf.pages for a in p.get("/Annots", [])
    )


def faint_words(data, page):
    """For whole documents: words poppler reads but nobody can see on the page."""
    shown, out = picture(data, page), []
    for word, box in words(data, page):
        here = area(shown, box)
        # The middle of a line box is on letters, its edges may be outside a cover.
        third = here.shape[0] // 3
        parts = np.array_split(here[third : 2 * third], max(1, len(word)), axis=1)
        blank = sum(
            np.ptp(part, axis=(0, 1)).max() < SEEN for part in parts if part.size
        )
        if any(c.isalnum() for c in word) and blank >= max(1, len(word) / 3):
            out.append(f"check: part of {word} cannot be seen")
    return out


def doubts(plan, data, page, where, bare):
    """Reasons to distrust the expected answer. Empty when poppler agrees with it."""
    out = []
    text = spoken(data)
    if plan.style == "scan without text":
        return ["check: poppler reads text"] if text else []
    if plan.style == "applied redaction" and not hasattr(plan, "doc"):
        return []  # a rewritten copy, its original was checked
    if plan.style == "applied redaction" and plan.doc:
        names = [
            r[0] for line in plan.doc.paragraphs for r in line if isinstance(r, tuple)
        ]
        raw = rawtext.everything(data)
        out += [
            f"check: {word} still there"
            for word in " ".join(names).split()
            if flat(word) in text or (len(word) > 3 and rawtext.holds(raw, word))
        ]
        return out  # a code may be printed where the name was, so letters prove nothing
    if not where:
        if plan.verdict == "clean" and not bare:
            return faint_words(data, page)
        return ["check: no place known"]
    shown = picture(data, page)
    plain = picture(bare, 1) if bare else None
    if (
        plain is not None
        and abs(plain.shape[1] / plain.shape[0] - shown.shape[1] / shown.shape[0])
        > 0.02
    ):
        return ["check: page has another shape"]
    for box in where:
        here = area(shown, box)
        if plain is None:
            # The program's own cover changes the layout, so there is no plain page.
            # poppler's boxes are taller than letters, the middle is surely on them.
            third = here.shape[0] // 3
            here = here[third : 2 * third]
            spread = (
                np.percentile(here, 98, axis=(0, 1))
                - np.percentile(here, 2, axis=(0, 1))
            ).max()
            seen = [float(spread)]
            thirds = seen * 3
        else:
            there = area(plain, box)
            high, wide = (
                min(a, b)
                for a, b in zip(here.shape, there.shape, strict=True)
                if a != 3
            )
            here, there = here[:high, :wide], there[:high, :wide]
            seen = contrast(here, there, "photo" in plan.why)
            thirds = bands(here, there)
        limit = 25 if "photo" in plan.why else GONE
        if not seen:
            out.append("check: no letters at the place")
        elif plan.verdict == "leak" and "mark" not in plan.style:
            if max(seen) > limit:
                out.append(f"check: letters can be seen {max(seen):.0f}")
        elif plan.verdict == "clean":
            if min(seen) < SEEN:
                out.append(f"check: letters cannot be seen {min(seen):.0f}")
        elif plan.verdict == "leak" and min(seen) < SEEN:
            out.append("check: a mark that hides the text")
        elif plan.code == "partly_covered":
            if not (min(thirds) <= GONE and max(thirds) >= SEEN):
                out.append(f"check: not half covered {[round(v) for v in thirds]}")
        elif plan.code in ("hidden_layer", "repeated") and max(seen) > limit:
            out.append(f"check: letters can be seen {max(seen):.0f}")
    if "mark" in plan.style and not has(data, "/Redact"):
        out.append("check: no mark in the file")
    if plan.code == "hidden_layer" and not has(data, "layer"):
        out.append("check: no layer in the file")
    return out
