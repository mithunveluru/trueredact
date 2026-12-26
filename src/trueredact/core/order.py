"""The order in which a page's comments and form fields are painted.

A file lists both in `/Annots`, and most viewers paint them in that order. MuPDF paints
all comments first and all fields after them, so for MuPDF a value lies on top of the
black comment that hides it elsewhere. Browsers built on PDFium do the same as MuPDF.
"""

import re

import pymupdf
from pymupdf import mupdf as _mupdf


class PaintOrder:
    """How the numbers of MuPDF's paint operations change once comments and fields come
    in the order of the file. Nothing changes on a page where both orders agree."""

    def __init__(self, page: pymupdf.Page, count: int) -> None:
        """`count` is the number of all operations on the page."""
        self._new = list(range(count))
        self.fields: frozenset[int] = frozenset()
        """New numbers of what fields paint, where some viewers paint them later."""
        self.made_up: frozenset[int] = frozenset()
        """New numbers of what is not in the file: MuPDF writes SIGN on each signature
        field that nobody has signed."""
        mixed = _mixed(page)
        if mixed is None:
            return
        comments, fields, ordered = mixed
        sizes = [_operations(item) for item in comments + fields]
        at = count - sum(sizes)
        starts = []
        for size in sizes:
            starts.append(at)
            at += size
        at = count - sum(sizes)
        painted: list[int] = []
        made_up: list[int] = []
        for index in ordered:
            new = range(at, at + sizes[index])
            self._new[starts[index] : starts[index] + sizes[index]] = new
            if index >= len(comments):
                painted += new
                if _is_made_up(page.parent, fields[index - len(comments)]):
                    made_up += new
            at += sizes[index]
        self.fields = frozenset(painted)
        self.made_up = frozenset(made_up)

    def __getitem__(self, number: int) -> int:
        """Letters that paint nothing have the number -1."""
        return self._new[number] if number >= 0 else number


class _Colourless(_mupdf.FzDevice2):
    """Counts the paint operations and notes those in a colour called None."""

    _KINDS = (
        *("fill_path", "stroke_path", "fill_text", "stroke_text", "ignore_text"),
        *("fill_shade", "fill_image", "fill_image_mask"),
    )

    def __init__(self) -> None:
        super().__init__()
        for kind in self._KINDS:
            getattr(self, f"use_virtual_{kind}")()
        self.count = 0
        self.found: list[int] = []

    def _path(self, space) -> None:
        if space and space.type == _SEPARATION:
            inks = range(space.n)
            if all(_mupdf.ll_fz_colorspace_colorant(space, i) == "None" for i in inks):
                self.found.append(self.count)
        self.count += 1

    def fill_path(self, ctx, path, even_odd, ctm, space, *_) -> None:
        self._path(space)

    def stroke_path(self, ctx, path, stroke, ctm, space, *_) -> None:
        self._path(space)

    def fill_text(self, ctx, *_) -> None:
        self.count += 1

    def stroke_text(self, ctx, *_) -> None:
        self.count += 1

    def ignore_text(self, ctx, *_) -> None:
        self.count += 1

    def fill_shade(self, ctx, *_) -> None:
        self.count += 1

    def fill_image(self, ctx, *_) -> None:
        self.count += 1

    def fill_image_mask(self, ctx, *_) -> None:
        self.count += 1


_SEPARATION = 7


def colourless(page: pymupdf.Page, place: "PaintOrder") -> frozenset[int]:
    """The places in the paint order of shapes in the colour None. The standard says that
    it leaves no mark, and MuPDF paints it."""
    pdf = pymupdf._as_pdf_document(page.parent)
    drawings = [_mupdf.pdf_load_object(pdf, x[0]) for x in page.get_xobjects()]
    held = [_mupdf.pdf_dict_gets(one, "Resources") for one in drawings]
    held.append(
        _mupdf.pdf_dict_get_inheritable(
            pymupdf._as_pdf_page(page).obj(), _mupdf.pdf_new_name("Resources")
        )
    )
    if not any(map(_has_no_colour, held)):
        return frozenset()
    device = _Colourless()
    _mupdf.fz_run_page(
        pymupdf._as_fz_page(page), device, _mupdf.FzMatrix(), _mupdf.FzCookie()
    )
    _mupdf.fz_close_device(device)
    return frozenset(place[number] for number in device.found)


def _has_no_colour(resources) -> bool:
    spaces = _mupdf.pdf_dict_gets(resources, "ColorSpace")
    for i in range(_mupdf.pdf_dict_len(spaces)):
        inks = _mupdf.pdf_array_get(_mupdf.pdf_dict_get_val(spaces, i), 1)
        first = _mupdf.pdf_array_get(inks, 0) if _mupdf.pdf_is_array(inks) else inks
        if _mupdf.pdf_to_name(first) == "None":
            return True
    return False


def display_list(page: pymupdf.Page) -> pymupdf.DisplayList:
    """All a page paints, in the order of the file."""
    mixed = _mixed(page)
    if mixed is None:
        return page.get_displaylist(annots=1)
    comments, fields, ordered = mixed
    this = pymupdf._as_pdf_page(page)
    shown = _mupdf.FzDisplayList(_mupdf.fz_bound_page(page.this))
    device = _mupdf.fz_new_list_device(shown)
    unturned, cookie = _mupdf.FzMatrix(), _mupdf.FzCookie()
    _mupdf.pdf_run_page_contents(this, device, unturned, cookie)
    items = comments + fields
    for index in ordered:
        _mupdf.pdf_run_annot(items[index], device, unturned, cookie)
    _mupdf.fz_close_device(device)
    return pymupdf.DisplayList(shown)


def _mixed(page: pymupdf.Page) -> tuple[list, list, list[int]] | None:
    """Comments, fields, and the places in both lists together in the order of the
    file. None if MuPDF's order is the same."""
    this = pymupdf._as_pdf_page(page)

    def chain(one, following) -> list:
        found = []
        while one.m_internal:
            found.append(one)
            one = following(one)
        return found

    fields = chain(_mupdf.pdf_first_widget(this), _mupdf.pdf_next_widget)
    if not fields:
        return None
    comments = chain(_mupdf.pdf_first_annot(this), _mupdf.pdf_next_annot)
    if not comments:
        return None
    # MuPDF leaves some entries out, such as links, and keeps the order of the others
    items = comments + fields
    objects = [_mupdf.pdf_annot_obj(item) for item in items]
    comment, field = 0, len(comments)
    ordered = []
    listed = _mupdf.pdf_dict_gets(this.obj(), "Annots")
    for i in range(_mupdf.pdf_array_len(listed)):
        entry = _mupdf.pdf_array_get(listed, i)
        if comment < len(comments) and _same(objects[comment], entry):
            ordered.append(comment)
            comment += 1
        elif field < len(items) and _same(objects[field], entry):
            ordered.append(field)
            field += 1
    ordered += [*range(comment, len(comments)), *range(field, len(items))]
    return None if ordered == sorted(ordered) else (comments, fields, ordered)


def _same(one, other) -> bool:
    return not _mupdf.pdf_objcmp_resolve(one, other)


def _is_made_up(doc: pymupdf.Document, field) -> bool:
    kind = _mupdf.pdf_widget_type(field)
    if kind != _mupdf.PDF_WIDGET_TYPE_SIGNATURE or _mupdf.pdf_widget_is_signed(field):
        return False
    # MuPDF draws its own word even if the file has a drawing, which may hold a name
    looks = _mupdf.pdf_dict_gets(_mupdf.pdf_annot_obj(field), "AP")
    own = _mupdf.pdf_dict_gets(looks, "N")
    if not _mupdf.pdf_is_stream(own):
        return True
    drawn = doc.xref_stream(_mupdf.pdf_to_num(own)) or b""
    return not re.search(rb"T[jJ]|['\"]|\bDo\b", drawn)


def _operations(item) -> int:
    """How many paint operations one comment or field takes."""
    found: list = []
    device = pymupdf.JM_new_bbox_device(found, False)
    _mupdf.pdf_run_annot(item, device, _mupdf.FzMatrix(), _mupdf.FzCookie())
    _mupdf.fz_close_device(device)
    return len(found)
