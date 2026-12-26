# What TrueRedact cannot do

TrueRedact looks for text that is hidden from the eye but still in the file. "No hidden
text found" means that it found none in the parts it checked. It is not a promise about
the whole file, so always read a file yourself before you share it.

## Things it does not look at

- **Names you never covered.** It looks under covers. It does not know what is private.
- **Text inside pictures.** A scan, a photo or a screenshot is a picture. It does not read
  the words in it. A page that is only a picture gets "could not check".
- **Attached files.** A PDF can carry other files. They are never opened. The website
  tells you when there are some.
- **Document properties**, such as the author and the title. A check does not judge them.
- **Text cut off at an edge.** A program can crop a piece of the page so that text outside
  the crop is not shown. The text can still be in the file, and TrueRedact does not
  report it.
- **Older versions inside the file.** Some programs keep earlier versions of a document in
  the same PDF. A check does not look for them. The fixed copy is written new and leaves
  them out.
- **Files with a password.** Save a copy without the password first.

## Where it asks you to look

These get the answer "could not check", because the file does not settle the question:

- **A photo over text.** A plain black or white picture over text is reported as a leak.
  With a photo, TrueRedact cannot tell a cover from an ordinary scan with recognised text
  under it. In our test, all 12 photo-like covers got this answer.
- **Letters that are only half covered.**
- **Covered text that can also be read somewhere else on the same page.**
- **Text on a layer that is switched off.**
- **A page that is damaged, or has too much on it to finish.**

## Where it may report something you do not mind

- **Dark boxes you can see through.** A dark box counts as a cover from 50 percent opacity.
  Somebody drew it to hide the words, and the words can be copied.
- **White text on white, and invisible text on empty paper.** Both count as hidden text.
  Some form templates contain invisible marker words, and they show up too.
- **Labels on finished redactions.** Some programs remove the text and then print a label
  such as a reason code under or inside the box. TrueRedact can report such a label. We
  know of one real public file where this happens, see [ACCURACY.md](ACCURACY.md#real-public-files).

## Languages

- **Hindi and Arabic work less well than Latin letters.** Hidden words are found, but
  signs can be missing or come out in the wrong order. Half covered letters in these
  scripts were sometimes called a leak.
- **Other scripts have few tests.** The final test has 8 files in Greek, 3 in Chinese, 2 in
  Cyrillic and 2 in Japanese.
- **The translations of the website** have not been checked by native speakers.

## The fixed copy

- It removes only the text that was found, and the uncertain places you tick.
- Removed words are also searched for in bookmarks, document properties and similar
  places. **Words with fewer than 3 letters or digits are not**, because they would match
  everywhere. A word that is written differently there can be missed, so look at these
  places yourself.
- Words you can still read elsewhere in the document stay there, also in the bookmarks.
- Attached files are kept as they are and never opened. They may contain the same words.
- **A digital signature no longer matches after a fix**, because the file has changed. The
  program tells you when this happens.
- Some places cannot be fixed without harming the text around them. You are told which
  ones. Fix those in the program that made the PDF.

## What was not tested

- **Redactions made in Adobe Acrobat, Microsoft Word or Apple Preview.** We had no such
  files.
- **Forms, layers and signatures from real life.** They were only tested on files we built.

## Size and time

| Where | Largest file | Most pages |
| :- | -: | -: |
| Website | 50 MB | 500 |
| On your computer | 100 MB, can be raised | 500, can be raised |

Hundreds of pages take time. One 500 page test file full of text took 89 seconds in a
browser and 46 seconds with `trueredact scan`, on a laptop with an Intel Core i7-1165G7
that was also doing other work. A phone or an older computer can need much longer, and
other files can be slower or faster. You can cancel at any time.

## Files from people you do not trust

A PDF can be built to attack the program that reads it. TrueRedact reads files with MuPDF,
a large library written in C. The website runs it inside the browser's own protection. If
you check hostile files with the version on your computer, use a virtual machine or a
container.
