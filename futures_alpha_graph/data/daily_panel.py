"""Daily research panel for the paper-style (cross-sectional) track.

Collect: NH chart-daily for EVERY listed outright contract of each research product (read-only).
Build:   continuous daily series per product with the same no-look-ahead rule as the 5-minute panel
         (start on the nearest liquid expiry; roll forward when a later contract out-trades the current one on the
         two previous days). Days with zero volume on the selected contract are treated as missing (stale prints).
Return:  close-to-close log return inside one contract; NaN on roll days.

  python -m futures_alpha_graph.data.daily_panel --collect
"""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from futures_alpha_graph.connectors.nh_readonly import NHError, NHReadOnly
from futures_alpha_graph.data import nh_bars
from futures_alpha_graph.data.panel import _expiry_key
from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso, read_json, write_json

DATA = ARTIFACTS / "data"


def research_products() -> list[dict]:
    split = read_json(ARTIFACTS / "universe" / "universe_split.json")
    prods = {p["product_id"]: p for p in read_json(ARTIFACTS / "universe" / "products.json")}
    return [prods[r["product_id"]] for r in split["products"] if r["research"] and r["market"] == "overseas"]


def collect() -> dict:
    c = NHReadOnly("overseas")
    contracts = read_json(ARTIFACTS / "universe" / "contracts.json")
    meta = {}
    for p in research_products():
        outs = sorted([x for x in contracts if x["product_id"] == p["product_id"] and x["kind"] == "FUTURE"],
                      key=lambda x: x["expiry_yyyymm"] or "")
        for x in outs[:8]:
            try:
                df = nh_bars.fetch_daily(c, x["symbol"], p["nh_exch_cd"])
            except NHError as e:
                meta[x["symbol"]] = {"product": p["code"], "error": str(e)[:120]}
                continue
            if not df.empty:
                nh_bars.save_bars(df, "daily_all", x["symbol"])
            traded = df[df["volume"].fillna(0) > 0] if not df.empty else df
            meta[x["symbol"]] = {"product": p["code"], "rows": int(len(df)), "traded_days": int(len(traded)),
                                 "first_traded": str(traded["date"].min().date()) if len(traded) else None}
    out = {"collected_at": now_kst_iso(), "calls": c.call_summary(), "contracts": meta}
    write_json(DATA / "daily_all_meta.json", out)
    return out


def continuous_daily(code: str, min_volume: float | None = None) -> pd.DataFrame:
    """min_volume default: 2% of the current front contract's median daily volume over its last 20 traded days.
    Before a currently-listed contract reached that liquidity, NH has no usable history (expired months are not
    served), so those dates are left out instead of filled with far-deferred prints."""
    meta = read_json(DATA / "daily_all_meta.json", {}).get("contracts", {})
    syms = [s for s, m in meta.items() if m.get("product") == code and m.get("rows")]
    frames = []
    for s in syms:
        df = nh_bars.load_bars("daily_all", s)
        if df is not None and not df.empty:
            frames.append(df)
    if not frames:
        return pd.DataFrame()
    allb = pd.concat(frames, ignore_index=True)
    vol = allb.pivot_table(index="date", columns="symbol", values="volume", aggfunc="sum").fillna(0).sort_index()
    dates = list(vol.index)
    if min_volume is None:
        front = vol.iloc[-1].idxmax()
        recent = vol[front][vol[front] > 0].tail(20)
        min_volume = max(10.0, 0.02 * float(recent.median())) if len(recent) else 10.0
    # first day on which some listed contract trades at least min_volume
    start = next((i for i, d in enumerate(dates) if vol.loc[d].max() >= min_volume), None)
    if start is None:
        return pd.DataFrame()
    pick = vol.loc[dates[start]].idxmax()
    choice = {}
    for i in range(start, len(dates)):
        d = dates[i]
        if i >= start + 2:
            d1, d2 = dates[i - 1], dates[i - 2]
            # switch (either direction) only when another contract out-trades the current one two days running;
            # uses previous days only (no look-ahead)
            cands = [s for s in vol.columns if s != pick
                     and vol.loc[d1, s] > vol.loc[d1, pick] and vol.loc[d2, s] > vol.loc[d2, pick]]
            if cands:
                pick = max(cands, key=lambda s: vol.loc[d1, s])
        choice[d] = pick
    allb["picked"] = allb["date"].map(choice)
    ser = allb[allb["symbol"] == allb["picked"]].drop(columns="picked").sort_values("date").reset_index(drop=True)
    ser = ser[ser["volume"].fillna(0) >= min_volume].reset_index(drop=True)     # stale zero-volume prints dropped
    ser["roll"] = ser["symbol"].ne(ser["symbol"].shift()) & (ser.index > 0)
    r = np.log(ser["close"] / ser["close"].shift())
    r[ser["roll"]] = np.nan
    ser["ret"] = r
    # ratio back-adjusted close for features
    adj = np.ones(len(ser))
    by_sym = {s: g.set_index("date")["close"] for s, g in allb.groupby("symbol")}
    for idx in ser.index[ser["roll"]]:
        t = ser.at[idx - 1, "date"]
        new_c = by_sym[ser.at[idx, "symbol"]].get(t, np.nan)
        ratio = new_c / ser.at[idx - 1, "close"] if np.isfinite(new_c) else ser.at[idx, "open"] / ser.at[idx - 1, "close"]
        adj[:idx] *= ratio
    ser["adj_close"] = ser["close"] * adj
    ser["start_utc"] = pd.to_datetime(ser["date"]).dt.tz_localize("UTC")
    return ser


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", action="store_true")
    a = ap.parse_args(argv)
    if a.collect:
        m = collect()
        print(m["calls"])
    rows = []
    for p in research_products():
        s = continuous_daily(p["code"])
        rows.append({"code": p["code"], "days": int(len(s)), "first": str(s["date"].min().date()) if len(s) else None,
                     "contracts": sorted(s["symbol"].unique().tolist()) if len(s) else []})
    write_json(DATA / "daily_panel_summary.json", rows)
    for r in rows:
        print(r)


if __name__ == "__main__":
    main()
