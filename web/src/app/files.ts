export const REPOSITORY = 'https://github.com/mithunveluru/trueredact'

/** Files that came from "Try an example". Only of these it is known what is in them. */
export const examples = new WeakSet<File>()

/** A copy that still leaks must not be called fixed once it is in a folder. */
export const fixedName = (name: string, partly: boolean) =>
  `${name.replace(/\.pdf$/i, '')}${partly ? '-partly-fixed' : '-fixed'}.pdf`

export function saveFile(file: Blob, name: string) {
  const url = URL.createObjectURL(file)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  // The browser reads the address after the click returns.
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}
