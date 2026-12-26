# What TrueRedact cannot do

TrueRedact looks for text that is hidden from the eye but still in the file. "No hidden
text found" means that it found none in the parts it checked. It is not a promise about
the whole file, so always read a file yourself before you share it. What our tests found, and
what they missed, is in [ACCURACY.md](ACCURACY.md).

## Things it does not look at

- **Names you never covered.** It looks under covers. It does not know what is private.
- **Text inside pictures.** A scan, a photo or a screenshot is a picture. It does not read
  the words in it. A page that is only a picture gets "could not check".
- **Attached files.** A PDF can carry other files, also behind a paperclip on a page. They
  are never opened. You are told when there are some.
- **Document properties**, such as the author and the title. A check does not look in them.
- **Older versions inside the file.** Some programs keep earlier versions of a document in
  the same PDF. A check does not look for them. The fixed copy is written new and leaves
  them out.
- **Files with a password.** Save a copy without the password first.
- **Comments that anyone can open.** A normal sticky note is not hidden, so a check does not
  point it out. Read the comments yourself.

## Where it asks you to look

These get the answer "could not check", because the file does not settle the question:

- **A picture with many details over text.** Where a picture is plain or smooth, the text
  under it is reported as a leak. Where it is full of details, such as a logo or a grainy
  photo, TrueRedact cannot tell a cover from an ordinary scan with recognised text under it.
  Sometimes only part of a name is reported and the rest is left for you to look at.
  A scan with only a few recognised words is often undecided too, even if nothing is
  covered, because there are too few words to compare.
- **Letters that are only half covered**, or crossed by lines so thin that programs draw
  them differently. In our last test, 3 of 20 files with half covered letters were called a
  leak instead.
- **Covered text that can also be read somewhere else on the same page.**
- **A comment typed over a filled form field.** Some programs paint the field last, and then
  the words of the comment are hidden under it.
- **Text on a layer that is switched off.**
- **Text that the page does not show.** It can be cut away, lie outside the visible page, or
  be in a comment or form field that is set to be hidden. You do not see it, but it is in
  the file. This is often harmless. Some booklets of the IRS, for example, carry notes for the
  printer outside the page, so a normal document can get this answer.
- **A page that is damaged, or has too much on it to finish.** A page that would take very
  long to draw is not started. If a file has such a page, there is no fixed copy of it.

## Where it may report something you do not mind

- **Dark boxes you can see through.** A dark box counts as a cover from 50 percent opacity.
  Somebody drew it to hide the words, and the words can be copied.
- **White text on white, and invisible text on empty paper.** Both count as hidden text.
  Some form templates contain invisible marker words, and they show up too.
- **Labels on finished redactions.** Some programs remove the text and then print a label
  such as a reason code under or inside the box. TrueRedact can report such a label. We
  know of one real public file where this happens, see [ACCURACY.md](ACCURACY.md#real-public-files).

If two different words are printed across each other, the answer depends on what still shows
of each. This can go wrong in both directions.

## Languages

- **Hindi works less well than Latin letters.** Hidden words are found, but signs can be
  missing or come out in the wrong order. In our last test, 4 of 9 hidden texts in Hindi came
  back exactly.
- **Other scripts have few tests.** The last test has 16 files each in Greek, Russian and
  Japanese, 15 in Chinese, 14 in Hebrew, and 13 each in Arabic and Hindi. Not all of them
  hide something.
- **The translations of the website** have not been checked by native speakers.

## The fixed copy

**What it removes.** The text that was found, and the uncertain places you tick. Then it
searches the rest of the file for the same words: document properties, bookmarks, comments,
form fields, link addresses, scripts and more. It looks for the whole phrase and for each
word of it, in different spellings and encodings. An ordinary word from the hidden text can
disappear from a title this way.

**What stays, although you may not expect it:**

- **The same words where nobody covered them.** If a name is hidden on page 1 and printed
  openly on page 2, it stays on page 2, and may stay in the title. You are told which
  words and pages, unless they are ordinary words.
- **The same picture where nobody covered it.** If part of a scan is covered on one page and
  another page shows the same picture openly, it stays there. You are told which page.
- **Other forms of a hidden word are not found:** initials (jsmith), plurals and word endings
  (Smiths, Katarzyny), Müller when Mueller was hidden, a word cut at a line end whose other
  half is nowhere, short local phone numbers, and lookalike letters of another alphabet.
- **Words with fewer than 3 letters or digits** are not searched for in the rest of the file.
  They would match everywhere.
- **Dates written in another order or with the month as a word.** If 12.05.1986 was hidden,
  12/05/1986 and 12051986 are found, but 05/12/1986, 1986-05-12 and 12 May 1986 are not.
- **A few words the file format needs**, such as names of common fonts and the date on which
  the file was made.

**What can look different.** If a picture covers a name in a scan, the scan below it shows the
name too. In the fixed copy, both lose that place. It becomes a plain block in the main
colour of the cover. So a logo there is lost, and a label that lies on it can be painted over.

**Where it does not search:** in picture data, font programs, colour profiles and attached
files. Attached files are kept as they are.

**When you get no fixed copy, or only part of one:**

- **The font does not name its letters.** Then nobody can search the rest of the file for the
  hidden words. This happens with some Hindi and Arabic files.
- **Part of the file cannot be read**, or holds the words in a place that cannot be changed
  without breaking the file.
- **A page is too heavy to draw**, or the file holds far more text than a normal document.
- **By chance, with some older encrypted files.** Such a file has a random number that belongs
  to its key and cannot be changed. Rarely, it spells a short hidden word, and then the
  check of the new copy fails.
- **Removing the text would change what is around it.** One example is a second copy of the
  words, squashed to a line of dots. You are told which places are left.

In all these cases, fix the document in the program that made the PDF.

**What it cannot notice:** a font that gives its letters false names. The words are then
searched for as the font spells them, and a copy in the title can stay.

**A digital signature no longer matches after a fix**, because the file has changed. You are
told when this happens.

## What was not tested

- **Redactions made in Adobe Acrobat, Microsoft Word or Apple Preview.** We had no such
  files.
- **Forms, layers and signatures from real life.** They were only tested on files we built.
- **Scans from a real text recognition program under a cover.** Such programs use a special font
  without letter shapes. We tested with a font like that made by hand, not with files from
  Tesseract.

## Size and time

| Where | Largest file | Most pages |
| :- | -: | -: |
| Website | 50 MB | 500 |
| On your computer | 100 MB, can be raised | 500, can be raised |

Hundreds of pages take time. One 500 page test file full of text took two to
three minutes, in a browser and with `trueredact scan`, on a laptop with an Intel Core
i7-1165G7 that was busy with other work. A phone or an older computer can need much longer, and
other files can be slower or faster. You can cancel at any time.

## Files from people you do not trust

A PDF can be built to attack the program that reads it. TrueRedact reads files with MuPDF,
a large library written in C. The website runs it inside the browser's own protection. If
you check hostile files with the version on your computer, use a virtual machine or a
container.
