// This origin belongs exclusively to the private reader. Only the three
// static resources go into the shell cache. No tokens, queries or documents.
const version = "uoink-reader-3.22.0";
const shell = ["/", "/phone.css", "/phone.js"];
self.addEventListener("install", event => {
  event.waitUntil(caches.open(version).then(cache => cache.addAll(shell)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(key =>
    key.startsWith("uoink-reader-") && key !== version
  ).map(key => caches.delete(key)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin ||
      url.search || !shell.includes(url.pathname)) return;
  event.respondWith((async () => {
    const cache = await caches.open(version);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 3000);
    try {
      const response = await fetch(request, {cache:"no-store", signal:controller.signal});
      if (response.status >= 500) return await cache.match(url.pathname) || response;
      if (response.ok && response.type === "basic" && !response.redirected) {
        await cache.put(url.pathname, response.clone()).catch(() => {});
      }
      if (controller.signal.aborted) return await cache.match(url.pathname) || Response.error();
      return response;
    } catch {
      return await cache.match(url.pathname) || Response.error();
    } finally {
      clearTimeout(timer);
    }
  })());
});
