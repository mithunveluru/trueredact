// Writes public/example.pdf: an invented letter with three bars that hide nothing.
import { writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const SIZE = 11
const LEADING = 18
const LEFT = 64
const TOP = 700
// Every letter of this font is 0.6 wide, so the place of each word is known.
const LETTER = SIZE * 0.6

// [[words]] get a black bar on top and stay in the file. {{words}} are really removed.
const LETTER_TEXT = `Alder Bridge Housing Trust
14 Quayside, Alder Bridge

Settlement of complaint 2291

The Trust has paid [[Maria Keller]] the full amount agreed
on 3 March. The payment went to the account ending in
{{0000}} and no further sum is owed.

The complaint was about a leak at 9 Mill Lane that was
reported in October and repaired in January. The manager
at the time was [[Tom Okafor]], who has since left.

Both sides agreed to keep the amount of [[18,400 euros]]
private. This letter may be shared with the residents'
panel once names and amounts are blacked out.

Signed for the Trust,
Housing Complaints Team`

const escape = (text) => text.replace(/[\\()]/g, '\\$&')
const letters = []
const bars = []
LETTER_TEXT.split('\n').forEach((line, row) => {
  const y = TOP - row * LEADING
  let column = 0
  let plain = ''
  for (const part of line.split(/(\[\[.*?\]\]|\{\{.*?\}\})/)) {
    const covered = /^[[{]{2}/.test(part)
    const words = covered ? part.slice(2, -2) : part
    if (covered) {
      const x = LEFT + column * LETTER - 2
      bars.push(`${x.toFixed(1)} ${y - 4} ${(words.length * LETTER + 4).toFixed(1)} 15 re f`)
    }
    plain += part.startsWith('{{') ? ' '.repeat(words.length) : words
    column += words.length
  }
  if (plain) letters.push(`1 0 0 1 ${LEFT} ${y} Tm (${escape(plain)}) Tj`)
})

const content = `BT /F1 ${SIZE} Tf\n${letters.join('\n')}\nET\n0 g\n${bars.join('\n')}\n`
const objects = [
  '<< /Type /Catalog /Pages 2 0 R >>',
  '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
  '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 520 760] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
  `<< /Length ${content.length} >>\nstream\n${content}endstream`,
  '<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>',
]
let pdf = '%PDF-1.7\n'
const offsets = objects.map((body, i) => {
  const at = pdf.length
  pdf += `${i + 1} 0 obj\n${body}\nendobj\n`
  return `${String(at).padStart(10, '0')} 00000 n \n`
})
const start = pdf.length
pdf += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${offsets.join('')}`
pdf += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${start}\n%%EOF\n`

const web = join(dirname(fileURLToPath(import.meta.url)), '..')
await writeFile(join(web, 'public/example.pdf'), pdf, 'latin1')
