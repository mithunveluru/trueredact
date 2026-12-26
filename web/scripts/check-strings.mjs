// Every language has every string, with the right gaps and plural forms, and nothing extra.
import { readdirSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const src = join(dirname(fileURLToPath(import.meta.url)), '../src')
const locales = join(src, 'i18n/locales')
const read = (path) => readFileSync(path, 'utf8')
const problems = []

const code = readdirSync(src, { recursive: true })
  .filter((name) => /\.tsx?$/.test(name))
  .map((name) => read(join(src, name)))
  .join('\n')

// `finding.${code}` stands for one string for each member of the type behind it.
const union = (name) => {
  const body = code.match(new RegExp(`export type ${name} =([^\\n]*(?:\\n {2}\\|[^\\n]*)*)`))[1]
  return [...body.matchAll(/'(\w+)'/g)].map((match) => match[1])
}
const BUILT = {
  'finding.${}': union('FindingCode'),
  'why.${}': union('FindingCode'),
  'no_fix.${}': union('ReasonCode'),
  'fixed.note.${}': union('NoteCode'),
  'not_checked.${}': union('NotCheckedCode'),
  'result.${}_lead': union('Verdict'),
  'problem.${}.title': union('ProblemCode'),
  'problem.${}.body': union('ProblemCode'),
}
const used = new Set([...code.matchAll(/'([a-z_]+(?:\.[a-z_]+)+)'/g)].map((match) => match[1]))
for (const [, template] of code.matchAll(/`([a-z_]+\.[^`\s]*\$\{[^`]*)`/g)) {
  const pattern = template.replace(/\$\{[^}]*\}/g, '${}')
  if (!BUILT[pattern]) problems.push(`unknown built string ${template}`)
  for (const member of BUILT[pattern] ?? []) used.add(pattern.replace('${}', member))
}

const gaps = (text) => [...new Set(text.match(/\{\w+\}/g) ?? [])].sort().join(' ')
const english = JSON.parse(read(join(locales, 'en.json')))
for (const key of Object.keys(english)) if (!used.has(key)) problems.push(`unused: ${key}`)

const files = readdirSync(locales)
for (const file of files) {
  const language = file.replace('.json', '')
  const messages = JSON.parse(read(join(locales, file)))
  const forms = new Intl.PluralRules(language).resolvedOptions().pluralCategories
  const report = (key, text) => problems.push(`${language} ${key}: ${text}`)
  for (const key of Object.keys(messages)) if (!(key in english)) report(key, 'not in English')
  for (const [key, source] of Object.entries(english)) {
    const message = messages[key]
    if (!message) report(key, 'missing')
    else if (typeof message !== typeof source) report(key, 'plural in one language only')
    else if (typeof message === 'string') {
      if (gaps(message) !== gaps(source)) report(key, `gaps ${gaps(message)}, not ${gaps(source)}`)
    } else {
      if (Object.keys(message).sort().join() !== [...forms].sort().join())
        report(key, `needs exactly ${forms.join(', ')}`)
      if (!message.other?.includes('{n}')) report(key, 'the general form has no number')
    }
  }
}

if (problems.length) {
  console.error(problems.join('\n'))
  process.exit(1)
}
console.log(
  `${files.length} languages, ${Object.keys(english).length} strings each, none missing or unused`,
)
