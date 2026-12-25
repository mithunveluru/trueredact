/**
 * The band of light over a page. While a file is checked, `share` is how much of it is
 * done, 0 to 1. Without it the light passes over the page once and leaves.
 */
export function ScanLight({ share }: { share?: number }) {
  return (
    <div className="scan-light" aria-hidden="true">
      {share === undefined ? (
        <span className="passing" />
      ) : (
        <span style={{ transform: `translateY(${(Math.max(share, 0.01) - 1) * 100}%)` }} />
      )}
    </div>
  )
}
