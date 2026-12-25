"""Command-line entry point: argument parsing, orchestration, and exit codes.

A thin shell over `core`. Everything decidable lives in the pure modules; this file
only wires them together and decides how to say the result out loud.
"""

import argparse
import errno
import io
import os
import re
import shlex
import stat
import sys
import traceback
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pymupdf

from .core import report_html, report_json
from .core.detector import detect_document
from .core.extractor import extract_document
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trueredact",
        description="Detect text left extractable underneath 'redaction' shapes in a PDF.",
        epilog=(
            f"exit codes: {EXIT_CLEAN} no leak found, {EXIT_LEAK} leak found, "
            f"{EXIT_ERROR} scan could not run, {EXIT_UNCERTAIN} no leak found but "
            f"some pages could not be audited, {EXIT_STOPPED} stopped with Ctrl+C. "
            f"fix uses the same numbers for what is left: {EXIT_LEAK} means hidden text "
            f"is still there."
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
    lines = [f"{label:<4}  page {finding.page_number}: {finding.reason}"]
    if finding.recovered_text:
        # Only say hidden where that was established
        caption = (
            "hidden text"
            if finding.verdict is Verdict.FAKE_REDACTION
            else "text in question"
        )
        lines.append(f"        {caption}: {finding.recovered_text!r}")
    if finding.shape is not None:
        x0, y0, x1, y1 = finding.shape.bbox
        lines.append(f"        region: ({x0:.1f}, {y0:.1f}) to ({x1:.1f}, {y1:.1f})")
    return lines


def _pages(findings: Sequence[Finding]) -> str:
    return ", ".join(str(page) for page in sorted({f.page_number for f in findings}))


def render_summary(report: ScanReport, *, verbose: bool) -> str:
    leaks = report.of_verdict(Verdict.FAKE_REDACTION)
    unsure = report.of_verdict(Verdict.UNCERTAIN)
    clean = report.of_verdict(Verdict.CLEAN)

    lines = [f"scanned {report.file_path} ({report.page_count} page(s))", ""]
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
    return "\n".join(lines)


# Text from a file or its name could otherwise clear or recolour the terminal
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _say(text: str = "", *, error: bool = False) -> None:
    """Print and flush. A reader that went away, as in `| head`, changes nothing:
    the reports are still written and the exit code still carries the verdict."""
    stream = sys.stderr if error else sys.stdout
    if stream is None:  # a desktop launch may have no output at all
        return
    try:
        if text:
            print(_CONTROL.sub(lambda m: f"\\x{ord(m[0]):02x}", text), file=stream)
        stream.flush()
    except OSError as exc:
        # Python flushes again on exit, so the broken stream needs a working target
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, stream.fileno())
        os.close(devnull)
        if not error and not isinstance(exc, BrokenPipeError):
            _say(f"error: could not print the result: {exc.strerror}", error=True)


def _same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)  # also sees through hard links
    except OSError:  # at least one does not exist yet
        return os.path.realpath(a) == os.path.realpath(b)


def _output_conflict(args: argparse.Namespace) -> str | None:
    """Why the report paths would destroy something, or None."""
    for flag, path in (("--json", args.json), ("--html", args.html)):
        if path is not None and _same_file(path, args.pdf):
            return f"{flag} {path} would overwrite the file being scanned, use another name"
    if (
        args.json is not None
        and args.html is not None
        and _same_file(args.json, args.html)
    ):
        return "--json and --html point at the same file, use two names"
    return None


def _write_report(label: str, write: Callable[[], None], path: str) -> list[str]:
    """Write one report. Returns the label if it failed, so the caller can react.

    Reported rather than raised: the verdict has already been printed by the time
    this runs, and losing it to a broken output path would be the worse failure.
    """
    try:
        write()
    except Exception as exc:  # noqa: BLE001 - the verdict must survive any writer
        _say(f"error: could not write the {label} report: {exc}", error=True)
        return [label]
    _say(f"wrote {label} report to {Path(path)}")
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
            _say(f"error: {exc}", error=True)
            return EXIT_ERROR
        except (OSError, ValueError) as exc:
            _say(f"error: cannot read {args.pdf}: {exc}", error=True)
            return EXIT_ERROR

        try:
            report = build_report(doc, str(args.pdf))
            summary = render_summary(report, verbose=args.verbose)
        except Exception as exc:  # noqa: BLE001 - never show a raw traceback by default
            if args.verbose:
                traceback.print_exc()
            _say(f"error: unexpected {type(exc).__name__}: {exc}", error=True)
            _say("re-run with -v for a full traceback", error=True)
            return EXIT_ERROR

        # Printed first so a failed write cannot bury it
        _say(summary)

        # Written while the document is open for HTML previews
        unwritten = []
        if args.json is not None:
            unwritten += _write_report(
                "JSON", lambda: report_json.write(report, args.json), args.json
            )
        if args.html is not None:
            unwritten += _write_report(
                "HTML", lambda: report_html.write(report, doc, args.html), args.html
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
    "text_gone": "The removed words are no longer in the file",
    "neighbours_kept": "All other text is still there",
}
_NOTES = {
    "signature": "This PDF was signed. The signature no longer matches the fixed copy.",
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

    lines = [f"fixing {pdf} ({result['page_count']} page(s))", ""]
    if gone:
        lines += [f"removed from {len(gone)} place(s):", *_places(gone), ""]
    if gone or by_hand:
        lines.append("checked the new copy:")
        for name, words in _CHECKS.items():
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
    if unsure:
        lines.append(f"not changed, could not be decided, {len(unsure)} place(s):")
        for finding, place in zip(unsure, _places(unsure), strict=True):
            lines.append(f"{place}  [{finding['id']}] {finding['reason']}")
        lines.append("Look at them yourself.")
        options = "".join(f" --include {f['id']}" for f in unsure if f["fixable"])
        if options:
            lines.append(
                f"To remove them too: trueredact fix {shlex.quote(pdf)}{options}"
            )
        lines.append("")
    lines += [f"note: {_NOTES[code]}" for code in answer["notes"]]
    skipped = ", ".join(_NOT_CHECKED[code] for code in result["not_checked"])
    lines.append(f"Still check yourself: {skipped}.")
    if target is None:
        if not gone and not by_hand:
            lines.append("No hidden text was found that could be removed.")
        lines.append("So no copy was made.")
    return "\n".join(lines)


def _write_copy(data: bytes, target: Path, original: str) -> None:
    """Create `target`, never replace it, and leave nothing behind on failure."""
    # As closed to other users as the original is
    mode = stat.S_IMODE(os.stat(original).st_mode) & 0o666 | 0o200
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(target, flags, mode)
    try:
        try:
            rest = memoryview(data)
            while rest:
                rest = rest[os.write(fd, rest) :]
        finally:
            os.close(fd)
    except BaseException:
        target.unlink()
        raise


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
        _say(f"error: {exc}", error=True)
        return EXIT_ERROR
    except (OSError, ValueError) as exc:
        _say(f"error: cannot read {args.pdf}: {exc}", error=True)
        return EXIT_ERROR

    try:
        for page in range(1, session.info()["page_count"] + 1):
            session.scan_page(page)
        result = session.result()
        known = {f["id"] for f in result["findings"]}
        if unknown := [name for name in args.include if name not in known]:
            _say(
                f"error: there is no place called {', '.join(unknown)} in this file, "
                "run fix without --include to see the names",
                error=True,
            )
            return EXIT_ERROR
        answer = session.fix(args.include)

        target = None
        if answer["data"] is not None:
            kind = "fixed" if answer["ok"] else "partly-fixed"
            name = path.stem if path.suffix.lower() == ".pdf" else path.name
            target = path.with_name(f"{name}-{kind}.pdf")
        summary = render_fix(args.pdf, result, answer, target)
    except Exception as exc:  # noqa: BLE001 - never show a raw traceback by default
        if args.verbose:
            traceback.print_exc()
        _say(f"error: unexpected {type(exc).__name__}: {exc}", error=True)
        _say("re-run with -v for a full traceback", error=True)
        return EXIT_ERROR
    finally:
        session.close()

    if target is not None:
        try:
            _write_copy(answer["data"], target, args.pdf)
        except FileExistsError:
            _say(
                f"error: {target} already exists and was not changed. "
                "Move or rename it, then run this again",
                error=True,
            )
            return EXIT_ERROR
        except OSError as exc:
            _say(f"error: could not write {target}: {exc.strerror}", error=True)
            return EXIT_ERROR
    _say(summary)
    if target is not None:
        _say(f"wrote {target}")
        _say("The original file was not changed.")

    removed = set(answer["removed"])
    left = {f["verdict"] for f in result["findings"] if f["id"] not in removed}
    if "leak" in left:
        return EXIT_LEAK
    return EXIT_UNCERTAIN if left else EXIT_CLEAN


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Escape what the terminal cannot show, rather than crash on it
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    try:
        args = build_parser().parse_args(argv)

        # MuPDF font warnings are cosmetic; -v restores them
        if not getattr(args, "verbose", False):
            pymupdf.TOOLS.mupdf_display_warnings(False)

        run = {"ui": _run_ui, "fix": _run_fix, "scan": _run_scan}[args.command]
        return run(args)
    except KeyboardInterrupt:
        _say("stopped, the check was not finished", error=True)
        return EXIT_STOPPED
    finally:
        # argparse and the server print without flushing
        _say()
        _say(error=True)


if __name__ == "__main__":
    raise SystemExit(main())
