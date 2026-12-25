"""Files that hide a second copy of the covered name somewhere a fix may forget.

Built by the producers' environment (`python -m survey.attacks`), used by --fix.
Each attack states whether that copy has to be gone from the fixed file.
"""

import io
import json

import pikepdf
import pymupdf
from pikepdf import Array, Dictionary, Name, String

from . import CACHE, draw
from .draw import Annot, Picture, Raw, Rect, Sheet, Text, scanned
from .place import displayed

NAME = "Wilhelmina Oakhurst"
A4 = (595.0, 842.0)
LINE = Text(60, 200, f"The witness {NAME} was heard first.", "Liberation Serif", 12)
BOX = LINE.box(NAME, 2)
ATTACKS = {}


def attack(title, gone=True):
    def keep(fn):
        ATTACKS[title] = (fn, gone)
        return fn

    return keep


def page(*more, line=LINE, cover=True):
    around = [Text(60, 120, "Court file, third copy", "Liberation Serif", 12),
              Text(60, 260, "The hearing ended at noon.", "Liberation Serif", 12)]  # fmt: skip
    return Sheet(
        [around[0], line, around[1], *([Rect(BOX)] if cover else []), *more], A4
    )


def base(backend="ReportLab", **kw):
    return draw.draw(backend, page(**kw))


def edited(change, data=None):
    pdf = pikepdf.open(io.BytesIO(data or base()))
    change(pdf)
    return draw.save(pdf)


@attack("old revision without the box")
def revision():
    plain = CACHE / "attacks/_work.pdf"
    plain.write_bytes(base(cover=False))
    doc = pymupdf.open(plain)
    doc[0].draw_rect(pymupdf.Rect(BOX), color=(0, 0, 0), fill=(0, 0, 0))
    doc.saveIncr()
    out = plain.read_bytes()
    doc.close()
    plain.unlink()
    assert out.count(b"%%EOF") == 2
    return out


@attack("value of a form field under a comment")
def field():
    data = draw.draw(
        "ReportLab",
        page(line=Text(60, 200, "The witness", "Liberation Serif", 12), cover=False),
    )

    def change(pdf):
        x0, y0, x1, y1 = BOX
        look = pdf.make_stream(
            f"/Tx BMC BT /Helv 11 Tf 2 4 Td ({NAME}) Tj ET EMC".encode()
        )
        font = Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica)
        look.Type, look.Subtype = Name.XObject, Name.Form
        look.BBox, look.Resources = (
            [0, 0, x1 - x0, y1 - y0],
            Dictionary(Font=Dictionary(Helv=font)),
        )
        entry = pdf.make_indirect(Dictionary(
            Type=Name.Annot, Subtype=Name.Widget, FT=Name.Tx, T="witness", TU=f"Name of {NAME}",
            V=String(NAME), DV=String(NAME), F=4, Rect=[x0, 842 - y1, x1, 842 - y0],
            DA="/Helv 11 Tf 0 g", AP=Dictionary(N=look)))  # fmt: skip
        pdf.pages[0].Annots = Array([entry])
        pdf.Root.AcroForm = Dictionary(Fields=[entry], DA="/Helv 11 Tf 0 g")

    return draw.annotate(edited(change, data), [Annot("Square", BOX)])


@attack("words of a black highlight comment")
def note():
    data = draw.annotate(base(cover=False), [Annot("Highlight", BOX, blend="Multiply")])

    def change(pdf):
        entry = pdf.pages[0].Annots[0]
        entry.Contents = String(NAME)
        entry.RC = String(f"<body><p>{NAME}</p></body>")
        entry.T = String("Reviewer")

    return edited(change, data)


@attack("text of a comment under another comment")
def under_note():
    data = draw.draw(
        "ReportLab",
        page(line=Text(60, 200, "The witness", "Liberation Serif", 12), cover=False),
    )
    data = draw.annotate(
        data, [Annot("FreeText", BOX, (1, 1, 1)), Annot("Square", BOX)]
    )

    def change(pdf):
        x0, _, _, y1 = BOX
        first = pdf.pages[0].Annots[0]
        first.Contents = String(NAME)
        font = Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica)
        first.AP.N.Resources.Font = Dictionary(H=font)
        look = first.AP.N.read_bytes()
        first.AP.N.write(
            look
            + f"\nBT 0 g /H 11 Tf {x0 + 2} {842 - y1 + 4} Td ({NAME}) Tj ET".encode()
        )

    return edited(change, data)


@attack("reading text for screen readers")
def described():
    def change(pdf):
        first = pdf.pages[0]
        first.contents_add(
            f"/Span <</ActualText ({NAME}) /Alt ({NAME})>> BDC".encode(), prepend=True
        )
        first.contents_add(b"EMC")
        node = pdf.make_indirect(
            Dictionary(
                Type=Name.StructElem,
                S=Name.P,
                Alt=NAME,
                ActualText=NAME,
                E=NAME,
                T=NAME,
            )
        )
        root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot, K=Array([node])))
        node.P = root
        pdf.Root.StructTreeRoot = root

    return edited(change)


@attack("bookmark, title and XMP")
def titles():
    def change(pdf):
        with pdf.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem(f"Hearing of {NAME}", 0))
        pdf.docinfo["/Title"] = f"Hearing of {NAME}"
        pdf.docinfo["/Keywords"] = NAME.upper()
        with pdf.open_metadata() as meta:
            meta["dc:title"] = f"Hearing of {NAME}"

    return edited(change)


@attack("link address and script")
def links():
    def change(pdf):
        x0, y0, x1, y1 = BOX
        address = "mailto:" + NAME.replace(" ", ".") + "@example.org"
        link = Dictionary(Type=Name.Annot, Subtype=Name.Link, Rect=[x0, 842 - y1, x1, 842 - y0],
                          A=Dictionary(S=Name.URI, URI=address))  # fmt: skip
        pdf.pages[0].Annots = Array([pdf.make_indirect(link)])
        pdf.Root.OpenAction = Dictionary(S=Name.JavaScript, JS=f"var who = '{NAME}';")

    return edited(change)


@attack("attached file", gone=False)
def attached():
    def change(pdf):
        pdf.attachments["list.txt"] = NAME.encode()

    return edited(change)


@attack("object nothing refers to")
def orphan():
    data = base()
    at = data.rindex(b"startxref")
    start = int(data[at:].split()[1])
    loose = f"900 0 obj\n<</Length 99>>\nstream\nBT ({NAME}) Tj ET\nendstream\nendobj\n".encode()
    # Placed after the last table, so no table is wrong and no reader looks there.
    return data + loose + f"startxref\n{start}\n%%EOF\n".encode()


@attack("private data of an editor")
def private():
    def change(pdf):
        data = pdf.make_stream(f"undo: BT ({NAME}) Tj ET".encode())
        pdf.pages[0].PieceInfo = Dictionary(
            Editor=Dictionary(LastModified="D:2024", Private=data)
        )
        pdf.Root.PieceInfo = Dictionary(Editor=Dictionary(Private=String(NAME)))

    return edited(change)


@attack("small preview picture")
def thumbnail():
    def change(pdf):
        look = pdf.make_stream(bytes(range(256)) * 12)
        look.Type, look.Subtype, look.Width, look.Height = (
            Name.XObject,
            Name.Image,
            32,
            32,
        )
        look.ColorSpace, look.BitsPerComponent = Name.DeviceRGB, 8
        look.Previewed = Name.Yes
        pdf.pages[0].Thumb = look

    return edited(change)


@attack("single letters with kerning")
def kerned():
    parts = " ".join(f"<{c.encode().hex()}> {n % 7 - 3}" for n, c in enumerate(NAME))
    code = f"BT /F0 12 Tf 60 642 Td (The witness ) Tj [{parts}] TJ ( was heard.) Tj ET"
    from reportlab.pdfbase.pdfmetrics import stringWidth

    x0 = 60 + stringWidth("The witness ", "Helvetica", 12)
    x1 = x0 + stringWidth(NAME, "Helvetica", 12)
    return draw.draw(
        "hand written", Sheet([Raw(code), Rect((x0 - 1, 188, x1 + 1, 204))], A4)
    )


@attack("own letter codes without a table")
def coded():
    """Codes 1, 2, 3 stand for the letters. Only the glyph names tell which."""
    letters = sorted(set(LINE.s))
    codes = {c: n + 1 for n, c in enumerate(letters)}
    names = {" ": "space", ".": "period"}

    def change(pdf):
        pdf.pages[0].Resources.Font.F0.Encoding = Dictionary(
            Type=Name.Encoding,
            Differences=Array([1, *[Name("/" + names.get(c, c)) for c in letters]]),
        )

    from reportlab.pdfbase.pdfmetrics import stringWidth

    raw = "".join(f"{codes[c]:02x}" for c in LINE.s)
    x0 = 60 + stringWidth("The witness ", "Helvetica", 12)
    x1 = x0 + stringWidth(NAME, "Helvetica", 12)
    sheet = Sheet(
        [
            Raw(f"BT /F0 12 Tf 60 642 Td <{raw}> Tj ET"),
            Rect((x0 - 1, 188, x1 + 1, 204)),
        ],
        A4,
    )
    return edited(change, draw.draw("hand written", sheet))


@attack("drawn twice at the same place")
def shadow():
    twin = Text(
        LINE.x + 0.4, LINE.y + 0.4, LINE.s, LINE.font, LINE.size, (0.5, 0.5, 0.5)
    )
    around = page(cover=False)
    around.ops += [twin, Rect(LINE.box(NAME, 3))]
    return draw.draw("PyMuPDF", around)


@attack("same content used by two pages", gone=False)
def twins():
    """The second page shows the name in the open, so it stays there."""

    def change(pdf):
        first = pdf.pages[0]
        pdf.pages.append(first)

    data = edited(change, base(cover=False))
    return draw.annotate(data, [Annot("Square", BOX)])


@attack("copy on a switched off layer", gone=False)
def layer():
    """The copy is its own uncertain finding, so nobody asked to remove it."""

    def change(pdf):
        group = pdf.make_indirect(Dictionary(Type=Name.OCG, Name=String("Draft")))
        over = pikepdf.open(
            io.BytesIO(
                draw.draw(
                    "ReportLab",
                    Sheet([Text(60, 400, NAME, "Liberation Serif", 12)], A4),
                )
            )
        )
        form = pdf.copy_foreign(over.pages[0].as_form_xobject())
        form.OC = group
        first = pdf.pages[0]
        first.contents_add(b"q", prepend=True)
        first.contents_add(f"Q {first.add_resource(form, Name.XObject)} Do".encode())
        pdf.Root.OCProperties = Dictionary(
            OCGs=[group], D=Dictionary(OFF=[group], Order=[group])
        )

    return edited(change)


@attack("letters in the picture of a scan")
def picture():
    lines = [
        Text(t.x, t.y, t.s, t.font, t.size, invisible=True)
        for t in page(cover=False).ops
    ]
    return draw.draw("ReportLab", Sheet([scanned(lines), *lines, Rect(BOX)], A4))


@attack("name inside nested drawings")
def nested():
    return draw.nest(base("PyMuPDF"), depth=4)


@attack("turned and cropped page")
def turned():
    return draw.rotate(draw.crop(base("fpdf2"), 30, 20, 10, 40), 270)


@attack("transparent picture above the box")
def clear():
    return draw.draw("PyMuPDF", page(Picture(BOX, "clear")))


if __name__ == "__main__":
    folder = CACHE / "attacks"
    folder.mkdir(exist_ok=True)
    listed = []
    for number, (title, (make, gone)) in enumerate(ATTACKS.items()):
        file = f"{number:02d}-{title.replace(' ', '-').replace(',', '')}.pdf"
        (folder / file).write_bytes(make())
        listed.append(
            {
                "file": file,
                "title": title,
                "gone": gone,
                "text": NAME,
                "place": displayed(BOX, A4),
            }
        )
    (folder / "manifest.json").write_text(json.dumps(listed, indent=1))
    print(f"{len(listed)} attacks")
