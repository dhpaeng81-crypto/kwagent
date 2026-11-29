"""한 번만 쓰는 도구(2026-11-29): 권역 변경(중부 → 수도권·강원·충청) 직후, 최신 1개월 전망(11-26 발표)에 새 권역을 더한다.

- 새 권역용 통계모델을 학습(기존 권역 모델은 그대로).
- 새 권역만 지금 받을 수 있는 역학모델 앙상블로 다시 계산해 같은 발표일로 저장(옛 '중부' 기록은 지우지 않음).
- 결과 JSON 의 표시 권역을 전국·수도권·강원·충청·호남·경상으로 바꾸고 해설·그림·md 를 다시 만든다.
사용: python deploy/add_regions_month.py 2026-11-26
"""
import copy
import json
import sys
from datetime import date

import pandas as pd

from kwagent import narrative, report
from kwagent.agent import Agent
from kwagent.config import load_config

NEW = ["capital", "gangwon", "chungcheong"]
issue = date.fromisoformat(sys.argv[1])
cfg = load_config(None)
full = list(cfg.regions)
sub = copy.deepcopy(cfg)
sub.raw["regions_active"] = NEW
agent = Agent(sub)
old_rep = pd.read_csv(cfg.path("reports") / "train_report.csv")
rep = agent.train()
pd.concat([old_rep[~old_rep["region"].isin(NEW)], rep]).to_csv(cfg.path("reports") / "train_report.csv", index=False)
new = agent.forecast(issue)
path = cfg.path("reports") / f"forecast_{issue}.json"
res = json.loads(path.read_text(encoding="utf-8"))
regions = {r: (new["regions"][r] if r in NEW else res["regions"][r]) for r in full if r in NEW or r in res["regions"]}
res["regions"] = regions
res["regions_note"] = f"수도권·강원·충청은 권역 변경 뒤 {new['generated']} 자료로 다시 계산"
summ = agent.store.summary()
verif = summ[summ["source"] == "combined"].to_dict("records") if not summ.empty else []
res["narrative"] = narrative.write(res, cfg, verif)
path.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
md = report.to_markdown(res) + "\n" + res["narrative"] + "\n"
(cfg.path("reports") / f"forecast_{issue}.md").write_text(md, encoding="utf-8")
print(report.plot(res, cfg.path("reports")))
print(rep.groupby(["region", "var"])["cv_rpss"].mean().round(3).to_string())
