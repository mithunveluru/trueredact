// The build puts the list of files and its version in front of this.
/* global FILES, VERSION */
const CACHE = `trueredact-app-${VERSION}`

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(FILES.map((path) => new Request(path, { cache: 'reload' }))))
      .then(() => self.skipWaiting()),
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith('trueredact-app-') && key !== CACHE)
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  )
})

// Only from our own cache. Other sites on the same address, as on GitHub Pages, have theirs.
const saved = (request) => caches.open(CACHE).then((cache) => cache.match(request))

// The page comes from the network when there is one, so a new release shows at once.
// Everything else has its version in its name, so a saved copy is always the right one.
self.addEventListener('fetch', (event) => {
  const { request } = event
  if (request.method !== 'GET' || new URL(request.url).origin !== location.origin) return
  if (request.mode === 'navigate') {
    event.respondWith(fetch(request).catch(() => saved('./')))
    return
  }
  event.respondWith(saved(request).then((found) => found ?? fetch(request)))
})
