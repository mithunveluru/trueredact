"""Seals the expected answers of the final set, so they cannot move unnoticed.

    python -m survey.freeze     writes frozen.json next to the files, prints its hash

The printed hash goes into sets.py. From then on the runner compares.
"""

import hashlib
import json

from . import CACHE

KEYS = ("verdict", "accept", "text", "page", "place", "code")


def answers(cases):
    return {c["file"]: {k: c[k] for k in KEYS} for c in cases}


def digest(content):
    plain = json.dumps(content, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(plain.encode()).hexdigest()


def hashes(folder, cases):
    return {
        c["file"]: hashlib.sha256((folder / c["file"]).read_bytes()).hexdigest()
        for c in cases
    }


def freeze(folder):
    cases = json.loads((folder / "manifest.json").read_text())["cases"]
    frozen = {"answers": answers(cases), "files": hashes(folder, cases)}
    with (folder / "frozen.json").open("x") as out:  # never over an earlier one
        json.dump(frozen, out, ensure_ascii=False, indent=1)
    return digest(frozen)


def sealed_cases(folder, seal):
    """The cases of the locked set. Stops when an answer or a file has changed."""
    cases = json.loads((folder / "manifest.json").read_text())["cases"]
    if digest(cases) != seal:
        raise SystemExit(
            "The answers of the locked set do not match their seal. Stopped."
        )
    if {c["file"]: c.get("sha256") for c in cases} != hashes(folder, cases):
        raise SystemExit("Files of the locked set changed after the freeze. Stopped.")
    return cases


def frozen_cases(folder, cases, sealed):
    """The cases with the answers as first frozen. Stops when the seal is broken."""
    path = folder / "frozen.json"
    if not path.exists():
        raise SystemExit(
            "The final set has no frozen answers. It cannot give a number."
        )
    frozen = json.loads(path.read_text())
    if digest(frozen) != sealed:
        raise SystemExit("The frozen answers do not match their hash. Stopped.")
    if frozen["files"] != hashes(folder, cases):
        raise SystemExit("Files of the final set changed after the freeze. Stopped.")
    return [c | frozen["answers"][c["file"]] for c in cases]


if __name__ == "__main__":
    print(freeze(CACHE / "final"))
