"""Command line of the survey. See the package docstring."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from . import CACHE, fixed, public, run
from .sets import FROZEN, LOCKED, SETS, fingerprint

HERE = Path(__file__).parent


def prepare():
    """Installs the producers into the cache, once."""
    python = CACHE / "venv/bin/python"
    if not python.exists():
        print("installing the producers", flush=True)
        subprocess.run([sys.executable, "-m", "venv", CACHE / "venv"], check=True)
        subprocess.run(
            [
                python,
                "-m",
                "pip",
                "install",
                "-q",
                "--no-cache-dir",
                "-r",
                HERE / "requirements.txt",
            ],
            check=True,
        )
    if not (CACHE / "node/node_modules/pdf-lib").exists():
        subprocess.run(
            ["npm", "install", "--silent", "--prefix", CACHE / "node",
             "pdf-lib@1.17.1", "@pdf-lib/fontkit@1.1.1"],
            check=True,
        )  # fmt: skip
    return python


def stale(name):
    manifest = CACHE / name / "manifest.json"
    if not manifest.exists():
        return True
    if name == "final":
        return False  # frozen, so a change in the building code must not touch it
    return json.loads(manifest.read_text())["fingerprint"] != fingerprint(name)


def main():
    parser = argparse.ArgumentParser(prog="python -m survey", description=__doc__)
    parser.add_argument("--set", choices=[*SETS, "locked", "both"], default="both")
    parser.add_argument(
        "--public", action="store_true", help="official documents instead"
    )
    parser.add_argument(
        "--show", action="store_true", help="also show details of the holdout set"
    )
    parser.add_argument("--rebuild", action="store_true", help="make the files again")
    parser.add_argument(
        "--src", help="folder with another copy of the trueredact package"
    )
    parser.add_argument(
        "--final-run",
        action="store_true",
        help="allow the one run of the final or the locked set, after the engine is done",
    )
    parser.add_argument(
        "--fix",
        action="store_true",
        help="fix every leak of the tuning or locked set and check the new files",
    )
    args = parser.parse_args()
    if args.set == "final" and not args.final_run:
        parser.error("the final set is for one final run, add --final-run to do it")
    if args.set == "final" and (args.rebuild or args.show or args.fix):
        parser.error("the final set is frozen and only gives totals")
    if args.set == "locked" and not args.final_run:
        parser.error("the locked set is for one run, add --final-run to do it")
    if args.set == "locked" and args.rebuild:
        parser.error("the locked set is sealed and never built again")
    CACHE.mkdir(parents=True, exist_ok=True)
    if args.set == "locked" and args.fix:
        return fixed.run_fixes(CACHE / "locked", args.src, LOCKED)
    if args.set == "locked":
        return run.run_locked(CACHE / "locked", args.src, LOCKED)
    if args.public:
        return public.run_public(args.src)
    names = ["tuning", "holdout"] if args.set == "both" else [args.set]
    for name in ["tuning"] if args.fix else names:
        if args.rebuild or stale(name):
            if args.rebuild:
                shutil.rmtree(CACHE / "typeset", ignore_errors=True)
            subprocess.run(
                [prepare(), "-m", "survey.build", name], cwd=HERE.parent, check=True
            )
        if args.fix:
            fixed.run_fixes(CACHE / name, args.src)
            if args.rebuild or not (CACHE / "attacks/manifest.json").exists():
                subprocess.run(
                    [prepare(), "-m", "survey.attacks"], cwd=HERE.parent, check=True
                )
            fixed.run_attacks(CACHE / "attacks", args.src)
        elif name == "final":
            run.run_final(CACHE / name, args.src, FROZEN)
        else:
            run.run_set(CACHE / name, args.src, args.show or name != "holdout")


if __name__ == "__main__":
    main()
