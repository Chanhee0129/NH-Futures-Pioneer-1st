"""Read saved run artifacts only; no engine mutation, network or credentials.

Reason counts include stream/control messages; first-gate counts only cover
candidate evaluation events. A gate not reached is NOT a passed gate.
Quote refreshes are not independent Z observations or completed minute bars.
"""
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
import json
import math
from pathlib import Path

KST = timezone(timedelta(hours=9))
_GATES = {
    "preparation": {"insufficient_baseline_samples", "insufficient_beta_samples", "invalid_daily_calibration",
                    "nonpositive_beta", "weak_market_relationship", "zero_return_variance", "zero_spread_variance",
                    "zero_executable_spread_variance"},
    "entry_window": {"outside_entry_window", "outside_trading_session"},
    "entry_signal": {"below_entry_threshold", "beyond_stop_band", "excursion_already_reported"},
    "position_state": {"position_or_orders_active", "cooldown"},
    "contract": {"unverified_instrument_metadata", "unverified_contract_expiry", "expiry_day_or_expired_contract"},
    "quotes": {"missing_quote", "stale_quote", "quote_time_skew", "future_quote", "crossed_or_locked_quote", "invalid_tick_price"},
    "sizing": {"no_feasible_integer_hedge"},
    "trade_check": {"insufficient_quote_depth", "cost_exceeds_opportunity", "executable_signal_not_valid",
                    "gross_notional_limit"},
}


def first_gate(status, reason):
    if status not in {"blocked", "warming_up", "observing"}:
        return None
    return next((gate for gate, reasons in _GATES.items() if reason in reasons), None)


def _json(path):
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path.name}")
    return value


def _rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8-sig") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError()
            except ValueError:
                raise ValueError(f"Invalid JSON object: {path.name}:{line_number}") from None
            yield row


def _stamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(KST) if stamp.tzinfo is not None else None
    except ValueError:
        return None


def diagnose_candidates(directory):
    directory = Path(directory)
    if not directory.is_dir() or not (directory / "events.jsonl").is_file():
        raise ValueError("Existing run folder with events.jsonl is required")
    summary = _json(directory / "summary.json")
    config = _json(directory / "runtime_config.json") or _json(directory / "settings_used.json")
    statuses, reasons, gate_counts, rejection_counts = Counter(), Counter(), Counter(), Counter()
    stamps, z_values, trace = [], [], []
    seed_count, calibration = 0, {}
    for row in _rows(directory / "events.jsonl"):
        status, reason = row.get("status", "unknown"), row.get("reason")
        statuses[status] += 1
        if reason:
            reasons[reason] += 1
        stamp = _stamp(row.get("observed_at") or row.get("received_at") or row.get("at"))
        if stamp:
            stamps.append(stamp)
        if status == "history_seeded":
            seed_count += row.get("bars", 0)
            calibration = row.get("calibration", {})
        metrics = row.get("metrics", {})
        z = metrics.get("z_score") if isinstance(metrics, dict) else None
        is_z = type(z) in (float, int) and math.isfinite(z) and status != "quote_refreshed"
        if is_z:
            z_values.append(abs(z))
        gate = first_gate(status, reason)
        if not is_z and gate != "preparation":
            gate = None  # A failed quote refresh is not a new candidate evaluation.
        if gate:
            gate_counts[gate] += 1
            rejection_counts[reason] += 1
        if gate or is_z or status == "candidate":
            trace.append({"observed_at": stamp.isoformat() if stamp else None,
                          "status": status, "reason": reason, "first_failed_gate": gate,
                          "z_score": z if is_z else None})
    frames, channels, ws_rows = 0, defaultdict(Counter), 0
    for row in _rows(directory / "ws_messages.jsonl"):
        ws_rows += 1
        stamp = _stamp(row.get("received_at"))
        if stamp:
            stamps.append(stamp)
        message = row.get("message", {})
        if not isinstance(message, dict):
            continue
        header = message.get("header", {})
        if not isinstance(header, dict):
            continue
        code, symbol = header.get("action_code"), header.get("action_sym")
        if code in {"KA", "KB"} and isinstance(symbol, str):
            channels[symbol][code] += 1
            frames += 1
    aligned, legs, kinds = set(), defaultdict(set), set(summary.get("data_kinds", []))
    observation_rows = 0
    for row in _rows(directory / "observations.jsonl"):
        observation_rows += 1
        if row.get("data_kind"):
            kinds.add(row["data_kind"])
        stamp = _stamp(row.get("observed_at"))
        if stamp:
            stamps.append(stamp)
        pair = []
        for name in ("naver", "index"):
            leg = row.get(name, {})
            end = _stamp(leg.get("bar_end"))
            if (stamp and end and end <= stamp and leg.get("volume", 0) > 0
                    and leg.get("close", 0) > 0 and leg.get("symbol")):
                legs[leg["symbol"]].add(end)
                pair.append((leg["symbol"], end))
        if len(pair) == 2 and pair[0][1] == pair[1][1]:
            aligned.add(tuple(pair))
    candidate_count = (sum(1 for _ in _rows(directory / "candidates.jsonl"))
                       if (directory / "candidates.jsonl").exists() else None)
    start, end = (min(stamps), max(stamps)) if stamps else (None, None)
    seconds = None
    if start and end:
        seconds = 0.0
        day = start.date()
        while day <= end.date():
            a = max(start, datetime.combine(day, time.fromisoformat(config.get("entry_start", "09:00")), KST))
            b = min(end, datetime.combine(day, time.fromisoformat(config.get("entry_cutoff", "15:00")), KST))
            seconds += max(0.0, (b - a).total_seconds())
            day += timedelta(days=1)
    beta = config.get("beta_calibration") or {}
    fit = beta.get("fit", {})
    entry, stop = config.get("entry_z"), config.get("stop_z")
    hits = (sum(entry <= z < stop for z in z_values)
            if type(entry) in (float, int) and type(stop) in (float, int) else None)
    types = []
    if (not z_values or reasons.get("partial_missing_or_empty_bar") or reasons.get("missing_trade_ticks")
            or gate_counts.get("preparation")):
        types.append("A")
    if gate_counts.get("entry_window") or reasons.get("beyond_stop_band"):
        types.append("B")
    # Risk/cost classification requires a logged in-band signal on that event.
    if entry is not None and stop is not None and any(
            row["first_failed_gate"] in {"contract", "quotes", "sizing", "trade_check"}
            and row["z_score"] is not None and entry <= abs(row["z_score"]) < stop for row in trace):
        types.append("C")
    if (candidate_count == 0 and z_values and hits == 0 and not types
            and reasons.get("below_entry_threshold") == len(z_values)):
        types.append("D")
    freshness = {"status": "UNKNOWN"}
    if beta and start:
        from .session_calendar import require_latest_close
        try:
            freshness = {"status": "VALID", **require_latest_close(
                datetime.fromisoformat(beta["returns"][-1]["after"]).date(), start.date())}
        except (ValueError, KeyError, IndexError):
            freshness = {"status": "INVALID", "last_price_date": fit.get("last_price_date"),
                         "basis": "current_calendar_guard; not an original run gate"}
    return {
        "run": directory.name, "mode": summary.get("mode", "UNKNOWN"), "data_kinds": sorted(kinds),
        "artifact_availability": {name: (directory/name).is_file() for name in
            ("summary.json", "events.jsonl", "observations.jsonl", "ws_messages.jsonl", "candidates.jsonl",
             "warmup_report.json", "runtime_config.json", "settings_used.json", "daily_calibration_report.json")},
        "start": start.isoformat() if start else None, "end": end.isoformat() if end else None,
        "clock_basis": "first/last recorded artifact timestamps; not process lifetime",
        "pre_cutoff_observed_seconds": seconds, "ws_rows": ws_rows, "market_frames": frames,
        "channels": dict(channels), "observation_rows": observation_rows,
        "aligned_bars": len(aligned), "valid_leg_bars_lower_bound": {k: len(v) for k, v in legs.items()},
        "unpaired_valid_leg_bars": None, "leg_bar_basis": "distinct completed positive-volume snapshots; unpaired bars unlogged",
        "history_seeded": seed_count > 0, "seeded_bars": seed_count,
        "beta_source": beta.get("source") or calibration.get("source"),
        "beta": fit.get("beta", calibration.get("beta")),
        "r_squared": fit.get("r_squared", calibration.get("r_squared")),
        "calibration_freshness_now": freshness,
        "z_observations": len(z_values), "max_abs_z": max(z_values, default=None),
        "mean_abs_z": sum(z_values) / len(z_values) if z_values else None,
        "entry_band_hits": hits, "candidate_count": candidate_count,
        "status_counts": dict(statuses), "reason_counts": dict(reasons),
        "first_gate_counts": dict(gate_counts), "evaluation_trace": trace,
        "primary_blocker": rejection_counts.most_common(1)[0][0] if rejection_counts else "UNKNOWN",
        "evaluated_bars_without_entry_signal": reasons.get("below_entry_threshold", 0),
        "zero_candidate_types": types if candidate_count == 0 else [],
        "llm_calls": summary.get("llm_calls", summary.get("counts", {}).get("llm_decisions")),
        "orders_sent": summary.get("orders_sent"), "simulated_orders": summary.get("simulated_orders"),
        "diagnostic_orders_sent": 0, "diagnostic_network_calls": 0,
    }
