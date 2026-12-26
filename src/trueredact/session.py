"""One checked document, seen the way an interface needs it.

The browser build and the local window both drive this class, so neither ever
decides a verdict. Everything returned is plain JSON data.
"""

from collections.abc import Callable

import pymupdf

from .core.attachments import has_attachments
from .core.detector import detect_page
from .core.extractor import extract_page, read_letters, text_trace
from .core.fixer import FixedCopy, Progress, make_fixed_copy, readable_text
from .core.geometry import intersect
from .core.loader import LoadError, load_bytes
from .core.models import TOO_MUCH, Finding, Verdict
from .core.order import display_list
from .core.workload import too_much

SCHEMA = 2

_MAX_RENDER_WIDTH = 4000
_MAX_RENDER_PIXELS = 16_000_000
"""About 48 MB of raw pixels, which a phone browser can still hold."""


class EngineError(Exception):
    """The file cannot be checked. `code` is one of not_pdf, locked, damaged,
    too_large, too_many_pages or empty."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


class Session:
    def __init__(self, data: bytes, *, max_pages: int, max_bytes: int) -> None:
        try:
            self._doc = load_bytes(
                bytes(data), max_bytes=max_bytes, max_pages=max_pages
            )
        except LoadError as exc:
            raise EngineError(exc.code, str(exc)) from exc
        self._data = bytes(data)
        self._pages: dict[int, dict] = {}
        self._found: dict[str, Finding] = {}
        self._readable: dict[int, str] = {}
        self._saw_pictures = False
        self._too_much: dict[int, bool] = {}

    def info(self) -> dict:
        pages = []
        for number in range(1, self._doc.page_count + 1):
            try:
                rect = self._doc.load_page(number - 1).rect
                size = (rect.width, rect.height)
            except Exception:  # noqa: BLE001 - scan_page reports the broken page
                size = (612.0, 792.0)
            pages.append({"page": number, "width": size[0], "height": size[1]})
        return {"page_count": self._doc.page_count, "pages": pages}

    def scan_page(self, page: int) -> dict:
        self._check_number(page)
        try:
            loaded = self._doc.load_page(page - 1)
            content = extract_page(loaded, page)
            self._saw_pictures = self._saw_pictures or bool(content.images)
            self._too_much[page] = content.error == TOO_MUCH
            found = [f for f in detect_page(content) if f.verdict is not Verdict.CLEAN]
            findings = [_finding_to_dict(f, loaded) for f in found]
            if not content.skimmed:
                self._readable[page] = readable_text(content.spans, found)
        except Exception as exc:  # noqa: BLE001 - one bad page must not hide the others
            found = []
            findings = [_whole_page(page, "unreadable", f"{type(exc).__name__}: {exc}")]
        for index, finding in enumerate(findings, 1):
            finding["id"] = f"p{page}-{index}"
        self._found |= {
            entry["id"]: f for entry, f in zip(findings, found, strict=False)
        }
        self._pages[page] = {
            "page": page,
            "verdict": _worst(findings),
            "hidden_words": _hidden_words(findings),
            "findings": findings,
        }
        return self._pages[page]

    def result(self) -> dict:
        findings = [f for n in sorted(self._pages) for f in self._pages[n]["findings"]]
        verdict = _worst(findings)
        complete = len(self._pages) == self._doc.page_count
        if verdict == "clean" and not complete:
            verdict = "uncertain"
        return {
            "schema": SCHEMA,
            "verdict": verdict,
            "page_count": self._doc.page_count,
            "pages_checked": len(self._pages),
            "hidden_words": _hidden_words(findings),
            "findings": findings,
            "not_checked": self._not_checked(complete),
        }

    def fix(
        self, include: list[str], progress: Callable[[int, int], object] | None = None
    ) -> dict:
        """A new file without the leaks and without the chosen uncertain spots.

        `data` is None unless every check passed. `ok` is False while any leak is
        left, also when `data` is offered: `manual` then names the spots that need a
        fix in the program that made the file. `progress(done, total)` is called as
        the work goes on. The total grows if something has to be tried again.
        """
        work = Progress(progress)
        for page in range(1, self._doc.page_count + 1):
            if page not in self._pages:
                self.scan_page(page)
        entries = {f["id"]: f for p in self._pages.values() for f in p["findings"]}
        unknown = [str(name) for name in include if str(name) not in entries]
        if unknown:
            raise ValueError(f"no finding is called {', '.join(unknown)}")
        chosen = set(include)
        wanted = {
            name: self._found[name]
            for page in sorted(self._pages)
            for name in (f["id"] for f in self._pages[page]["findings"])
            if name in self._found
            and (entries[name]["verdict"] == "leak" or name in chosen)
        }
        others = [f for name, f in self._found.items() if name not in wanted]
        damaged = {f["page"] for f in entries.values() if f["code"] == "unreadable"}
        if any(self._too_much.values()):
            # Every page of a new file is compared with the original
            copy = FixedCopy(
                manual=list(wanted),
                leak_left=bool(wanted),
                reason=TOO_MUCH,
                reason_code="too_heavy",
            )
        else:
            if wanted:
                work.total = 5 * self._doc.page_count
                self._read_other_pages(work)
            texts = {page - 1: text for page, text in self._readable.items()}
            copy = make_fixed_copy(self._data, wanted, others, texts, damaged, work)
        # A page that could not even be opened has a finding but nothing to remove
        copy.manual += [name for name in entries if name in chosen - wanted.keys()]
        return {
            "ok": copy.data is not None and not copy.leak_left,
            "data": copy.data,
            "removed": copy.removed,
            "checks": {
                "rescan": copy.rescan,
                "text_gone": copy.text_gone,
                "neighbours_kept": copy.neighbours_kept,
            },
            "manual": copy.manual,
            "notes": copy.notes,
            "reason": copy.reason,
            "reason_code": copy.reason_code,
            "elsewhere": copy.elsewhere,
            "pictures": copy.pictures,
            "left": copy.left,
        }

    def _read_other_pages(self, work: Progress) -> None:
        """What a reader sees on the pages where nothing could be hidden. Left out of
        the scan, because only a fixed copy needs it."""
        for page in range(1, self._doc.page_count + 1):
            if page in self._readable:
                continue
            work.step()
            try:
                loaded = self._doc.load_page(page - 1)
                spans = read_letters(loaded, text_trace(loaded))
                self._readable[page] = readable_text(spans, [])
            except Exception:  # noqa: BLE001 - its finding already says it is unreadable
                self._readable[page] = ""

    def render(self, page: int, width: int) -> bytes | None:
        """The page as a PNG picture, or None if it is too heavy to be drawn."""
        self._check_number(page)
        loaded = self._doc.load_page(page - 1)
        rect = loaded.rect
        scale = min(max(int(width), 1), _MAX_RENDER_WIDTH) / rect.width
        pixels = rect.width * rect.height * scale * scale
        if pixels > _MAX_RENDER_PIXELS:
            scale *= (_MAX_RENDER_PIXELS / pixels) ** 0.5
        if page not in self._too_much:
            self._too_much[page] = too_much(loaded)
        if self._too_much[page]:
            return None
        return (
            display_list(loaded)
            .get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=0)
            .tobytes("png")
        )

    def close(self) -> None:
        if not self._doc.is_closed:
            self._doc.close()

    def _check_number(self, page: int) -> None:
        if not 1 <= page <= self._doc.page_count:
            raise ValueError(f"page {page} is outside 1..{self._doc.page_count}")

    def _not_checked(self, complete: bool) -> list[str]:
        codes = []
        if self._saw_pictures or not complete:
            codes.append("pictures")
        if has_attachments(self._doc):
            codes.append("attachments")
        details = {
            k: v for k, v in (self._doc.metadata or {}).items() if k not in _TECHNICAL
        }
        if any(details.values()):
            codes.append("properties")
        codes.append("uncovered_names")
        return codes


_TECHNICAL = ("format", "encryption")


def _worst(findings: list[dict]) -> str:
    verdicts = {f["verdict"] for f in findings}
    return next((v for v in ("leak", "uncertain") if v in verdicts), "clean")


def _hidden_words(findings: list[dict]) -> int:
    return sum(f["words"] for f in findings if f["verdict"] == "leak")


def _whole_page(page: int, code: str, reason: str) -> dict:
    return {
        "page": page,
        "verdict": "uncertain",
        "code": code,
        "text": "",
        "words": 0,
        "boxes": [],
        "cover": [],
        "fixable": False,
        "reason": reason,
    }


def _finding_to_dict(finding: Finding, page: pymupdf.Page) -> dict:
    text = finding.recovered_text or ""
    leak = finding.verdict is Verdict.FAKE_REDACTION
    return {
        "page": finding.page_number,
        "verdict": "leak" if leak else "uncertain",
        "code": finding.code,
        "text": text,
        "words": len(text.split()),
        # Text beside the page has no place on it that could be marked
        "boxes": [
            _displayed(c.bbox, page)
            for c in finding.covered
            if intersect(c.bbox, (0.0, 0.0, page.cropbox.width, page.cropbox.height))
        ],
        "cover": [_displayed(box, page) for box in finding.covers],
        "fixable": bool(finding.covered),
        "reason": finding.reason,
    }


def _displayed(box, page: pymupdf.Page) -> list[float]:
    """Page space to fractions of the page as shown, rotation applied."""
    rect = pymupdf.Rect(box) * page.rotation_matrix
    width, height = page.rect.width, page.rect.height
    return [
        round(min(max(value, 0.0), 1.0), 6)
        for value in (
            rect.x0 / width,
            rect.y0 / height,
            rect.x1 / width,
            rect.y1 / height,
        )
    ]
