/**
 * Service worker: keep MandiSetu usable where the signal is not.
 *
 * Two caches with different rules, because the two kinds of content have
 * different risks:
 *
 *  - **The app shell** (HTML, CSS, JS, icons) is cache-first. It changes only
 *    when the app is deployed, and serving it instantly is the difference
 *    between a usable app and a white screen on a 2G connection.
 *  - **API responses** are network-first with a cache fallback. A farmer should
 *    see today's board when there is a signal, and yesterday's — clearly
 *    labelled by the `data_as_of` date the API already returns — when there is
 *    not. Showing a stale price as if it were current would be exactly the
 *    failure this product exists to prevent, which is why the date and the
 *    provenance chip travel with every record rather than being added by the UI.
 *
 * Mutating requests are never cached and never replayed.
 */

const VERSION = 'v6';
const SHELL_CACHE = `mandisetu-shell-${VERSION}`;
const DATA_CACHE = `mandisetu-data-${VERSION}`;

const SHELL_ASSETS = [
  '/',
  '/index.html',
  '/css/app.css',
  '/manifest.webmanifest',
  '/icons/icon.svg',
  '/js/app.js',
  '/js/state.js',
  '/js/lib/a11y.js',
  '/js/lib/api.js',
  '/js/lib/dom.js',
  '/js/lib/format.js',
  '/js/lib/i18n.js',
  '/js/lib/voice.js',
  '/js/components/advisor.js',
  '/js/components/buyers.js',
  '/js/components/compare.js',
  '/js/components/orders.js',
  '/js/components/pools.js',
  '/js/components/prices.js',
  '/js/components/ui.js',
];

/** API paths worth keeping offline: read-only, and useful without a signal. */
const CACHEABLE_API = ['/api/meta', '/api/catalog', '/api/prices', '/api/pools', '/api/buyers'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== SHELL_CACHE && key !== DATA_CACHE)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;

  // Never touch anything that changes state, and never cache another origin.
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith('/api/')) {
    if (CACHEABLE_API.some((path) => url.pathname.startsWith(path))) {
      event.respondWith(networkFirst(request));
    }
    return;
  }

  event.respondWith(cacheFirst(request));
});

async function cacheFirst(request) {
  const cached = await caches.match(request);
  if (cached) return cached;
  try {
    const response = await fetch(request);
    if (response.ok) {
      const cache = await caches.open(SHELL_CACHE);
      cache.put(request, response.clone());
    }
    return response;
  } catch {
    // A navigation with no cache entry still gets the shell, so the app can
    // boot and show its own offline state rather than the browser's.
    const fallback = await caches.match('/index.html');
    if (fallback) return fallback;
    throw new Error('offline and not cached');
  }
}

async function networkFirst(request) {
  try {
    const response = await fetch(request);
    if (response.ok) {
      const cache = await caches.open(DATA_CACHE);
      cache.put(request, response.clone());
    }
    return response;
  } catch {
    const cached = await caches.match(request);
    if (cached) return cached;
    return new Response(
      JSON.stringify({
        error: {
          code: 'offline',
          message: 'You are offline and this has not been loaded before.',
          request_id: 'offline',
        },
      }),
      { status: 503, headers: { 'Content-Type': 'application/json' } }
    );
  }
}
