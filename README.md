# TrueRedact

**See what your black boxes are hiding.**

Drawing a black box over a name in a PDF often hides it only from the eye. The name
is still in the file, and anyone can copy it out. TrueRedact shows you the words that
can still be read, and makes a copy with those words taken out.

**Use it here: <https://mithunveluru.github.io/trueredact/>**

![A letter with black boxes is checked. The names and the amount under the boxes appear, and a fixed copy is made.](docs/media/demo.gif)

It is free and needs no account. Your PDF is checked inside your browser and is not
uploaded.

## Two steps

1. Open the website and choose your PDF. You see each word that can still be read
   under a box, and where it is.
2. Press **Download fixed copy**. You get a new file with those words removed and the
   boxes still in place. Your original is not changed.

Then open the new file and read it yourself before you send it. TrueRedact cannot know
which names you forgot to cover.

## What the answer means

| Answer | Meaning |
| :- | :- |
| **Hidden words can still be read** | There is text under a box, or hidden in another way, such as white on white. You are shown the text. |
| **The covered words can also be read openly on the same page** | A fixed copy takes out the covered words. The open ones stay. |
| **We could not check everything** | Something could not be decided. Look at the marked places yourself. |
| **This file holds text that the page does not show** | Text is cut away, outside the page, or in a hidden comment. This is often harmless. Look at it yourself. |
| **No hidden text found** | Nothing was found in the parts that were checked. It is not a promise about the whole file. |

> **Did you use TrueRedact before 26 December 2026?** That version missed boxes over
> part of a line. If it told you that nothing was found, check that file again.

> **Known problems, 26 December 2026.** Do not rely on TrueRedact for a private file yet. Our
> last review found serious faults: fixed copies that were called finished while the name was
> still in the file, and hidden text that was called clean. We have repaired the faults we
> found, but no new review has confirmed it yet. So do not rely on "No hidden text found"
> either. This note goes when a new review finds nothing serious.

## What it cannot do

- **Names you never covered.** It looks under covers. It does not search for personal data.
- **Words inside pictures.** A scan or a photo of a page is a picture. TrueRedact does not read pictures.
- **Letters drawn as shapes.** If a program turned the letters into lines, there is no text to find.
- **Hide every trace.** The gap in a fixed copy is as wide as the removed name, and a font can still hint at some of its letters. [More about this](docs/LIMITS.md#what-a-fixed-copy-can-still-tell).
- **Attached files.** Files attached inside the PDF are never opened.
- **A photo over text.** It often cannot tell whether the photo hides something. Then it asks you to look.
- **Redactions made in Acrobat, Word or Preview.** We had no such files to test with.

It can also be wrong. Please read the [full list of limits](docs/LIMITS.md).

## How well does it work?

**In our last test, 7 of 322 files with hidden text were called clean.** All 7 had a filled
comment drawn over a form field. We have repaired this since, but the number stays, because
only a first run on new files counts.

We made 530 test PDFs with known answers. The developer of the detection engine had not seen
them, and the answers were locked before the engine ran on them, once.

| Test files | Number | Result |
| :- | -: | :- |
| With hidden text | 322 | 7 were called clean, 9 were only marked "could not check". In 283 the hidden text came back exactly. |
| With nothing hidden | 158 | 0 false alarms, 9 marked "could not check" without need |
| Where nobody could say for certain | 50 | 3 were wrongly called a leak |

We also made fixed copies of the 322 files with hidden text, once, with an engine that already
had some repairs. 305 copies were called finished. A check with other programs flagged 15 of
them: 12 for hidden text that was left and 3 because the page looked different.

We invented all of these files. They are short, and many kinds appear only 6 to 20 times. So
the numbers do not tell you how often it is wrong on real files. On real public documents we
know of one file with false alarms. The details and the failures are in
[docs/ACCURACY.md](docs/ACCURACY.md).

## Privacy

- On the website, the check runs in your browser. The page is only allowed to connect
  to its own site, and no request carries anything about your file.
- There are no accounts, no ads and no visitor tracking in the page.
- After the first visit the checker is stored on your device, about 25 MB. You can turn
  off your internet connection and check a file to see that it still works.
- The website is hosted by GitHub, which can see that somebody opened the page, as any
  web host can.
- The version for your own computer never sends anything out.

The website takes files up to 50 MB and 500 pages. A file with hundreds of pages can take
minutes. It is tested with the browser engines behind Chrome, Edge, Firefox and Safari.

## Use it on your own computer

You need [Python 3.11 or newer](https://www.python.org/downloads/).

### Linux and macOS

Download this repository, open a terminal in its folder, and run:

```bash
./install.sh
```

This needs an internet connection once. It installs for your user only and does not need
an administrator password. On Linux it also adds TrueRedact to your applications menu.

```bash
trueredact ui                  # open the same window as the website, on this computer
trueredact scan letter.pdf     # check a file
trueredact fix letter.pdf      # write letter-fixed.pdf next to it
```

The window needs files that come with a release. If the installer cannot download them,
it tries to build them with Node 22.12 or newer. If that is not possible either, it says
so, and `scan` and `fix` still work.

To remove it again: `./install.sh --uninstall`

### Windows

From the release of version 0.1.0 on, this installs everything, including the window:

```powershell
py -P -m pip install https://github.com/mithunveluru/trueredact/releases/download/v0.1.0/trueredact-0.1.0-py3-none-any.whl
py -P -m trueredact.cli ui
```

`scan` and `fix` work the same way:

```powershell
py -P -m trueredact.cli scan letter.pdf
py -P -m trueredact.cli fix letter.pdf
```

You can also run `py -P -m pip install .` in a downloaded copy of this repository. That gives
you `scan` and `fix`, but not the window.

Please do not install a package called `trueredact` from PyPI. This project has not
published one there.

### What a check looks like

```text
$ trueredact scan letter.pdf
scanned letter.pdf (1 page(s))

LEAK  page 1: 14 characters under a solid box are still in the file, and anyone can copy them
        hidden text: 'SECRET-DATA-42'

FAKE REDACTION FOUND: 1 on page(s) 1. The text above is still in the file.
0 page(s) clean
Still check yourself: names that were never covered.
```

All options, the exit codes and the report formats are in
[docs/COMMAND-LINE.md](docs/COMMAND-LINE.md).

## Help and problems

- **Found a mistake?** Open an [issue](https://github.com/mithunveluru/trueredact/issues).
  Never attach a real private document. Make a small PDF with invented names that shows
  the same problem.
- **Found a security problem?** See [SECURITY.md](SECURITY.md).

The website and the window come in 8 languages. The translations have not been checked by
native speakers, so corrections are welcome.

## For developers

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/ruff check .
```

`./demo.sh` shows the problem and the fix on small example files. It needs the
`trueredact` command.

How it is built: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Why it is built that way:
[docs/DECISIONS.md](docs/DECISIONS.md). What changed: [CHANGELOG.md](CHANGELOG.md).

## Licence

The code in this repository is under the [MIT licence](LICENSE). It depends on PyMuPDF and
MuPDF, which are under the GNU AGPL 3.0 or a commercial licence from Artifex. If you
pass TrueRedact on, or offer it to others over a network, their terms apply to that part.
All parts and their licences are listed in [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES).
