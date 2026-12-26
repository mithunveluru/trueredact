"""Which layers of a file show, the way that most viewers decide it.

A layer is on or off in the settings of the file. Three things can say more: a note about
its use (`/Usage`), rules for when that note counts (`/AS`), and a formula (`/VE`). The
note alone changes nothing in Poppler, Ghostscript or by the PDF standard, but MuPDF
hides a layer for it, and MuPDF knows no formulas. Not every viewer knows the rules. So
one draws a box over a name where another draws none.

Here the plain settings decide, formulas included. `Layers.by_notes` gives the other look
at the file, for a second opinion: notes and rules are followed, and formulas are not.
Only the open document in memory changes, and `restore` puts everything back before it
is saved.

The scale of a page (`/UserUnit`) is put aside in the same way. MuPDF counts it in some
places and PyMuPDF does not in others, so without it all of them mean the same place.
"""

from collections.abc import Iterator
from contextlib import contextmanager

import pymupdf
import pymupdf.mupdf as _mupdf

_FILE, _PLAIN, _NOTES, _ALL = "file", "plain", "notes", "all"
_MAX_STEPS = 10_000
"""Parts of one formula. A small file can describe an endless one."""

_KEPT = "_trueredact_layers"


def layers_of(doc: pymupdf.Document) -> "Layers":
    """The layers of this document, which from now on shows them by the plain rules."""
    kept: Layers | None = vars(doc).get(_KEPT)
    if kept is None:
        kept = vars(doc)[_KEPT] = Layers(doc)
        kept._show(_PLAIN)
    return kept


@contextmanager
def all_layers(doc: pymupdf.Document) -> Iterator[bool]:
    """Every layer switched on for as long as the block runs. Nothing is written to
    the file. Yields False if there was nothing to switch on."""
    layers = layers_of(doc)
    with layers._as(_ALL):
        yield layers.some_off


class Layers:
    def __init__(self, doc: pymupdf.Document) -> None:
        self._pdf = pymupdf._as_pdf_document(doc)
        self._state = _FILE
        self._values: dict[str, list[tuple]] = {
            state: [] for state in (_FILE, _PLAIN, _NOTES, _ALL)
        }
        """For each way to look at the file: dictionary, key, and the value it has then."""
        self.differ = False
        """Can some viewers show other layers than most?"""
        self.disputed = False
        """Is it more than the notes alone, which few viewers follow?"""
        for number in range(doc.page_count):
            page = _mupdf.pdf_lookup_page_obj(self._pdf, number)
            if _get(page, "UserUnit") is not None:
                self._change(page, "UserUnit", plain=None, notes=None, all=None)
        count = _mupdf.pdf_count_layers(self._pdf)
        self._off = [
            i for i in range(count) if not _mupdf.pdf_layer_is_enabled(self._pdf, i)
        ]
        self.some_off = bool(self._off)
        root = _mupdf.pdf_dict_gets(_mupdf.pdf_trailer(self._pdf), "Root")
        held = _mupdf.pdf_dict_gets(root, "OCProperties")
        if _mupdf.pdf_is_dict(held):
            self._read(doc, _mupdf.pdf_dict_gets(held, "D"))

    @contextmanager
    def by_notes(self) -> Iterator[None]:
        with self._as(_NOTES):
            yield

    def restore(self) -> None:
        self._show(_FILE)

    @contextmanager
    def _as(self, state: str) -> Iterator[None]:
        before = self._state
        self._show(state)
        try:
            yield
        finally:
            self._show(before)

    def _show(self, state: str) -> None:
        if state == self._state:
            return
        for held, key, value in self._values[state]:
            if value is None:
                _mupdf.pdf_dict_dels(held, key)
            else:
                _mupdf.pdf_dict_puts(held, key, value)
        if _ALL in (state, self._state):
            for layer in self._off:
                _mupdf.pdf_enable_layer(self._pdf, layer, int(state == _ALL))
        self._state = state

    def _change(self, held, key: str, **values) -> None:
        """What a key says in each state. It stays as it is in those that are not named."""
        original = _get(held, key)
        for state, entries in self._values.items():
            entries.append((held, key, values.get(state, original)))

    def _read(self, doc: pymupdf.Document, settings) -> None:
        """Finds every layer with a note about its use, and every group of layers."""
        self._base = _mupdf.pdf_to_name(_mupdf.pdf_dict_gets(settings, "BaseState"))
        self._named = {
            key: {_mupdf.pdf_to_num(one) for one in _items(settings, key)}
            for key in ("ON", "OFF")
        }
        ruled = {
            _mupdf.pdf_to_num(layer)
            for rule in _items(settings, "AS")
            if _mupdf.pdf_to_name(_mupdf.pdf_dict_gets(rule, "Event")) == "View"
            for layer in _items(rule, "OCGs")
        }
        for xref in range(1, doc.xref_length()):
            if not _mupdf.pdf_object_exists(self._pdf, xref):
                continue
            described = doc.xref_object(xref, compressed=True)
            if "/OCMD" not in described and "/Usage" not in described:
                continue
            for held in _dictionaries(_mupdf.pdf_load_object(self._pdf, xref)):
                kind = _mupdf.pdf_to_name(_mupdf.pdf_dict_gets(held, "Type"))
                if kind == "OCG" and _get(held, "Usage"):
                    self._change(held, "Usage", plain=None, all=None)
                    self.differ = True
                    if xref in ruled:
                        self.disputed = True
                        looks = _mupdf.pdf_dict_getp(held, "Usage/View/ViewState")
                        if _mupdf.pdf_to_name(looks) == "ON":
                            # What has no type always shows
                            self._change(held, "Type", notes=None)
                elif kind == "OCMD":
                    self._read_group(held)

    def _read_group(self, held) -> None:
        self.some_off = True  # it may show something only while a layer is off
        formula = _get(held, "VE")
        if formula is None:
            self._change(held, "Type", all=None)
            return
        self.differ = self.disputed = True
        self._steps = _MAX_STEPS
        shown = self._holds(formula)
        if shown:
            self._change(held, "Type", plain=None, all=None)
            return
        # A group of no layers never shows
        nothing = _mupdf.pdf_new_array(self._pdf, 0)
        self._change(held, "Type", all=None)
        self._change(held, "VE", plain=None)
        self._change(held, "OCGs", plain=nothing)
        self._change(held, "P", plain=None)

    def _is_on(self, layer) -> bool:
        number = _mupdf.pdf_to_num(layer)
        on = self._base != "OFF" or number in self._named["ON"]
        return on and number not in self._named["OFF"]

    def _holds(self, formula, depth: int = 0) -> bool:
        """What a formula of layers comes to. One nobody can work out shows."""
        self._steps -= 1
        if self._steps < 0 or depth > 50:
            return True
        if not _mupdf.pdf_is_array(formula):
            return self._is_on(formula)
        kind = _mupdf.pdf_to_name(_mupdf.pdf_array_get(formula, 0))
        parts = (
            self._holds(_mupdf.pdf_array_get(formula, i), depth + 1)
            for i in range(1, _mupdf.pdf_array_len(formula))
        )
        if kind == "Not":
            return not next(parts, False)
        return any(parts) if kind == "Or" else all(parts)


def _get(held, key: str):
    """The value as it is written, or None if there is none."""
    for i in range(_mupdf.pdf_dict_len(held)):
        if _mupdf.pdf_to_name(_mupdf.pdf_dict_get_key(held, i)) == key:
            return _mupdf.pdf_dict_get_val(held, i)
    return None


def _items(held, key: str) -> list:
    listed = _mupdf.pdf_dict_gets(held, key)
    return [
        _mupdf.pdf_array_get(listed, i) for i in range(_mupdf.pdf_array_len(listed))
    ]


def _dictionaries(held) -> Iterator:
    """The dictionaries written into an object, itself included."""
    waiting = [held]
    while waiting:
        one = waiting.pop()
        if _mupdf.pdf_is_dict(one):
            yield one
            waiting += [
                _mupdf.pdf_dict_get_val(one, i) for i in range(_mupdf.pdf_dict_len(one))
            ]
        elif _mupdf.pdf_is_array(one):
            waiting += [
                _mupdf.pdf_array_get(one, i) for i in range(_mupdf.pdf_array_len(one))
            ]
        waiting = [x for x in waiting if not _mupdf.pdf_is_indirect(x)]
