# Measurements behind the engine

How PyMuPDF 1.28.2 reports a page. The engine relies on these facts, and tests pin them.

They were first measured in 2026 on small test files and on 4,397 pages of ordinary PDFs from
33 programs. Those PDFs were private and are not available, so the counts on this page
cannot be repeated. The accuracy of today's engine is measured separately, see
[ACCURACY.md](ACCURACY.md).

## One order for text, shapes and pictures

`page.get_bboxlog()` lists every paint operation of a page. The index in this list is the
`seqno` that `get_texttrace()` and `get_drawings()` report. The count starts at 0 on every
page, so numbers from two pages must not be compared.

For a page painted as picture, text, rectangle, picture, text:

| Source | Reports |
| :- | :- |
| `get_texttrace()` | text at 1 and 4 |
| `get_drawings()` | rectangle at 2 |
| `get_bboxlog()` | pictures at 0 and 3 |
| `get_image_info()['number']` | 0 and 2, which is only a running number and not the order |

Earlier versions of this page looked only at the last row and said that pictures cannot be
ordered. That was wrong. The test is
`test_pictures_text_and_shapes_share_one_paint_order`.

A text and a shape shared one number on 11 of the 4,397 pages. If that happens, the order
is unknown and the answer is uncertain.

## Coordinates

- `get_texttrace()` and `get_drawings()` ignore the rotation of the page. Both report the
  same coordinates at 0, 90, 180 and 270 degrees, so they can be compared directly.
- Both measure from the corner of the cropped page (CropBox), not of the full sheet.
- `get_text("dict")` does apply the rotation. The engine does not use it.
- To draw a box on a rendered page, use `page.rotation_matrix`.

## Nested drawings

Drawings placed inside other drawings (form XObjects) are already unpacked by MuPDF. Their
content has page coordinates and the right order. Nothing has to be followed by hand.

## Errors and warnings

MuPDF does not raise an exception on a broken page. It returns what it could save and
reports the problem to a callback. Errors and warnings use two callbacks. On 4,419 pages,
an error came up on 1 page and a warning on 144, mostly harmless font messages. So the
engine treats errors as "could not read this page" and ignores warnings.

## Smaller facts

| Fact | What follows |
| :- | :- |
| An outline without a fill has the opacity `None` | Do not expect a number |
| Invisible text (render mode 3) is still reported | It can be copied, so it counts |
| Files with a password open without an error | The loader has to ask |
| A redaction mark that was not applied paints nothing | It is read from the annotations |
| `apply_redactions()` really removes text | It is used to make correct test files |
| A path's box can be much larger than what it paints | Clips and the exact inside are used |

The last one caused 1,598 false alarms in the first version of the detector.
