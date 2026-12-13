/**
 * Voice Khata Service Worker (sw.js).
 *
 * Security & offline rules:
 * - Cache ONLY public static application shell assets, icons, fonts, and requested locales.
 * - NEVER cache /api/* responses or sensitive shop/customer data in Cache Storage.
 * - Navigation requests use network-with-timeout fallback to cached /index.html so offline launch is instant.
 * - Static CSS/JS code assets use network-with-timeout fallback to cache so module updates take effect cleanly without version skew.
 * - Static images and locales use cache-first with explicit cache management.
 */

const SHELL_VERSION = "v18";
const SHELL_CACHE = `khata-shell-${SHELL_VERSION}`;
const FONT_CACHE = `khata-fonts-${SHELL_VERSION}`;
const LOCALE_CACHE = `khata-locales-${SHELL_VERSION}`;

const APP_SHELL_URLS = [
  "/",
  "/index.html",
  "/manifest.webmanifest",
  `/css/tokens.css?v=18`,
  `/css/base.css?v=18`,
  `/css/cover.css?v=18`,
  `/css/slip.css?v=18`,
  `/css/ledger.css?v=18`,
  `/css/modules.css?v=18`,
  `/css/motion.css?v=18`,
  `/js/app.js?v=18`,
  "/js/api.js",
  "/js/debug.js",
  "/js/format.js",
  "/js/i18n.js",
  "/js/language-registry.js",
  "/js/local-crypto.js",
  "/js/offline-db.js",
  "/js/pwa.js",
  "/js/speech.js",
  "/js/state.js",
  "/js/sw-register.js",
  "/js/sync-engine.js",
  "/js/ui/ledger.js",
  "/js/ui/modules.js",
  "/js/ui/offline.js",
  "/js/ui/seal.js",
  "/js/ui/security.js",
  "/js/ui/slip.js",
  "/js/ui/stamp.js",
  "/js/ui/writing-line.js",
  "/img/cloth-weave.svg",
  "/img/paper-grain.svg",
  "/img/ledger-rules.svg?v=3",
  "/img/chevron-down.svg",
  "/img/icon.svg",
  "/img/icon-192.png",
  "/img/icon-512.png",
  "/locales/en.json?v=18",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) => cache.addAll(APP_SHELL_URLS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  const validCaches = new Set([SHELL_CACHE, FONT_CACHE, LOCALE_CACHE]);
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((k) => k.startsWith("khata-") && !validCaches.has(k))
            .map((k) => caches.delete(k))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") {
    self.skipWaiting();
    return;
  }
  if (event.data && event.data.type === "CACHE_LOCALE" && typeof event.data.url === "string") {
    const rawUrl = event.data.url;
    if (rawUrl.startsWith("/locales/")) {
      event.waitUntil(
        caches.open(LOCALE_CACHE).then(async (cache) => {
          const existing = await cache.match(rawUrl);
          if (!existing) {
            await cache.add(rawUrl).catch(() => {});
          }
        })
      );
    }
  }
});

self.addEventListener("sync", (event) => {
  if (event.tag === "khata-sync-queue") {
    event.waitUntil(
      self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
        clients.forEach((client) => {
          client.postMessage({ type: "KHATA_TRIGGER_SYNC", reason: "background_sync" });
        });
      })
    );
  }
});

async function matchShellCache(request) {
  const cache = await caches.open(SHELL_CACHE);
  const exact = await cache.match(request);
  if (exact) return exact;
  return cache.match(request, { ignoreSearch: true });
}

async function handleNavigate(request) {
  const cache = await caches.open(SHELL_CACHE);
  const cachedIndex =
    (await cache.match("/index.html")) || (await cache.match("/"));

  if (self.navigator && self.navigator.onLine === false && cachedIndex) {
    return cachedIndex;
  }

  try {
    const networkRes = await Promise.race([
      fetch(request),
      new Promise((_, reject) =>
        setTimeout(() => reject(new Error("nav_timeout")), 3000)
      ),
    ]);
    if (networkRes && networkRes.ok && networkRes.type === "basic") {
      cache.put("/index.html", networkRes.clone()).catch(() => {});
    }
    return networkRes;
  } catch {
    if (cachedIndex) return cachedIndex;
    return new Response("Offline", {
      status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  }
}

async function handleFont(request) {
  const cache = await caches.open(FONT_CACHE);
  const cached = await cache.match(request);
  if (cached) return cached;
  const res = await fetch(request);
  if (res && res.ok && res.type === "basic") {
    cache.put(request, res.clone()).catch(() => {});
  }
  return res;
}

async function handleLocale(request) {
  const cache = await caches.open(LOCALE_CACHE);
  const cached =
    (await cache.match(request)) || (await cache.match(request, { ignoreSearch: true }));
  if (cached) return cached;
  const shellHit = await matchShellCache(request);
  if (shellHit) return shellHit;
  const res = await fetch(request);
  if (res && res.ok && res.type === "basic") {
    cache.put(request, res.clone()).catch(() => {});
  }
  return res;
}

async function handleCodeAsset(request) {
  const cached = await matchShellCache(request);
  if (self.navigator && self.navigator.onLine === false && cached) {
    return cached;
  }
  try {
    const networkRes = await Promise.race([
      fetch(request, { cache: "no-cache" }),
      new Promise((_, reject) =>
        setTimeout(() => reject(new Error("code_timeout")), 4000)
      ),
    ]);
    if (networkRes && networkRes.ok && networkRes.type === "basic") {
      const cache = await caches.open(SHELL_CACHE);
      cache.put(request, networkRes.clone()).catch(() => {});
      return networkRes;
    }
    if (cached) return cached;
    return networkRes;
  } catch {
    if (cached) return cached;
    return new Response("Offline", {
      status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  }
}

async function handleStaticAsset(request) {
  const cached = await matchShellCache(request);
  if (cached) {
    return cached;
  }
  const res = await fetch(request);
  if (res && res.ok && res.type === "basic") {
    const cache = await caches.open(SHELL_CACHE);
    cache.put(request, res.clone()).catch(() => {});
  }
  return res;
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") {
    return;
  }

  let url;
  try {
    url = new URL(req.url);
  } catch {
    return;
  }

  if (url.origin !== self.location.origin) {
    return;
  }

  // Strictly bypass Cache Storage for all API endpoints and health checks
  if (url.pathname.startsWith("/api/") || url.pathname === "/health" || url.pathname === "/sw.js") {
    return;
  }

  if (req.mode === "navigate") {
    event.respondWith(handleNavigate(req));
    return;
  }

  if (url.pathname.startsWith("/fonts/")) {
    event.respondWith(handleFont(req));
    return;
  }

  if (url.pathname.startsWith("/locales/")) {
    event.respondWith(handleLocale(req));
    return;
  }

  if (url.pathname.startsWith("/js/") || url.pathname.startsWith("/css/")) {
    event.respondWith(handleCodeAsset(req));
    return;
  }

  event.respondWith(handleStaticAsset(req));
});
