const CACHE_NAME = 'finanzas-ios-shell-v6';
const SHELL_ASSETS = [
  '/static/vendor/lenis.min.js?v=6',
  '/static/styles.css?v=6',
  '/static/app.js?v=6',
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

  // Network-first para /static/ e iconos para reflejar actualizaciones en la primera recarga
  if (url.pathname.startsWith('/static/') || url.pathname.endsWith('.png')) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
          }
          return res;
        })
        .catch(() => caches.match(req))
    );
  }
});
