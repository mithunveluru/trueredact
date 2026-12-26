# Security

## Report a problem

Report security problems privately through [GitHub's private
reporting](https://github.com/mithunveluru/trueredact/security/advisories/new). You need a
GitHub account. Please do not open a public issue for a security problem.

**Never attach a real private document, also not in a private report.** Make a small PDF with
invented names that shows the same problem. If you cannot, describe the file: which
program made it, how the box was drawn, and what TrueRedact said.

There is no promised answer time.

Only the current website and the newest release get fixes.

## What counts

- A PDF whose content or file name can run code in the website, the window or the HTML
  report.
- Any way in which the website or the program sends out a document or something about it.
- Access to the window (`trueredact ui`) from another website or another computer.
- A fixed copy that is offered as finished while the removed words are still in it.
- A small PDF that makes a check hang without a way to cancel, or fills the memory.
- A file that is changed or overwritten although the user did not ask for it.

Hidden text that is missed is an ordinary mistake. Please report it as an
[issue](https://github.com/mithunveluru/trueredact/issues), again with invented names. Look
at the [known limits](docs/LIMITS.md) first.

Problems in MuPDF or PyMuPDF itself belong to [their makers](https://mupdf.com/). Tell us
too, so that we can update.

## What protects you

- **Website:** the check runs in the browser. The page may only connect to its own site.
- **Window:** it listens on `127.0.0.1` only, checks where requests come from, and needs a
  secret token. Files stay in memory and are not written to disk.
- **Command line:** it opens no network connection.
- **Reports:** text from the PDF is escaped, and the HTML report contains no scripts.
- **Dependencies:** the PDF library is pinned to one version and checked for known
  vulnerabilities on every change.

## Files from people you do not trust

The PDF is read by MuPDF, a large library written in C, and a PDF can be built to attack it.
On the website this happens inside the browser's own protection. If you check hostile files
with the version on your computer, do it in a virtual machine or a container.
