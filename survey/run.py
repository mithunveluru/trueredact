"""Runs the engine over the files and compares its answers with the known ones."""

import json
import re
import subprocess
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path

from .freeze import answers, frozen_cases, sealed_cases

WORKERS = 3
LOG = Path(__file__).with_name("runs.txt")
"""One line for every start and end of a run on the locked set, kept in git."""
LIMITS = {"max_pages": 2000, "max_bytes": 200 * 1024 * 1024}

# Outcome of one file, by what the right answer was.
EXACT, NEAR, WRONG = "exact", "near text", "wrong text"
HEDGED, MISSED = "only uncertain", "missed"
DAMAGED = "damaged in file"  # found, but poppler cannot read the right text from the file either
PLACED, STRAY, LOST = "right place", "also elsewhere", "wrong place"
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
    if "error" in answer and case.get("code") == "damaged":
        return RIGHT, f"error {answer['error']}"  # it says that it cannot read the page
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


def shared(a, b):
    """Size of the common part of two boxes."""
    wide = min(a[2], b[2]) - max(a[0], b[0])
    high = min(a[3], b[3]) - max(a[1], b[1])
    return max(wide, 0) * max(high, 0)


def position(case, answer):
    """Whether the reported boxes lie on the hidden text. None when nothing was reported."""
    boxes = [
        box
        for f in answer.get("result", {}).get("findings", [])
        if f["verdict"] == "leak" and f["page"] == case["page"]
        for box in f["boxes"]
    ]
    if case["verdict"] != "leak" or not boxes:
        return None
    for place in case["place"]:
        size = (place[2] - place[0]) * (place[3] - place[1])
        if sum(shared(place, b) for b in boxes) < size / 3:
            return LOST
    if any(not any(shared(place, b) for place in case["place"]) for b in boxes):
        return STRAY
    return PLACED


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
    placed = Counter(o["position"] for o in leaks if o["position"])
    print(
        f"  box position    {', '.join(f'{k} {placed[k]}' for k in (PLACED, STRAY, LOST))}"
    )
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
    for o in outcomes:
        if o["position"] in (STRAY, LOST):
            print(f"  {o['position']:<18} {o['case']['file']} ({o['case']['why']})")
    bad = [o for o in outcomes if o["outcome"] not in (EXACT, RIGHT)]
    print(f"\nFiles to look at: {len(bad)}")
    for o in bad:
        c = o["case"]
        note = f" [{o['note']}]" if o["note"] else ""
        print(f"  {o['outcome']:<18} {c['file']}{note} ({c['why']})")
        if o["outcome"] in (NEAR, WRONG, DAMAGED):
            print(f"{'':21}wanted {c['text']!r}\n{'':21}got    {o['got']!r}")


def outcome_of(case, answer):
    outcome, note = judge(case, answer)
    found = answer.get("result", {}).get("findings", [])
    got = " ".join(f["text"] for f in found if f["verdict"] == "leak")
    return {"case": case, "outcome": outcome, "note": note, "got": got,
            "position": position(case, answer),
            "codes": sorted({f["code"] for f in found}), "seconds": answer["seconds"]}  # fmt: skip


def ask(folder, cases, src):
    with ProcessPoolExecutor(WORKERS, initializer=use_source, initargs=(src,)) as pool:
        return list(pool.map(scan, [folder / c["file"] for c in cases], chunksize=8))


def run_set(folder, src, show):
    cases = json.loads((folder / "manifest.json").read_text())["cases"]
    start = time.perf_counter()
    found = ask(folder, cases, src)
    outcomes = [outcome_of(c, a) for c, a in zip(cases, found, strict=True)]
    report(folder.name, outcomes, time.perf_counter() - start, show)
    if show:
        path = folder.parent / f"results-{folder.name}.json"
        path.write_text(json.dumps(outcomes, ensure_ascii=False, indent=1))
        print(f"\nDetails in {path}")


def run_final(folder, src, sealed):
    """Totals only. Answers changed after the freeze give a second set of totals."""
    now = json.loads((folder / "manifest.json").read_text())["cases"]
    first = frozen_cases(folder, now, sealed)
    print(
        "This set is for one final run. After it, it no longer measures anything new."
    )
    start = time.perf_counter()
    found = ask(folder, now, src)
    seconds = time.perf_counter() - start
    versions = [("final, answers as frozen", first)]
    old, new = answers(first), answers(now)
    changed = sum(old[file] != new[file] for file in old)
    if changed:
        versions.append((f"final, {changed} answers changed since", now))
    for title, cases in versions:
        outcomes = [outcome_of(c, a) for c, a in zip(cases, found, strict=True)]
        report(title, outcomes, seconds, show=False)


def note(line):
    """Adds a line to the run log, with the date and the commit the engine is at."""
    git = lambda *a: subprocess.run(
        ["git", *a],
        cwd=Path(__file__).parent,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    commit = git("rev-parse", "--short", "HEAD")
    if git("status", "--porcelain", "--", "../src"):
        commit += " with uncommitted changes in src"
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    with LOG.open("a") as out:
        out.write(f"{now}, {commit}, {line}\n")


def totals(outcomes):
    """All counts of a run in one line."""
    parts = []
    for verdict in ("leak", "clean", "uncertain"):
        group = [o["outcome"] for o in outcomes if o["case"]["verdict"] == verdict]
        counts = ", ".join(f"{k} {n}" for k, n in sorted(Counter(group).items()))
        parts.append(f"{verdict} {len(group)} ({counts})")
    return "; ".join(parts)


def run_locked(folder, src, seal):
    """The first run is the one that counts, so it tells and keeps everything."""
    cases = sealed_cases(folder, seal)
    if LOG.exists() and "locked, start" in LOG.read_text():
        print("This set was started before. Only the first run counts, see runs.txt.")
    note(f"locked, start, {len(cases)} files, engine from {src or 'this repository'}")
    start = time.perf_counter()
    found = ask(folder, cases, src)
    outcomes = [outcome_of(c, a) for c, a in zip(cases, found, strict=True)]
    path = folder.parent / "results-locked.json"
    path.write_text(json.dumps(outcomes, ensure_ascii=False, indent=1))
    note(f"locked, end, {totals(outcomes)}")
    report("locked", outcomes, time.perf_counter() - start, show=True)
    print(f"\nDetails in {path}, totals in {LOG}")
