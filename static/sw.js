const CACHE_NAME = 'keiki-pwa-v4';
const MAX_DYNAMIC_ENTRIES = 60;
const PRECACHE_URLS = [
  '/',
  '/theme-init.js',
  '/manifest.webmanifest',
  '/icon.svg',
  '/icon-192.png',
  '/apple-touch-icon.png',
];

self.addEventListener('install', (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) =>
        Promise.all(
          PRECACHE_URLS.map((url) =>
            cache.add(new Request(url, { cache: 'reload' })).catch(() => {})
          )
        )
      )
      .catch(() => {})
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
      )
      .then(() => self.clients.claim())
  );
});

async function putWithCap(request, response) {
  try {
    const cache = await caches.open(CACHE_NAME);
    await cache.put(request, response);
    const keys = await cache.keys();
    if (keys.length > MAX_DYNAMIC_ENTRIES) {
      const precacheSet = new Set(PRECACHE_URLS.map((u) => new URL(u, self.location.origin).href));
      for (const req of keys) {
        if (!precacheSet.has(req.url)) {
          await cache.delete(req);
          break;
        }
      }
    }
  } catch {
    // ignore storage quota errors
  }
}

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') {
    return;
  }
  const reqUrl = new URL(event.request.url);
  if (
    reqUrl.origin !== self.location.origin ||
    reqUrl.pathname === '/api' ||
    reqUrl.pathname.startsWith('/api/')
  ) {
    return;
  }

  event.respondWith(
    fetch(event.request)
      .then((networkRes) => {
        if (networkRes && networkRes.ok && networkRes.type === 'basic') {
          const clone = networkRes.clone();
          void putWithCap(event.request, clone);
        }
        return networkRes;
      })
      .catch(async () => {
        const cached = await caches.match(event.request);
        if (cached) return cached;
        if (event.request.mode === 'navigate') {
          const fallbackIndex = await caches.match('/');
          if (fallbackIndex) return fallbackIndex;
        }
        return new Response('Ngoại tuyến - Vui lòng kiểm tra kết nối mạng.', {
          status: 503,
          statusText: 'Service Unavailable',
          headers: { 'Content-Type': 'text/plain; charset=utf-8' },
        });
      })
  );
});
