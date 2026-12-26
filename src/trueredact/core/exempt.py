"""The short list of what the search for removed words leaves alone, and why.

Everything else is searched. These are words of file formats, not of people: a hidden
"Mr Page" must not stop every `/Type /Page` from being a page. All of them count only
for one word on its own and only in the place named here. The removal and the check
after it both use this list, and each has its own code around it.
"""

import re
from functools import lru_cache

import pymupdf.mupdf as _mupdf


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


DATE_KEYS = frozenset((b"/CreationDate", b"/ModDate", b"/M", b"/LastModified"))
DATE = re.compile(rb"(?:D:)?\d{4,14}(?:Z|[+-]\d\d'?(?:\d\d'?)?)*(?:\d\d'?\d\d'?)?")
"""When the file was made. Programs write it, and a hidden year would match each time.
A value of these keys that is no date is searched."""

XML_DATES = frozenset(
    ("CreateDate", "ModifyDate", "MetadataDate", "when", "DateCreated", "modDate")
    + ("CreationDate", "ModDate", "creationDate", "timeStamp", "DateTimeOriginal")
)
XML_DATE = re.compile(
    r"\s*\d{4}(?:-\d\d(?:-\d\d(?:T[\d:.]+(?:Z|[+-]\d\d:?\d\d)?)?)?)?\s*"
)
"""The same in metadata."""

COLLECTIONS = frozenset(
    (b"Adobe", b"Identity", b"UCS", b"Japan1", b"GB1", b"CNS1", b"Korea1", b"KR")
)
"""Which list of letters an Asian font uses. Another word would lose the letters."""

TYPEFACES = _words(
    "arial times roman courier helvetica symbol dingbats zapf georgia "
    "verdana calibri cambria consolas tahoma trebuchet garamond palatino bookman "
    "century gothic futura optima lucida candara constantia corbel segoe liberation "
    "dejavu noto open source sans serif mono new text display black bold light medium "
    "regular italic oblique heavy thin semibold demi book narrow condensed extended "
    "roboto lato inter ubuntu cantarell computer modern latin minion myriad mincho "
    "gothic song ming std pro nimbus psmt"
)
"""Names of common typefaces and their styles. Another name would change the letters."""

XML_PREFIXES = _words(
    "x xml xmlns rdf rdfs dc dcterms xmp xap xmpMM xapMM xmpRights xapRights xmpTPg xapTPg "
    "xmpG xapG xmpBJ xapBJ xmpDM xmpidq xmpNote stRef stEvt stFnt stDim stVer stJob "
    "stMfs pdf pdfaid pdfuaid pdfxid pdfaExtension pdfaSchema pdfaProperty pdfaType "
    "pdfaField photoshop tiff exif exifEX aux crs illustrator Iptc4xmpCore Iptc4xmpExt "
    "prism plus xfa xdp xsi xhtml"
)
XML_WORDS = _words(
    "html head body div span p br b i u a font table tr td th ul ol li sup sub img meta "
    "style class title href src align color size face type lang dir "
    "xpacket xml begin end id bytes version encoding standalone "
    "template subform subformSet field value text caption para border edge corner fill "
    "bind event script items ui textEdit numericEdit dateTimeEdit checkButton "
    "choiceList button signature margin draw area contentArea pageSet pageArea medium "
    "page image line rectangle arc exData float integer decimal date time dateTime "
    "boolean variables assist toolTip speak desc proto traversal traverse keep break "
    "occur calculate validate message format picture submit manifest ref extras config "
    "present name access layout match use usehref locale x y w h short long"
)
XML_HOSTS = re.compile(
    r"adobe:ns:meta/?|(?:https?://)?(?:ns\.adobe\.com|(?:www\.)?w3\.org|purl\.org"
    r"|(?:www\.)?aiim\.org|(?:www\.)?npes\.org|(?:www\.)?xfa\.org|iptc\.org"
    r"|prismstandard\.org|ns\.useplus\.org|cipa\.jp)/[^\"'\s<>]*"
)
"""Words of the metadata language and of forms written in XML. They say what a value
means, and programs could not find the value without them. A tag with a prefix that is
not in this list is searched, and so is one a form gives its own data."""

LETTER_TABLE = _words(
    "cidinit procset findresource begin begincmap endcmap cidsysteminfo registry "
    "ordering supplement adobe identity ucs cmapname cmaptype cmap currentdict "
    "defineresource pop end dict dup def codespacerange begincodespacerange "
    "endcodespacerange beginbfchar endbfchar beginbfrange endbfrange begincidrange "
    "endcidrange begincidchar endcidchar notdef usecmap wmode uidoffset xuid"
)
"""Words of the tables that give the codes of a font their letters. The codes in them
are numbers such as <0041>, which a hidden number could equal."""

PALETTE_LETTERS = 6
"""A table of colours is raw bytes. A grey ramp holds "abc" and "789", so a word needs
this many letters to be looked for in one."""

CHANCE_LETTERS = 4
CHANCE_CONTROLS = 4
CHANCE_RUN = re.compile(r"[^\x00-\x08\x0e-\x1f\x7f-\x9f]{12,}")
"""In raw data (more control characters than the second number) a word of three letters
turns up by chance every few megabytes, so it needs readable text around it. Four
letters turn up once in 300 megabytes."""

STATES = frozenset(("Off", "On", "Yes", "No"))
CHOSEN = frozenset((b"/V", b"/DV", b"/AS", b"/C"))
"""Keys with names a person may have chosen: the state of a button and the class of a
part. A word of PDF itself is no excuse there, apart from these four states."""

PDF_WORDS = _words(
    "Link Comment Key Help NewParagraph Insert Graph PushPin Paperclip Tag Speaker Mic "
    "Cyan Magenta Yellow Black Spot Process WinAnsi MacRoman MacRomanEncoding "
    "MacExpertEncoding StandardEncoding PDFDocEncoding Workspace Courier Helvetica "
    "PageLabel Artifact ReversedChars Clip Pagination Header Footer Heading Body Chart "
    "Diagram Textbox Slide Worksheet Workbook Endnote Footnote InlineShape Placement "
    "Block Inline Start Center Justify TextAlign SpaceBefore SpaceAfter StartIndent "
    "EndIndent TextIndent LineHeight BaselineShift WritingMode BorderColor Scope Row "
    "Column Both Summary Headers ListNumbering Decimal UpperRoman LowerRoman UpperAlpha "
    "LowerAlpha Disc Circle Square BackgroundColor BorderStyle BorderThickness Padding "
    "Before After Attached Bottom Left Right Overlay Company Manager SourceModified "
    "Trapped True False Unknown Marked MarkInfo UserProperties Suspects ViewerPreferences "
    "DisplayDocTitle Direction Version Extensions BaseVersion ExtensionLevel Color "
    "ToolTip Copyright Rights View Design Zoom Hidden Visible Stamp"
)
"""Words the PDF format uses as names, on top of those MuPDF knows. Without them the
file is no longer read rightly."""

COMMANDS = re.compile(
    r"\b(?:this|for|var|function|return|event|value|app|new|while|with|false|true|"
    r"null|else|switch|case|break|try|catch|util|color|get\w*|set\w*)\b"
)
"""Words of the programming language in scripts."""


@lru_cache(maxsize=1)
def pdf_words() -> frozenset[str]:
    """Words of PDF itself: those MuPDF knows, and some more."""
    start = "PDF_ENUM_NAME_"
    known = (name[len(start) :] for name in dir(_mupdf) if name.startswith(start))
    return PDF_WORDS.union(known)


def is_common_face(name: str) -> bool:
    """Does the name of a font consist of common words only, as Georgia-Bold does?"""
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", name.rpartition("+")[2])
    return all(len(word) < 3 or word.lower() in TYPEFACES for word in words)


def is_known_tag(name: str) -> bool:
    """Is this the name of a tag or attribute from a common format?"""
    prefix, _, rest = name.rpartition(":")
    if prefix == "xmlns":
        return rest in XML_PREFIXES
    return prefix in XML_PREFIXES if prefix else rest in XML_WORDS or rest == "xmlns"
