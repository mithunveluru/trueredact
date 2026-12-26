"""Command-line entry point: argument parsing, orchestration, and exit codes.

A thin shell over `core`. Everything decidable lives in the pure modules; this file
only wires them together and decides how to say the result out loud.
"""

import argparse
import errno
import io
import os
import re
import secrets
import shlex
import signal
import stat
import sys
import threading
import traceback
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pymupdf

from .core import report_html, report_json
from .core.attachments import has_attachments
from .core.detector import detect_document
from .core.extractor import extract_document, page_images
from .core.loader import DEFAULT_MAX_FILE_SIZE_MB, DEFAULT_MAX_PAGES, LoadError, load
from .core.models import Finding, ScanReport, Verdict
from .session import EngineError, Session

EXIT_CLEAN = 0
EXIT_LEAK = 1
EXIT_ERROR = 2
EXIT_UNCERTAIN = 3
"""Scan completed and found no leak, but some pages could not be audited.

Deliberately distinct from EXIT_CLEAN: reporting "all clear" for a document whose
pages we could not read would be exactly the false assurance this tool exists to
prevent. See DECISIONS.md.
"""
EXIT_STOPPED = 130
"""Stopped with Ctrl+C, the number shells use for it."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        super().error(_one_line(message))  # it repeats what was typed


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="trueredact",
        description="Detect text left extractable underneath 'redaction' shapes in a PDF.",
        epilog=(
            f"exit codes: {EXIT_CLEAN} no leak found, {EXIT_LEAK} leak found, "
            f"{EXIT_ERROR} scan could not run, {EXIT_UNCERTAIN} no leak found but "
            f"some pages could not be audited, {EXIT_STOPPED} stopped with Ctrl+C. "
            f"fix uses the same numbers for what is left: {EXIT_LEAK} means hidden text "
            f"is still there, {EXIT_UNCERTAIN} that there are places to look at yourself."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="scan a PDF for fake redactions")
    scan.add_argument("pdf", help="path to the PDF file to audit")
    scan.add_argument("--json", metavar="PATH", help="write a JSON report to PATH")
    scan.add_argument(
        "--html", metavar="PATH", help="write a self-contained HTML report to PATH"
    )
    scan.add_argument(
        "--force",
        action="store_true",
        help="let --json and --html replace a report that is already there",
    )
    scan.add_argument(
        "--max-pages",
        type=int,
        default=DEFAULT_MAX_PAGES,
        help=f"refuse documents longer than this (default: {DEFAULT_MAX_PAGES})",
    )
    scan.add_argument(
        "--max-file-size-mb",
        type=int,
        default=DEFAULT_MAX_FILE_SIZE_MB,
        help=f"refuse files larger than this (default: {DEFAULT_MAX_FILE_SIZE_MB})",
    )
    scan.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="list every page, including clean ones, and show full tracebacks",
    )

    fix = sub.add_parser(
        "fix", help="write a copy of a PDF with the text under the boxes removed"
    )
    fix.add_argument("pdf", help="path to the PDF file, which is never changed")
    fix.add_argument(
        "--include",
        metavar="PLACE",
        action="append",
        default=[],
        help="also remove this place that could not be decided, such as p2-1. "
        "Can be used more than once",
    )
    fix.add_argument(
        "--max-pages",
        type=int,
        default=DEFAULT_MAX_PAGES,
        help=f"refuse documents longer than this (default: {DEFAULT_MAX_PAGES})",
    )
    fix.add_argument(
        "--max-file-size-mb",
        type=int,
        default=DEFAULT_MAX_FILE_SIZE_MB,
        help=f"refuse files larger than this (default: {DEFAULT_MAX_FILE_SIZE_MB})",
    )
    fix.add_argument(
        "-v", "--verbose", action="store_true", help="show full tracebacks"
    )

    ui = sub.add_parser(
        "ui",
        help="open the window for checking and fixing files, on this computer only",
    )
    # Checked in _run_ui, for one plain sentence instead of a usage dump
    ui.add_argument(
        "--port", default="0", help="port to listen on (default: pick a free one)"
    )
    ui.add_argument(
        "--no-browser",
        action="store_true",
        help="print the address instead of opening it",
    )
    ui.add_argument(
        "--max-pages",
        type=int,
        default=DEFAULT_MAX_PAGES,
        help=f"refuse documents longer than this (default: {DEFAULT_MAX_PAGES})",
    )
    ui.add_argument(
        "--max-file-size-mb",
        type=int,
        default=DEFAULT_MAX_FILE_SIZE_MB,
        help=f"refuse files larger than this (default: {DEFAULT_MAX_FILE_SIZE_MB})",
    )
    return parser


# Control characters could clear or recolour the terminal. The others turn the direction
# of the text around them, so that "gpj.exe" reads "exe.jpg".
_STEERING = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]"
)


def _escaped(text: str) -> str:
    return _STEERING.sub(lambda m: ascii(m[0])[1:-1], text)


def _one_line(text: object) -> str:
    """For names and other text from outside, which must not look like a line of ours."""
    return _escaped(str(text)).replace("\n", "\\n").replace("\t", "\\t")


def build_report(doc: pymupdf.Document, file_path: str) -> ScanReport:
    """Extract and detect over an already-opened document."""
    return ScanReport(
        file_path=file_path,
        page_count=doc.page_count,
        findings=tuple(detect_document(extract_document(doc))),
        generated_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def _render_finding(finding: Finding) -> list[str]:
    label = {
        Verdict.FAKE_REDACTION: "LEAK",
        Verdict.UNCERTAIN: "?",
        Verdict.CLEAN: "ok",
    }[finding.verdict]
    lines = [f"{label:<4}  page {finding.page_number}: {_one_line(finding.reason)}"]
    if finding.recovered_text:
        # Only say hidden where that was established
        caption = (
            "hidden text"
            if finding.verdict is Verdict.FAKE_REDACTION
            else "text in question"
        )
        lines.append(f"        {caption}: {finding.recovered_text!r}")
    return lines


def _pages(findings: Sequence[Finding]) -> str:
    return ", ".join(str(page) for page in sorted({f.page_number for f in findings}))


def _not_checked(doc: pymupdf.Document) -> list[str]:
    """The same codes as Session.result, which the fixed copy and the window use."""

    def has_picture(index: int) -> bool:
        try:
            return bool(page_images(doc.load_page(index)))
        except Exception:  # noqa: BLE001 - the page is already reported as unreadable
            return False

    codes = []
    if any(has_picture(index) for index in range(doc.page_count)):
        codes.append("pictures")
    if has_attachments(doc):
        codes.append("attachments")
    details = dict(doc.metadata or {})
    if any(v for k, v in details.items() if k not in ("format", "encryption")):
        codes.append("properties")
    return [*codes, "uncovered_names"]


def _still_check(codes: Sequence[str]) -> str:
    return f"Still check yourself: {', '.join(_NOT_CHECKED[code] for code in codes)}."


def render_summary(
    report: ScanReport, not_checked: Sequence[str], *, verbose: bool
) -> str:
    leaks = report.of_verdict(Verdict.FAKE_REDACTION)
    unsure = report.of_verdict(Verdict.UNCERTAIN)
    clean = report.of_verdict(Verdict.CLEAN)

    lines = [f"scanned {_one_line(report.file_path)} ({report.page_count} page(s))", ""]
    shown = report.findings if verbose else leaks + unsure
    for finding in shown:
        lines.extend(_render_finding(finding))
    if shown:
        lines.append("")

    if leaks:
        lines.append(
            f"FAKE REDACTION FOUND: {len(leaks)} on page(s) {_pages(leaks)}. "
            "The text above is still in the file."
        )
    elif unsure:
        lines.append("no fake redaction found on the pages that could be checked")
    else:
        lines.append("no fake redaction found")
    if unsure:
        lines.append(
            f"NOT FULLY CHECKED: page(s) {_pages(unsure)} could not be audited. "
            "Look at them yourself."
        )
    lines.append(f"{len(clean)} page(s) clean")
    lines.append(_still_check(not_checked))
    return "\n".join(lines)


def _say(text: str = "", *, error: bool = False) -> None:
    """Print and flush. A reader that went away, as in `| head`, changes nothing:
    the reports are still written and the exit code still carries the verdict."""
    stream = sys.stderr if error else sys.stdout
    if stream is None:  # a desktop launch may have no output at all
        return
    try:
        if text:
            print(_escaped(text), file=stream)
        stream.flush()
    except OSError as exc:
        # Python flushes again on exit, so the broken stream needs a working target
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, stream.fileno())
        os.close(devnull)
        if not error and not isinstance(exc, BrokenPipeError):
            _say(f"error: could not print the result: {exc.strerror}", error=True)


def _fail(text: object) -> int:
    _say(f"error: {_one_line(text)}", error=True)
    return EXIT_ERROR


def _same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)  # also sees through hard links
    except OSError:  # at least one does not exist yet
        return os.path.realpath(a) == os.path.realpath(b)


def _output_conflict(args: argparse.Namespace) -> str | None:
    """Why the report paths would destroy something, or None."""
    reports = (("--json", args.json), ("--html", args.html))
    for flag, path in reports:
        if path is not None and _same_file(path, args.pdf):
            return f"{flag} {path} would overwrite the file being scanned, use another name"
    if (
        args.json is not None
        and args.html is not None
        and _same_file(args.json, args.html)
    ):
        return "--json and --html point at the same file, use two names"
    for flag, path in reports:
        if path is None:
            continue
        if os.path.lexists(path) and not args.force:
            return (
                f"{flag} {path} already exists and was not changed. "
                "Use another name, or --force to replace it"
            )
        if os.path.exists(path) and not os.path.isfile(path):
            return f"{flag} {path} is not a normal file, use another name"
    return None


_unfinished: set[Path] = set()
"""Files that are being written, for Ctrl+C to clean up."""


def _clean_up_and_stop(*_) -> None:
    for path in list(_unfinished):
        path.unlink(missing_ok=True)
    try:
        os.write(2, b"stopped, the file was not written\n")
    finally:
        os._exit(EXIT_STOPPED)


@contextmanager
def _on_ctrl_c(action, *, instead_of) -> Iterator[None]:
    """Handle Ctrl+C with `action` for a while. Any other handler than `instead_of`, or
    none as under nohup, belongs to the caller and stays."""
    if (
        signal.getsignal(signal.SIGINT) is not instead_of
        or threading.current_thread() is not threading.main_thread()
    ):
        yield
        return
    signal.signal(signal.SIGINT, action)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, instead_of)


def _write_new(data: bytes, target: Path, original: str, *, replace: bool) -> None:
    """Create `target`, as closed to other users as the original, whose text it may
    hold. Leaves nothing behind on failure. Never follows a link: with `replace` a new
    file takes the place of the link."""
    mode = stat.S_IMODE(os.stat(original).st_mode) & 0o666 | 0o200
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    path = target
    if replace:
        path = target.with_name(f".trueredact-{secrets.token_hex(8)}.tmp")
    with _on_ctrl_c(_clean_up_and_stop, instead_of=signal.SIG_DFL):
        fd = os.open(path, flags, mode)
        _unfinished.add(path)
        try:
            try:
                rest = memoryview(data)
                while rest:
                    rest = rest[os.write(fd, rest) :]
            finally:
                os.close(fd)
            if replace:
                path.replace(target)
        except BaseException:
            path.unlink()
            raise
        finally:
            _unfinished.discard(path)


def _write_report(
    label: str, build: Callable[[], bytes], path: str, args: argparse.Namespace
) -> list[str]:
    """Write one report. Returns the label if it failed, so the caller can react.

    Reported rather than raised: the verdict has already been printed by the time
    this runs, and losing it to a broken output path would be the worse failure.
    """
    try:
        if not path:
            raise ValueError("no file name was given")
        _write_new(build(), Path(path), args.pdf, replace=args.force)
    except Exception as exc:  # noqa: BLE001 - the verdict must survive any writer
        _fail(f"could not write the {label} report: {exc}")
        return [label]
    _say(f"wrote {label} report to {_one_line(Path(path))}")
    return []


_NO_WINDOW = """error: the files of the window are not part of this installation
They are in every release: https://github.com/mithunveluru/trueredact/releases
From a source checkout, build them with Node 22.12 or newer:
  cd web && npm ci && node scripts/build-local.mjs
The commands trueredact scan and trueredact fix work without them."""


def _run_ui(args: argparse.Namespace) -> int:
    # Imported here so scan does not load the server
    from . import web

    port = int(args.port) if len(args.port) <= 5 and args.port.isdecimal() else -1
    if not 0 <= port <= 65535:
        _say(
            f"error: {args.port!r} is not a port, use a number from 1 to 65535 "
            "or leave --port out",
            error=True,
        )
        return EXIT_ERROR
    app = web.find_app()
    if app is None:
        _say(_NO_WINDOW, error=True)
        return EXIT_ERROR
    try:
        return web.serve(
            app=app,
            port=port,
            open_browser=not args.no_browser,
            max_pages=args.max_pages,
            max_file_size_mb=args.max_file_size_mb,
        )
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            why = f"port {port} is already in use, pick another or leave --port out"
        elif exc.errno == errno.EACCES:
            why = f"this user may not use port {port}, pick another or leave --port out"
        else:
            why = f"could not run the window: {exc.strerror or exc}"
        _say(f"error: {why}", error=True)
        return EXIT_ERROR


def _run_scan(args: argparse.Namespace) -> int:
    doc = None
    try:
        try:
            if conflict := _output_conflict(args):
                raise LoadError(conflict)
            doc = load(
                args.pdf,
                max_pages=args.max_pages,
                max_file_size_mb=args.max_file_size_mb,
            )
        except LoadError as exc:
            return _fail(exc)
        except (OSError, ValueError) as exc:
            return _fail(f"cannot read {args.pdf}: {exc}")

        try:
            report = build_report(doc, str(args.pdf))
            summary = render_summary(report, _not_checked(doc), verbose=args.verbose)
        except Exception as exc:  # noqa: BLE001 - never show a raw traceback by default
            if args.verbose:
                _say(traceback.format_exc(), error=True)
            _fail(f"unexpected {type(exc).__name__}: {exc}")
            _say("re-run with -v for a full traceback", error=True)
            return EXIT_ERROR

        # Printed first so a failed write cannot bury it
        _say(summary)

        # Written while the document is open for HTML previews
        unwritten = []
        if args.json is not None:
            unwritten += _write_report(
                "JSON", lambda: report_json.to_bytes(report), args.json, args
            )
        if args.html is not None:
            unwritten += _write_report(
                "HTML", lambda: report_html.to_bytes(report, doc), args.html, args
            )
    finally:
        if doc is not None:
            doc.close()

    # A leak outranks an unwritten report
    if report.has_leak:
        return EXIT_LEAK
    if unwritten:
        return EXIT_ERROR
    if report.has_uncertainty:
        return EXIT_UNCERTAIN
    return EXIT_CLEAN


_BY_HAND = (
    "Taking it out here would damage what is around it. Remove it by hand, "
    "in the program that made the PDF."
)
_CHECKS = {
    "rescan": "A new check finds no hidden text in the fixed places",
    "text_gone": "We searched the file for the removed words and found none left",
    "neighbours_kept": "All other text on the pages is still there",
}
_SEARCHED = "We searched the file for the removed words and "
_ONLY_UNCOVERED = _SEARCHED + "found them only where they are uncovered"
_ONLY_THERE = _SEARCHED + "found them only in the places named below"
_NOTES = {
    "signature": "This PDF was signed. The signature no longer matches the fixed copy.",
    "letter_order": "A font in the file numbers the letters in the order in which they "
    "first came up. It can still hint at some letters of the removed text.",
    "marks_left": "Some removal marks had no text under them. "
    "They are still there as marks.",
}
_NOT_CHECKED = {
    "pictures": "text inside pictures",
    "attachments": "attached files",
    "properties": "document properties",
    "uncovered_names": "names that were never covered",
}


def _places(findings: Sequence[dict]) -> list[str]:
    return [
        f"  page {f['page']}: {f['text']!r}" if f["text"] else f"  page {f['page']}"
        for f in findings
    ]


def render_fix(pdf: str, result: dict, answer: dict, target: Path | None) -> str:
    """What happened to each place, in the words the window uses."""
    removed, manual = set(answer["removed"]), set(answer["manual"])
    findings = result["findings"]
    gone = [f for f in findings if f["id"] in removed]
    by_hand = [f for f in findings if f["id"] in manual]
    unsure = [
        f
        for f in findings
        if f["verdict"] == "uncertain" and f["id"] not in removed | manual
    ]

    lines = [f"fixing {_one_line(pdf)} ({result['page_count']} page(s))", ""]
    if gone:
        lines += [f"removed from {len(gone)} place(s):", *_places(gone), ""]
    reason = answer.get("reason")
    elsewhere, pictures = answer["elsewhere"], answer["pictures"]
    if (gone or by_hand) and not reason:
        lines.append("checked the new copy:")
        for name, words in _CHECKS.items():
            if name == "text_gone" and answer["left"]:
                below = {"undecided", "picture"}.intersection(answer["left"])
                words = _ONLY_THERE if below else _ONLY_UNCOVERED
            lines.append(
                f"  {'passed' if answer['checks'][name] else 'FAILED'}  {words}"
            )
        lines.append("")
    if by_hand:
        where = "THE NEW COPY" if target else "THE FILE"
        lines += [
            f"TEXT IS STILL IN {where}, in {len(by_hand)} place(s):",
            *_places(by_hand),
            _BY_HAND,
            "",
        ]
    if elsewhere:
        lines.append("THESE WORDS CAN STILL BE READ, nobody covered them there:")
        for entry in elsewhere:
            pages = ", ".join(map(str, entry["pages"]))
            lines.append(f"  page {pages}: {_one_line(repr(entry['text']))}")
        lines += ["They were not removed there.", ""]
    if pictures:
        lines += [
            "THE SAME PICTURE IS SHOWN AGAIN, with the hidden part uncovered:",
            f"  page {', '.join(map(str, pictures))}",
            "It was not changed there.",
            "",
        ]
    if unsure:
        lines.append(f"not changed, could not be decided, {len(unsure)} place(s):")
        for finding, place in zip(unsure, _places(unsure), strict=True):
            lines.append(f"{place}  [{finding['id']}] {_one_line(finding['reason'])}")
        lines.append("Look at them yourself.")
        options = "".join(f" --include {f['id']}" for f in unsure if f["fixable"])
        if options:
            lines.append(
                f"To remove them too: trueredact fix {_one_line(shlex.quote(pdf))}{options}"
            )
        lines.append("")
    lines += [f"note: {_NOTES[code]}" for code in answer["notes"]]
    lines.append(_still_check(result["not_checked"]))
    if target is None:
        if not gone and not by_hand:
            lines.append("No hidden text was found that could be removed.")
        why = f": {_one_line(reason)}" if reason else ""
        lines.append(f"So no copy was made{why}.")
    return "\n".join(lines)


def _run_fix(args: argparse.Namespace) -> int:
    limits = {
        "max_pages": args.max_pages,
        "max_file_size_mb": args.max_file_size_mb,
    }
    try:
        # Gives the same messages as scan
        load(args.pdf, **limits).close()
        path = Path(args.pdf)
        session = Session(
            path.read_bytes(),
            max_pages=args.max_pages,
            max_bytes=args.max_file_size_mb * 1024 * 1024,
        )
    except (LoadError, EngineError) as exc:
        return _fail(exc)
    except (OSError, ValueError) as exc:
        return _fail(f"cannot read {args.pdf}: {exc}")

    try:
        for page in range(1, session.info()["page_count"] + 1):
            session.scan_page(page)
        result = session.result()
        known = {f["id"] for f in result["findings"]}
        if unknown := [name for name in args.include if name not in known]:
            return _fail(
                f"there is no place called {', '.join(unknown)} in this file, "
                "run fix without --include to see the names"
            )
        answer = session.fix(args.include)

        target = None
        if answer["data"] is not None:
            kind = "fixed" if answer["ok"] else "partly-fixed"
            name = path.stem if path.suffix.lower() == ".pdf" else path.name
            target = path.with_name(f"{name}-{kind}.pdf")
        summary = render_fix(args.pdf, result, answer, target)
    except Exception as exc:  # noqa: BLE001 - never show a raw traceback by default
        if args.verbose:
            _say(traceback.format_exc(), error=True)
        _fail(f"unexpected {type(exc).__name__}: {exc}")
        _say("re-run with -v for a full traceback", error=True)
        return EXIT_ERROR
    finally:
        session.close()

    if target is not None:
        try:
            _write_new(answer["data"], target, args.pdf, replace=False)
        except FileExistsError:
            return _fail(
                f"{target} already exists and was not changed. "
                "Move or rename it, then run this again"
            )
        except OSError as exc:
            return _fail(f"could not write {target}: {exc.strerror}")
    _say(summary)
    if target is not None:
        _say(f"wrote {_one_line(target)}")
        _say("The original file was not changed.")

    removed = set(answer["removed"])
    left = {f["verdict"] for f in result["findings"] if f["id"] not in removed}
    if "leak" in left:
        return EXIT_LEAK
    # Ordinary words, such as "the", are left wherever they are uncovered
    more = set(answer["left"]) - {"ordinary"}
    return EXIT_UNCERTAIN if left or more else EXIT_CLEAN


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Escape what the terminal cannot show, rather than crash on it
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    try:
        args = build_parser().parse_args(argv)

        # MuPDF's own messages can quote the file, and what matters of them is in the
        # result. -v restores them
        verbose = getattr(args, "verbose", False)
        pymupdf.TOOLS.mupdf_display_warnings(verbose)
        pymupdf.TOOLS.mupdf_display_errors(verbose)

        if args.command == "ui":
            return _run_ui(args)  # stops its server first
        # Python runs its own handlers only between two steps of Python, and one call
        # into MuPDF can take very long. The system ends the process at once.
        with _on_ctrl_c(signal.SIG_DFL, instead_of=signal.default_int_handler):
            return _run_fix(args) if args.command == "fix" else _run_scan(args)
    except KeyboardInterrupt:
        _say("stopped, the check was not finished", error=True)
        return EXIT_STOPPED
    finally:
        # argparse and the server print without flushing
        _say()
        _say(error=True)


if __name__ == "__main__":
    raise SystemExit(main())
