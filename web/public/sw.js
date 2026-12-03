// Offline page only: a page load that fails (no connection) gets /offline.html. Nothing else is
// cached, so the site is always fresh online. Bump VERSION when offline.html changes.
const VERSION = "offline-v3";
const OFFLINE = "/offline.html";

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(VERSION).then((cache) => cache.addAll([OFFLINE, "/favicon.svg?v=spotx2"])));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  if (event.request.mode !== "navigate") return;
  event.respondWith(fetch(event.request).catch(() => caches.match(OFFLINE)));
});

// Web push (src/partylinks/push): a notification of new events for the user's alerts. The payload is JSON:
// {title, body, url, icon, image?, tag?}; a tap opens its url (our own site only) in an open tab or a new one.
self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { body: event.data ? event.data.text() : "" };
  }
  const url = typeof data.url === "string" && data.url.startsWith(self.location.origin) ? data.url : "/alerts";
  const options = {
    body: data.body || "",
    icon: data.icon || "/icon-192.png?v=spotx2",
    badge: "/icon-192.png?v=spotx2",
    data: { url },
    lang: "he",
    dir: "auto",
  };
  if (data.image) options.image = data.image;
  if (data.tag) options.tag = data.tag;
  event.waitUntil(self.registration.showNotification(data.title || "SPOTX", options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/alerts";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((tabs) => {
      const tab = tabs.find((t) => t.url.startsWith(self.location.origin));
      if (tab) return tab.focus().then((t) => (t ? t.navigate(url) : self.clients.openWindow(url)));
      return self.clients.openWindow(url);
    }),
  );
});
