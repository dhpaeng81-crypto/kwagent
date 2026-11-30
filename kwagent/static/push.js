// 앱 알림 켜기/끄기 버튼(머리의 종 모양). 웹 푸시 구독 정보를 ntfy '접수함' 주제로 보내면
// GitHub Actions 가 모아 두었다가(data/push/subs.json) 새 자료가 올라올 때 알림을 보낸다.
(function () {
  const btn = document.querySelector(".bell");
  const meta = (n) => (document.querySelector(`meta[name="${n}"]`) || {}).content || "";
  const KEY = meta("kw-vapid"), INBOX = meta("kw-inbox");
  if (!btn || !KEY || !INBOX) return;
  const root = btn.dataset.root || "";
  const standalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent);
  const ok = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

  function toast(h) {
    let e = document.getElementById("kwToast");
    if (!e) { e = document.createElement("div"); e.id = "kwToast"; e.setAttribute("role", "status"); document.body.appendChild(e); }
    e.innerHTML = h; e.className = "show"; clearTimeout(e._t); e._t = setTimeout(() => { e.className = ""; }, 5000);
  }
  const b64 = (s) => { const p = "=".repeat((4 - (s.length % 4)) % 4); const r = atob((s + p).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(r, (c) => c.charCodeAt(0)); };
  const post = (obj) => fetch("https://ntfy.sh/" + INBOX, { method: "POST", body: JSON.stringify(obj) });
  const setOn = (on) => { btn.classList.toggle("on", on); btn.title = on ? "알림 켜짐 · 누르면 끄기" : "새 자료 알림 받기"; };

  let reg = null;
  if (ok) navigator.serviceWorker.register(root + "sw.js", { scope: root || "./" }).then(async (r) => {
    reg = r;
    const s = await r.pushManager.getSubscription();
    setOn(!!s && Notification.permission === "granted");
    if (s) {                                  // 하루 한 번 다시 알려 줌(접수함은 12시간 보관이라 놓치지 않게)
      const last = +(localStorage.getItem("kw-push-sent") || 0);
      if (Date.now() - last > 20 * 3600e3) { post({ op: "add", sub: s.toJSON() }).then(() => localStorage.setItem("kw-push-sent", Date.now())).catch(() => {}); }
    }
  }).catch(() => {});

  btn.addEventListener("click", async () => {
    if (!ok) {
      toast(ios && !standalone ? "아이폰은 Safari 공유 버튼 → '홈 화면에 추가' 한 앱에서 알림을 켤 수 있습니다"
                               : "이 브라우저는 알림을 지원하지 않습니다");
      return;
    }
    try {
      const r = reg || (await navigator.serviceWorker.ready);
      const cur = await r.pushManager.getSubscription();
      if (cur && Notification.permission === "granted") {
        if (!confirm("새 자료 알림을 끌까요?")) return;
        await post({ op: "del", endpoint: cur.endpoint }).catch(() => {});
        await cur.unsubscribe(); setOn(false); toast("알림을 껐습니다"); return;
      }
      const perm = await Notification.requestPermission();
      if (perm !== "granted") { toast("알림이 허용되지 않았습니다 · 휴대폰 설정에서 알림을 허용해 주세요"); return; }
      const s = cur || (await r.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64(KEY) }));
      await post({ op: "add", sub: s.toJSON() });
      localStorage.setItem("kw-push-sent", Date.now());
      setOn(true); toast("알림을 켰습니다 · 다음 자료부터 알려 드립니다");
    } catch (e) { toast("알림을 켜지 못했습니다 · 잠시 뒤 다시 눌러 주세요"); }
  });
})();
