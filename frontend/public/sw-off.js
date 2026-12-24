// The off switch for sw.js: publish this file under the name sw.js. Browsers look for a newer sw.js when a page is loaded; this one then
// deletes the kept pages and removes itself. What the user logged is not in those, and stays.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil((async () => {
  const names = await caches.keys();
  await Promise.all(names.filter((n) => n.startsWith("ironpath-pages-")).map((n) => caches.delete(n)));
  await self.registration.unregister();
})()));
