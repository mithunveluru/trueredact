"""Command line of the survey. See the package docstring."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from . import CACHE, public, run
from .sets import SETS, fingerprint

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
    return json.loads(manifest.read_text())["fingerprint"] != fingerprint(name)


def main():
    parser = argparse.ArgumentParser(prog="python -m survey", description=__doc__)
    parser.add_argument("--set", choices=[*SETS, "both"], default="both")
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
    args = parser.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    if args.public:
        return public.run_public(args.src)
    for name in SETS if args.set == "both" else [args.set]:
        if args.rebuild or stale(name):
            if args.rebuild:
                shutil.rmtree(CACHE / "typeset", ignore_errors=True)
            subprocess.run(
                [prepare(), "-m", "survey.build", name], cwd=HERE.parent, check=True
            )
        run.run_set(CACHE / name, args.src, args.show or name != "holdout")


if __name__ == "__main__":
    main()
