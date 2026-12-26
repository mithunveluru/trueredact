import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request

import pymupdf
import pytest
from fixtures import generate_fixtures as fx
from test_fixer import raw
from test_fixer_pictures import HIDDEN, PAINT, pages

from trueredact import cli, web
from trueredact.cli import (
    EXIT_CLEAN,
    EXIT_ERROR,
    EXIT_LEAK,
    EXIT_STOPPED,
    EXIT_UNCERTAIN,
    main,
)


@pytest.fixture
def pdf(tmp_path):
    def build(name, data):
        path = tmp_path / name
        path.write_bytes(data)
        return str(path)

    return build


def scanned_page():
    """A photo of a page: there is no text to check, so nothing can be ruled out."""
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80))
    pix.clear_with(200)
    page.insert_image(page.rect, pixmap=pix)
    return doc.tobytes()


def test_installed_entry_point_help_exits_zero():
    """Covers the console-script wiring, which in-process tests cannot reach."""
    result = subprocess.run(
        ["trueredact", "--help"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert "scan" in result.stdout


def test_fake_redaction_exits_one_and_prints_the_hidden_text(pdf, capsys):
    code = main(["scan", pdf("bad.pdf", fx.fake_redacted())])
    out = capsys.readouterr().out
    assert code == EXIT_LEAK
    assert fx.SECRET in out
    assert "FAKE REDACTION FOUND" in out
    assert "page 1" in out


def test_clean_document_exits_zero(pdf, capsys):
    code = main(["scan", pdf("good.pdf", fx.clean())])
    assert code == EXIT_CLEAN
    assert "no fake redaction found" in capsys.readouterr().out


def test_properly_redacted_document_exits_zero(pdf):
    assert main(["scan", pdf("proper.pdf", fx.properly_redacted())]) == EXIT_CLEAN


def test_unauditable_page_exits_three_not_zero(pdf, capsys):
    """A document we could not fully audit must not report as all-clear."""
    code = main(["scan", pdf("scan.pdf", scanned_page())])
    assert code == EXIT_UNCERTAIN
    assert "could not be audited" in capsys.readouterr().out


def join(*parts):
    doc = pymupdf.open()
    for data in parts:
        doc.insert_pdf(pymupdf.open("pdf", data))
    data = doc.tobytes()
    doc.close()
    return data


def test_a_leak_outranks_uncertainty_in_the_exit_code(pdf):
    data = join(fx.fake_redacted(), scanned_page())
    assert main(["scan", pdf("both.pdf", data)]) == EXIT_LEAK


def test_unchecked_pages_are_named_right_after_the_leaks(pdf, capsys):
    """A reader who fixes the leak must not take the other pages as checked."""
    data = join(fx.fake_redacted(), scanned_page(), fx.clean(), scanned_page())
    main(["scan", pdf("both.pdf", data)])
    lines = capsys.readouterr().out.splitlines()
    (leak,) = [i for i, line in enumerate(lines) if "FAKE REDACTION FOUND" in line]
    assert lines[leak + 1].startswith("NOT FULLY CHECKED: page(s) 2, 4 ")


def test_unchecked_pages_are_named_when_there_is_no_leak(pdf, capsys):
    main(["scan", pdf("both.pdf", join(fx.clean(), scanned_page()))])
    out = capsys.readouterr().out
    assert "NOT FULLY CHECKED: page(s) 2 " in out
    assert "no fake redaction found on the pages that could be checked" in out


# --------------------------------------------------------------- error handling


def test_missing_file_exits_two_with_a_message_not_a_traceback(tmp_path, capsys):
    code = main(["scan", str(tmp_path / "nope.pdf")])
    captured = capsys.readouterr()
    assert code == EXIT_ERROR
    assert captured.err.startswith("error:")
    assert "Traceback" not in captured.err


def test_non_pdf_file_exits_two(pdf, capsys):
    code = main(["scan", pdf("fake.pdf", b"definitely not a pdf" * 20)])
    assert code == EXIT_ERROR
    assert "not a valid PDF" in capsys.readouterr().err


def test_page_cap_is_enforced_and_names_the_flag(pdf, capsys):
    code = main(["scan", pdf("x.pdf", fx.clean()), "--max-pages", "0"])
    assert code == EXIT_ERROR
    assert "--max-pages" in capsys.readouterr().err


def test_size_cap_is_enforced_and_names_the_flag(pdf, capsys):
    code = main(["scan", pdf("x.pdf", fx.clean()), "--max-file-size-mb", "0"])
    assert code == EXIT_ERROR
    assert "--max-file-size-mb" in capsys.readouterr().err


@pytest.mark.parametrize("flag", ["--json", "--html"])
def test_unwritable_report_destination_exits_two(pdf, tmp_path, capsys, flag):
    missing = tmp_path / "no-such-dir" / "report.out"
    code = main(["scan", pdf("good.pdf", fx.clean()), flag, str(missing)])
    err = capsys.readouterr().err
    assert code == EXIT_ERROR
    assert "could not write the" in err
    assert "no-such-dir" in err, "the message must name the path that failed"
    # Both reports share one handler, so the message has to say which one it was.
    assert flag.lstrip("-").upper() in err, "the message must name the failing format"


@pytest.mark.parametrize("flag", ["--json", "--html"])
def test_a_leak_survives_a_report_that_cannot_be_written(pdf, tmp_path, capsys, flag):
    """Exit 2 says "the scan could not run", which is a lie about a document whose
    leak was already established. The verdict outranks the missing file."""
    missing = tmp_path / "no-such-dir" / "report.out"
    code = main(["scan", pdf("bad.pdf", fx.fake_redacted()), flag, str(missing)])
    captured = capsys.readouterr()
    assert code == EXIT_LEAK
    assert "FAKE REDACTION FOUND" in captured.out
    assert fx.SECRET in captured.out
    assert "could not write the" in captured.err


def test_a_leak_survives_a_page_that_cannot_be_rendered(pdf, tmp_path, capsys):
    """MuPDF refuses to rasterize an oversized page. The preview illustrates a
    finding; it is not the evidence, so losing it must not lose the leak."""
    out = tmp_path / "report.html"
    code = main(["scan", pdf("huge.pdf", fx.unrenderable_page()), "--html", str(out)])
    captured = capsys.readouterr()

    assert code == EXIT_LEAK
    assert "FAKE REDACTION FOUND" in captured.out
    assert fx.SECRET in out.read_text(encoding="utf-8")
    assert "<img" not in out.read_text(encoding="utf-8"), "no preview was renderable"


@pytest.fixture
def leaky(pdf):
    return pdf("bad.pdf", fx.fake_redacted())


@pytest.mark.parametrize("flag", ["--json", "--html"])
@pytest.mark.parametrize("form", ["same", "relative", "symlink", "hardlink"])
def test_a_report_may_never_overwrite_the_input(
    leaky, tmp_path, capsys, monkeypatch, flag, form
):
    target = tmp_path / "other.pdf"
    if form == "same":
        target = leaky
    elif form == "relative":
        (tmp_path / "sub").mkdir()
        monkeypatch.chdir(tmp_path)
        target = "sub/../bad.pdf"
    elif form == "symlink":
        target.symlink_to(leaky)
    else:
        os.link(leaky, target)

    # The other report is fine, and still must not be written
    other = tmp_path / "other.out"
    code = main(
        ["scan", leaky, flag, str(target)]
        + [{"--json": "--html", "--html": "--json"}[flag], str(other)]
    )
    captured = capsys.readouterr()
    assert code == EXIT_ERROR
    assert "would overwrite" in captured.err and flag in captured.err
    assert captured.out == ""
    assert not other.exists()
    with open(leaky, "rb") as fh:
        assert fh.read().startswith(b"%PDF-")


@pytest.mark.parametrize("form", ["same", "relative", "symlink"])
def test_the_two_reports_may_not_share_a_file(
    leaky, tmp_path, capsys, monkeypatch, form
):
    monkeypatch.chdir(tmp_path)
    first, second = tmp_path / "out", tmp_path / "out"
    if form == "relative":
        second = "./out"
    elif form == "symlink":
        second = tmp_path / "link"
        second.symlink_to(first)  # dangling: neither file exists yet
    code = main(["scan", leaky, "--json", str(first), "--html", str(second)])
    assert code == EXIT_ERROR
    assert "same file" in capsys.readouterr().err
    assert not first.exists()


def test_an_empty_report_path_is_an_error_not_ignored(pdf, capsys):
    """--json "$UNSET" must not look like a report was written."""
    assert main(["scan", pdf("good.pdf", fx.clean()), "--json", ""]) == EXIT_ERROR
    assert "could not write the JSON report" in capsys.readouterr().err


NO_PAGES = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n"
)


@pytest.mark.parametrize("verbose", [[], ["-v"]])
@pytest.mark.parametrize(
    "case",
    ["missing", "folder", "forbidden", "empty", "broken", "locked", "no pages", "null"],
)
def test_unreadable_input_gives_one_line_and_no_traceback(
    pdf, tmp_path, capfd, case, verbose
):
    data = {
        "forbidden": fx.clean(),
        "empty": b"",
        "broken": b"%PDF-1.7\n" + bytes(range(256)) * 40,
        "locked": fx.encrypted(),
        "no pages": NO_PAGES,
    }.get(case)
    if data is not None:
        path = pdf("input.pdf", data)
    else:
        path = {
            "missing": str(tmp_path / "nope.pdf"),
            "folder": str(tmp_path),
            "null": "a\0b.pdf",
        }[case]
    if case == "forbidden":
        os.chmod(path, 0)
        if os.access(path, os.R_OK):
            pytest.skip("this user may read every file")

    assert main(["scan", path, *verbose]) == EXIT_ERROR
    captured = capfd.readouterr()
    assert captured.err.splitlines()[-1].startswith("error: ")
    assert "Traceback" not in captured.err
    assert "unexpected" not in captured.err
    assert "clean" not in captured.out


def run(*args, **kwargs):
    return subprocess.run(
        [sys.executable, "-m", "trueredact.cli", *args],
        stderr=subprocess.PIPE,
        check=False,
        timeout=60,
        **kwargs,
    )


def test_text_the_terminal_cannot_print_is_escaped(tmp_path):
    path = tmp_path / "caf\u00e9.pdf"
    path.write_bytes(fx.fake_redacted())
    result = run(
        "scan",
        str(path),
        stdout=subprocess.PIPE,
        env={**os.environ, "PYTHONIOENCODING": "ascii"},
    )
    assert result.returncode == EXIT_LEAK, result.stderr
    assert fx.SECRET.encode() in result.stdout
    assert b"caf\\xe9.pdf" in result.stdout
    assert result.stderr == b""


def test_malformed_unicode_in_the_file_does_not_hide_the_leak(
    leaky, capsys, monkeypatch
):
    from dataclasses import replace

    real = cli.build_report

    def broken(doc, path):
        report = real(doc, path)
        findings = tuple(
            replace(
                f,
                reason=f.reason + "\ud800",
                covered=tuple(replace(c, text="Jane\udfff") for c in f.covered),
            )
            for f in report.findings
        )
        return replace(report, findings=findings)

    monkeypatch.setattr(cli, "build_report", broken)
    assert main(["scan", leaky]) == EXIT_LEAK
    assert "Jane" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="pipes behave differently there")
@pytest.mark.parametrize(
    "args", [["scan", "bad.pdf", "--json", "out.json"], ["--help"]]
)
def test_a_closed_pipe_keeps_the_exit_code_and_the_report(leaky, tmp_path, args):
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        result = run(*args, stdout=write_end, cwd=tmp_path)
    finally:
        os.close(write_end)
    assert result.stderr == b""
    if args[0] == "scan":
        assert result.returncode == EXIT_LEAK
        assert json.loads((tmp_path / "out.json").read_text())["has_leak"] is True
    else:
        assert result.returncode == 0


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full")
def test_a_full_disk_is_reported_and_the_verdict_survives(leaky):
    with open("/dev/full", "wb") as full:
        result = run("scan", leaky, stdout=full)
    assert result.returncode == EXIT_LEAK
    assert b"Traceback" not in result.stderr
    assert b"could not print the result" in result.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="no SIGINT for a child there")
def test_ctrl_c_during_a_scan_stops_quietly(leaky):
    code = (
        "import sys, time\n"
        "from trueredact import cli\n"
        "def slow(doc, path):\n"
        "    print('scanning', flush=True)\n"
        "    time.sleep(30)\n"
        "cli.build_report = slow\n"
        "sys.exit(cli.main(['scan', sys.argv[1]]))\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", code, leaky],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert child.stdout.readline() == b"scanning\n"
    child.send_signal(signal.SIGINT)
    out, err = child.communicate(timeout=20)
    assert child.returncode == -signal.SIGINT, "a shell calls this 130"
    assert err == b"" and b"clean" not in out


@pytest.mark.skipif(sys.platform == "win32", reason="no SIGINT for a child there")
@pytest.mark.parametrize("step", ["scan", "fix", "fixing"])
def test_one_ctrl_c_ends_a_long_call_into_the_pdf_library(leaky, tmp_path, step):
    """Python runs its own handlers only between two steps of Python. PyDLL keeps the
    interpreter locked during the call, as PyMuPDF does."""
    code = (
        "import ctypes, sys\n"
        "from trueredact import cli\n"
        "def stuck(*args, **kwargs):\n"
        "    print('working', flush=True)\n"
        "    ctypes.PyDLL(None).sleep(10)\n"
        "if sys.argv[1] == 'fixing':\n"
        "    cli.Session.fix = stuck\n"
        "else:\n"
        "    cli.build_report = cli.Session = stuck\n"
        "sys.exit(cli.main([sys.argv[1][:3].replace('sca', 'scan'), sys.argv[2]]))\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", code, step, leaky],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert child.stdout.readline() == b"working\n"
    time.sleep(0.2)
    started = time.monotonic()
    child.send_signal(signal.SIGINT)
    _, err = child.communicate(timeout=20)
    assert time.monotonic() - started < 1
    assert child.returncode == -signal.SIGINT
    assert err == b""
    assert [p.name for p in tmp_path.iterdir()] == ["bad.pdf"]


@pytest.mark.skipif(sys.platform == "win32", reason="no SIGINT for a child there")
def test_an_ignored_interrupt_stays_ignored(leaky):
    """As under nohup, or in the background of a script."""
    code = (
        "import signal, sys\n"
        "from trueredact import cli\n"
        "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
        "real = cli.build_report\n"
        "def report(*args):\n"
        "    signal.raise_signal(signal.SIGINT)\n"
        "    return real(*args)\n"
        "cli.build_report = report\n"
        "sys.exit(cli.main(['scan', sys.argv[1]]))\n"
    )
    result = subprocess.run([sys.executable, "-c", code, leaky], check=False)
    assert result.returncode == EXIT_LEAK


@pytest.mark.skipif(sys.platform == "win32", reason="no SIGINT for a child there")
def test_ctrl_c_leaves_no_half_written_file(leaky, tmp_path):
    code = (
        "import os, sys, time\n"
        "from trueredact import cli\n"
        "real = os.write\n"
        "def slow(fd, data):\n"
        "    if fd > 2:\n"
        "        real(fd, bytes(data[:10]))\n"
        "        print('writing', flush=True)\n"
        "        time.sleep(10)\n"
        "    return real(fd, data)\n"
        "os.write = slow\n"
        "sys.exit(cli.main(['fix', sys.argv[1]]))\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", code, leaky],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert child.stdout.readline() == b"writing\n"
    child.send_signal(signal.SIGINT)
    child.communicate(timeout=20)
    assert child.returncode == EXIT_STOPPED
    assert [p.name for p in tmp_path.iterdir()] == ["bad.pdf"]


def test_the_interrupt_handler_of_the_caller_comes_back(leaky):
    before = signal.getsignal(signal.SIGINT)
    main(["scan", leaky])
    assert signal.getsignal(signal.SIGINT) is before


# ------------------------------------------------------ names that try to deceive


NASTY = "a\nno fake redaction found\r\u202egpj.\u2066\u200f\u2028\x1b[2J\x85.pdf"
STEERS = "\r\u202e\u2066\u200f\u2028\x1b\x85"


@pytest.mark.skipif(sys.platform == "win32", reason="no such names there")
@pytest.mark.parametrize(
    "case",
    [
        "scan",
        "fix",
        "not a pdf",
        "missing",
        "reports",
        "conflict",
        "exists",
        "argument",
    ],
)
def test_a_file_name_cannot_fake_a_line_or_turn_the_text(pdf, tmp_path, capfd, case):
    if case == "missing":
        path = str(tmp_path / NASTY)
    else:
        path = pdf(NASTY, b"junk" if case == "not a pdf" else fx.fake_redacted())
    report = str(tmp_path / ("report" + NASTY))
    if case == "argument":
        with pytest.raises(SystemExit):
            main(["scan", path, NASTY])
    elif case in ("reports", "conflict", "exists"):
        if case == "exists":
            open(report, "w").close()
        main(["scan", path, "--json", path if case == "conflict" else report])
    else:
        main(["fix" if case == "fix" else "scan", path])
        if case == "fix":
            main(["fix", path])
    captured = capfd.readouterr()
    said = captured.out + captured.err
    assert not set(said) & set(STEERS)
    assert not [x for x in said.splitlines() if x.startswith("no fake redaction")]
    assert "\\u202e" in said, "it is shown, not dropped"


def test_recovered_text_cannot_fake_a_line_or_turn_the_text(leaky, capsys, monkeypatch):
    from dataclasses import replace

    real = cli.build_report

    def nasty(doc, path):
        report = real(doc, path)
        findings = tuple(
            replace(
                f,
                reason=NASTY,
                covered=tuple(replace(c, text=NASTY) for c in f.covered),
            )
            for f in report.findings
        )
        return replace(report, findings=findings)

    monkeypatch.setattr(cli, "build_report", nasty)
    main(["scan", leaky])
    out = capsys.readouterr().out
    assert not set(out) & set(STEERS)
    assert not [x for x in out.splitlines() if x.startswith("no fake redaction")]


def test_letters_that_join_or_part_are_left_alone(pdf, capsys):
    """Persian and Hindi file names need them, and they turn nothing around."""
    main(["scan", pdf("\u0645\u06cc\u200c\u0634\u0648\u062f.pdf", fx.clean())])
    assert "\u0645\u06cc\u200c\u0634\u0648\u062f.pdf" in capsys.readouterr().out


# ------------------------------------------------------------- reports are private


@pytest.mark.parametrize("flag", ["--json", "--html"])
@pytest.mark.parametrize("form", ["file", "link", "dangling link", "folder"])
def test_a_report_never_replaces_what_is_there(leaky, tmp_path, capsys, flag, form):
    target, other = tmp_path / "report", tmp_path / "other"
    if form == "folder":
        target.mkdir()
    elif form == "file":
        target.write_text("mine")
    else:
        target.symlink_to(other)
        if form == "link":
            other.write_text("mine")
    assert main(["scan", leaky, flag, str(target)]) == EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.out == "", "refused before the work"
    assert flag in captured.err and "already exists" in captured.err
    assert "--force" in captured.err
    if form in ("file", "link"):
        assert target.read_text() == "mine"
    assert other.exists() == (form == "link")


@pytest.mark.parametrize("flag", ["--json", "--html"])
def test_force_replaces_a_report_and_never_what_a_link_points_to(leaky, tmp_path, flag):
    report, other = tmp_path / "report", tmp_path / "other"
    report.write_text("old")
    assert main(["scan", leaky, flag, str(report), "--force"]) == EXIT_LEAK
    assert fx.SECRET in report.read_text(encoding="utf-8")

    other.write_text("mine")
    report.unlink()
    report.symlink_to(other)
    assert main(["scan", leaky, flag, str(report), "--force"]) == EXIT_LEAK
    assert other.read_text() == "mine"
    assert not report.is_symlink() and fx.SECRET in report.read_text(encoding="utf-8")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bad.pdf", "other", "report"]


@pytest.mark.parametrize("form", ["same", "symlink", "hardlink"])
def test_force_still_never_touches_the_input(leaky, tmp_path, capsys, form):
    target = tmp_path / "other.pdf"
    if form == "same":
        target = leaky
    elif form == "symlink":
        target.symlink_to(leaky)
    else:
        os.link(leaky, target)
    assert main(["scan", leaky, "--json", str(target), "--force"]) == EXIT_ERROR
    assert "would overwrite" in capsys.readouterr().err
    with open(leaky, "rb") as fh:
        assert fh.read().startswith(b"%PDF-")


def test_force_does_not_replace_a_folder_or_a_device(leaky, tmp_path, capsys):
    folder = tmp_path / "folder"
    folder.mkdir()
    for target in [folder, *(["/dev/null"] if os.path.exists("/dev/null") else [])]:
        assert main(["scan", leaky, "--json", str(target), "--force"]) == EXIT_ERROR
        assert "not a normal file" in capsys.readouterr().err
    assert folder.is_dir()


@pytest.mark.skipif(sys.platform == "win32", reason="no such file modes there")
@pytest.mark.parametrize("force", [[], ["--force"]])
def test_reports_are_no_more_open_than_the_file(leaky, tmp_path, force):
    os.chmod(leaky, 0o600)
    reports = [tmp_path / "r.json", tmp_path / "r.html"]
    if force:
        for path in reports:
            path.touch(0o664)
    main(["scan", leaky, "--json", str(reports[0]), "--html", str(reports[1]), *force])
    assert [p.stat().st_mode & 0o777 for p in reports] == [0o600, 0o600]


def test_a_report_that_cannot_be_built_leaves_the_old_file_alone(
    leaky, tmp_path, monkeypatch
):
    report = tmp_path / "r.json"
    report.write_text("old")

    def fail(_report):
        raise RuntimeError("no")

    monkeypatch.setattr(cli.report_json, "dumps", fail)
    assert main(["scan", leaky, "--json", str(report), "--force"]) == EXIT_LEAK
    assert report.read_text() == "old"


# --------------------------------------------------------------- what was not checked


def everything():
    doc = pymupdf.open("pdf", join(fx.fake_redacted(), scanned_page()))
    doc.embfile_add("notes.txt", b"hello")
    doc.set_metadata({"title": "Letter to Maria"})
    return doc.tobytes()


@pytest.mark.parametrize(
    "build", [fx.clean, fx.fake_redacted, fx.photo_over_text, scanned_page, everything]
)
def test_a_scan_says_what_was_not_checked_like_fix_and_the_window(pdf, capsys, build):
    data = build()
    path = pdf("x.pdf", data)
    main(["scan", path])
    said = [x for x in capsys.readouterr().out.splitlines() if x.startswith("Still ")]
    main(["fix", path])
    fixed = [x for x in capsys.readouterr().out.splitlines() if x.startswith("Still ")]
    assert said == fixed and len(said) == 1
    assert "names that were never covered" in said[0]
    if build is everything:
        for words in ("text inside pictures", "attached files", "document properties"):
            assert words in said[0]


def paperclip():
    doc = pymupdf.open("pdf", fx.clean())
    doc[0].add_file_annot((20, 20), b"hello", "notes.txt")
    return doc.tobytes()


def associated():
    """How PDF/A-3 ties a file to the document, here without listing it by name."""
    doc = pymupdf.open("pdf", fx.clean())
    data, spec = doc.get_new_xref(), doc.get_new_xref()
    doc.update_object(data, "<</Type/EmbeddedFile>>")
    doc.update_stream(data, b"hello")
    doc.update_object(spec, f"<</Type/Filespec/F(a.xml)/EF<</F {data} 0 R>>>>")
    doc.xref_set_key(doc.pdf_catalog(), "AF", f"[{spec} 0 R]")
    return doc.tobytes()


@pytest.mark.parametrize("build", [paperclip, associated, everything])
def test_every_kind_of_attached_file_is_mentioned(pdf, capsys, build):
    main(["scan", pdf("x.pdf", build())])
    assert "attached files" in capsys.readouterr().out


def test_files_are_not_mentioned_where_there_are_none(pdf, capsys):
    doc = pymupdf.open("pdf", fx.clean())
    doc[0].add_text_annot((20, 20), "a comment")
    main(["scan", pdf("x.pdf", doc.tobytes())])
    assert "attached files" not in capsys.readouterr().out


# -------------------------------------------------------------------------- ui


@pytest.fixture
def built(monkeypatch, tmp_path):
    """The window needs its built files, which need Node to make."""
    monkeypatch.setattr(web, "find_app", lambda: tmp_path)


def test_ui_without_its_files_says_how_to_get_them(capsys, monkeypatch):
    monkeypatch.setattr(web, "find_app", lambda: None)
    monkeypatch.setattr(web, "serve", lambda **_: pytest.fail("must not start"))
    assert main(["ui", "--no-browser"]) == EXIT_ERROR
    err = capsys.readouterr().err
    assert err.startswith("error: ") and "Traceback" not in err
    assert "node scripts/build-local.mjs" in err and "/releases" in err
    assert "scan" in err, "the rest still works"


def test_ui_on_a_busy_port_says_so_in_one_line(capsys, built):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        assert main(["ui", "--no-browser", "--port", str(port)]) == EXIT_ERROR
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1
    assert str(port) in err and "in use" in err


@pytest.mark.parametrize("port", ["-1", "65536", "99999999999999999999", "abc", ""])
def test_ui_with_an_invalid_port_says_so_in_one_line(capsys, monkeypatch, port):
    monkeypatch.setattr(web, "serve", lambda **_: pytest.fail("must not start"))
    assert main(["ui", "--no-browser", f"--port={port}"]) == EXIT_ERROR
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1
    assert "65535" in err


def test_ui_on_a_forbidden_port_says_so_in_one_line(capsys, monkeypatch, built):
    def refuse(**_):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(web, "serve", refuse)
    assert main(["ui", "--no-browser", "--port", "80"]) == EXIT_ERROR
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1 and "80" in err


@pytest.mark.skipif(sys.platform == "win32", reason="no SIGINT for a child there")
def test_ctrl_c_closes_the_window_and_its_engine(tmp_path):
    (tmp_path / "index.html").write_text("<head></head>")
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from trueredact import cli, web\n"
        "if __name__ == '__main__':\n"
        "    web.find_app = lambda: Path(sys.argv[1])\n"
        "    sys.exit(cli.main(['ui', '--no-browser']))\n"
    )
    (tmp_path / "start.py").write_text(code)
    child = subprocess.Popen(
        [sys.executable, str(tmp_path / "start.py"), str(tmp_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = child.stdout.readline().split()[-1]
    assert url.startswith("http://127.0.0.1:")
    with urllib.request.urlopen(url, timeout=10) as answer:
        assert b"trueredact-token" in answer.read()
    child.send_signal(signal.SIGINT)
    out, err = child.communicate(timeout=20)
    assert child.returncode == 0
    assert "stopped" in out and err == ""


def test_no_arguments_is_a_usage_error_not_a_crash():
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2


# ------------------------------------------------------------------ json output


def test_json_report_is_written_and_matches_the_schema(pdf, tmp_path):
    out = tmp_path / "report.json"
    code = main(["scan", pdf("bad.pdf", fx.fake_redacted()), "--json", str(out)])
    assert code == EXIT_LEAK

    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["has_leak"] is True
    assert data["page_count"] == 1
    assert data["summary"]["fake_redaction"] == 1
    (finding,) = [f for f in data["findings"] if f["verdict"] == "fake_redaction"]
    assert finding["recovered_text"] == fx.SECRET
    assert finding["shape"]["fill_color"] == [0.0, 0.0, 0.0]
    assert "confidence" not in finding


def test_json_is_written_even_when_the_document_is_clean(pdf, tmp_path):
    out = tmp_path / "report.json"
    assert main(["scan", pdf("good.pdf", fx.clean()), "--json", str(out)]) == EXIT_CLEAN
    assert json.loads(out.read_text(encoding="utf-8"))["has_leak"] is False


# --------------------------------------------------------------------- verbose


def test_verbose_lists_clean_pages_and_plain_output_does_not(pdf, capsys):
    path = pdf("good.pdf", fx.clean())

    main(["scan", path])
    assert "ok    page 1" not in capsys.readouterr().out

    main(["scan", path, "-v"])
    assert "ok    page 1" in capsys.readouterr().out


# ------------------------------------------------------------------ fixed copy


def partly_fixable():
    """A leak that can be taken out, then one on a page that stops making sense."""
    doc = pymupdf.open("pdf", fx.fake_redacted())
    page = doc.new_page()
    page.insert_text((60, 70), "Ingrid Solberg", fontsize=12)
    page.draw_rect((50, 55, 200, 76), color=None, fill=(0, 0, 0))
    page.clean_contents()
    (xref,) = page.get_contents()
    doc.update_stream(xref, doc.xref_stream(xref) + b" (((( << 1 2 [")
    return doc.tobytes()


def words(path):
    with pymupdf.open(path) as doc:
        return "\n".join(page.get_text() for page in doc)


def test_fix_writes_a_copy_without_the_hidden_text(leaky, tmp_path, capsys):
    before = (tmp_path / "bad.pdf").read_bytes()
    assert main(["fix", leaky]) == EXIT_CLEAN
    out = capsys.readouterr().out
    copy = tmp_path / "bad-fixed.pdf"
    assert fx.SECRET not in words(copy)
    assert main(["scan", str(copy)]) == EXIT_CLEAN
    assert (tmp_path / "bad.pdf").read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bad-fixed.pdf", "bad.pdf"]

    assert f"page 1: {fx.SECRET!r}" in out, "it must say what was removed"
    for check in (
        "A new check finds no hidden text in the fixed places",
        "We searched the file for the removed words and found none left",
        "All other text on the pages is still there",
    ):
        assert f"passed  {check}" in out
    assert "names that were never covered" in out
    assert str(copy) in out


@pytest.mark.parametrize("name", ["bad.pdf", "bad.PDF", "bad"])
def test_the_copy_is_named_after_the_file(pdf, tmp_path, name):
    main(["fix", pdf(name, fx.fake_redacted())])
    assert (tmp_path / "bad-fixed.pdf").exists()


@pytest.mark.parametrize("form", ["file", "dangling link"])
def test_fix_never_overwrites_an_existing_file(leaky, tmp_path, capsys, form):
    target = tmp_path / "bad-fixed.pdf"
    if form == "file":
        target.write_bytes(b"mine")
    else:
        target.symlink_to(tmp_path / "elsewhere.pdf")
    assert main(["fix", leaky]) == EXIT_ERROR
    captured = capsys.readouterr()
    assert "already exists" in captured.err and "bad-fixed.pdf" in captured.err
    if form == "file":
        assert target.read_bytes() == b"mine"
    assert not (tmp_path / "elsewhere.pdf").exists()


def test_fix_with_nothing_to_remove_writes_nothing(pdf, tmp_path, capsys):
    assert main(["fix", pdf("good.pdf", fx.clean())]) == EXIT_CLEAN
    out = capsys.readouterr().out
    assert "no copy was made" in out
    assert [p.name for p in tmp_path.iterdir()] == ["good.pdf"]


def test_fix_leaves_uncertain_places_unless_they_are_named(pdf, tmp_path, capsys):
    path = pdf("maybe.pdf", fx.photo_over_text())
    assert main(["fix", path]) == EXIT_UNCERTAIN
    out = capsys.readouterr().out
    assert "p1-1" in out and "--include" in out
    assert not (tmp_path / "maybe-fixed.pdf").exists()

    assert main(["fix", path, "--include", "p1-1"]) == EXIT_CLEAN
    assert (tmp_path / "maybe-fixed.pdf").exists()


def test_fix_with_an_unknown_place_says_so(leaky, tmp_path, capsys):
    assert main(["fix", leaky, "--include", "p9-9"]) == EXIT_ERROR
    err = capsys.readouterr().err
    assert "p9-9" in err and "unexpected" not in err
    assert not (tmp_path / "bad-fixed.pdf").exists()


def test_a_partly_fixed_copy_says_that_text_is_still_there(tmp_path, capsys):
    path = tmp_path / "form.pdf"
    path.write_bytes(partly_fixable())
    assert main(["fix", str(path)]) == EXIT_LEAK
    out = capsys.readouterr().out
    assert not (tmp_path / "form-fixed.pdf").exists()
    copy = tmp_path / "form-partly-fixed.pdf"
    assert fx.SECRET not in words(copy)
    assert "TEXT IS STILL IN THE NEW COPY" in out
    assert "by hand" in out
    assert str(copy) in out


@pytest.mark.parametrize("failed", ["rescan", "text_gone", "neighbours_kept"])
def test_a_copy_that_fails_a_check_is_not_written(
    leaky, tmp_path, capsys, monkeypatch, failed
):
    checks = dict.fromkeys(("rescan", "text_gone", "neighbours_kept"), True)
    answer = {
        "ok": False,
        "data": None,
        "removed": [],
        "checks": {**checks, failed: False},
        "manual": ["p1-1"],
        "notes": [],
        "elsewhere": [],
        "pictures": [],
        "left": [],
    }
    monkeypatch.setattr(cli.Session, "fix", lambda self, include: answer)
    assert main(["fix", leaky]) == EXIT_LEAK
    out = capsys.readouterr().out
    assert "FAILED" in out and "no copy was made" in out
    assert [p.name for p in tmp_path.iterdir()] == ["bad.pdf"]


def test_fix_says_why_there_is_no_copy(leaky, tmp_path, capsys, monkeypatch):
    answer = {
        "ok": False,
        "data": None,
        "removed": [],
        "checks": dict.fromkeys(("rescan", "text_gone", "neighbours_kept"), False),
        "manual": ["p1-1"],
        "notes": [],
        "elsewhere": [],
        "pictures": [],
        "left": [],
        "reason": "a part of the file cannot be read\x1b[2J",
    }
    monkeypatch.setattr(cli.Session, "fix", lambda self, include: answer)
    assert main(["fix", leaky]) == EXIT_LEAK
    out = capsys.readouterr().out
    assert "no copy was made: a part of the file cannot be read" in out
    assert "\x1b" not in out
    assert "checked the new copy" not in out, "there was none"
    assert [p.name for p in tmp_path.iterdir()] == ["bad.pdf"]


def test_fix_tells_about_a_signature(leaky, capsys, monkeypatch):
    real = cli.Session.fix
    monkeypatch.setattr(
        cli.Session,
        "fix",
        lambda self, include: {
            **real(self, include),
            "notes": ["signature", "marks_left"],
        },
    )
    main(["fix", leaky])
    out = capsys.readouterr().out
    assert "signature no longer matches" in out
    assert "removal marks had no text under them" in out


@pytest.mark.skipif(sys.platform == "win32", reason="no such file modes there")
def test_the_copy_is_no_more_open_than_the_file(leaky, tmp_path):
    os.chmod(leaky, 0o600)
    main(["fix", leaky])
    assert (tmp_path / "bad-fixed.pdf").stat().st_mode & 0o777 == 0o600


def test_a_copy_that_cannot_be_written_in_full_is_removed(
    leaky, tmp_path, capsys, monkeypatch
):
    def full_disk(fd, data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cli.os, "write", full_disk)
    assert main(["fix", leaky]) == EXIT_ERROR
    err = capsys.readouterr().err
    assert "No space left" in err and "Traceback" not in err
    assert [p.name for p in tmp_path.iterdir()] == ["bad.pdf"]


@pytest.mark.parametrize(
    "data",
    [b"", b"not a pdf" * 50, fx.encrypted()],
    ids=["empty", "not a pdf", "locked"],
)
def test_fix_on_a_file_that_cannot_be_read(pdf, tmp_path, capsys, data):
    assert main(["fix", pdf("x.pdf", data)]) == EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.err.startswith("error: ") and "Traceback" not in captured.err
    assert [p.name for p in tmp_path.iterdir()] == ["x.pdf"]


@pytest.mark.parametrize("command", ["scan", "fix"])
@pytest.mark.parametrize("verbose", [[], ["-v"]])
def test_a_crash_gives_an_error_line(leaky, capsys, monkeypatch, command, verbose):
    def crash(*args, **kwargs):
        raise RuntimeError("no such thing")

    monkeypatch.setattr(cli, "build_report", crash)
    monkeypatch.setattr(cli.Session, "scan_page", crash)
    assert main([command, leaky, *verbose]) == EXIT_ERROR
    err = capsys.readouterr().err
    assert "error: unexpected RuntimeError: no such thing\n" in err
    assert ("Traceback" in err) == bool(verbose)


def test_no_answer_ever_promises_safety(leaky, pdf, capsys):
    main(["fix", leaky])
    main(["fix", pdf("good.pdf", fx.clean())])
    main(["fix", pdf("maybe.pdf", fx.photo_over_text())])
    out = capsys.readouterr().out.lower()
    for word in ("safe", "secure", "guarantee", "100 percent"):
        assert word not in out


def test_control_characters_cannot_steer_the_terminal(pdf, capsys):
    main(["scan", pdf("a\x1b[2Jb\x9b.pdf", fx.clean())])
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x9b" not in out
    assert "a\\x1b[2Jb\\x9b.pdf" in out


def test_fix_names_the_pages_where_the_words_still_stand(tmp_path, capsys):
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page().insert_text((50, 100), "Signed by Eleanor Whitcombe")
    doc[0].draw_rect(pymupdf.Rect(100, 86, 260, 104), color=None, fill=(0, 0, 0))
    source = tmp_path / "contract.pdf"
    source.write_bytes(doc.tobytes())
    assert main(["fix", str(source)]) == EXIT_UNCERTAIN
    printed = capsys.readouterr().out
    assert "THESE WORDS CAN STILL BE READ, nobody covered them there:" in printed
    assert "page 2: 'Eleanor Whitcombe'" in printed
    assert "found them only where they are uncovered" in printed
    assert "found none left" not in printed


def test_fix_says_where_the_same_picture_is_shown_again(tmp_path, capsys):
    source = tmp_path / "scan.pdf"
    source.write_bytes(pages(PAINT + HIDDEN, PAINT))
    assert main(["fix", str(source)]) == EXIT_UNCERTAIN
    printed = capsys.readouterr().out
    assert "THE SAME PICTURE IS SHOWN AGAIN" in printed and "  page 2\n" in printed
    assert "found them only in the places named below" in printed
    assert "found none left" not in printed


def test_fix_does_not_say_none_left_beside_an_undecided_place(tmp_path, capsys):
    source = tmp_path / "cut.pdf"
    source.write_bytes(
        raw(
            "BT /helv 12 Tf 50 240 Td (Mary Jones) Tj ET 0 g 40 235 200 16 re f "
            "q 0 0 1 1 re W n BT /helv 12 Tf 50 100 Td (Mary Jones) Tj ET Q"
        )
    )
    assert main(["fix", str(source)]) == EXIT_UNCERTAIN
    printed = capsys.readouterr().out
    assert "found none left" not in printed
    assert "found them only in the places named below" in printed


def test_ordinary_words_that_stay_are_no_reason_for_doubt(tmp_path, capsys):
    source = tmp_path / "letter.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), "the case of Eleanor Whitcombe")
    page.draw_rect(pymupdf.Rect(45, 86, 300, 104), color=None, fill=(0, 0, 0))
    page.insert_text((50, 200), "This is the case.")
    source.write_bytes(doc.tobytes())
    assert main(["fix", str(source)]) == EXIT_CLEAN
    printed = capsys.readouterr().out
    assert "found none left" not in printed
    assert "found them only where they are uncovered" in printed
