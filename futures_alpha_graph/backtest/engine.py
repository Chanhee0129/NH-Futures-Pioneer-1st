"""Event backtest on 5-minute bars.

Timing: the factor value of bar t is known at the bar's close (= start of bar t+1). Entry fills at the OPEN of bar
t+1 (base) or at the OHLC/4 of bar t+1 (stressed), never at the signal bar's close. Exit after h bars at the open of
bar t+1+h, or at the close of the last bar before the window end. Positions never cross a roll, a data gap or the
window end (intraday flat). Each leg needs its own real bar at entry and exit; legs fill independently, so a pair
trade's hedge error and leg prices are realised separately.

Costs per contract per side: commission + (half spread + slippage) ticks x tick value.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time as dtime

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import KST


@dataclass
class Leg:
    code: str
    tick_size: float
    tick_value: float            # in the contract's settlement currency
    frame: pd.DataFrame          # continuous frame with start_utc, open, high, low, close, symbol, roll
    currency: str = "USD"
    fx: pd.Series | None = None  # USD per 1 unit of `currency`, indexed by start_utc (None for USD)

    def __post_init__(self):
        f = self.frame.drop_duplicates("start_utc").set_index("start_utc")
        self.open, self.close = f["open"], f["close"]
        self.ohlc4 = (f["open"] + f["high"] + f["low"] + f["close"]) / 4
        self.symbol = f["symbol"]
        self.mult = self.tick_value / self.tick_size

    def usd_rate(self, t) -> float:
        if self.currency == "USD" or self.fx is None:
            return 1.0
        v = self.fx.asof(t)
        return float(v) if np.isfinite(v) else float("nan")


@dataclass
class Config:
    horizon: int
    threshold: float
    direction: int                 # +1: high factor -> expect target up; -1: mean reversion
    window: tuple = ("15:00", "18:00")
    z_lookback: int = 288


@dataclass
class Costs:
    commission: float = 2.5
    slippage_ticks: float = 0.5
    half_spread_ticks: float = 0.5
    fill: str = "next_bar_open"
    pct_notional_per_side: float = 0.0     # e.g. 0.00025 = 0.025% of traded USD notional per side (paper-style)

    @classmethod
    def from_cfg(cls, d):
        return cls(d["commission_usd_per_contract_side"], d["slippage_ticks_per_side"], d["half_spread_ticks"],
                   d["fill"])


@dataclass
class Result:
    trades: pd.DataFrame
    zscore: pd.Series
    meta: dict = field(default_factory=dict)


def rolling_z(s: pd.Series, n: int) -> pd.Series:
    m = s.rolling(n, min_periods=max(50, n // 3)).mean()
    sd = s.rolling(n, min_periods=max(50, n // 3)).std()
    return (s - m) / sd.where(sd > 1e-12)


def window_mask(index: pd.DatetimeIndex, window) -> np.ndarray:
    k = index.tz_convert(KST)
    t0, t1 = dtime.fromisoformat(window[0]), dtime.fromisoformat(window[1])
    t = np.array([x.time() for x in k])
    if t0 <= t1:
        return (t >= t0) & (t < t1)
    return (t >= t0) | (t < t1)


PAIR_SIZING = {"mode": "min_contracts", "good_error": 0.10, "max_error": 0.35}


def pair_quantities(beta: float, va: float, vb: float, max_q: int = 5) -> tuple[int, int] | None:
    """Integer contracts (nA, nB) for a hedge nB*vB ~ beta*nA*vA (error relative to nA*vA).

    v2 ('min_contracts', the brief's 'minimum contract size' rule): the smallest total number of contracts whose
    hedge error is <= good_error; if none, the smallest-error combination with error <= max_error.
    v1 ('min_error'): the smallest error regardless of size, which turned 1:1 trades into 4:5 trades for a <1%
    improvement in hedge error and multiplied costs (see research/cost_audit.py)."""
    if not np.isfinite(beta) or beta <= 0 or va <= 0 or vb <= 0:
        return None
    combos = []
    for na in range(1, max_q + 1):
        for nb in range(1, max_q + 1):
            combos.append((abs(nb * vb - beta * na * va) / (na * va), na + nb, na, nb))
    if PAIR_SIZING["mode"] == "min_error":
        best = min(combos, key=lambda c: (c[0], c[1]))
        return (best[2], best[3]) if best[0] < PAIR_SIZING["max_error"] else None
    good = [c for c in combos if c[0] <= PAIR_SIZING["good_error"]]
    if good:
        best = min(good, key=lambda c: (c[1], c[0]))
        return best[2], best[3]
    best = min(combos, key=lambda c: (c[0], c[1]))
    return (best[2], best[3]) if best[0] < PAIR_SIZING["max_error"] else None


def run(signal: pd.Series, legs: list[Leg], cfg: Config, costs: Costs, *, hedge_beta: pd.Series | None = None,
        period: tuple | None = None, max_q: int = 5) -> Result:
    """legs[0] is the target (single) or long-on-positive-spread leg; legs[1] (optional) is the hedge leg."""
    idx = signal.index
    z = rolling_z(signal, cfg.z_lookback)
    in_win = window_mask(idx, cfg.window)
    win_end_ok = np.zeros(len(idx), dtype=bool)
    # last bar index inside each window run (positions must be flat by then)
    runs = np.flatnonzero(np.diff(np.r_[0, in_win.astype(int), 0]))
    starts, ends = runs[::2], runs[1::2] - 1
    last_in_run = np.full(len(idx), -1)
    for s_, e_ in zip(starts, ends):
        last_in_run[s_:e_ + 1] = e_
    if period is not None:
        lo, hi = pd.Timestamp(period[0]), pd.Timestamp(period[1])
        in_per = (idx >= lo) & (idx < hi)
    else:
        in_per = np.ones(len(idx), dtype=bool)
    leg_open = [leg.open.reindex(idx) for leg in legs]
    leg_ohlc4 = [leg.ohlc4.reindex(idx) for leg in legs]
    leg_close = [leg.close.reindex(idx) for leg in legs]
    leg_sym = [leg.symbol.reindex(idx) for leg in legs]
    zv = z.to_numpy()
    trades = []
    i, n = 0, len(idx)
    fills = leg_ohlc4 if costs.fill == "next_bar_ohlc4" else leg_open
    adverse = costs.fill == "adverse"

    def fill_price(k, j, trade_side, at_close=False):
        """trade_side +1 = buying, -1 = selling. 'adverse' takes the worse of the two reference prices of bar j
        for that direction (buy high, sell low); other modes keep v1 behaviour (entry fill model, exit at open or
        at the window-end close)."""
        if adverse:
            ref = leg_close[k].iat[j] if at_close else leg_open[k].iat[j]
            alt = leg_ohlc4[k].iat[j]
            return max(ref, alt) if trade_side > 0 else min(ref, alt)
        return None
    while i < n - 1:
        if not (in_win[i] and in_per[i]) or not np.isfinite(zv[i]) or abs(zv[i]) < cfg.threshold:
            i += 1
            continue
        e = i + 1
        end_run = last_in_run[i]
        if e > end_run or end_run < 0:
            i += 1
            continue
        x = e + cfg.horizon
        exit_at_close = False
        if x > end_run:
            x, exit_at_close = end_run, True
        # every leg needs real bars at entry and exit, same contract (no roll inside the trade)
        ok = True
        for k in range(len(legs)):
            pe = fills[k].iat[e]
            px = leg_close[k].iat[x] if exit_at_close else leg_open[k].iat[x]
            if not (np.isfinite(pe) and np.isfinite(px)) or leg_sym[k].iat[e] != leg_sym[k].iat[x] \
                    or not np.isfinite(legs[k].usd_rate(idx[x])):
                ok = False
                break
        if not ok or (pd.Timestamp(idx[x]) - pd.Timestamp(idx[e])).total_seconds() > (cfg.horizon + 2) * 300 + 1:
            i += 1
            continue
        side = int(np.sign(zv[i]) * cfg.direction)
        if len(legs) == 1:
            qty = [1]
        else:
            b = float(hedge_beta.iat[i]) if hedge_beta is not None else 1.0
            va = fills[0].iat[e] * legs[0].mult * legs[0].usd_rate(idx[e])
            vb = fills[1].iat[e] * legs[1].mult * legs[1].usd_rate(idx[e])
            q = pair_quantities(b, va, vb, max_q)
            if q is None:
                i += 1
                continue
            qty = list(q)
        gross = cost = 0.0
        legrec = []
        for k, leg in enumerate(legs):
            s_k = side if k == 0 else -side
            if adverse:
                pe = float(fill_price(k, e, s_k))                     # open the position: buy if long
                px = float(fill_price(k, x, -s_k, exit_at_close))     # close it: sell if long
            else:
                pe = float(fills[k].iat[e])
                px = float(leg_close[k].iat[x] if exit_at_close else leg_open[k].iat[x])
            fx_e, fx_x = leg.usd_rate(idx[e]), leg.usd_rate(idx[x])
            g = (px - pe) * leg.mult * qty[k] * s_k * fx_x                  # converted to USD at exit
            c = 2 * qty[k] * (costs.commission + (costs.half_spread_ticks + costs.slippage_ticks) * leg.tick_value
                              * fx_e)                                      # commission assumed in USD
            if costs.pct_notional_per_side:
                c += costs.pct_notional_per_side * qty[k] * leg.mult * (abs(pe) * fx_e + abs(px) * fx_x)
            gross += g
            cost += c
            legrec.append({"code": leg.code, "contract": leg_sym[k].iat[e], "side": s_k, "qty": qty[k],
                           "entry": pe, "exit": px, "gross": g, "currency": leg.currency, "usd_rate": fx_x})
        trades.append({"signal_time": idx[i], "entry_time": idx[e], "exit_time": idx[x], "z": float(zv[i]),
                       "side": side, "gross": gross, "cost": cost, "net": gross - cost,
                       "hold_min": (pd.Timestamp(idx[x]) - pd.Timestamp(idx[e])).total_seconds() / 60
                                   + (5 if exit_at_close else 0),
                       "legs": legrec})
        i = x if x > i else i + 1
    tdf = pd.DataFrame(trades)
    return Result(tdf, z, {"n_window_bars": int((in_win & in_per).sum())})


# ------------------------------------------------------------------------------------------------- metrics
def daily_pnl(trades: pd.DataFrame, days: pd.DatetimeIndex, col="net") -> pd.Series:
    s = pd.Series(0.0, index=days)
    if trades is None or trades.empty:
        return s
    d = pd.to_datetime(trades["exit_time"]).dt.tz_convert(KST).dt.normalize().dt.tz_localize(None)
    agg = trades.groupby(d.values)[col].sum()
    agg.index = pd.to_datetime(agg.index)
    return s.add(agg.reindex(s.index).fillna(0), fill_value=0)


def metrics(trades: pd.DataFrame, days: pd.DatetimeIndex, capital: float) -> dict:
    n = 0 if trades is None or trades.empty else len(trades)
    dn, dg = daily_pnl(trades, days, "net"), daily_pnl(trades, days, "gross")
    r = dn / capital
    sharpe = float(r.mean() / r.std() * np.sqrt(252)) if len(r) > 2 and r.std() > 0 else 0.0
    cum = dn.cumsum()
    mdd = float((cum - cum.cummax()).min()) if len(cum) else 0.0
    out = {"n_trades": n, "n_days": int(len(days)), "gross_pnl": float(dg.sum()), "net_pnl": float(dn.sum()),
           "cost_total": float(dg.sum() - dn.sum()), "return_pct": float(dn.sum() / capital * 100),
           "sharpe": sharpe, "max_drawdown_usd": mdd, "max_drawdown_pct": mdd / capital * 100,
           "daily_sr": float(r.mean() / r.std()) if len(r) > 2 and r.std() > 0 else 0.0,
           "daily_skew": float(r.skew()) if len(r) > 3 else 0.0,
           "daily_kurt": float(r.kurt() + 3) if len(r) > 4 else 3.0}
    if n:
        wins = trades["net"] > 0
        gp, gl = trades.loc[wins, "net"].sum(), -trades.loc[~wins, "net"].sum()
        out.update({"win_rate": float(wins.mean()), "profit_factor": float(gp / gl) if gl > 0 else None,
                    "avg_trade_net": float(trades["net"].mean()), "avg_trade_gross": float(trades["gross"].mean()),
                    "avg_hold_min": float(trades["hold_min"].mean())})
    else:
        out.update({"win_rate": None, "profit_factor": None, "avg_trade_net": None, "avg_trade_gross": None,
                    "avg_hold_min": None})
    return out


def forward_return(legs: list[Leg], idx: pd.DatetimeIndex, h: int, hedge_beta: pd.Series | None = None) -> pd.Series:
    """Target forward log return from open[t+1] to open[t+1+h] (pair: long leg minus beta x hedge leg)."""
    def fr(leg):
        o = leg.open.reindex(idx)
        sym = leg.symbol.reindex(idx)
        r = np.log(o.shift(-(1 + h)) / o.shift(-1))
        return r.where(sym.shift(-1) == sym.shift(-(1 + h)))
    r = fr(legs[0])
    if len(legs) > 1:
        b = hedge_beta.reindex(idx) if hedge_beta is not None else 1.0
        r = r - b * fr(legs[1])
    return r


def ic_stats(z: pd.Series, fwd: pd.Series, mask: np.ndarray) -> dict:
    d = pd.DataFrame({"z": z, "f": fwd})[mask].dropna()
    if len(d) < 30:
        return {"ic": None, "rank_ic": None, "n": int(len(d)), "ic_t": None}
    ic = float(d["z"].corr(d["f"]))
    ric = float(d["z"].rank().corr(d["f"].rank()))
    t = ic * np.sqrt(max(len(d) - 2, 1)) / np.sqrt(max(1 - ic * ic, 1e-12))
    return {"ic": ic, "rank_ic": ric, "n": int(len(d)), "ic_t": float(t)}
