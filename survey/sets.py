"""The generated sets: seed, module with sheets, module with typeset documents."""

import hashlib
from pathlib import Path

SETS = {
    "tuning": (20261, "layouts", "papers"),
    "holdout": (70919, "holdout", "holdout"),
    "final": (418803, "final", "final"),
}
FROZEN = "f132ea75415de74eef1983aa1e1bf9057c829bb89b3acaa692152932ec96eb35"
"""Hash of the final set's expected answers, taken before any engine ran on it."""


LOCKED = "4310c61b6bf5ea6f95d554ded2813d88a487540990830fbe51c8e2295865a89b"
"""Seal of the locked set: files, answers, kinds. Built by locked_make.py."""


def fingerprint(name):
    """Changes when anything that shapes the set changes."""
    here = Path(__file__).parent
    names = {"build", "docs", "draw", "page", "place", "layouts", "papers"}
    files = [here / f"{n}.py" for n in sorted(names | set(SETS[name][1:]))]
    files.append(here / "pdflib.cjs")
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()
