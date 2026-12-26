"""The pictures of a file: which pages use them, and is the old one really gone?

A scan shows the hidden words in its picture as well, so the fixed copy blanks that part.
MuPDF writes a new picture for it and leaves the old one where it is. Everything else
that names the old one, such as the resources another page shares, would keep it.

Two halves that share no code. `Used` and `forget` follow the names in the file and take
the old pictures out. `old_left` and `shows_below` ask what MuPDF really paints, and look
at the result.
"""

import hashlib
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

import pymupdf
import pymupdf.mupdf as _mupdf

from .geometry import BBox, intersect
from .order import display_list
from .workload import too_much

_NAME = re.compile(rb"/([^\0\s/()<>\[\]{}%]+)")
_HASH = re.compile(rb"#([0-9A-Fa-f]{2})")
_INLINE = re.compile(rb"\bBI\b(?:[^\0B]|B(?:(?<!\bB)|(?!I\b))){0,2000}?\sID[\0\s]")
"""Up to the next BI at most, or a row of them would be read again from each one."""
_INLINE_END = re.compile(rb"[\0\s>]EI(?=[\0\s]|$)")

_STUB = (
    "<</Type/XObject/Subtype/Image/Width 1/Height 1/BitsPerComponent 1/ImageMask true>>"
)
"""Put in place of a picture nobody shows, so that whatever names it finds something."""

_Key = tuple[int, int]


# ------------------------------------------------------- following names in the file


@dataclass(slots=True)
class _Part:
    """A stream that paints, with the pictures and the other streams it uses."""

    pictures: set[int] = field(default_factory=set)
    inline: set[bytes] = field(default_factory=set)
    """Pictures written into the stream itself."""
    others: dict[_Key, tuple] = field(default_factory=dict)


class Used:
    """The pictures each page can show, in whatever way: painted, in a drawing, as a
    pattern, as a mask, in a comment or as a letter of a font. A name that is in the
    content counts as used, even if it is there for another reason."""

    def __init__(self, doc: pymupdf.Document) -> None:
        self._parts: dict[_Key, _Part] = {}
        self._doc = doc

    def by(self, page: pymupdf.Page) -> tuple[set[int], set[bytes], set[int]]:
        """Numbers of the pictures, the data of those without a number, and the
        streams that were read."""
        held = pymupdf._as_pdf_page(page).obj()
        resources = _mupdf.pdf_dict_get_inheritable(
            held, _mupdf.pdf_new_name("Resources")
        )
        first = self._read(page.read_contents(), resources)
        waiting = [first]
        annots = _get(held, "Annots")
        for i in range(_mupdf.pdf_array_len(annots) if annots else 0):
            looks = _get(_mupdf.pdf_array_get(annots, i), "AP")
            for state in _values(looks):
                one = [state] if _mupdf.pdf_is_stream(state) else _values(state)
                for look in one:
                    if _mupdf.pdf_is_stream(look):
                        waiting.append(self._part(*self._key(look, resources)))
        seen: set[_Key] = set()
        pictures: set[int] = set()
        inline: set[bytes] = set()
        while waiting:
            part = waiting.pop()
            pictures |= part.pictures
            inline |= part.inline
            for key, found in part.others.items():
                if key not in seen:
                    seen.add(key)
                    waiting.append(self._part(key, *found))
        streams = {number for number, _ in seen} | set(page.get_contents())
        return pictures, inline, streams

    def _key(self, held, parent) -> tuple[_Key, object, object]:
        own = _get(held, "Resources")
        around = 0 if own else _mupdf.pdf_to_num(parent)
        return (_mupdf.pdf_to_num(held), around), held, own or parent

    def _part(self, key: _Key, held, resources) -> _Part:
        if key not in self._parts:
            data = _mupdf.fz_buffer_extract_copy(_mupdf.pdf_load_stream(held))
            self._parts[key] = self._read(data, resources)
        return self._parts[key]

    def _read(self, data: bytes, resources) -> _Part:
        part = _Part(inline=set(inline_pictures(data)))
        names = {_plain(n) for n in _NAME.findall(data)}

        def add(held) -> None:
            if _mupdf.pdf_is_stream(held):
                key, *found = self._key(held, resources)
                part.others[key] = tuple(found)

        for name, held in _entries(_get(resources, "XObject")):
            if name not in names:
                continue
            if _is_picture(held):
                part.pictures |= _with_masks(held)
            else:
                add(held)
        for name, held in _entries(_get(resources, "Pattern")):
            if name in names:
                add(held)
        for name, held in _entries(_get(resources, "ExtGState")):
            if name in names:
                add(_get(_get(held, "SMask"), "G"))
                self._letters(_mupdf.pdf_array_get(_get(held, "Font"), 0), add)
        for name, held in _entries(_get(resources, "Font")):
            if name in names:
                self._letters(held, add)
        return part

    @staticmethod
    def _letters(font, add: Callable) -> None:
        for _, letter in _entries(_get(font, "CharProcs")):
            add(letter)


def _get(held, key: str):
    """A value of a dictionary. Whatever is asked of nothing is nothing again."""
    return _mupdf.pdf_dict_gets(held, key) if held is not None else _mupdf.PdfObj()


def _entries(held) -> Iterator[tuple[bytes, object]]:
    for i in range(_mupdf.pdf_dict_len(held)):
        name = _mupdf.pdf_to_name(_mupdf.pdf_dict_get_key(held, i))
        yield (
            name.encode("utf-8", "surrogateescape"),
            _mupdf.pdf_dict_get_val(held, i),
        )


def _values(held) -> list:
    return [value for _, value in _entries(held)]


def _plain(name: bytes) -> bytes:
    return _HASH.sub(lambda match: bytes.fromhex(match[1].decode()), name)


def _is_picture(held) -> bool:
    return _mupdf.pdf_to_name(_get(held, "Subtype")) == "Image"


def _with_masks(held) -> set[int]:
    """The picture and those that say where it shows."""
    masks = [_get(held, key) for key in ("SMask", "Mask")]
    return {_mupdf.pdf_to_num(x) for x in (held, *masks) if _mupdf.pdf_is_stream(x)}


def _versions(held) -> set[int]:
    """The same together with smaller and larger versions of the picture."""
    found = _with_masks(held)
    others = _get(held, "Alternates")
    for i in range(_mupdf.pdf_array_len(others)):
        other = _get(_mupdf.pdf_array_get(others, i), "Image")
        if _mupdf.pdf_is_stream(other):
            found |= _with_masks(other)
    small = _get(held, "Thumb")
    return found | (_with_masks(small) if _mupdf.pdf_is_stream(small) else set())


def inline_pictures(data: bytes) -> Iterator[bytes]:
    """The data of every picture that is written into a stream."""
    at = 0
    while start := _INLINE.search(data, at):
        end = _INLINE_END.search(data, start.end())
        if end is None:
            return
        yield hashlib.sha256(data[start.end() : end.start()]).digest()
        at = end.end()


@dataclass(slots=True)
class Blanked:
    """Pictures of which one page has a new version now."""

    numbers: set[int] = field(default_factory=set)
    inline: set[bytes] = field(default_factory=set)


def replaced(
    doc: pymupdf.Document,
    original: tuple[set[int], set[bytes], set[int]],
    before: tuple[set[int], set[bytes], set[int]],
    after: tuple[set[int], set[bytes], set[int]],
) -> Blanked:
    """Compares what a page uses before and after its pictures were blanked. The
    `original` is from before anything on the page was changed, because MuPDF may write
    the data inside a stream in another way."""
    gone, new = before[0] - after[0], after[0] - before[0]
    left = {_size(doc, x) for x in gone}
    unexplained = {_size(doc, x) for x in new} - left
    # Painted twice and blanked only in one of the places, so the page still uses it
    twice = {x for x in before[0] & after[0] if _size(doc, x) in unexplained}
    inline = original[1] - after[1] if before[1] != after[1] else set()
    return Blanked(gone | twice, inline)


def _size(doc: pymupdf.Document, xref: int) -> tuple[str, str]:
    return doc.xref_get_key(xref, "Width")[1], doc.xref_get_key(xref, "Height")[1]


def forget(
    doc: pymupdf.Document, blanked: Blanked, objects: Iterable[int]
) -> dict[int, set[int]]:
    """Take the old pictures out of the file. One that a page still shows cannot go, or
    the page would lose it: these are returned, each with the pages, counted from 0."""
    if not blanked.numbers and not blanked.inline:
        return {}
    pdf = pymupdf._as_pdf_document(doc)
    old: set[int] = set()
    for xref in blanked.numbers:
        old |= _versions(_mupdf.pdf_new_indirect(pdf, xref, 0))
    objects = [x for x in objects if doc.xref_is_stream(x)]
    pictures = {x for x in objects if doc.xref_get_key(x, "Width")[0] != "null"}
    known = {(_size(doc, x), _raw(doc, x)) for x in old}
    sizes = {size for size, _ in known}
    for xref in pictures - old:
        size = _size(doc, xref)
        if size in sizes and (size, _raw(doc, xref)) in known:
            old.add(xref)
    holders = set()
    if blanked.inline:
        holders = {
            x
            for x in objects
            if x not in pictures
            and not blanked.inline.isdisjoint(inline_pictures(_content(doc, x)))
        }
    shown: dict[int, set[int]] = {}
    used = Used(doc)
    for page in doc:
        numbers, inline, streams = used.by(page)
        here = (old & numbers) | (holders & streams)
        if blanked.inline & inline:
            here |= holders & set(page.get_contents())
        for xref in here:
            shown.setdefault(xref, set()).add(page.number or 0)
    for xref in old - shown.keys():
        doc.update_object(xref, _STUB)
        doc.update_stream(xref, b"\0")
    for xref in holders - shown.keys():
        doc.update_stream(xref, b" ")
    return shown


def _raw(doc: pymupdf.Document, xref: int) -> bytes:
    return hashlib.sha256(doc.xref_stream_raw(xref) or b"").digest()


def _content(doc: pymupdf.Document, xref: int) -> bytes:
    kinds = doc.xref_get_key(xref, "Length1")[0], doc.xref_get_key(xref, "Subtype")[1]
    if kinds[0] != "null" or kinds[1] in ("/Type1C", "/CIDFontType0C", "/OpenType"):
        return b""  # a font
    return doc.xref_stream(xref) or b""


# ----------------------------------------------------------- what MuPDF really paints

_EVEN = 24
"""Shades out of 255 that a blank area may differ in."""

_Point = tuple[float, float]


class _Painted(_mupdf.FzDevice2):
    """Notes every picture that is painted over one of the areas, masks included."""

    def __init__(self, areas: list[BBox]) -> None:
        super().__init__()
        for kind in ("fill_image", "fill_image_mask", "clip_image_mask", "pop_clip"):
            getattr(self, f"use_virtual_{kind}")()
        self.use_virtual_begin_tile()
        self.use_virtual_end_tile()
        self._areas = areas
        self._tiles: list[tuple] = []
        self.found: list[tuple[_mupdf.FzImage, tuple[float, ...], list[BBox]]] = []
        self.masks: list[bool] = []
        """For each picture found: does it only say where some paint goes?"""
        self.repeated = False
        """Is a picture there that is large enough for the words and that the page shows
        again beside it?"""

    def _note(self, image, ctm, mask: bool = True) -> None:
        box = _box(_mupdf.ll_fz_transform_rect(_mupdf.fz_unit_rect, ctm))
        if self._tiles:
            here = [a for a in self._areas if _touch(a, self._tiles[-1])]
            self.repeated |= any(
                box[2] - box[0] >= a[2] - a[0] and box[3] - box[1] >= a[3] - a[1]
                for a in here
            )
            return
        here = [a for a in self._areas if _touch(a, box)]
        if here:
            kept = _mupdf.FzImage(_mupdf.ll_fz_keep_image(image))
            self.found.append((kept, tuple(getattr(ctm, k) for k in "abcdef"), here))
            self.masks.append(mask)

    def fill_image(self, ctx, image, ctm, *_) -> None:
        self._note(image, ctm, False)

    def fill_image_mask(self, ctx, image, ctm, *_) -> None:
        self._note(image, ctm)

    def clip_image_mask(self, ctx, image, ctm, *_) -> None:
        self._note(image, ctm)

    def pop_clip(self, ctx) -> None:
        pass

    def begin_tile(self, ctx, area, view, across, down, ctm, *_) -> int:
        """MuPDF calls this only for a pattern that repeats."""
        self._tiles.append(_box(_mupdf.ll_fz_transform_rect(area, ctm)))
        return 0

    def end_tile(self, ctx) -> None:
        self._tiles.pop()


def _box(rect) -> BBox:
    return rect.x0, rect.y0, rect.x1, rect.y1


def _touch(a: BBox, b: BBox) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _painted(page: pymupdf.Page, areas: list[BBox]) -> _Painted:
    device = _Painted(areas)
    turn = _mupdf.FzMatrix(*page.derotation_matrix)
    _mupdf.fz_run_page(pymupdf._as_fz_page(page), device, turn, _mupdf.FzCookie())
    _mupdf.fz_close_device(device)
    return device


def shows_below(page: pymupdf.Page, areas: list[BBox]) -> tuple[bool, bool]:
    """Does a picture of the new page still show anything in one of the areas? And is
    there one that the page repeats, so that it can be seen beside the area?"""
    device = _painted(page, areas)
    left = any(
        not _is_even(image, matrix, area)
        for image, matrix, here in device.found
        for area in here
    )
    return left, device.repeated


def showing_below(page: pymupdf.Page, areas: list[BBox]) -> list[BBox]:
    """The areas where a picture has something to see under another picture, like a scan
    with a black picture on top."""
    painted = _painted(page, areas).found
    below = []
    for area in areas:
        here = [(image, matrix) for image, matrix, at in painted if area in at]
        if any(not _is_even(image, matrix, area) for image, matrix in here[:-1]):
            below.append(area)
    return below


_ALIKE, _CLEAR = 0.8, 0.5
"""How much the page has to look like a picture, and how much of the contrast has to be
left, for people to see what the picture shows."""
_CLOSE = 3.0
"""Dots for each point of the page."""
_MAX_DOTS = 500_000


def hidden_in(page: pymupdf.Page, areas: Iterable[BBox]) -> list[BBox]:
    """The areas where a picture has something to see that the page does not show, since
    something lies over it or it is cut off there. Whatever the reason, everybody who
    takes the picture out of the file has it."""
    areas = list(dict.fromkeys(areas))
    painted = _painted(page, areas)
    hidden: dict[BBox, None] = {}
    shown = None
    for (image, matrix, here), mask in zip(painted.found, painted.masks, strict=True):
        for area in here:
            if area in hidden or _is_even(image, matrix, area):
                continue
            shown = shown or display_list(page)
            if not _is_on_view(page, shown, image, matrix, mask, area):
                hidden[area] = None
    return list(hidden)


def _is_on_view(page, shown, image, matrix, mask: bool, area: BBox) -> bool:
    """Does the page look like this picture here?"""
    x0, y0, x1, y1 = area
    width, height = page.cropbox.width, page.cropbox.height
    if x0 < -0.5 or y0 < -0.5 or x1 > width + 0.5 or y1 > height + 0.5:
        return False
    inside = intersect(area, (0.0, 0.0, width, height))
    if inside is None:
        return False
    size = (x1 - x0) * (y1 - y0)
    scale = min(_CLOSE, (_MAX_DOTS / max(size, 1e-6)) ** 0.5)
    # Many programs draw the thinnest line one dot wide, so a hatch can be solid there
    pymupdf.TOOLS.set_graphics_min_line_width(scale)
    try:
        seen = shown.get_pixmap(
            matrix=page.derotation_matrix * pymupdf.Matrix(scale, scale),
            colorspace=pymupdf.csGRAY,
            alpha=0,
            clip=pymupdf.Rect(inside) * page.rotation_matrix,
        )
    finally:
        pymupdf.TOOLS.set_graphics_min_line_width(0.0)
    paper = pymupdf.Pixmap(pymupdf.csGRAY, seen.irect, False)
    paper.clear_with(255)
    device = _mupdf.fz_new_draw_device(_mupdf.FzMatrix(), paper.this)
    where, how = _mupdf.FzMatrix(*(v * scale for v in matrix)), _mupdf.FzColorParams()
    if mask:
        black = _mupdf.new_floats(1)
        _mupdf.floats_setitem(black, 0, 0.0)
        _mupdf.fz_fill_image_mask(
            device, image, where, pymupdf.csGRAY.this, black, 1.0, how
        )
        _mupdf.delete_floats(black)
    else:
        _mupdf.fz_fill_image(device, image, where, 1.0, how)
    _mupdf.fz_close_device(device)
    a, b = paper.samples, seen.samples
    mean_a, mean_b = sum(a) / len(a), sum(b) / len(b)
    spread_a = sum((v - mean_a) ** 2 for v in a)
    spread_b = sum((v - mean_b) ** 2 for v in b)
    if not spread_a or spread_b < _CLEAR**2 * spread_a:
        return not spread_a
    together = sum((v - mean_a) * (w - mean_b) for v, w in zip(a, b, strict=True))
    return abs(together) >= _ALIKE * (spread_a * spread_b) ** 0.5


def _is_even(image, matrix: tuple[float, ...], area: BBox) -> bool:
    """Is this part of the picture all of one colour?"""
    a, b, c, d, e, f = matrix
    size = a * d - b * c
    if abs(size) < 1e-9:
        return True
    # Large pictures are read at about three dots for each point of the page
    pixels = _pixels(image, [3 * v for v in matrix])
    wide, high, count = pixels.width, pixels.height, pixels.n
    samples = pixels.samples_mv
    x0, y0, x1, y1 = area
    corners = []
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        u, v = x - e, y - f
        corners.append(((u * d - v * c) / size * wide, (v * a - u * b) / size * high))
    low, top = [255] * count, [0] * count
    first = max(int(min(y for _, y in corners)) + 2, 0)
    for row in range(first, min(int(max(y for _, y in corners)) - 1, high)):
        crossed = list(_crossings(corners, row + 0.5))
        if len(crossed) < 2:
            continue
        start = max(int(min(crossed)) + 2, 0)
        end = min(int(max(crossed)) - 1, wide)
        if start >= end:
            continue
        at = row * pixels.stride
        line = bytes(samples[at + start * count : at + end * count])
        for n in range(count):
            low[n] = min(low[n], min(line[n::count]))
            top[n] = max(top[n], max(line[n::count]))
    return all(t - b <= _EVEN for b, t in zip(low, top, strict=True))


def _crossings(corners: list[_Point], y: float) -> Iterator[float]:
    for (ax, ay), (bx, by) in zip(corners, [*corners[1:], corners[0]], strict=True):
        if (ay <= y) != (by <= y):
            yield ax + (y - ay) * (bx - ax) / (by - ay)


def _pixels(image, matrix: Iterable[float]) -> pymupdf.Pixmap:
    far = 0x7FFFFF80
    whole = _mupdf.FzIrect(-(2**31), -(2**31), far, far)
    found = _mupdf.fz_get_pixmap_from_image(image, whole, _mupdf.FzMatrix(*matrix))
    return pymupdf.Pixmap("raw", found[0])


def _data_of(image) -> bytes | None:
    """The data of a picture as it is in the file."""
    held = _mupdf.ll_fz_compressed_image_buffer(image.m_internal)
    if held is None:
        return None
    return hashlib.sha256(
        _mupdf.ll_fz_buffer_storage_memoryview(held.buffer, 0)
    ).digest()


def _look_of(image) -> bytes:
    pixels = _pixels(image, (image.w(), 0, 0, image.h(), 0, 0))
    return hashlib.sha256(pixels.samples_mv).digest()


def old_left(
    before: pymupdf.Document,
    after: pymupdf.Document,
    areas: dict[int, list[BBox]],
    known: Iterable[int],
) -> bool:
    """Is a picture that was under one of the `areas` of the original still in the new
    file, in an object that is not among the `known` ones?"""
    old: set[bytes | None] = set()
    plain: dict[tuple[int, int], set[bytes]] = {}
    for number, here in areas.items():
        for image, *_ in _painted(before[number], here).found:
            old.add(_data_of(image))
            held = _mupdf.ll_fz_compressed_image_buffer(image.m_internal)
            if held is None or held.params.type == _mupdf.FZ_IMAGE_RAW:
                # Written without packing, so its data is another one in the new file
                size = image.w(), image.h()
                plain.setdefault(size, set()).add(_look_of(image))
    old.discard(None)
    if not old and not plain:
        return False
    known = set(known)
    pdf = pymupdf._as_pdf_document(after)
    for xref in range(1, after.xref_length()):
        if (
            xref in known
            or not _mupdf.pdf_object_exists(pdf, xref)
            or after.xref_get_key(xref, "Width")[0] == "null"
            or not after.xref_is_stream(xref)
        ):
            continue
        if _raw(after, xref) in old:
            return True
        try:
            image = _mupdf.pdf_load_image(pdf, _mupdf.pdf_new_indirect(pdf, xref, 0))
        except Exception:  # noqa: BLE001, S112 - damaged, its data was compared
            continue
        same = plain.get((image.w(), image.h()))
        if _data_of(image) in old or (same and _look_of(image) in same):
            return True
    return any(
        _data_of(image) in old
        or ((same := plain.get((image.w(), image.h()))) and _look_of(image) in same)
        for image in _written_into(after, known)
    )


def _written_into(doc: pymupdf.Document, known: set[int]) -> Iterator:
    """Pictures inside of streams. MuPDF reads them, in a throwaway copy. What the
    streams paint besides has objects of its own."""
    pdf = pymupdf._as_pdf_document(doc)
    pages = {xref: page.xref for page in doc for xref in page.get_contents()}
    streams = [
        xref
        for xref in range(1, doc.xref_length())
        if xref not in known
        and _mupdf.pdf_object_exists(pdf, xref)
        and doc.xref_is_stream(xref)
        and doc.xref_get_key(xref, "Width")[0] == "null"
        and (xref in pages or doc.xref_get_key(xref, "BBox")[0] != "null")
        and _INLINE.search(_content(doc, xref))
    ]
    if not streams:
        return
    everywhere = [(-1e9, -1e9, 1e9, 1e9)]
    with pymupdf.open(stream=doc.tobytes(), filetype="pdf") as copy:
        page = copy.new_page()
        contents = copy.get_new_xref()
        copy.update_object(contents, "<<>>")
        copy.update_stream(contents, b"/X Do")
        copy.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
        for xref in streams:
            colours = copy.xref_get_key(pages.get(xref, xref), "Resources/ColorSpace")
            copy.xref_set_key(xref, "Resources", f"<</ColorSpace {colours[1]}>>")
            copy.xref_set_key(xref, "Subtype", "/Form")
            copy.xref_set_key(xref, "BBox", "[-9999 -9999 9999 9999]")
            copy.xref_set_key(page.xref, "Resources", f"<</XObject<</X {xref} 0 R>>>>")
            page = copy.reload_page(page)
            if not too_much(page):
                yield from (image for image, *_ in _painted(page, everywhere).found)
