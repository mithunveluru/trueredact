/** The band of light over a page. `share` is how much of the file is checked, 0 to 1. */
export function ScanLight({ share }: { share: number }) {
  return (
    <div className="scan-light" aria-hidden="true">
      <span style={{ transform: `translateY(${share * 100}%)` }} />
    </div>
  )
}
