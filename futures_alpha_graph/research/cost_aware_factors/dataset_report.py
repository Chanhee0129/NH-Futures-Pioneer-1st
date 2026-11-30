"""Cost-aware factors — data deliverables: universe, availability matrix, feature schema, cost matrix, manifest.

  python -m futures_alpha_graph.research.cost_aware_factors.dataset_report
"""
from __future__ import annotations

import glob
import hashlib
import json

import numpy as np
import pandas as pd

from futures_alpha_graph.research.cost_aware_factors import collect_extra, engine, features
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json

OUT = ARTIFACTS / "cost_aware_factors"
REP = PKG / "reports" / "cost_aware_factors"

SCHEMA = {
    "cl/op/hi/lo": ("continuous same-contract return index (close/open/high/low)", "index points", "data.go.kr clpr/mkp/hipr/lopr; NH chart-daily", "D 15:45 close", "ALL"),
    "ret": ("daily log return, same contract", "log return", "derived", "D close", "ALL"),
    "vol": ("contracts traded (day session)", "contracts", "data.go.kr trqu; NH chart-daily", "D close", "ALL"),
    "amt": ("traded value", "KRW", "data.go.kr trPrc only", "D+1 13:00 KST (data.go.kr)", "ALL"),
    "oi": ("open interest", "contracts", "data.go.kr opnint; NH chart-daily", "D close", "ALL"),
    "spot": ("underlying close / basket price / FX spot / stock close", "price", "data.go.kr sptPrc; NH snapshot after close (current only)", "D close", "ALL"),
    "basis, prem": ("spot - futures; (futures - spot)/spot", "price; ratio", "derived", "D close", "ALL"),
    "cl2, term": ("second-contract close; cl2/close - 1", "price; ratio", "data.go.kr; NH chart-daily of the second contract", "D close", "ALL"),
    "dte": ("calendar days to last trading day", "days", "contract calendar (actual for expired, exchange rule otherwise)", "known in advance", "ALL"),
    "carry": ("prem * 365 / dte", "annualised ratio", "derived", "D close", "ALL"),
    "yld": ("KTB futures implied yield (5% coupon, semi-annual notional bond)", "%", "derived from close", "D close", "RATES"),
    "kospi, vkospi, usdkrw": ("KOSPI200 close, VKOSPI close, USD/KRW spot", "index / KRW", "data.go.kr sptPrc of KOSPI200, VKOSPI, USD futures", "D close", "global"),
    "ktb3y, ktb10y": ("3Y / 10Y KTB futures implied yields", "%", "derived", "D close", "global"),
    "us3m, us2y, us10y, vix": ("US Treasury CMT yields; CBOE VIX", "%; index", "FRED DGS3MO/DGS2/DGS10/VIXCLS", "US date t used from KRX date >= t+2 calendar days", "global"),
    "dxy": ("broad US dollar index (H.10)", "index", "FRED DTWEXBGS", "weekly release: t+10 calendar days", "global"),
    "bok": ("Bank of Korea base rate", "%", "bok.or.kr base-rate table", "decision date (announced ~10:00 KST)", "global"),
    "krwrate": ("market-implied KRW short rate = us3m + 100 x annualised USD futures premium", "%", "derived (covered interest parity)", "D close (US part lagged)", "global"),
}

REQUESTED = [  # (asset class, item, status, source / reason)
    ("common", "OHLC, settlement, volume, open interest", "AVAILABLE", "data.go.kr 2020-01-02.. (all contracts incl. expired)"),
    ("common", "measured traded value", "AVAILABLE (history) / NOT IN NH", "data.go.kr trPrc; NH has no amount -> D+1 13:00"),
    ("common", "spot, basis", "AVAILABLE (history) / NH snapshot only", "data.go.kr sptPrc"),
    ("common", "time to expiry, main/second contract", "AVAILABLE", "panel roles + contract calendar"),
    ("common", "multiplier, tick size, tick value, commission", "AVAILABLE", "low-cost study cost matrix (official specs, NH online rates)"),
    ("common", "margin", "NOT AVAILABLE", "KRX/NH margin table not retrieved; no NH call made in this study"),
    ("common", "historical bid/ask spread", "NOT AVAILABLE", "only one NH snapshot session (2026-11-27) -> C5 unverified"),
    ("EQUITY_INDEX", "theoretical price inputs: short rate", "PROXY", "krwrate (CIP-implied) and BOK base rate"),
    ("EQUITY_INDEX", "dividend yield / expected dividends", "NOT AVAILABLE", "no free official daily source; premium embeds it"),
    ("EQUITY_INDEX", "foreign / institutional futures flows, program trading", "NOT AVAILABLE", "KRX data portal requires login; KRX Open API key absent"),
    ("EQUITY_INDEX", "VKOSPI", "AVAILABLE", "spot of VKOSPI futures"),
    ("RATES", "BOK base rate", "AVAILABLE", "bok.or.kr"),
    ("RATES", "KTB 3Y/10Y yields", "PROXY", "implied from KTB futures prices (5% notional coupon, verified on KRX pages)"),
    ("RATES", "KTB 2Y/5Y/30Y cash yields, curve", "NOT AVAILABLE", "ECOS needs an API key (not provided); KOFIA not scripted"),
    ("RATES", "deliverable basket, duration, DV01", "PROXY", "notional-bond duration from implied yield; basket not used"),
    ("RATES", "US Treasury yields", "AVAILABLE", "FRED H.15, lag 2 days"),
    ("RATES", "policy calendar, investor flows", "NOT AVAILABLE", "not collected"),
    ("FX", "USD/KRW, JPY/KRW, EUR/KRW spot", "AVAILABLE", "data.go.kr sptPrc of the currency futures"),
    ("FX", "KRW and foreign short rates, differential", "PROXY", "krwrate (CIP-implied), US 3M from FRED; JPY/EUR rates not collected"),
    ("FX", "US dollar index", "AVAILABLE (weekly release)", "FRED DTWEXBGS, lag 10 days"),
    ("SINGLE_STOCK", "underlying stock close", "AVAILABLE", "data.go.kr sptPrc"),
    ("SINGLE_STOCK", "underlying stock volume, value, market cap", "NOT AVAILABLE", "data.go.kr stock API: key not registered (HTTP 403, 2026-11-30)"),
    ("SINGLE_STOCK", "industry, investor flows, corporate actions, dividends", "NOT AVAILABLE", "no free official source collected"),
]


def sha(p) -> str:
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def main():
    D = engine.Data()
    meta = D.meta
    inv = {v: k for k, v in meta["code"].items()}
    cm = pd.read_csv(PKG / "reports" / "track1_lowcost" / "KR_PRODUCT_COST_MATRIX.csv").set_index("product")
    rows = []
    for code, prod in sorted(inv.items()):
        if code not in D.R.columns:
            continue
        cls = meta["class"][code]
        g = next((k for k, v in meta["groups"].items() if code in v), None)
        r = D.R[code]
        e = D.elig[g][code] if g else pd.Series(False, index=D.idx)
        c = cm.loc[prod] if prod in cm.index else None
        rows.append({"code": code, "product": prod, "asset_class": cls, "study_group": g or ("DEDUP_EXECUTION_ONLY" if prod in features.DEDUP else "RECORDED_NOT_CORE"),
                     "first_date": str(D.dates[r.notna().to_numpy()].min().date()) if r.notna().any() else None,
                     "last_date": str(D.dates[r.notna().to_numpy()].max().date()) if r.notna().any() else None,
                     "sessions_with_return": int(r.notna().sum()), "eligible_sessions": int(e.sum()), "eligible_last_session": bool(e.iloc[-1]),
                     "multiplier": None if c is None else c.multiplier, "tick_latest": None if c is None else c.tick_latest,
                     "tick_bp_median_60d": None if c is None else c.tick_bp_median_60d, "C1_bp": None if c is None else c.C1_bp,
                     "C3_bp_60d": None if c is None else c.C3_bp_60d, "notional_krw_latest": None if c is None else c.notional_krw_latest,
                     "volume_median_60d": None if c is None else c.volume_median_60d, "amount_median_60d_krw": None if c is None else c.amount_median_60d_krw,
                     "listed_now": None if c is None else c.listed_now, "nh_connected_series": None if c is None else c.nh_connected_series,
                     "nh_status_reason": None if c is None else c.status_reason, "margin": "NOT FOUND"})
    U = pd.DataFrame(rows)
    U.to_csv(REP / "ASSET_CLASS_UNIVERSE.csv", index=False, encoding="utf-8")
    # availability matrix: requested items + measured coverage of every accessor per class
    av = [dict(zip(("asset_class", "item", "status", "source_or_reason"), x)) for x in REQUESTED]
    hist = D.idx[D.dates >= pd.Timestamp("2023-01-01")]
    for g, cols in meta["groups"].items():
        E = D.elig[g].loc[hist]
        for acc in ["cl", "vol", "amt", "oi", "spot", "basis", "prem", "cl2", "term", "dte", "carry", "yld", "kospi", "vkospi", "usdkrw",
                    "ktb3y", "ktb10y", "us3m", "us2y", "us10y", "vix", "dxy", "bok", "krwrate"]:
            sc = D.score(f'{acc}("X")', g).loc[hist]
            share = float((np.isfinite(sc) & E).sum().sum() / max(E.sum().sum(), 1))
            av.append({"asset_class": g, "item": f"accessor {acc}()", "status": "MEASURED_COVERAGE", "source_or_reason": f"{share:.3f} of eligible series-days 2023-2026"})
    pd.DataFrame(av).to_csv(REP / "DATA_AVAILABILITY_MATRIX.csv", index=False, encoding="utf-8")
    schema = {"version": "caf-1.0", "unit_of_observation": "KRX session x main-contract series", "period": [str(D.dates[0].date()), str(D.dates[-1].date())],
              "groups": meta["groups"] and {g: len(c) for g, c in meta["groups"].items()},
              "features": {k: dict(zip(("definition", "unit", "source", "first_usable", "scope"), v)) for k, v in SCHEMA.items()},
              "point_in_time_rules": ["values of day D are used only at/after the D close", "US data: observation t usable from KRX date >= t+2 calendar days",
                                      "H.10 weekly series: t+10", "amt() and any data.go.kr-only field: execution at D+1 close (E3)",
                                      "no revised macro vintages used (BOK policy rate only; it is not revised)",
                                      "current NH quotes/spreads never treated as historical measurements"],
              "liquidity_rule": features.LIQ}
    (REP / "KR_FINANCIAL_FEATURE_SCHEMA.json").write_text(json.dumps(schema, ensure_ascii=False, indent=1), encoding="utf-8")
    # transaction cost matrix by class / product (core groups) from the corrected daily costs
    cd = pd.read_parquet(ARTIFACTS / "track1_dataset" / "lowcost" / "cost_daily.parquet")
    cd = cd[(cd.contract_role == "MAIN") & cd["product"].isin(U[U.study_group.isin(list("ABCD"))]["product"])]
    cd["year"] = cd.date.dt.year
    tcm = cd.groupby(["asset_class", "product", "year"]).agg(tick_bp=("tick_bp", "median"), commission_bp=("commission", lambda s: s.median() * 1e4),
                                                            C1_bp=("cost_C1_bp", "median"), C2_bp=("cost_C2_bp", "median"), C3_bp=("cost_C3_bp", "median"),
                                                            C4_bp=("cost_C4_bp", "median"), notional_krw=("notional_krw", "median"),
                                                            tick_value_krw=("tick_value_krw", "median"), volume=("volume", "median")).reset_index()
    tcm["C5_bp"] = "UNVERIFIED (one snapshot session only)"
    tcm["roll_cost"] = "2 x C per roll"
    tcm.to_csv(REP / "TRANSACTION_COST_MATRIX.csv", index=False, encoding="utf-8")
    fs = read_json(OUT / "features_summary.json", {})
    man = {"generated_at": now_kst_iso(), "study": "caf-1.0",
           "sources": [{"name": "KRX futures via data.go.kr FSC derivative API", "use": "panel reused from Track 1 (not re-downloaded)", "licence": "KOGL type 4: raw rows not committed"},
                       {"name": "FRED", "series": list(collect_extra.FRED), "licence": "public; raw CSV not committed", "lags": collect_extra.LAG_DAYS},
                       {"name": "Bank of Korea base rate page", "url": "https://www.bok.or.kr/portal/singl/baseRate/list.do?dataSeCd=01&menuNo=200643"},
                       {"name": "data.go.kr stock price API", "status": "NOT REGISTERED for the project key (403)"},
                       {"name": "costs", "use": "Track 1 low-cost cost_daily (corrected ticks, NH online commission)"}],
           "raw_files": {"fred": len(glob.glob(str(OUT / "raw" / "fred" / "*.csv"))), "bok": len(glob.glob(str(OUT / "raw" / "bok" / "*.csv")))},
           "features_summary": fs, "not_committed": ["artifacts/cost_aware_factors/raw/", "artifacts/cost_aware_factors/*.pkl", "artifacts/track1_dataset/ (panel)"],
           "committed_outputs": {f.replace("\\", "/").split("futures_alpha_graph/", 1)[1]: sha(f) for f in sorted(glob.glob(str(REP / "*")))
                                 if not f.endswith("DATA_MANIFEST.json") and not f.endswith(".zip")},
           "llm_api_cost_usd": 0, "nh_orders": 0, "nh_calls_this_study": 0, "paid_data_usd": 0}
    (REP / "DATA_MANIFEST.json").write_text(json.dumps(man, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(U.groupby("study_group").size(), len(av), len(tcm))


if __name__ == "__main__":
    main()
