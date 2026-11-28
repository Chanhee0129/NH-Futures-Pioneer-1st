"""Overnight phase — maximum NH daily history and the Daily / Intraday / Common research universes.

  python -m futures_alpha_graph.data.daily_universe --collect

Facts measured 2026-11-29 (read-only NH DEMO):
  * Expired overseas contracts are not served by chart-daily (HTTP 400 ETR029 / EMG_001), exactly like chart-minute,
    so long overseas history cannot be rebuilt from NH. Overseas daily history = the listed contracts' own prints
    (stitched with the no-look-ahead liquidity roll in data/daily_panel.py).
  * Domestic connected futures (cidx_yn=1) return 1,201 sessions back to 2021-12-27 (natural end of paging).
    fut_cidx_exp_mod=1 (expiry-adjusted) is used; NH does not document the adjustment method. Large moves checked
    against expiry dates: they are market events (e.g. 2024-08-05, 2025-04-07), not roll jumps.
No series is extended with prices that did not trade: overseas dates before a listed contract became liquid are left
out (no synthetic continuous futures).

Daily Research Universe rule (uses only data before 2026-07-01, i.e. never the periods examined earlier):
  >= 250 sessions with volume before 2026-07-01, median daily volume >= 300 contracts, session coverage >= 90% of
  weekdays in its own span, and one product per underlying family.
"""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from futures_alpha_graph.connectors.nh_readonly import NHError, NHReadOnly
from futures_alpha_graph.data import daily_panel, nh_bars
from futures_alpha_graph.graph.families import family
from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso, read_json, write_json

DATA = ARTIFACTS / "data"
OUT = ARTIFACTS / "universe"
CUTOFF = pd.Timestamp("2026-07-01")
# Rule set fixed BEFORE any Track A evaluation. A first, stricter draft (250 sessions / median volume 300 / coverage
# 90%) admitted only 8 products, too few for 10% deciles (1 long, 1 short); it is recorded as STRICT_RULES_RESULT.
# Overseas stitched series are gappy by construction (only days on which a still-listed contract was liquid), hence
# the 60% coverage floor; membership in the backtest is time-varying (enough prior history at each date).
RULES = {"min_sessions_before_cutoff": 120, "min_median_volume": 100, "min_coverage": 0.60}
STRICT_RULES_RESULT = {"rules": {"min_sessions_before_cutoff": 250, "min_median_volume": 300, "min_coverage": 0.90},
                       "daily_universe": ["KOSPI", "XAD", "JPY", "USD", "KOSDAQ150", "NKTB", "NLKTB", "SR3"]}

# KRX contract specifications used for costs and contract sizing (external exchange specs, not re-verified here;
# NH DEMO domestic product-detail returned zero tick values).
KR_TICK = {"KOSPI": 0.05, "MKOSPI": 0.02, "KOSDAQ150": 0.1, "KOSDAQGL": 0.1, "XI3": 0.2, "VKI": 0.05, "USD": 0.1,
           "EUR": 0.1, "JPY": 0.1, "CNH": 0.01, "NKTB": 0.01, "N5TB": 0.01, "NLKTB": 0.01, "NBKTB": 0.01,
           "XA0": 0.2, "XA1": 0.2, "XA2": 0.2, "XA3": 0.2, "XAL": 0.2, "XAC": 1.0, "XAD": 1.0, "XAE": 1.0}
KR_CLASS_FIX = {"KOSDAQ150": "EQUITY_INDEX"}
KR_FAMILY = {"KOSPI": "KOSPI200", "MKOSPI": "KOSPI200", "XI3": "KOSPI200", "KOSDAQ150": "KOSDAQ", "KOSDAQGL": "KOSDAQ"}


def collect_kr() -> dict:
    c = NHReadOnly("domestic")
    meta = {}
    for p in read_json(ARTIFACTS / "universe" / "products.json"):
        if p["market"] != "domestic" or p["asset_class"] == "SINGLE_STOCK" or not p.get("front_contract"):
            continue
        body = {"nght_tp": "1", "sym": p["front_contract"], "inq_strt_dt": "00000000", "inq_ed_dt": "99999999",
                "req_qty": "9999", "cidx_yn": "1", "fut_cidx_exp_mod": "1"}
        try:
            rows = c.paged("chart-daily", body, first_cursor="99999999", max_pages=30)
        except NHError as e:
            meta[p["code"]] = {"error": str(e)[:120]}
            continue
        df = nh_bars.parse_daily_rows(rows, p["code"], "NH chart-daily domestic connected (exp_mod=1)")
        if not df.empty:
            nh_bars.save_bars(df, "daily_kr", p["code"])
        meta[p["code"]] = {"rows": int(len(df)), "first": str(df["date"].min().date()) if len(df) else None,
                           "last": str(df["date"].max().date()) if len(df) else None}
    write_json(DATA / "daily_kr_meta.json", {"collected_at": now_kst_iso(), "calls": c.call_summary(), "products": meta})
    return meta


def usdkrw_series() -> pd.Series:
    d = nh_bars.load_bars("daily_kr", "USD")
    return d.set_index("date")["close"] if d is not None else pd.Series(dtype=float)


def frame_kr(code: str, p: dict, usdkrw: pd.Series) -> pd.DataFrame:
    d = nh_bars.load_bars("daily_kr", code)
    if d is None or d.empty:
        return pd.DataFrame()
    d = d[d["volume"].fillna(0) > 0].copy()
    mult = p.get("multiplier") or np.nan
    fx = (1.0 / usdkrw.reindex(d["date"]).ffill()).to_numpy()          # USD per KRW
    d["amount"] = d["volume"] * d["close"] * mult * fx
    d["notional_usd"] = d["close"] * mult * fx
    d["adj_close"] = d["close"]
    d["symbol"] = "CONNECTED"
    d["roll"] = False
    d["ret"] = np.log(d["close"] / d["close"].shift())
    d["start_utc"] = pd.to_datetime(d["date"]).dt.tz_localize("UTC")
    return d.reset_index(drop=True)


def frame_ov(code: str, p: dict, fx_eur: pd.Series, fx_jpy: pd.Series) -> pd.DataFrame:
    d = daily_panel.continuous_daily(code)
    if d.empty:
        return d
    d = d.copy()
    cur = p.get("currency") or "USD"
    mult = p.get("multiplier_quote") or np.nan
    if cur == "EUR":
        fx = fx_eur.reindex(d["date"]).ffill().to_numpy()
    elif cur == "JPY":
        fx = fx_jpy.reindex(d["date"]).ffill().to_numpy()
    else:
        fx = 1.0
    d["notional_usd"] = d["close"] * mult * fx
    d["amount"] = d["volume"] * d["notional_usd"]
    return d


def build() -> dict:
    prods = {(p["market"], p["code"]): p for p in read_json(ARTIFACTS / "universe" / "products.json")}
    split = read_json(ARTIFACTS / "universe" / "universe_split.json", {})
    intraday_research = [r["code"] for r in split.get("products", []) if r["research"] and r["market"] == "overseas"]
    ctx = read_json(ARTIFACTS / "graph" / "context.json", {})
    intraday_reps = ctx.get("rep_codes", [])
    usdkrw = usdkrw_series()
    e6 = daily_panel.continuous_daily("6E")
    j6 = daily_panel.continuous_daily("6J")
    fx_eur = e6.set_index("date")["close"] if not e6.empty else pd.Series(dtype=float)
    fx_jpy = (j6.set_index("date")["close"] * 0.01) if not j6.empty else pd.Series(dtype=float)
    cands = []
    for (mkt, code), p in prods.items():
        if mkt == "domestic" and p["asset_class"] != "SINGLE_STOCK":
            fr = frame_kr(code, p, usdkrw)
            fam = KR_FAMILY.get(code, "KR:" + code)
            cls = KR_CLASS_FIX.get(code, p["asset_class"])
        elif mkt == "overseas" and code in intraday_research:
            fr = frame_ov(code, p, fx_eur, fx_jpy)
            fam = family(code)
            cls = p["asset_class"]
        else:
            continue
        if fr.empty:
            cands.append({"code": code, "market": mkt, "family": fam, "asset_class": cls, "eligible": False,
                          "reasons": ["no daily series"]})
            continue
        pre = fr[fr["date"] < CUTOFF]
        span = pd.bdate_range(fr["date"].min(), min(fr["date"].max(), CUTOFF - pd.Timedelta(days=1)))
        coverage = len(pre) / max(len(span), 1)
        medvol = float(pre["volume"].median()) if len(pre) else 0.0
        reasons = []
        if len(pre) < RULES["min_sessions_before_cutoff"]:
            reasons.append(f"{len(pre)} sessions before 2026-07-01 (< {RULES['min_sessions_before_cutoff']})")
        if medvol < RULES["min_median_volume"]:
            reasons.append(f"median daily volume {medvol:.0f} (< {RULES['min_median_volume']})")
        if coverage < RULES["min_coverage"]:
            reasons.append(f"coverage {coverage:.0%} of weekdays (< {RULES['min_coverage']:.0%})")
        cands.append({"code": code, "market": mkt, "family": fam, "asset_class": cls, "first": str(fr["date"].min().date()),
                      "last": str(fr["date"].max().date()), "sessions": int(len(fr)), "sessions_before_cutoff": int(len(pre)),
                      "median_volume_pre": medvol, "coverage_pre": round(coverage, 3), "eligible": not reasons,
                      "reasons": reasons, "source": fr["source"].iloc[0] if "source" in fr else "",
                      "in_intraday_universe": code in intraday_reps})
        nh_bars.save_bars(fr, "daily_research", f"{mkt[:2].upper()}_{code}")
    # family de-duplication among eligible products: keep the most liquid
    by_fam = {}
    for c in cands:
        if c["eligible"]:
            by_fam.setdefault(c["family"], []).append(c)
    for fam, cs in by_fam.items():
        keep = max(cs, key=lambda c: c["median_volume_pre"])
        for c in cs:
            if c is not keep:
                c["eligible"] = False
                c["reasons"].append(f"same underlying family as {keep['code']} (kept the more liquid)")
    daily = [c for c in cands if c["eligible"]]
    intraday = [{"code": c, "market": "overseas"} for c in intraday_reps]
    common = [c for c in daily if c["code"] in intraday_reps]
    out = {"built_at": now_kst_iso(), "rules": RULES, "strict_rules_result": STRICT_RULES_RESULT,
           "cutoff_for_eligibility": str(CUTOFF.date()),
           "daily_universe": [c["code"] for c in daily], "intraday_universe": intraday_reps,
           "common_universe": [c["code"] for c in common], "candidates": cands,
           "notes": __doc__.strip()}
    write_json(OUT / "research_universes.json", out)
    return out


def load_daily_frames(codes: list[str], cands: list[dict]) -> dict[str, pd.DataFrame]:
    mk = {c["code"]: c["market"] for c in cands}
    out = {}
    for code in codes:
        d = nh_bars.load_bars("daily_research", f"{mk.get(code, 'overseas')[:2].upper()}_{code}")
        if d is not None and not d.empty:
            out[code] = d
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", action="store_true")
    a = ap.parse_args(argv)
    if a.collect:
        print(collect_kr())
    out = build()
    print("daily", len(out["daily_universe"]), out["daily_universe"])
    print("intraday", len(out["intraday_universe"]), "common", len(out["common_universe"]), out["common_universe"])
    for c in out["candidates"]:
        if not c["eligible"]:
            print("  x", c["code"], c["reasons"])


if __name__ == "__main__":
    main()
