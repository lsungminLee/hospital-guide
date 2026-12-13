// 골목병원(옛 병원가이드) 서비스워커: 앱 화면은 저장해 두고, 응급실 자료는 항상 새로 받기
const C = "jg-v36";
const SHELL = ["./", "./index.html", "./manifest.webmanifest", "./icons/icon-192.png", "./icons/icon-512.png", "./icons/logo-mark.png"];
self.addEventListener("install", e => { e.waitUntil(caches.open(C).then(c => c.addAll(SHELL))); self.skipWaiting(); });
self.addEventListener("activate", e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== C).map(k => caches.delete(k))))); self.clients.claim(); });
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin) return;
  // 네트워크 우선: 새 버전과 최신 병상 자료를 먼저, 안 되면 저장본
  e.respondWith(fetch(e.request).then(r => {
    if (r.ok && r.status === 200 && !u.pathname.includes("/data/") && !u.pathname.includes("/media/")) { const cp = r.clone(); caches.open(C).then(c => c.put(e.request, cp)); }
    return r;
  }).catch(() => caches.match(e.request).then(r => r || caches.match("./index.html"))));
});
