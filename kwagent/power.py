"""전력수요(일 최대전력) 예측 — 기상예측을 활용한 1~4주 전망과 스스로 고치는 채점 루프 (2026-11-29 사용자 요청).

정답 자료: 전력거래소 전력통계정보시스템(EPSIS) '전력수급실적'의 일별 최대전력(MW).
  = 전력시장 발전기가 전력망으로 보낸 전기(발전단). 자가용 태양광·한전 직접계약(PPA) 소규모 태양광 등
    '시장 밖' 발전은 빠져 있어서, 맑은 날 낮에는 그만큼 수요가 작게 잡힌다.
날씨: ERA5(학습)·일별 앙상블 예측(예측) 의 권역 평균을 지역별 전력 사용량 비중으로 묶은 '전국 전력가중 날씨'.

모델: 수요 수준(30일 전까지의 365일 평균 최대전력)에 대한 비율을 기온·일사량·운량·요일·공휴일·계절로 학습.
  - 일사량 × 태양광 보급량(시장 밖 태양광이 늘수록 맑은 날 수요 감소가 커짐)
  - 최근 자료 가중(반감기). 반감기는 재학습 때마다 최근 2년 성적으로 다시 고른다.
  - 예측 범위: 날씨 예측의 퍼짐(10/50/90%)으로 수백 개 날씨 경우를 만들어 넣고, 모델 자체 오차(교차검증 잔차)를 더함.

스스로 고치기(매일):
  1) 채점: 어제까지의 실제 최대전력으로 지난 예측(모든 예보일)을 채점 → power_verification
  2) 원인 나누기: ERA5(실제 날씨)가 나오면 같은 모델로 다시 계산해 '날씨 예측 오차'와 '수요 모델 오차'를 분리
  3) 치우침 보정: 예보일 구간별 최근 60건의 실제/예측 비율 중앙값 → 다음 예측에 곱함(10건 이상부터)
  4) 범위 보정: 10~90% 범위 적중률이 80%가 되도록 범위 폭을 늘리거나 줄임(15건 이상부터)
  5) 재학습: 7일마다 새 실적을 넣어 다시 학습, 반감기 재선택, 결과를 power_model_log 에 남김
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .calendar import today_kst

log = logging.getLogger(__name__)

EPSIS_PAGE = "https://epsis.kpx.or.kr/epsisnew/selectEkgeEpsMepChart.do?menuId=030100"
EPSIS_AJAX = "https://epsis.kpx.or.kr/epsisnew/selectEkgeEpsMep.ajax"
UA = "Mozilla/5.0 (X11; Linux x86_64) kwagent-power"
# 권역별 전력 비중: 한전 지역본부별 시간별 사용량에서 '전국 최대전력 시각'의 최근 1년(2024) 평균 몫. 제주(1.1%)는 날씨 가중에서 뺌
ZONE_W = {"capital": 0.407, "gangwon": 0.030, "chungcheong": 0.165, "honam": 0.124, "yeongnam": 0.262}
ZONE_LABEL = {"capital": "수도권", "gangwon": "강원권", "chungcheong": "충청권", "honam": "호남권", "yeongnam": "경상권",
              "jeju": "제주"}
# 옛 일별 예측(2026-11-29 이전)은 중부(central)=수도권+강원+충청 하나로만 있음
LEGACY = {"central": ("capital", "gangwon", "chungcheong")}
WX = ("temp", "tmax", "tmin", "cloud", "srad")
# 전국 태양광 설비용량(GW, 연말 대략값) — 시장 밖 태양광 비중 추세의 대용값. 이후는 연 +2.5GW 로 늘림
SOLAR_GW = {2009: 0.5, 2010: 0.65, 2011: 0.73, 2012: 1.0, 2013: 1.5, 2014: 2.4, 2015: 3.6, 2016: 4.5,
            2017: 5.8, 2018: 7.9, 2019: 11.0, 2020: 15.4, 2021: 19.9, 2022: 23.0, 2023: 26.5, 2024: 29.5,
            2025: 32.0}
HALF_LIVES = (2.0, 4.0, 8.0, 0.0)          # 년, 0 = 가중 없음
LEAD_BINS = ((1, 3, "1~3일"), (4, 7, "4~7일"), (8, 14, "8~14일"), (15, 28, "15~28일"))
FEATS = ["temp", "tmax", "tmin", "cloud", "srad", "srad_x", "t_3d", "dow", "hol", "lunar", "doy"]
WEEKDAY = "월화수목금토일"

SCHEMA = """
CREATE TABLE IF NOT EXISTS {p}_forecasts(
  issue TEXT, date TEXT, lead INT, q10 REAL, q50 REAL, q90 REAL, med_raw REAL, normal REAL,
  bias REAL, spread REAL, base REAL, model TEXT,
  PRIMARY KEY(issue, date));
CREATE TABLE IF NOT EXISTS {p}_verification(
  issue TEXT, date TEXT, lead INT, actual REAL, q50 REAL, med_raw REAL, q10 REAL, q90 REAL,
  err_pct REAL, abs_pct REAL, in_band INT, perfect REAL, model_pct REAL, normal_abs_pct REAL,
  PRIMARY KEY(issue, date));
CREATE TABLE IF NOT EXISTS {p}_model_log(
  trained TEXT PRIMARY KEY, data_end TEXT, half_life REAL, cv_mape REAL, cv_mape_clim REAL,
  srad_mw REAL, n INT, note TEXT);
"""


# 예측 대상: 일 최대전력(peak, 2006~) · 일평균 전력수요(avg, EPSIS 5분 실적의 하루 평균, 2016-06~)
KINDS = {"peak": {"prefix": "power", "label": "최대전력", "file": "epsis_daily.csv", "col": "peak_mw"},
         "avg": {"prefix": "power_avg", "label": "일평균 전력수요", "file": "epsis_avg.csv", "col": "avg_mw"}}


def _p(kind: str) -> str:
    return KINDS[kind]["prefix"]


def _store(store, kind: str = "peak"):
    store.con.executescript(SCHEMA.format(p=_p(kind)))
    return store


def load_actual(cfg, kind: str = "peak") -> pd.DataFrame:
    """실적 → date, peak_mw(= 예측 대상 값; 일평균이면 일평균 MW)."""
    f = actuals_path(cfg).parent / KINDS[kind]["file"]
    if not f.exists():
        return pd.DataFrame(columns=["date", "peak_mw"])
    d = pd.read_csv(f)
    if kind != "peak":
        d = d.rename(columns={KINDS[kind]["col"]: "peak_mw"})
    return d


# ---------------------------------------------------------------- 실적 수집 (EPSIS)
_ROW = re.compile(r'c1 = textFormmat\("([^"]*)".*?c3 = textFormmat\("([^"]*)".*?c4 = textFormmat\("([^"]*)".*?'
                  r'c7 = textFormmat\("([^"]*)".*?c8 = \("([^"]*)".*?'
                  r'"year":"(\d+)",\s*"month":"(\d+)",\s*"day":"(\d+)"', re.S)


def parse_epsis(text: str) -> pd.DataFrame:
    rows = []
    for cap, sup, peak, ptime, mn, y, m, d in _ROW.findall(text):
        rows.append({"date": f"{y}-{m}-{d}", "peak_mw": float(peak), "capacity_mw": float(cap),
                     "supply_mw": float(sup), "peak_hour": int(ptime[11:13]) if len(ptime) >= 13 else None,
                     "min_mw": float(mn) or None})
    return pd.DataFrame(rows)


def fetch_epsis(start: date, end: date, timeout: int = 90) -> pd.DataFrame:
    import requests
    s = requests.Session()
    s.headers["User-Agent"] = UA
    s.get(EPSIS_PAGE, timeout=timeout)
    out = []
    for y in range(start.year, end.year + 1):
        a = max(start, date(y, 1, 1))
        b = min(end, date(y, 12, 31))
        for k in range(4):
            try:
                r = s.post(EPSIS_AJAX, data={"beginDate": f"{a:%Y%m%d}", "endDate": f"{b:%Y%m%d}",
                                             "selYear": "", "selMonth": ""}, timeout=timeout)
                df = parse_epsis(r.text)
                if not df.empty:
                    out.append(df)
                    break
            except Exception as e:     # noqa: BLE001
                log.warning("EPSIS %s 재시도 %d: %s", y, k + 1, e)
            time.sleep(3)
        time.sleep(1)
    if not out:
        return pd.DataFrame(columns=["date", "peak_mw"])
    df = pd.concat(out).drop_duplicates("date", keep="last").sort_values("date")
    return df[(df["date"] >= str(start)) & (df["date"] <= str(end))]


def actuals_path(cfg) -> Path:
    p = cfg.root / "data" / "power"
    p.mkdir(parents=True, exist_ok=True)
    return p / "epsis_daily.csv"


def update_actuals(cfg, offline: bool = False) -> pd.DataFrame:
    """data/power/epsis_daily.csv 를 어제까지 이어 받음(최근 14일은 잠정치가 바뀔 수 있어 다시 받음)."""
    path = actuals_path(cfg)
    old = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=["date", "peak_mw"])
    if offline:
        return old
    end = today_kst() - timedelta(days=1)
    start = date(2005, 1, 1) if old.empty else date.fromisoformat(old["date"].max()) - timedelta(days=14)
    new = fetch_epsis(start, end)
    df = pd.concat([old, new]).drop_duplicates("date", keep="last").sort_values("date")
    df.to_csv(path, index=False)
    log.info("EPSIS 실적 %d일 (마지막 %s, 이번에 %d일 받음)", len(df), df["date"].max(), len(new))
    return df


EPSIS_REAL_PAGE = "https://epsis.kpx.or.kr/epsisnew/selectEkgeEpsMepRealChart.do?menuId=030300"
EPSIS_REAL_AJAX = "https://epsis.kpx.or.kr/epsisnew/selectEkgeEpsMepRealGridAjax.ajax"
_REAL = re.compile(r'c2 = textFormmat\("([0-9.]+)"')


def fetch_avg_day(session, d: date) -> dict | None:
    """EPSIS 실시간 전력수급(5분 간격 현재부하) 하루치 → 일평균·최소·최대. 2016-06 무렵부터 있음."""
    r = session.post(EPSIS_REAL_AJAX, data={"beginDate": f"{d:%Y%m%d}", "endDate": f"{d:%Y%m%d}", "editYn": "N"},
                     timeout=60)
    v = [float(x) for x in _REAL.findall(r.text) if float(x) > 0]
    if len(v) < 200:                 # 하루 288개 중 대부분이 있어야 평균으로 씀
        return None
    return {"date": f"{d}", "avg_mw": round(sum(v) / len(v), 1), "min_mw": min(v), "max_mw": max(v), "n": len(v)}


def update_avg(cfg, offline: bool = False, max_days: int = 400) -> pd.DataFrame:
    """data/power/epsis_avg.csv 를 어제까지 이어 받음(최근 7일은 다시 받음)."""
    import requests
    path = actuals_path(cfg).parent / KINDS["avg"]["file"]
    old = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=["date", "avg_mw", "min_mw", "max_mw", "n"])
    if offline:
        return old
    end = today_kst() - timedelta(days=1)
    start = date(2016, 6, 1) if old.empty else date.fromisoformat(old["date"].max()) - timedelta(days=7)
    start = max(start, end - timedelta(days=max_days))
    s = requests.Session()
    s.headers["User-Agent"] = UA
    try:
        s.get(EPSIS_REAL_PAGE, timeout=60)
    except Exception as e:      # noqa: BLE001
        log.warning("EPSIS 실시간 페이지 접속 실패: %s", e)
        return old
    rows, d = [], start
    while d <= end:
        for k in range(3):
            try:
                x = fetch_avg_day(s, d)
                if x:
                    rows.append(x)
                break
            except Exception as e:      # noqa: BLE001
                log.warning("EPSIS 일평균 %s 재시도 %d: %s", d, k + 1, e)
                time.sleep(3)
        time.sleep(0.4)
        d += timedelta(days=1)
    df = pd.concat([old, pd.DataFrame(rows)]).drop_duplicates("date", keep="last").sort_values("date")
    df.to_csv(path, index=False)
    log.info("EPSIS 일평균 %d일 (마지막 %s, 이번에 %d일)", len(df), df["date"].max() if len(df) else "-", len(rows))
    return df


# ---------------------------------------------------------------- 특징
def solar_gw(d) -> np.ndarray:
    d = pd.to_datetime(pd.Series(d))
    yrs = np.array(sorted(SOLAR_GW))
    caps = np.array([SOLAR_GW[y] for y in yrs])
    t = d.dt.year + (d.dt.dayofyear - 1) / 365.0 - 1.0     # 연말값 → 그해 1월 1일엔 전년 말 값
    last = yrs[-1]
    ext = caps[-1] + 2.5 * np.clip(t.to_numpy() - last, 0, None)
    return np.where(t.to_numpy() > last, ext, np.interp(t.to_numpy(), yrs, caps))


def _holidays():
    import holidays
    return holidays.KR(years=range(2004, today_kst().year + 3))


def calendar_feats(dates) -> pd.DataFrame:
    kr = _holidays()
    lunar = [d for d, n in kr.items() if ("설날" in n or "추석" in n)]
    idx = pd.to_datetime(pd.Series(dates))
    dd = idx.dt.date
    return pd.DataFrame({
        "dow": idx.dt.dayofweek.to_numpy(),
        "hol": [int(x in kr) for x in dd],
        "lunar": [int(any(abs((x - y).days) <= 2 for y in lunar)) for x in dd],
        "doy": idx.dt.dayofyear.to_numpy(),
    }, index=idx.to_numpy())


def zone_weather_obs(cfg) -> pd.DataFrame:
    """ERA5 지점 → 권역 평균 → 전력 비중 가중 전국 날씨 (일별)."""
    from .regions import points_for
    era = cfg.path("era5")
    frames = []
    for zone in ZONE_W:
        names = {p.stn for p in points_for(zone)}
        z = []
        for stn in names:
            f = era / f"era5_{stn}.csv.gz"
            if f.exists():
                d = pd.read_csv(f, parse_dates=["date"])
                z.append(d[d["member"] == -1][["date", *WX]])
        if z:
            frames.append(pd.concat(z).groupby("date")[list(WX)].mean().mul(ZONE_W[zone]))
    tot = sum(ZONE_W.values())
    return (sum(frames) / tot).dropna()


def add_feats(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["srad_x"] = df["srad"] * solar_gw(df.index) / 30.0
    df["t_3d"] = df["temp"].rolling(3, min_periods=1).mean()
    return df.join(calendar_feats(df.index))


def base_level(peaks: pd.Series, dates) -> np.ndarray:
    """수요 수준: 각 날짜의 30일 전까지 365일 평균 최대전력 (4주 앞 예측에도 이미 알려진 값)."""
    s = peaks.sort_index()
    roll = s.rolling("365D", min_periods=300).mean()
    when = pd.to_datetime(pd.Series(dates)) - pd.Timedelta(days=30)
    return roll.asof(pd.DatetimeIndex(when)).to_numpy()


def training_frame(cfg, actual: pd.DataFrame) -> pd.DataFrame:
    wx = zone_weather_obs(cfg)
    pk = actual.assign(date=pd.to_datetime(actual["date"])).set_index("date")["peak_mw"]
    pk = pk[pk.index >= "2006-01-01"]
    df = add_feats(wx).join(pk, how="inner")
    df["base"] = base_level(pk, df.index)
    df = df.dropna(subset=["base", "peak_mw", *FEATS])
    df["ratio"] = df["peak_mw"] / df["base"]
    return df


# ---------------------------------------------------------------- 학습
def _model():
    from sklearn.ensemble import HistGradientBoostingRegressor
    return HistGradientBoostingRegressor(max_iter=400, learning_rate=0.05, max_leaf_nodes=31, random_state=0,
                                         categorical_features=[FEATS.index("dow")])


def _weights(idx, end, half_life):
    if not half_life:
        return np.ones(len(idx))
    age = (pd.Timestamp(end) - pd.to_datetime(idx)).days / 365.25
    return 0.5 ** (np.asarray(age) / half_life)


def _clim_like(test: pd.DataFrame, clim: pd.DataFrame) -> pd.DataFrame:
    tc = test.copy()
    for c in WX:
        tc[c] = clim.loc[tc["doy"].clip(upper=366), c].to_numpy()
    tc["t_3d"] = tc["temp"]
    tc["srad_x"] = tc["srad"] * solar_gw(tc.index) / 30.0
    return tc


def obs_climatology(wx: pd.DataFrame) -> pd.DataFrame:
    w = wx[(wx.index.year >= 1991) & (wx.index.year <= 2020)]
    c = w.groupby(w.index.dayofyear)[list(WX)].mean()
    c = pd.concat([c.iloc[-15:], c, c.iloc[:15]]).rolling(31, center=True).mean().iloc[15:-15]
    return c


def train(cfg, store, actual: pd.DataFrame | None = None, kind: str = "peak") -> dict:
    """반감기 고르기(최근 2년 시험) → 전체 재학습 → 잔차 분포(범위용) 저장 → 기록."""
    import joblib
    _store(store, kind)
    actual = actual if actual is not None else load_actual(cfg, kind)
    df = training_frame(cfg, actual)
    end = df.index.max()
    split = end - pd.Timedelta(days=730)
    tr, te = df[df.index <= split], df[df.index > split]
    wx = zone_weather_obs(cfg)
    clim = obs_climatology(wx)
    scores = {}
    for hl in HALF_LIVES:
        m = _model().fit(tr[FEATS], tr["ratio"], sample_weight=_weights(tr.index, split, hl))
        p = m.predict(te[FEATS]) * te["base"]
        scores[hl] = float((abs(p - te["peak_mw"]) / te["peak_mw"]).mean() * 100)
    hl = min(scores, key=scores.get)
    m = _model().fit(tr[FEATS], tr["ratio"], sample_weight=_weights(tr.index, split, hl))
    pc = m.predict(_clim_like(te, clim)[FEATS]) * te["base"]
    cv_clim = float((abs(pc - te["peak_mw"]) / te["peak_mw"]).mean() * 100)
    # 최근 2년 시험 잔차(비율, 계절별) → 예측 범위에 쓰는 '모델 자체 오차'
    pt = m.predict(te[FEATS])
    resid = pd.DataFrame({"r": te["ratio"].to_numpy() / pt, "m": te.index.month})
    season = {s: resid.loc[resid["m"].isin(ms), "r"].to_numpy()
              for s, ms in (("winter", [12, 1, 2]), ("spring", [3, 4, 5]), ("summer", [6, 7, 8]), ("autumn", [9, 10, 11]))}
    # 일사량 효과(MW per MJ/m²): 최근 시점, 봄 평일 15°C 근처에서 일사량만 바꿔 보기
    probe = te[(te["dow"] < 5) & (te["hol"] == 0)].tail(60)
    if len(probe):
        hi, lo = probe.copy(), probe.copy()
        for x, v in ((hi, 22.0), (lo, 8.0)):
            x["srad"] = v
            x["srad_x"] = v * solar_gw(x.index) / 30.0
            x["cloud"] = 30.0 if v > 10 else 85.0
        full = _model().fit(df[FEATS], df["ratio"], sample_weight=_weights(df.index, end, hl))
        srad_mw = float(((full.predict(hi[FEATS]) - full.predict(lo[FEATS])) * probe["base"]).mean() / 14.0)
    else:
        full = _model().fit(df[FEATS], df["ratio"], sample_weight=_weights(df.index, end, hl))
        srad_mw = float("nan")
    path = cfg.path("models") / f"{_p(kind)}.joblib"
    meta = {"kind": kind, "trained": f"{datetime.now():%Y-%m-%d %H:%M}", "data_end": f"{end:%Y-%m-%d}", "half_life": hl,
            "scores": scores, "cv_mape": scores[hl], "cv_mape_clim": cv_clim, "srad_mw": srad_mw,
            "n": int(len(df)), "feats": FEATS}
    joblib.dump({"model": full, "resid": season, "meta": meta}, path)
    store._upsert(f"{_p(kind)}_model_log", {"trained": meta["trained"], "data_end": meta["data_end"], "half_life": hl,
                                      "cv_mape": scores[hl], "cv_mape_clim": cv_clim, "srad_mw": srad_mw,
                                      "n": meta["n"], "note": json.dumps({str(k): round(v, 3) for k, v in scores.items()})})
    store.commit()
    log.info("전력(%s) 모델 학습: 반감기 %s, 최근 2년 오차 %.2f%% (평년 날씨 %.2f%%)", kind, f"{hl:g}년" if hl else "없음", scores[hl], cv_clim)
    return meta


def load_model(cfg, kind: str = "peak"):
    import joblib
    p = cfg.path("models") / f"{_p(kind)}.joblib"
    return joblib.load(p) if p.exists() else None


# ---------------------------------------------------------------- 예측
def _season(month: int) -> str:
    return {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring",
            6: "summer", 7: "summer", 8: "summer"}.get(month, "autumn")


def _lead_bin(lead: int) -> str:
    return next(lb for a, b, lb in LEAD_BINS if a <= lead <= b)


def zone_forecasts(store, issue: date) -> pd.DataFrame:
    """권역별 일별 기상예측(최종 결합). 옛 발표의 '중부'는 수도권·강원·충청에 같은 값으로 나눠 씀."""
    d = store.df("SELECT region, date, lead, var, q10, q50, q90, normal FROM daily_forecasts "
                 "WHERE issue=? AND source='combined'", (str(issue),))
    if d.empty:
        return d
    have = set(d["region"])
    parts = [d[d["region"].isin(ZONE_W)]]
    for old, zones in LEGACY.items():
        if old in have:
            for z in zones:
                if z not in have:
                    parts.append(d[d["region"] == old].assign(region=z))
    return pd.concat(parts, ignore_index=True)


def weather_forecast(store, issue: date) -> pd.DataFrame:
    """일별 예측(store.daily_forecasts, 최종 결합) → 전력 비중 가중 전국 날씨: 변수별 q10/q50/q90, 평년."""
    d = zone_forecasts(store, issue)
    if d.empty:
        return d
    d["w"] = d["region"].map(ZONE_W)
    cols = ["q10", "q50", "q90", "normal"]
    for c in cols:
        d[c] = d[c] * d["w"]
    g = d.groupby(["date", "lead", "var"])
    out = g[cols].sum().div(g["w"].sum(), axis=0).reset_index()
    return out[out["var"].isin(WX)]


def _scenarios(wf: pd.DataFrame, n: int = 300, seed: int = 0) -> dict[str, np.ndarray]:
    """변수별 10/50/90% → n 개 날씨 경우. 기온 셋은 같은 방향으로, 일사량↔운량은 반대로 움직이게."""
    rng = np.random.default_rng(seed)
    z_t = rng.standard_normal(n)
    z_s = 0.3 * z_t + np.sqrt(1 - 0.09) * rng.standard_normal(n)
    out = {}
    for v in WX:
        r = wf[wf["var"] == v]
        if r.empty:
            continue
        q10, q50, q90 = (float(r[c].iloc[0]) for c in ("q10", "q50", "q90"))
        z = z_t if v in ("temp", "tmax", "tmin") else (z_s if v == "srad" else -z_s)
        lo, hi = (q50 - q10) / 1.2816, (q90 - q50) / 1.2816
        out[v] = q50 + np.where(z < 0, z * lo, z * hi)
    if "cloud" in out:
        out["cloud"] = np.clip(out["cloud"], 0, 100)
    if "srad" in out:
        out["srad"] = np.clip(out["srad"], 0.3, None)
    return out


def correction(store, lead: int, window: int = 60, min_bias: int = 10, min_spread: int = 15,
               kind: str = "peak") -> tuple[float, float, int]:
    """같은 예보일 구간의 최근 채점으로 (치우침 배율, 범위 배율, 건수)."""
    a, b, _ = next(x for x in LEAD_BINS if x[0] <= lead <= x[1])
    _store(store, kind)
    v = store.df(f"SELECT actual, med_raw, q10, q50, q90 FROM {_p(kind)}_verification WHERE lead BETWEEN ? AND ? "
                 "ORDER BY date DESC LIMIT ?", (a, b, window))
    bias, spread = 1.0, 1.0
    if len(v) >= min_bias:
        bias = float(np.clip(np.median(v["actual"] / v["med_raw"]), 0.9, 1.1))
    if len(v) >= min_spread:
        half = np.where(v["actual"] >= v["q50"], v["q90"] - v["q50"], v["q50"] - v["q10"]).clip(1, None)
        e = np.abs(v["actual"] - v["q50"]) / half          # 1 = 범위 끝
        spread = float(np.clip(np.quantile(e, 0.8), 0.5, 3.0))
    return bias, spread, len(v)


def explain(m, Xn: pd.DataFrame, r: pd.DataFrame, d, t50, t3, q50: float, normal: float, bias: float = 1.0) -> dict:
    """평년 대비 차이(%)를 이유별로 나눔: 기온(평균·최고·최저·3일 평균) · 햇빛(일사량·운량) · 보정·기타(나머지).
    평년 날씨에서 한 묶음씩 예측 날씨로 바꿔 넣어 그 묶음만의 효과를 잼(요일·공휴일·계절은 둘 다 같음)."""
    q = {v: float(r.loc[r["var"] == v, "q50"].iloc[0]) for v in WX if (r["var"] == v).any()}
    nm = {v: float(Xn[v].iloc[0]) for v in WX}
    base_r = float(m.predict(Xn[FEATS])[0])

    def swap(vs):
        x = Xn.copy()
        for v in vs:
            if v in q:
                x[v] = q[v]
        x["srad_x"] = x["srad"] * solar_gw([d]) / 30.0
        x["t_3d"] = x["temp"] - float(t50[d]) + float(t3[d]) if "temp" in vs else x["temp"]
        return float(m.predict(x[FEATS])[0])

    t_eff = (swap(("temp", "tmax", "tmin")) - base_r) / base_r * 100
    s_eff = (swap(("srad", "cloud")) - base_r) / base_r * 100
    total = (q50 - normal) / normal * 100
    b_eff = (bias - 1) * 100
    return {"total": round(total, 2), "temp": round(t_eff, 2), "sun": round(s_eff, 2), "bias": round(b_eff, 2),
            "other": round(total - t_eff - s_eff - b_eff, 2),
            "dt": round(q.get("temp", nm["temp"]) - nm["temp"], 1), "dsrad": round(q.get("srad", nm["srad"]) - nm["srad"], 1)}


def why_items(w: dict | None, month: int, min_pct: float = 0.5, n: int = 2) -> list[dict]:
    """이유 목록(큰 것부터): {key, word, pct, tip}. key 는 그림 고르기용(cold·warm·hot·cool·cloud·sun·adj·unc)."""
    if not w:
        return []
    warm_season = month in (5, 6, 7, 8, 9)
    dt = w.get("dt") or 0.0
    if dt < 0:
        tk, tw = ("cool", "선선") if warm_season else ("cold", "추움")
    else:
        tk, tw = ("hot", "더움") if warm_season else ("warm", "포근")
    sky = (w.get("dsrad") or 0) < 0
    out = [{"key": tk, "word": tw, "pct": w["temp"],
            "tip": f"기온이 평년보다 {abs(dt):.1f}°C {'낮음' if dt < 0 else '높음'} → 수요 {w['temp']:+.1f}%"},
           {"key": "cloud" if sky else "sun", "word": "흐림" if sky else "맑음", "pct": w["sun"],
            "tip": f"일사량 평년보다 {abs(w.get('dsrad') or 0):.1f} MJ/m² {'적음(태양광 ↓)' if sky else '많음(태양광 ↑)'} → 수요 {w['sun']:+.1f}%"},
           {"key": "adj", "word": "보정", "pct": w.get("bias", 0.0), "tip": f"최근 채점으로 고친 치우침 {w.get('bias', 0.0):+.1f}%"},
           {"key": "unc", "word": "불확실", "pct": w["other"], "tip": f"날씨 예측 폭·모델 오차 몫 {w['other']:+.1f}%"}]
    out = [x for x in out if abs(x["pct"]) >= min_pct]
    out.sort(key=lambda x: -abs(x["pct"]))
    return out[:n]


def why_text(w: dict | None, month: int, min_pct: float = 0.5, n: int = 2) -> str:
    """'추움 +4.1% · 흐림 +0.8%' 같은 짧은 이유. 기온은 계절에 따라 말이 다름(겨울엔 추움/포근, 여름엔 더움/선선)."""
    if not w:
        return ""
    warm_season = month in (5, 6, 7, 8, 9)
    items = []
    if w.get("dt") is not None:
        if w["dt"] < 0:
            word = "선선" if warm_season else "추움"
        else:
            word = "더움" if warm_season else "포근"
        items.append((f"{word}({w['dt']:+.1f}°)", w["temp"]))
    items.append(("흐림" if (w.get("dsrad") or 0) < 0 else "맑음", w["sun"]))
    items.append(("보정", w.get("bias", 0.0)))
    items.append(("불확실성", w["other"]))
    items = [(k, v) for k, v in items if abs(v) >= min_pct]
    items.sort(key=lambda kv: -abs(kv[1]))
    return " · ".join(f"{k} {v:+.1f}%" for k, v in items[:n]) or "평년과 거의 같은 날씨"


def forecast(cfg, store, issue: date | None = None, actual: pd.DataFrame | None = None,
             kind: str = "peak") -> dict | None:
    _store(store, kind)
    pack = load_model(cfg, kind)
    if pack is None:
        log.warning("전력 모델이 없습니다 — kwagent power --train 먼저")
        return None
    issue = issue or today_kst()
    wf = weather_forecast(store, issue)
    if wf.empty:
        log.warning("%s 일별 기상예측이 없어 전력 예측을 건너뜀", issue)
        return None
    actual = actual if actual is not None else load_actual(cfg, kind)
    pk = actual.assign(date=pd.to_datetime(actual["date"])).set_index("date")["peak_mw"]
    m, resid, meta = pack["model"], pack["resid"], pack["meta"]
    rng = np.random.default_rng(1)
    days = []
    dates = sorted(wf["date"].unique())
    cal = calendar_feats(dates)
    base = dict(zip(dates, base_level(pk, dates)))
    # 3일 평균기온은 예측값(가운데값)으로 이어서 계산
    t50 = wf[wf["var"] == "temp"].set_index("date")["q50"].reindex(dates)
    t3 = t50.rolling(3, min_periods=1).mean()
    for d in dates:
        r = wf[wf["date"] == d]
        lead = int(r["lead"].iloc[0])
        sc = _scenarios(r, seed=lead)
        n = len(next(iter(sc.values())))
        X = pd.DataFrame({v: sc[v] for v in WX})
        X["srad_x"] = X["srad"] * solar_gw([d] * n) / 30.0
        X["t_3d"] = X["temp"] - float(t50[d]) + float(t3[d])
        for c in ("dow", "hol", "lunar", "doy"):
            X[c] = int(cal.loc[pd.Timestamp(d), c])
        ratio = m.predict(X[FEATS])
        rs = resid[_season(pd.Timestamp(d).month)]
        sim = ratio * rng.choice(rs, size=n) * base[d]
        med_raw = float(np.median(ratio) * base[d])
        bias, spread, nv = correction(store, lead, kind=kind)
        q50 = float(np.median(sim)) * bias
        q10 = q50 - (float(np.median(sim)) - float(np.quantile(sim, 0.1))) * bias * spread
        q90 = q50 + (float(np.quantile(sim, 0.9)) - float(np.median(sim))) * bias * spread
        # 평년 날씨로 계산한 '평년 수요'(같은 요일·공휴일 조건)
        Xn = X.iloc[:1].copy()
        for v in WX:
            nv_ = r.loc[r["var"] == v, "normal"]
            Xn[v] = float(nv_.iloc[0]) if len(nv_) and pd.notna(nv_.iloc[0]) else Xn[v]
        Xn["srad_x"] = Xn["srad"] * solar_gw([d]) / 30.0
        Xn["t_3d"] = Xn["temp"]
        normal = float(m.predict(Xn[FEATS])[0] * base[d])
        why = explain(m, Xn, r, d, t50, t3, q50, normal, bias)
        row = {"issue": str(issue), "date": d, "lead": lead, "q10": q10, "q50": q50, "q90": q90, "med_raw": med_raw,
               "normal": normal, "bias": bias, "spread": spread, "base": float(base[d]), "model": meta["trained"]}
        store._upsert(f"{_p(kind)}_forecasts", row)
        dd = pd.Timestamp(d)
        days.append({**row, "why": why, "label": f"{dd.month}.{dd.day}({WEEKDAY[dd.dayofweek]})",
                     "hol": bool(cal.loc[dd, "hol"]), "dow": int(cal.loc[dd, "dow"]), "nver": nv})
    store.commit()
    recent = pk[pk.index > pd.Timestamp(issue) - pd.Timedelta(days=15)]
    res = {"issue": str(issue), "kind": kind, "days": days, "meta": meta,
           "recent": [{"date": f"{k:%Y-%m-%d}", "actual": float(v)} for k, v in recent.items()]}
    # 오늘: 이 예측은 내일부터라서, 어제(또는 그 전) 발표에서 오늘을 맞힌 값을 함께 보여 줌(실적은 내일 들어옴)
    t = store.df(f"SELECT * FROM {_p(kind)}_forecasts WHERE date=? AND issue<? ORDER BY issue DESC LIMIT 1",
                 (str(issue), str(issue)))
    if len(t):
        r0 = t.iloc[0].to_dict()
        dd = pd.Timestamp(issue)
        c0 = calendar_feats([issue])
        res["today"] = {k: r0[k] for k in ("date", "lead", "q10", "q50", "q90", "normal", "issue")} | {
            "label": f"{dd.month}.{dd.day}({WEEKDAY[dd.dayofweek]})", "hol": bool(c0["hol"].iloc[0]),
            "dow": int(c0["dow"].iloc[0]), "today": True, "lead": 0, "from_lead": int(r0["lead"])}
    try:                                   # 권역별(수도권·강원·충청·호남·경상) 몫
        from . import power_regional
        power_regional.split(cfg, store, res, mode=kind)
    except Exception as e:                 # noqa: BLE001
        log.warning("권역별 나누기 실패: %s", e)
    out = cfg.path("reports") / _p(kind)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{_p(kind)}_{issue}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


# ---------------------------------------------------------------- 채점
def verify(cfg, store, actual: pd.DataFrame | None = None, kind: str = "peak") -> int:
    """실적이 나온 지난 예측을 채점. ERA5 가 있으면 '실제 날씨로 다시 계산'해 원인을 나눔."""
    _store(store, kind)
    actual = actual if actual is not None else load_actual(cfg, kind)
    act = dict(zip(actual["date"], actual["peak_mw"]))
    f = store.df(f"SELECT * FROM {_p(kind)}_forecasts")
    if f.empty:
        return 0
    done = store.df(f"SELECT issue, date, perfect FROM {_p(kind)}_verification")
    have = {(r.issue, r.date): r.perfect for r in done.itertuples()}
    f = f[f["date"].isin(act.keys())]
    pack = load_model(cfg, kind)
    wx = add_feats(zone_weather_obs(cfg)) if pack is not None else None
    n = 0
    for r in f.itertuples():
        key = (r.issue, r.date)
        if key in have and have[key] is not None and not pd.isna(have[key]):
            continue
        a = float(act[r.date])
        perfect = None
        if wx is not None and pd.Timestamp(r.date) in wx.index:
            x = wx.loc[[pd.Timestamp(r.date)], FEATS]
            perfect = float(pack["model"].predict(x)[0] * r.base)
        store._upsert(f"{_p(kind)}_verification", {
            "issue": r.issue, "date": r.date, "lead": int(r.lead), "actual": a, "q50": r.q50, "med_raw": r.med_raw,
            "q10": r.q10, "q90": r.q90, "err_pct": (r.q50 - a) / a * 100, "abs_pct": abs(r.q50 - a) / a * 100,
            "in_band": int(r.q10 <= a <= r.q90), "perfect": perfect,
            "model_pct": None if perfect is None else abs(perfect - a) / a * 100,
            "normal_abs_pct": abs(r.normal - a) / a * 100})
        n += 1
    store.commit()
    return n


def summary(store, kind: str = "peak") -> pd.DataFrame:
    _store(store, kind)
    v = store.df(f"SELECT * FROM {_p(kind)}_verification")
    if v.empty:
        return v
    v["bin"] = v["lead"].map(_lead_bin)
    g = v.groupby("bin")
    s = pd.DataFrame({"n": g.size(), "mape": g["abs_pct"].mean(), "bias": g["err_pct"].mean(),
                      "cover": g["in_band"].mean(), "normal_mape": g["normal_abs_pct"].mean(),
                      "model_mape": g["model_pct"].mean()}).reset_index()
    order = [lb for *_, lb in LEAD_BINS]
    return s.set_index("bin").reindex([o for o in order if o in s["bin"].values]).reset_index()


# ---------------------------------------------------------------- 한 번에
def run(agent, issue: date | None = None, retrain_days: int = 7) -> dict:
    """최대전력·일평균 두 가지를 차례로."""
    cfg, store = agent.cfg, agent.store
    out = {}
    peak = update_actuals(cfg, offline=agent.offline)
    update_avg(cfg, offline=agent.offline)
    from . import power_regional
    out["regional"] = power_regional.update(cfg, store, peak, offline=agent.offline)   # 한 달에 한 번 새 연도 파일 확인
    for kind in KINDS:
        try:
            out[kind] = run_kind(agent, kind, issue, retrain_days)
        except Exception as e:      # noqa: BLE001
            log.exception("전력(%s) 실패: %s", kind, e)
            out[kind] = {"error": str(e)}
    return out


def run_kind(agent, kind: str, issue: date | None = None, retrain_days: int = 7) -> dict:
    cfg, store = agent.cfg, agent.store
    _store(store, kind)
    actual = load_actual(cfg, kind)
    if actual.empty:
        return {"skipped": "실적 없음"}
    nv = verify(cfg, store, actual, kind)
    from . import power_regional
    if power_regional.load(cfg, kind) is None:
        power_regional.train(cfg, store, load_actual(cfg, "peak"), mode=kind)
    pack = load_model(cfg, kind)
    if pack is None or (datetime.now() - datetime.strptime(pack["meta"]["trained"], "%Y-%m-%d %H:%M")).days >= retrain_days:
        train(cfg, store, actual, kind)
        backtest(cfg, actual, kind, store=store)            # 재학습 때마다 백테스트도 새로
    elif not backtest_path(cfg, kind).exists() or '"leads"' not in backtest_path(cfg, kind).read_text(encoding="utf-8"):
        backtest(cfg, actual, kind, store=store)
    # 처음 돌 때: 저장된 지난 일별 기상예측(최근 14개 발표)으로 소급 예측 → 바로 채점이 시작되게
    if store.df(f"SELECT COUNT(*) n FROM {_p(kind)}_forecasts")["n"].iloc[0] == 0:
        past = store.df("SELECT DISTINCT issue FROM daily_forecasts WHERE source='combined' ORDER BY issue DESC LIMIT 15")
        for d in sorted(past["issue"])[:-1]:
            forecast(cfg, store, date.fromisoformat(d), actual, kind)
        nv += verify(cfg, store, actual, kind)
    res = forecast(cfg, store, issue, actual, kind)
    return {"verified": nv, "issue": res and res["issue"], "days": res and len(res["days"]),
            "model": load_model(cfg, kind)["meta"]}


def backtest_path(cfg, kind: str = "peak") -> Path:
    return cfg.path("reports") / _p(kind) / "backtest.json"


# 7일·14일 앞 날씨 예측의 '평년 대비 오차 비율' k = (예측 평균오차 / 평년값 평균오차). 사전값은 겨울 중위도
# 앙상블 평균 성적(대략). 우리 채점(daily_verification)이 쌓이면 건수 가중으로 그쪽으로 옮겨 감(N0=120건이면 반반).
LEAD_K_PRIOR = {7: {"t": 0.65, "s": 0.85}, 14: {"t": 0.92, "s": 0.98}}
LEADS_BT = (7, 14)


def lead_skill(store=None, n0: int = 120) -> dict:
    out = {}
    for L, pri in LEAD_K_PRIOR.items():
        out[L] = {}
        for g, vs in (("t", "'temp','tmax','tmin'"), ("s", "'srad','cloud'")):
            k, n = pri[g], 0
            if store is not None:
                try:
                    d = store.df(f"SELECT AVG(abs_err) e, AVG(clim_abs_err) c, COUNT(*) n FROM daily_verification "
                                 f"WHERE source='combined' AND region='korea' AND var IN ({vs}) AND lead BETWEEN {L - 1} AND {L + 1}")
                    n = int(d["n"].iloc[0] or 0)
                    if n and d["c"].iloc[0]:
                        k = (n * min(1.0, d["e"].iloc[0] / d["c"].iloc[0]) + n0 * pri[g]) / (n + n0)
                except Exception:  # noqa: BLE001 — 표가 없으면 사전값
                    pass
            out[L][g] = {"k": round(float(min(1.0, k)), 3), "n": n}
    return out


def _lead_weather(te: pd.DataFrame, clim: pd.DataFrame, sd: pd.DataFrame, k: dict, rng) -> pd.DataFrame:
    """실제 날씨에서 'L일 앞 예측이었다면'의 날씨를 만든다: 평년 + r·(r·편차 + √(1−r²)·σ·z), r=√(1−k²).
    → 예측과 실제의 상관이 r, 예측 오차의 크기가 평년값 오차의 k 배가 되게. 기온 셋은 같은 z, 일사량·운량은 반대 z."""
    tc = te.copy()
    zt, zs = rng.standard_normal(len(tc)), rng.standard_normal(len(tc))
    mon = tc.index.month
    for c in WX:
        g = "t" if c in ("temp", "tmax", "tmin") else "s"
        r = float(np.sqrt(max(0.0, 1 - k[g]["k"] ** 2)))
        cl = clim.loc[tc["doy"].clip(upper=366), c].to_numpy()
        a = tc[c].to_numpy() - cl
        z = zt if g == "t" else (-zs if c == "cloud" else zs)
        tc[c] = cl + r * (r * a + np.sqrt(1 - r * r) * sd.loc[mon, c].to_numpy() * z)
    tc["cloud"] = tc["cloud"].clip(0, 100)
    tc["srad"] = tc["srad"].clip(lower=0)
    tc["t_3d"] = tc["temp"].rolling(3, min_periods=1).mean()
    tc["srad_x"] = tc["srad"] * solar_gw(tc.index) / 30.0
    return tc


def backtest(cfg, actual: pd.DataFrame | None = None, kind: str = "peak", first_year: int = 2022, store=None,
             draws: int = 10) -> dict:
    """해마다 '그 해 이전 자료로만' 학습해 그 해를 맞혀 보기(걸어가며 시험).
    날씨는 실제 날씨(ERA5) — 날씨를 정확히 안다면의 성적 — 와 평년 날씨 — 날씨 예측이 없다면 — 두 가지.
    + (2026-12-15) 7일·14일 앞 예측이었다면: 실제 날씨에 그 예보일만큼의 날씨 예측 오차를 섞어(_lead_weather) draws 번
    돌린 평균 오차. 전력 모델의 기준값(30일 전까지 365일 평균)은 30일 앞까지 이미 아는 값이라 예보일에 따라 바뀌는 건 날씨뿐."""
    actual = actual if actual is not None else load_actual(cfg, kind)
    df = training_frame(cfg, actual)
    wxo = zone_weather_obs(cfg)
    clim = obs_climatology(wxo)
    ww = wxo[(wxo.index.year >= 1991) & (wxo.index.year <= 2020)]
    sd = (ww[list(WX)] - clim.loc[np.minimum(ww.index.dayofyear, 366), list(WX)].to_numpy()).groupby(ww.index.month).std()
    skill = lead_skill(store)
    rng = np.random.default_rng(20261215)
    pack = load_model(cfg, kind)
    hl = (pack or {}).get("meta", {}).get("half_life", 0.0) or 0.0
    rows, years = [], {}
    for y in range(max(first_year, df.index.min().year + 3), df.index.max().year + 1):
        tr, te = df[df.index.year < y], df[df.index.year == y]
        if len(tr) < 730 or te.empty:
            continue
        m = _model().fit(tr[FEATS], tr["ratio"], sample_weight=_weights(tr.index, tr.index.max(), hl))
        p = m.predict(te[FEATS]) * te["base"]
        pc = m.predict(_clim_like(te, clim)[FEATS]) * te["base"]
        e, ec = (p - te["peak_mw"]) / te["peak_mw"] * 100, (pc - te["peak_mw"]) / te["peak_mw"] * 100
        years[str(y)] = {"n": int(len(te)), "mape": round(float(e.abs().mean()), 2), "bias": round(float(e.mean()), 2),
                         "mape_clim": round(float(ec.abs().mean()), 2),
                         "within2": round(float((e.abs() <= 2).mean() * 100), 1)}
        lead_pred = {}
        for L in LEADS_BT:
            mapes, w2, first = [], [], None
            for _ in range(draws):
                pl = m.predict(_lead_weather(te, clim, sd, skill[L], rng)[FEATS]) * te["base"]
                el = ((pl - te["peak_mw"]) / te["peak_mw"] * 100).abs()
                mapes.append(float(el.mean()))
                w2.append(float((el <= 2).mean() * 100))
                first = pl if first is None else first
            lead_pred[L] = first
            years[str(y)][f"mape{L}"] = round(float(np.mean(mapes)), 2)
            years[str(y)][f"within2_{L}"] = round(float(np.mean(w2)), 1)
        for d, a, b, c, b7, b14 in zip(te.index, te["peak_mw"], p, pc, lead_pred[7], lead_pred[14]):
            rows.append([f"{d:%Y-%m-%d}", round(float(a)), round(float(b)), round(float(c)), round(float(b7)), round(float(b14))])
    bt = pd.DataFrame(rows, columns=["date", "actual", "pred", "pred_clim", "pred7", "pred14"])
    monthly = {}
    if len(bt):
        bt["ym"] = bt["date"].str[:7]
        g = bt.assign(e=(bt["pred"] - bt["actual"]).abs() / bt["actual"] * 100).groupby("ym")["e"].mean()
        monthly = {k: round(float(v), 2) for k, v in g.items()}
    monthly_l = {}
    if len(bt):
        for L in LEADS_BT:
            g = bt.assign(e=(bt[f"pred{L}"] - bt["actual"]).abs() / bt["actual"] * 100).groupby("ym")["e"].mean()
            monthly_l[str(L)] = {k: round(float(v), 2) for k, v in g.items()}
    out = {"kind": kind, "made": f"{datetime.now():%Y-%m-%d %H:%M}", "half_life": hl, "years": years,
           "monthly": monthly, "monthly_lead": monthly_l, "leads": skill, "daily": rows}
    path = backtest_path(cfg, kind)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    log.info("전력(%s) 백테스트: %s", kind, {k: v["mape"] for k, v in years.items()})
    return out


def latest(cfg, kind: str = "peak") -> dict | None:
    p = cfg.path("reports") / _p(kind)
    fs = sorted(p.glob(f"{_p(kind)}_2*.json")) if p.exists() else []
    return json.loads(fs[-1].read_text(encoding="utf-8")) if fs else None
