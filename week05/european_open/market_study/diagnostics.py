"""Why the 08:00 London breakout/fade does not beat the 07:00 / 09:00 clocks.

Train + Validation only, the SAME frozen arms (B1, B2, R1) as the C2 study.
Nothing here is optimised; each grid point re-scores the identical trade set
under a different explicit cost decomposition. Test dates are never touched.
"""
from __future__ import annotations

import argparse
import json
import statistics
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from week05.european_open.core import MULTIPLIER, TICK, Costs, read_bars, read_sessions, run_proposal
from week05.european_open.run_research import screened_sessions, split
from week05.european_open.market_data.qualify import atomic_write_text, sha256_file
from week05.european_open.market_study.study import arms, at_hour, bootstrap_mean_ci, window_rows

# Cost components (USD per contract; MGC tick = $1). Each is an explicit assumption
# with its evidence label; none is an NH-confirmed account fee.
# fee_cme_nfa: CME Fee Finder non-member Globex estimate $0.70/side + NFA $0.01/side (2026-07-01);
# NH broker commission is NOT known and is added on top in the higher rows.
FEE_PER_SIDE = {"fee_0": 0.0, "fee_cme_nfa_0.71": 0.71, "fee_v2_assumption": 1.0, "fee_retail_high": 2.5}
SPREAD_TICKS = {"spread_1tick_min": 1.0, "spread_2tick_live_median_20261117": 2.0}
SLIP_TICKS_PER_SIDE = {"slip_0": 0.0, "slip_1": 1.0}


def cost_grid(sets, idx, props):
    rows = []
    for part in ("train", "validation"):
        for name, p in props.items():
            if p is None:
                continue
            for fk, fee in FEE_PER_SIDE.items():
                for sk, spr in SPREAD_TICKS.items():
                    for lk, slip in SLIP_TICKS_PER_SIDE.items():
                        c = Costs(fee, spr, slip)
                        res = run_proposal(sets[part], idx, p, c)
                        n = len(res["trades"])
                        rows.append({"split": part, "arm": name, "fee": fk, "spread": sk, "slippage": lk,
                                     "round_trip_usd": round(c.round_trip_usd(), 2), "trades": n,
                                     "net_usd": round(sum(res["daily_net_usd"].values()), 2),
                                     "gross_usd": round(sum(t["gross_usd"] for t in res["trades"]), 2)})
    return rows


def excursions(idx, session, trade, hold_minutes):
    """Gross MFE/MAE (ticks) from the raw entry open over the planned holding window."""
    sign = 1 if trade["side"] == "LONG" else -1
    entry_t = __import__("datetime").datetime.fromisoformat(trade["entry_time"])
    first = idx[(session.symbol, entry_t)]
    fav = adv = 0.0
    for i in range(hold_minutes):
        b = idx.get((session.symbol, entry_t + timedelta(minutes=i)))
        if b is None:
            break
        fav = max(fav, sign * ((b.high if sign > 0 else b.low) - first.open) / TICK)
        adv = max(adv, -sign * ((b.low if sign > 0 else b.high) - first.open) / TICK)
    sig_t = __import__("datetime").datetime.fromisoformat(trade["signal_time"]) - timedelta(minutes=1, seconds=2)
    sig_bar = idx.get((session.symbol, sig_t.replace(second=0, microsecond=0)))
    drift = sign * (first.open - sig_bar.close) / TICK if sig_bar else None
    return fav, adv, drift


def clock_diagnostics(sets, idx, props, cost):
    tv = sets["train"] + sets["validation"]
    out = []
    for name, p in props.items():
        if p is None:
            continue
        for h in (7, 8, 9):
            ss = []
            for s in tv:
                try:
                    window_rows(idx, s, h)
                    ss.append(at_hour(s, h))
                except (KeyError, ValueError):
                    continue
            res = run_proposal(ss, idx, p, cost)
            by = {s.london_date.isoformat(): s for s in ss}
            trades = res["trades"]
            n = len(trades)
            reasons = {}
            mfe, mae, drift = [], [], []
            for t in trades:
                reasons[t["exit_reason"]] = reasons.get(t["exit_reason"], 0) + 1
                f, a, d = excursions(idx, by[t["london_date"]], t, p.holding_minutes)
                mfe.append(f), mae.append(a)
                if d is not None:
                    drift.append(d)
            stop_t = [round((t["entry_price"] - t["stop_price"]) / TICK * (1 if t["side"] == "LONG" else -1)) for t in trades]
            gross = [t["gross_usd"] for t in trades]
            out.append({
                "arm": name, "clock_london": f"{h:02d}:00", "sessions": len(ss), "trades": n,
                "gross_usd": round(sum(gross), 2), "net_usd_at_cost": round(sum(res["daily_net_usd"].values()), 2),
                "gross_per_trade_usd": round(statistics.mean(gross), 3) if n else None,
                "gross_per_trade_ci95": bootstrap_mean_ci(gross),
                "breakeven_round_trip_usd": round(statistics.mean(gross), 3) if n else None,
                "hit_rate_gross": round(sum(g > 0 for g in gross) / n, 3) if n else None,
                "exit_reasons": reasons,
                "median_stop_ticks": statistics.median(stop_t) if stop_t else None,
                "median_mfe_ticks": statistics.median(mfe) if mfe else None,
                "median_mae_ticks": statistics.median(mae) if mae else None,
                "stop_hit_share": round((reasons.get("STOP", 0) + reasons.get("STOP_FIRST_AMBIGUOUS", 0)) / n, 3) if n else None,
                "mean_signal_close_to_entry_drift_ticks": round(statistics.mean(drift), 3) if drift else None,
                "drift_ci95": bootstrap_mean_ci(drift),
            })
    return out


def asia_drift_train_only(idx, train):
    """Pre-registered descriptive check for hypothesis H-B (Train only): does the
    00:00->07:30 London drift reverse between 08:00 and 09:00? Returns correlation."""
    xs, ys = [], []
    for s in train:
        o = s.open_time
        a = idx.get((s.symbol, o - timedelta(hours=8)))
        b = idx.get((s.symbol, o - timedelta(minutes=31)))
        c = idx.get((s.symbol, o - timedelta(minutes=1)))
        d = idx.get((s.symbol, o + timedelta(minutes=59)))
        if a and b and c and d:
            xs.append((b.close - a.open) / TICK)
            ys.append((d.close - c.close) / TICK)
    if len(xs) < 10:
        return {"n": len(xs), "status": "INSUFFICIENT_BARS_IN_PUBLISHED_WINDOW"}
    mx, my = statistics.mean(xs), statistics.mean(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / len(xs)
    return {"n": len(xs), "corr": round(cov / (statistics.pstdev(xs) * statistics.pstdev(ys)), 3)}


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--bars", type=Path, required=True)
    a.add_argument("--sessions", type=Path, required=True)
    a.add_argument("--out", type=Path, default=Path("week05/european_open/results/market_study"))
    args = a.parse_args(argv)
    bars, sessions = read_bars(args.bars), read_sessions(args.sessions)
    idx, eligible, _ = screened_sessions(bars, sessions)
    sets = split(eligible)
    props = arms()
    report = {
        "scope": "TRAIN_AND_VALIDATION_ONLY; frozen arms; no parameter search; test sealed",
        "split_counts": {k: len(v) for k, v in sets.items()},
        "inputs": {"bars_sha256": sha256_file(args.bars), "sessions_sha256": sha256_file(args.sessions)},
        "cost_grid": cost_grid(sets, idx, props),
        "clock_diagnostics_base_cost": clock_diagnostics(sets, idx, props, Costs(1.0, 2.0, 1.0)),
        "h_b_asia_drift_train_only": asia_drift_train_only(idx, sets["train"]),
        "orders_sent": 0, "llm_calls": 0, "oos_consumed": False,
    }
    atomic_write_text(args.out / "cost_and_clock_diagnostics.json", json.dumps(report, indent=2))
    print(json.dumps({"rows": len(report["cost_grid"]), "h_b": report["h_b_asia_drift_train_only"]}))
    return report


if __name__ == "__main__":
    main()
