"""The day's recorded market data and SHADOW decisions, read from the run folders. Offline.

Bars come from two recorded sources and are labelled by source:
- `ws`   : minute bars the engine completed from the live DEMO websocket (observations.jsonl)
- `rest` : minute bars the engine loaded from the NH DEMO REST chart at each (re)start
           (warmup_history.jsonl) - they fill the minutes the websocket did not deliver.
Z is recomputed from those closes with the engine's own formula and helper functions and
is compared with the Z the live engine logged, so a chart can say how close the two are.
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import sys

WEEK04 = Path(__file__).resolve().parents[1]
ENGINE = WEEK04 / "Opportunity Engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from week04.reporting import ENGINE_RESULTS, SIGNAL_HEADER, signal_rows  # noqa: E402

SYMBOL_A, SYMBOL_B = "A116C000", "A056C000"


def run_dirs(day, results=ENGINE_RESULTS):
    """Run folders of `day` (YYYYMMDD) for the pair, oldest first."""
    found = [path for path in Path(results).glob(f"*{day}*") if path.is_dir() and (path / "events.jsonl").exists()]
    return sorted(found, key=lambda path: path.stat().st_mtime)


def _rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if not line.endswith(chr(10)):
                continue
            try:
                yield json.loads(line)
            except ValueError:
                continue


def minute_bars(day, dirs=None):
    """{bar_end iso: {"a", "b", "source", quotes...}} for the two December contracts."""
    prefix = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    bars = {}
    for folder in dirs if dirs is not None else run_dirs(day):
        for name, source in (("warmup_history.jsonl", "rest"), ("observations.jsonl", "ws")):
            for row in _rows(folder / name):
                a, b = row.get("naver") or {}, row.get("index") or {}
                key = a.get("bar_end")
                if (not key or key != b.get("bar_end") or not key.startswith(prefix)
                        or a.get("symbol") != SYMBOL_A or b.get("symbol") != SYMBOL_B):
                    continue
                if source == "ws" and row.get("data_kind") != "live_market":
                    continue
                known = bars.get(key)
                if known and (known["source"] == "ws" or source == "rest"):
                    continue  # a live bar is never replaced; the first REST copy is kept
                if a.get("close") is None or b.get("close") is None:
                    continue
                bars[key] = {"bar_end": key, "a": float(a["close"]), "b": float(b["close"]), "source": source,
                             "a_bid": a.get("bid"), "a_ask": a.get("ask"), "b_bid": b.get("bid"), "b_ask": b.get("ask"),
                             "run": folder.name}
    return dict(sorted(bars.items()))


def engine_settings(day, dirs=None):
    """Signal parameters of the last run that recorded its settings."""
    for folder in reversed(dirs if dirs is not None else run_dirs(day)):
        path = folder / "settings_used.json"
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        config = data.get("config", data)
        calibration = config.get("beta_calibration") or {}
        beta = calibration.get("beta", (calibration.get("fit") or {}).get("beta"))
        if beta is None:
            continue
        return {"beta": float(beta), "window": int(config.get("baseline_window", 60)),
                "coverage": config.get("baseline_min_coverage"), "entry_z": config.get("entry_z"),
                "target_z": config.get("exit_z", config.get("target_z")), "stop_z": config.get("stop_z"),
                "bar_seconds": int(config.get("bar_seconds", 60)), "config": config, "run": folder.name}
    return None


def z_series(bars, settings):
    """Engine formula on recorded closes: the bar against the bars of the previous `window` minutes."""
    from opportunity.statistics import describe, spread_value
    beta, window = settings["beta"], settings["window"]
    need = max(2, math.ceil((settings.get("coverage") or 1.0) * window - 1e-9))
    step = timedelta(seconds=settings["bar_seconds"])
    stamps = [(datetime.fromisoformat(key), key) for key in bars]
    out = {}
    for at, key in stamps:
        base = [bars[k] for t, k in stamps if at - window * step <= t < at]
        if len(base) < need:
            continue
        ref_a, ref_b = base[0]["a"], base[0]["b"]
        values = [spread_value(row["a"], row["b"], beta, ref_a, ref_b) for row in base]
        mean, std = describe(values)
        if not std or not math.isfinite(std):
            continue
        spread = spread_value(bars[key]["a"], bars[key]["b"], beta, ref_a, ref_b)
        out[key] = {"z": (spread - mean) / std, "spread": spread, "mean": mean, "std": std, "samples": len(base)}
    return out


def live_decisions(day, dirs=None, strategy=None):
    """One engine decision per bar as the live SHADOW runs logged it (first sighting wins)."""
    seen = {}
    for folder in dirs if dirs is not None else run_dirs(day):
        if not folder.name.startswith("shadow_"):
            continue
        rows, _, _ = signal_rows(folder, strategy or {})
        for row in rows:
            if not isinstance(row, dict):
                row = dict(zip(SIGNAL_HEADER, row))
            seen.setdefault(row.get("event_timestamp"), row)
    return dict(sorted((key, value) for key, value in seen.items() if key))


def signal_log(day, cost_bp):
    """Rows for shadow_signal_log.csv: every recorded bar with Z, the live decision if the
    engine saw the bar, and the profit left after costs if the spread reverted to the target."""
    dirs = run_dirs(day)
    bars, settings = minute_bars(day, dirs), engine_settings(day, dirs)
    if not settings:
        return [], {}
    zs, live = z_series(bars, settings), live_decisions(day, dirs)
    target = float(settings.get("target_z") or 0.5)
    entry = float(settings.get("entry_z") or 2.0)
    rows, diffs = [], []
    for key, bar in bars.items():
        z, decision = zs.get(key), live.get(key)
        live_z = None if not decision or decision.get("z_score") in (None, "") else float(decision["z_score"])
        if z and live_z is not None:
            diffs.append(abs(z["z"] - live_z))
        use = live_z if live_z is not None else (z or {}).get("z")
        std = (z or {}).get("std")
        gross_bp = None if use is None or std is None else max(abs(use) - target, 0.0) * std * 1e4
        if decision:
            status, reason, gate = decision.get("status"), decision.get("reason"), decision.get("first_failed_gate")
        elif use is None:
            status, reason, gate = "not_evaluated", "baseline_not_ready", ""
        else:
            status, reason, gate = "not_observed_live", "websocket_bar_missing_rest_bar_only", ""
        rows.append({
            "bar_end": key, "bar_source": bar["source"], "a_close": bar["a"], "b_close": bar["b"],
            "z_live_engine": live_z, "z_recomputed": None if not z else round(z["z"], 6),
            "baseline_std": std, "baseline_samples": (z or {}).get("samples"),
            "in_entry_band": None if use is None else abs(use) >= entry,
            "live_status": status, "live_reason": reason, "first_failed_gate": gate,
            "executable_z": (decision or {}).get("executable_z"),
            "gross_if_target_bp": None if gross_bp is None else round(gross_bp, 2),
            "round_trip_cost_bp": cost_bp,
            "net_if_target_bp": None if gross_bp is None or cost_bp is None else round(gross_bp - cost_bp, 2),
            "engine_round_trip_cost_krw": (decision or {}).get("round_trip_cost_krw"),
            "engine_net_if_target_krw": (decision or {}).get("net_profit_if_target_krw"),
            "candidate_id": (decision or {}).get("candidate_id"), "virtual_order": bool((decision or {}).get("candidate_id")),
            "run": (decision or {}).get("run") or bar["run"]})
    meta = {"bars": len(rows), "ws_bars": sum(1 for r in rows if r["bar_source"] == "ws"),
            "rest_only_bars": sum(1 for r in rows if r["bar_source"] == "rest"),
            "bars_with_live_decision": sum(1 for r in rows if r["z_live_engine"] is not None),
            "entry_band_bars": sum(1 for r in rows if r["in_entry_band"]),
            "entry_band_bars_live": sum(1 for r in rows if r["in_entry_band"] and r["z_live_engine"] is not None),
            "positive_net_if_target_bars": sum(1 for r in rows if (r["net_if_target_bp"] or 0) > 0),
            "candidates": sum(1 for r in rows if r["candidate_id"]),
            "z_min": min((r["z_live_engine"] if r["z_live_engine"] is not None else r["z_recomputed"]
                          for r in rows if r["z_recomputed"] is not None or r["z_live_engine"] is not None), default=None),
            "z_max": max((r["z_live_engine"] if r["z_live_engine"] is not None else r["z_recomputed"]
                          for r in rows if r["z_recomputed"] is not None or r["z_live_engine"] is not None), default=None),
            "recomputed_vs_live_max_abs_z_diff": max(diffs) if diffs else None,
            "recomputed_vs_live_compared_bars": len(diffs),
            "settings": {key: settings[key] for key in ("beta", "window", "coverage", "entry_z", "target_z", "stop_z")},
            "round_trip_cost_bp": cost_bp}
    return rows, meta


def write_signal_log(day, out, cost_bp):
    rows, meta = signal_log(day, cost_bp)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if rows:
        with out.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    return rows, meta
