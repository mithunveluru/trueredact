"""False alarms on official documents. Only totals and page numbers are ever printed."""

import hashlib
import json
import subprocess
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import CACHE
from .run import WORKERS, scan, use_source

LIST = Path(__file__).with_name("public.json")


def fetch(entry):
    path = CACHE / "public" / entry["file"]
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        command = [
            "curl",
            "-sfL",
            "-m",
            "120",
            "-A",
            "Mozilla/5.0",
            "-o",
            path,
            entry["url"],
        ]
        subprocess.run(command, check=False)
    if not path.exists():
        return "not available"
    if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
        return "changed since it was listed"
    return None


def run_public(src):
    entries = json.loads(LIST.read_text())["documents"]
    ready = []
    for entry in entries:
        problem = fetch(entry)
        if problem:
            print(f"left out: {entry['file']} ({problem})")
        else:
            ready.append(entry)
    start = time.perf_counter()
    with ProcessPoolExecutor(WORKERS, initializer=use_source, initargs=(src,)) as pool:
        answers = list(pool.map(scan, [CACHE / "public" / e["file"] for e in ready]))
    totals = {"leak": 0, "uncertain": 0, "clean": 0, "error": 0}
    pages = leak_pages = unsure_pages = 0
    reviews = Counter()
    print(
        "\nfile, pages, verdict, seconds, pages with a leak and codes seen (never the text)"
    )
    for entry, answer in zip(ready, answers, strict=True):
        if "error" in answer:
            totals["error"] += 1
            print(f"{entry['file']}: {answer['error']}")
            continue
        result = answer["result"]
        findings = result["findings"]
        leaks = sorted({f["page"] for f in findings if f["verdict"] == "leak"})
        unsure = {f["page"] for f in findings if f["verdict"] == "uncertain"}
        codes = sorted({f["code"] for f in findings})
        totals[result["verdict"]] += 1
        pages += result["page_count"]
        leak_pages += len(leaks)
        unsure_pages += len(unsure)
        shown = ", ".join(map(str, leaks[:20])) + (
            " and more" if len(leaks) > 20 else ""
        )
        print(
            f"{entry['file']}: {result['page_count']}, {result['verdict']}, "
            f"{answer['seconds']:.1f}, leak pages [{shown}] {' '.join(codes)}"
        )
        if leaks:
            judged = entry.get(
                "review", {"leak_is": "not looked at yet", "why": "no review"}
            )
            reviews[judged["leak_is"]] += 1
            print(f"    seen by eye: {judged['leak_is']}, {judged['why']}")
    print(f"\n=== public documents: {len(ready)} files, {pages} pages, "
          f"{time.perf_counter() - start:.0f} s")  # fmt: skip
    for name, count in totals.items():
        print(f"  {name:<10} {count}")
    for name, count in reviews.items():
        print(f"  files where the leak is {name}: {count}")
    print(f"  pages with a leak finding       {leak_pages}")
    print(f"  pages with an uncertain finding {unsure_pages}")
