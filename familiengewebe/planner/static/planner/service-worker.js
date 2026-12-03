/* Only fixed, public shell assets enter CacheStorage. Never cache requests
 * for authenticated HTML, JSON, writes or a credential-bearing URL. */
const CACHE = "familiengewebe-shell-__PWA_ASSET_VERSION__";
const ASSETS = [
    "/offline/",
    "/static/planner/offline.js",
    "/static/planner/planner.css",
    "/static/planner/manifest.webmanifest",
    "/static/planner/icon-192.png",
    "/static/planner/icon-512.png",
];
self.addEventListener("install", event => {
    event.waitUntil((async () => {
        const cache = await caches.open(CACHE);
        await cache.addAll(ASSETS.map(path => new Request(path, {
            credentials: "omit", cache: "reload", redirect: "error"
        })));
        await self.skipWaiting();
    })());
});
self.addEventListener("activate", event => {
    event.waitUntil((async () => {
        for (const key of await caches.keys()) {
            if (key.startsWith("familiengewebe-shell-") && key !== CACHE)
                await caches.delete(key);
        }
        await self.clients.claim();
    })());
});
self.addEventListener("fetch", event => {
    const request = event.request;
    const url = new URL(request.url);
    if (request.method !== "GET" || url.origin !== self.location.origin) return;
    if (!url.search && ASSETS.includes(url.pathname)) {
        event.respondWith((async () => {
            const cached = await (await caches.open(CACHE)).match(url.pathname);
            return cached || fetch(request);
        })());
        return;
    }
    const dashboard = /^\/h\/[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\/$/.test(url.pathname);
    if (request.mode === "navigate" && (url.pathname === "/" || dashboard)) {
        event.respondWith(fetch(request).catch(async () => {
            const shell = await (await caches.open(CACHE)).match("/offline/");
            // Navigate to the separate, unpersonalized offline page, never
            // substitute another household's cached dashboard.
            return shell ? Response.redirect(new URL("/offline/", self.location.origin), 302)
                         : Response.error();
        }));
    }
});
