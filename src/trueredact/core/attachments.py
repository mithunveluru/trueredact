"""Tell whether a PDF carries other files. They are never opened."""

import re
from contextlib import suppress

import pymupdf

_EMBEDDED = re.compile(r"/EF(?:<<| \d+ \d+ R)")
"""The entry that ties a file to whatever refers to it (ISO 32000, 7.11.3)."""


def has_attachments(doc: pymupdf.Document) -> bool:
    """`embfile_count` knows only the files listed by name. A paperclip on a page, a
    video or an associated file is not in that list, so look at every object."""
    if doc.embfile_count():
        return True
    for xref in range(1, doc.xref_length()):
        with suppress(Exception):  # a broken object
            if _EMBEDDED.search(doc.xref_object(xref, compressed=True)):
                return True
    return False
