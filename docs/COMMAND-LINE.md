# The command line

`trueredact` has three commands.

```bash
trueredact scan file.pdf       # say what is hidden
trueredact fix file.pdf        # write a copy without the hidden text
trueredact ui                  # open the window in your browser
```

On Windows, write `py -P -m trueredact.cli` instead of `trueredact`. The `-P` matters:
without it Python also runs files such as `json.py` from the folder you are in, and that
can be a folder full of downloads. The same goes for `py -P -m pip`.

## scan

At the end, `scan` says what it did not look at, such as text inside pictures.

| Option | What it does |
| :- | :- |
| `--json PATH` | also write a report for other programs |
| `--html PATH` | also write a report for people, one file that opens in any browser |
| `--force` | let a report replace one that is already there |
| `--max-pages N` | refuse longer files, 500 unless you change it |
| `--max-file-size-mb N` | refuse larger files, 100 unless you change it |
| `-v` | list clean pages too, and show details when something breaks |

Both reports contain the hidden text. Treat them like the document itself. On Linux and
macOS a report is never open to more users than the PDF is.

A report never replaces a file that is already there, unless you add `--force`. If the name
is a link, `--force` replaces the link and leaves the file behind it alone. The input file
is never overwritten, also not with `--force`.

## fix

`fix` writes `file-fixed.pdf` next to the original. The original is not changed. If that
name is taken, `fix` stops, so you cannot send an old copy by mistake.

```text
$ trueredact fix letter.pdf
fixing letter.pdf (1 page(s))

removed from 1 place(s):
  page 1: 'SECRET-DATA-42'

checked the new copy:
  passed  A new check finds no hidden text in the fixed places
  passed  We searched the file for the removed words and found none left
  passed  All other text on the pages is still there

Still check yourself: names that were never covered.
wrote letter-fixed.pdf
The original file was not changed.
```

- **A place that could not be decided** is left alone and gets a name, such as `p2-1`. To
  remove it too, run `trueredact fix file.pdf --include p2-1`. You can use `--include` more
  than once.
- **A place that cannot be fixed without harm** stays in the file. The copy is then called
  `file-partly-fixed.pdf`, and the output names the places that are left.
- **If a check of the new copy fails, or cannot be made**, no copy is written. The last line
  says why, for example that a font does not name its letters or that a page is too heavy.
- **The same words can stand uncovered on another page.** They are not removed there.
  `fix` names the words and the pages, and ends with exit code 3:

  ```text
  THESE WORDS CAN STILL BE READ, nobody covered them there:
    page 2: 'Ada Example'
  They were not removed there.
  ```

  Ordinary words, such as "the", are not named and do not change the exit code. The line of
  the check then says "found them only where they are uncovered". If undecided places or a
  picture are left, it says "found them only in the places named below".
- **The same picture can be shown on another page**, with the hidden part uncovered. It is not
  changed there. `fix` prints `THE SAME PICTURE IS SHOWN AGAIN` with the pages, and ends with
  exit code 3.

- **A note about letters** can come before the last lines:

  ```text
  note: A font in the file numbers the letters in the order in which they first came up. It can still hint at some letters of the removed text.
  ```

  It does not change the exit code. [LIMITS.md](LIMITS.md#what-a-fixed-copy-can-still-tell)
  says what it means and what helps. Other notes tell you that a signature no longer matches,
  or that removal marks without text are still there.

`--max-pages`, `--max-file-size-mb` and `-v` work as in `scan`.

Control characters and characters that turn the direction of text are shown as codes, such
as `\u202e`, in file names and in text from the PDF.

## ui

`ui` opens the window in your browser. It is served by your own computer and cannot be
reached from the network. **Quit TrueRedact** in the window or Ctrl+C in the terminal stops
it. With `--no-browser` it prints the address instead. `--port N` picks a port. The two
size options work here as well.

## Check the package you install

Each release lists the SHA-256 of its package. `install.sh` knows it and stops when the
file it gets is another one. With `pip` you can ask for the same check, by adding the hash
to the end of the address:

```powershell
py -P -m pip install "https://github.com/mithunveluru/trueredact/releases/download/v0.1.0/trueredact-0.1.0-py3-none-any.whl#sha256=THE_HASH_FROM_THE_RELEASE"
```

## Exit codes

| Code | `scan` | `fix` |
| -: | :- | :- |
| 0 | nothing found, and every page could be checked | nothing is left of what was found, except ordinary words that stand uncovered elsewhere. Notes do not count |
| 1 | hidden text found | hidden text is still there |
| 2 | could not run, a report name is taken, or a report could not be written | could not run, or the copy could not be written |
| 3 | no leak found, but something could not be decided | undecided places are left, or removed words or a covered picture can still be seen on another page |
| 130 | stopped with Ctrl+C | stopped with Ctrl+C |

Code 1 wins over 2 when a leak was found and only a report could not be written. Code 0
does not mean that the file has nothing private in it, see [LIMITS.md](LIMITS.md).

## The JSON report

```json
{
  "file_path": "letter.pdf",
  "page_count": 1,
  "generated_at": "2026-12-26T00:00:00Z",
  "has_leak": true,
  "summary": { "clean": 0, "fake_redaction": 1, "uncertain": 0 },
  "findings": [
    {
      "page_number": 1,
      "verdict": "fake_redaction",
      "reason": "14 characters under a solid box are still in the file ...",
      "recovered_text": "SECRET-DATA-42",
      "shape": {
        "bbox": [45.0, 45.0, 250.0, 68.0],
        "fill_color": [0.0, 0.0, 0.0],
        "alpha": 1.0,
        "paint_order": 1
      },
      "covered_spans": [
        {
          "text": "SECRET-DATA-42",
          "bbox": [50.0, 51.1, 152.0, 60.3],
          "coverage": 1.0,
          "paint_order": 0,
          "render_mode": 0
        }
      ]
    }
  ]
}
```

- `verdict` is `clean`, `fake_redaction` or `uncertain`. Every page has at least one finding.
- `shape`, `recovered_text`, `fill_color` and `alpha` can be `null`, and `covered_spans` can
  be empty.
- `coverage` is the smallest covered share among the letters, from 0 to 1.
- `bbox` is in points, measured from the top left corner of the cropped page before it is
  turned. To draw a box on a turned page, apply the page rotation first.
- There is no confidence score. [DECISIONS.md](DECISIONS.md#no-confidence-score) says why.
