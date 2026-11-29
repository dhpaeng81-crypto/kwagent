"""권역별 전력수요 추정: 전국 최대전력 예측을 수도권·강원·충청·호남·경상(+제주) 몫으로 나눈다 (2026-11-29 사용자 요청).

자료: 한전 '지역본부 관할구분별 시간별 전력사용량'(공공데이터포털 15151157, 원격검침, 1년에 한 번 갱신).
  - 원격검침 합계는 전력거래소 최대전력의 약 84%(공식 통계와 다를 수 있음) → 양이 아니라 '몫(비중)'만 쓴다.
  - 각 날짜의 '전국 최대전력 시각'(EPSIS)에 권역별 사용량 몫을 계산해 data/power/kepco_peakshare.csv 로 저장(원자료는 저장 안 함).
모델: 몫 = 최근 1년 평균 몫(수준) × 계절·요일·권역 날씨에 따른 배율. 수준이 해마다 바뀌어서(예: 호남 2024년 +1.5%p)
  배율만 학습하고 수준은 가장 최근 1년 값을 쓴다. 다섯 권역 + 제주 합이 1이 되게 맞춘다.
스스로 고치기: 새 연도 파일이 올라오면(매달 1번 확인) 받아서 ① 지난 추정 몫을 실제 몫으로 채점 ② 다시 학습.
"""
from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from . import power as P

log = logging.getLogger(__name__)

DATASET = "15151157"
HQ = {"서울본부": "capital", "남서울본부": "capital", "경기본부": "capital", "경기북부본부": "capital", "인천본부": "capital",
      "강원본부": "gangwon", "대전세종충남본부": "chungcheong", "충북본부": "chungcheong",
      "광주전남본부": "honam", "전북본부": "honam", "대구본부": "yeongnam", "경북본부": "yeongnam",
      "부산울산본부": "yeongnam", "경남본부": "yeongnam", "제주본부": "jeju"}
ZONES = ("capital", "gangwon", "chungcheong", "honam", "yeongnam", "jeju")
CAP = ("capital",)                       # 수도권 / 나머지 = 비수도권

SCHEMA = """
CREATE TABLE IF NOT EXISTS {p}_regional(
  issue TEXT, date TEXT, lead INT, zone TEXT, share REAL, q10 REAL, q50 REAL, q90 REAL,
  PRIMARY KEY(issue, date, zone));
CREATE TABLE IF NOT EXISTS {p}_regional_verification(
  issue TEXT, date TEXT, lead INT, zone TEXT, share REAL, actual_share REAL, abs_err_pp REAL,
  PRIMARY KEY(issue, date, zone));
"""


def _path(cfg, mode: str = "peak") -> Path:
    """peak: 전국 최대전력 시각의 권역 몫 · avg: 하루 전체 사용량의 권역 몫."""
    return P.actuals_path(cfg).parent / f"kepco_{mode}share.csv"


def _schema(store, mode: str = "peak"):
    store.con.executescript(SCHEMA.format(p=P._p(mode)))


def _meta_path(cfg) -> Path:
    return P.actuals_path(cfg).parent / "kepco_meta.json"


# ---------------------------------------------------------------- 자료
def download_kepco(timeout: int = 600) -> tuple[pd.DataFrame, dict]:
    """공공데이터포털 파일 받기: 상세 페이지 → 파일 번호 → 내려받기."""
    import re

    import requests
    s = requests.Session()
    s.headers["User-Agent"] = P.UA
    page = s.get(f"https://www.data.go.kr/data/{DATASET}/fileData.do", timeout=60).text
    dpk = re.search(r'id="publicDataDetailPk"[^>]*value="([^"]+)"', page).group(1)
    meta = s.get("https://www.data.go.kr/tcs/dss/selectFileDataDownload.do",
                 params={"publicDataPk": DATASET, "fileDetailSn": 1, "publicDataDetailPk": dpk}, timeout=60).json()
    info = meta["dataSetFileDetailInfo"]
    r = s.get("https://www.data.go.kr/cmm/cmm/fileDownload.do",
              params={"atchFileId": meta["atchFileId"], "fileDetailSn": 1, "dataNm": info.get("dataNm", "")}, timeout=timeout)
    from io import StringIO
    df = pd.read_csv(StringIO(r.content.decode("utf-8-sig")))
    return df, {"name": info.get("dataNm"), "stdr": info.get("stdrDe"), "updated": info.get("updtDt")}


def day_shares(raw: pd.DataFrame) -> pd.DataFrame:
    """원자료 → 날짜별 하루 전체 사용량의 권역 몫(일평균 수요용)."""
    raw = raw.rename(columns={"기준일자": "date", "본부명": "hq", "전력사용량": "mwh"})
    raw["zone"] = raw["hq"].map(HQ)
    z = raw.groupby(["date", "zone"])["mwh"].sum().unstack().fillna(0)
    sh = z.div(z.sum(axis=1), axis=0)
    return sh.reindex(columns=list(ZONES), fill_value=0).reset_index()


def peak_shares(raw: pd.DataFrame, actual: pd.DataFrame) -> pd.DataFrame:
    """원자료(시간별·본부별) → 날짜별 '전국 최대전력 시각'의 권역 몫."""
    raw = raw.rename(columns={"기준일자": "date", "기준시": "hour", "본부명": "hq", "전력사용량": "mwh"})
    raw["zone"] = raw["hq"].map(HQ)
    raw["hour"] = raw["hour"].astype(int)
    z = raw.groupby(["date", "hour", "zone"])["mwh"].sum().unstack().fillna(0)
    sh = z.div(z.sum(axis=1), axis=0)
    a = actual.dropna(subset=["peak_hour"]) if "peak_hour" in actual else actual.assign(
        peak_hour=actual["peak_time"].str[11:13].astype(int))
    rows = []
    for d, h in zip(a["date"], a["peak_hour"].astype(int)):
        if (d, h) in sh.index:
            rows.append({"date": d, "hour": h, **{k: float(sh.loc[(d, h)].get(k, 0)) for k in ZONES}})
    return pd.DataFrame(rows)


def update(cfg, store, actual: pd.DataFrame, offline: bool = False, force: bool = False) -> dict:
    """한 달에 한 번(또는 파일이 없을 때) 새 연도 파일이 있는지 확인 → 있으면 받아서 채점·재학습."""
    _schema(store, "peak")
    _schema(store, "avg")
    path, mp = _path(cfg), _meta_path(cfg)
    old_meta = json.loads(mp.read_text()) if mp.exists() else {}
    today = P.today_kst()
    if offline or (path.exists() and not force and old_meta.get("checked", "")[:7] == f"{today:%Y-%m}"):
        return {"checked": False}
    try:
        raw, meta = download_kepco()
    except Exception as e:      # noqa: BLE001
        log.warning("한전 지역별 자료 확인 실패: %s", e)
        return {"checked": False, "error": str(e)}
    meta["checked"] = f"{today}"
    new = meta.get("name") != old_meta.get("name") or not path.exists()
    if new:
        ps = peak_shares(raw, actual)
        if path.exists():
            prev = pd.read_csv(path)
            ps = pd.concat([prev, ps]).drop_duplicates("date", keep="last").sort_values("date")
        ps.to_csv(path, index=False)
        ds = day_shares(raw)
        if _path(cfg, "avg").exists():
            ds = pd.concat([pd.read_csv(_path(cfg, "avg")), ds]).drop_duplicates("date", keep="last").sort_values("date")
        ds.to_csv(_path(cfg, "avg"), index=False)
        n = verify(store, ps) + verify(store, ds, "avg")
        train(cfg, store, actual)
        train(cfg, store, actual, mode="avg")
        log.info("한전 지역별 자료 갱신: %s (%d일, 채점 %d건)", meta.get("name"), len(ps), n)
    mp.write_text(json.dumps(meta, ensure_ascii=False))
    return {"checked": True, "new": new, **meta}


# ---------------------------------------------------------------- 학습·예측
def _features(dates, zone_wx: dict[str, pd.DataFrame]) -> pd.DataFrame:
    idx = pd.to_datetime(pd.Series(dates))
    X = P.calendar_feats(idx).reset_index(drop=True)
    for z in P.ZONE_W:
        w = zone_wx[z]
        X[f"t_{z}"] = w["temp"].reindex(idx).to_numpy()
        X[f"s_{z}"] = w["srad"].reindex(idx).to_numpy()
    return X


def obs_zone_weather(cfg) -> dict[str, pd.DataFrame]:
    from .regions import points_for
    era = cfg.path("era5")
    out = {}
    for z in P.ZONE_W:
        fr = [pd.read_csv(era / f"era5_{p.stn}.csv.gz", parse_dates=["date"]) for p in points_for(z)
              if (era / f"era5_{p.stn}.csv.gz").exists()]
        d = pd.concat(fr)
        out[z] = d[d["member"] == -1].groupby("date")[["temp", "srad"]].mean()
    return out


def train(cfg, store, actual=None, mode: str = "peak") -> dict | None:
    import joblib
    from sklearn.ensemble import HistGradientBoostingRegressor
    path = _path(cfg, mode)
    if not path.exists():
        return None
    ps = pd.read_csv(path)
    ps["date"] = pd.to_datetime(ps["date"])
    ps = ps.set_index("date").sort_index()
    wx = obs_zone_weather(cfg)
    X = _features(ps.index, wx)
    ok = X.notna().all(axis=1).to_numpy()
    models, level, scores = {}, {}, {}
    last = ps.index.max()
    for z in ZONES:
        yr_mean = ps[z].groupby(ps.index.year).transform("mean")
        y = (ps[z] / yr_mean).to_numpy()
        level[z] = float(ps.loc[ps.index > last - pd.Timedelta(days=365), z].mean())
        if z == "jeju":
            continue
        # 한 해씩 빼고 시험(배율 모델 vs 배율 1) → 화면에 보여 줄 성적
        yrs = sorted(set(ps.index.year))
        e_m, e_0 = [], []
        for yv in yrs:
            tr = ok & (ps.index.year != yv)
            te = ok & (ps.index.year == yv)
            if tr.sum() < 200 or te.sum() < 50:
                continue
            m = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.05, random_state=0).fit(X[tr], y[tr])
            act = ps[z].to_numpy()[te]
            e_m.append(np.mean(np.abs(m.predict(X[te]) * yr_mean.to_numpy()[te] - act)) * 100)
            e_0.append(np.mean(np.abs(yr_mean.to_numpy()[te] - act)) * 100)
        scores[z] = {"model_pp": float(np.mean(e_m)) if e_m else None, "flat_pp": float(np.mean(e_0)) if e_0 else None}
        models[z] = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.05, random_state=0).fit(X[ok], y[ok])
    meta = {"data_end": f"{last:%Y-%m-%d}", "days": int(len(ps)), "level": level, "scores": scores}
    joblib.dump({"models": models, "meta": meta}, cfg.path("models") / f"{P._p(mode)}_regional.joblib")
    return meta


def load(cfg, mode: str = "peak"):
    import joblib
    p = cfg.path("models") / f"{P._p(mode)}_regional.joblib"
    return joblib.load(p) if p.exists() else None


def split(cfg, store, res: dict, mode: str = "peak") -> dict | None:
    """전국 예측(res) → 권역별 몫과 수요. res['regional'] 에 넣고 저장."""
    _schema(store, mode)
    pack = load(cfg, mode)
    if pack is None:
        return None
    zf = P.zone_forecasts(store, date.fromisoformat(res["issue"]))
    if zf.empty:
        return None
    dates = [x["date"] for x in res["days"]]
    wx = {}
    for z in P.ZONE_W:
        r = zf[(zf["region"] == z) & zf["var"].isin(["temp", "srad"])].pivot_table(index="date", columns="var", values="q50")
        r.index = pd.to_datetime(r.index)
        wx[z] = r
    X = _features(dates, wx)
    level = pack["meta"]["level"]
    raw = {z: (pack["models"][z].predict(X.fillna(X.mean())) if z in pack["models"] else np.ones(len(dates))) * level[z]
           for z in ZONES}
    tot = sum(raw.values())
    out = {"zones": {z: [] for z in ZONES}, "meta": pack["meta"]}
    for i, day in enumerate(res["days"]):
        for z in ZONES:
            sh = float(raw[z][i] / tot[i])
            row = {"issue": res["issue"], "date": day["date"], "lead": day["lead"], "zone": z, "share": sh,
                   "q10": day["q10"] * sh, "q50": day["q50"] * sh, "q90": day["q90"] * sh}
            store._upsert(f"{P._p(mode)}_regional", row)
            out["zones"][z].append({k: row[k] for k in ("date", "share", "q10", "q50", "q90")})
    store.commit()
    res["regional"] = out
    return out


def verify(store, ps: pd.DataFrame, mode: str = "peak") -> int:
    """새로 받은 실제 몫으로 지난 추정 몫을 채점."""
    _schema(store, mode)
    f = store.df(f"SELECT * FROM {P._p(mode)}_regional")
    if f.empty or ps.empty:
        return 0
    act = ps.set_index(ps["date"].astype(str).str[:10])
    n = 0
    for r in f.itertuples():
        if r.date in act.index and r.zone in act.columns:
            a = float(act.loc[r.date, r.zone])
            store._upsert(f"{P._p(mode)}_regional_verification", {"issue": r.issue, "date": r.date, "lead": r.lead, "zone": r.zone,
                                                          "share": r.share, "actual_share": a,
                                                          "abs_err_pp": abs(r.share - a) * 100})
            n += 1
    store.commit()
    return n
