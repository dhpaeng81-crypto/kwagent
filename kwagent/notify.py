"""새 자료 알림(2026-12-01 사용자 요청): 배포가 끝나면 ntfy.sh 로 휴대폰에 요약을 보낸다.

- 사용자는 ntfy 앱에서 주제(topic)를 구독. 주제 이름은 GitHub 비밀값 NTFY_TOPIC (없으면 아무것도 안 함).
- 표준 라이브러리만 써서 설치 없이 실행: python kwagent/notify.py daily | month
- 내용: 내일 전국 날씨, 비 소식, 내일 최대전력·일평균(평년 대비), 어제 실적과 예측 비교. 목요일엔 1개월 전망 요약.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
# 스크립트로 실행하면 kwagent/ 폴더가 맨 앞 경로가 되어 우리 calendar.py 가 표준 calendar 를 가림 → 빼 둔다
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != HERE]
SITE = "https://dhpaeng81-crypto.github.io/kwagent/"
KST = timezone(timedelta(hours=9))


def _latest(folder: str, prefix: str) -> dict | None:
    p = ROOT / "reports" / folder
    fs = sorted(p.glob(f"{prefix}_2*.json")) if p.exists() else []
    return json.loads(fs[-1].read_text(encoding="utf-8")) if fs else None


def _gw(x: float) -> str:
    return f"{x / 1000:.1f}"


def _power_lines(kind: str, label: str) -> list[str]:
    folder = "power" if kind == "peak" else "power_avg"
    r = _latest(folder, folder)
    if not r or not r.get("days"):
        return []
    d = r["days"][0]
    pct = (d["q50"] - d["normal"]) / d["normal"] * 100
    out = [f"⚡ {label} {d['label']}: {_gw(d['q50'])} GW ({_gw(d['q10'])}~{_gw(d['q90'])}, 평년 대비 {pct:+.1f}%)"]
    rec = r.get("recent") or []
    if rec:
        # 어제 실적과, 그날을 맞힌 가장 가까운 예측 비교
        last = rec[-1]
        prev = _latest_for(folder, last["date"])
        if prev:
            err = (prev - last["actual"]) / last["actual"] * 100
            out.append(f"   어제({last['date'][5:].replace('-', '.')}) 실적 {_gw(last['actual'])} GW · 예측 {_gw(prev)} (오차 {err:+.1f}%)")
    return out


def _latest_for(folder: str, date: str) -> float | None:
    """그 날짜를 하루 전에 맞힌 예측값(reports 의 지난 발표에서)."""
    p = ROOT / "reports" / folder
    for f in sorted(p.glob(f"{folder}_2*.json"), reverse=True):
        r = json.loads(f.read_text(encoding="utf-8"))
        if r["issue"] >= date:
            continue
        for x in r["days"]:
            if x["date"] == date:
                return float(x["q50"])
    return None


def daily_message() -> tuple[str, str]:
    r = _latest("daily", "daily")
    lines = []
    title = "기상·전력 인사이트"
    if r:
        iss = r["issue"]
        title += f" · {int(iss[5:7])}월 {int(iss[8:10])}일 예측"
        k = r["regions"].get("korea") or next(iter(r["regions"].values()))
        d = k["days"][0]
        v = d["vars"]
        pop = (v.get("precip") or {}).get("pop")
        lines.append(f"🌤 내일 {d['label']} 전국 최저 {v['tmin']['q50']:.0f}° / 최고 {v['tmax']['q50']:.0f}°"
                     + (f", 비 {pop * 100:.0f}%" if pop is not None else ""))
        wet = [x["label"] for x in k["days"][:7] if ((x["vars"].get("precip") or {}).get("pop") or 0) >= 0.4]
        if wet:
            lines.append("☔ 비 소식(7일 안): " + ", ".join(wet[:4]) + (f" 외 {len(wet) - 4}일" if len(wet) > 4 else ""))
        cap = r["regions"].get("capital")
        if cap:
            c = cap["days"][0]["vars"]
            lines.append(f"   수도권 내일 {c['tmin']['q50']:.0f}° / {c['tmax']['q50']:.0f}°")
    lines += _power_lines("peak", "최대전력")
    lines += _power_lines("avg", "일평균")
    return title, "\n".join(lines) or "새 예측이 올라왔습니다."


def month_message() -> tuple[str, str]:
    reps = sorted((ROOT / "reports").glob("forecast_2*.json"))
    if not reps:
        return "기상·전력 인사이트", "1개월 전망이 올라왔습니다."
    r = json.loads(reps[-1].read_text(encoding="utf-8"))
    iss = r["issue"]
    k = r["regions"].get("korea") or next(iter(r["regions"].values()))
    names = {"temp": ("기온", "낮음", "비슷", "높음"), "precip": ("강수량", "적음", "비슷", "많음")}
    lines = []
    for w in k["weeks"]:
        parts = []
        for v, (nm, *cats) in names.items():
            disp = w["vars"].get(v, {}).get("display")
            if disp:
                i = max(range(3), key=lambda j: disp[j])
                parts.append(f"{nm} {cats[i]} {disp[i]}%")
        lines.append(f"{w['label'].split(' ')[0]}({w['start'][5:].replace('-', '.')}~) " + " · ".join(parts))
    return f"1개월 전망 · {int(iss[5:7])}월 {int(iss[8:10])}일 발표", "\n".join(lines)


def send(title: str, body: str, topic: str | None = None, page: str = "") -> bool:
    topic = topic or os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        print("NTFY_TOPIC 이 없어 알림을 보내지 않음")
        return False
    payload = {"topic": topic, "title": title, "message": body, "click": SITE + page,
               "tags": ["zap", "partly_sunny"]}
    req = urllib.request.Request("https://ntfy.sh/", data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        ok = 200 <= r.status < 300
    print("알림 보냄" if ok else f"알림 실패 {r.status}")
    return ok


def main(argv=None):
    what = (argv or sys.argv[1:] or ["daily"])[0]
    title, body = month_message() if what == "month" else daily_message()
    if what == "test":
        title, body = "기상·전력 인사이트 · 알림 시험", "알림이 잘 옵니다. 매일 아침 새 예측이 올라오면 이렇게 알려 드립니다."
    print(title)
    print(body)
    page = "month.html" if what == "month" else ""
    send(title, body, page=page)
    try:                                   # 앱(웹) 푸시: 접수함의 새 구독을 모으고 모두에게 보냄
        import importlib.util
        spec = importlib.util.spec_from_file_location("kw_webpush", HERE / "webpush.py")
        webpush = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(webpush)
        webpush.collect()
        webpush.send_all(title, body, page)
    except ImportError as e:
        print("앱 알림 건너뜀(pywebpush 없음):", e)


if __name__ == "__main__":
    main()
