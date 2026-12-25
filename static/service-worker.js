const CACHE_NAME = "tw-stock-v29";
const CLASSROOM = "/static/offline.html";
const DIRECTORY = "/offline/securities.json";
const SHELL = [
  CLASSROOM,
  DIRECTORY,
  "/static/js/offline.js",
  "/manifest.json",
  "/static/css/app.css?v=24",
  "/static/js/app.js?v=24",
  "/static/js/beginner.js",
  "/static/js/api.js",
  "/static/js/dom.js",
  "/static/js/export.js",
  "/static/js/learning.js",
  "/static/js/learning-curriculum.js",
  "/static/js/i18n.js",
  "/static/js/render.js",
  "/picture/icon/app-icon.svg",
];

self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(cache => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(key => key.startsWith("tw-stock-") && key !== CACHE_NAME).map(key => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

function isDynamic(url) {
  return url.pathname === "/" || ["/analyze", "/task/", "/stream/", "/download/", "/shutdown", "/search", "/ping", "/api/"].some(path => url.pathname.startsWith(path));
}

async function networkFirst(request, fallback) {
  const cache = await caches.open(CACHE_NAME);
  try {
    const response = await fetch(request);
    if (!response.ok) return (await cache.match(fallback)) || response;
    // Only the public directory changes independently of a shell version.
    if (fallback === DIRECTORY && !response.redirected &&
        response.headers.get("content-type")?.includes("application/json")) {
      await cache.put(DIRECTORY, response.clone()).catch(() => {});
    }
    return response;
  } catch {
    return (await cache.match(fallback)) || Response.error();
  }
}

async function staticResource(request) {
  const cache = await caches.open(CACHE_NAME);
  return (await cache.match(request)) || fetch(request);
}

self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin) return;
  if (request.mode === "navigate" && url.pathname === "/") {
    // The live page may contain a desktop shutdown token. Never cache it.
    event.respondWith(networkFirst(request, CLASSROOM));
    return;
  }
  const path = url.pathname + url.search;
  if (isDynamic(url) || !SHELL.includes(path)) return;
  event.respondWith(path === DIRECTORY ? networkFirst(request, DIRECTORY) : staticResource(request));
});
