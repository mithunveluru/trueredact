# How TrueRedact is built

One engine, written in Python, gives every answer. Three programs use it.

```mermaid
flowchart TD
    Site["Website<br/>engine runs in the browser"] --> Session
    Window["trueredact ui<br/>window on your computer"] --> Session
    Fix["trueredact fix"] --> Session
    Scan["trueredact scan"] --> Core
    Session["session.py<br/>one open file"] --> Core
    Core["core<br/>load, extract, detect, fix"]
```

The website and the window are the same web app. They differ only in where the engine runs.

## The engine, `src/trueredact/core/`

| File | Job |
| :- | :- |
| `loader.py` | Opens the file. Checks size, file type, password and page count first. |
| `extractor.py` | Turns a page into plain data: letters, shapes, pictures, redaction marks, layers. |
| `geometry.py` | Works out how much of a letter a shape covers. No PDF knowledge. |
| `workload.py` | Works out how much there is to draw on a page before it is drawn. |
| `pixels.py` | Looks at the drawn page where geometry cannot decide. |
| `layers.py` | Decides which layers of a file show, and gives a second view for programs that decide otherwise. |
| `order.py` | Paints comments and form fields in the order that the file gives. |
| `visibility.py` | Checks for every letter whether it really shows on the drawn page. |
| `detector.py` | Decides what is hidden. Never opens a PDF, so rules can be tested with plain data. |
| `fixer.py`, `content.py` | Write the fixed copy and compare it with the original. |
| `words.py` | Finds removed words again, however they are written. |
| `pictures.py` | Takes old versions of a blanked picture out of the file, and checks what is still painted. |
| `fonts.py` | Takes letters that no text uses any more out of the fonts, and tells when their order still says something. |
| `leftovers.py` | Searches the new file for removed words a second time, in its own way. |
| `exempt.py` | The short list of what this search leaves alone, with a reason for each. |
| `attachments.py` | Says whether the file carries other files. Never opens them. |
| `report_json.py`, `report_html.py` | Write the two reports of `scan`. |
| `models.py` | The data types all of them share. |

### How a page is checked

1. **Ask how much there is to draw.** Drawings can paint other drawings again and again, so a
   file of a few kilobytes could take days. MuPDF cannot be stopped in the middle. A page
   over the limit is not started and is uncertain.
2. **Read the order of painting.** A PDF page is painted step by step. `get_bboxlog()` of
   PyMuPDF lists every step. The index in that list is the same number (`seqno`) that
   `get_texttrace()` gives for text and `get_drawings()` gives for shapes. So text, shapes
   and pictures share one order. There is one exception: `get_drawings()` skips empty paths,
   and `get_bboxlog()` counts them, so the numbers of the shapes are corrected first. Tests
   pin this, and pictures are matched to the list on every page.
3. **Skip what cannot hide anything.** If nothing on the page could hide text, its letters
   are not read one by one.
4. **Compare each letter with what is painted after it.** A letter counts as covered when at
   least 65 percent of its ink is hidden, and as readable below 40 percent. Anything
   between is uncertain. Several covers count together.
5. **Look at the drawn page** for pictures, unusual blending, and text in the colour of
   its background.
6. **Ask whether every letter shows.** The page is drawn with and without its text. If a
   letter makes no difference, nobody can see it, whatever hides it. This finds covers that
   no rule describes, such as many thin lines or a cover made of small pictures. A letter
   that is cut away or lies outside the page is uncertain.
7. **Look at layers in two ways.** First the plain on and off settings and the formulas decide,
   as in Poppler and Ghostscript. Then the notes about use and the rules for them decide, which
   only some programs follow. If only one view shows a cover and a rule or a formula is
   the reason, the answer is uncertain. A note alone is not followed.
8. **Check for the same words elsewhere on the page.** Then the answer is uncertain.
9. **Stop at a work limit.** A page gets 2.5 million comparison steps. After that the answer
   is uncertain, never clean.

The time grows with what is on the page. A test makes sure that twice the content takes
at most about three times as long.

If a page cannot be read, that page is uncertain and the others are still checked.
MuPDF repairs broken pages silently, so TrueRedact listens to its error messages to notice.

### How the fixed copy is made

1. The detector names the exact painted letters. Only these are removed, with the content
   filter that MuPDF's own redaction uses. The box stays. Shapes of letters that lie wholly
   under the cover go too, and so does that place in a scan below it, also when the cover is a
   pattern, thin lines or a scribble.
2. The rest of the file is searched for the same words: every text, name, comment and
   stream, except for the list in `exempt.py` and data that is never opened, such as pictures
   and fonts. Words that a reader can still see on a page may stay, and are named.
   Old versions of a picture that was blanked under a box are taken out as well, unless
   another page shows them. Where a picture covers a scan, both lose that place.
3. Letters that no text uses any more are taken out of the fonts: from the table that names
   them, the widths, and the outlines of TrueType and CFF fonts. Text that stays keeps its
   codes, so the order of the letters can still tell something, and then there is a note.
   The file is written completely new, without older versions.
4. The new file is opened and checked: a new scan, a search for the removed words, and a
   comparison of letters and pixels with the original. A page that fails goes back to how
   it was and is listed for a fix by hand. If the words cannot be searched for or removed
   safely, there is no new file.

**Why the last search is separate.** `leftovers.py` does not use the code that removed the
words. An earlier check did, and so it was blind in the same places: words stayed in the
file and the check passed. Now a gap in one should show in the other. Two things are still
shared, the list in `exempt.py` and the rule for what counts as a removed word. A mistake
there would pass both.

## The website, `web/`

React and TypeScript, built with Vite, served as plain files by GitHub Pages.

- The Python engine runs in a web worker through [Pyodide](https://pyodide.org/), with the
  browser build of PyMuPDF. `web/scripts/fetch-engine.mjs` gets these files at build time and
  checks them against pinned hashes.
- `web/src/engine/` has one interface with two versions: `workerEngine.ts` for the website and
  `loopbackEngine.ts` for the window.
- A content policy in the page allows connections only to its own site. GitHub Pages cannot
  set headers, so the policy is a meta tag. A meta tag cannot stop other sites from
  showing the page in a frame.
- A service worker stores the app and the engine, so a second visit works offline.
- A test compares the answers of the browser and the native engine for every test file.

## The window, `src/trueredact/web.py`

A small server from the Python standard library.

- It listens on `127.0.0.1` only and refuses requests that use another host name or come
  from another site.
- Every tab has its own secret token.
- Each file gets its own engine process, so cancel is immediate and a crash does not take
  the window down. Files are kept in memory and not written to disk.

## Tests and releases

- `tests/` covers the engine, the commands and the window. `web/tests/` runs the app in
  Chromium, Firefox and WebKit. `survey/` measures accuracy, see [ACCURACY.md](ACCURACY.md).
- [`ci.yml`](../.github/workflows/ci.yml) runs all tests, tries the installer on Linux and
  macOS and the documented commands on Windows, and publishes the website only from files
  that passed.
