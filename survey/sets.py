"""The two generated sets: seed, module with sheets, module with typeset documents."""

import hashlib
from pathlib import Path

SETS = {
    "tuning": (20261, "layouts", "papers"),
    "holdout": (70919, "holdout", "holdout"),
}


def fingerprint(name):
    """Changes when anything that shapes the set changes."""
    here = Path(__file__).parent
    names = {"build", "docs", "draw", "page", "layouts", "papers", *SETS[name][1:]}
    files = [here / f"{n}.py" for n in sorted(names)] + [here / "pdflib.cjs"]
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()
