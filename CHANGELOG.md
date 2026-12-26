# Changelog

## 0.1.0

The first release.

**If you used a copy from before 26 December 2026:** it missed boxes over part of a line and
some other covers. If it told you that nothing was found, check that file again.

### New

- A website that checks a PDF inside the browser, without uploading it. It works offline
  after the first visit and comes in 8 languages.
- **Download fixed copy**, and `trueredact fix` on the command line. Both write a new file
  without the hidden words and check it again before offering it. The words are also removed
  from the title, bookmarks, links and other places. If that cannot be checked, there is no
  copy. Old versions of a covered scan are taken out too.
- A fixed copy takes the name out of a scan also when the cover is a pattern, a gradient, thin
  lines or a scribble.
- A fixed copy also takes out letters drawn as shapes under a cover, and letters that no text
  uses any more from most fonts. `trueredact fix` prints a note if a font can still hint at some
  letters.
- A fix names removed words and pictures that can still be seen on another page.
  `trueredact fix` then ends with exit code 3.
- `trueredact ui` opens the same app on your own computer.
- `install.sh` for Linux and macOS, and a package that also installs on Windows.
- A test with 530 files made by us and locked answers. 7 of 322 files with hidden text were
  called clean, all with a filled comment over a form field. This kind is found now. See
  [docs/ACCURACY.md](docs/ACCURACY.md).

### Better

- Finds boxes over part of a line, several boxes over one name, rounded and tilted boxes,
  thick lines, pen strokes, black highlights, and text in the colour of its background.
- Reports exactly the covered letters, not the whole line.
- A plain picture painted over text is now a leak. A picture with many details is often still
  "could not check".
- Hidden words that are also readable elsewhere on the page are now "could not check". They
  used to be left out without a word.
- Pages with very many shapes are checked much faster. A page with too much on it stops at a
  limit and says so.
- Finds text under covers that no rule describes, such as many thin lines, patterns or a cover
  made of small pictures, by checking whether each letter really shows on the page.
- Comments and form fields are painted in the order that the file gives.
- Covers on layers are judged by the settings that most programs follow. Where programs
  disagree because of a rule, the answer is "could not check".
- Pages with their own scale are read rightly. Before, visible lines could be taken for text
  that does not show.
- Finds names under thin lines, bars or dots in a scan with recognised text.
- An old value under a similar new one comes back whole.
- Text that the page does not show is now "could not check": cut away, outside the visible
  page, or in a hidden comment or field.
- Pages that could not be checked are listed next to the leaks.
- Small files that would keep the program busy for hours are refused. Some long damaged files
  are read much faster.
- Attached files are noticed behind a paperclip on a page too.

### Changed

- `trueredact scan` never writes a report over the PDF it reads. It replaces an older report
  only with `--force`.
- `trueredact scan` says at the end what it did not look at.
- `install.sh` checks what it installs against known hashes, and a failed upgrade keeps the
  version you had.
- `trueredact ui` no longer offers the HTML report. `trueredact scan --html` still writes it.

### Known limits

See [docs/LIMITS.md](docs/LIMITS.md).
