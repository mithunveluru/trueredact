"""Uses an installed `trueredact ui` once, as the browser would, and quits it.

Usage: smoke_ui.py PDF_WITH_A_LEAK COMMAND...
Needs only the standard library, so it runs with any Python.
"""

import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path


def main(pdf: str, *command: str) -> None:
    window = subprocess.Popen(
        [*command, "ui", "--no-browser"], stdout=subprocess.PIPE, text=True
    )
    try:
        line = window.stdout.readline()
        found = re.search(r"http://127\S+", line)
        assert found, f"no address was printed: {line!r}"
        page = urllib.request.urlopen(found[0], timeout=30).read().decode()
        base = found[0].partition("?")[0]
        token = re.search(r'name="trueredact-token" content="([\w-]+)"', page)[1]
        scripts = re.findall(r'src="\./(assets/[^"]+\.js)"', page)
        assert scripts, "the page has no app in it"

        def call(path: str, body: bytes | None = None) -> bytes:
            request = urllib.request.Request(
                base + path, body, {"X-TrueRedact-Token": token}
            )
            return urllib.request.urlopen(request, timeout=60).read()

        for script in scripts:
            assert call(script)
        assert json.loads(call("api/open", Path(pdf).read_bytes()))["page_count"] == 1
        assert json.loads(call("api/scan?page=1", b""))["verdict"] == "leak"
        assert json.loads(call("api/fix", b"[]"))["ok"] is True
        assert call("api/fixed").startswith(b"%PDF-")
        call("quit", b"")
        assert window.wait(timeout=20) == 0
    finally:
        window.kill()
    print("the window opened, found the leak, fixed it and closed")


if __name__ == "__main__":
    main(*sys.argv[1:])
