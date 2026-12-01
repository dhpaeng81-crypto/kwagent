"""앱(웹) 푸시 알림 보내기 (2026-12-01 사용자 요청). notify.py 가 부른다.

구독: 사이트의 종 버튼(static/push.js) → 브라우저 푸시 구독 → ntfy 공개 '접수함' 주제(INBOX)에 JSON 으로 올림.
모으기: 여기서 접수함(최근 12시간 보관)을 읽어 data/push/subs.json 에 합침(추가·삭제). 구독 정보만으로는 알림을 보낼 수 없고
       보내려면 비공개 키(VAPID_PRIVATE_KEY, GitHub 비밀값)가 있어야 한다.
보내기: pywebpush 로 모든 구독에 보냄. 없어진 구독(404·410)은 지움.
"""
from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUBS = ROOT / "data" / "push" / "subs.json"
VAPID_PUBLIC = "BGpue9HTFkQphKWIwe0rGahf7wQIUtXiK7VJeMiBkcJnTVWqLDS5CpMytVsQrZbIMnoIAiPGEpTCEDM1oyya3CY"
INBOX = "kwagent-subs-5a9836920d8b"
CLAIM = "mailto:kwagent-bot@users.noreply.github.com"   # 푸시 서비스가 요구하는 연락처(일반 주소)
MAX_SUBS = 200


def _valid(sub) -> bool:
    try:
        return (sub["endpoint"].startswith("https://") and len(sub["endpoint"]) < 1000
                and sub["keys"]["p256dh"] and sub["keys"]["auth"])
    except (KeyError, TypeError, AttributeError):
        return False


def load() -> dict:
    return json.loads(SUBS.read_text()) if SUBS.exists() else {}


def collect() -> int:
    """접수함의 구독·해지 요청을 subs.json 에 반영. 바뀐 개수."""
    subs = load()
    try:
        with urllib.request.urlopen(f"https://ntfy.sh/{INBOX}/json?poll=1&since=all", timeout=30) as r:
            lines = r.read().decode("utf-8").splitlines()
    except Exception as e:  # noqa: BLE001
        print("접수함 읽기 실패:", e)
        return 0
    n = 0
    for ln in lines:
        try:
            msg = json.loads(ln)
            if msg.get("event") != "message":
                continue
            req = json.loads(msg.get("message", ""))
        except (ValueError, TypeError):
            continue
        if req.get("op") == "add" and _valid(req.get("sub")):
            ep = req["sub"]["endpoint"]
            if ep not in subs and len(subs) < MAX_SUBS:
                n += 1
            subs[ep] = {"endpoint": ep, "keys": {"p256dh": req["sub"]["keys"]["p256dh"], "auth": req["sub"]["keys"]["auth"]}}
        elif req.get("op") == "del" and req.get("endpoint") in subs:
            subs.pop(req["endpoint"])
            n += 1
    SUBS.parent.mkdir(parents=True, exist_ok=True)
    SUBS.write_text(json.dumps(subs, indent=1))
    print(f"앱 알림 구독 {len(subs)}개 (이번에 {n}개 바뀜)")
    return n


def send_all(title: str, body: str, page: str = "") -> int:
    key = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    subs = load()
    if not key or not subs:
        print("앱 알림: 비공개 키 또는 구독이 없어 건너뜀")
        return 0
    from pywebpush import WebPushException, webpush
    data = json.dumps({"title": title, "body": body, "page": page}, ensure_ascii=False)
    sent, gone = 0, []
    for ep, sub in subs.items():
        try:
            webpush(sub, data, vapid_private_key=key, vapid_claims={"sub": CLAIM}, ttl=12 * 3600)
            sent += 1
        except WebPushException as e:
            code = getattr(e.response, "status_code", None)
            print("보내기 실패", code, ep[:40])
            if code in (404, 410):
                gone.append(ep)
        except Exception as e:  # noqa: BLE001  한 곳이 실패해도 나머지는 보냄
            print("보내기 실패", type(e).__name__, str(e)[:120])
    for ep in gone:
        subs.pop(ep, None)
    if gone:
        SUBS.write_text(json.dumps(subs, indent=1))
    print(f"앱 알림 {sent}곳에 보냄, 없어진 구독 {len(gone)}개 지움")
    return sent
