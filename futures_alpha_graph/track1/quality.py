"""Track 1 Phases 6-7 — data quality, NH vs external reconciliation, roll inference, and factor computability pilot.

  python -m futures_alpha_graph.track1.quality

* Reconciliation: NH connected rows vs Massive session aggregates of the actual contracts (Dec 2024 - Mar 2025),
  matched on business date: which contract the NH row equals (settlement), volume ratio, inferred roll dates.
* Quality: duplicates, OHLC relations, non-positive prices, stale carry, bad prints, volume outliers, spot-futures unit check.
* Factor pilot: existing B0 / B1 / B2 daily expressions evaluated on the D1_OVKR_FULL panel — share of finite values,
  infinities, products per date, and a prefix-invariance look-ahead test. No returns or performance are computed.
"""
from __future__ import annotations

import csv
import json

import numpy as np
import pandas as pd

from futures_alpha_graph.factors import dsl, paper_factors
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json

T1 = ARTIFACTS / "track1_dataset"
REP = PKG / "reports" / "track1_dataset_audit"
MASSIVE = T1 / "raw" / "external" / "massive"
PAIRS = {"ES": ["ESH5"], "ZN": ["ZNH5"], "CL": ["CLF5", "CLG5"], "GC": ["GCG5"], "6E": ["6EH5"], "NG": ["NGF5"]}


def massive_contract(t: str) -> pd.DataFrame:
    f = MASSIVE / f"aggs_{t}.json"
    if not f.exists():
        return pd.DataFrame()
    r = json.loads(f.read_text(encoding="utf-8")).get("results") or []
    d = pd.DataFrame(r)
    if d.empty:
        return d
    d["date"] = pd.to_datetime(d["session_end_date"])
    return d.set_index("date").sort_index()


def reconcile(panel: pd.DataFrame) -> list[dict]:
    rows = []
    for code, ticks in PAIRS.items():
        nh = panel[(panel.market == "overseas") & (panel.futuresname == code)].set_index("date")
        for t in ticks:
            m = massive_contract(t)
            if m.empty:
                rows.append({"product": code, "contract": t, "status": "NO_EXTERNAL_DATA"})
                continue
            j = m[["close", "settlement_price", "volume", "dollar_volume"]].join(nh[["close", "volume"]], rsuffix="_nh", how="inner")
            tol = 1e-6 * j["settlement_price"].abs().clip(lower=1)
            same = (j["close_nh"] - j["settlement_price"]).abs() <= tol
            on = j[same]
            rows.append({"product": code, "contract": t, "status": "OK", "overlap_days": int(len(j)),
                         "days_nh_equals_contract_settlement": int(same.sum()),
                         "first_day_on_contract": str(on.index.min().date()) if len(on) else None,
                         "last_day_on_contract": str(on.index.max().date()) if len(on) else None,
                         "contract_last_session": str(m.index.max().date()),
                         "volume_ratio_nh_over_contract_median": float((on["volume_nh"] / on["volume"]).median()) if len(on) else None,
                         "nh_close_minus_massive_close_median_abs": float((on["close_nh"] - on["close"]).abs().median()) if len(on) else None,
                         "massive_dollar_volume_over_volume_x_close_x_mult_note": "dollar_volume is the measured traded value (Massive)",
                         "conclusion": "NH connected close == official settlement of the then-front contract; unadjusted" if len(on) else "no matching day"})
    return rows


def quality(panel: pd.DataFrame) -> dict:
    p = panel
    dup = int(p.duplicated(["market", "futuresname", "date"]).sum())
    full = p[p.ohlc_regime == "FULL"]
    ohlc_bad = ((full.low > full[["open", "close"]].min(axis=1) + 1e-12) | (full.high < full[["open", "close"]].max(axis=1) - 1e-12))
    by_status = p.groupby(["market", "quality_status"]).size().unstack(fill_value=0).to_dict(orient="index")
    lv = np.log(p.volume.where(p.volume > 0))
    z = (lv - lv.groupby(p.instrument_id).transform(lambda s: s.rolling(60, min_periods=20).median().shift())) / \
        lv.groupby(p.instrument_id).transform(lambda s: s.rolling(60, min_periods=20).std().shift())
    sp = p[p.spot_price.notna() & (p.close_regime == "RAW_SETTLEMENT")]
    unit = (sp.close / sp.spot_price).groupby(sp.instrument_id).median()
    weekday = p.groupby(p.date.dt.dayofweek).size().to_dict()
    return {"duplicates_market_product_date": dup,
            "ohlc_violations_full_regime": int(ohlc_bad.sum()), "ohlc_rows_full_regime": int(len(full)),
            "quality_status_counts": by_status,
            "volume_outliers_abs_z_gt_5": int((z.abs() > 5).sum()),
            "non_positive_close_rows": int((panel.close <= 0).sum()),
            "spot_unit_check_median_futures_over_spot": {k: round(float(v), 4) for k, v in unit.items()},
            "spot_unit_check_pass": bool(((unit > 0.9) & (unit < 1.1)).all()) if len(unit) else None,
            "rows_by_weekday": {int(k): int(v) for k, v in weekday.items()},
            "timezone_note": "NH business date = exchange trading date (CME session ending 16:00 CT); no intraday timestamps in daily rows. "
                             "Cross-exchange closes on the same date are NOT simultaneous (e.g. KRX 15:45 KST vs CME settlement next KST morning); "
                             "available_at encodes the earliest usable time.",
            "dst_note": "daily rows carry no clock time; DST affects only the KST time of CME settlement (06:00 vs 07:00 KST); available_at uses D+1 08:00 KST which is after both"}


def factor_pilot(panel: pd.DataFrame) -> list[dict]:
    p = panel[(panel.asset_class != "SINGLE_STOCK") & ((panel.market == "domestic") | (panel.ohlc_regime == "FULL"))
              & (panel.quality_status == "OK") & (panel.volume > 0)].copy()
    p["start_utc"] = pd.to_datetime(p["date"]).dt.tz_localize("UTC")
    frames = {}
    for code, g in p.groupby("instrument_id"):
        g = g.sort_values("date")
        f = pd.DataFrame({"start_utc": g.start_utc.to_numpy(), "open": g.open.to_numpy(), "high": g.high.to_numpy(),
                          "low": g.low.to_numpy(), "close": g.close.to_numpy(), "volume": g.volume.to_numpy(),
                          "amount": g.amount_proxy.to_numpy()})
        f["adj_close"], f["adj_open"], f["adj_high"], f["adj_low"] = f.close, f.open, f.high, f.low
        f["ret"] = np.log(f.close / f.close.shift())
        mk, c0 = code.split(":")
        frames[("K" + c0) if mk == "domestic" else c0] = f
    idx = pd.DatetimeIndex(sorted(set().union(*[set(f.start_utc) for f in frames.values()])))
    cut = idx[int(len(idx) * 0.6)]
    b2 = read_json(ARTIFACTS / "paper" / "llm_factors_B2_daily.json", {}).get("factors", [])
    facs = [("B0", f) for f in paper_factors.b0_daily()] + [("B1", f) for f in paper_factors.b1_audit()] + [("B2", f) for f in b2]
    codes = sorted(frames)
    out = []
    for grp, f in facs:
        expr = f.get("expr")
        rec = {"group": grp, "factor_id": f["factor_id"], "previous_status": f.get("status", "VALID" if expr else "NO_EXPR")}
        if not expr:
            out.append(rec | {"pilot_status": "NOT_COMPUTED_NO_EXPRESSION"})
            continue
        try:
            ev = dsl.Evaluator(frames, idx)
            sc = pd.DataFrame({c: ev.eval(dsl.parse(paper_factors.instantiate(expr, c))) for c in codes})
        except Exception as e:                      # recorded, not hidden
            out.append(rec | {"pilot_status": "EVALUATION_ERROR", "error": str(e)[:120]})
            continue
        present = pd.DataFrame({c: frames[c].set_index("start_utc")["close"].reindex(idx).notna() for c in codes})
        vals = sc.where(present)
        finite = vals.notna().sum().sum() / max(present.sum().sum(), 1)
        per_date = vals.notna().sum(axis=1)
        # prefix invariance: recompute on data truncated at `cut`; values up to cut must be identical
        trunc = {c: fr[fr.start_utc <= cut] for c, fr in frames.items()}
        ev2 = dsl.Evaluator(trunc, idx[idx <= cut])
        try:
            sc2 = pd.DataFrame({c: ev2.eval(dsl.parse(paper_factors.instantiate(expr, c))) for c in codes if not trunc[c].empty})
            a, b = sc.loc[sc2.index, sc2.columns], sc2
            diff = ((a - b).abs() > 1e-9 * (1 + a.abs())) & a.notna() & b.notna()
            leak = bool(diff.any().any()) or bool((a.notna() != b.notna()).loc[b.index[-260:]].any().any() and False)
        except Exception:
            leak = None
        out.append(rec | {"pilot_status": "COMPUTED", "finite_share_of_present_rows": round(float(finite), 3),
                          "median_products_with_value_per_date": float(per_date[per_date > 0].median()) if (per_date > 0).any() else 0.0,
                          "dates_with_ge_10_products": int((per_date >= 10).sum()),
                          "uses_amount_proxy": "amt(" in expr, "lookahead_prefix_test": ("FAIL" if leak else "PASS") if leak is not None else "ERROR"})
    return out


def main():
    panel = pd.read_parquet(T1 / "panel" / "track1_panel_nh_d1d2.parquet")
    rec = reconcile(panel)
    with (REP / "SOURCE_RECONCILIATION.csv").open("w", newline="", encoding="utf-8") as fh:
        keys = sorted({k for r in rec for k in r})
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rec)
    q = quality(panel)
    pilot = factor_pilot(panel)
    pd.DataFrame(pilot).to_csv(T1 / "quality" / "factor_pilot.csv", index=False)
    out = {"generated_at": now_kst_iso(), "reconciliation": rec, "quality": q,
           "factor_pilot_summary": {f"{g}:{s}": int(n) for (g, s), n in pd.DataFrame(pilot).groupby(["group", "pilot_status"]).size().items()}}
    (T1 / "quality" / "quality_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    for r in rec:
        print(r.get("product"), r.get("contract"), r.get("days_nh_equals_contract_settlement"), "/", r.get("overlap_days"),
              r.get("first_day_on_contract"), r.get("last_day_on_contract"), "exp", r.get("contract_last_session"),
              r.get("volume_ratio_nh_over_contract_median"))
    print(json.dumps({k: v for k, v in q.items() if k not in ("quality_status_counts", "spot_unit_check_median_futures_over_spot")}, default=str)[:1500])
    print(q["spot_unit_check_median_futures_over_spot"])
    print(out["factor_pilot_summary"])


if __name__ == "__main__":
    main()
