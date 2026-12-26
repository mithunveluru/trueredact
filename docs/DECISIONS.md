# Decisions

The choices that shaped TrueRedact, and why. All of them are in force.

## PyMuPDF reads the PDF, pinned to 1.28.2

**Context.** The engine needs letters, shapes and pictures of a page in one coordinate
system and in the order they were painted.

**Decision.** Use PyMuPDF, pinned to one version.

**Options.** pikepdf reads PDF objects but does not lay out text. pdfplumber shows less of
the painting order. Writing our own reader would mean rebuilding a PDF interpreter.

**Consequences.**
- A new version could change answers without a warning, so the version is pinned.
- PyMuPDF 2.x is held back. It had no build for the browser when we checked on 26 December
  2026, and the website and the program must run the same version.
- PyMuPDF and MuPDF are under the AGPL 3.0 or a commercial licence, while this repository
  is under the MIT licence. See [THIRD_PARTY_NOTICES](../THIRD_PARTY_NOTICES).

## The order of painting comes from MuPDF

**Decision.** Text, shapes and pictures are ordered by `seqno`, which is the index in
`page.get_bboxlog()`. A cover only hides what was painted before it.

**Correction.** Earlier versions of this document said that pictures have no usable paint
order. That was wrong. `get_image_info()['number']` is only a running number, but
`get_bboxlog()` lists pictures in the same sequence as text and shapes.

**Second correction.** The numbers of shapes were taken as they came. But `get_drawings()`
skips empty paths, and `get_bboxlog()` counts them. The numbers are corrected now.

**Consequences.** This is how MuPDF behaves, not something it promises. Tests pin it, and
every page is checked before its pictures are ordered. If the order is unclear, the answer
is uncertain.

## Letters are compared, not lines

**Context.** The first engine asked whether a box covers most of a piece of text. Programs
often store a whole line as one piece, so a box over one name in the line was missed.

**Decision.** Compare each letter with everything painted over it, and report only the
covered letters. A letter counts as covered from 65 percent of its ink, and as readable below
40 percent. The reasons for both numbers are next to them in `detector.py`.

**Consequences.** Boxes over part of a line, several boxes over one name, tilted boxes,
rounded boxes, thick lines and pen strokes are all handled by the same rule. Reading
single letters is slow, so it only happens on pages where something could hide text.

## The drawn page settles unclear cases

**Decision.** Where shapes and order are not enough, the engine draws the page and looks at
it. This is used for pictures, unusual blending and text in the colour of its background.

**Options.** The first engine refused to look at pixels at all, so that every answer could be
explained from the file alone. It had to give up on every picture.

**Consequences.** There is still no text recognition and no AI. A plain picture over text is
a leak. A picture with many details, such as some photos, often stays uncertain, because a
scan with recognised text under it looks the same in the file.

## Text that cannot be seen is never clean

**Context.** Rules for known covers are not enough. A reviewer read the code and built 65
files with hidden text at its weak spots. 22 were called clean, for example names under
many thin lines or under a cover made of small pictures.

**Decision.** Keep the rules, and add a check that knows none of them. The page is drawn with
and without its text. A letter that makes no difference is hidden. Text that is cut away, lies
outside the visible page or belongs to a hidden comment or field is uncertain.

**Options.** More rules would only have covered the tricks we already knew.

**Consequences.**
- Checking takes longer. On our set of public documents it took about 1.8 times as long as
  before. Missing hidden text is worse than waiting.
- Harmless files can be uncertain. Some IRS booklets carry notes for the printer outside the
  page. We found no rule that skips such notes and could not also skip a name.

## A page that is too heavy is not started

**Context.** A PDF of a few kilobytes can ask for days of drawing, and MuPDF cannot be stopped
in the middle.

**Decision.** Estimate the work first. A page over the limit is not drawn and is uncertain. A
file with such a page gets no fixed copy, because every page of a copy is compared with
the original.

**Consequences.** The estimate can be wrong. An honest but very heavy page can be refused. The
largest of 4,943 pages of public documents stays below half of the limit.

## "Could not check" is an answer of its own

**Decision.** There are three answers: leak, uncertain, clean. A page that is damaged, has no
text, is too much work or is skipped is uncertain. So is text that the page does not show. The command line has its own exit code
for it, 3.

**Options.** Treating uncertain as clean would give false comfort. Treating it as an error
would hide the difference between a broken file and a half checked one.

**Consequences.** Scripts that treat every code except 0 as a failure also stop on 3. That
is intended.

## Hidden text that is readable elsewhere is uncertain

**Context.** The first engine stayed silent when the covered words appeared again later on
the page. Slides made that common. It also hid real leaks.

**Decision.** If the words can be read elsewhere on the page, say so and answer uncertain.
Text painted again at the same place on top of the cover is visible, so it is not
reported. Covered words of one or two letters are not excused, because they turn up
everywhere.

## A see-through dark box is still a cover

**Decision.** A dark box counts from 50 percent opacity. A light one below 90 percent counts
as a highlighter.

**Reason.** Somebody who draws a dark box over words means to hide them. A box that is both
see-through and copyable is worse, not better.

## No confidence score

**Decision.** A finding carries the measurements behind it and no score.

**Reason.** Nothing would back up a number such as 0.94. People would read it as a
probability. The recovered text is the evidence.

## Damaged pages are noticed by MuPDF's error channel

**Context.** MuPDF repairs a broken page silently and returns what it could save. Such a
page can look empty, and was once called clean.

**Decision.** Listen to MuPDF's error messages while reading a page. Any error makes the page
uncertain. The wording of the message does not matter. Warnings are ignored, because
harmless font warnings are common.

**Consequences.** The error channel is shared by the whole process, so reading pages is
protected by a lock. If the channel is missing, the engine refuses to start.

## The fixed copy removes letters, not rectangles

**Context.** The usual way to redact with PyMuPDF removes everything a rectangle touches. That
includes labels typed on the box and letters beside it.

**Decision.** Remove exactly the letters the detector named, with the same content filter
MuPDF uses. Then open the new file and check it again. Offer it only if the checks pass.

**Consequences.** A place that cannot be fixed cleanly is left for the user and named. The
original is never changed. Attached files are not opened.

## Letters that stay keep their number in the font

**Context.** Some programs number the letters of a font in the order in which they first come
up. After a name is gone, this order can still hint at some of its letters.

**Decision.** Take unused letters out of the font, leave the numbers of the others, and say so in
a note when the order still tells something.

**Consequences.** Giving all letters new numbers would end the hint, but we have not done
it. The user is told to export the document again, see
[LIMITS.md](LIMITS.md#what-a-fixed-copy-can-still-tell).

## Removed words are searched for everywhere

**Context.** A name taken off the page can still stand in the title, a bookmark, a link or a
script. The first version searched a list of known places and missed others. Its final check
used the same code, so it missed the same ones.

**Decision.** Search everything, except for a short list with a reason and a test for each entry
(`exempt.py`). A second search with its own code (`leftovers.py`) checks the new file. If the
words are in a place that cannot be read or changed safely, there is no new file.

**Consequences.**
- Ordinary words from the hidden text can disappear from a title too. A title with a gap is
  better than one with the name.
- Some files get no fixed copy, for example when a font does not name its letters.
- Both searches share the exempt list, so a wrong entry there would pass both.
- Words that stand uncovered on another page are named and not removed, because nobody
  covered them there.

## One engine everywhere

**Decision.** The website runs the Python engine in the browser with Pyodide instead of a
second engine in JavaScript.

**Consequences.** The website and the program give the same answers, and a test checks that.
The price is a download of about 25 MB on the first visit.

## Nothing is sent anywhere

**Decision.** No uploads, accounts or usage statistics. The program never opens a connection
to the outside. `trueredact ui` listens on `127.0.0.1` only.

**Reason.** People check documents they must not share. A promise without exceptions is the
only one worth making.

**Consequences.** We do not know how the tool is used, and depend on people reporting
problems. Installing needs the internet, and so does the first visit to the website.

## No text recognition, no AI

**Decision.** TrueRedact does not read words in pictures.

**Reason.** Recognised text is a guess. This tool shows what is really in the file. A page
that is only a picture gets "could not check".
