// 기상·전력 인사이트 서비스 워커: 웹 푸시 알림만 처리(화면 캐시는 하지 않음 — 늘 최신 자료를 보게)
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) { d = { body: e.data ? e.data.text() : "" }; }
  const base = self.registration.scope;
  e.waitUntil(self.registration.showNotification(d.title || "기상·전력 인사이트", {
    body: d.body || "새 예측이 올라왔습니다.",
    icon: base + "icon-192.png",
    badge: base + "favicon-32.png",
    tag: d.tag || "kwagent",
    renotify: true,
    data: { url: base + (d.page || "") },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || self.registration.scope;
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((cs) => {
    for (const c of cs) { if (c.url.startsWith(self.registration.scope) && "focus" in c) { c.navigate(url); return c.focus(); } }
    return self.clients.openWindow(url);
  }));
});
