/* Fajr Streak - Service Worker (PWA) */
const CACHE = "fajr-streak-v26";
const CORE_ASSETS = [
  "/static/css/style.css",
  "/static/js/app.js",
  "/static/js/auth.js",
  "/static/js/dashboard.js",
  "/static/js/friends.js",
  "/static/js/add_friend.js",
  "/static/js/attendance.js",
  "/static/js/sadaqah.js",
  "/static/js/profile.js",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/maskable-512.png",
  "/static/icons/apple-touch-icon.png",
  "/static/icons/favicon.ico",
  "/manifest.json",
  "/login"
];

/* Install: precache the app shell */
self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(CORE_ASSETS))
      .then(() => self.skipWaiting())
  );
});

/* Activate: remove old caches */
self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);

  // Only same-origin GET requests.
  if (request.method !== "GET" || url.origin !== self.location.origin) return;

  // Never cache API responses (they contain private data).
  if (url.pathname.startsWith("/api/")) return;

  // HTML navigations: network-first, fall back to the cached login page.
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request)
        .then((response) => {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put(request, copy));
          return response;
        })
        .catch(() => caches.match("/login"))
    );
    return;
  }

  // CSS & JS: network-first so updates take effect immediately, with cache fallback offline.
  if (url.pathname.startsWith("/static/css/") || url.pathname.startsWith("/static/js/")) {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response.ok) {
            const copy = response.clone();
            caches.open(CACHE).then((cache) => cache.put(request, copy));
          }
          return response;
        })
        .catch(() => caches.match(request))
    );
    return;
  }

  // Other static assets (icons): cache-first, populate the cache on first fetch.
  event.respondWith(
    caches.match(request).then((cached) => {
      if (cached) return cached;
      return fetch(request).then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put(request, copy));
        }
        return response;
      });
    })
  );
});
