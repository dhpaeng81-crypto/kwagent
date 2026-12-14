"""전력수요 화면(power.html)과 엑셀. site.build 에서 부른다."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from . import power as P
from .methods import methods_block

GW = lambda x: f"{x / 1000:.1f}"  # noqa: E731


def _pct(a, b):
    return (a - b) / b * 100


# 이유 알약: 그림 + 짧은 말 + 화살표·숫자(수요에 주는 영향 %). 빨강 = 수요 ↑, 파랑 = 수요 ↓, 자세한 건 눌러 보기(title)
WHY_ICON = {"cold": "🌡️", "warm": "🌡️", "hot": "🌡️", "cool": "🌡️", "cloud": "☁️", "sun": "☀️", "adj": "⚙️", "unc": "❔"}


def pills(items: list[dict]) -> str:
    if not items:
        return ""
    out = []
    for it in items:
        up = it["pct"] > 0
        out.append(f"<span class='wp {'up' if up else 'dn'}' title='{it['tip']}'><i>{WHY_ICON[it['key']]}</i>{it['word']}"
                   f"<b>{'▲' if up else '▼'}{abs(it['pct']):.0f}</b></span>")
    return "<span class='wps'>" + "".join(out) + "</span>"


def _why(x: dict) -> str:
    return pills(P.why_items(x.get("why"), int(x["date"][5:7])))


def _why_sum(ds: list[dict]) -> dict | None:
    """여러 날의 이유를 평균."""
    ws = [x["why"] for x in ds if x.get("why")]
    if not ws:
        return None
    return {k: sum(w.get(k, 0.0) for w in ws) / len(ws) for k in ("total", "temp", "sun", "bias", "other", "dt", "dsrad")}


def _word(pct: float) -> tuple[str, str]:
    if pct >= 3:
        return "평년보다 많음", "warm"
    if pct <= -3:
        return "평년보다 적음", "cool"
    return "평년과 비슷", ""


def body(res: dict, store) -> str:
    from .site import _fold, _seg_card
    kind = res.get("kind", "peak")
    avg = kind == "avg"
    L = "일평균 전력수요" if avg else "최대전력"
    pre = P._p(kind)
    issue = res["issue"]
    days = res["days"]
    meta = res["meta"]
    y, m, d = issue.split("-")
    today = res.get("today")
    near = ([today] if today else []) + [x for x in days if x["lead"] <= 14]
    far = [x for x in days if x["lead"] > 14]
    what = ("전국 하루 평균 전력수요(전력거래소 5분 실적의 평균)" if avg else "전국 일 최대전력(전력거래소 기준)")
    parts = [f"<div class='phead'><div><h1>{L} 예측</h1><p class='meta'>{int(m)}월 {int(d)}일 발표 · 내일부터 {len(days)}일 · "
             f"{what}</p></div>"
             f"<a class='btn ghost' href='{pre}_{issue}.xlsx' download>엑셀</a></div>"]
    # 1) 한눈에
    heads = []
    w1 = [x for x in days if x["lead"] <= 7]
    if w1:
        p = _pct(sum(x["q50"] for x in w1), sum(x["normal"] for x in w1))
        word, cls = _word(p)
        ws = _why_sum(w1)
        reason = pills(P.why_items(ws, int(w1[0]["date"][5:7]), n=3)) if ws else ""
        heads.append((cls, f"이번 주 {L}는 {word} <span class='q'>(평균 {p:+.1f}%)</span>"))
        if reason:
            heads.append(("", f"이유 {reason}"))
    if near:
        top = max(near, key=lambda x: x["q50"])
        heads.append(("warm" if top["q50"] > top["normal"] * 1.03 else "",
                      f"2주 안 가장 높은 날: {top['label']} 약 {GW(top['q50'])} GW "
                      f"<span class='q'>({GW(top['q10'])}~{GW(top['q90'])})</span>"))
    if far:
        p = _pct(sum(x["q50"] for x in far), sum(x["normal"] for x in far))
        word, cls = _word(p)
        heads.append((cls, f"3~4주 뒤({far[0]['label'].split('(')[0]}~{far[-1]['label'].split('(')[0]}) {word} "
                           f"<span class='q'>({p:+.1f}%)</span>"))
    nver = max((x.get("nver", 0) for x in days), default=0)
    heads.append(("", "스스로 고치기: " + (f"1~3일 앞 채점 {nver}건 반영 중" if nver >= 10 else
                                         f"채점 {nver}건 쌓임 · 10건부터 치우침 보정 시작")))
    parts.append("<ul class='heads'>" + "".join(f"<li class='hl {c}'>{s}</li>" for c, s in heads) + "</ul>")
    # 2) 그래프(왼쪽) + 주별 요약(오른쪽)
    chart = (f"<h3 class='sec'>{L} 흐름 <span class='q'>· GW · 띠는 10~90% 범위, 점선은 평년 날씨일 때</span></h3>"
             "<div class='card chartcard'><div class='cbox'><canvas id='p-chart' aria-label='전력수요 예측'></canvas></div>"
             "<p class='note'>검은 선 = 지난 2주 실제 · 15일째부터는 날씨를 알기 어려워 범위가 넓음</p></div>")
    wk_rows = []
    for k in range(0, len(days), 7):
        w = days[k:k + 7]
        if not w:
            continue
        p = _pct(sum(x["q50"] for x in w), sum(x["normal"] for x in w))
        word, cls = _word(p)
        top = max(w, key=lambda x: x["q50"])
        wk_rows.append(f"<tr><td class='l'>{k // 7 + 1}주<span class='u'>{w[0]['label'].split('(')[0]}~</span></td>"
                       f"<td>{GW(sum(x['q50'] for x in w) / len(w))}</td><td>{GW(top['q50'])}<span class='u'>{top['label']}</span></td>"
                       f"<td class='{cls}'>{p:+.1f}%" + (pills(P.why_items(_why_sum(w), int(w[0]['date'][5:7]))) if _why_sum(w) else "") + "</td></tr>")
    weeks = ("<h3 class='sec'>주별 요약 <span class='q'>· GW</span></h3><div class='card tbl'><table class='mt pw'>"
             "<tr><th class='l'>주</th><th>평균</th><th>가장 높은 날</th><th>평년 대비</th></tr>"
             + "".join(wk_rows) + "</table><p class='note'>평년 = 같은 요일·공휴일 조건에 평년 날씨를 넣은 값</p></div>")
    parts.append(f"<div class='dgrid d st'><div class='gcol'>{chart}</div><div class='gcol'>{weeks}</div></div>")
    # 2-1) 권역별: 수도권·강원·충청·호남·경상(+제주), 수도권 vs 비수도권
    reg = res.get("regional")
    if reg:
        parts.append(regional_html(res, reg))
    # 3) 날짜별
    rows = "".join(
        f"<tr class='{'we' if x['dow'] >= 5 or x['hol'] else ''}{' td' if x.get('today') else ''}'><td class='l'>{x['label']}"
        f"{' <span class=tg>오늘</span>' if x.get('today') else ''}{' 휴일' if x['hol'] else ''}</td>"
        f"<td><b>{GW(x['q50'])}</b></td><td>{GW(x['q10'])}~{GW(x['q90'])}</td><td>{GW(x['normal'])}</td>"
        f"<td>{_pct(x['q50'], x['normal']):+.1f}%{_why(x)}</td></tr>" for x in near)
    parts.append("<h3 class='sec'>날짜별 <span class='q'>· " + ("오늘(어제 발표한 예측)과 " if today else "")
                 + "1~14일, GW</span></h3><p class='note wleg'>평년 대비 아래 = 주된 이유와 수요에 준 영향(%) · "
                 "<span class='wp up'><b>▲</b></span> 수요를 늘림 <span class='wp dn'><b>▼</b></span> 줄임 · "
                 "🌡️기온(추움·포근) ☁️흐림 ☀️맑음 ⚙️보정 ❔불확실 · 누르면 자세히</p>"
                 "<div class='card tbl'><table class='mt pw'><tr><th class='l'>날짜</th><th>예측</th><th>범위(10~90%)</th>"
                 f"<th>평년</th><th>평년 대비</th></tr>{rows}</table></div>")
    # 4) 스스로 고치기: 모델 기록 + 채점
    s = P.summary(store, kind)
    log = store.df(f"SELECT * FROM {pre}_model_log ORDER BY trained DESC LIMIT 8")
    hl = meta.get("half_life")
    scores = meta.get("scores", {})
    tiles = (f"<div class='tiles'>"
             f"<div class='tile good'><b>{meta['cv_mape']:.1f}%</b><span>최근 2년 시험 오차<br>(실제 날씨를 알 때)</span></div>"
             f"<div class='tile'><b>{meta['cv_mape_clim']:.1f}%</b><span>평년 날씨만 쓸 때<br>(날씨 예측이 없다면)</span></div>"
             f"<div class='tile'><b>{(str(int(hl)) + '년') if hl else '없음'}</b><span>최근 자료 가중(반감기)<br>재학습 때 자동 선택</span></div>"
             f"<div class='tile'><b>{meta['srad_mw']:+.0f}</b><span>일사량 1 MJ/m²당 MW<br>({'하루 평균 기준' if avg else '저녁 최대전력 기준'})</span></div></div>")
    sc_tbl = ("<table class='mt'><tr><th class='l'>반감기</th>" + "".join(
        f"<th>{(str(int(float(k))) + '년') if float(k) else '가중 없음'}</th>" for k in scores) + "</tr><tr><td class='l'>최근 2년 오차</td>"
        + "".join(f"<td{' class=pos' if float(k) == (hl or 0) else ''}>{v:.2f}%</td>" for k, v in scores.items())
        + "</tr></table>")
    if s.empty:
        ver = "<div class='card empty'><b>채점 대기</b><p>실적이 나오는 대로 매일 채점합니다.</p></div>"
    else:
        trs = "".join(
            f"<tr><td class='l'>{r.bin}</td><td>{int(r.n)}</td><td>{r.mape:.2f}%</td><td>{r.bias:+.2f}%</td>"
            f"<td>{'-' if pd.isna(r.model_mape) else f'{r.model_mape:.2f}%'}</td>"
            f"<td>{'-' if pd.isna(r.model_mape) else f'{max(r.mape - r.model_mape, 0):.2f}%p'}</td>"
            f"<td>{r.cover * 100:.0f}%</td><td>{r.normal_mape:.2f}%</td></tr>" for r in s.itertuples())
        corr = []
        for a, b, lb in P.LEAD_BINS:
            bias, spread, n = P.correction(store, a, kind=kind)
            corr.append(f"<td>{'×%.3f' % bias if n >= 10 else '대기'}<span class='u'>범위 ×{spread:.2f}</span></td>"
                        if n >= 10 else "<td>대기<span class='u'>" + f"{n}건</span></td>")
        ver = ("<div class='card tbl'><table class='mt pw'><tr><th class='l'>예보일</th><th>건수</th><th>평균 오차</th>"
               "<th>치우침</th><th>모델 탓</th><th>날씨 예측 탓</th><th>범위 적중</th><th>평년 수요로 찍기</th></tr>"
               f"{trs}</table><p class='note'>치우침 −면 실제보다 낮게 예측 · '모델 탓' = 실제 날씨(ERA5)를 넣었을 때의 오차, "
               "나머지가 날씨 예측 탓 · 범위 적중은 80%가 이상적</p>"
               "<table class='mt pw'><tr><th class='l'>지금 적용 중인 보정</th>"
               + "".join(f"<th>{lb}</th>" for *_, lb in P.LEAD_BINS) + f"</tr><tr><td class='l'>치우침·범위</td>{''.join(corr)}</tr></table></div>")
    logrows = "".join(f"<tr><td class='l'>{r.trained}</td><td>{r.data_end}</td>"
                      f"<td>{(str(int(r.half_life)) + '년') if r.half_life else '없음'}</td><td>{r.cv_mape:.2f}%</td>"
                      f"<td>{r.srad_mw:+.0f}</td></tr>" for r in log.itertuples())
    model_html = (tiles + _fold("반감기별 성적(재학습 때 가장 좋은 것을 고름)", sc_tbl)
                  + _fold("모델 기록(재학습할 때마다)", "<table class='mt'><tr><th class='l'>학습</th><th>자료 끝</th>"
                          "<th>반감기</th><th>시험 오차</th><th>일사량 효과</th></tr>" + logrows + "</table>"))
    parts.append("<div class='dgrid eq st'><div class='gcol'><h3 class='sec'>스스로 고치기 · 채점 <span class='q'>· 지난 예측을 실제와 비교</span></h3>"
                 f"{ver}</div><div class='gcol'><h3 class='sec'>모델 상태 <span class='q'>· {meta['trained']} 학습, 자료 {meta['data_end']}까지</span></h3>"
                 f"<div class='card'>{model_html}</div></div></div>")
    parts.append(methods_block("power_avg" if avg else "power"))
    data = {"days": [{k: x[k] for k in ("date", "label", "lead", "q10", "q50", "q90", "normal")}
                     for x in ([today] if today else []) + days],
            "recent": res.get("recent", [])}
    if reg:
        from .power_regional import CAP
        zs = reg["zones"]
        data["capital"] = [sum(zs[z][i]["q50"] for z in CAP) for i in range(len(days))]
        data["noncap"] = [sum(zs[z][i]["q50"] for z in zs if z not in CAP) for i in range(len(days))]
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    parts.append(f'<script id="pdata" type="application/json">{blob}</script>'
                 '<script src="chart.umd.min.js"></script><script src="power.js"></script>')
    return "".join(parts)


CSS = """
table.mt.pw td{font-variant-numeric:tabular-nums}table.mt.pw td .u,table.mt.pw td.l .u{display:block;font-size:11px;color:var(--quiet)}
table.mt.pw tr.we td{color:#9aa3ac}table.mt.pw td.warm{color:#c9473b;font-weight:600}table.mt.pw td.cool{color:#2f6fd0;font-weight:600}
"""


def regional_html(res: dict, reg: dict) -> str:
    from .power import ZONE_LABEL
    from .power_regional import CAP, ZONES
    from .site import _fold, _seg_card
    days = res["days"]
    zs = reg["zones"]
    n = len(days)
    spans = [("1주", 0, min(7, n)), ("2주", 7, min(14, n)), ("3~4주", 14, n)]

    def avg(z, a, b):
        v = [zs[z][i]["q50"] for i in range(a, b)]
        return sum(v) / len(v) if v else float("nan")

    def top(z, a, b):
        return max((zs[z][i]["q50"] for i in range(a, b)), default=float("nan"))

    rows = []
    for z in ZONES:
        sh = sum(zs[z][i]["share"] for i in range(min(7, n))) / max(min(7, n), 1)
        rows.append(f"<tr><td class='l'>{ZONE_LABEL[z]}</td><td>{sh * 100:.1f}%</td>"
                    + "".join(f"<td>{GW(avg(z, a, b))}</td>" for _, a, b in spans if b > a)
                    + f"<td>{GW(top(z, 0, min(14, n)))}</td></tr>")
    head = ("<tr><th class='l'>권역</th><th>몫</th>" + "".join(f"<th>{lb} 평균</th>" for lb, a, b in spans if b > a)
            + "<th>2주 최고</th></tr>")
    t_zone = (f"<table class='mt pw'>{head}{''.join(rows)}</table>"
              f"<p class='note'>GW · {'하루 전체 사용량' if res.get('kind') == 'avg' else '전국 최대전력 시각'}의 권역별 몫 · 몫은 이번 주 평균(계절·요일·권역 날씨로 날마다 조금씩 바뀜)</p>")
    cap = [sum(zs[z][i]["q50"] for z in CAP) for i in range(n)]
    non = [sum(zs[z][i]["q50"] for z in zs if z not in CAP) for i in range(n)]
    r2 = []
    for lb, a, b in spans:
        if b <= a:
            continue
        c, o = sum(cap[a:b]) / (b - a), sum(non[a:b]) / (b - a)
        r2.append(f"<tr><td class='l'>{lb}</td><td>{GW(c)}</td><td>{GW(o)}</td><td>{c / (c + o) * 100:.1f}%</td></tr>")
    t_cap = ("<div class='cbox m'><canvas id='p-cap' aria-label='수도권과 비수도권'></canvas></div>"
             "<table class='mt pw'><tr><th class='l'>기간</th><th>수도권</th><th>비수도권</th><th>수도권 몫</th></tr>"
             + "".join(r2) + "</table>")
    sc = reg["meta"].get("scores", {})
    srows = "".join(f"<tr><td class='l'>{ZONE_LABEL[z]}</td><td>{v['model_pp']:.2f}%p</td><td>{v['flat_pp']:.2f}%p</td></tr>"
                    for z, v in sc.items() if v.get("model_pp") is not None)
    how = (f"<p>한전 지역본부별 시간별 사용량(원격검침, {reg['meta']['data_end'][:4]}년까지 {reg['meta']['days']}일)에서 날마다 "
           f"'{'하루 전체 사용량' if res.get('kind') == 'avg' else '전국 최대전력 시각'}'의 권역 몫을 구해 학습했습니다. 몫 = 최근 1년 평균 × 계절·요일·권역 날씨에 따른 배율. "
           "권역 실적은 1년에 한 번 공개되어, 새 파일이 나오면(매달 확인) 지난 추정을 채점하고 다시 학습합니다.</p>"
           "<table class='mt'><tr><th class='l'>권역</th><th>몫 오차(모델)</th><th>몫 오차(고정 몫)</th></tr>"
           f"{srows}</table><p class='note'>한 해씩 빼고 학습해 맞혀 본 평균 오차 · 낮을수록 정확</p>")
    return ("<h3 class='sec'>권역별 수요 <span class='q'>· 추정치, 권역 몫 × 전국 예측</span></h3>"
            + _seg_card([("zone", "권역별", "", t_zone), ("cap", "수도권 · 비수도권", "", t_cap)])
            + _fold("권역별은 어떻게 나누나요", how))


def to_excel(res: dict, path: Path) -> Path:
    df = pd.DataFrame([{"날짜": x["date"], "예보일(일 뒤)": x["lead"], ("예측 일평균(MW)" if res.get("kind") == "avg" else "예측 최대전력(MW)"): round(x["q50"]),
                        "범위 10%": round(x["q10"]), "범위 90%": round(x["q90"]), "평년 날씨일 때(MW)": round(x["normal"]),
                        "평년 대비(%)": round(_pct(x["q50"], x["normal"]), 2), "치우침 보정": round(x["bias"], 4),
                        "범위 보정": round(x["spread"], 3)} for x in res["days"]])
    with pd.ExcelWriter(path) as w:
        df.to_excel(w, sheet_name="전력수요 예측", index=False)
        reg = res.get("regional")
        if reg:
            from .power import ZONE_LABEL
            rows = []
            for z, vs in reg["zones"].items():
                for v in vs:
                    rows.append({"날짜": v["date"], "권역": ZONE_LABEL[z], "몫(%)": round(v["share"] * 100, 2),
                                 "예측(MW)": round(v["q50"]), "범위 10%": round(v["q10"]), "범위 90%": round(v["q90"])})
            pd.DataFrame(rows).to_excel(w, sheet_name="권역별", index=False)
        pd.DataFrame([{"항목": k, "값": json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v}
                      for k, v in res["meta"].items() if k != "feats"]).to_excel(w, sheet_name="모델", index=False)
    return path


# ---------------------------------------------------------------- 실적 비교(예측 vs 실적, 백테스트) — 2026-12-02 사용자 요청
MONTHS = "1 2 3 4 5 6 7 8 9 10 11 12".split()


def _ops(store, kind: str) -> pd.DataFrame:
    """매일 낸 예측의 채점 기록(1·3·7일 앞)을 날짜별로 펼침."""
    P._store(store, kind)
    v = store.df(f"SELECT date, lead, actual, q10, q50, q90, in_band, err_pct FROM {P._p(kind)}_verification ORDER BY date")
    return v


def _lead_panel(kind: str, L: str, bt: dict, v: pd.DataFrame) -> str:
    """예보일별 백테스트(2026-12-15 사용자 요청): 하루 전·7일 전·14일 전에 예측했다면의 평균 오차."""
    from .site import _fold
    ys = {y: r for y, r in bt["years"].items() if "mape7" in r}
    if not ys:
        return ""
    y0 = max(ys)
    r0 = ys[y0]
    sk = bt.get("leads", {})
    tiles = ("<div class='tiles'>"
             f"<div class='tile'><b>{r0['mape']:.1f}%</b><span>하루 전<br>(날씨 거의 정확)</span></div>"
             f"<div class='tile'><b>{r0['mape7']:.1f}%</b><span>7일 전</span></div>"
             f"<div class='tile'><b>{r0['mape14']:.1f}%</b><span>14일 전</span></div>"
             f"<div class='tile'><b>{r0['mape_clim']:.1f}%</b><span>날씨 예측 없이<br>(평년 날씨)</span></div></div>")
    ops = []
    for lead in (7, 14):
        g = v[v["lead"] == lead] if not v.empty else v
        if len(g):
            ops.append(f"{lead}일 전 예측 {len(g)}건 평균 오차 <b>{g['err_pct'].abs().mean():.1f}%</b>")
    ops_line = (f"<p class='note'>실제 운영 기록(매일 낸 예측, 아직 짧음): {' · '.join(ops)}</p>" if ops else "")
    rows = "".join(f"<tr><td class='l'>{y}{' (진행 중)' if y == max(bt['years']) else ''}</td><td><b>{r['mape']:.2f}%</b></td>"
                   f"<td>{r['mape7']:.2f}%</td><td>{r['mape14']:.2f}%</td><td>{r['mape_clim']:.2f}%</td>"
                   f"<td>{r['within2']:.0f}% · {r['within2_7']:.0f}% · {r['within2_14']:.0f}%</td></tr>" for y, r in ys.items())
    table = ("<table class='mt pw'><tr><th class='l'>해</th><th>하루 전</th><th>7일 전</th><th>14일 전</th><th>평년 날씨</th>"
             "<th>±2% 안<span class='u'>하루·7일·14일</span></th></tr>" + rows + "</table>")
    kt = lambda L_, g: (sk.get(str(L_)) or sk.get(L_) or {}).get(g, {})  # noqa: E731
    how = ("각 해를 그 해 이전 자료로만 학습한 모델로 맞혀 봤습니다. 7일·14일 앞 예측의 날씨는 실제 날씨에 그 예보일만큼의 "
           "날씨 예측 오차를 섞어 만들었고(10번 돌린 평균), 오차 크기는 '평년값으로 찍을 때 오차'의 "
           f"기온 {kt(7, 't').get('k', 0) * 100:.0f}%·일사량 {kt(7, 's').get('k', 0) * 100:.0f}%(7일 전), "
           f"기온 {kt(14, 't').get('k', 0) * 100:.0f}%·일사량 {kt(14, 's').get('k', 0) * 100:.0f}%(14일 전)로 잡았습니다 — "
           "기상 예측 일반 성적에서 출발해 우리 기상예측 채점이 쌓일수록 그 값으로 옮겨 갑니다. "
           "전력 모델의 기준값(한 달 전까지 1년 평균)은 30일 앞까지 이미 아는 값이라 예보일에 따라 달라지는 건 날씨뿐입니다.")
    return (f"<h3 class='sec'>예보일별 백테스트 <span class='q'>· {L}, 하루 전 · 7일 전 · 14일 전에 예측했다면</span></h3>"
            + tiles + f"<p class='note'>{y0}년{' (진행 중)' if y0 == max(bt['years']) else ''} 평균 오차 · 날짜가 멀수록 날씨 예측이 "
            "흐려져 오차가 커지고, 14일 전쯤이면 평년 날씨로 찍는 것에 가까워집니다.</p>" + ops_line
            + f"<div class='card chartcard'><div class='cbox'><canvas id='c-lead-{kind}' aria-label='{L} 예보일별 오차'></canvas></div>"
            "<p class='note'>해마다 평균 오차(%) · 낮을수록 좋음</p></div>"
            + _fold("해마다 표와 계산 방법", table + f"<p class='note'>{how}</p>"))


def check_body(cfg, store) -> str:
    from .site import _fold
    parts = ["<div class='phead'><div><h1>예측과 실적 비교</h1><p class='meta'>전력거래소 실적과 맞춰 본 기록 · "
             "매일 낸 예측의 성적과 과거 백테스트</p></div>"
             "<a class='btn ghost' href='power_check.xlsx' download>엑셀</a></div>",
             "<div class='rtabs ktabs' role='tablist'><button type='button' data-k='peak' class='on'>최대전력</button>"
             "<button type='button' data-k='avg'>일평균</button></div>"]
    data = {}
    for kind in P.KINDS:
        L = P.KINDS[kind]["label"]
        v = _ops(store, kind)
        bt_path = P.backtest_path(cfg, kind)
        bt = json.loads(bt_path.read_text(encoding="utf-8")) if bt_path.exists() else None
        sec = [f"<section class='ksec' data-kind='{kind}'{'' if kind == 'peak' else ' hidden'}>"]
        # 1) 운영 기록
        sec.append(f"<h3 class='sec'>매일 낸 예측 vs 실적 <span class='q'>· {L}, 11월 24일 시작</span></h3>")
        if v.empty:
            sec.append("<div class='card empty'><b>아직 채점 전</b><p>실적이 나오는 대로 매일 쌓입니다.</p></div>")
        else:
            d1 = v[v["lead"] == 1]
            near = v[v["lead"] <= 3]
            tiles = (f"<div class='tiles'><div class='tile'><b>{len(d1)}일</b><span>하루 전 예측 채점</span></div>"
                     f"<div class='tile'><b>{d1['err_pct'].abs().mean():.1f}%</b><span>하루 전 예측 평균 오차</span></div>"
                     f"<div class='tile'><b>{near['err_pct'].mean():+.1f}%</b><span>치우침(1~3일 앞)<br>− 면 낮게 예측</span></div>"
                     f"<div class='tile'><b>{near['in_band'].mean() * 100:.0f}%</b><span>범위(10~90%) 안에 든 비율<br>80%가 이상적</span></div></div>"
                     if len(d1) else "")
            rows = []
            for date, g in v.groupby("date"):
                a = g["actual"].iloc[0]
                cell = {int(r.lead): r for r in g.itertuples()}
                def c(lead):
                    r = cell.get(lead)
                    return "<td>-</td>" if r is None else (f"<td>{GW(r.q50)}<span class='u'>{r.err_pct:+.1f}%</span></td>")
                r1 = cell.get(1)
                rows.append(f"<tr><td class='l'>{date[5:].replace('-', '.')}</td><td><b>{GW(a)}</b></td>{c(1)}{c(3)}{c(7)}"
                            f"<td>{'-' if r1 is None else ('○' if r1.in_band else '×')}</td></tr>")
            table = ("<table class='mt pw'><tr><th class='l'>날짜</th><th>실적</th><th>하루 전</th><th>3일 전</th><th>7일 전</th>"
                     "<th>범위 안</th></tr>" + "".join(reversed(rows)) + "</table>"
                     "<p class='note'>GW · 아래 작은 숫자는 실적 대비 오차 · '하루 전' = 전날 아침에 낸 예측</p>")
            sec.append(tiles + f"<div class='card chartcard'><div class='cbox'><canvas id='c-ops-{kind}' "
                       f"aria-label='{L} 예측과 실적'></canvas></div><p class='note'>검은 선 = 실적 · 파란 선 = 하루 전 예측 · "
                       "띠 = 하루 전 예측의 10~90% 범위</p></div>" + _fold("날짜별 표", table))
            data.setdefault(kind, {})["ops"] = [
                {"date": r.date, "actual": r.actual, "q10": r.q10, "q50": r.q50, "q90": r.q90} for r in d1.itertuples()]
        # 2) 백테스트
        sec.append(f"<h3 class='sec'>과거 백테스트 <span class='q'>· {L}, 해마다 그 해 이전 자료로만 학습해 맞혀 봄</span></h3>")
        if not bt or not bt.get("years"):
            sec.append("<div class='card empty'><b>백테스트 준비 중</b><p>다음 재학습 때 만들어집니다.</p></div>")
        else:
            ys = bt["years"]
            yrows = "".join(f"<tr><td class='l'>{y}{' (11월까지)' if y == max(ys) else ''}</td><td><b>{r['mape']:.2f}%</b></td>"
                            f"<td>{r['mape_clim']:.2f}%</td><td>{r['bias']:+.2f}%</td><td>{r['within2']:.0f}%</td></tr>"
                            for y, r in ys.items())
            ytable = ("<table class='mt pw'><tr><th class='l'>해</th><th>평균 오차<span class='u'>실제 날씨</span></th>"
                      "<th>평균 오차<span class='u'>평년 날씨</span></th><th>치우침</th><th>±2% 안</th></tr>" + yrows + "</table>")
            mon = bt.get("monthly", {})
            hy = sorted({k[:4] for k in mon})
            mrows = "".join("<tr><td class='l'>" + y + "</td>" + "".join(
                (lambda e: "<td>-</td>" if e is None else
                 f"<td style='background:color-mix(in srgb,#c9473b {min(70, max(0, (e - 1) * 18)):.0f}%,white)'>{e:.1f}</td>")
                (mon.get(f"{y}-{int(m):02d}")) for m in MONTHS) + "</tr>" for y in hy)
            mtable = ("<table class='mt pw mheat'><tr><th class='l'>해</th>" + "".join(f"<th>{m}월</th>" for m in MONTHS)
                      + "</tr>" + mrows + "</table><p class='note'>월별 평균 오차(%) · 진할수록 오차가 큼</p>")
            years_btn = "".join(f"<button type='button' data-y='{y}'{' class=on' if y == max(ys) else ''}>{y}</button>" for y in ys)
            sec.append("<div class='dgrid eq st'><div class='gcol'><div class='card'>" + ytable
                       + "<p class='note'>실제 날씨를 넣은 결과라 실제 예측(날씨 예측 오차 포함)보다 조금 좋게 나옵니다. "
                       "'평년 날씨'는 날씨 예측이 없을 때의 성적 — 두 값의 차이가 날씨 정보의 몫입니다.</p></div></div>"
                       "<div class='gcol'><div class='card'>" + mtable + "</div></div></div>"
                       f"<div class='card chartcard'><div class='seg ysel' data-kind='{kind}'>{years_btn}</div>"
                       f"<div class='cbox'><canvas id='c-bt-{kind}' aria-label='{L} 백테스트'></canvas></div>"
                       "<p class='note'>검은 선 = 실적 · 파란 선 = 백테스트 예측(실제 날씨) · 회색 점선 = 평년 날씨로 예측 · "
                       "7일 전·14일 전 선은 범례를 눌러 켜기</p></div>")
            data.setdefault(kind, {})["bt"] = bt["daily"]
            sec.append(_lead_panel(kind, L, bt, v))
            if any("mape7" in r for r in ys.values()):
                data[kind]["lead"] = {y: [r["mape"], r.get("mape7"), r.get("mape14"), r["mape_clim"]] for y, r in ys.items()}
        sec.append("</section>")
        parts.append("".join(sec))
    parts.append(methods_block("power"))
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    parts.append(f'<script id="cdata" type="application/json">{blob}</script>'
                 '<script src="chart.umd.min.js"></script><script src="power_check.js"></script>')
    return "".join(parts)


def check_excel(cfg, store, path: Path) -> Path:
    with pd.ExcelWriter(path) as w:
        pd.DataFrame({"안내": ["전력수요 예측과 실적 비교 기록 · 시트별로 채점(매일 낸 예측)과 백테스트(과거 맞혀 보기)"]}
                     ).to_excel(w, sheet_name="설명", index=False)
        for kind in P.KINDS:
            L = P.KINDS[kind]["label"]
            v = _ops(store, kind)
            if not v.empty:
                v.rename(columns={"date": "날짜", "lead": "예보일(일 전)", "actual": "실적(MW)", "q50": "예측(MW)",
                                  "q10": "범위 10%", "q90": "범위 90%", "in_band": "범위 안", "err_pct": "오차(%)"}
                         ).to_excel(w, sheet_name=f"{L} 채점", index=False)
            bp = P.backtest_path(cfg, kind)
            if bp.exists():
                bt = json.loads(bp.read_text(encoding="utf-8"))
                cols = ["날짜", "실적(MW)", "백테스트 예측(MW)", "평년 날씨 예측(MW)", "7일 전 예측(MW)", "14일 전 예측(MW)"]
                pd.DataFrame(bt["daily"], columns=cols[:len(bt["daily"][0])] if bt["daily"] else cols
                             ).to_excel(w, sheet_name=f"{L} 백테스트", index=False)
    return path
