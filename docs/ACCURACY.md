# How accurate is TrueRedact?

Short answer: in our last locked test, **7 of 322 files with hidden text were called clean**.
All 7 were of one kind: a filled comment drawn over a form field. This has been repaired since,
but the number stays, because only a first run on new files counts. All files in the test were
made by us, so these numbers are not a rate you can expect for your own files. No test can
show that TrueRedact never misses anything.

## The locked test

We made 530 PDF files with 14 programs and libraries, such as LibreOffice, Chrome, pdfTeX and
ReportLab. The right answer to each file was known from how it was made, and was checked
with two other PDF programs. The answers were then sealed, and only after that did the
engine run on them, once, on 26 December 2026. The developer of the engine had not seen the
files.

| Files with hidden text | 322 |
| :- | -: |
| **Called clean** | **7** |
| Only "could not check" | 9 |
| Hidden text returned exactly | 283 |
| Nearly the right text, such as a few letters that differ | 7 |
| Found, but the letters are already damaged inside the file | 10 |
| Found, but the wrong text returned | 6 |

| Files with nothing hidden | 158 |
| :- | -: |
| No hidden text found | 149 |
| Only "could not check" | 9 |
| False alarms | 0 |

| Files where the right answer is "could not check" | 50 |
| :- | -: |
| Could not check | 47 |
| Called a leak | 3 |
| Called clean | 0 |

These are the numbers of that one run. They stay as they are, also when a mistake that it
showed is repaired later. After a repair the same files can only show that nothing got worse.
They are no new measurement.

### What went wrong

- **Called clean:** a filled comment over a form field, 7 of 7 such files. The text of the
  field was still in the file. The program did not follow the order in which a file paints
  comments and fields. This was missed in that run and is repaired now.
- **Only "could not check":** 8 files with a line cropped off the page, which is the answer we
  chose for such text, and 1 file with a logo over a name.
- **Wrong text:** in 4 files a date or an amount was covered and a new one typed on top. The
  answer left out the month or the currency, which was the same in both. In 2 files with a
  picture over a name, only part of the name came back.
- **Hindi:** of 9 files with hidden text, 4 came back exactly.
- **Asked for a look without need:** 4 files where a name had been typed over with signs, 2
  watermarks, a dark page, a set of slides and a newsletter.
- **Half covered letters:** 3 of 20 files were called a leak.

## Fixed copies of the same files

We also made a fixed copy of each of the 322 files with hidden text, once, on the same day.
The engine was not the same as in the run above. It already had earlier repairs, including the
first of three changes for comments over form fields. The copies were checked with other
programs than the one that made them.

| Files with hidden text | 322 |
| :- | -: |
| Got a copy that TrueRedact called finished | 305 |
| Had a place that needs work by hand | 8 |
| Got no copy | 9 |

In this run nobody ticked the places that could not be decided. That is why 9 files got no
copy: 8 with a line cropped off the page, and 1 with a picture over a name.

| Copies called finished | 305 |
| :- | -: |
| No problem found | 290 |
| **Flagged for hidden text that was left** | **12** |
| Flagged because the page looked different, by about 100 pixels | 3 |

**What we found when we looked at these 15 files.** This is our own later judgement, and it does
not change the numbers above.

- **6 were real faults.** In 5 files with a picture over a name, and in 1 scan with
  recognised text, a part of the name was left. We have repaired this since.
- **9 were not faults of the copy, as far as we can tell.** For example, the check read a new text
  that is meant to be visible, or drew letters in a slightly different place. We looked at one
  of these files less closely than at the others.

## What these tests cannot show

- **How often it is wrong on real files.** We invented all of these. None was redacted by a
  real person at work.
- **Long documents.** The pages are short, and at most one page in a file hides something.
- **Rare kinds of file.** Most kinds have only 6 to 20 files, and each language other than
  English has 13 to 16.
- **Adobe Acrobat, Microsoft Word and Apple Preview.** We had no files redacted with them.
- **What nobody thought of.** Whoever made the files had read our public documents and knew
  weak spots that we had written down. Your file can be of a kind that is not in the test.

## The tests before this one

This was our third test on files the engine had not seen. The first two do not count any
more, and the reasons say something about such numbers.

1. **474 files.** After the first run, 5 expected answers turned out to be wrong, and we
   changed them. A score that was corrected after looking at the result is weak evidence.
2. **428 files with locked answers.** None of the 241 files with hidden text was called clean.
   That looked very good. Then a reviewer read the code and built 65 files with hidden text at
   its weak spots. **22 of them were called clean**, and 4 more were only "could not check". So
   the good score was true for the kinds of file in that test and said little about others.

We repaired the engine. It now also checks whether each letter really shows on the page. After
that change the second test no longer said how the engine does on new files, so a third one
was made. It found the 7 misses above.

## Real public files

We also ran TrueRedact on official public documents. Nobody knows the right answer for all
of them, so there is no score.

One known file with false alarms is a [448 page release of the US Department of
Justice](https://www.justice.gov/archives/sco/file/1373816/dl). TrueRedact reports a leak on 5
pages. On 4 of them it only found the label that belongs to the black box. On the fifth it
found one stray letter.

## Check it yourself

You cannot repeat the locked test, because its files are not public. The seal of the files and
answers is in [`survey/sets.py`](../survey/sets.py), the log of the run is in
[`survey/runs.txt`](../survey/runs.txt), and the code that made the files is in
[`survey/`](../survey).

You can run two other sets, in a copy of this repository that was set up as described
[for developers](../README.md#for-developers). This builds the files on your own computer first:

```bash
.venv/bin/python -m survey
```

It is made for Linux and needs Node, an internet connection, and the programs that make
the files, such as LibreOffice, Chrome and TeX. Your files will not be exactly the same as
ours, because programs and fonts differ. These sets were used while the engine was being
built, so their numbers look better than the ones above.

The public documents are listed in [`survey/public.json`](../survey/public.json) and are not
copied into this repository.
