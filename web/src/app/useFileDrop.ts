import { useLayoutEffect, useState } from 'react'

const hasFiles = (event: DragEvent) => !!event.dataTransfer?.types.includes('Files')

/** The whole window takes a file, the first one if there are several. Returns whether one is being held over it. */
export function useFileDrop(onFile: (file: File, others: number) => void, enabled: boolean) {
  const [dragging, setDragging] = useState(false)
  // Before the first paint: a file let go on a page that can be seen must never be lost.
  useLayoutEffect(() => {
    if (!enabled) return
    const over = (event: DragEvent) => {
      if (!hasFiles(event)) return
      event.preventDefault()
      setDragging(true)
    }
    const leave = (event: DragEvent) => {
      if (!event.relatedTarget) setDragging(false)
    }
    const drop = (event: DragEvent) => {
      if (!hasFiles(event)) return
      event.preventDefault()
      setDragging(false)
      const [file, ...others] = event.dataTransfer?.files ?? []
      if (file) onFile(file, others.length)
    }
    window.addEventListener('dragover', over)
    window.addEventListener('dragleave', leave)
    window.addEventListener('drop', drop)
    return () => {
      window.removeEventListener('dragover', over)
      window.removeEventListener('dragleave', leave)
      window.removeEventListener('drop', drop)
    }
  }, [onFile, enabled])
  return dragging
}
