// Installed only by the static build. Never intercept user files or server sessions.
const scope = self.registration.scope;
const prefix = "fuwamado-static:" + scope + ":";
const cacheName = prefix + "__REVISION__";
const urls = new Set(__FILES__.map(name => new URL(name, scope).href));

self.addEventListener("install", event => {
  event.waitUntil((async () => {
    const cache = await caches.open(cacheName);
    const files = Array.from(urls);
    try {
      // Keep network pressure bounded on mobile. Revalidate any existing HTTP cache.
      while (files.length) {
        await cache.addAll(files.splice(0, 12).map(url => new Request(url, {
          cache: "no-cache", credentials: "omit", redirect: "error"
        })));
      }
    } catch (error) {
      await caches.delete(cacheName);
      throw error;
    }
  })());
});

self.addEventListener("activate", event => {
  // Allow open tabs to finish on their original version before removing old assets.
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter(k => k.startsWith(prefix) && k !== cacheName).map(k => caches.delete(k)));
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET" || request.headers.has("range") || request.headers.has("authorization")) return;
  const url = request.url === scope ? new URL("index.html", scope).href : request.url;
  if (!urls.has(url)) return;
  event.respondWith(caches.open(cacheName).then(cache => cache.match(url)).then(hit => hit || fetch(request)));
});
