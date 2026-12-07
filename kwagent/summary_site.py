"""요약 화면(summary.html, 2026-12-07 사용자 요청): 기상과 전력수요의 핵심을 한 화면에.

구역 3개(사용자 요청): 기상(내일 전국·권역별·앞으로 4주) → 전력수요(내일 최대·일평균, 이번 주와 앞으로)
→ 예측 모델(최근 성적, 어떻게 예측하나). 각 카드에 '자세히' 링크. 첫 화면(index.html)이기도 함.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from . import power as P
from .regions import REGION_LABELS

GW = lambda x: f"{x / 1000:.1f}"  # noqa: E731
REG = ("capital", "gangwon", "chungcheong", "honam", "yeongnam")


def _latest_json(folder: Path, pattern: str) -> dict | None:
    fs = sorted(folder.glob(pattern)) if folder.exists() else []
    return json.loads(fs[-1].read_text(encoding="utf-8")) if fs else None


def _card(title: str, sub: str, inner: str, link: str, link_text: str = "자세히", cls: str = "") -> str:
    return (f"<section class='card sm {cls}'><div class='smh'><h3>{title}</h3>"
            f"<a href='{link}'>{link_text} ›</a></div>{f'<p class=note>{sub}</p>' if sub else ''}{inner}</section>")


def _sec(title: str, sub: str) -> str:
    return f"<h2 class='smsec'>{title}<small>{sub}</small></h2>"


MODELS = (
    ("기상 1~14일", "유럽(ECMWF·AIFS)·미국(GEFS)·독일(ICON) 앙상블 170여 개 예측을 섞고, 매일 실제 날씨로 채점해 모델별 치우침을 스스로 고칩니다."),
    ("기상 3~4주·1개월", "유럽 EC46·미국 GEFS 장기 예측과 통계모델(엘니뇨·북극진동·최근 날씨)을 성적에 따라 섞어 평년보다 낮음/비슷/높음 확률로 냅니다."),
    ("전력수요", "2005년부터의 전력 실적과 날씨로 배운 기계학습 모델입니다. 일사량×태양광 설비로 자가용 태양광 효과를 넣고, 매일 채점해 치우침을 고치며 7일마다 다시 배웁니다."),
)


def body(cfg, store) -> str:
    from .daily import num
    from .power_site import pills
    from .ui import WX_LABEL, daily_headlines, month_chips, wx_icon, wx_kind
    rep = cfg.path("reports")
    daily = _latest_json(rep / "daily", "daily_2*.json")
    month = _latest_json(rep, "forecast_2*.json")
    pk, av = P.latest(cfg, "peak"), P.latest(cfg, "avg")
    iss = (daily or pk or {}).get("issue", "")
    parts = [f"<div class='phead'><div><h1>한눈에 요약</h1><p class='meta'>"
             f"{int(iss[5:7])}월 {int(iss[8:10])}일 발표 · 기상과 전력수요의 핵심</p></div></div>" if iss else
             "<h1>한눈에 요약</h1>", "<div class='sgrid'>", _sec("기상", "전국과 권역별 날씨")]

    # ① 내일 날씨(전국) + 7일
    if daily:
        k = daily["regions"].get("korea") or next(iter(daily["regions"].values()))
        days = [d for d in k["days"] if "trend" not in d]
        d0 = days[0]
        v = d0["vars"]
        pop = (v.get("precip") or {}).get("pop")
        kind = wx_kind(d0)
        top = (f"<div class='sm-now'>{wx_icon(kind, 54)}<div><b class='sm-big'><span class='slo'>{num(v['tmin']['q50'])}°</span>"
               f" / <span class='shi'>{num(v['tmax']['q50'])}°</span></b><span>{d0['label']} · {WX_LABEL[kind]}"
               + (f" · 강수확률 {pop * 100:.0f}%" if pop is not None else "") + "</span></div></div>")
        strip = "".join(
            f"<div class='sm-d'><span>{x['label'].split('(')[1][:1]}</span>{wx_icon(wx_kind(x), 26)}"
            f"<b class='shi'>{num(x['vars']['tmax']['q50'])}°</b><b class='slo'>{num(x['vars']['tmin']['q50'])}°</b></div>"
            for x in days[1:8])
        heads = "".join(f"<li class='hl {c}'>{s}</li>" for c, s in daily_headlines(k["days"])[:3])
        parts.append(_card("내일 날씨 · 전국", "", top + f"<div class='sm-strip'>{strip}</div><ul class='sm-heads sm-fill'>{heads}</ul>",
                           "daily.html", cls="w7"))
        # ② 권역별 내일
        rows = []
        for r in REG:
            rd = daily["regions"].get(r)
            if not rd:
                continue
            x = rd["days"][0]
            vv = x["vars"]
            pp = (vv.get("precip") or {}).get("pop")
            rows.append(f"<tr><td class='l'>{REGION_LABELS.get(r, r)}</td><td>{wx_icon(wx_kind(x), 24)}</td>"
                        f"<td><span class='slo'>{num(vv['tmin']['q50'])}°</span> / <span class='shi'>{num(vv['tmax']['q50'])}°</span></td>"
                        f"<td>{'' if pp is None else f'{pp * 100:.0f}%'}</td></tr>")
        if rows:
            parts.append(_card("권역별 내일", "", "<table class='mt sm-t sm-fill'><tr><th class='l'>권역</th><th></th><th>최저 / 최고</th>"
                                             "<th>비</th></tr>" + "".join(rows) + "</table>", "daily.html#capital", cls="w5"))

        # ③ 앞으로 4주(기상)
        items = []
        far = [h for c, h in daily_headlines(k["days"]) if "3~4주" in h]
        for h in far:
            when = h.split(")", 1)[0].split("(")[-1] if "(" in h else ""
            what = h.split(") ", 1)[-1] if ") " in h else h
            items.append(f"<li><span class='lb'>3~4주 뒤 경향{f' ({when})' if when else ''}</span>{what}</li>")
        if month:
            rd = month["regions"].get("korea") or next(iter(month["regions"].values()))
            from .report import result_vars
            chips = month_chips(rd, result_vars(rd))
            if chips:
                wk = rd["weeks"]
                span = f"{int(wk[0]['start'][5:7])}.{int(wk[0]['start'][8:10])}~{int(wk[-1]['end'][5:7])}.{int(wk[-1]['end'][8:10])}"
                items.append(f"<li><span class='lb'>1개월 전망 ({span})</span>"
                             + "".join(f"<span class='chip sm-chip' style='--c:{c}'>{w}</span>" for _, c, w in chips) + "</li>")
        if items:
            parts.append(_card("앞으로 4주", "", f"<ul class='sm-list sm-tiles'>{''.join(items)}</ul>", "month.html", "1개월 전망", cls="w12"))

    # ④ 전력수요 내일
    if pk or av:
        blocks = []
        for res, label, link in ((pk, "최대전력", "power.html"), (av, "일평균", "power_avg.html")):
            if not res or not res.get("days"):
                continue
            d = res["days"][0]
            pct = (d["q50"] - d["normal"]) / d["normal"] * 100
            why = pills(P.why_items(d.get("why"), int(d["date"][5:7])))
            blocks.append(f"<a class='sm-pw' href='{link}'><span class='lb'>{label}</span><b class='sm-big'>{GW(d['q50'])}"
                          f"<small> GW</small></b><span class='q'>{GW(d['q10'])}~{GW(d['q90'])} · 평년 대비 "
                          f"<em class='{'up' if pct > 0 else 'dn'}'>{pct:+.1f}%</em></span>{why}</a>")
        extra = ""
        if pk and pk.get("days"):
            near = [x for x in pk["days"] if x["lead"] <= 7]
            top = max(near, key=lambda x: x["q50"])
            extra += f"<li>이번 주 가장 높은 날 <b>{top['label']} {GW(top['q50'])} GW</b></li>"
            reg = (pk.get("regional") or {}).get("zones")
            if reg:
                cap = reg["capital"][0]["q50"]
                tot = sum(z[0]["q50"] for z in reg.values())
                extra += (f"<li>내일 수도권 {GW(cap)} GW · 비수도권 {GW(tot - cap)} GW "
                          f"<span class='q'>(수도권 몫 {cap / tot * 100:.0f}%)</span></li>")
        if pk and pk.get("days"):
            far = [x for x in pk["days"] if x["lead"] > 14]
            if far:
                pct = (sum(x["q50"] for x in far) - sum(x["normal"] for x in far)) / sum(x["normal"] for x in far) * 100
                extra += f"<li>3~4주 뒤 최대전력 평년 대비 <b>{pct:+.1f}%</b></li>"
        lbl = pk["days"][0]["label"] if pk and pk.get("days") else ""
        parts.append(_sec("전력수요", "한국전력거래소 기준 전국 수요"))
        parts.append(_card(f"내일 {lbl}", "", f"<div class='sm-pws sm-fill'>{''.join(blocks)}</div>", "power.html", cls="w7"))
        if extra:
            parts.append(_card("이번 주와 앞으로", "", f"<ul class='sm-list sm-fill'>{extra}</ul>", "power.html", cls="w5"))

    # ⑤ 모델: 최근 성적 + 예측 방법
    parts.append(_sec("예측 모델", "얼마나 맞았는지, 어떻게 예측하는지"))
    acc = []
    for kind, label in (("peak", "최대전력"), ("avg", "일평균")):
        P._store(store, kind)
        v = store.df(f"SELECT date, actual, q50, err_pct FROM {P._p(kind)}_verification WHERE lead=1 ORDER BY date DESC LIMIT 1")
        s_ = store.df(f"SELECT AVG(ABS(err_pct)) e, COUNT(*) n FROM {P._p(kind)}_verification WHERE lead=1")
        if len(v):
            r = v.iloc[0]
            acc.append(f"<li><span class='lb'>{label} {r['date'][5:].replace('-', '.')}</span>실적 <b>{GW(r['actual'])} GW</b> · "
                       f"하루 전 예측 {GW(r['q50'])}<span class='q'>오차 {r['err_pct']:+.1f}% · 지금까지 평균 {s_['e'].iloc[0]:.1f}%</span></li>")
    dv = store.df("SELECT AVG(abs_err) e, AVG(clim_abs_err) c, COUNT(*) n FROM daily_verification "
                  "WHERE source='combined' AND region='korea' AND var='tmax' AND lead<=3")
    if len(dv) and dv["n"].iloc[0]:
        e, c = dv["e"].iloc[0], dv["c"].iloc[0]
        acc.append(f"<li><span class='lb'>최고기온 1~3일 예측</span>평균 오차 <b>{e:.1f}°C</b>"
                   f"<span class='q'>평년값으로 찍으면 {c:.1f}°C</span></li>")
    if acc:
        parts.append(_card("최근 성적", "", f"<ul class='sm-list sm-tiles'>{''.join(acc)}</ul>", "power_check.html", "실적 비교", cls="w12"))
    how = "".join(f"<li><span class='lb'>{t}</span>{x}</li>" for t, x in MODELS)
    parts.append(_card("어떻게 예측하나", "", f"<ul class='sm-list sm-tiles'>{how}</ul>", "verification.html", "정확도", cls="w12"))
    parts.append("</div>")
    return "".join(parts)


CSS = """
.sgrid{display:grid;grid-template-columns:1fr;gap:14px;margin:8px 0 18px}
@media (min-width:900px){.sgrid{grid-template-columns:repeat(12,1fr)}.sgrid>.card{grid-column:span 6}
 .sgrid>.w7{grid-column:span 7}.sgrid>.w5{grid-column:span 5}.sgrid>.w12{grid-column:1/-1}
 .sm-tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px}
 ul.sm-tiles li,ul.sm-tiles li:first-child{border:0;background:#f6f8fb;border-radius:12px;padding:10px 12px}}
.smsec{grid-column:1/-1;margin:14px 0 -4px;font-size:19px;display:flex;align-items:baseline;gap:10px}
.smsec:first-child{margin-top:0}.smsec small{font-size:13px;color:var(--quiet);font-weight:500}
ul.sm-tiles .lb{display:block;font-size:12.5px;color:var(--quiet);font-weight:600;margin-bottom:3px}ul.sm-tiles .q{display:block;font-size:12.5px}
.card.sm{margin:0;padding:14px 16px;display:flex;flex-direction:column}
.sm-fill{flex:1}ul.sm-fill{display:flex;flex-direction:column;justify-content:space-around}.smh{display:flex;justify-content:space-between;align-items:baseline;margin-bottom:6px}
.smh h3{margin:0;font-size:16px}.smh a{font-size:13px;color:var(--accent);text-decoration:none;white-space:nowrap}
.sm-now{display:flex;align-items:center;gap:12px}.sm-now span{color:var(--quiet);font-size:13.5px;display:block}
.sm-big{font-size:26px;font-weight:700;font-variant-numeric:tabular-nums}.sm-big small{font-size:14px;color:var(--quiet);font-weight:500}
.slo{color:#2f6fd0}.shi{color:#d0453a}.sm-big .slo,.sm-big .shi{display:inline;font-size:inherit;color:#2f6fd0}.sm-big .shi{color:#d0453a}
.sm-strip{display:grid;grid-template-columns:repeat(7,1fr);gap:2px;margin:10px 0 4px;text-align:center}
.sm-d span{display:block;font-size:12px;color:var(--quiet)}.sm-d b{display:block;font-size:12.5px;font-variant-numeric:tabular-nums}
.sm-d .wx{display:block;margin:0 auto}
.sm-heads,.sm-list{list-style:none;margin:8px 0 0;padding:0}.sm-heads li,.sm-list li{font-size:14px;padding:6px 0;border-top:1px solid #eef0f3}
.sm-heads li:first-child,.sm-list li:first-child{border-top:0}
.sm-t td{padding:5px 4px;font-variant-numeric:tabular-nums}.sm-t td .wx{display:block;margin:0 auto}
.sm-pws{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.sm-pw{display:block;text-decoration:none;color:inherit;background:#f6f8fb;border-radius:12px;padding:10px 12px}
.sm-pw .lb{display:block;font-size:13px;color:var(--quiet);font-weight:600}.sm-pw .q{display:block;font-size:12px}
.sm-pw em{font-style:normal;font-weight:700}.sm-pw em.up{color:#c9473b}.sm-pw em.dn{color:#2f6fd0}.sm-pw .wps{justify-content:flex-start}
.sm-chip{font-size:12.5px;padding:3px 9px;margin:2px 3px 2px 0;display:inline-block}
"""
