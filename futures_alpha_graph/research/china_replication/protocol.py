"""China replication — research protocol and Stage-2 gates, frozen BEFORE any China factor performance is computed.

  python -m futures_alpha_graph.research.china_replication.protocol freeze

Writes configs/china_replication.json + configs/china_replication.sha256. evaluate.py refuses to run if the file changed.
The 39 factor expressions are NOT redefined here: they are read from the frozen configs/track1_paper40.json
(paper40-1.0, sha256 f36e78b9...). No China-specific formula change was needed (all inputs exist in the same units
convention: prices, volume in contracts, amount in CNY, spot in the futures' price unit).
"""
from __future__ import annotations

import hashlib
import json
import sys

from futures_alpha_graph.settings import PKG, now_kst_iso, read_json

CFG = PKG / "configs" / "china_replication.json"
P40 = PKG / "configs" / "track1_paper40.json"


def protocol() -> dict:
    p40 = read_json(P40)
    p40_sha = hashlib.sha256(P40.read_bytes()).hexdigest()
    return {
        "_comment": "Frozen before any China factor return, IC or portfolio statistic was computed. The paper's published numbers were known "
                    "(it is a replication); the Korean results of the same 39 definitions were known. Retrospective study on historical data.",
        "version": "cn-replication-1.0",
        "frozen_at": now_kst_iso(),
        "paper": {"arxiv": "2509.23609v1", "doi": "10.1002/fut.70061", "tables_extracted": "reports/china_replication/PAPER_REFERENCE_TABLES.csv"},
        "factors": {"source": "configs/track1_paper40.json", "version": p40["version"], "sha256": p40_sha,
                    "groups": {"F-A": "class A (3)", "F-AB": "class A + B (26)", "F-ABC": "class A + B + C (39)"},
                    "not_evaluated": "row 37 DMP (class D, not reproducible)",
                    "numbering_conflict": "Table B1 row order = paper factor number (default). Sec. 6.3 calls Factor 7 'FSI' (row 4) and Factor 34 'FMAT' "
                                          "(row 25); one-to-one comparisons are reported for the default mapping only and flagged for rows 4/7/25/34",
                    "china_changes": "none (amount uses exchange-reported traded value; where an exchange did not publish it the factor is missing for that series)"},
        "data": {"panel": "artifacts/china_replication/cn_panel.parquet (git-ignored)",
                 "selection": "MAIN = largest D-1 open interest excluding contracts in their delivery month (CFFEX: leave by the 15th), forward-only; "
                              "SECOND = largest D-1 open interest among contracts expiring after MAIN",
                 "return": "same-contract log close-to-close (no roll gap)",
                 "amount": "measured exchange turnover only (SHFE/INE from 2022, CZCE from 2010-08, CFFEX full, DCE none: Sina has no turnover); "
                           "amount_est = volume x settle x multiplier is an ESTIMATE used only in the labelled sensitivity run",
                 "spot": "100ppi spot (akshare.futures_spot_price, from 2013) and CSI index closes for index futures; varieties whose futures/spot median "
                         "ratio is outside [0.67, 1.5] get no spot (unit mismatch)",
                 "units": "commodity-exchange volume / OI / turnover halved before 2020-01-01 where the measured Jan-2020 / Nov-Dec-2019 daily-volume "
                          "ratio is < 0.65 (bilateral counting)"},
        "universes": {"CN-FULL": "all Table A1 MAIN + SECOND series with a traded, OHLC-valid row on D (point in time)",
                      "CN-MAIN": "MAIN only", "CN-SECOND": "SECOND only", "CN-NODCE": "CN-FULL without DCE (consistent exchange set over time)",
                      "CN-LIQ": "CN-FULL without the bottom third by trailing 20-day median estimated traded value (filter only)",
                      "CN-COMMON": "CN-FULL restricted to series-days with measured amount AND spot (the factor inputs all exist)"},
        "min_series_per_day": 10,
        "portfolio": {"single": "daily top 10% long / bottom 10% short, k = max(1, floor(0.1 n)), equal weight 1/k per leg (gross 2 long-short, 1 long-only); "
                                "ties by stable sort order (assumption: the paper does not state tie handling)",
                      "direction_primary": "as published (higher factor value = long), like the paper's single-factor tables",
                      "direction_secondary": "sign of the factor's long-short annualised gross return in the polarity segment of the same timing",
                      "multi_standardisation": "daily cross-sectional z-score within the universe, clipped at +-3",
                      "static": "polarity = sign of the long-short annualised gross return over the polarity segment (paper Sec. 3.2); composite = mean of polarity x z",
                      "dynamic": "polarity each day = sign of the cumulative gross return (expanding, from the first date) of the factor's single-factor long-short "
                                 "(refLS) or long-only (refLO) strategy, using only returns realised before the decision (lag 1 for T1, 2 for T2/T3/T4)",
                      "portfolios": ["static_LS", "static_LO", "dynamic_LS_refLS", "dynamic_LS_refLO", "dynamic_LO_refLO", "dynamic_LO_refLS"]},
        "timing": {"T0": "factor at D vs the SAME day's return (D-1 close -> D close): leakage detector only",
                   "T1": "signal at the D close, filled at the D close, held to the D+1 close (paper-like DIAGNOSTIC, not executable)",
                   "T2": "D data known after the 15:00 close; enter at the next session open (night session for night-traded products), exit at the following open",
                   "T3": "enter at the D+1 close, exit at the D+2 close (one-day signal delay)",
                   "T4_5": "T2 entry, 5-day holding as 5 staggered tranches (each tranche held 5 sessions open-to-open)",
                   "T4_20": "T2 entry, 20-day holding as 20 staggered tranches",
                   "contract": "the position from D uses the contract chosen at the D close (D+1 role); a role change while a weight is held costs a full roll (close + open)"},
        "costs_per_side": {"C0": "0", "C1a": "2.5bp per side on traded notional (paper's 0.025% read as one-way)",
                           "C1b": "1.25bp per side (paper's 0.025% read as round trip)",
                           "C1P": "5bp of capital per day whenever invested, independent of turnover: the rule implied by the paper's own gross/net tables "
                                  "(see PAPER_IMPLIED_COST.csv; constant 5.00bp/day drag across 80 single-factor portfolios)",
                           "C2": "current exchange fee schedule (akshare.futures_fees_info snapshot, rate + fee per lot / notional) applied to all history: SCENARIO, not historical",
                           "C3": "C2 + 0.5 tick", "C4": "C2 + 1 tick", "C5": "C2 + 2 ticks",
                           "close_today": "not applicable: every design closes on a later trading day (night session belongs to the next trading day)"},
        "periods": {"PAPER_IS": {"polarity": ["2010-01-04", "2017-12-29"], "eval": ["2018-01-02", "2023-04-07"]},
                    "PAPER_OOS_DIAG": {"polarity": ["2023-05-04", "2023-12-31"], "eval": ["2023-05-04", "2024-10-31"],
                                       "note": "as described in Table 10 notes: the polarity window lies INSIDE the evaluation window -> diagnostic only"},
                    "STRICT_OOS": {"polarity": ["2010-01-04", "2023-04-07"], "eval": ["2023-05-04", "2024-10-31"]},
                    "POST": {"polarity": ["2010-01-04", "2024-10-31"], "eval": ["2024-11-01", "2026-11-27"],
                             "note": "after the paper's sample; not a forward test (the paper and our Korean results were already known)"}},
        "metrics": ["Sharpe (daily mean / std x sqrt 252, zero-return days included)", "annualised geometric return (comparable to the paper)",
                    "annualised arithmetic return", "max drawdown", "Newey-West t (lag 5; lag = holding for T4)", "IC (Pearson) and rank IC vs the timing's forward return",
                    "turnover = sum |dW| per day (+ 2|w| on rolls), gross exposure", "break-even cost per side = gross mean / mean turnover"],
        "ipca": {"K": 5, "characteristics": "cross-sectional rank-normalised versions of the raw variables available to GPT (basis/spot, premium, 1/5/20-day return, "
                 "range, open-close, log volume, log amount, volume change, OI change) + constant", "train": "polarity segment", "test": "evaluation window",
                 "investable": "Gamma fixed from training; test factor returns = managed portfolios Z_t Gamma (known at t)",
                 "explanatory": "Gamma re-estimated on the test window (uses test returns -> descriptive only)"},
        "primary": {"group": "F-AB", "portfolios": ["static_LS", "dynamic_LS_refLS"], "universe": "CN-FULL",
                    "reason": "two pre-specified primary tests keep the multiple-testing burden small; everything else is secondary"},
        "gates": {
            "R": {"name": "Replication Supported (approximate replication: no author data or code)",
                  "R1_data": ">= 80% of the 52 Table A1 products have a valid MAIN row on >= 80% of the PAPER_IS eval days on/after their Table A1 listing date, "
                             "and >= 80% of products on >= 90% of the STRICT_OOS eval days (same listing rule); else DATA LIMITED",
                  "R2_implementation": ">= 30 of 39 factors computable on CN-FULL; synthetic positive-signal recovery and placebo tests pass; no future-data dependence (perturbation test)",
                  "R3_direction": "T1 / C0, PAPER_IS: Spearman rank correlation between our 39 single-factor long-short Sharpes and the paper's Table 2 Sharpes > 0 with one-sided p < 0.05, "
                                  "AND both primary portfolios have Sharpe > 0 with Newey-West t > 2 in PAPER_IS AND Sharpe > 0 in STRICT_OOS (T1 / C0)",
                  "pass": "R1 and R2 and R3"},
            "E": {"name": "Executable Signal Supported",
                  "E1_timing": "T2 / C0: at least one primary portfolio has Sharpe > 0 with Newey-West t > 2.24 (Bonferroni, 2 tests) in PAPER_IS, and the same portfolio has Sharpe > 0 in STRICT_OOS and in POST",
                  "E2_paper_cost": "that portfolio under T2 / C1a (2.5bp per side) has net Sharpe > 0 in PAPER_IS, STRICT_OOS and POST",
                  "E3_robustness": "T2 / C1a net Sharpe > 0 in PAPER_IS after (a) restricting to CN-LIQ (bottom third by liquidity removed), (b) removing the days in "
                                   "the top 1% of the portfolio's own |net return|, (c) leaving out each asset class in turn (polarity re-derived); "
                                   "and no asset class contributes > 60% of absolute gross PnL (T2 / C0, PAPER_IS)",
                  "E4_realistic": "T2 / C3 (fee + 0.5 tick) net Sharpe > 0 in STRICT_OOS + POST combined",
                  "pass": "R and E1 and E2 and E3 and E4"},
            "rule": "Stage 2 (US transfer backtests) runs only if R and E pass. Otherwise only US data feasibility and the China-US product mapping are prepared. "
                    "Gates are not changed after results are seen."},
        "llm_calls": 0, "nh_orders": 0, "paid_data": 0}


def freeze() -> dict:
    cfg = protocol()
    CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    h = hashlib.sha256(CFG.read_bytes()).hexdigest()
    (CFG.parent / "china_replication.sha256").write_text(h + "\n", encoding="utf-8")
    return {"sha256": h}


def check() -> dict:
    want = (CFG.parent / "china_replication.sha256").read_text().strip()
    got = hashlib.sha256(CFG.read_bytes()).hexdigest()
    if want != got:
        raise SystemExit(f"china_replication.json changed after freeze: {got} != {want}")
    cfg = read_json(CFG)
    p40 = hashlib.sha256(P40.read_bytes()).hexdigest()
    if p40 != cfg["factors"]["sha256"]:
        raise SystemExit("paper40 factor config changed")
    return cfg


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "freeze":
        print(freeze())
