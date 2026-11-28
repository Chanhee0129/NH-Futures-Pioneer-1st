"""universe-v2 (Universe Integrity amendment, 2026-11-29). A separate version: the frozen forward protocol and the
v1/v2 relation-book universe (37 representatives) are not changed.

Problem with the old universe: the 37 intraday representatives were selected with a rule ("60 good 15-18 KST window
days") counted over the whole sample INCLUDING the 2026-10-23..11-27 holdout. universe-v2 uses the companion audit's
pre-holdout rule (data 2026-07-01..10-21 only; 46 of 79 days) and keeps four independent universes:

  OV_DAILY     overseas products eligible for the daily track (60) -> one product per exposure family
  OV_INTRADAY  overseas products eligible for the 15-18 KST intraday track (18), minus products whose settlement
               currency NH does not report -> one per family (prefer margin <= $10k, then liquidity)
  TRACK_C      OV_DAILY_raw ∩ OV_INTRADAY_raw, then the same family rule as OV_INTRADAY
  KR_DAILY     domestic connected futures (cidx_yn=1) eligible under the daily rule (single-stock futures excluded and
               kept as a separate, unused universe)
Point-in-time membership (used inside every backtest): a product can be ranked/traded at date t only if it passes
the membership rule on data strictly before t (functions below).
  run:  python -m futures_alpha_graph.data.universe_v2
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso, read_json, write_json

OUT = ARTIFACTS / "universe" / "universe_v2.json"
PIT_RULES = {
    "daily": {"window_sessions": 40, "min_sessions_volume_ge_100": 23,
              "derivation": "companion rule 46 of 79 pre-holdout days (58%) applied to a trailing 40-session window"},
    "kr_daily": {"window_sessions": 120, "min_sessions_volume_ge_100": 70},
    "intraday": {"window_sessions": 20, "min_days_80pct_window_bars": 12, "min_median_window_volume_per_bar": 20},
}


def _dedupe(rows, key_family, prefer):
    by = {}
    for r in rows:
        by.setdefault(r[key_family], []).append(r)
    keep, dropped = [], []
    for fam, rs in by.items():
        best = max(rs, key=prefer)
        keep.append(best)
        dropped += [(r, best) for r in rs if r is not best]
    return keep, dropped


def build() -> dict:
    st = read_json(ARTIFACTS / "universe" / "audit" / "universe_status.json")["products"]
    prods = {p["product_id"]: p for p in read_json(ARTIFACTS / "universe" / "products.json")}
    kr = read_json(ARTIFACTS / "universe" / "research_universes.json")
    reasons = {}

    def rec(s):
        p = prods.get(s["product_id"], {})
        return {"code": s["code"], "product_id": s["product_id"], "family": s.get("exposure_family") or s["code"],
                "asset_class": s.get("asset_class"), "volume": s.get("elig_median_daily_volume") or 0,
                "margin": p.get("margin_per_contract"), "currency": p.get("currency"),
                "window_volume": s.get("elig_window_median_volume_per_bar") or 0}

    daily_raw = [rec(s) for s in st if s.get("daily_track_eligible") and s["market"] == "overseas"]
    intra_raw = [rec(s) for s in st if s.get("intraday_15_18_eligible") and s["market"] == "overseas"]
    for s in st:
        if s["market"] == "overseas" and not s.get("daily_track_eligible"):
            reasons.setdefault(s["code"], []).append("not daily-eligible: " + "; ".join(s.get("exclusion_reasons") or ["rule not met"]))
    no_ccy = [r for r in intra_raw if not r["currency"]]
    for r in no_ccy:
        reasons.setdefault(r["code"], []).append("intraday: settlement currency not reported by NH (PnL cannot be converted)")
    intra_ok = [r for r in intra_raw if r["currency"]]
    ov_daily, d_drop = _dedupe(daily_raw, "family", lambda r: r["volume"])
    for r, b in d_drop:
        reasons.setdefault(r["code"], []).append(f"daily: same exposure family as {b['code']} (kept the more liquid)")
    pref_intra = lambda r: ((r["margin"] or 9e9) <= 10000, r["window_volume"])
    ov_intra, i_drop = _dedupe(intra_ok, "family", pref_intra)
    for r, b in i_drop:
        reasons.setdefault(r["code"], []).append(f"intraday: same exposure family as {b['code']} (kept margin <= $10k / liquid)")
    daily_codes = {r["code"] for r in daily_raw}
    track_c, c_drop = _dedupe([r for r in intra_ok if r["code"] in daily_codes], "family", pref_intra)
    kr_daily = kr.get("daily_universe", [])
    kr_codes = [c["code"] for c in kr["candidates"] if c["market"] == "domestic" and c["eligible"]]
    old37 = read_json(ARTIFACTS / "graph" / "context.json", {}).get("rep_codes", [])
    out = {
        "version": "universe-v2", "built_at": now_kst_iso(), "doc": __doc__.strip(),
        "eligibility_window": "2026-07-01..2026-10-21 (no holdout days) for overseas; domestic: data before 2026-07-01",
        "pit_rules": PIT_RULES,
        "OV_DAILY": sorted(r["code"] for r in ov_daily), "OV_INTRADAY": sorted(r["code"] for r in ov_intra),
        "TRACK_C": sorted(r["code"] for r in track_c), "KR_DAILY": sorted(kr_codes),
        "KR_SINGLE_STOCK": "separate universe, not used (domestic stock-futures minute history starts ~2026-10-19)",
        "raw_counts": {"ov_daily_eligible": len(daily_raw), "ov_intraday_eligible": len(intra_raw)},
        "old_37_issue": {"old_37": old37, "kept_in_ov_intraday": sorted(set(old37) & {r["code"] for r in ov_intra}),
                         "dropped_from_intraday": sorted(set(old37) - {r["code"] for r in ov_intra}),
                         "note": "old selection counted holdout days; v1/v2 results on the 37 stay as recorded (frozen) "
                                 "and are not re-labelled as clean"},
        "exclusion_reasons": reasons,
    }
    write_json(OUT, out)
    return out


# ------------------------------------------------------------------ point-in-time membership
def pit_daily_mask(frames: dict[str, pd.DataFrame], idx: pd.DatetimeIndex, rule: dict) -> pd.DataFrame:
    """True at (t, i) if product i had >= min sessions with volume >= 100 among the trailing window ending at t-1."""
    cols = {}
    for c, d in frames.items():
        v = d.set_index("start_utc")["volume"].reindex(idx)
        ok = (v >= 100).astype(float).where(v.notna(), 0.0)
        cnt = ok.rolling(rule["window_sessions"], min_periods=1).sum().shift(1)
        cols[c] = cnt >= rule["min_sessions_volume_ge_100"]
    return pd.DataFrame(cols).fillna(False)


def pit_intraday_mask(win_bars: pd.DataFrame, win_vol: pd.DataFrame, rule: dict) -> pd.DataFrame:
    """win_bars / win_vol: (KST date x product) number of 15-18 window bars and median window volume per bar.
    True at date D if, over the trailing window of trading days before D, enough days had >= 80% of window bars and
    the median per-bar window volume reached the floor."""
    good = (win_bars >= 0.8 * 36).astype(float)
    cnt = good.rolling(rule["window_sessions"], min_periods=1).sum().shift(1)
    med = win_vol.rolling(rule["window_sessions"], min_periods=5).median().shift(1)
    return (cnt >= rule["min_days_80pct_window_bars"]) & (med >= rule["min_median_window_volume_per_bar"])


def main():
    o = build()
    print({k: (len(o[k]) if isinstance(o[k], list) else o[k]) for k in ("OV_DAILY", "OV_INTRADAY", "TRACK_C", "KR_DAILY", "raw_counts")})
    print("OV_INTRADAY", o["OV_INTRADAY"]); print("TRACK_C", o["TRACK_C"]); print("KR", o["KR_DAILY"])
    print("old37 dropped from intraday:", o["old_37_issue"]["dropped_from_intraday"])


if __name__ == "__main__":
    main()
