"""Phase C2: Quant-only European-open price-discovery study on verified MGC bars.

* Same dates, same raw contract, same costs, same next-executable-minute fill rule
  for B0 (no trade), B1 (v2 BASELINE), B2 (pre-registered filtered breakout) and
  R1 (pre-registered failed_breakout_fade).
* Only the chronological Train and Validation splits are scored. Test dates are
  listed for the handoff but no price, return or descriptive statistic is ever
  computed on them here (Test stays sealed for the registry owner).
* 07:00 / 09:00 London clocks are placebo comparisons for the 08:00 hypothesis.

No NH calls, no orders, no LLM. Single-threaded pure Python.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
import statistics
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from week05.european_open.core import (BASELINE, LONDON, MULTIPLIER, TICK, Costs, Session,
                                       read_bars, read_sessions, run_proposal, validate_window)
from week05.european_open.research_agent import preregistered
from week05.european_open.run_research import screened_sessions, split
from week05.european_open.market_data.qualify import atomic_write_text, sha256_file

UTC = timezone.utc

COST_SCENARIOS = {
    "zero": Costs(0.0, 0.0, 0.0),
    "base": Costs(1.0, 2.0, 1.0),     # $2 fees + 2-tick spread + 1 tick slip/side = $6 RT
    "x2": Costs(2.0, 4.0, 2.0),       # $12 RT
    "x4": Costs(4.0, 8.0, 4.0),       # $24 RT
}


def arms():
    """Frozen BEFORE any real-data return was computed (taken from the v2 seed)."""
    fixed = preregistered()
    return {
        "B0_no_trade": None,
        "B1_baseline_breakout": BASELINE,
        "B2_prereg_filtered_breakout": fixed[0],
        "R1_prereg_failed_breakout_fade": fixed[2],
    }


@dataclass(frozen=True)
class ClockSession(Session):
    """Same session, different London clock (07:00 / 09:00 placebo)."""
    hour: int = 8

    @property
    def open_time(self):
        return datetime.combine(self.london_date, datetime.min.time(), LONDON).replace(hour=self.hour).astimezone(UTC)


def at_hour(session, hour):
    return ClockSession(**asdict(session), hour=hour)


# ---------------------------------------------------------------- metrics

def metrics(result, sessions):
    days = [s.london_date.isoformat() for s in sessions]
    daily = result["daily_net_usd"] if result else {}
    vals = [daily.get(d, 0.0) for d in days if not result or d in daily]
    trades = result["trades"] if result else []
    eq = peak = mdd = 0.0
    for v in vals:
        eq += v
        peak = max(peak, eq)
        mdd = max(mdd, peak - eq)
    n = len(trades)
    return {
        "sessions": len(vals), "trades": n, "no_trade_sessions": len(vals) - len({t["london_date"] for t in trades}),
        "net_usd": round(sum(vals), 2),
        "mean_per_session_usd_incl_zero": round(statistics.mean(vals), 4) if vals else None,
        "mean_per_trade_usd": round(sum(t["net_usd"] for t in trades) / n, 4) if n else None,
        "gross_usd": round(sum(t["gross_usd"] for t in trades), 2),
        "cost_usd": round(sum(t["cost_usd"] for t in trades), 2),
        "win_rate": round(sum(t["net_usd"] > 0 for t in trades) / n, 4) if n else None,
        "mdd_usd": round(mdd, 2),
        "stop_first_ambiguous": sum(t["exit_reason"] == "STOP_FIRST_AMBIGUOUS" for t in trades),
        "excluded": len(result["excluded"]) if result else 0,
    }


def bootstrap_mean_ci(values, seed=7, reps=2000):
    if len(values) < 5:
        return None
    rng = random.Random(seed)
    means = sorted(statistics.mean(rng.choices(values, k=len(values))) for _ in range(reps))
    return [round(means[int(reps * .025)], 4), round(means[int(reps * .975)], 4)]


def reconcile(result):
    """Trade ledger must re-add to daily P&L exactly."""
    by_day = {}
    for t in result["trades"]:
        by_day[t["london_date"]] = by_day.get(t["london_date"], 0.0) + t["net_usd"]
    for d, v in result["daily_net_usd"].items():
        if abs(by_day.get(d, 0.0) - v) > 1e-6:
            raise AssertionError("LEDGER_DAILY_MISMATCH:" + d)
    return True


# ---------------------------------------------------------------- price discovery

def window_rows(idx, session, hour):
    s = at_hour(session, hour)
    start = s.open_time - timedelta(minutes=30)
    rows = [idx[(s.symbol, start + timedelta(minutes=i))] for i in range(91)]
    validate_window(s, rows)  # completeness, label, availability lag
    return rows


def discovery_features(rows):
    pre, post = rows[:30], rows[30:]
    open_px = pre[-1].close
    f = {
        "pre30_mean_range_ticks": statistics.mean(b.high - b.low for b in pre) / TICK,
        "post30_mean_range_ticks": statistics.mean(b.high - b.low for b in post[:30]) / TICK,
        "pre30_mean_volume": statistics.mean(b.volume for b in pre),
        "post5_mean_volume": statistics.mean(b.volume for b in post[:5]),
        "post30_mean_volume": statistics.mean(b.volume for b in post[:30]),
        "opening5_range_ticks": (max(b.high for b in post[:5]) - min(b.low for b in post[:5])) / TICK,
    }
    for k in (5, 15, 30):
        f[f"post{k}_abs_move_ticks"] = abs(post[k - 1].close - open_px) / TICK
        f[f"pre{k}_abs_move_ticks"] = abs(open_px - pre[30 - k].open) / TICK
    # Continuation after the first 5 minutes: sign(first 5m move) * next k minutes.
    first = post[4].close - open_px
    sgn = (first > 0) - (first < 0)
    for k in (5, 15, 25):
        f[f"cont_after5_next{k}_ticks"] = sgn * (post[4 + k].close - post[4].close) / TICK
    f["volume_ratio_post5_pre30"] = f["post5_mean_volume"] / f["pre30_mean_volume"] if f["pre30_mean_volume"] else None
    f["range_ratio_post30_pre30"] = f["post30_mean_range_ticks"] / f["pre30_mean_range_ticks"] if f["pre30_mean_range_ticks"] else None
    return f


def summarize_features(rows_by_hour, hours=(7, 8, 9)):
    keys = sorted({k for h in hours for r in rows_by_hour[h] for k in r})
    out = []
    for h in hours:
        for k in keys:
            vals = [r[k] for r in rows_by_hour[h] if r.get(k) is not None]
            if not vals:
                continue
            out.append({"clock_london": f"{h:02d}:00", "metric": k, "n": len(vals),
                        "mean": round(statistics.mean(vals), 4), "median": round(statistics.median(vals), 4),
                        "ci95_mean": bootstrap_mean_ci(vals)})
    return out


def paired_placebo(feats, metric, a=8, b=7):
    diffs = [fa[metric] - fb[metric] for fa, fb in zip(feats[a], feats[b])
             if fa.get(metric) is not None and fb.get(metric) is not None]
    return {"metric": metric, "comparison": f"{a:02d}:00 minus {b:02d}:00", "n_pairs": len(diffs),
            "mean_diff": round(statistics.mean(diffs), 4) if diffs else None,
            "ci95_mean_diff": bootstrap_mean_ci(diffs)}


# ---------------------------------------------------------------- study

def run_study(bars, sessions, cost_scenarios=COST_SCENARIOS):
    idx, eligible, rejected = screened_sessions(bars, sessions)
    if len(eligible) < 5:
        return {"status": "BLOCKED_INSUFFICIENT_ELIGIBLE_SESSIONS", "eligible": len(eligible)}
    sets = split(eligible)
    test_dates = [s.london_date.isoformat() for s in sets["test"]]
    report = {
        "status": "QUANT_ONLY_TRAIN_VALIDATION_TEST_SEALED",
        "eligible_sessions": len(eligible),
        "split_counts": {k: len(v) for k, v in sets.items()},
        "split_dates": {k: [v[0].london_date.isoformat(), v[-1].london_date.isoformat()] for k, v in sets.items()},
        "test_dates_sealed_no_metrics": test_dates,
        "gates": {
            "llm_exploration_train_ge_30": len(sets["train"]) >= 30,
            "final_promotion_60_30_30": len(sets["train"]) >= 60 and len(sets["validation"]) >= 30 and len(sets["test"]) >= 30,
        },
        "fill_rule": "signal on completed bar; decision at market_available_at (bar end + 2s); entry at the first bar "
                     "STARTING at/after decision (never the signal close or an already-open bar); stop before target "
                     "when both touched in one bar; time exit at next bar open; 1 contract; max 1 trade/day",
        "cost_scenarios_round_trip_usd": {k: round(c.round_trip_usd(), 2) for k, c in cost_scenarios.items()},
        "cost_note": "Assumed costs (not NH-confirmed commissions); spread has no historical quote source.",
        "arms": {}, "macro_stratified": {}, "orders_sent": 0, "llm_calls": 0, "oos_consumed": False,
    }
    arm_defs = arms()
    report["arm_definitions"] = {k: (asdict(p) | {"id": p.id()}) if p else "no trade" for k, p in arm_defs.items()}
    ledgers = {}
    for name, prop in arm_defs.items():
        report["arms"][name] = {}
        for part in ("train", "validation"):
            report["arms"][name][part] = {}
            for cname, cost in cost_scenarios.items():
                res = run_proposal(sets[part], idx, prop, cost) if prop else None
                if res:
                    reconcile(res)
                    ledgers[(name, part, cname)] = res
                report["arms"][name][part][cname] = metrics(res, sets[part])
    # paired B2/R1 vs B1 at base cost
    for name in ("B2_prereg_filtered_breakout", "R1_prereg_failed_breakout_fade"):
        for part in ("train", "validation"):
            a = ledgers[(name, part, "base")]["daily_net_usd"]
            b = ledgers[("B1_baseline_breakout", part, "base")]["daily_net_usd"]
            diffs = [a[d] - b[d] for d in a if d in b]
            report["arms"][name][part]["paired_vs_B1_base"] = {
                "n": len(diffs), "sum": round(sum(diffs), 2), "ci95_mean": bootstrap_mean_ci(diffs)}
    # macro stratification: include macro days, then split by flag (Train+Val only)
    tv = sets["train"] + sets["validation"]
    for name, prop in arm_defs.items():
        if prop is None:
            continue
        res = run_proposal(tv, idx, replace(prop, macro_policy="include"), cost_scenarios["base"])
        out = {}
        for flag in (True, False):
            subset = [s for s in tv if s.macro_event == flag]
            days = {s.london_date.isoformat() for s in subset}
            sub = {"trades": [t for t in res["trades"] if t["london_date"] in days],
                   "daily_net_usd": {d: v for d, v in res["daily_net_usd"].items() if d in days},
                   "excluded": {d: v for d, v in res["excluded"].items() if d in days}}
            out["macro_event_days" if flag else "non_macro_days"] = metrics(sub, subset)
        report["macro_stratified"][name] = out
    # price discovery + placebo clocks (Train+Val only, all three windows complete)
    feats = {7: [], 8: [], 9: []}
    comparable = 0
    for s in tv:
        try:
            rows = {h: window_rows(idx, s, h) for h in (7, 8, 9)}
        except (KeyError, ValueError):
            continue
        comparable += 1
        for h in (7, 8, 9):
            feats[h].append(discovery_features(rows[h]))
    report["placebo_comparable_sessions"] = comparable
    report["placebo_comparable"] = comparable >= 30
    report["price_discovery"] = summarize_features(feats) if comparable else []
    pairs = []
    if comparable:
        for metric in ("volume_ratio_post5_pre30", "range_ratio_post30_pre30", "post5_abs_move_ticks",
                       "post15_abs_move_ticks", "post30_abs_move_ticks", "cont_after5_next25_ticks",
                       "opening5_range_ticks"):
            for other in (7, 9):
                pairs.append(paired_placebo(feats, metric, 8, other))
    report["placebo_paired"] = pairs
    # B1 breakout at placebo clocks, base costs
    clock_bt = {}
    for h in (7, 8, 9):
        ss = []
        for s in tv:
            try:
                window_rows(idx, s, h)
                ss.append(at_hour(s, h))
            except (KeyError, ValueError):
                continue
        res = run_proposal(ss, idx, BASELINE, cost_scenarios["base"])
        reconcile(res)
        clock_bt[f"{h:02d}:00"] = metrics(res, ss)
    report["baseline_breakout_by_clock_base_cost"] = clock_bt
    ledger_rows = [t | {"arm": k[0], "split": k[1], "cost": k[2]} for k, v in ledgers.items() for t in v["trades"]]
    return report, feats, ledger_rows


PLACEBO_COLUMNS = ["clock_london", "metric", "n", "mean", "median", "ci95_mean"]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bars", type=Path, required=True)
    p.add_argument("--sessions", type=Path, required=True)
    p.add_argument("--out", type=Path, default=Path("week05/european_open/results/market_study"))
    p.add_argument("--ledger-out", type=Path, default=Path("week05/european_open/runtime/study_trade_ledger.csv"))
    args = p.parse_args(argv)
    bars = read_bars(args.bars)
    sessions = read_sessions(args.sessions)
    result = run_study(bars, sessions)
    if isinstance(result, dict):
        atomic_write_text(args.out / "european_open_baseline.json", json.dumps(result, indent=2))
        print(json.dumps(result))
        return result
    report, feats, ledger = result
    report["inputs"] = {"bars_sha256": sha256_file(args.bars), "sessions_sha256": sha256_file(args.sessions)}
    report["generated_at_utc"] = datetime.now(UTC).isoformat()
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=PLACEBO_COLUMNS, lineterminator="\n")
    w.writeheader()
    for r in report["price_discovery"]:
        w.writerow(r | {"ci95_mean": json.dumps(r["ci95_mean"])})
    for r in report["placebo_paired"]:
        w.writerow({"clock_london": r["comparison"], "metric": "PAIRED:" + r["metric"], "n": r["n_pairs"],
                    "mean": r["mean_diff"], "median": "", "ci95_mean": json.dumps(r["ci95_mean_diff"])})
    atomic_write_text(args.out / "placebo_time_windows.csv", buf.getvalue())
    if ledger:  # trade-level prices derive from licensed data -> runtime (git-ignored)
        lb = io.StringIO()
        lw = csv.DictWriter(lb, fieldnames=list(ledger[0]), lineterminator="\n")
        lw.writeheader()
        lw.writerows(ledger)
        report["trade_ledger_sha256"] = atomic_write_text(args.ledger_out, lb.getvalue())
    atomic_write_text(args.out / "european_open_baseline.json", json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps({"status": report["status"], "split": report["split_counts"],
                      "placebo_comparable_sessions": report["placebo_comparable_sessions"]}))
    return report


if __name__ == "__main__":
    main()
