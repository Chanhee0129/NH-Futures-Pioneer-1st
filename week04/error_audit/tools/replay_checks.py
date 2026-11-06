"""Reproducible checks over the team's saved DEMO logs (no network).

Each check prints counts that back a finding in findings.jsonl. The private journal
(data/llm_risk/journal, git-ignored) is read if present; otherwise only the committed
week02 result files are used.

Usage: python -X utf8 -I replay_checks.py <repo_root> <out_json>
"""
import collections
import glob
import json
import pathlib
import re
import sys

R = pathlib.Path(sys.argv[1])
OUT = sys.argv[2]
res = {}

# F-DOM-BID-TRAILING-DOT: 국내 호가 cum_trd_amt "11453180."
forms = collections.Counter()
examples = []
life = []
rt_empty = rows = 0
journal = sorted(glob.glob(str(R / "data/llm_risk/journal/*.jsonl")))
for f in journal:
    for line in open(f, encoding="utf-8", errors="replace"):
        if '"raw_http"' not in line:
            continue
        try:
            o = json.loads(line)
        except Exception:
            continue
        p = o.get("payload", {})
        body = p.get("body")
        if not isinstance(body, dict):
            continue
        api = p.get("api")
        if api == "price-bid":
            v = str(body.get("cum_trd_amt", ""))
            k = "int_trailing_dot" if v.endswith(".") else ("decimal_1" if re.match(r"^\d+\.\d$", v) else "other")
            forms[k] += 1
            if k == "int_trailing_dot" and len(examples) < 3:
                examples.append({"received_at": p.get("received_at"), "sym": body.get("sym"), "cum_trd_amt": v})
        if api == "price":
            life.append({"received_at": p.get("received_at"), "sym": body.get("sym_exch"), "high_pric": body.get("high_pric"), "life_high_pric": body.get("life_high_pric"), "high_pric_dt": body.get("high_pric_dt"), "low_pric": body.get("low_pric"), "life_low_pric": body.get("life_low_pric"), "low_pric_dt": body.get("low_pric_dt")})
        if api == "chart-minute":
            for r in body.get("Occurs1", []):
                rows += 1
                rt_empty += r.get("occurs1_rt") == ""
res["domestic_price_bid_cum_trd_amt_formats"] = {"counts": dict(forms), "examples": examples, "journal_files": len(journal)}
res["domestic_price_life_high_vs_day_high"] = {"samples": life, "violations": sum(1 for x in life if x["life_high_pric"] and x["high_pric"] and float(x["life_high_pric"]) < float(x["high_pric"]))}
# committed week02 results: chart-minute occurs1_rt
w2rows = w2empty = 0
for f in glob.glob(str(R / "week02/results/*/cutoff_data.json")) + glob.glob(str(R / "week02/results/*/post_trade_data.json")):
    d = json.load(open(f, encoding="utf-8"))
    for r in (d.get("market_response") or {}).get("Occurs1", []):
        w2rows += 1
        w2empty += r.get("occurs1_rt") == ""
res["domestic_chart_minute_occurs1_rt_empty"] = {"journal_rows": rows, "journal_empty": rt_empty, "week02_committed_rows": w2rows, "week02_committed_empty": w2empty}
# week02 events: price-bid 400 ETR023
etr = []
for f in sorted(glob.glob(str(R / "week02/results/*/events.jsonl"))):
    for line in open(f, encoding="utf-8", errors="replace"):
        if "ETR023" in line:
            o = json.loads(line)
            etr.append({"file": f.split("results")[-1].replace("\\", "/"), "recorded_at": o.get("recorded_at"), "api": o.get("api"), "http_status": o.get("http_status"), "codes": o.get("codes")})
res["week02_price_bid_ETR023_events"] = etr
# third-party fixtures (local copy of nh-futures-open-api) — overseas chart sym empty
tp = []
for f in glob.glob(str(R / "nh-futures-open-api-main/tests/fixtures/nh/overseas_chart-*/**/*.json"), recursive=True):
    d = json.load(open(f, encoding="utf-8"))
    resp = d.get("response") or {}
    if isinstance(resp, dict) and "nrec" in resp:
        tp.append({"file": f.split("fixtures/nh/")[-1].replace("\\", "/"), "collected_at": d.get("collected_at"), "env": d.get("environment"), "request_cidx_yn": (d.get("request") or {}).get("cidx_yn"), "sym_in_response": resp.get("sym"), "nxt_key": resp.get("nxt_key"), "nrec": resp.get("nrec")})
res["thirdparty_overseas_chart_sym_field"] = tp
json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps({k: (v if not isinstance(v, dict) or "samples" not in v else {"violations": v["violations"], "n": len(v["samples"])}) for k, v in res.items()}, ensure_ascii=False)[:1500])
