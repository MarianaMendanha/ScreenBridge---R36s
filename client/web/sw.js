// Minimal service worker: only makes the page installable as an app.
// It never caches anything, so updates to the console are picked up at once.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});
