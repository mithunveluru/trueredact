export const REPOSITORY = 'https://github.com/mithunveluru/trueredact'

export const fixedName = (name: string) => `${name.replace(/\.pdf$/i, '')}-fixed.pdf`

export function saveFile(file: Blob, name: string) {
  const url = URL.createObjectURL(file)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  // The browser reads the address after the click returns.
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}
