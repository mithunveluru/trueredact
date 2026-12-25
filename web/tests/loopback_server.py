"""A small stand in for `trueredact ui`, with the real engine, to test the loopback adapter.

It goes away when src/trueredact/web.py serves this app itself.
Usage: loopback_server.py DIST PORT TOKEN
"""

import json
import mimetypes
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from trueredact.session import EngineError, Session

DIST, PORT, TOKEN = Path(sys.argv[1]).resolve(), int(sys.argv[2]), sys.argv[3]
LIMITS = {"max_pages": 500, "max_bytes": 100 * 1024 * 1024}
TAG = f'<meta name="trueredact-token" content="{TOKEN}" data-max-megabytes="100" data-max-pages="500">'
state: dict = {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def reply(
        self, body: bytes, kind: str = "application/json", status: int = 200
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def json(self, value, status: int = 200) -> None:
        self.reply(json.dumps(value).encode(), status=status)

    def route(self) -> None:
        url = urlparse(self.path)
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        name = url.path.removeprefix("/")
        if not name.startswith("api/") and name != "quit":
            page = DIST / (name or "index.html")
            if DIST not in page.resolve().parents or not page.is_file():
                return self.reply(b"", status=404)
            data = page.read_bytes()
            if not name:
                data = data.replace(b"</head>", TAG.encode() + b"</head>")
            return self.reply(data, mimetypes.guess_type(page.name)[0] or "text/plain")
        if self.headers.get("X-TrueRedact-Token") != TOKEN:
            return self.json({"code": "crashed"}, 403)
        try:
            self.answer(name, query, body)
        except EngineError as exc:
            self.json({"code": exc.code}, 400)
        except Exception:  # noqa: BLE001 - the app has to show its own error
            self.json({"code": "crashed"}, 500)

    def answer(self, name: str, query: dict, body: bytes) -> None:
        if name == "api/open":
            state["original"] = Session(body, **LIMITS)
            self.json(state["original"].info())
        elif name == "api/scan":
            self.json(state["original"].scan_page(int(query["page"])))
        elif name == "api/result":
            self.json(state["original"].result())
        elif name == "api/render":
            session = state[query["copy"]]
            self.reply(
                session.render(int(query["page"]), int(query["width"])), "image/png"
            )
        elif name == "api/fix":
            report = state["original"].fix(json.loads(body))
            state["data"] = report.pop("data")
            if state["data"]:
                state["fixed"] = Session(state["data"], **LIMITS)
            self.json(report)
        elif name == "api/fixed":
            self.reply(state["data"], "application/pdf")
        else:
            self.json({})
            if name == "quit":
                threading.Thread(target=self.server.shutdown).start()

    do_GET = do_POST = route


HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
