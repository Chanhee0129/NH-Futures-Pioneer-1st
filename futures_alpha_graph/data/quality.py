"""Phase 1.3/1.4 — data integrity audit and Discoverable / Research / Tradable universe split.

Run:  python -m futures_alpha_graph.data.quality [--orderable-check]
"""
from __future__ import annotations

import argparse
from datetime import time as dtime

import numpy as np
import pandas as pd

from futures_alpha_graph.data import panel
from futures_alpha_graph.data.nh_bars import load_bars
from futures_alpha_graph.settings import ARTIFACTS, KST, now_kst_iso, read_json, write_json

DATA = ARTIFACTS / "data"
UNIVERSE = ARTIFACTS / "universe"
CFG = read_json(ARTIFACTS.parent / "configs" / "research.json", {})
WINDOW = CFG.get("trade_window_kst", ["15:00", "18:00"])
RESEARCH_RULES = {"min_sessions": 60, "min_window_coverage": 0.80, "min_window_median_volume": 20}
TRADABLE_RULES = {"max_margin_usd": 10000, "require_tick_value": True, "require_window_in_hours": True}


def _in_window(ts_kst: pd.Series, start=WINDOW[0], end=WINDOW[1]) -> pd.Series:
    t0, t1 = dtime.fromisoformat(start), dtime.fromisoformat(end)
    t = ts_kst.dt.time
    return (t >= t0) & (t < t1)


def audit_contract(sym: str) -> dict:
    df = load_bars("min5", sym)
    if df is None or df.empty:
        return {"symbol": sym, "rows": 0, "status": "NO_DATA"}
    k = df["start_utc"].dt.tz_convert(KST)
    o, h, l, c, v = (df[x] for x in ("open", "high", "low", "close", "volume"))
    bad_ohlc = int(((l > np.minimum(o, c)) | (h < np.maximum(o, c)) | (l > h)).sum())
    nonpos = int(((o <= 0) | (h <= 0) | (l <= 0) | (c <= 0)).sum())
    off_grid = int(((df["start_utc"].dt.minute % 5) != 0).sum() + (df["start_utc"].dt.second != 0).sum())
    dup = int(df["start_utc"].duplicated().sum())
    r = np.log(c / c.shift())
    mad = (r - r.median()).abs().median() or np.nan
    jumps = int((((r - r.median()).abs() / (1.4826 * mad)) > 15).sum()) if mad and np.isfinite(mad) else 0
    days = k.dt.strftime("%Y-%m-%d")
    per_day = df.groupby(days).size()
    win = _in_window(k)
    wdays = df[win].groupby(days[win]).size()
    expected_window_bars = int((pd.Timestamp("2000-01-01 " + WINDOW[1]) - pd.Timestamp("2000-01-01 " + WINDOW[0]))
                               .total_seconds() // 300)
    return {
        "symbol": sym, "rows": int(len(df)), "first": str(df["start_utc"].min()), "last": str(df["start_utc"].max()),
        "days_with_bars": int(per_day.size), "median_bars_per_day": float(per_day.median()),
        "zero_volume_bars": int((v.fillna(0) <= 0).sum()), "bad_ohlc": bad_ohlc, "non_positive_price": nonpos,
        "off_grid_timestamps": off_grid, "duplicate_timestamps": dup, "robust_jumps_gt15mad": jumps,
        "window_days": int(wdays.size), "window_expected_bars_per_day": expected_window_bars,
        "window_median_bars_per_day": float(wdays.median()) if len(wdays) else 0.0,
        "window_median_volume_per_bar": float(v[win].median()) if win.any() else 0.0,
        "status": "OK" if (bad_ohlc == 0 and nonpos == 0 and off_grid == 0 and dup == 0) else "INTEGRITY_ISSUES",
    }


def audit_product(code: str) -> dict:
    s = panel.continuous(code)
    if s.empty:
        return {"code": code, "status": "NO_DATA"}
    k = s["kst"]
    win = _in_window(k)
    days = k.dt.strftime("%Y-%m-%d")
    exp = int((pd.Timestamp("2000-01-01 " + WINDOW[1]) - pd.Timestamp("2000-01-01 " + WINDOW[0]))
              .total_seconds() // 300)
    wcount = s[win].groupby(days[win]).size()
    # sessions: KST weekdays where the product printed bars
    sessions = s.groupby(days).size()
    good_window_days = int((wcount >= RESEARCH_RULES["min_window_coverage"] * exp).sum())
    rolls = s.loc[s["roll"], ["start_utc", "symbol"]]
    r = s["ret"]
    return {
        "code": code, "rows": int(len(s)), "first": str(s["start_utc"].min()), "last": str(s["start_utc"].max()),
        "sessions": int(sessions.size), "window_days": int(wcount.size), "window_good_days": good_window_days,
        "window_coverage_median": float((wcount / exp).median()) if len(wcount) else 0.0,
        "window_median_volume_per_bar": float(s.loc[win, "volume"].median()) if win.any() else 0.0,
        "contracts_used": sorted(s["symbol"].unique().tolist()),
        "rolls": [{"at": str(a), "to": b} for a, b in zip(rolls["start_utc"], rolls["symbol"])],
        "ret_nan_share": float(r.isna().mean()), "ret_std_5m": float(r.std()),
        "roll_rule": "highest previous-business-day volume among collected listed contracts; ratio back-adjusted "
                     "adj_close for features; returns across rolls set to NaN",
    }


def classify(products, prod_audit, orderable=None):
    out = []
    for p in products:
        rec = {"product_id": p["product_id"], "code": p["code"], "market": p["market"], "name": p["name"],
               "asset_class": p["asset_class"], "exchange": p["exchange"], "discoverable": True,
               "research": False, "tradable": False, "research_reasons": [], "tradable_reasons": []}
        a = prod_audit.get(p["code"]) if p["market"] == "overseas" else None
        if p["market"] == "domestic":
            rec["research_reasons"].append("domestic intraday history not collected in Beta (overseas first)")
        elif a is None:
            rec["research_reasons"].append("no 5-minute history collected (failed liquidity screen or not required "
                                           "by the economic graph)")
        elif a.get("status") == "NO_DATA":
            rec["research_reasons"].append("NH chart-minute returned no bars")
        else:
            if a["window_good_days"] < RESEARCH_RULES["min_sessions"]:
                rec["research_reasons"].append(
                    f"only {a['window_good_days']} sessions with >= {RESEARCH_RULES['min_window_coverage']:.0%} of "
                    f"{WINDOW[0]}-{WINDOW[1]} KST bars (need {RESEARCH_RULES['min_sessions']})")
            if not p.get("currency"):
                rec["research_reasons"].append("settlement currency not reported by NH product-detail (PnL cannot "
                                               "be converted reliably)")
            if a["window_median_volume_per_bar"] < RESEARCH_RULES["min_window_median_volume"]:
                rec["research_reasons"].append(
                    f"median window volume {a['window_median_volume_per_bar']:.0f}/bar < "
                    f"{RESEARCH_RULES['min_window_median_volume']}")
            rec["research"] = not rec["research_reasons"]
        if rec["research"]:
            if not p.get("tick_value"):
                rec["tradable_reasons"].append("tick value unknown")
            m = p.get("margin_per_contract")
            if m is None:
                rec["tradable_reasons"].append("margin unknown")
            elif m > TRADABLE_RULES["max_margin_usd"]:
                rec["tradable_reasons"].append(f"margin ${m:,.0f} > ${TRADABLE_RULES['max_margin_usd']:,}")
            if not _hours_cover(p.get("trading_hours_kst"), WINDOW):
                rec["tradable_reasons"].append(f"NH trading hours {p.get('trading_hours_kst')} do not cover window")
            if not p.get("nh_tradable_flag", True):
                rec["tradable_reasons"].append("NH master trdf flag says not tradable")
            if orderable is not None:
                st = orderable.get(p.get("front_contract"))
                if st is None:
                    rec["tradable_reasons"].append("DEMO orderable-quantity not checked")
                elif st.get("error") or (st.get("buy", 0) < 1 and st.get("sell", 0) < 1):
                    rec["tradable_reasons"].append(f"DEMO orderable-quantity check failed: {st}")
            rec["tradable"] = not rec["tradable_reasons"]
        else:
            rec["tradable_reasons"].append("not in Research Universe")
        rec["demo_orderable_check"] = (orderable or {}).get(p.get("front_contract")) if rec["research"] else None
        out.append(rec)
    return out


def _hours_cover(hours: str | None, window) -> bool:
    if not hours or "~" not in hours:
        return False
    a, b = [x.strip() for x in hours.split("~")]
    s, e = dtime.fromisoformat(a), dtime.fromisoformat(b)
    w0, w1 = dtime.fromisoformat(window[0]), dtime.fromisoformat(window[1])
    if s <= e:
        return s <= w0 and w1 <= e
    return w0 >= s or w1 <= e  # overnight session wraps midnight


def orderable_check(symbols: list[str]) -> dict:
    """Read-only DEMO account check (orderable quantity). Sends no order."""
    from futures_alpha_graph.connectors.nh_readonly import NHReadOnly, NHError
    c = NHReadOnly("overseas", allow_account_reads=True, cache=False)
    out = {}
    for sym in symbols:
        try:
            d = c.call("orderable-quantity", {"sym": sym, "glb_ord_tp_cd": "1", "ord_pric": "0", "stop_pric": ""})
            out[sym] = {"buy": int(float(d.get("new_buy_ord_psb_qty") or 0)),
                        "sell": int(float(d.get("new_sel_ord_psb_qty") or 0)), "checked_at": now_kst_iso()}
        except NHError as e:
            out[sym] = {"error": str(e)[:120], "checked_at": now_kst_iso()}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--orderable-check", action="store_true")
    a = ap.parse_args(argv)
    products = read_json(UNIVERSE / "products.json")
    targets = read_json(DATA / "minute_targets.json", [])
    contract_audit = {}
    for t in targets:
        for sym in t["symbols"]:
            contract_audit[sym] = audit_contract(sym)
    prod_audit = {t["code"]: audit_product(t["code"]) for t in targets}
    orderable = None
    prev = read_json(UNIVERSE / "universe_split.json", {})
    if a.orderable_check:
        prelim = classify(products, prod_audit)
        fronts = [p["front_contract"] for p in products if any(
            r["product_id"] == p["product_id"] and r["research"] for r in prelim)]
        orderable = orderable_check(fronts)
        write_json(UNIVERSE / "orderable_check.json", orderable)
    elif (UNIVERSE / "orderable_check.json").exists():
        orderable = read_json(UNIVERSE / "orderable_check.json")
    split = classify(products, prod_audit, orderable)
    summary = {
        "audited_at": now_kst_iso(), "trade_window_kst": WINDOW, "research_rules": RESEARCH_RULES,
        "tradable_rules": TRADABLE_RULES,
        "n_discoverable": len(split), "n_research": sum(r["research"] for r in split),
        "n_tradable": sum(r["tradable"] for r in split),
        "contracts_audited": len(contract_audit),
        "contracts_with_integrity_issues": [s for s, x in contract_audit.items() if x.get("status") != "OK"],
        "orderable_checked": orderable is not None,
    }
    write_json(DATA / "quality_contracts.json", contract_audit)
    write_json(DATA / "quality_products.json", prod_audit)
    write_json(UNIVERSE / "universe_split.json", {"summary": summary, "products": split})
    print(summary)


if __name__ == "__main__":
    main()
