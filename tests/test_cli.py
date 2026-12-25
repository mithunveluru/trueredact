import json
import os
import signal
import socket
import subprocess
import sys

import pymupdf
import pytest
from fixtures import generate_fixtures as fx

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
    assert child.returncode == EXIT_STOPPED
    assert b"Traceback" not in err
    assert b"stopped" in err and b"clean" not in out


# -------------------------------------------------------------------------- ui


def test_ui_on_a_busy_port_says_so_in_one_line(capsys):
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


def test_ui_on_a_forbidden_port_says_so_in_one_line(capsys, monkeypatch):
    def refuse(**_):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(web, "serve", refuse)
    assert main(["ui", "--no-browser", "--port", "80"]) == EXIT_ERROR
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1 and "80" in err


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
