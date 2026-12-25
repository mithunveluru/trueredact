"""Runs the engine over the files and compares its answers with the known ones."""

import json
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path

WORKERS = 3
LIMITS = {"max_pages": 2000, "max_bytes": 200 * 1024 * 1024}

# Outcome of one file, by what the right answer was.
EXACT, NEAR, WRONG = "exact", "near text", "wrong text"
HEDGED, MISSED = "only uncertain", "missed"
DAMAGED = "damaged in file"  # found, but poppler cannot read the right text from the file either
RIGHT, CAUTIOUS, ALARM = "right", "needless uncertain", "false alarm"
LEAK_ORDER = [EXACT, NEAR, DAMAGED, WRONG, HEDGED, MISSED]
REST_ORDER = [RIGHT, CAUTIOUS, ALARM, MISSED]


def use_source(path):
    if path:
        sys.path.insert(0, str(Path(path).resolve()))


def scan(path):
    """The engine's answer for one file, through the interface everything else uses."""
    from trueredact.session import EngineError, Session

    start = time.perf_counter()
    try:
        session = Session(Path(path).read_bytes(), **LIMITS)
    except EngineError as exc:
        return {"error": exc.code, "seconds": time.perf_counter() - start}
    try:
        for page in range(1, session.info()["page_count"] + 1):
            session.scan_page(page)
        return {"result": session.result(), "seconds": time.perf_counter() - start}
    finally:
        session.close()


def compare(found, wanted):
    """None when equal apart from whitespace runs, otherwise how close it is."""
    found, wanted = " ".join(found.split()), " ".join(wanted.split())
    if found == wanted:
        return EXACT, None
    a, b = (unicodedata.normalize("NFC", s) for s in (found, wanted))
    if a == b:
        return NEAR, "same after joining accents"
    a, b = (unicodedata.normalize("NFKC", s) for s in (found, wanted))
    if a == b:
        return NEAR, "same after opening ligatures"
    if re.sub(r"\s", "", a) == re.sub(r"\s", "", b):
        return NEAR, "spaces differ"
    if sorted(a.split()) == sorted(b.split()):
        return NEAR, "words in another order"
    if a[::-1] == b:
        return NEAR, "reversed"
    if SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.8:
        return NEAR, "a few letters differ"
    return WRONG, None


def judge(case, answer):
    if "error" in answer:
        return (
            "missed" if case["verdict"] == "leak" else CAUTIOUS
        ), f"error {answer['error']}"
    findings = answer["result"]["findings"]
    leaks = [f for f in findings if f["verdict"] == "leak"]
    here = [f for f in leaks if f["page"] == case["page"]]
    verdict = answer["result"]["verdict"]
    if case["verdict"] == "leak":
        if len(here) != len(leaks):
            return WRONG, "leak on the wrong page"
        if here:
            outcome, note = compare(" ".join(f["text"] for f in here), case["text"])
            if outcome != EXACT and any("text damaged" in c for c in case["checks"]):
                return DAMAGED, note
            return outcome, note
        return (HEDGED if verdict == "uncertain" else MISSED), None
    if verdict == case["verdict"] or verdict in case["accept"]:
        return RIGHT, None
    if verdict == "leak":
        return ALARM, None
    return (CAUTIOUS if verdict == "uncertain" else MISSED), None


def table(title, rows, order):
    print(f"\n{title}")
    wide = max([len(k) for k in rows] + [8])
    print(" " * wide, f"{'files':>6}", *(f"{o:>{max(len(o), 6)}}" for o in order))
    for key in sorted(rows):
        counts = rows[key]
        cells = (f"{counts[o] or '.':>{max(len(o), 6)}}" for o in order)
        print(f"{key:<{wide}}", f"{sum(counts.values()):>6}", *cells)


def pct(part, whole):
    return f"{part} of {whole} ({100 * part / whole:.1f}%)" if whole else "none"


def report(name, outcomes, seconds, show):
    """Prints a set. Without `show`, nothing that says which cases are hard."""
    leaks = [o for o in outcomes if o["case"]["verdict"] == "leak"]
    clean = [o for o in outcomes if o["case"]["verdict"] == "clean"]
    unsure = [o for o in outcomes if o["case"]["verdict"] == "uncertain"]
    count = {k: Counter(o["outcome"] for o in v) for k, v in
             (("leak", leaks), ("clean", clean), ("uncertain", unsure))}  # fmt: skip
    print(f"\n=== {name}: {len(outcomes)} files in {seconds:.0f} s")
    got = count["leak"]
    print(f"leaks           {len(leaks)}")
    print(f"  exact text      {pct(got[EXACT], len(leaks))}")
    print(f"  near text       {pct(got[NEAR], len(leaks))}")
    print(f"  damaged in file {pct(got[DAMAGED], len(leaks))}")
    print(f"  wrong text      {pct(got[WRONG], len(leaks))}")
    print(f"  only uncertain  {pct(got[HEDGED], len(leaks))}")
    print(f"  missed, clean   {pct(got[MISSED], len(leaks))}")
    got = count["clean"]
    print(f"clean           {len(clean)}")
    print(f"  false alarms    {pct(got[ALARM], len(clean))}")
    print(f"  uncertain       {pct(got[CAUTIOUS], len(clean))}")
    got = count["uncertain"]
    print(f"undecidable     {len(unsure)}")
    print(f"  uncertain       {pct(got[RIGHT], len(unsure))}")
    print(f"  called leak     {pct(got[ALARM], len(unsure))}")
    print(f"  called clean    {pct(got[MISSED], len(unsure))}")
    if not show:
        return
    for title, group, order in (
        ("Leaks", leaks, LEAK_ORDER),
        ("Clean and undecidable", clean + unsure, REST_ORDER),
    ):
        for key in ("producer", "style", "script"):
            rows = defaultdict(Counter)
            for o in group:
                rows[o["case"][key]][o["outcome"]] += 1
            table(f"{title} by {key}", rows, order)
    bad = [o for o in outcomes if o["outcome"] not in (EXACT, RIGHT)]
    print(f"\nFiles to look at: {len(bad)}")
    for o in bad:
        c = o["case"]
        note = f" [{o['note']}]" if o["note"] else ""
        print(f"  {o['outcome']:<18} {c['file']}{note} ({c['why']})")
        if o["outcome"] in (NEAR, WRONG, DAMAGED):
            print(f"{'':21}wanted {c['text']!r}\n{'':21}got    {o['got']!r}")


def run_set(folder, src, show):
    cases = json.loads((folder / "manifest.json").read_text())["cases"]
    start = time.perf_counter()
    with ProcessPoolExecutor(WORKERS, initializer=use_source, initargs=(src,)) as pool:
        answers = list(pool.map(scan, [folder / c["file"] for c in cases], chunksize=8))
    outcomes = []
    for case, answer in zip(cases, answers, strict=True):
        outcome, note = judge(case, answer)
        found = answer.get("result", {}).get("findings", [])
        got = " ".join(f["text"] for f in found if f["verdict"] == "leak")
        outcomes.append(
            {"case": case, "outcome": outcome, "note": note, "got": got,
             "codes": sorted({f["code"] for f in found}), "seconds": answer["seconds"]}
        )  # fmt: skip
    report(folder.name, outcomes, time.perf_counter() - start, show)
    if show:
        path = folder.parent / f"results-{folder.name}.json"
        path.write_text(json.dumps(outcomes, ensure_ascii=False, indent=1))
        print(f"\nDetails in {path}")
