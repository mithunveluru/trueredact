"""The window behind `trueredact ui`: the web app with the engine of this computer.

Binds to the loopback interface only and makes no outbound calls: the document
being checked never leaves the machine. Built on `http.server`, because a few fixed
calls do not justify a second dependency.

Each open tab has its own file, and each file has its own engine process. MuPDF can
be neither interrupted nor called from two threads, so stopping the process is what
makes a cancel immediate. It also gives the memory back and keeps a crash on a
hostile file away from the window.
"""

import json
import multiprocessing
import os
import secrets
import select
import signal
import socket
import sys
import threading
import webbrowser
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pymupdf

from .core.loader import DEFAULT_MAX_FILE_SIZE_MB, DEFAULT_MAX_PAGES
from .session import EngineError, Session

MAX_OPEN_FILES = 4
"""Each one holds a process with the file in memory. The oldest makes room."""

_MAX_LIST_BYTES = 1024 * 1024
"""Room for about 100,000 places to include in a fixed copy."""

_PACKAGE = Path(__file__).resolve().parent

_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".pdf": "application/pdf",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}
"""Fixed here, because Windows takes them from the registry, where .js can be wrong."""

_POLICY = (
    "default-src 'none'; script-src 'self'; connect-src 'self'; "
    "img-src 'self' blob:; style-src 'self'; font-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

_WRONG_ADDRESS = (
    "This is the TrueRedact window, but the address is not complete.\n"
    "Open the full address that trueredact ui printed, or start it again.\n"
)


def find_app() -> Path | None:
    """The built web app: in a source checkout its own build, else the one that came
    with the package."""
    checkout = _PACKAGE.parents[1]
    folders = [_PACKAGE / "app"]
    if (checkout / "pyproject.toml").is_file():
        folders.insert(0, checkout / "web" / "dist")
    return next((f for f in folders if (f / "index.html").is_file()), None)


# ------------------------------------------------------------------ the engine


_PROGRESS = "progress"
"""Sent instead of a problem while the answer is still being worked on."""


class Stopped(Exception):
    """The file was closed, by a cancel or by a newer file."""


def _run_engine(link) -> None:
    """Body of the engine process: answers one call at a time until the window goes."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C is for the window
    pymupdf.TOOLS.mupdf_display_warnings(False)
    pymupdf.TOOLS.mupdf_display_errors(False)
    open_files: dict[str, Session] = {}
    limits: dict[str, int] = {}
    data = None
    while True:
        try:
            name, args = link.recv()
        except EOFError:
            return
        answer: object = None
        try:
            if name == "open":
                limits = {"max_pages": args[1], "max_bytes": args[2]}
                open_files["original"] = Session(args[0], **limits)
                answer = open_files["original"].info()
            elif name == "scan":
                answer = open_files["original"].scan_page(args[0])
            elif name == "result":
                answer = open_files["original"].result()
            elif name == "render":
                answer = open_files[args[0]].render(args[1], args[2])
            elif name == "fix":

                def tell(done: int, total: int) -> None:
                    link.send((_PROGRESS, (done, total)))

                report = open_files["original"].fix(args[0], tell)
                data = report.pop("data")
                open_files.pop("fixed", None)
                if data is not None:
                    open_files["fixed"] = Session(data, **limits)
                answer = report
            elif name == "fixed":
                if data is None:
                    raise ValueError("there is no fixed copy")
                answer = data
        except EngineError as exc:
            link.send((exc.code, None))
        except Exception:  # noqa: BLE001 - the window has its own words for it
            link.send(("crashed", None))
        else:
            link.send(("", answer))


_starting = threading.Lock()


@contextmanager
def _without_current_folder() -> Iterator[None]:
    """A new process is started as `python -c`, which looks for modules in the current
    folder first, and that can be a folder full of downloads. It has to be told in the
    environment, because a helper process of multiprocessing starts the same way."""
    name = "PYTHONSAFEPATH"
    with _starting:
        before = os.environ.get(name)
        os.environ[name] = "1"
        try:
            yield
        finally:
            if before is None:
                del os.environ[name]
            else:
                os.environ[name] = before


class _Engine:
    """One engine process, with one file."""

    def __init__(self) -> None:
        context = multiprocessing.get_context("spawn")
        self._link, theirs = context.Pipe()
        self._turn = threading.Lock()
        self.process = context.Process(target=_run_engine, args=(theirs,), daemon=True)
        with _without_current_folder():
            self.process.start()
        theirs.close()  # so that its end is noticed
        self.progress = (0, 0)

    def ask(self, given_up: Callable[[], bool], name: str, *args):
        """Raises EOFError or OSError when the process is gone, Stopped when nobody
        waits for the answer any more."""
        with self._turn:
            self._link.send((name, args))
            while True:
                while not self._link.poll(0.1):
                    if given_up():
                        raise Stopped
                problem, answer = self._link.recv()
                if problem != _PROGRESS:
                    break
                self.progress = answer
                if given_up():
                    raise Stopped
            self.progress = (0, 0)
        if problem:
            raise EngineError(problem)
        return answer

    def stop(self) -> None:
        self.process.kill()
        self.process.join(timeout=5)


class Desk:
    """The file of one open tab.

    The app counts the files of its tab and sends that number when it opens or cancels
    one. When a second file is dropped it sends a cancel and the new file at once, and
    browsers do not keep that order, so only the number says what a cancel is for."""

    def __init__(self) -> None:
        self.engine: _Engine | None = None
        self._newest = 0  # an older file than this is refused
        self._guard = threading.Lock()

    def open(self, number: int, given_up: Callable[[], bool], *args) -> dict:
        self._replace(number)
        engine = _Engine()
        with self._guard:
            current = number == self._newest
            if current:
                self.engine = engine
        if not current:
            engine.stop()
            raise Stopped
        try:
            return self._ask(engine, given_up, "open", *args)
        except EngineError:
            self._drop(engine)
            raise

    def ask(self, name: str, *args, given_up: Callable[[], bool] = lambda: False):
        engine = self.engine
        if engine is None:
            raise Stopped
        return self._ask(engine, given_up, name, *args)

    def progress(self) -> dict:
        """How far a fixed copy is. Does not wait for the engine."""
        engine = self.engine
        if engine is None:
            raise Stopped
        done, total = engine.progress
        return {"done": done, "total": total}

    def cancel(self, number: int) -> None:
        with self._guard:
            if number < self._newest:
                return
            self._newest = number + 1
            engine, self.engine = self.engine, None
        if engine is not None:
            engine.stop()

    def close(self) -> None:
        """Stop what is running and forget the file."""
        engine = self.engine
        if engine is not None:
            self._drop(engine)

    def _replace(self, number: int) -> None:
        with self._guard:
            if number < self._newest:
                raise Stopped
            self._newest = number
            engine, self.engine = self.engine, None
        if engine is not None:
            engine.stop()

    def _ask(self, engine: _Engine, given_up: Callable[[], bool], name: str, *args):
        try:
            return engine.ask(given_up, name, *args)
        except Stopped:
            self._drop(engine)
            raise
        except (EOFError, OSError) as exc:
            if self._drop(engine):
                raise ChildProcessError("the engine crashed") from exc
            raise Stopped from exc

    def _drop(self, engine: _Engine) -> bool:
        """False when somebody else already stopped this engine."""
        with self._guard:
            mine = self.engine is engine
            if mine:
                self.engine = None
        if mine:
            engine.stop()
        return mine


# ------------------------------------------------------------------ the server


class Refused(Exception):
    def __init__(self, status: int, code: str = "crashed") -> None:
        super().__init__(code)
        self.status = status
        self.code = code


class _Handler(BaseHTTPRequestHandler):
    server: "LocalServer"
    server_version = "TrueRedact"
    sys_version = ""

    timeout = 30
    """Seconds a single connection may stall before it is dropped.

    `ThreadingHTTPServer` gives every connection a thread and `BaseHTTPRequestHandler`
    sets no timeout, so a client that opens a socket and sends nothing holds a thread
    for the life of the process, before any token is checked. Any local process could
    then wedge the UI, which is launched from a desktop icon with no terminal to
    recover from.
    """

    def log_message(self, *args) -> None:
        """Silence per-request logging; the document name is not ours to print."""

    def do_GET(self) -> None:
        self._answer({"/api/result", "/api/render", "/api/progress", "/api/fixed"})

    def do_POST(self) -> None:
        self._answer({"/api/open", "/api/scan", "/api/fix", "/api/cancel", "/quit"})

    def _answer(self, calls: set[str]) -> None:
        url = urlsplit(self.path)
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        try:
            if not self._loopback_host():
                raise Refused(403)
            if self.command == "GET" and url.path == "/":
                self._send_page(query.get("t", ""))
                return
            if not self._own_page():
                raise Refused(403)
            if url.path in calls:
                self._call(url.path, query, self._desk())
            elif self.command == "GET":
                self._send_file(unquote(url.path))
            else:
                raise Refused(404)
        except Refused as exc:
            self._json({"code": exc.code}, exc.status)
        except EngineError as exc:
            self._json({"code": exc.code}, 400)
        except Stopped:
            self._json({"code": "crashed"}, 409)
        except ChildProcessError:
            self._json({"code": "crashed"}, 500)

    # ---- who is asking

    def _loopback_host(self) -> bool:
        """Reject anything not addressed to loopback.

        A hostname that resolves to 127.0.0.1 lets a remote page reach this server
        through the browser and read its responses, since same-origin is keyed on
        the name rather than the address. Checking Host closes that.
        """
        host = self.headers.get("Host", "").rsplit(":", 1)[0].strip("[]")
        return host in {"127.0.0.1", "localhost", "::1"}

    def _own_page(self) -> bool:
        """Reject what a browser marks as sent by another site. Programs that are not
        browsers send neither header, the token is what stops them."""
        origin = self.headers.get("Origin")
        site = self.headers.get("Sec-Fetch-Site", "same-origin")
        return site in {"same-origin", "none"} and (
            origin is None or origin == f"http://{self.headers['Host']}"
        )

    def _desk(self) -> Desk:
        supplied = self.headers.get("X-TrueRedact-Token", "").encode()
        for token, desk in list(self.server.desks.items()):
            if secrets.compare_digest(supplied, token.encode()):
                return desk
        raise Refused(403)

    # ---- the calls of web/src/engine/loopbackEngine.ts

    def _call(self, path: str, query: dict, desk: Desk) -> None:
        if path == "/api/open":
            # Only what sends a cancel has to count
            number = _whole(query, "file") if "file" in query else 0
            limits = self.server.max_pages, self.server.max_bytes
            data = self._body(self.server.max_bytes)
            info = desk.open(number, self._given_up, data, *limits)
            self.server.make_room(desk)
            self._json(info)
        elif path == "/api/scan":
            page = _whole(query, "page")
            self._json(desk.ask("scan", page, given_up=self._given_up))
        elif path == "/api/result":
            self._json(desk.ask("result"))
        elif path == "/api/render":
            page, width = _whole(query, "page"), _whole(query, "width")
            args = query.get("copy", "original"), page, width
            picture = desk.ask("render", *args, given_up=self._given_up)
            if picture is None:  # too much on the page to draw it
                self._send(b"", "image/png", 204)
            else:
                self._send(picture, "image/png")
        elif path == "/api/fix":
            include = _names(self._body(_MAX_LIST_BYTES))
            self._json(desk.ask("fix", include, given_up=self._given_up))
        elif path == "/api/progress":
            self._json(desk.progress())
        elif path == "/api/fixed":
            self._send(desk.ask("fixed"), "application/pdf")
        elif path == "/api/cancel":
            desk.cancel(_whole(query, "file"))
            self._json({})
        else:
            self._json({"stopped": True})
            # Shutdown blocks until the serve loop exits
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    def _given_up(self) -> bool:
        """The browser closed this connection, as it does for a check it dropped."""
        try:
            waiting, _, _ = select.select([self.connection], [], [], 0)
            return bool(waiting) and not self.connection.recv(1, socket.MSG_PEEK)
        except (OSError, ValueError):
            return True

    def _body(self, limit: int) -> bytes:
        size = self.headers.get("Content-Length", "")
        if not (size.isascii() and size.isdecimal()):
            raise Refused(400)
        left = int(size)
        if left > limit:
            # Read and thrown away, because a browser only shows the answer to an
            # upload it could finish
            while left and (part := self.rfile.read(min(left, 1 << 16))):
                left -= len(part)
            raise Refused(413, "too_large")
        data = self.rfile.read(left)
        if len(data) < left:
            raise ConnectionAbortedError("the upload stopped")
        return data

    # ---- the frontend

    def _send_page(self, supplied: str) -> None:
        token = self.server.token
        if not secrets.compare_digest(supplied.encode(), token.encode()):
            self._send(_WRONG_ADDRESS.encode(), "text/plain; charset=utf-8", 403)
            return
        # A token of its own for each tab, so that tabs never share a file
        own = secrets.token_urlsafe(24)
        self.server.desks[own] = Desk()
        tag = (
            f'<meta name="trueredact-token" content="{own}" '
            f'data-max-megabytes="{self.server.max_file_size_mb}" '
            f'data-max-pages="{self.server.max_pages}">'
        )
        html = (self.server.app / "index.html").read_text(encoding="utf-8")
        html = html.replace("</head>", f"{tag}</head>", 1)
        self._send(html.encode(), "text/html; charset=utf-8")

    def _send_file(self, path: str) -> None:
        name = path.removeprefix("/")
        # The engine for the browser and the offline copy belong to the website
        kind = _TYPES.get(Path(name).suffix)
        if kind is None or name == "sw.js" or name.startswith("engine/"):
            raise Refused(404)
        try:
            file = (self.server.app / name).resolve()
            if not file.is_relative_to(self.server.app) or "\\" in name:
                raise Refused(404)
            data = file.read_bytes()
        except (OSError, ValueError):  # missing, a folder, or not a name at all
            raise Refused(404) from None
        self._send(data, kind)

    # ---- answers

    def _json(self, value: object, status: int = 200) -> None:
        body = json.dumps(value).encode()
        self._send(body, "application/json; charset=utf-8", status)

    def _send(self, body: bytes, kind: str, status: int = 200) -> None:
        self.send_response(status)
        for name, value in (
            ("Content-Type", kind),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            ("Content-Security-Policy", _POLICY),
            ("Cross-Origin-Resource-Policy", "same-origin"),
            ("Referrer-Policy", "no-referrer"),
            ("X-Content-Type-Options", "nosniff"),
        ):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


def _whole(query: dict, name: str) -> int:
    try:
        return int(query.get(name, ""))
    except ValueError:
        raise Refused(400) from None


def _names(body: bytes) -> list[str]:
    try:
        names = json.loads(body)
    except ValueError:
        raise Refused(400) from None
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise Refused(400)
    return names


class LocalServer(ThreadingHTTPServer):
    def __init__(
        self, port: int, app: Path, max_pages: int, max_file_size_mb: int
    ) -> None:
        self.app = app.resolve()
        self.max_pages = max_pages
        self.max_file_size_mb = max_file_size_mb
        self.max_bytes = max_file_size_mb * 1024 * 1024
        self.token = secrets.token_urlsafe(24)
        self.desks: dict[str, Desk] = {}
        self._opened: list[Desk] = []
        self._opened_guard = threading.Lock()
        # Never 0.0.0.0, the socket must stay off the network. Last, because a busy
        # port ends in server_close.
        super().__init__(("127.0.0.1", port), _Handler)

    def make_room(self, desk: Desk) -> None:
        with self._opened_guard:
            self._opened = [d for d in self._opened if d is not desk and d.engine]
            self._opened.append(desk)
            too_many = self._opened[:-MAX_OPEN_FILES]
        for old in too_many:
            old.close()

    def handle_error(self, request, client_address) -> None:
        # A browser that stops waiting is normal
        if not isinstance(sys.exception(), ConnectionError):
            super().handle_error(request, client_address)

    def server_close(self) -> None:
        super().server_close()
        for desk in list(self.desks.values()):
            desk.close()


def build_server(
    *,
    app: Path,
    port: int = 0,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_file_size_mb: int = DEFAULT_MAX_FILE_SIZE_MB,
) -> tuple[LocalServer, str]:
    """Return a loopback-bound server and the URL that authorizes the page."""
    server = LocalServer(port, app, max_pages, max_file_size_mb)
    return server, f"http://127.0.0.1:{server.server_port}/?t={server.token}"


def serve(
    *,
    app: Path,
    port: int = 0,
    open_browser: bool = True,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_file_size_mb: int = DEFAULT_MAX_FILE_SIZE_MB,
) -> int:
    server, url = build_server(
        app=app, port=port, max_pages=max_pages, max_file_size_mb=max_file_size_mb
    )
    # Flushed because a desktop launch has no terminal
    print(f"TrueRedact is running at {url}", flush=True)
    print("Nothing leaves this computer. Press Ctrl+C to stop.", flush=True)
    if open_browser:
        threading.Timer(0.3, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
    return 0


__all__ = ["build_server", "find_app", "serve"]
