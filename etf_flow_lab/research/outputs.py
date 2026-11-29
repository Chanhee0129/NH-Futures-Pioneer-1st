"""Build tabular deliverables: ETF_UNIVERSE.csv, NH_FUTURES_MAPPING.csv, BACKTEST_COMPARISON.csv,
DATA_COVERAGE (json), DATA_MANIFEST.json, and the website summary (artifacts/site_summary.json)."""
from __future__ import annotations

import csv
import json

import pandas as pd

from etf_flow_lab.data.normalizers.exposure_panel import contract_expiry
from etf_flow_lab.settings import ARTIFACTS, CONFIGS, PKG, REPORTS, now_kst_iso, read_json, sha256_file, write_json

DATA = ARTIFACTS / "data"
RES = ARTIFACTS / "research"

DATA_SOURCE = {"0194M0": "ACE papi (PDF)", "0194T0": "ACE papi (PDF)", "0193K0": "PLUS api (PDF+NAV+close)",
               "0193L0": "PLUS api (PDF+NAV+close)", "0197W0": "SOL api (PDF, 403 after 06-11)",
               "0197X0": "SOL api (PDF, 403 after 06-11)"}
BLOCKED = {"KODEX": "Cloudflare challenge (429)", "TIGER": "HTTP 500 to plain requests", "KIWOOM": "TLS verification failure",
           "RISE": "no public JSON endpoint", "1Q": "no public JSON endpoint"}


def etf_universe() -> pd.DataFrame:
    seed = read_json(CONFIGS / "etf_universe_seed.json")
    labels = read_json(PKG / "disclosures" / "evaluation" / "reference_labels.json")["labels"]
    exp = pd.read_parquet(DATA / "exposure_panel.parquet")
    latest = exp.sort_values("pdf_date").groupby("etf_code").tail(1).set_index("etf_code")
    cov = exp.groupby("etf_code")["pdf_date"].agg(["min", "max", "count"])
    nav = pd.read_parquet(DATA / "etf_nav_plus.parquet")
    rows = []
    for e in seed["etfs"]:
        c = e["code"]
        lab = labels.get(c)
        l = latest.loc[c] if c in latest.index else None
        has = c in cov.index
        n_nav = int((nav["etf_code"] == c).sum())
        eligibility = ("R0+H1+H2 (PDF+NAV)" if n_nav else "H1/H2 descriptive (PDF only)") if has else "NOT ELIGIBLE: no data source"
        rows.append({
            "etf_name": e["name"], "code": c, "isin": e["isin"], "isin_status": e["isin_status"], "manager": e["manager"],
            "brand": e["brand"], "underlying": e["underlying"], "listed": e["listed"],
            "target_leverage": lab["target_leverage"][0] if lab else e["leverage"],
            "leverage_source": f"{lab['doc']} p{lab['target_leverage'][1]}" if lab else "manager page",
            "benchmark": lab["benchmark_index"][0] if lab else e["benchmark"],
            "benchmark_type": lab["benchmark_type"][0] if lab else e["benchmark_type"],
            "creation_unit": lab["creation_unit"][0] if lab else e["cu"],
            "futures_usage_type": lab["futures_usage_type"][0] if lab else "UNKNOWN",
            "aum_krw": "NO DATA (history not available without login)",
            "latest_pdf_date": l.name if l is not None else None,
            "latest_futures_exposure": round(float(l["fe"]), 4) if l is not None else None,
            "latest_stock_weight": round(float(l["stock_w"]), 4) if l is not None else None,
            "latest_near_contract": l.get("c0_contract") if l is not None else None,
            "latest_near_weight": round(float(l["c0_w"]), 4) if (l is not None and pd.notna(l.get("c0_w"))) else None,
            "latest_far_contract": l.get("c1_contract") if (l is not None and pd.notna(l.get("c1_contract"))) else None,
            "latest_far_weight": round(float(l["c1_w"]), 4) if (l is not None and pd.notna(l.get("c1_w"))) else None,
            "pdf_days": int(cov.loc[c, "count"]) if has else 0,
            "data_period": f"{cov.loc[c, 'min']}..{cov.loc[c, 'max']}" if has else None,
            "nav_days": n_nav, "data_source": DATA_SOURCE.get(c, f"BLOCKED: {BLOCKED.get(e['brand'], 'n/a')}"),
            "nh_link": f"{seed['underlyings'][e['underlying']]['nh_prefix']}xx000 (NH domestic stock futures)",
            "rule_status": "SOURCE_VERIFIED (prospectus)" if lab else "MANAGER_PAGE_ONLY",
            "research_eligibility": eligibility})
    df = pd.DataFrame(rows)
    df.to_csv(REPORTS / "ETF_UNIVERSE.csv", index=False, encoding="utf-8-sig")
    return df


def nh_mapping() -> pd.DataFrame:
    meta = read_json(DATA / "nh" / "collection_meta.json")
    rows = []
    for und, pre, name in (("005930", "A11", "삼성전자"), ("000660", "A50", "SK하이닉스")):
        for ym, label in (("6C", "2026-12"), ("71", "2027-01"), ("72", "2027-02"), ("73", "2027-03"), ("76", "2027-06"),
                          ("79", "2027-09")):
            code = f"{pre}{ym}000"
            d = meta["series"].get(f"daily:{code}", {})
            mn = meta["series"].get(f"minute:{code}", {})
            rows.append({"underlying": und, "name": name, "contract_month": label, "nh_code": code,
                         "expiry_nh_master": str(contract_expiry(code)), "multiplier": 10,
                         "tick_rule": "KRX table (100 KRW for 50k-200k, 500 for 200k-500k, 1,000 >= 500k)",
                         "daily_rows": d.get("rows"), "daily_first": d.get("first"), "daily_last": d.get("last"),
                         "minute_rows": mn.get("rows"), "minute_first": mn.get("first"), "minute_last": mn.get("last"),
                         "status": "LIVE"})
        for ym, label in (("66", "2026-06"), ("67", "2026-07"), ("68", "2026-08"), ("69", "2026-09"), ("6A", "2026-10"),
                          ("6B", "2026-11")):
            code = f"{pre}{ym}000"
            rows.append({"underlying": und, "name": name, "contract_month": label, "nh_code": code,
                         "expiry_nh_master": str(contract_expiry(code)), "multiplier": 10, "tick_rule": "KRX table",
                         "daily_rows": 0, "minute_rows": 0, "status": "EXPIRED: NH returns 0 rows; daily closes recovered "
                                                                       "from fund baskets on held days"})
        c = meta["series"].get(f"minute:{und}_CONT", {})
        rows.append({"underlying": und, "name": name, "contract_month": "continuous front month", "nh_code": f"{pre}6C000 cidx_yn=1",
                     "minute_rows": c.get("rows"), "minute_first": c.get("first"), "minute_last": c.get("last"),
                     "daily_rows": meta["series"].get(f"daily:{und}_CONT", {}).get("rows"),
                     "status": "minute OK (unadjusted, verified vs basket prices); DAILY continuous is stale on DEMO (107,800, zero volume) -> unusable"})
    df = pd.DataFrame(rows)
    df.to_csv(REPORTS / "NH_FUTURES_MAPPING.csv", index=False, encoding="utf-8-sig")
    return df


def backtest_comparison() -> pd.DataFrame:
    h1 = read_json(RES / "h1_results.json")
    h2 = read_json(RES / "h2_results.json")
    rows = []
    for key, v in h1["test"].items():
        arm, und, split = key.split(":")
        for cm, p in v.items():
            rows.append({"study": "H1 daily reset", "arm": arm, "underlying": und, "split": split, "cost_model": cm,
                         "trades": p.get("trades"), "gross_krw": p.get("gross_krw"), "net_krw": p.get("net_krw"),
                         "win_rate": p.get("win_rate"), "sharpe_ann": p.get("sharpe_daily_ann"),
                         "max_dd_krw": p.get("max_dd_krw"), "cost_per_trade": p.get("cost_per_trade"),
                         "breakeven_cost_per_trade": p.get("breakeven_cost_per_trade"),
                         "mean_net_ci95": json.dumps(p.get("mean_net_ci95")),
                         "params": json.dumps(h1["selection"][arm]), "status": "NO-GO" if not h1["gate4"][arm]["passed"] else "CANDIDATE"})
    for cm, p in h2.get("R0_calendar_spread_research_only", {}).items():
        rows.append({"study": "H2 contract roll", "arm": "R0", "underlying": "both", "split": "all (retrospective)",
                     "cost_model": cm, "trades": p["n"], "gross_krw": p["gross_krw"], "net_krw": p["net_krw"],
                     "status": f"{h2['status']} (closing-auction fills unverified)"})
    for arm, why in (("B3", "creations/redemptions unavailable"), ("PROPOSED", "AUM history unavailable")):
        rows.append({"study": "H1 daily reset", "arm": arm, "status": f"NOT EVALUATED: {why}"})
    for arm in ("R1", "R2", "PROPOSED"):
        rows.append({"study": "H2 contract roll", "arm": arm, "status": "NOT EVALUATED: shares outstanding / AUM unavailable"})
    rows.append({"study": "LLM contribution", "arm": "D0 vs D2 rules -> H1/H2", "status":
                 "IDENTICAL: H1/H2 inputs (leverage list, roll timing from baskets) are the same with or without the LLM"})
    df = pd.DataFrame(rows)
    df.to_csv(REPORTS / "BACKTEST_COMPARISON.csv", index=False, encoding="utf-8-sig")
    return df


def manifest() -> dict:
    files = []
    for p in sorted((DATA).rglob("*.parquet")) + sorted((ARTIFACTS / "research").glob("*")):
        if p.is_file():
            files.append({"path": str(p.relative_to(PKG)).replace("\\", "/"), "bytes": p.stat().st_size,
                          "sha256": sha256_file(p),
                          "tracked_in_git": p.suffix == ".json" and p.parent.name == "research"})
    reg = read_json(ARTIFACTS / "disclosures" / "document_registry.json")
    m = {"generated_at": now_kst_iso(),
         "policy": "KRX Open API / data.go.kr responses (no-redistribution terms), raw NH responses, manager PDF/NAV data, disclosure PDFs/text and graph snapshots are NOT committed "
                   "(licence/redistribution terms unknown or copyrighted). Re-create with the commands below.",
         "recreate": ["python -m etf_flow_lab.data.collectors.managers --start 2026-05-27 --end 2026-11-27",
                      "python -m etf_flow_lab.data.collectors.nh_futures",
                      "python -m etf_flow_lab.disclosures.collect",
                      "python -m etf_flow_lab.data.normalizers.exposure_panel",
                      "python -m etf_flow_lab.graph.build", "python -m etf_flow_lab.research.r0_replication",
                      "python -m etf_flow_lab.research.h1_reset", "python -m etf_flow_lab.research.h2_roll",
                      "python -m etf_flow_lab.research.outputs",
                      "# Phase 2 (2026-11-29)",
                      "python -m etf_flow_lab.data.collectors.nh_controls --since 20251201",
                      "python -m etf_flow_lab.research.price_crosscheck",
                      "python -m etf_flow_lab.research.h3_reversal",
                      "# needs the user's KRX AUTH_KEY (reports/KRX_DATA_ACCESS.md):",
                      "python -m etf_flow_lab.data.collectors.krx --what etf --start 20260527 --end 20261127",
                      "python -m etf_flow_lab.data.collectors.krx --what futures --start 20100104 --end 20261127",
                      "python -m etf_flow_lab.data.normalizers.krx_panels",
                      "python -m etf_flow_lab.research.phase2_flow",
                      "# Phase 3 (2026-11-29) — data.go.kr key (DATA_GO_KR_SERVICE_KEY) while KRX approval is pending:",
                      "python -m etf_flow_lab.data.collectors.krx --what etf --source datagokr --start 20260501 --end 20261201",
                      "python -m etf_flow_lab.data.collectors.krx --what futures --source datagokr --start 20200101 --end 20261127",
                      "python -m etf_flow_lab.data.normalizers.krx_panels",
                      "python -m etf_flow_lab.research.price_crosscheck",
                      "python -m etf_flow_lab.research.phase2_flow",
                      "python -m etf_flow_lab.research.phase3",
                      "python -m etf_flow_lab.research.phase2_tables"],
         "documents": [{"doc_id": d["doc_id"], "url": d["url"], "sha256": d["sha256"], "pages": d["pages"]}
                       for d in reg["documents"]],
         "files": files}
    write_json(REPORTS / "DATA_MANIFEST.json", m)
    return m


def site_summary() -> dict:
    uni = pd.read_csv(REPORTS / "ETF_UNIVERSE.csv")
    ext = read_json(ARTIFACTS / "disclosures" / "extraction_eval_summary.json")
    ledger = read_json(ARTIFACTS / "llm" / "LLM_COST_LEDGER.json", {})
    r0 = read_json(RES / "r0_results.json")
    h1 = read_json(RES / "h1_results.json")
    h2 = read_json(RES / "h2_results.json")
    s = {"generated_at": now_kst_iso(),
         "kpi": {"etfs_total": int(len(uni)), "etfs_with_data": int((uni["pdf_days"] > 0).sum()),
                 "etfs_with_nav": int((uni["nav_days"] > 0).sum()),
                 "futures_contracts_mapped": 12, "rules_verified_fields": 96,
                 "doc_coverage": f"{int((uni['rule_status'] != 'MANAGER_PAGE_ONLY').sum())} / 16",
                 "valid_strategies": sum(bool(v["passed"]) for v in h1["gate4"].values()),
                 "external_llm_usd": (ledger.get("totals") or {}).get("billed_estimate_usd_list_price"),
                 "external_llm_calls": (ledger.get("totals") or {}).get("external_calls"),
                 "local_llm": "Qwen3-8B 로컬 벤치마크 (0 USD) · 운영 추출은 GPT-first"},
         "gates": {"G1_data_ready": "DATA LIMITED", "G2_mechanism": "PARTIAL: R0 replicated; H1/H2 not supported",
                   "G3_llm_value": "LIMITED: D2 most accurate extraction, no change to strategy inputs",
                   "G4_trading_candidate": "FAILED (NO-GO)"},
         "r0_verdict": r0["verdict"], "h2_status": h2["status"], "extraction": ext}
    write_json(ARTIFACTS / "site_summary.json", s)
    return s


def main():
    etf_universe()
    nh_mapping()
    backtest_comparison()
    manifest()
    print(json.dumps(site_summary()["kpi"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
