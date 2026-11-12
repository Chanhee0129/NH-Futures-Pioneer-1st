"""Gap-aware two-leg simulator and trade labeller (v2). BACKTEST only.

What changed against backtest.simulate
- works on the full minute grid of panel.py: a missing minute is a row without
  prices, time is measured in real minutes, and nothing can be filled in a gap;
- the live risk limits are applied the way the engine applies them: a trade whose
  planned loss at the stop (stop distance in KRW + round-trip cost) exceeds the
  per-trade limit is refused, and no new entry follows once the day's realised loss
  reaches the daily limit;
- the same `trade_outcome` is used for sequential simulation and for labelling every
  candidate signal (triple barrier: target, stop, time), so a model is trained on
  exactly what the simulator would have done.

PnL basis (one convention everywhere, no double counting): fills are the next present
minute's OPEN moved against us by half the quoted spread plus slippage; fees are added
on top. `frictionless_pnl` uses the unadjusted opens, so
net = frictionless - spread_slippage_cost - fees. Mid-price fills are never assumed.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import backtest as bt

PNL_BASIS = ("next-minute open +/- (half quoted spread + slippage) per leg and fill; fees separate; "
             "net = frictionless - spread_slippage_cost - fees")


@dataclass(frozen=True)
class Risk:
    max_loss_per_trade: float | None = 300_000.0
    daily_loss_limit: float | None = 600_000.0
    entry_start: str = "09:00"
    entry_cutoff: str = "15:00"
    flatten_time: str = "15:30"
    cooldown_minutes: int = 1


def _arrays(frame):
    return {"present": frame["present"].to_numpy(dtype=bool),
            "a_open": frame["a_open"].to_numpy(), "b_open": frame["b_open"].to_numpy(),
            "a_close": frame["a_close"].to_numpy(), "b_close": frame["b_close"].to_numpy(),
            "spread": frame["spread"].to_numpy(), "hhmm": frame["hhmm"].to_numpy(), "n": len(frame)}


def trade_outcome(arr, i, side, target, stop, horizon, qa, qb, leg_a, leg_b, settings, risk,
                  exit_signal=None):
    """Outcome of entering after the signal at minute i. None if the entry cannot fill.

    exit_signal: optional boolean array; True at minute j closes the position.
    """
    n, present = arr["n"], arr["present"]
    e = i + 1
    if e >= n or not present[e] or not present[i]:
        return None                      # the very next minute has no bar: no fill is assumed
    long_spread = side > 0
    a_ref, b_ref = arr["a_open"][e], arr["b_open"][e]
    a_entry = bt._fill(a_ref, long_spread, leg_a, settings)
    b_entry = bt._fill(b_ref, not long_spread, leg_b, settings)
    na, nb = qa * leg_a.multiplier, qb * leg_b.multiplier
    spread0, mae, reason, trigger = arr["spread"][i], 0.0, None, None
    last_present = e
    for j in range(e, n):
        if not present[j]:
            continue                     # no data: nothing can be observed or done
        last_present = j
        mark = side * (na * (arr["a_close"][j] - a_ref) - nb * (arr["b_close"][j] - b_ref))
        mae = min(mae, mark)
        move = side * (arr["spread"][j] - spread0)
        held = j - e + 1                 # real minutes since the entry fill
        if np.isfinite(stop) and move <= -stop:
            reason = "stop"
        elif np.isfinite(target) and move >= target:
            reason = "target"
        elif exit_signal is not None and exit_signal[j]:
            reason = "signal_exit"
        elif held >= horizon:
            reason = "max_hold"
        elif arr["hhmm"][j] >= risk.flatten_time:
            reason = "flatten_time"
        if reason:
            trigger = j
            break
    if reason is None:
        reason, trigger = "session_end", last_present
    exit_index = next((k for k in range(trigger + 1, n) if present[k]), None)
    if exit_index is None:               # nothing after the trigger: leave at the last seen close
        a_out, b_out, exit_index, at_close = arr["a_close"][trigger], arr["b_close"][trigger], trigger, True
    else:
        a_out, b_out, at_close = arr["a_open"][exit_index], arr["b_open"][exit_index], False
    a_exit = bt._fill(a_out, side < 0, leg_a, settings)
    b_exit = bt._fill(b_out, side > 0, leg_b, settings)
    gross = side * (na * (a_exit - a_entry) - nb * (b_exit - b_entry))
    frictionless = side * (na * (a_out - a_ref) - nb * (b_out - b_ref))
    fees = leg_a.fee_rate * na * (a_entry + a_exit) + leg_b.fee_rate * nb * (b_entry + b_exit)
    return {"side": int(side), "signal_minute": int(i), "entry_minute": int(e), "trigger_minute": int(trigger),
            "exit_minute": int(exit_index), "signal_time": arr["hhmm"][i], "entry_time": arr["hhmm"][e],
            "exit_time": arr["hhmm"][exit_index], "exit_reason": reason,
            "exit_delay_minutes": int(exit_index - trigger - (0 if at_close else 1)),
            "holding_bars": int(exit_index - e + (1 if at_close else 0)),
            "qa": int(qa), "qb": int(qb), "a_entry": a_entry, "b_entry": b_entry, "a_exit": a_exit, "b_exit": b_exit,
            "frictionless_pnl": float(frictionless), "spread_slippage_cost": float(frictionless - gross),
            "fees": float(fees), "net_pnl": float(gross - fees), "mae": float(mae),
            "forced": reason in {"flatten_time", "session_end"}}


def _candidate(frame, arr, i, row, leg_a, leg_b, settings, risk):
    """Sizing, cost and the engine-equivalent pre-trade checks for a signal at minute i."""
    beta = frame["beta"].iloc[0]
    sizing = bt.choose_quantities(beta, arr["a_close"][i], arr["b_close"][i], leg_a, leg_b, settings)
    if sizing is None:
        return None, "no_feasible_integer_hedge"
    cost = bt.round_trip_cost(sizing["qa"], sizing["qb"], arr["a_close"][i], arr["b_close"][i], leg_a, leg_b, settings)
    notional_a = sizing["qa"] * leg_a.multiplier * arr["a_close"][i]
    stop = row["stop"]
    if risk.max_loss_per_trade is not None:
        if not np.isfinite(stop):
            return None, "no_stop_defined"
        if notional_a * stop + cost["total"] > risk.max_loss_per_trade:
            return None, "position_loss_limit"
    return {**sizing, "cost": cost, "notional_a": notional_a}, None


def simulate(panel, signals, leg_a, leg_b, settings=bt.Settings(), risk=Risk(), *, days=None, admit=None):
    """Sequential simulation, one position at a time.

    signals: DataFrame aligned with panel.index with columns side, target, stop, horizon,
             rearm and optional exit_long / exit_short / signal.
    admit(row, candidate) -> (bool, reason): the strategy's own entry gate, called after
             sizing and the risk checks. `candidate` carries qa, qb, cost, notional_a.
    Returns (trades, diagnostics).
    """
    trades, rejected = [], {}
    selected = None if days is None else set(days)
    for day, frame in panel.groupby("date", sort=False):
        if selected is not None and day not in selected:
            continue
        arr, sig = _arrays(frame), signals.loc[frame.index]
        side_s, rearm = sig["side"].to_numpy(), sig["rearm"].to_numpy(dtype=bool)
        exit_long = sig["exit_long"].to_numpy(dtype=bool) if "exit_long" in sig else None
        exit_short = sig["exit_short"].to_numpy(dtype=bool) if "exit_short" in sig else None
        rows = sig.to_dict("records")
        i, armed, realised, n = 0, True, 0.0, arr["n"]
        while i < n:
            if not arr["present"][i]:
                i += 1
                continue
            if rearm[i]:
                armed = True
            side = side_s[i]
            if side == 0 or not armed or not np.isfinite(arr["spread"][i]):
                i += 1
                continue
            if not risk.entry_start <= arr["hhmm"][i] < risk.entry_cutoff:
                i += 1
                continue

            def refuse(reason):
                rejected[reason] = rejected.get(reason, 0) + 1

            if risk.daily_loss_limit is not None and realised <= -risk.daily_loss_limit:
                refuse("daily_loss_limit")
                break
            candidate, problem = _candidate(frame, arr, i, rows[i], leg_a, leg_b, settings, risk)
            if problem:
                refuse(problem)
                i += 1
                continue
            if admit is not None:
                ok, why = admit(rows[i], candidate)
                if not ok:
                    refuse(why)
                    i += 1
                    continue
            signal_exit = exit_long if side > 0 else exit_short
            outcome = trade_outcome(arr, i, side, rows[i]["target"], rows[i]["stop"], int(rows[i]["horizon"]),
                                    candidate["qa"], candidate["qb"], leg_a, leg_b, settings, risk, signal_exit)
            if outcome is None:
                refuse("next_minute_missing")
                i += 1
                continue
            outcome.update(date=day, beta=float(frame["beta"].iloc[0]), effective_beta=candidate["effective_beta"],
                           hedge_error=candidate["hedge_error"], gross_notional=candidate["gross_notional"],
                           estimated_round_trip_cost=candidate["cost"]["total"],
                           signal_value=rows[i].get("signal"), expected_net=rows[i].get("expected_net"),
                           lower_bound=rows[i].get("lower_bound"),
                           loss_limit_breached=bool(risk.max_loss_per_trade is not None
                                                    and outcome["net_pnl"] < -risk.max_loss_per_trade))
            trades.append(outcome)
            realised += outcome["net_pnl"]
            armed = False
            i = outcome["exit_minute"] + 1 + risk.cooldown_minutes
    return trades, {"rejected": rejected, "pnl_basis": PNL_BASIS}


def label_events(panel, events, leg_a, leg_b, settings=bt.Settings(), risk=Risk()):
    """Outcome of every candidate signal taken on its own (events may overlap).

    events: DataFrame indexed like panel rows with side, target, stop, horizon.
    Returns a DataFrame indexed by the event rows: net, frictionless, cost, exit_reason, ...
    Future prices are used here only, to build labels; features must come from elsewhere.
    """
    out = []
    for day, frame in panel.groupby("date", sort=False):
        local = events.loc[events.index.intersection(frame.index)]
        if local.empty:
            continue
        arr, offset = _arrays(frame), frame.index[0]
        beta = frame["beta"].iloc[0]
        for index, row in local.iterrows():
            i = index - offset
            if not arr["present"][i] or not np.isfinite(arr["spread"][i]):
                continue
            sizing = bt.choose_quantities(beta, arr["a_close"][i], arr["b_close"][i], leg_a, leg_b, settings)
            if sizing is None:
                continue
            outcome = trade_outcome(arr, i, row["side"], row["target"], row["stop"], int(row["horizon"]),
                                    sizing["qa"], sizing["qb"], leg_a, leg_b, settings, risk)
            if outcome is None:
                continue
            cost = bt.round_trip_cost(sizing["qa"], sizing["qb"], arr["a_close"][i], arr["b_close"][i],
                                      leg_a, leg_b, settings)
            out.append({"row": index, "date": day, "side": outcome["side"], "net": outcome["net_pnl"],
                        "frictionless": outcome["frictionless_pnl"],
                        "cost": outcome["spread_slippage_cost"] + outcome["fees"],
                        "estimated_cost": cost["total"], "exit_reason": outcome["exit_reason"],
                        "holding_minutes": outcome["holding_bars"], "mae": outcome["mae"],
                        "notional_a": sizing["qa"] * leg_a.multiplier * arr["a_close"][i],
                        "qa": sizing["qa"], "qb": sizing["qb"]})
    return pd.DataFrame(out).set_index("row") if out else pd.DataFrame()
