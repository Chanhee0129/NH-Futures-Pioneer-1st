"""Train/validation research of the Week05 Continuation/Reversal rules on GBP48 history.

* Data: :mod:`gbp48_adapter` (train + validation only; sealed_test never loaded).
* Signals: the unchanged Week05 ``reaction`` + ``candidates`` functions, evaluated each
  completed minute t+3..t+30 (first candidate wins), exactly like ``backtest.engine.replay``.
* Fills: next REAL bar open after the signal (<=2 min, else no trade); stop/target only on
  real bars, stop first when both touch; continuation structure break exits at the next
  real open; time exit at the first real open at/after the deadline. Proven no-trade
  carry bars never supply a price.
* Economics: traded product is M6B (tick $0.625); costs = commission/side + spread ticks
  + slippage ticks/side (assumptions, not NH fees). The live risk filters
  (target above cost+buffer, stop loss <= $25) are applied with M6B numbers.
* Selection: grid on train only (min trades), then a single validation check against
  the existing rule. Validation is not used to pick parameters. Test stays sealed.

Outputs (aggregates only, no vendor prices): ``results/gbp48_research.json`` and the
train-only LLM context ``results/gbp48_train_stats.json``.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import statistics
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from week05.data_massive import gbp48_adapter as adapter
from week05.features import reaction
from week05.models import Instrument
from week05.strategies import Parameters, candidates

WEEK = Path(__file__).resolve().parents[1]
UTC = timezone.utc
TICK = 0.0001
M6B_TICK_VALUE = 0.625
COSTS = {"zero": (0.0, 0, 0), "base": (1.0, 2, 1), "2x": (2.0, 4, 2), "4x": (4.0, 8, 4)}
BASELINE = Parameters()  # z 1.5, hold 15, reversal 0.5, stop 1.5 (run.py defaults)
GRID = {"z_threshold": (1.0, 1.5, 2.0, 3.0), "holding_minutes": (5, 15, 30),
        "reversal_fraction": (0.3, 0.5, 0.7), "stop_vol_multiplier": (1.5, 3.0, 5.0, 8.0),
        "reward_risk": (2.0, 3.0)}
FILTERS = ("both", "continuation", "reversal")
MIN_TRAIN_TRADES = 5


def instrument_for(symbol):
    return Instrument(symbol=symbol, product="6B", tick=TICK, tick_value=6.25, multiplier=62500)


def risk_ok(c, cost_key="base"):
    comm, spread, slip = COSTS[cost_key]
    est = 2 * comm + (spread + 2 * slip + 2) * M6B_TICK_VALUE        # TradingEngine estimate
    return c.target_ticks * M6B_TICK_VALUE > est + 1 and c.stop_ticks * M6B_TICK_VALUE + est <= 25


def first_signal(g, params, strategy_filter):
    inst = instrument_for(g.contract)
    for minute in range(3, 31):
        decision = g.event.event_time + timedelta(minutes=minute, milliseconds=1)
        try:
            f = reaction(g.bars, g.event, g.contract, decision)
        except ValueError:
            return None, "FEATURE_UNAVAILABLE"
        cs, _ = candidates(f, g.event, inst, params)
        if not cs:
            continue
        c = cs[0]
        if strategy_filter != "both" and c.strategy != strategy_filter:
            continue
        return c, f
    return None, "NO_SIGNAL"


def simulate_ticks(c, bars):
    """Gross price move in ticks using only real bars; returns dict or reason string."""
    real = sorted(adapter.executable(bars), key=lambda b: b.start)
    after = [b for b in real if b.start > c.signal_time]
    if not after or after[0].start - c.signal_time > timedelta(minutes=2):
        return "NO_EXECUTABLE_ENTRY"
    first = after[0]
    sign = 1 if c.side == "LONG" else -1
    entry = first.open
    stop = entry - sign * c.stop_ticks * TICK
    take = entry + sign * c.target_ticks * TICK
    deadline = first.start + timedelta(minutes=c.holding_minutes)
    exit_px, reason = None, "TIME"
    for b in [x for x in after if x.start < deadline]:
        stop_hit = b.low <= stop if sign > 0 else b.high >= stop
        take_hit = b.high >= take if sign > 0 else b.low <= take
        if stop_hit:
            exit_px = min(stop, b.open) if sign > 0 else max(stop, b.open)
            reason = "STOP_FIRST_AMBIGUOUS" if take_hit else "STOP"
            break
        if take_hit:
            exit_px, reason = take, "TARGET"
            break
        if c.strategy == "continuation" and sign * (b.close - c.structure_price) <= 0:
            nxt = [x for x in after if x.start > b.start and x.start <= deadline]
            if not nxt:
                return "STRUCTURE_EXIT_NO_REAL_BAR"
            exit_px, reason = nxt[0].open, "STRUCTURE_BREAK"
            break
    if exit_px is None:
        ending = [x for x in after if x.start >= deadline]
        if not ending or ending[0].start - deadline > timedelta(minutes=5):
            return "TIME_EXIT_NO_REAL_BAR"
        exit_px = ending[0].open
    return {"ticks": round(sign * (exit_px - entry) / TICK, 3), "reason": reason, "side": c.side,
            "strategy": c.strategy, "holding": c.holding_minutes,
            "entry_minute": int((first.start - c.signal_time).total_seconds() // 60)}


def net_usd(ticks, cost_key, tick_value=M6B_TICK_VALUE):
    comm, spread, slip = COSTS[cost_key]
    return (ticks - spread - 2 * slip) * tick_value - 2 * comm


def evaluate(events, params, strategy_filter="both"):
    trades, skipped = [], {}
    for g in events:
        c, info = first_signal(g, params, strategy_filter)
        if c is None:
            skipped[info] = skipped.get(info, 0) + 1
            continue
        if not risk_ok(c):
            skipped["RISK_FILTER"] = skipped.get("RISK_FILTER", 0) + 1
            continue
        r = simulate_ticks(c, g.bars)
        if isinstance(r, str):
            skipped[r] = skipped.get(r, 0) + 1
            continue
        r.update(event_id=g.event.event_id, kind=g.event.kind, abs_z=round(abs(info.z), 2))
        trades.append(r)
    return trades, skipped


def summarize(trades, n_events):
    out = {"events": n_events, "trades": len(trades)}
    for k in COSTS:
        nets = [net_usd(t["ticks"], k) for t in trades]
        eq = pk = dd = 0.0
        for v in nets:
            eq += v; pk = max(pk, eq); dd = max(dd, pk - eq)
        out[k] = {"net_usd": round(sum(nets), 2),
                  "mean_per_trade_usd": round(statistics.mean(nets), 2) if nets else None,
                  "mean_per_event_usd": round(sum(nets) / n_events, 3) if n_events else None,
                  "win_rate": round(sum(v > 0 for v in nets) / len(nets), 3) if nets else None,
                  "max_drawdown_usd": round(dd, 2),
                  "commission_usd": round(len(trades) * 2 * COSTS[k][0], 2),
                  "spread_slippage_usd": round(len(trades) * (COSTS[k][1] + 2 * COSTS[k][2]) * M6B_TICK_VALUE, 2),
                  "gross_usd": round(sum(t["ticks"] for t in trades) * M6B_TICK_VALUE, 2)}
    out["gross_ticks"] = round(sum(t["ticks"] for t in trades), 2)
    out["exit_reasons"] = {r: sum(t["reason"] == r for t in trades) for r in sorted({t["reason"] for t in trades})}
    out["by_strategy_side"] = {f"{s}/{d}": sum(1 for t in trades if t["strategy"] == s and t["side"] == d)
                               for s, d in sorted({(t["strategy"], t["side"]) for t in trades})}
    return out


def train_stats(trades, n_events, params, strategy_filter):
    """Train-split aggregates for the LLM: no prices, no event ids, no validation/test."""
    groups = {}
    for t in trades:
        groups.setdefault((t["strategy"], t["side"]), []).append(t)
    rows = []
    for (s, d), ts in sorted(groups.items()):
        nets = [net_usd(t["ticks"], "base") for t in ts]
        rows.append({"strategy": s, "side": d, "trades": len(ts),
                     "mean_gross_ticks": round(statistics.mean(t["ticks"] for t in ts), 2),
                     "mean_net_usd_m6b_base_cost": round(statistics.mean(nets), 2),
                     "win_rate_base_cost": round(sum(v > 0 for v in nets) / len(nets), 3)})
    return {"split": "train", "train_events": n_events, "validation_used": False, "test_used": False,
            "parameters": {**asdict(params), "strategy_filter": strategy_filter},
            "rows": rows, "cost_basis": "M6B; commission $1/side, 2-tick spread, 1-tick slippage/side (assumptions)",
            "caveat": "Small-sample historical aggregates; not validated edge; not order authority"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=WEEK / "results" / "gbp48_research.json")
    ap.add_argument("--stats-out", type=Path, default=WEEK / "results" / "gbp48_train_stats.json")
    a = ap.parse_args(argv)
    events, excluded, prov = adapter.load()
    train = [g for g in events if g.partition == "train"]
    val = [g for g in events if g.partition == "validation"]
    assert all(g.partition in ("train", "validation") for g in events)

    base_tr, base_tr_skip = evaluate(train, BASELINE)
    results = []
    for values in itertools.product(*GRID.values()):
        params = Parameters(**dict(zip(GRID, values)))
        for flt in FILTERS:
            tr, _ = evaluate(train, params, flt)
            if len(tr) < MIN_TRAIN_TRADES:
                continue
            s = summarize(tr, len(train))
            results.append((s["base"]["mean_per_event_usd"], params, flt, s))
    results.sort(key=lambda x: x[0], reverse=True)
    if not results:
        raise SystemExit("NO_CONFIG_WITH_MIN_TRAIN_TRADES")
    best_score, best_p, best_f, best_train = results[0]
    # One validation look for the existing rule and the single train-selected rule.
    base_va, base_va_skip = evaluate(val, BASELINE)
    best_va, best_va_skip = evaluate(val, best_p, best_f)
    baseline_val, selected_val = summarize(base_va, len(val)), summarize(best_va, len(val))
    improved = (selected_val["base"]["net_usd"] > baseline_val["base"]["net_usd"]
                and selected_val["base"]["net_usd"] > 0 and selected_val["trades"] >= 3)
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "data": {**prov, "train_events": len(train), "validation_events": len(val),
                 "sealed_test_loaded": False, "excluded": excluded,
                 "proven_no_trade_minutes": sum(len(g.proven_no_trade_minutes) for g in events),
                 "no_trade_minutes_executable": False},
        "baseline_rule": {"parameters": asdict(BASELINE), "train": summarize(base_tr, len(train)),
                          "train_skipped": base_tr_skip, "validation": baseline_val,
                          "validation_skipped": base_va_skip},
        "search": {"grid": {k: list(v) for k, v in GRID.items()}, "filters": list(FILTERS),
                   "configs_evaluated": len(list(itertools.product(*GRID.values()))) * len(FILTERS),
                   "configs_with_min_train_trades": len(results), "min_train_trades": MIN_TRAIN_TRADES,
                   "objective": "train mean net USD per event, M6B, base cost",
                   "top5_train": [{"parameters": asdict(p), "filter": f, "train_base_mean_per_event": sc,
                                   "train_trades": s["trades"]} for sc, p, f, s in results[:5]]},
        "selected_rule": {"parameters": asdict(best_p), "filter": best_f, "train": best_train,
                          "validation": selected_val, "validation_skipped": best_va_skip},
        "verdict": {"better_than_existing_on_validation": improved,
                    "oos_gate_train12_validation12": "NOT_MET" if len(val) < 12 else "COUNTS_MET",
                    "edge_evidence_validation_passed": False,
                    "status": "EXPLORATORY_NO_GO" if not improved or len(val) < 12 else "EXPLORATORY_CANDIDATE_REQUIRES_MORE_OOS",
                    "multiple_testing_note": f"{len(list(itertools.product(*GRID.values()))) * len(FILTERS)} configurations searched on {len(train)} train events; selection bias expected"},
        "execution_assumptions": ["next real 1-minute open after signal; no bid/ask; spread/slippage assumed",
                                  "OHLC stop/target conflict -> stop first", "bar known at its close",
                                  "proven no-trade minutes never used as fills",
                                  "6B prices used for M6B economics (same underlying, same tick)"],
        "orders_sent": 0, "real_model_calls": 0}
    a.out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    stats = {"generated_at": report["generated_at"], "available_at": report["generated_at"],
             "source": f"{adapter.SOURCE_BRANCH}@{adapter.SOURCE_COMMIT[:7]} Massive 6B, train split only",
             "existing_rule": train_stats(base_tr, len(train), BASELINE, "both"),
             "train_selected_rule": train_stats(evaluate(train, best_p, best_f)[0], len(train), best_p, best_f),
             "validation_verdict": "NOT_PROVIDED_TO_MODEL", "test": "SEALED"}
    a.stats_out.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"baseline_train": report["baseline_rule"]["train"]["base"],
                      "baseline_val": baseline_val["base"], "selected": report["selected_rule"]["parameters"],
                      "selected_filter": best_f, "selected_train": best_train["base"],
                      "selected_val": selected_val["base"], "selected_val_trades": selected_val["trades"],
                      "verdict": report["verdict"]}, indent=1))


if __name__ == "__main__":
    main()
