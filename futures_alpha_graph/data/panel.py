"""Research continuous series vs. tradable contract series.

* Roll rule (no look-ahead): for business date D the series uses the listed contract with the highest volume on
  the previous business date D-1 (the first day uses the front-by-volume flag of the master file).
* `close` / `open` ... are the ACTUAL prices of the contract in use (used for PnL).
* `adj_close` is ratio back-adjusted at every roll (research features only), so spreads/levels have no roll jump.
* `ret` is the 5-minute log return inside one contract; it is NaN on the first bar after a roll and after gaps
  longer than `max_gap_min`, so roll jumps never become returns or PnL.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from futures_alpha_graph.data.nh_bars import load_bars
from futures_alpha_graph.settings import ARTIFACTS, KST, read_json

DATA = ARTIFACTS / "data"


def product_symbols(code: str) -> list[str]:
    targets = read_json(DATA / "minute_targets.json", [])
    for t in targets:
        if t["code"] == code:
            return t["symbols"]
    return []


def continuous(code: str, *, dcnt: int = 5, max_gap_min: int = 15, rank: int = 1) -> pd.DataFrame:
    """rank=1: volume-front series; rank=2: the next listed expiry after the rank-1 contract each day."""
    if code.endswith("_M2"):
        return continuous(code[:-3], dcnt=dcnt, max_gap_min=max_gap_min, rank=2)
    frames = []
    for sym in product_symbols(code):
        df = load_bars(f"min{dcnt}", sym)
        if df is not None and not df.empty:
            frames.append(df)
    if not frames:
        return pd.DataFrame()
    allb = pd.concat(frames, ignore_index=True)
    allb["bdate"] = allb["business_date"].fillna(
        allb["start_utc"].dt.tz_convert(KST).dt.strftime("%Y%m%d"))
    vol = allb.groupby(["bdate", "symbol"])["volume"].sum().unstack("symbol").fillna(0).sort_index()
    dates = list(vol.index)
    choice = {}
    syms_by_exp = sorted(vol.columns, key=_expiry_key)
    # start on the nearest expiry that trades on the first day; roll FORWARD only when a later contract out-trades
    # the current one on each of the two previous business days (hysteresis against single-day data gaps)
    pick = next((s for s in syms_by_exp if vol.iloc[0][s] > 0), syms_by_exp[0])
    for i, d in enumerate(dates):
        if i >= 2:
            d1, d2 = dates[i - 1], dates[i - 2]
            later = [s for s in syms_by_exp if _expiry_key(s) > _expiry_key(pick)]
            cands = [s for s in later if vol.loc[d1, s] > vol.loc[d1, pick] and vol.loc[d2, s] > vol.loc[d2, pick]]
            if cands:
                pick = max(cands, key=lambda s: vol.loc[d1, s])
        choice[d] = pick
    if rank == 2:
        for i, d in enumerate(dates):
            ref = dates[i - 1] if i else d       # previous-day volume decides, like the rank-1 rule
            later = sorted((s for s in vol.columns if _expiry_key(s) > _expiry_key(choice[d]) and vol.loc[ref, s] > 0),
                           key=_expiry_key)
            choice[d] = later[0] if later else None
    allb["picked"] = allb["bdate"].map(choice)
    ser = allb[allb["symbol"] == allb["picked"]].drop(columns=["picked"]).sort_values("start_utc")
    ser = ser.drop_duplicates("start_utc", keep="last").reset_index(drop=True)
    ser["roll"] = ser["symbol"].ne(ser["symbol"].shift()) & ser.index.to_series().gt(0)
    # ratio back-adjustment using both contracts' closes on the bar before the roll
    roll_idx = list(ser.index[ser["roll"]])
    by_sym = {s: g.drop_duplicates("start_utc").set_index("start_utc")["close"] for s, g in allb.groupby("symbol")}
    adj = np.ones(len(ser))
    for idx in roll_idx:
        new_sym = ser.at[idx, "symbol"]
        t = ser.at[idx - 1, "start_utc"]
        new_c = by_sym[new_sym].get(t, np.nan)
        old_c = ser.at[idx - 1, "close"]
        r = new_c / old_c if np.isfinite(new_c) and old_c else ser.at[idx, "open"] / old_c
        adj[:idx] = adj[:idx] * r          # scale all history before the roll onto the new contract's level
    ser["adj_close"] = ser["close"] * adj
    gap = ser["start_utc"].diff().dt.total_seconds().div(60)
    ret = np.log(ser["close"] / ser["close"].shift())
    ret[ser["roll"] | (gap > max_gap_min) | ser["symbol"].ne(ser["symbol"].shift())] = np.nan
    ser["ret"] = ret
    ser["kst"] = ser["start_utc"].dt.tz_convert(KST)
    return ser


def _expiry_key(sym: str) -> tuple:
    codes = "FGHJKMNQUVXZ"
    if not sym or len(sym) < 3:
        return (0, 0)
    m, y = sym[-3], sym[-2:]
    try:
        return (int(y), codes.index(m))
    except ValueError:
        return (0, 0)


@lru_cache(maxsize=256)
def cached_continuous(code: str) -> pd.DataFrame:
    return continuous(code)


def panel(codes: list[str], field: str = "adj_close", *, ffill_limit: int = 2) -> pd.DataFrame:
    """Aligned wide frame on the union 5-minute grid (UTC). Forward-fill is limited and only for features."""
    cols = {}
    for c in codes:
        s = cached_continuous(c)
        if s.empty:
            continue
        cols[c] = s.set_index("start_utc")[field]
    if not cols:
        return pd.DataFrame()
    wide = pd.DataFrame(cols).sort_index()
    if field in ("adj_close", "close"):
        wide = wide.ffill(limit=ffill_limit)
    return wide
