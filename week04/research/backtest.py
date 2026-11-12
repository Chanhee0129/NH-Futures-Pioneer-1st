"""Two-leg spread backtester with explicit costs. BACKTEST mode only: reads stored
bars, never contacts a broker.

Timing: a signal uses data up to the close of bar t and is filled at the OPEN of bar
t+1, moved against us by half the quoted spread plus slippage, on both legs, on
entry and on exit. Fees are charged per fill. No mid-price fills.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import math

import numpy as np
import pandas as pd

from . import factor_dsl as dsl


def krx_stock_futures_tick(price):
    for ceiling, tick in ((2000, 1), (5000, 5), (20000, 10), (50000, 50), (200000, 100), (500000, 500)):
        if price < ceiling:
            return float(tick)
    return 1000.0


@dataclass(frozen=True)
class Leg:
    symbol: str
    multiplier: float
    fee_rate: float
    max_contracts: int
    tick_size: float | None = None          # fixed tick (index futures)
    tick_rule: str | None = None            # "krx_stock_futures"
    spread_ticks: float = 1.0               # assumed quoted bid-ask width in ticks
    tick_bps_override: float | None = None  # stress: force tick = price * bps / 1e4

    def tick(self, price):
        if self.tick_bps_override is not None:
            return price * self.tick_bps_override / 1e4
        if self.tick_rule == "krx_stock_futures":
            return krx_stock_futures_tick(price)
        return float(self.tick_size)


@dataclass(frozen=True)
class Settings:
    slippage_ticks: float = 0.5      # per leg, per fill, on top of the half spread
    cost_gate: bool = True           # engine rule: expected gross must exceed cost * buffer
    cost_buffer: float = 1.5
    max_gross_notional: float = 100_000_000.0
    max_hedge_error: float = 0.05
    entry_start: str = "09:00"
    entry_cutoff: str = "15:00"
    flatten_time: str = "15:30"
    cooldown_bars: int = 1
    account_equity: float = 100_000_000.0


def choose_quantities(beta, price_a, price_b, leg_a, leg_b, settings):
    """Smallest-notional integer hedge within the hedge-error and notional limits."""
    if not (np.isfinite(beta) and beta > 0):
        return None
    ratio = beta * leg_a.multiplier * price_a / (leg_b.multiplier * price_b)
    best = None
    for qa in range(1, leg_a.max_contracts + 1):
        desired = qa * ratio
        lower = max(1, math.ceil(desired * (1 - settings.max_hedge_error) - 1e-12))
        upper = min(leg_b.max_contracts, math.floor(desired * (1 + settings.max_hedge_error) + 1e-12))
        if lower > upper:
            continue
        qb = lower
        effective = qb * leg_b.multiplier * price_b / (qa * leg_a.multiplier * price_a)
        error = abs(effective / beta - 1)
        gross = qa * leg_a.multiplier * price_a + qb * leg_b.multiplier * price_b
        if error > settings.max_hedge_error + 1e-12 or gross > settings.max_gross_notional:
            continue
        rank = (gross, error, qa, qb)
        if best is None or rank < best[0]:
            best = (rank, {"qa": qa, "qb": qb, "effective_beta": effective, "hedge_error": error,
                           "gross_notional": gross})
    return best[1] if best else None


def round_trip_cost(qa, qb, price_a, price_b, leg_a, leg_b, settings):
    na, nb = qa * leg_a.multiplier, qb * leg_b.multiplier
    ta, tb = leg_a.tick(price_a), leg_b.tick(price_b)
    spread = na * ta * leg_a.spread_ticks + nb * tb * leg_b.spread_ticks
    slippage = 2 * settings.slippage_ticks * (na * ta + nb * tb)
    fees = 2 * (na * price_a * leg_a.fee_rate + nb * price_b * leg_b.fee_rate)
    return {"bid_ask": spread, "slippage": slippage, "fees": fees, "total": spread + slippage + fees}


# ------------------------------------------------------------------ strategies

def _frame(panel, **columns):
    out = pd.DataFrame(index=panel.index)
    for key, value in columns.items():
        out[key] = value
    return out


@dataclass(frozen=True)
class BaselineZ:
    """Rolling Z-score mean reversion as in the live engine: enter at entry<=|Z|<stop,
    target/stop frozen at entry, re-arm when |Z|<=rearm."""
    window: int = 60
    entry_z: float = 2.0
    exit_z: float = 0.5
    stop_z: float = 3.5
    rearm_z: float = 1.0
    max_hold: int = 30
    name: str = "baseline_zscore"

    def prepare(self, panel):
        z = dsl.evaluate(dsl.parse(f"rolling_zscore(spread, {self.window})"), panel)
        sigma = dsl.evaluate(dsl.parse(f"rolling_std(spread, {self.window})"), panel)
        magnitude = z.abs()
        active = (magnitude >= self.entry_z) & (magnitude < self.stop_z)
        side = (-np.sign(z)).where(active, 0.0).fillna(0.0)
        edge = ((magnitude - self.exit_z) * sigma).where(active)
        return _frame(panel, side=side, edge=edge, target=edge,
                      stop=((self.stop_z - magnitude) * sigma).where(active),
                      exit_long=False, exit_short=False, rearm=(magnitude <= self.rearm_z).fillna(False),
                      signal=z)


@dataclass(frozen=True)
class RelativeMomentum:
    """Pre-registered control: follow the spread's k-bar move when it is unusually
    large, leg-A volume is expanding and the direction persisted. Not tuned."""
    lookback: int = 10
    window: int = 60
    entry_z: float = 1.5
    volume_ratio: float = 1.2
    target_sigma: float = 1.5
    stop_sigma: float = 1.0
    max_hold: int = 30
    name: str = "relative_momentum"

    def prepare(self, panel):
        ev = lambda text: dsl.evaluate(dsl.parse(text), panel)  # noqa: E731
        k, w = self.lookback, self.window
        mz = ev(f"rolling_zscore(delta(spread, {k}), {w})")
        sigma = ev(f"rolling_std(spread, {w})")
        volume = ev("rolling_mean(a_volume, 5) / rolling_mean(a_volume, 30)")
        half = max(1, k // 2)
        persist = ev(f"sign(delta(spread, {half})) * sign(lag(delta(spread, {half}), {half}))")
        active = (mz.abs() >= self.entry_z) & (volume >= self.volume_ratio) & (persist > 0)
        side = np.sign(mz).where(active, 0.0).fillna(0.0)
        return _frame(panel, side=side, edge=(self.target_sigma * sigma).where(active),
                      target=self.target_sigma * sigma, stop=self.stop_sigma * sigma,
                      exit_long=(mz < 0).fillna(False), exit_short=(mz > 0).fillna(False),
                      rearm=(mz.abs() < 0.5).fillna(False), signal=mz)


@dataclass(frozen=True)
class ScoreStrategy:
    """Trade a standardised factor score. All numbers are fixed before evaluation:
    mean/std/gamma come from the train window, theta from the train grid."""
    name: str
    formulas: tuple            # ((formula, direction, mean, std), ...) -> averaged score
    theta: float               # entry threshold on |score|
    gamma: float               # train slope: E[spread change over horizon | score] = gamma*score
    horizon: int               # max holding bars
    stop_sigma: float = 2.0
    sigma_window: int = 60

    def score(self, panel):
        parts = []
        for formula, direction, mean, std in self.formulas:
            values = dsl.evaluate(dsl.parse(formula), panel)
            parts.append(direction * (values - mean) / std if std > dsl.EPS else values * np.nan)
        return pd.concat(parts, axis=1).mean(axis=1, skipna=False)

    def prepare(self, panel):
        score = self.score(panel)
        sigma = dsl.evaluate(dsl.parse(f"rolling_std(spread, {self.sigma_window})"), panel)
        active = score.abs() >= self.theta
        side = np.sign(score).where(active, 0.0).fillna(0.0)
        edge = (self.gamma * score.abs()).where(active & (self.gamma > 0))
        return _frame(panel, side=side, edge=edge, target=np.nan, stop=self.stop_sigma * sigma,
                      exit_long=(score <= 0).fillna(False), exit_short=(score >= 0).fillna(False),
                      rearm=(score.abs() < self.theta / 2).fillna(False), signal=score)


@dataclass(frozen=True)
class GatedBaseline:
    """Baseline entries that the factor score agrees with. The gate can only remove
    baseline trades; exits, sizing and stops are the baseline's."""
    name: str
    baseline: BaselineZ
    gate: ScoreStrategy
    min_agreement: float = 0.0

    @property
    def max_hold(self):
        return self.baseline.max_hold

    def prepare(self, panel):
        base = self.baseline.prepare(panel)
        score = self.gate.score(panel)
        agree = (base["side"] * score) > self.min_agreement
        base["side"] = base["side"].where(agree, 0.0)
        base["gate_score"] = score
        return base


def max_hold_of(strategy):
    return getattr(strategy, "max_hold", None) or getattr(strategy, "horizon")


# ------------------------------------------------------------------ simulation

def _fill(price, buy, leg, settings):
    adverse = (0.5 * leg.spread_ticks + settings.slippage_ticks) * leg.tick(price)
    return price + adverse if buy else price - adverse


def simulate(panel, strategy, leg_a, leg_b, settings=Settings(), *, days=None, prepared=None):
    """Returns a list of trade dicts. `prepared` may carry strategy.prepare(panel)."""
    if panel.empty:
        return []
    signals = prepared if prepared is not None else strategy.prepare(panel)
    hold_limit = max_hold_of(strategy)
    selected = None if days is None else set(days)
    trades = []
    for day, frame in panel.groupby("date", sort=False):
        if selected is not None and day not in selected:
            continue
        if not np.isfinite(frame["beta"].iloc[0]):
            continue
        sig = signals.loc[frame.index]
        n = len(frame)
        a_open, b_open = frame["a_open"].to_numpy(), frame["b_open"].to_numpy()
        a_close, b_close = frame["a_close"].to_numpy(), frame["b_close"].to_numpy()
        spread, hhmm, stale = frame["spread"].to_numpy(), frame["hhmm"].to_numpy(), frame["stale"].to_numpy()
        side_s, edge_s = sig["side"].to_numpy(), sig["edge"].to_numpy()
        target_s, stop_s = sig["target"].to_numpy(dtype="float64"), sig["stop"].to_numpy(dtype="float64")
        exit_long, exit_short, rearm = (sig[c].to_numpy(dtype=bool) for c in ("exit_long", "exit_short", "rearm"))
        beta = float(frame["beta"].iloc[0])
        position, armed, cooldown_until = None, True, -1
        for i in range(n):
            if position is None:
                if rearm[i]:
                    armed = True
                side = side_s[i]
                if (side == 0 or not armed or i + 1 >= n or i < cooldown_until or stale[i]
                        or not settings.entry_start <= hhmm[i] < settings.entry_cutoff
                        or not np.isfinite(spread[i])):
                    continue
                sizing = choose_quantities(beta, a_close[i], b_close[i], leg_a, leg_b, settings)
                if sizing is None:
                    continue
                qa, qb = sizing["qa"], sizing["qb"]
                cost = round_trip_cost(qa, qb, a_close[i], b_close[i], leg_a, leg_b, settings)
                expected = qa * leg_a.multiplier * a_close[i] * edge_s[i] if np.isfinite(edge_s[i]) else np.nan
                if settings.cost_gate and not (np.isfinite(expected) and expected > cost["total"] * settings.cost_buffer):
                    continue
                long_spread = side > 0
                position = {
                    "date": day, "side": int(side), "signal_bar": i, "entry_bar": i + 1,
                    "signal_time": hhmm[i], "entry_time": hhmm[i + 1], "signal_value": float(sig["signal"].iloc[i]),
                    "qa": qa, "qb": qb, "beta": beta, "effective_beta": sizing["effective_beta"],
                    "hedge_error": sizing["hedge_error"], "gross_notional": sizing["gross_notional"],
                    "a_entry_ref": a_open[i + 1], "b_entry_ref": b_open[i + 1],
                    "a_entry": _fill(a_open[i + 1], long_spread, leg_a, settings),
                    "b_entry": _fill(b_open[i + 1], not long_spread, leg_b, settings),
                    "spread_at_signal": spread[i], "target": target_s[i], "stop": stop_s[i],
                    "expected_gross": None if not np.isfinite(expected) else float(expected),
                    "estimated_round_trip_cost": cost["total"], "mae": 0.0,
                }
                armed = False
                continue
            if i < position["entry_bar"]:
                continue
            side = position["side"]
            na, nb = position["qa"] * leg_a.multiplier, position["qb"] * leg_b.multiplier
            mark = side * (na * (a_close[i] - position["a_entry_ref"]) - nb * (b_close[i] - position["b_entry_ref"]))
            position["mae"] = min(position["mae"], mark)
            move = side * (spread[i] - position["spread_at_signal"])
            held = i - position["entry_bar"] + 1
            reason = None
            if np.isfinite(position["stop"]) and move <= -position["stop"]:
                reason = "stop"
            elif np.isfinite(position["target"]) and move >= position["target"]:
                reason = "target"
            elif (exit_long[i] if side > 0 else exit_short[i]):
                reason = "signal_exit"
            elif held >= hold_limit:
                reason = "max_hold"
            elif hhmm[i] >= settings.flatten_time:
                reason = "flatten_time"
            if i == n - 1 and reason is None:
                reason = "session_end"
            if reason is None:
                continue
            if i + 1 < n:
                ref_a, ref_b, exit_time = a_open[i + 1], b_open[i + 1], hhmm[i + 1]
            else:
                ref_a, ref_b, exit_time = a_close[i], b_close[i], hhmm[i]
            a_exit = _fill(ref_a, side < 0, leg_a, settings)   # closing a long A leg sells
            b_exit = _fill(ref_b, side > 0, leg_b, settings)
            gross = side * (na * (a_exit - position["a_entry"]) - nb * (b_exit - position["b_entry"]))
            frictionless = side * (na * (ref_a - position["a_entry_ref"]) - nb * (ref_b - position["b_entry_ref"]))
            fees = (leg_a.fee_rate * na * (position["a_entry"] + a_exit)
                    + leg_b.fee_rate * nb * (position["b_entry"] + b_exit))
            position.update(exit_time=exit_time, exit_reason=reason, a_exit=a_exit, b_exit=b_exit,
                            holding_bars=held, frictionless_pnl=frictionless,
                            spread_slippage_cost=frictionless - gross, fees=fees,
                            net_pnl=gross - fees, forced=reason in {"flatten_time", "session_end"},
                            residual_notional=abs(na * position["a_entry_ref"] * position["beta"]
                                                  - nb * position["b_entry_ref"]))
            trades.append(position)
            position, cooldown_until = None, i + 1 + settings.cooldown_bars
    return trades


# ------------------------------------------------------------------ metrics

MIN_TRADES_FOR_RATIOS = 20
MIN_DAYS_FOR_SHARPE = 20


def summarize(trades, days, settings=Settings()):
    days = list(days)
    pnl = np.array([t["net_pnl"] for t in trades], dtype="float64")
    daily = {day: 0.0 for day in days}
    for trade in trades:
        daily[trade["date"]] = daily.get(trade["date"], 0.0) + trade["net_pnl"]
    series = np.array([daily[day] for day in sorted(daily)], dtype="float64")
    equity = np.cumsum(pnl) if len(pnl) else np.array([0.0])
    drawdown = float(np.max(np.maximum.accumulate(np.concatenate([[0.0], equity])) - np.concatenate([[0.0], equity])))
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    total = float(pnl.sum())
    enough_trades, enough_days = len(pnl) >= MIN_TRADES_FOR_RATIOS, len(series) >= MIN_DAYS_FOR_SHARPE
    sharpe = sortino = None
    if enough_days and series.std(ddof=1) > 0:
        sharpe = float(series.mean() / series.std(ddof=1) * math.sqrt(252))
        downside = series[series < 0]
        if len(downside) > 1 and downside.std(ddof=1) > 0:
            sortino = float(series.mean() / downside.std(ddof=1) * math.sqrt(252))
    best_day = float(series.max()) if len(series) else 0.0
    return {
        "days": len(days), "trades": int(len(pnl)), "net_pnl": total,
        "account_return": total / settings.account_equity,
        "win_rate": float(len(wins) / len(pnl)) if len(pnl) else None,
        "avg_win": float(wins.mean()) if len(wins) else None,
        "avg_loss": float(losses.mean()) if len(losses) else None,
        "expectancy": float(pnl.mean()) if len(pnl) else None,
        "profit_factor": float(wins.sum() / -losses.sum()) if len(losses) and len(wins) else None,
        "max_drawdown": drawdown,
        "avg_holding_bars": float(np.mean([t["holding_bars"] for t in trades])) if trades else None,
        "fees": float(sum(t["fees"] for t in trades)),
        "spread_slippage_cost": float(sum(t["spread_slippage_cost"] for t in trades)),
        "frictionless_pnl": float(sum(t["frictionless_pnl"] for t in trades)),
        "max_adverse_excursion": float(min((t["mae"] for t in trades), default=0.0)),
        "forced_exit_trades": int(sum(t["forced"] for t in trades)),
        "forced_exit_pnl": float(sum(t["net_pnl"] for t in trades if t["forced"])),
        "max_hedge_error": float(max((t["hedge_error"] for t in trades), default=0.0)),
        "best_day_share": (best_day / total) if total > 0 else None,
        "positive_days": int((series > 0).sum()), "negative_days": int((series < 0).sum()),
        "sharpe": sharpe, "sortino": sortino,
        "ratios_reliable": bool(enough_trades), "sharpe_reliable": bool(enough_days),
        "sample_warning": None if enough_trades and enough_days else
        f"표본 부족: 거래 {len(pnl)}건/{MIN_TRADES_FOR_RATIOS}, 거래일 {len(series)}일/{MIN_DAYS_FOR_SHARPE}",
    }


def stress(leg, *, tick_bps):
    return replace(leg, tick_bps_override=tick_bps)
