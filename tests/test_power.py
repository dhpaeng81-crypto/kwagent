"""전력수요: 실적 읽기, 태양광 추세, 스스로 고치기(치우침·범위 보정), 화면 (네트워크 불필요)."""
import numpy as np
import pandas as pd
import pytest

from kwagent import power as P
from kwagent.store import Store

EPSIS = '''
                c1 = textFormmat("162936.0",count);
                c3 = textFormmat("95516.0",count);
                c4 = textFormmat("66266.0",count);
                c5 = textFormmat("29250.0",count);
                c6 = textFormmat("44.1",count);
                c7 = textFormmat("2026/11/28(19:00)",count);
                c8 = ("55734.0" == 0) ? "-" : Math.round("55734.0");
                gridData.push({"year":"2026",
                                "month":"11",
                                "day":"28",
'''


def test_parse_epsis():
    df = P.parse_epsis(EPSIS)
    assert len(df) == 1
    r = df.iloc[0]
    assert r["date"] == "2026-11-28" and r["peak_mw"] == 66266 and r["peak_hour"] == 19


def test_solar_trend_grows():
    g = P.solar_gw(["2012-06-01", "2020-06-01", "2025-06-01", "2027-06-01"])
    assert np.all(np.diff(g) > 0) and g[-1] > P.SOLAR_GW[2025]


def test_base_level_uses_past_only():
    idx = pd.date_range("2020-01-01", "2022-12-31")
    pk = pd.Series(np.where(idx < "2022-06-01", 70000.0, 90000.0), index=idx)
    b = P.base_level(pk, ["2022-06-15"])[0]
    assert b == pytest.approx(70000.0)      # 30일 전까지만 → 6월 1일 이후 급증은 아직 모름


def test_self_correction(tmp_path):
    s = P._store(Store(tmp_path / "s.sqlite"))
    assert P.correction(s, 2) == (1.0, 1.0, 0)
    for i in range(20):                        # 늘 3% 낮게 예측, 범위는 너무 좁음
        a = 80000.0
        s._upsert("power_verification", {"issue": f"2026-11-{i + 1:02d}", "date": f"2026-12-{i + 1:02d}", "lead": 2,
                                         "actual": a, "q50": a / 1.03, "med_raw": a / 1.03, "q10": a / 1.03 - 500,
                                         "q90": a / 1.03 + 500, "err_pct": -3, "abs_pct": 3, "in_band": 0})
    s.commit()
    bias, spread, n = P.correction(s, 1)
    assert n == 20 and bias == pytest.approx(1.03, abs=1e-3) and spread > 2
    assert P.correction(s, 20)[2] == 0           # 다른 예보일 구간은 따로


def test_power_page(tmp_path):
    from kwagent import power_site
    s = P._store(Store(tmp_path / "s.sqlite"))
    days = [{"date": f"2026-12-{d:02d}", "label": f"12.{d}(월)", "lead": d, "q10": 70000, "q50": 75000, "q90": 80000,
             "normal": 74000, "bias": 1.0, "spread": 1.0, "dow": d % 7, "hol": False, "nver": 0} for d in range(1, 29)]
    meta = {"trained": "2026-11-29 07:00", "data_end": "2026-11-28", "half_life": 4.0, "scores": {"2.0": 1.9, "4.0": 1.8},
            "cv_mape": 1.8, "cv_mape_clim": 3.9, "srad_mw": -100.0}
    html = power_site.body({"issue": "2026-11-29", "days": days, "meta": meta, "recent": []}, s)
    assert "전력수요 예측" in html and "스스로 고치기" in html and "75.0" in html and "id=\"pdata\"" in html
    assert power_site.to_excel({"days": days, "meta": meta}, tmp_path / "p.xlsx").exists()
