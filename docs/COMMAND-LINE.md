# The command line

`trueredact` has three commands. On Windows, write `py -m trueredact.cli` instead of
`trueredact`.

```bash
trueredact scan file.pdf       # say what is hidden
trueredact fix file.pdf        # write a copy without the hidden text
trueredact ui                  # open the window in your browser
```

## scan

| Option | What it does |
| :- | :- |
| `--json PATH` | also write a report for other programs |
| `--html PATH` | also write a report for people, one file that opens in any browser |
| `--max-pages N` | refuse longer files, 500 unless you change it |
| `--max-file-size-mb N` | refuse larger files, 100 unless you change it |
| `-v` | list clean pages too, and show details when something breaks |

Both reports contain the hidden text. Treat them like the document itself.

The input file is never overwritten, also not when you name it as the report.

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
  passed  The removed words are no longer in the file
  passed  All other text is still there

Still check yourself: names that were never covered.
wrote letter-fixed.pdf
The original file was not changed.
```

- **A place that could not be decided** is left alone and gets a name, such as `p2-1`. To
  remove it too, run `trueredact fix file.pdf --include p2-1`. You can use `--include` more
  than once.
- **A place that cannot be fixed without harm** stays in the file. The copy is then called
  `file-partly-fixed.pdf`, and the output names the places that are left.
- **If a check of the new copy fails**, no copy is written.

`--max-pages`, `--max-file-size-mb` and `-v` work as in `scan`.

## ui

`ui` opens the window in your browser. It is served by your own computer and cannot be
reached from the network. **Quit TrueRedact** in the window or Ctrl+C in the terminal stops
it. With `--no-browser` it prints the address instead. `--port N` picks a port. The two
size options work here as well.

## Exit codes

| Code | `scan` | `fix` |
| -: | :- | :- |
| 0 | nothing found, and every page could be checked | nothing is left of what was found |
| 1 | hidden text found | hidden text is still there |
| 2 | could not run, or a report could not be written | could not run, or the copy could not be written |
| 3 | no leak found, but something could not be decided | only undecided places are left |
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
      "reason": "14 character(s) painted before an opaque shape ...",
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
