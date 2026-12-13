const CACHE_NAME = 'finanzas-ios-shell-v8';
const SHELL_ASSETS = [
  '/static/styles.css?v=8',
  '/static/vendor/lenis.min.js?v=8',
  '/static/peru.js?v=8',
  '/static/app.js?v=8',
  '/manifest.webmanifest',
  '/favicon.ico',
  '/apple-touch-icon.png',
  '/icon-192.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)).catch(() => {})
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
    url.pathname.startsWith('/transacciones') ||
    url.pathname.startsWith('/resumen') ||
    url.pathname.startsWith('/insights') ||
    url.pathname.startsWith('/deudas') ||
    url.pathname.startsWith('/chanchita') ||
    url.pathname.startsWith('/presupuestos') ||
    url.pathname.startsWith('/metas') ||
    url.pathname.startsWith('/tarjetas') ||
    url.pathname.startsWith('/recordatorios') ||
    url.pathname.startsWith('/suscripciones') ||
    url.pathname.startsWith('/auth') ||
    url.pathname.startsWith('/ws') ||
    url.pathname === '/health'
  ) {
    return;
  }

  if (url.pathname.startsWith('/static/') || url.pathname === '/manifest.webmanifest') {
    event.respondWith(
      fetch(req)
        .then((res) => {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((c) => c.put(req, copy)).catch(() => {});
          return res;
        })
        .catch(() => caches.match(req))
    );
  }
});
