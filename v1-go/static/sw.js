const CACHE_NAME = 'finanzas-ios-shell-v1';
const SHELL_ASSETS = [
  '/static/styles.css',
  '/static/app.js',
  '/manifest.webmanifest',
  '/icon-192.png',
  '/apple-touch-icon.png'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)).catch(() => undefined)
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Nunca cachear endpoints de API, auth o websocket; tampoco HTML principal sin red
  if (
    url.pathname === '/' ||
    url.pathname.startsWith('/auth') ||
    url.pathname.startsWith('/transacciones') ||
    url.pathname.startsWith('/resumen') ||
    url.pathname.startsWith('/deudas') ||
    url.pathname.startsWith('/recordatorios') ||
    url.pathname.startsWith('/suscripciones') ||
    url.pathname === '/health' ||
    url.pathname === '/ws'
  ) {
    return;
  }

  if (url.pathname.startsWith('/static/') || url.pathname.endsWith('.png')) {
    event.respondWith(
      caches.match(req).then((cached) => {
        const networkFetch = fetch(req)
          .then((res) => {
            if (res && res.ok) {
              const copy = res.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
            }
            return res;
          })
          .catch(() => cached);
        return cached || networkFetch;
      })
    );
  }
});
