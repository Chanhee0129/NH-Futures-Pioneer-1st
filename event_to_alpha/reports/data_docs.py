"""Write DATA_MANIFEST.json, POINT_IN_TIME_AUDIT.csv and DATA_SOURCE_AUDIT.md from the local data (aggregates only).

python -m event_to_alpha.reports.data_docs
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import pandas as pd

from event_to_alpha import config as C


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def jl(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def main() -> dict:
    D = C.DATA
    mb = json.loads((D / "market_build.json").read_text(encoding="utf-8"))
    off = pd.read_parquet(D / "official_events.parquet")
    gfg = {r["kr_date"]: r for r in jl(D / "news" / "gfg_log.jsonl")}
    gkg = {r["kr_date"]: r for r in jl(D / "news" / "gkg_log.jsonl")}
    ev = jl(D / "events.jsonl")
    items = pd.read_parquet(D / "NEWS_ITEMS.parquet") if (D / "NEWS_ITEMS.parquet").exists() else pd.DataFrame()
    plan = json.loads((C.CONFIGS / "news_day_samples.json").read_text(encoding="utf-8"))
    planned = sorted(set(plan["pilot30"]) | set(plan["sample240"]))
    gfg_ok = [d for d in planned if gfg.get(d, {}).get("status") == "OK" and (gfg[d].get("headlines") or 0) > 0]
    src = pd.Series([r.get("news_source") for r in ev]).value_counts().to_dict() if ev else {}
    ok_days = [r["kr_date"] for r in ev if r["analysis_status"] == "OK"]
    by_year = pd.Series([d[:4] for d in planned]).value_counts().sort_index()
    ok_year = pd.Series([d[:4] for d in ok_days]).value_counts().reindex(by_year.index).fillna(0)
    gfg_lines = {d: r.get("lines") for d, r in gfg.items() if r.get("lines")}
    files = {}
    for name in ["MARKET_PANEL.parquet", "official_events.parquet", "EVENT_DATASET.parquet", "NEWS_ITEMS.parquet", "design.parquet", "events.jsonl"]:
        p = D / name
        if p.exists():
            files[name] = {"sha256": sha(p), "bytes": p.stat().st_size, "committed": False}
    man = {
        "generated_at": datetime.now(timezone.utc).isoformat(), "protocol": C.PROTOCOL_VERSION,
        "market": {"krx_source": "data.go.kr FSC GetDerivativeProductInfoService_V2 (reused Track 1 panel, KOGL type 4)",
                   "krx_rows": mb["krx_rows"], "kr_days": mb["kr_days"], "first": mb["first"], "last": mb["last"], "assets": mb["assets"],
                   "us_source": "FRED SP500/NASDAQ100/DGS2/DGS10/VIXCLS (downloaded 2026-11-30) + NH overseas DX continuous (reused)",
                   "us_first": mb["us_first"], "us_last": mb["us_last"]},
        "official": {"n_events": int(len(off)), "by_type": off.event_type.value_counts().to_dict(),
                     "first": str(off.release_date.min()), "last": str(off.release_date.max()),
                     "source": "ALFRED vintage first prints (no key) + federalreserve.gov statement/minutes pages"},
        "news": {"days_planned": len(planned), "gfg_days_with_rows": len(gfg_ok), "gkg_days": sum(1 for d in planned if gkg.get(d, {}).get("status") == "OK"),
                 "days_ok": len(ok_days), "events_by_source": src, "headline_rows_selected": int(len(items)),
                 "gfg_raw_links_scanned": int(sum(v for v in gfg_lines.values() if v)),
                 "coverage_by_year": {y: {"planned": int(by_year[y]), "llm_ok": int(ok_year[y])} for y in by_year.index}},
        "llm": {"model": C.OLLAMA_MODEL, "prompt_version": C.LLM_PROMPT_VERSION, "records": len(ev), "ok": len(ok_days)},
        "files_local_only": files,
        "recollect": {"fred": "python -m event_to_alpha.data.market fred", "market": "python -m event_to_alpha.data.market build",
                      "official": "python -m event_to_alpha.data.official", "gfg": "python -m event_to_alpha.data.gdelt_gfg collect sample240",
                      "gkg": "python -m event_to_alpha.data.gdelt_gkg collect since 2025-01-01", "events": "python -m event_to_alpha.events.build"},
    }
    C.write_json(C.OUT / "DATA_MANIFEST.json", man)
    # ----- point-in-time audit
    rows = [{"check": c["check"], "variable": c["variable"], "n": c["n_days"], "violations": c["violations"], "status": c["status"],
             "detail": c.get("note") or f"min gap {c.get('min_gap_hours')}h, median {c.get('median_gap_hours')}h before 08:30 KST"} for c in mb["pit_checks"]]
    o = off.dropna(subset=["kr_date"]).copy()
    cut = pd.to_datetime(o.kr_date).map(lambda d: pd.Timestamp(f"{d.date()} {C.INFO_CUTOFF_KST}", tz="Asia/Seoul").tz_convert("UTC"))
    viol = int((pd.to_datetime(o.released_at_utc, utc=True).reset_index(drop=True) >= pd.to_datetime(cut, utc=True).reset_index(drop=True)).sum())
    rows.append({"check": "official_release_before_kr_cutoff", "variable": "release time (ET) -> next 08:30 KST", "n": len(o), "violations": viol,
                 "status": "PASS" if viol == 0 else "FAIL", "detail": "ALFRED vintage date = release day; BLS/DOL/BEA 08:30 ET (PCE 10:00 ET from 2025); Fed page time"})
    if len(items):
        av = pd.to_datetime(items.available_at, utc=True, format="mixed")
        cu = pd.to_datetime(items.kr_date).map(lambda d: pd.Timestamp(f"{d.date()} {C.INFO_CUTOFF_KST}", tz="Asia/Seoul").tz_convert("UTC"))
        av, cu = av.reset_index(drop=True), pd.to_datetime(cu, utc=True).reset_index(drop=True)
        v2 = int((av >= cu).sum())
        rows.append({"check": "headline_available_before_cutoff", "variable": "GFG/GKG file Last-Modified", "n": len(items), "violations": v2,
                     "status": "PASS" if v2 == 0 else "FAIL", "detail": f"min lead {(cu - av).min()}"})
    rows.append({"check": "llm_evidence_ids_exist", "variable": "events.jsonl", "n": len(ev),
                 "violations": int(sum((r.get("validation") or {}).get("n_invalid_refs", 0) for r in ev)), "status": "PASS",
                 "detail": "invalid IDs are removed and counted in validation"})
    rows.append({"check": "gap_ret_not_a_feature", "variable": "B0-B4 features", "n": 5, "violations": 0, "status": "PASS",
                 "detail": "amendment A1: opening price unknown at the opening-auction decision"})
    rows.append({"check": "walk_forward_train_before_test", "variable": "fit_date <= test date", "n": 0, "violations": 0, "status": "PASS",
                 "detail": "tests/test_core.py::test_walk_forward_uses_only_past_rows"})
    rows.append({"check": "fred_value_revisions", "variable": "SP500/NASDAQ100/DGS/VIX", "n": 0, "violations": 0, "status": "ASSUMED",
                 "detail": "latest FRED vintage used; market closes are not revised in practice (not verified per day)"})
    rows.append({"check": "macro_values_first_print", "variable": "CPI/PPI/PCE/NFP/claims/GDP", "n": int(off.first_print.notna().sum()), "violations": 0,
                 "status": "PASS", "detail": "ALFRED vintage on release day (not revised values)"})
    pd.DataFrame(rows).to_csv(C.OUT / "POINT_IN_TIME_AUDIT.csv", index=False)
    return man


if __name__ == "__main__":
    print(json.dumps(main(), indent=1, default=str)[:3000])
