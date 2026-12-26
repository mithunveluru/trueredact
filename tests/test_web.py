"""Local window tests, driven over a real loopback socket.

The security properties are tested first and hardest: this is the only component
that opens a socket, in a tool whose whole proposition is that the document never
leaves the machine.
"""

import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

import pymupdf
import pytest
import test_covers as covers
from fixtures import generate_fixtures as fx

from trueredact import web
from trueredact.session import Session

LIMITS = {"max_pages": 500, "max_bytes": 100 * 1024 * 1024}


@pytest.fixture
def app(tmp_path):
    """Stands in for the built frontend, which needs Node to make."""
    folder = tmp_path / "app"
    (folder / "assets").mkdir(parents=True)
    (folder / "engine").mkdir()
    (folder / "index.html").write_text(
        "<!doctype html><html><head><title>TrueRedact</title></head></html>"
    )
    (folder / "assets" / "index.js").write_text("export {}")
    (folder / "engine" / "big.whl").write_text("only the website needs this")
    (folder / "sw.js").write_text("only the website needs this")
    (tmp_path / "secret.js").write_text("outside the folder")
    return folder


@pytest.fixture
def start(app):
    running = []

    def begin(**options):
        server, url = web.build_server(app=app, **options)
        # Asked often if it should stop, which keeps the tests quick
        thread = threading.Thread(
            target=server.serve_forever, args=(0.02,), daemon=True
        )
        thread.start()
        running.append((server, thread))
        return server, url

    yield begin
    for server, thread in running:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


@pytest.fixture
def server(start):
    return start()


class Page:
    """One open browser tab."""

    def __init__(self, url):
        self.url = urlsplit(url)
        status, _, body = self.get(f"/?{self.url.query}", token=None)
        assert status == 200, body
        self.token = re.search(r'name="trueredact-token" content="([\w-]+)"', body)[1]

    def get(self, path, **options):
        return self.request("GET", path, **options)

    def post(self, path, body=b"", **options):
        return self.request("POST", path, body, **options)

    def request(self, method, path, body=None, *, token="own", headers=None):
        link = http.client.HTTPConnection("127.0.0.1", self.url.port, timeout=30)
        sent = dict(headers or {})
        if token is not None:
            sent["X-TrueRedact-Token"] = self.token if token == "own" else token
        try:
            link.request(method, path, body, sent)
            answer = link.getresponse()
            data = answer.read()
        finally:
            link.close()
        if answer.headers.get("Content-Type", "").startswith("application/json"):
            data = json.loads(data)
        elif "text/" in answer.headers.get("Content-Type", ""):
            data = data.decode()
        return answer.status, answer.headers, data


@pytest.fixture
def page(server):
    return Page(server[1])


# ------------------------------------------------------------------- security


def test_binds_loopback_only(server):
    srv, _ = server
    assert srv.server_address[0] == "127.0.0.1", "must never be reachable off-host"


CALLS = [
    ("POST", "/api/open"),
    ("POST", "/api/scan?page=1"),
    ("GET", "/api/result"),
    ("GET", "/api/render?page=1&width=100&copy=original"),
    ("POST", "/api/fix"),
    ("GET", "/api/progress"),
    ("GET", "/api/fixed"),
    ("POST", "/api/cancel"),
    ("POST", "/quit"),
]


@pytest.mark.parametrize("token", [None, "", "not-the-token", "\xe9"])
@pytest.mark.parametrize(("method", "path"), CALLS)
def test_every_call_needs_the_token(page, method, path, token):
    status, _, body = page.request(method, path, fx.fake_redacted(), token=token)
    assert status == 403
    assert fx.SECRET not in json.dumps(body)
    assert page.post("/api/open", fx.clean())[0] == 200, "it must still be running"


@pytest.mark.parametrize("query", ["", "?t=", "?t=wrong", "?t=%C3%A9"])
def test_the_page_and_its_token_need_the_printed_address(page, query):
    status, _, body = page.get(f"/{query}", token=None)
    assert status == 403
    assert page.token not in body and "trueredact-token" not in body
    assert "address" in body, "a person who typed it must learn what to do"


@pytest.mark.parametrize(("method", "path"), [*CALLS, ("GET", "/assets/index.js")])
@pytest.mark.parametrize("host", ["evil.example.com", "127.0.0.1.evil.com:80", ""])
def test_non_loopback_host_header_is_refused(page, method, path, host):
    """Blocks DNS rebinding: same-origin keys on the name, not the address."""
    status, _, _ = page.request(method, path, b"", headers={"Host": host})
    assert status == 403


def test_the_page_is_refused_to_a_non_loopback_host(page):
    status, _, _ = page.get(f"/?{page.url.query}", headers={"Host": "evil.example.com"})
    assert status == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example.com"},
        {"Origin": "http://127.0.0.1:1"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ],
)
@pytest.mark.parametrize(("method", "path"), [*CALLS, ("GET", "/assets/index.js")])
def test_requests_from_other_sites_are_refused(page, method, path, headers):
    """Also with the right token, and also from another program on this computer."""
    assert page.request(method, path, b"", headers=headers)[0] == 403


def test_requests_from_the_page_itself_are_allowed(page):
    own = {
        "Origin": f"http://127.0.0.1:{page.url.port}",
        "Sec-Fetch-Site": "same-origin",
    }
    assert page.post("/api/open", fx.clean(), headers=own)[0] == 200


def test_no_answer_lets_another_site_read_it(page):
    for path in ("/", f"/?{page.url.query}", "/assets/index.js", "/api/result"):
        _, headers, _ = page.get(path)
        assert "Access-Control-Allow-Origin" not in headers
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["Cross-Origin-Resource-Policy"] == "same-origin"


def test_the_content_policy_allows_only_this_server(page):
    _, headers, _ = page.get(f"/?{page.url.query}")
    policy = headers["Content-Security-Policy"]
    assert "default-src 'none'" in policy
    assert "connect-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy
    assert "unsafe" not in policy and "http" not in policy and "*" not in policy
    assert headers["Referrer-Policy"] == "no-referrer", "the address holds the token"
    assert headers["Cache-Control"] == "no-store"


def test_an_oversized_upload_is_refused_and_never_opened(start, monkeypatch):
    monkeypatch.setattr(web, "_Engine", lambda: pytest.fail("must not get that far"))
    _, url = start(max_file_size_mb=0)
    page = Page(url)
    status, _, body = page.post("/api/open", b"%PDF-" + b"x" * 5_000_000)
    assert (status, body) == (413, {"code": "too_large"})


def test_an_oversized_list_of_places_is_refused(page):
    page.post("/api/open", fx.fake_redacted())
    assert page.post("/api/fix", b" " * 2_000_000)[0] == 413


def raw(port, head):
    with socket.create_connection(("127.0.0.1", port), timeout=10) as link:
        link.sendall(head.encode())
        return link.makefile("rb").readline().decode()


@pytest.mark.parametrize(
    "length", ["", "Content-Length: x\r\n", "Content-Length: -5\r\n"]
)
def test_an_upload_without_a_true_length_is_refused(page, length):
    line = raw(
        page.url.port,
        "POST /api/open HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        f"X-TrueRedact-Token: {page.token}\r\n{length}\r\n",
    )
    assert " 400 " in line


def test_connections_time_out(server):
    """A client that opens a socket and sends nothing gets a thread before any
    token is checked, so without a timeout any local process can wedge the UI.
    Asserted rather than exercised: waiting one out would cost the suite 30 s."""
    srv, _ = server
    assert srv.RequestHandlerClass.timeout, "a stalled connection must be dropped"


# --------------------------------------------------------------------- routing


def test_the_page_and_its_files_are_served(page):
    status, headers, body = page.get(f"/?{page.url.query}", token=None)
    assert status == 200 and "<title>TrueRedact</title>" in body
    assert 'data-max-megabytes="100" data-max-pages="500"' in body
    status, headers, body = page.get("/assets/index.js", token=None)
    assert (status, body) == (200, "export {}")
    assert headers["Content-Type"].startswith("text/javascript")


@pytest.mark.parametrize(
    "path",
    [
        "/../secret.js",
        "/assets/../../secret.js",
        "/%2e%2e/secret.js",
        "/..%2fsecret.js",
        "/..\\secret.js",
        "//etc/passwd",
        "/%00",
        "/assets",
        "/nope",
        "/api/nope",
        "/engine/big.whl",
        "/sw.js",
        "/index.html",
    ],
)
def test_unknown_paths_are_not_served(page, path):
    status, _, body = page.get(path)
    assert status == 404
    assert "outside" not in str(body) and "root:" not in str(body)


def test_a_link_out_of_the_folder_is_not_followed(app, page):
    (app / "assets" / "out.js").symlink_to(app.parent / "secret.js")
    assert page.get("/assets/out.js")[0] == 404


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", "empty"),
        (b"this is not a pdf" * 20, "not_pdf"),
        (fx.encrypted(), "locked"),
        (b"%PDF-1.7\n" + bytes(range(256)) * 40, "damaged"),
    ],
    ids=["empty", "not_pdf", "locked", "damaged"],
)
def test_a_file_that_cannot_be_checked_gives_its_code(page, data, code):
    status, _, body = page.post("/api/open", data)
    assert (status, body) == (400, {"code": code})
    assert page.post("/api/open", fx.clean())[0] == 200


def test_too_many_pages_gives_its_code(start):
    page = Page(start(max_pages=0)[1])
    assert page.post("/api/open", fx.clean())[2] == {"code": "too_many_pages"}


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/scan", None),
        ("POST", "/api/scan?page=x", None),
        ("POST", "/api/scan?page=99", None),
        ("GET", "/api/render?page=1&width=x", None),
        ("GET", "/api/render?page=1&width=10&copy=other", None),
        ("GET", "/api/render?page=1&width=10&copy=fixed", None),
        ("GET", "/api/fixed", None),
        ("POST", "/api/fix", b"{"),
        ("POST", "/api/fix", b'"p1-1"'),
        ("POST", "/api/fix", b"[1]"),
        ("POST", "/api/fix", b'["p9-9"]'),
    ],
)
def test_a_bad_call_is_refused_and_the_file_stays_open(page, method, path, body):
    page.post("/api/open", fx.fake_redacted())
    status, _, answer = page.request(method, path, body)
    assert (status, answer) == (400, {"code": "crashed"})
    assert page.post("/api/scan?page=1")[0] == 200


def test_a_call_without_an_open_file_is_refused(page):
    assert page.post("/api/scan?page=1")[0] == 409
    assert page.get("/api/result")[0] == 409


# ------------------------------------------------------------------ the engine


def check(page, data):
    status, _, info = page.post("/api/open", data)
    assert status == 200, info
    for number in range(1, info["page_count"] + 1):
        assert page.post(f"/api/scan?page={number}")[0] == 200
    return page.get("/api/result")[2]


@pytest.mark.parametrize(
    "builder",
    [fx.fake_redacted, fx.clean, fx.photo_over_text, fx.corrupt_middle_page],
)
def test_the_answer_is_the_one_the_engine_gives(page, builder):
    data = builder()
    session = Session(data, **LIMITS)
    for number in range(1, session.info()["page_count"] + 1):
        session.scan_page(number)
    assert check(page, data) == json.loads(json.dumps(session.result()))


def test_the_fixed_copy_comes_back(page):
    check(page, fx.fake_redacted())
    status, _, report = page.post("/api/fix", b"[]")
    assert status == 200
    assert report["ok"] is True and report["removed"] == ["p1-1"]
    assert "data" not in report
    status, headers, data = page.get("/api/fixed")
    assert status == 200 and headers["Content-Type"] == "application/pdf"
    with pymupdf.open("pdf", data) as copy:
        assert fx.SECRET not in copy[0].get_text()
    pictures = [
        page.get(f"/api/render?page=1&width=300&copy={name}")
        for name in ("original", "fixed")
    ]
    for status, headers, picture in pictures:
        assert status == 200 and headers["Content-Type"] == "image/png"
        assert picture.startswith(b"\x89PNG")


def test_a_page_that_is_too_heavy_has_no_picture(page):
    check(page, covers.dense(3))
    assert page.get("/api/render?page=1&width=300")[0] == 200
    check(page, too_heavy())
    status, _, body = page.get("/api/render?page=1&width=300")
    assert (status, body) == (204, b"")
    assert page.post("/api/fix", b"[]")[2]["reason_code"] == "too_heavy"


def too_heavy() -> bytes:
    doc = pymupdf.open("pdf", fx.fake_redacted())
    page = doc[0]
    page.clean_contents()
    xref = page.get_contents()[0]
    doc.update_stream(xref, doc.xref_stream(xref) + b"\n9 9 9 9 re f" * 400_000)
    return doc.tobytes(deflate=True)


def test_the_window_can_ask_how_far_a_fixed_copy_is(page):
    """While the engine works on it, so it cannot be a call that waits for its turn."""
    assert page.get("/api/progress")[0] == 409, "no file is open"
    check(page, many_pages(30))
    assert page.get("/api/progress")[2] == {"done": 0, "total": 0}
    thread, answers = in_background(lambda: page.post("/api/fix", b"[]"))
    seen = []
    while thread.is_alive():
        seen.append(page.get("/api/progress")[2])
        time.sleep(0.02)
    thread.join()
    assert answers[0][2]["ok"] is True
    steps = [(p["done"], p["total"]) for p in seen if p["total"]]
    assert len(set(steps)) > 3
    assert steps == sorted(steps)
    assert all(done <= total for done, total in steps)
    assert page.get("/api/progress")[2] == {"done": 0, "total": 0}


def many_pages(count: int) -> bytes:
    doc = pymupdf.open("pdf", fx.fake_redacted())
    for _ in range(count - 1):
        doc.fullcopy_page(0)
    return doc.tobytes()


def test_a_copy_that_failed_its_checks_is_not_offered(page):
    check(page, fx.clean())
    report = page.post("/api/fix", b"[]")[2]
    assert report["ok"] is False
    assert page.get("/api/fixed")[0] == 400


def test_the_file_is_never_written_to_disk(page, tmp_path, monkeypatch):
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setenv("TMPDIR", str(folder))
    check(page, fx.fake_redacted())
    page.post("/api/fix", b"[]")
    page.get("/api/fixed")
    assert list(folder.iterdir()) == []


def test_two_tabs_do_not_mix_their_files(server):
    """The name on the download comes from the tab, so the content must too."""
    one, two = Page(server[1]), Page(server[1])
    check(one, fx.fake_redacted())
    assert check(two, fx.clean())["verdict"] == "clean"
    assert one.get("/api/result")[2]["verdict"] == "leak"
    assert one.post("/api/fix", b"[]")[2]["removed"] == ["p1-1"]
    assert two.get("/api/fixed")[0] == 400


def test_only_a_few_files_stay_open(server):
    srv, url = server
    pages = [Page(url) for _ in range(web.MAX_OPEN_FILES + 2)]
    for page in pages:
        assert page.post("/api/open", fx.clean())[0] == 200
    assert (
        sum(desk.engine is not None for desk in srv.desks.values())
        == web.MAX_OPEN_FILES
    )
    assert pages[0].post("/api/scan?page=1")[0] == 409
    assert pages[-1].post("/api/scan?page=1")[0] == 200


# ------------------------------------------------------------- stopping things


@pytest.fixture(scope="module")
def slow_page():
    """Takes seconds to check, so a cancel after 0.3 s arrives in the middle. The tests
    see that in the answer: 409 means stopped, 200 would mean it was finished."""
    return covers.dense(4000)


def in_background(action):
    answers = []
    thread = threading.Thread(target=lambda: answers.append(action()))
    thread.start()
    return thread, answers


def test_cancel_answers_within_a_second_and_stops_the_work(page, slow_page):
    """Right after the file was opened, when it used to be ignored."""
    page.post("/api/open?file=1", slow_page)
    began = time.monotonic()
    thread, answers = in_background(lambda: page.post("/api/scan?page=1"))
    time.sleep(0.3)
    started = time.monotonic()
    assert page.post("/api/cancel?file=1")[0] == 200
    assert time.monotonic() - started < 1
    thread.join(timeout=5)
    assert time.monotonic() - began < 1.4, "the scan has to stop as well"
    assert answers[0][0] == 409
    assert page.post("/api/scan?page=1")[0] == 409, "the file is closed"


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [("GET", "/api/render?page=1&width=1600", b""), ("POST", "/api/fix", b"[]")],
)
def test_work_nobody_waits_for_is_stopped(server, page, method, path, body):
    """Drawing and fixing too, not only the check. The engine is held up on purpose, so
    that this does not depend on how fast it is."""
    page.post("/api/open?file=1", fx.fake_redacted())
    process = server[0].desks[page.token].engine.process
    os.kill(process.pid, signal.SIGSTOP)
    with by_hand(page, path, len(body), method) as link:
        link.sendall(body)
        time.sleep(0.3)
        assert process.is_alive()
    deadline = time.monotonic() + 2
    while process.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not process.is_alive()


def test_a_second_file_replaces_one_that_is_being_checked(page, slow_page):
    page.post("/api/open", slow_page)
    thread, answers = in_background(lambda: page.post("/api/scan?page=1"))
    time.sleep(0.3)
    started = time.monotonic()
    assert check(page, fx.fake_redacted())["verdict"] == "leak"
    assert time.monotonic() - started < 3
    thread.join(timeout=5)
    assert answers[0][0] == 409


def test_a_cancel_overtaken_by_the_next_file_does_not_stop_it(page, slow_page):
    """The app sends both at once and Firefox does not keep them in order."""
    page.post("/api/open?file=1", slow_page)
    opening, opened = in_background(
        lambda: page.post("/api/open?file=2", fx.fake_redacted())
    )
    time.sleep(0.05)
    assert page.post("/api/cancel?file=1")[0] == 200
    opening.join(timeout=10)
    assert opened[0][0] == 200
    time.sleep(1.1)  # however late it comes
    page.post("/api/cancel?file=1")
    assert page.post("/api/scan?page=1")[2]["verdict"] == "leak"


def test_a_file_that_comes_after_its_own_cancel_is_not_opened(server, page):
    assert page.post("/api/cancel?file=1")[0] == 200
    assert page.post("/api/open?file=1", fx.clean())[0] == 409
    assert server[0].desks[page.token].engine is None
    assert page.post("/api/open?file=2", fx.clean())[0] == 200


def test_an_older_file_that_comes_late_does_not_replace_a_newer_one(page):
    assert page.post("/api/open?file=2", fx.fake_redacted())[0] == 200
    assert page.post("/api/open?file=1", fx.clean())[0] == 409
    assert page.post("/api/scan?page=1")[2]["verdict"] == "leak"


@pytest.mark.parametrize("query", ["", "?file=", "?file=x"])
def test_a_cancel_has_to_name_its_file(page, query):
    page.post("/api/open?file=1", fx.clean())
    assert page.post(f"/api/cancel{query}")[0] == 400
    assert page.post("/api/scan?page=1")[0] == 200


def by_hand(page, path, length, method="POST"):
    """A call that the browser can give up on."""
    link = socket.create_connection(("127.0.0.1", page.url.port), timeout=10)
    link.sendall(
        f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nX-TrueRedact-Token: "
        f"{page.token}\r\nContent-Length: {length}\r\n\r\n".encode()
    )
    return link


def test_a_check_nobody_waits_for_is_stopped(server, page, slow_page):
    page.post("/api/open", slow_page)
    process = server[0].desks[page.token].engine.process
    with by_hand(page, "/api/scan?page=1", 0):
        time.sleep(0.3)
        assert process.is_alive()
    # Not join: the window waits for it as well, and for a moment only one of two
    # waiting threads knows that a process has ended
    deadline = time.monotonic() + 1
    while process.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not process.is_alive()


def test_an_upload_that_breaks_off_is_not_opened(server, page):
    with by_hand(page, "/api/open", 5000) as link:
        link.sendall(b"%PDF-1.7")
        time.sleep(0.2)
    time.sleep(0.2)
    assert server[0].desks[page.token].engine is None


def test_a_crash_in_the_pdf_library_does_not_end_the_window(server, page):
    srv, _ = server
    page.post("/api/open", fx.clean())
    srv.desks[page.token].engine.process.kill()
    status, _, body = page.post("/api/scan?page=1")
    assert (status, body) == (500, {"code": "crashed"})
    assert check(page, fx.fake_redacted())["verdict"] == "leak"


def test_python_files_in_the_current_folder_are_never_run(tmp_path):
    """Someone may start the window in a folder full of downloads."""
    planted, elsewhere = tmp_path / "planted", tmp_path / "elsewhere"
    planted.mkdir()
    elsewhere.mkdir()
    for name in ("multiprocessing", "pickle", "signal", "struct", "json", "pymupdf"):
        (planted / f"{name}.py").write_text(
            f"open({str(tmp_path / 'ran')!r}, 'a').write({name!r})\nraise SystemExit"
        )
    # A file in another folder, as the installed command is one
    command = elsewhere / "command.py"
    command.write_text(
        "import os, sys\n"
        "from trueredact import web\n"
        "if __name__ == '__main__':\n"
        "    before = dict(os.environ)\n"
        "    engine = web._Engine()\n"
        "    assert dict(os.environ) == before\n"
        "    data = open(sys.argv[1], 'rb').read()\n"
        "    info = engine.ask(lambda: False, 'open', data, 10, 10**6)\n"
        "    engine.stop()\n"
        "    print(info['page_count'])\n"
    )
    pdf = elsewhere / "file.pdf"
    pdf.write_bytes(fx.clean())
    done = subprocess.run(
        [sys.executable, command, pdf],
        cwd=planted,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert not (tmp_path / "ran").exists(), (tmp_path / "ran").read_text()
    assert (done.returncode, done.stdout) == (0, "1\n"), done.stderr


def test_quit_stops_the_server_and_the_engine(app):
    """Launched from a desktop icon there is no terminal to interrupt."""
    srv, url = web.build_server(app=app)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    page = Page(url)
    page.post("/api/open", fx.clean())
    process = srv.desks[page.token].engine.process
    assert page.post("/quit")[0] == 200
    thread.join(timeout=5)
    assert not thread.is_alive(), "server did not stop"
    srv.server_close()
    process.join(timeout=5)
    assert not process.is_alive(), "the engine did not stop"


# ----------------------------------------------------------------- the frontend


def test_the_built_app_in_the_package_is_found(tmp_path, monkeypatch, app):
    package = tmp_path / "site-packages" / "trueredact"
    package.mkdir(parents=True)
    monkeypatch.setattr(web, "_PACKAGE", package)
    assert web.find_app() is None
    app.rename(package / "app")
    assert web.find_app() == package / "app"


def test_a_source_checkout_uses_its_own_build(tmp_path, monkeypatch, app):
    package = tmp_path / "src" / "trueredact"
    package.mkdir(parents=True)
    (tmp_path / "pyproject.toml").touch()
    monkeypatch.setattr(web, "_PACKAGE", package)
    (tmp_path / "web").mkdir()
    app.rename(tmp_path / "web" / "dist")
    assert web.find_app() == tmp_path / "web" / "dist"
