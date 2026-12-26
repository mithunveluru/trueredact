# Changelog

## 0.1.0

The first release.

**If you used a copy from before 26 December 2026:** it missed boxes over part of a line and
some other covers. If it told you that nothing was found, check that file again.

### New

- A website that checks a PDF inside the browser, without uploading it. It works offline
  after the first visit and comes in 8 languages.
- **Download fixed copy**, and `trueredact fix` on the command line. Both write a new file
  without the hidden words and check it again before offering it.
- `trueredact ui` opens the same app on your own computer.
- `install.sh` for Linux and macOS, and a package that also installs on Windows.
- A test with 428 generated files and locked answers. See [docs/ACCURACY.md](docs/ACCURACY.md).

### Better

- Finds boxes over part of a line, several boxes over one name, rounded and tilted boxes,
  thick lines, pen strokes, black highlights, and text in the colour of its background.
- Reports exactly the covered letters, not the whole line.
- A plain picture painted over text is now a leak. A photo is still "could not check".
- Hidden words that are also readable elsewhere on the page are now "could not check". They
  used to be left out without a word.
- Pages with very many shapes are checked much faster. A page with too much on it stops at a
  limit and says so.
- Pages that could not be checked are listed next to the leaks.

### Changed

- `trueredact scan` refuses to write a report over the PDF it reads.
- `trueredact ui` no longer offers the HTML report. `trueredact scan --html` still writes it.

### Known limits

See [docs/LIMITS.md](docs/LIMITS.md).
