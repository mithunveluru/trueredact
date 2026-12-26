"""Makes the fixed copy of every leak and tries to find the hidden text in it.

The engine only writes the new file. Whether it is right is decided with poppler and
with `rawtext`, neither of which shares code with the engine.
"""

import json
import subprocess
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import rawtext
from .freeze import sealed_cases
from .place import flat, words
from .run import LIMITS, WORKERS, note, shared, table, use_source

DONE, HAND, NOTHING, CRASH = "fixed", "manual spot", "no new file", "crashed"
PROBLEMS = ["hidden text left", "other text changed", "page looks different", "old version left"]  # fmt: skip


def fix(path):
    from trueredact.session import EngineError, Session

    try:
        session = Session(path.read_bytes(), **LIMITS)
    except EngineError as exc:
        return {
            "data": None,
            "manual": [],
            "removed": [],
            "notes": [exc.code],
            "ok": False,
        }
    try:
        return session.fix([])
    except Exception as exc:  # noqa: BLE001 - a crash is a result of the survey
        return {"data": None, "manual": [], "removed": [], "ok": False,
                "notes": [CRASH, f"{type(exc).__name__}: {exc}"]}  # fmt: skip
    finally:
        session.close()


def spoken(data):
    out = subprocess.run(
        ["pdftotext", "-raw", "-", "-"], input=data, capture_output=True, check=False
    ).stdout
    return flat(out.decode(errors="replace"))


def grey(data, page):
    out = subprocess.run(
        ["pdftoppm", "-gray", "-r", "100", "-cropbox", "-f", str(page), "-l", str(page), "-"],
        input=data, capture_output=True, check=False,
    ).stdout  # fmt: skip
    head = out.split(b"\n", 3)
    wide, high = (int(v) for v in head[1].split())
    return wide, high, head[3]


def near(place, wide, high):
    """The hidden area with room for the cover around it, in fractions."""
    room = 0.6 * min((place[2] - place[0]) * wide, (place[3] - place[1]) * high) + 3
    return (place[0] - room / wide, place[1] - room / high,
            place[2] + room / wide, place[3] + room / high)  # fmt: skip


def moved(before, after, case):
    """How many pixels away from the covers are clearly different.

    poppler snaps letters to a quarter of a pixel, so a rounded number can shift an
    edge by one step. A pixel counts only when no neighbour had its shade before.
    """
    wide, high, old = grey(before, case["page"])
    other = grey(after, case["page"])
    if other[:2] != (wide, high):
        return wide * high
    if old == other[2]:
        return 0
    spots = [near(p, wide, high) for p in case["place"]]
    count = 0
    for at, (a, b) in enumerate(zip(old, other[2], strict=True)):
        if abs(a - b) <= 60:
            continue
        x, y = (at % wide) / wide, (at // wide) / high
        if any(s[0] <= x <= s[2] and s[1] <= y <= s[3] for s in spots):
            continue
        rows = (old[max(at + n * wide - 1, 0) : at + n * wide + 2] for n in (-1, 0, 1))
        around = [v for row in rows for v in row]
        count += not min(around) - 60 <= b <= max(around) + 60
    return count


def outside(data, case):
    """Words poppler sees away from the hidden places."""
    return Counter(
        word
        for word, box in words(data, case["page"])
        if not any(shared(box, place) for place in case["place"])
    )


def inspect(case, before, after):
    problems, notes = [], []
    old, new = spoken(before), spoken(after)
    hidden = [w for w in case["text"].split() if len(flat(w)) > 1]
    lost = Counter(old) - Counter(new)
    exact = lost == Counter(flat(case["text"])) and not Counter(new) - Counter(old)
    whole = all(flat(w) in old for w in hidden)
    if whole:
        left = [w for w in hidden if new.count(flat(w)) >= old.count(flat(w))]
        if left:
            problems.append(PROBLEMS[0])
            notes.append(f"poppler reads {len(left)} hidden words")
    if not exact and words_at(after, case):
        problems.append(PROBLEMS[0])
        notes.append("poppler still finds text at the place")
    if not exact and outside(before, case) != outside(after, case):
        problems.append(PROBLEMS[1])
        gone = outside(before, case) - outside(after, case)
        came = outside(after, case) - outside(before, case)
        notes.append(f"lost {list(gone)[:4]} new {list(came)[:4]}")
    raw_old, raw_new = rawtext.everything(before), rawtext.everything(after)
    # A word that also stands in a visible line may of course stay there.
    # Shorter words turn up by chance in the drawing operators.
    long = [w for w in hidden if len(flat(w)) > 3 or not w.isascii()]
    known = [w for w in long if rawtext.holds(raw_old, w) and not rawtext.holds(new, w)]
    if any(rawtext.holds(raw_new, w) for w in known):
        problems.append(PROBLEMS[0])
        notes.append("the raw reader finds it")
    pixels = moved(before, after, case)
    if pixels > 12:
        problems.append(PROBLEMS[2])
        notes.append(f"{pixels} pixels")
    # Cropped or turned pages are left out, the picture is not cropped with them.
    upright = "cropped" not in case["why"] and "turned" not in case["why"]
    if (
        upright
        and case["style"] in ("scan with text layer", "scan with recognised text")
        and scan_shows(after, case["place"][0])
    ):
        problems.append(PROBLEMS[0])
        notes.append("the picture still shows it")
    if after.count(b"%%EOF") != 1 or b"/Prev" in after:
        problems.append(PROBLEMS[3])
    return (
        sorted(set(problems)),
        notes,
        {"poppler": whole, "raw": len(known) == len(long)},
    )


def scan_shows(data, place):
    """Whether a picture as large as the page still has marks at the hidden place."""
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdfimages", "-", f"{tmp}/p"], input=data, check=False)
        for path in Path(tmp).iterdir():
            raw = path.read_bytes()
            head = raw.split(b"\n", 3)
            wide, high = (int(v) for v in head[1].split())
            if wide < 1000 or high < 1000:
                continue
            step = 3 if head[0] == b"P6" else 1
            row = wide * step
            dots = b"".join(
                head[3][
                    y * row + int(place[0] * wide) * step : y * row
                    + int(place[2] * wide) * step
                ]
                for y in range(int(place[1] * high) + 1, int(place[3] * high))
            )
            if max(dots) - min(dots) > 60:
                return True
    return False


def words_at(data, case):
    """Letters poppler places inside the hidden area, not merely touching it."""
    found = []
    for word, (x0, y0, x1, y1) in words(data, case["page"]):
        for place in case["place"]:
            # Line boxes are taller than ink, so the two directions are judged apart.
            wide = min(x1, place[2]) - max(x0, place[0])
            high = min(y1, place[3]) - max(y0, place[1])
            if wide > 0.5 * (x1 - x0) and high > 0.3 * (y1 - y0):
                found.append(word)
    return found


def one(job):
    path, case = job
    before = path.read_bytes()
    answer = fix(path)
    row = {"case": case, "manual": len(answer["manual"]), "notes": list(answer["notes"]),
           "problems": [], "seen": {}}  # fmt: skip
    if answer["data"] is None:
        row["outcome"] = HAND if answer["manual"] else NOTHING
        if CRASH in answer["notes"]:
            row["outcome"] = CRASH
        return row
    row["problems"], found, row["seen"] = inspect(case, before, answer["data"])
    row["notes"] += found
    row["outcome"] = HAND if answer["manual"] else DONE
    return row


def attack(job):
    folder, entry = job
    before = (folder / entry["file"]).read_bytes()
    answer = fix(folder / entry["file"])
    after, seen = answer["data"], []
    names = [flat(w) for w in entry["text"].split()]
    if after is None:
        seen.append("no new file")
    else:
        # Judged by first and family name alone, in any case, so a rest is noticed too.
        raw, old = (rawtext.everything(d).lower() for d in (after, before))
        if any(rawtext.holds(raw, w.lower()) for w in names):
            seen.append("raw reader finds the name")
        if not all(rawtext.holds(old, w.lower()) for w in names):
            seen.append("raw reader could not read it before either")
        if any(w in spoken(after) for w in names):
            seen.append("poppler reads the name")
        if b"/Thumb" in after:
            seen.append("old preview picture is still there")
        if "scan" in entry["title"] and scan_shows(after, entry["place"]):
            seen.append("the picture still shows it")
        if after.count(b"%%EOF") != 1:
            seen.append("old version left")
        lost = {w for w in ("Court", "hearing", "noon.") if w in spoken(before)}
        if any(w not in spoken(after) for w in lost):
            seen.append("other text lost")
    return entry, answer["ok"], len(answer["manual"]), answer["notes"], seen


def run_attacks(folder, src):
    entries = json.loads((folder / "manifest.json").read_text())
    with ProcessPoolExecutor(WORKERS, initializer=use_source, initargs=(src,)) as pool:
        rows = list(pool.map(attack, [(folder, e) for e in entries]))
    print("\n=== second copies of the covered name")
    for entry, ok, manual, notes, seen in rows:
        want = "must go" if entry["gone"] else "may stay"
        print(
            f"  {entry['title']:<42} {want:<8} ok={ok} manual={manual} {notes} {'; '.join(seen) or 'gone'}"
        )


def run_fixes(folder, src, seal=None):
    """With a seal the set is the locked one, and the totals also go to the run log."""
    if seal:
        cases = sealed_cases(folder, seal)
        note(f"{folder.name} fixed copies, start")
    else:
        cases = json.loads((folder / "manifest.json").read_text())["cases"]
    leaks = [c for c in cases if c["verdict"] == "leak"]
    with ProcessPoolExecutor(WORKERS, initializer=use_source, initargs=(src,)) as pool:
        rows = list(
            pool.map(one, [(folder / c["file"], c) for c in leaks], chunksize=4)
        )
    print(f"\n=== fixed copies of {len(leaks)} leaks, {folder.name}")
    count = Counter(r["outcome"] for r in rows)
    print(", ".join(f"{k} {count[k]}" for k in (DONE, HAND, NOTHING, CRASH)))
    made = [r for r in rows if r["outcome"] == DONE]
    print(
        f"new files with no problem found: {sum(not r['problems'] for r in made)} of {len(made)}"
    )
    for problem in PROBLEMS:
        print(f"  {problem:<22} {sum(problem in r['problems'] for r in made)}")
    for reader in ("poppler", "raw"):
        n = sum(r["seen"][reader] for r in made)
        print(
            f"  the {reader} reader could read the hidden text before: {n} of {len(made)}"
        )
    order = ["clean copy", *PROBLEMS, HAND, NOTHING, CRASH]
    for key in ("producer", "style", "script"):
        groups = defaultdict(Counter)
        for r in rows:
            if r["outcome"] == DONE:
                groups[r["case"][key]].update(r["problems"] or ["clean copy"])
            else:
                groups[r["case"][key]][r["outcome"]] += 1
        table(
            f"Fixed copies by {key} (a file can have several problems)", groups, order
        )
    print()
    for r in rows:
        if r["problems"] or r["outcome"] != DONE:
            print(
                f"  {r['outcome']:<12} {r['case']['file']} {r['problems']} {r['notes']}"
            )
    path = folder.parent / f"fixes-{folder.name}.json"
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    print(f"\nDetails in {path}")
    if seal:
        found = Counter(p for r in rows for p in r["problems"])
        good = sum(not r["problems"] for r in made)
        parts = [f"{k} {count[k]}" for k in (DONE, HAND, NOTHING, CRASH)]
        parts += [f"no problem {good}", *(f"{p} {found[p]}" for p in PROBLEMS)]
        note(f"{folder.name} fixed copies, end, {len(leaks)} leaks: {', '.join(parts)}")
