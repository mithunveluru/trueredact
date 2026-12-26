"""Open and validate a PDF before any real parsing work happens.

Input PDFs are untrusted, so the caps here are checked in cheapest-first order:
stat the file, sniff the header, and only then hand bytes to the PDF parser.
"""

from pathlib import Path

import pymupdf

from .layers import layers_of

DEFAULT_MAX_FILE_SIZE_MB = 100
DEFAULT_MAX_PAGES = 500

# The spec permits leading junk before the header
_HEADER = b"%PDF-"
_HEADER_WINDOW = 1024


class LoadError(Exception):
    """A document that cannot be audited. The message is shown to the user verbatim.

    Deliberately one exception type, not a hierarchy: every caller does the same
    thing with it (print it, exit 2), so variants would be distinction without use.
    `code` names the cause for the interface, which has its own translated words.
    """

    def __init__(self, message: str, code: str = "damaged") -> None:
        super().__init__(message)
        self.code = code


def load(
    path: str | Path,
    *,
    max_file_size_mb: int = DEFAULT_MAX_FILE_SIZE_MB,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> pymupdf.Document:
    """Return an opened document, or raise LoadError with a user-facing message."""
    path = Path(path)

    try:
        stat = path.stat()
    except OSError as exc:
        raise LoadError(f"cannot read {path}: {exc.strerror or exc}") from exc
    if not path.is_file():
        raise LoadError(f"not a file: {path}")

    _check_size(stat.st_size, max_file_size_mb * 1024 * 1024, path)
    with path.open("rb") as fh:
        head = fh.read(_HEADER_WINDOW)
    _check_header(head, path)

    try:
        doc = pymupdf.open(path, filetype="pdf")
    except Exception as exc:
        raise LoadError(f"could not open PDF: {type(exc).__name__}: {exc}") from exc
    return _check_document(doc, max_pages, path)


def load_bytes(data: bytes, *, max_bytes: int, max_pages: int) -> pymupdf.Document:
    """The same checks as `load`, for a file that is already in memory."""
    name = "this file"
    _check_size(len(data), max_bytes, name)
    _check_header(data[:_HEADER_WINDOW], name)
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise LoadError(f"could not open PDF: {type(exc).__name__}: {exc}") from exc
    return _check_document(doc, max_pages, name)


def _check_size(size: int, max_bytes: int, name: object) -> None:
    if size > max_bytes:
        raise LoadError(
            f"file is {size / 1048576:.1f} MB, over the {max_bytes / 1048576:g} MB limit "
            f"(raise it with --max-file-size-mb)",
            "too_large",
        )
    if size == 0:
        raise LoadError(f"file is empty: {name}", "empty")


def _check_header(head: bytes, name: object) -> None:
    if _HEADER not in head:
        raise LoadError(
            f"not a valid PDF file (no {_HEADER.decode()} header): {name}", "not_pdf"
        )


def _check_document(
    doc: pymupdf.Document, max_pages: int, name: object
) -> pymupdf.Document:
    # Encrypted documents open fine and fail later at page load
    if doc.needs_pass or doc.is_encrypted:
        doc.close()
        raise LoadError(f"file is encrypted — cannot audit: {name}", "locked")

    if doc.page_count > max_pages:
        pages = doc.page_count
        doc.close()
        raise LoadError(
            f"document has {pages} pages, over the {max_pages} page limit "
            f"(raise it with --max-pages)",
            "too_many_pages",
        )
    if doc.page_count == 0:
        doc.close()
        raise LoadError(f"document has no pages: {name}", "damaged")
    layers_of(doc)
    return doc
