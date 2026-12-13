// Minimal network-first service worker: makes the terminal installable (PWA)
// and keeps the shell usable if the server hiccups. /api/ is never cached.
const CACHE = 'blm-v2';

self.addEventListener('install', e => self.skipWaiting());

self.addEventListener('activate', e => e.waitUntil(
  caches.keys()
    .then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim())
));

self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.pathname.startsWith('/api/') || u.pathname === '/api') return;
  e.respondWith(
    fetch(e.request)
      .then(r => {
        // only cache GOOD responses — a transient 500 must never become the
        // offline fallback served until the next success
        if (r.ok) {
          const copy = r.clone();
          caches.open(CACHE).then(c => c.put(e.request, copy)).catch(() => { });
        }
        return r;
      })
      .catch(() => caches.match(e.request))
  );
});
