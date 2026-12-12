/* Service worker: makes the dashboard installable and lets the app shell open
   without a connection. API traffic is never cached; account data always comes
   from the server (or the page's own local storage when offline). */
var CACHE = 'athletic-shell-v1';
var SHELL = ['/', '/manifest.webmanifest', '/icon-192.png', '/icon-512.png', '/apple-touch-icon.png'];

self.addEventListener('install', function (event) {
  event.waitUntil(caches.open(CACHE).then(function (cache) { return cache.addAll(SHELL); }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener('activate', function (event) {
  event.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== CACHE; }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

self.addEventListener('fetch', function (event) {
  var req = event.request;
  if (req.method !== 'GET') return;
  var url = new URL(req.url);
  if (url.origin !== self.location.origin || url.pathname.indexOf('/api/') === 0) return;
  if (req.mode === 'navigate') {
    /* Network first so updates arrive immediately; cached shell when offline. */
    event.respondWith(fetch(req).then(function (res) {
      if (res.ok && (url.pathname === '/' || url.pathname === '/index.html')) {
        var copy = res.clone();
        caches.open(CACHE).then(function (cache) { cache.put('/', copy); });
      }
      return res;
    }).catch(function () {
      var isApp = url.pathname === '/' || url.pathname === '/index.html';
      return isApp ? caches.match('/').then(function (hit) { return hit || Response.error(); }) : Response.error();
    }));
    return;
  }
  if (SHELL.indexOf(url.pathname) < 0) return;
  /* Static shell assets: serve from cache, refresh in the background. */
  event.respondWith(caches.match(req).then(function (hit) {
    var net = fetch(req).then(function (res) {
      if (res.ok) { var copy = res.clone(); caches.open(CACHE).then(function (cache) { cache.put(req, copy); }); }
      return res;
    }).catch(function () { return hit; });
    return hit || net;
  }));
});
