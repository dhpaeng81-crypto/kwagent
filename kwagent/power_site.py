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
        heads.append((cls, f"이번 주 {L}는 {word} <span class='q'>(평균 {p:+.1f}%)</span>"))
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
                       f"<td class='{cls}'>{p:+.1f}%</td></tr>")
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
        f"<td>{_pct(x['q50'], x['normal']):+.1f}%</td></tr>" for x in near)
    parts.append("<h3 class='sec'>날짜별 <span class='q'>· " + ("오늘(어제 발표한 예측)과 " if today else "")
                 + "1~14일, GW</span></h3>"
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
