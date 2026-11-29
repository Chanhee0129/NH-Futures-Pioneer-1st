"""Track 1 (domestic) — apply the pre-registered Gates A/B/C (configs/track1_kr.json, unchanged from Phase 1) to the
KRX panel, compare the three data environments, and prepare (not run) the 40-factor LLM generation plan.

  python -m futures_alpha_graph.track1.kr_gates
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

KR = ARTIFACTS / "track1_dataset" / "kr"
T1 = ARTIFACTS / "track1_dataset"
REP = PKG / "reports" / "track1_dataset_audit"
CFG = read_json(PKG / "configs" / "track1_kr.json")
PRICE = {"claude-opus-5-5": (4.0, 20.0)}          # research/llm.py PRICE_PER_MTOK (USD per million tokens)
MODEL_CUTOFF = "2026-06"                          # knowledge cutoff of the configured generating model


def llm_estimate() -> dict:
    """Paper protocol: one conversation, 'generate another factor' 40 times, schema re-sent every 10 factors.
    Token assumptions from the measured B2 calls (schema ~1,000 tokens, ~400-800 output tokens per factor)."""
    schema, per_out, turns = 1500, 800, 40
    inp = sum(schema + (k - 1) * (per_out + 60) for k in range(1, turns + 1))
    out = turns * per_out
    pin, pout = PRICE["claude-opus-5-5"]
    base = inp / 1e6 * pin + out / 1e6 * pout
    return {"protocol": "sequential single conversation, 40 turns, schema only (no prices, returns or results)",
            "input_tokens_est": int(inp), "output_tokens_est": int(out), "cost_usd_est": round(base, 2),
            "cost_usd_upper_with_retries_x1_5": round(base * 1.5, 2), "pilot_5_factors_usd_est": round(base * 5 / 40 * 1.2, 2),
            "measured_reference": "B2 paper-schema runs: 20 factors in 2 calls, about USD 0.31",
            "model": "claude-opus-5-5 (configured in research/llm.py; the paper used a GPT model — a GPT run needs a separate key and is not configured)",
            "budget": read_json(ARTIFACTS / "llm" / "budget_snapshot.json", None) or "USD 50 project cap, USD 1.9617 spent"}


def main():
    s = read_json(KR / "kr_summary.json")
    a = read_json(KR / "kr_audit.json", {})
    f = read_json(KR / "kr_factors.json", {})
    counts = pd.read_csv(REP / "KR_DAILY_CROSS_SECTION_COUNTS.csv", index_col=0, parse_dates=True)
    years = s["years"]
    eval_months_after_cutoff = int((pd.Timestamp(s["last_date"]) - pd.Timestamp(MODEL_CUTOFF + "-01")).days / 30.4)
    cov = s["coverage_ok_rows"]
    checks = {c["check"]: c["value"] for c in a.get("checks", [])}
    lookahead_ok = (f.get("factors_43_lookahead_pass", 0) == f.get("factors_43_computed", -1)) and \
                   (checks.get("K6 MAIN identical under prefix truncation") or 0) >= 0.999
    B = CFG["gates"]["B_adapted"]
    A = CFG["gates"]["A_paper_level"]
    gate_b = {
        "history_years": {"need": f">= {B['history_years_min']}", "value": years, "pass": years >= B["history_years_min"]},
        "series": {"need": f">= {B['series_min']}", "value": s["series_ever_eligible"], "pass": s["series_ever_eligible"] >= B["series_min"]},
        "median_daily_valid_series": {"need": f">= {B['median_daily_valid_series_min']}", "value": s["median_daily_series_eligible"],
                                      "pass": s["median_daily_series_eligible"] >= B["median_daily_valid_series_min"]},
        "variables_ohlcv_and_term_structure": {"need": B["variables_min"],
                                               "value": f"OHLC {cov['ohlc']:.0%}, second contract on {s['median_daily_second_eligible']:.0f} series/day",
                                               "pass": cov["ohlc"] >= 0.9 and s["median_daily_second_eligible"] >= 10},
        "evaluation_months": {"need": f">= {B['evaluation_months_min']}", "value": int(years * 12 - 12 - 24), "pass": years * 12 - 12 - 24 >= B["evaluation_months_min"]},
        "continuous_leading": {"need": "leading contract at least", "value": "MAIN by open interest t-1", "pass": True},
        "lookahead_tests": {"need": "pass", "value": lookahead_ok, "pass": bool(lookahead_ok)},
    }
    gate_a = {
        "series_104": {"ideal": A["series_ideal"], "value": s["series_ever_eligible"], "pass": s["series_ever_eligible"] >= A["series_ideal"]},
        "history_15y": {"ideal": A["history_years_ideal"], "value": years, "pass": years >= A["history_years_ideal"]},
        "median_daily_100": {"ideal": A["median_daily_valid_series_ideal"], "value": s["median_daily_series_eligible"],
                             "pass": s["median_daily_series_eligible"] >= A["median_daily_valid_series_ideal"]},
        "variables": {"ideal": A["variables"], "value": {k: round(v, 3) for k, v in cov.items()},
                      "pass": all(cov[k] >= 0.9 for k in ("spot_price", "amount_gt0", "ohlc"))},
        "leading_and_secondary": {"value": f"{s['median_daily_products_with_main_and_second']:.0f} products/day with both", "pass": s["median_daily_products_with_main_and_second"] >= 40},
        "independent_evaluation_after_model_cutoff": {"value": f"{eval_months_after_cutoff} months", "pass": eval_months_after_cutoff >= 12},
    }
    first_train = counts[counts.index <= counts.index.min() + pd.DateOffset(years=2)]
    gate_c = {
        "historical leading contracts missing": False,
        "too few valid products in the training period": bool(first_train.n_series[first_train.n_series > 0].median() < B["median_daily_valid_series_min"]),
        "most core financial variables missing": not (cov["spot_price"] >= 0.5 and cov["amount_gt0"] >= 0.5),
        "long history built only from currently listed deferred contracts": False,
        "look-ahead not removed": not lookahead_ok,
        "no independent evaluation period possible": years * 12 - 12 - 24 < B["evaluation_months_min"],
    }
    a_pass = all(v["pass"] for v in gate_a.values())
    b_pass = all(v["pass"] for v in gate_b.values())
    c_hit = any(gate_c.values())
    verdict = "PAPER-LEVEL GO" if a_pass and not c_hit else ("ADAPTED GO (KRX)" if b_pass and not c_hit else "DATA NO-GO")
    # three data environments
    ov = read_json(T1 / "quality" / "track1_summary.json", {})
    envs = pd.DataFrame([
        {"environment": "NH-only (Phase 1, overseas + domestic connected)", "history": "OHLCV 2021-10~ (OV) / 2021-12~ (KR); close 2011~ (OV)",
         "median_daily_series": "94 (OV full) / 103 (OV+KR)", "second_contract": "none", "spot_basis": "free FRED on 11 families (~20%)",
         "amount": "none (proxy only)", "open_interest": "domestic only, no history", "expired_contracts": "not served"},
        {"environment": "data.go.kr-only (KRX)", "history": f"{s['first_date']} ~ {s['last_date']} ({years} y), every listed contract",
         "median_daily_series": f"{s['median_daily_series_eligible']:.0f} (MAIN {s['median_daily_main_eligible']:.0f} + SECOND {s['median_daily_second_eligible']:.0f})",
         "second_contract": f"yes ({s['median_daily_second_eligible']:.0f} eligible/day)", "spot_basis": f"sptPrc on {cov['spot_price']:.0%} of rows",
         "amount": f"measured trPrc on {cov['amount_gt0']:.0%} of rows", "open_interest": f"{cov['open_interest']:.0%}", "expired_contracts": "yes (all, since 2020-01-02)"},
        {"environment": "NH + data.go.kr", "history": "KRX 2020~ full schema + NH overseas connected (close 2011~, OHLCV 2021-10~)",
         "median_daily_series": f"{s['median_daily_series_eligible']:.0f} KRX + ~94 overseas (overseas without second/spot/amount)",
         "second_contract": "KRX yes / overseas no", "spot_basis": "KRX yes / overseas partial", "amount": "KRX measured / overseas none",
         "open_interest": "KRX yes / overseas no", "expired_contracts": "KRX yes / overseas no"},
    ])
    envs.to_csv(REP / "KR_DATA_ENVIRONMENT_COMPARISON.csv", index=False, encoding="utf-8")
    causes = pd.DataFrame([
        {"failure_cause": "training-period product shortage (Track A: 3.6 products)", "nh_only": "solved by connected series (Phase 1)",
         "data_go_kr": f"solved: {first_train.n_series[first_train.n_series > 0].median():.0f} eligible series/day in the first two years"},
        {"failure_cause": "long OHLCV missing", "nh_only": "OHLCV only from 2021-10", "data_go_kr": f"OHLCV from {s['first_date']} ({years} y), not 2010"},
        {"failure_cause": "no second contract", "nh_only": "not served", "data_go_kr": "solved (every listed month, roles by OI t-1)"},
        {"failure_cause": "no spot / basis", "nh_only": "~20% via FRED", "data_go_kr": f"solved for KRX: sptPrc {cov['spot_price']:.0%}"},
        {"failure_cause": "no traded amount", "nh_only": "proxy only", "data_go_kr": f"solved for KRX: trPrc {cov['amount_gt0']:.0%}"},
        {"failure_cause": "deferred-month (원월물) history problem", "nh_only": "solved overseas by connected series", "data_go_kr": "solved: expired contracts served, history not built from listed deferred months"},
        {"failure_cause": "look-ahead", "nh_only": "prefix tests pass", "data_go_kr": "prefix tests " + ("pass" if lookahead_ok else "FAIL")},
    ])
    causes.to_csv(REP / "KR_FAILURE_CAUSES_STATUS.csv", index=False, encoding="utf-8")
    out = {"generated_at": now_kst_iso(), "gate_a": gate_a, "gate_b": gate_b, "gate_c": gate_c,
           "gate_a_pass": a_pass, "gate_b_pass": b_pass, "gate_c_hit": c_hit, "verdict": verdict,
           "previous_verdict_overseas": "DATA NO-GO (unchanged: overseas term structure still missing)",
           "llm_plan": llm_estimate(), "llm_calls": 0, "nh_orders": 0, "payments": 0}
    write_json(KR / "kr_gates.json", out)
    print(verdict, {k: v["pass"] for k, v in gate_b.items()}, {k: v["pass"] for k, v in gate_a.items()}, gate_c)


if __name__ == "__main__":
    main()
