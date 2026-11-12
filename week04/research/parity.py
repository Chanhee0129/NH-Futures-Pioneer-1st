"""Engine / backtest parity on recorded live bars. Offline: no network, no orders.

The recorded 1-minute bars of a live run (the engine's own ledger, observations.jsonl)
are replayed twice with the same configuration:
1. through the real OpportunityEngine class, bar by bar;
2. through the research signal code (factor DSL on the full minute grid).
Both must give the same Z-score and the same entry-band verdict for every bar.

    python -X utf8 -m week04.research.parity --config <config.prepared.json> --runs "shadow_quant_20261112*"
"""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

from . import expectancy as ex, factor_dsl as dsl
from .panel import SESSION_MINUTES, session_grid

WEEK04 = Path(__file__).resolve().parents[1]
ENGINE = WEEK04 / "Opportunity Engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from opportunity.engine import OpportunityEngine  # noqa: E402
from opportunity.models import EngineConfig, PairSnapshot  # noqa: E402

COVERAGE = ex.COVERAGE


def load_bars(run_dirs):
    """First sighting of every completed bar across the runs, in time order."""
    bars = {}
    for run_dir in run_dirs:
        path = Path(run_dir) / "observations.jsonl"
        if not path.exists():
            continue
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if not line.endswith(chr(10)):
                    continue
                try:
                    row = PairSnapshot.from_dict(json.loads(line))
                except (ValueError, KeyError, TypeError):
                    continue
                if row.naver.bar_end == row.index.bar_end and row.naver.bar_end not in bars:
                    bars[row.naver.bar_end] = row
    return [bars[key] for key in sorted(bars)]


def band(z, config):
    if z is None or not np.isfinite(z):
        return "no_signal"
    if abs(z) < config.entry_z:
        return "below_entry"
    return "entry_band" if abs(z) < config.stop_z else "beyond_stop"


def engine_replay(config, snapshots):
    """Feed the recorded bars to a fresh engine. Returns rows and the engine (for its model)."""
    engine, rows = OpportunityEngine(config), []
    for row in snapshots:
        event = engine.update(row)
        metrics = event.get("metrics") or {}
        rows.append({"bar_end": row.naver.bar_end, "status": event["status"], "reason": event["reason"],
                     "z": metrics.get("z_score"), "spread": metrics.get("spread"),
                     "baseline_samples": (metrics.get("baseline") or {}).get("samples")})
    return rows, engine


def research_signal(config, snapshots, beta, ref_a, ref_b):
    """Research Z on the minute grid with the engine's beta and reference prices."""
    out = {}
    for day in sorted({row.naver.bar_end.date() for row in snapshots}):
        todays = [row for row in snapshots if row.naver.bar_end.date() == day]
        # the engine labels a bar by its END; the research grid labels the same minute by its start
        index = pd.DatetimeIndex([row.naver.bar_end.replace(tzinfo=None) - pd.Timedelta(minutes=1) for row in todays])
        frame = pd.DataFrame({"a_close": [row.naver.close for row in todays],
                              "b_close": [row.index.close for row in todays]}, index=index)
        grid = session_grid(day.isoformat())
        frame = frame[frame.index.isin(grid)].reindex(grid).reset_index(names="ts")
        frame["date"], frame["tod"] = day.isoformat(), np.arange(SESSION_MINUTES) / SESSION_MINUTES
        frame["spread"] = frame["a_close"] / ref_a - 1 - beta * (frame["b_close"] / ref_b - 1)
        window = config.baseline_window
        formula = f"(spread - lag(rolling_mean(spread, {window}), 1)) / lag(rolling_std(spread, {window}), 1)"
        z = dsl.evaluate(dsl.parse(formula), frame, coverage=config.baseline_min_coverage or 1.0)
        for ts, value in zip(frame["ts"], z):
            out[ts + pd.Timedelta(minutes=1)] = None if pd.isna(value) else float(value)
    return out


def compare(config, snapshots):
    if config.baseline_min_coverage is None:
        raise ValueError("parity needs the time-window baseline (baseline_min_coverage) in the config")
    rows, engine = engine_replay(config, snapshots)
    if engine.model is None:
        return {"bars": len(rows), "status": "engine_never_ready", "compared": 0}
    research = research_signal(config, snapshots, engine.model["beta"], engine.model["reference_naver"],
                               engine.model["reference_index"])
    fitted = pd.Timestamp(engine.model["fitted_at"]).tz_localize(None)
    compared, worst, mismatches, both_silent = 0, 0.0, [], 0
    for row in rows:
        stamp = pd.Timestamp(row["bar_end"]).tz_localize(None)
        expected = research.get(stamp)
        if row["z"] is None:
            # the engine gave no Z: before its model exists, or the window is too thin
            if expected is None or stamp <= fitted or row["reason"] not in ("insufficient_baseline_coverage",):
                both_silent += 1
                continue
            mismatches.append({"bar_end": str(stamp), "engine": row["reason"], "research_z": expected})
            continue
        if expected is None:
            mismatches.append({"bar_end": str(stamp), "engine_z": row["z"], "research": "no_signal"})
            continue
        compared += 1
        worst = max(worst, abs(row["z"] - expected))
        if band(row["z"], config) != band(expected, config):
            mismatches.append({"bar_end": str(stamp), "engine_z": row["z"], "research_z": expected})
    return {"bars": len(rows), "status": "ok", "compared": compared, "bars_without_signal_in_both": both_silent,
            "max_abs_z_difference": worst, "verdict_mismatches": len(mismatches), "mismatch_examples": mismatches[:5],
            "engine_model": {key: engine.model[key] for key in ("beta", "reference_time", "reference_naver",
                                                                "reference_index", "beta_source")},
            "entry_band_bars": sum(1 for row in rows if band(row["z"], config) == "entry_band"),
            "baseline_window_minutes": config.baseline_window, "baseline_min_coverage": config.baseline_min_coverage,
            "z_definition": "bar vs mean/std of the preceding window minutes (current bar excluded)"}


def main(argv=None):
    parser = argparse.ArgumentParser(description="엔진·백테스트 판정 일치 검사(오프라인 재생)")
    parser.add_argument("--config", required=True)
    parser.add_argument("--runs", nargs="+", required=True)
    parser.add_argument("--coverage", type=float, default=COVERAGE)
    parser.add_argument("--out", default=str(WEEK04 / "results" / "cost_aware" / "engine_parity.json"))
    args = parser.parse_args(argv)
    config = EngineConfig.from_dict(json.loads(Path(args.config).read_text(encoding="utf-8")))
    config = replace(config, baseline_min_coverage=args.coverage)
    run_dirs = sorted({path for pattern in args.runs for path in (ENGINE / "results").glob(pattern) if path.is_dir()})
    report = compare(config, load_bars(run_dirs))
    report["runs"] = [path.name for path in run_dirs]
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({key: report.get(key) for key in ("bars", "compared", "max_abs_z_difference",
                                                       "verdict_mismatches", "entry_band_bars", "status")}))
    return 0 if report.get("verdict_mismatches") == 0 and report.get("status") == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
