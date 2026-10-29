"""Read-only, offline incident timeline. Never imports the trading runner or sends requests."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
API_DOMAINS = {
    "price": "market", "price-bid": "market", "chart-minute": "market",
    "chart-daily": "market", "order-history": "orders", "open-interest": "positions",
    "order": "mutation", "cancel": "mutation", "orderable-quantity": "capacity",
}
EVENTS = {
    "start", "strategy_configuration", "broker_authenticated", "previous_close_check",
    "cutoff_request_started", "cutoff_response_received", "signal_frozen",
    "broker_request", "broker_response", "reconciliation", "quotes_unavailable",
    "quotes_recorded", "entry_trigger", "exit_trigger", "order_acknowledged",
    "order_needs_reconciliation", "fill_progress", "entry_fill_verified",
    "early_exit", "demo_error", "attention_required", "flat_verified",
    "demo_finished", "reconciliation_retry", "cancel_acknowledged",
    "cancel_needs_reconciliation", "cancel_rejected", "price_validation_error",
}
ERROR_TYPES = {"BrokerError", "SchemaError", "RehearsalError", "ValueError", "TypeError",
               "OSError", "InvalidOperation", "KeyboardInterrupt", "JSONDecodeError"}


def stamp(value):
    if not isinstance(value, str):
        raise ValueError("Missing timestamp")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Timezone required")
    return result.astimezone(KST)


def enum(value, allowed):
    return value if isinstance(value, str) and value in allowed else None


def number(value):
    return value if type(value) is int and 0 <= value <= 1_000_000 else None


def facts(row, position=False):
    """Allowlist only; never export account/order IDs, raw responses or free-form messages."""
    if not isinstance(row, dict):
        return {}
    result = {"side": enum(row.get("side"), {"BUY", "SELL"}),
              "quantity": number(row.get("quantity"))}
    fields = ("closable",) if position else ("filled", "remaining", "cancelled")
    result.update({key: number(row.get(key)) for key in fields})
    return result


def response_category(row):
    status = row.get("http_status")
    if type(status) is not int:
        return "http_status_unknown"
    if status in {401, 403}:
        return "authentication_http_error"
    if status == 429:
        return "rate_limit_http_error"
    if not 200 <= status < 300:
        return "http_error"
    codes = row.get("codes")
    if not isinstance(codes, dict):
        return "business_status_unknown"
    if any(str(codes.get(k) or "").strip().strip("0") for k in ("errorCode", "msg_cd")):
        return "business_error"
    return "http_and_logged_codes_ok_payload_unverified"


def project(row, source, line):
    event = row.get("event")
    api = enum(row.get("api"), set(API_DOMAINS))
    result = {"at": stamp(row["recorded_at"]).isoformat(), "source": source, "line": line,
              "event": enum(event, EVENTS) or "other_event", "api": api,
              "domain": API_DOMAINS.get(api, "session")}
    if event in {"broker_request", "broker_response"}:
        result["category"] = "request_attempt" if event == "broker_request" else response_category(row)
    if event == "broker_response":
        result["http_status"] = number(row.get("http_status"))
    if event in {"demo_error", "quotes_unavailable", "attention_required", "reconciliation_retry"}:
        # Original free-form reason may contain identifiers/secrets. Keep it only in the source.
        result["error_type"] = enum(row.get("error_type"), ERROR_TYPES)
        result["source_reason_present"] = isinstance(row.get("reason"), str)
    result["stage"] = enum(row.get("stage"), {"entry", "exit"})
    if event in {"order_acknowledged", "fill_progress"}:
        result["facts"] = facts(row)
    if event == "entry_fill_verified":
        result["facts"] = facts(row.get("order"))
    if event == "reconciliation":
        result["orders"] = [facts(x) for x in row.get("orders", []) if isinstance(x, dict)]
        result["positions"] = [facts(x, position=True) for x in row.get("positions", []) if isinstance(x, dict)]
    if event in {"flat_verified", "demo_finished"}:
        result["flat_verified"] = True if event == "flat_verified" else (
            row.get("flat_verified") if type(row.get("flat_verified")) is bool else None)
    if event in {"entry_trigger", "exit_trigger"}:
        try:
            result["scheduled_at"] = stamp(row.get("scheduled_at")).isoformat()
        except ValueError:
            result["scheduled_at"] = None
    if event in {"start", "strategy_configuration"}:
        schedule = row.get("schedule")
        if isinstance(schedule, dict):
            result["schedule"] = {}
            for key in ("cutoff", "entry", "exit"):
                try:
                    result["schedule"][key] = stamp(schedule.get(key)).isoformat()
                except ValueError:
                    result["schedule"][key] = None
    return result


def investigate(root: Path, day: str):
    target = datetime.strptime(day, "%Y%m%d").date()
    lower = datetime.combine(target, time(14, 55), KST)
    upper = datetime.combine(target, time(15, 35), KST)
    timeline, sources, issues = [], [], []
    dates = Counter()
    target_count = 0
    for path in sorted(root.rglob("events.jsonl")):
        relative = path.relative_to(root).as_posix()
        data = path.read_bytes()
        sources.append({"file": relative, "sha256": hashlib.sha256(data).hexdigest()})
        for line, raw in enumerate(data.splitlines(), 1):
            try:
                row = json.loads(raw)
                if not isinstance(row, dict):
                    raise ValueError("Event must be an object")
                when = stamp(row.get("recorded_at"))
                dates[when.strftime("%Y%m%d")] += 1
                if when.date() == target:
                    target_count += 1
                if lower <= when <= upper:
                    timeline.append(project(row, relative, line))
            except (ValueError, TypeError, AttributeError, UnicodeError):
                issues.append({"file": relative, "line": line, "error": "invalid_event_or_timestamp"})
    timeline.sort(key=lambda r: (r["at"], r["source"], r["line"]))
    status = "EVIDENCE_PRESENT_CAUSE_REQUIRES_REVIEW" if target_count else "NO_TARGET_DATE_LOGS"
    if issues:
        status = "INCOMPLETE_OR_INVALID_EVIDENCE"
    # Distinct observation domains; no inference from market loss to position quantity/flatness.
    last = {"market_observation": None, "api_response": None,
            "order_observation": None, "position_observation": None}
    for row in timeline:
        reference = {k: row[k] for k in ("at", "source", "line")}
        if row["event"] in {"signal_frozen", "quotes_recorded"}:
            last["market_observation"] = reference
        if row["event"] == "broker_response":
            last["api_response"] = {**reference, "category": row["category"]}
        if row["event"] in {"reconciliation", "entry_fill_verified", "fill_progress"}:
            last["order_observation"] = reference
        if row["event"] == "reconciliation":
            last["position_observation"] = reference
    return {"date": day, "window_kst": [lower.isoformat(), upper.isoformat()],
            "status": status, "cause": "UNCONFIRMED", "sources": sources,
            "events_by_date": dict(dates), "target_date_event_count": target_count,
            "issues": issues, "timeline": timeline, "last_observations_in_window": last,
            "limitations": ["No network or trading actions; stored log observations only.",
                            "HTTP success does not prove payload validity, market freshness or market open.",
                            "Observation order is not proof of causation; multiple sessions remain separate by source.",
                            "No target-date events means unknown, not evidence that no trade occurred.",
                            "No websocket/calendar/market-halt feed exists in the inspected runner."]}


def render(result):
    lines = ["# Offline incident timeline", "", f"Date (KST): {result['date']}",
             f"Status: {result['status']}", "Direct trigger: UNCONFIRMED", "",
             "| Time (KST) | Event | API / domain | Category | Source line |",
             "| --- | --- | --- | --- | --- |"]
    for row in result["timeline"]:
        # Only fixed enum fields, validated timestamps and numeric lines enter the table.
        lines.append(f"| {row['at']} | {row['event']} | {row['api'] or row['domain']} | "
                     f"{row.get('category', '')} | {row['line']} |")
    if not result["timeline"]:
        lines.append("| 14:55–15:35 | No usable target-window events | unknown | unknown | — |")
    lines += ["", "JSON includes source hashes, separate observation domains and parsing issues.", ""]
    lines += ["- " + note for note in result["limitations"]]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-root", type=Path, default=Path(__file__).resolve().parents[1] / "results")
    parser.add_argument("--date", default="20261028")
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    if not args.results_root.is_dir():
        parser.error("Results root must exist")
    if not re.fullmatch(r"[0-9]{8}", args.date):
        parser.error("Date must be YYYYMMDD")
    result = investigate(args.results_root, args.date)
    args.output_dir.mkdir(parents=True, exist_ok=False)
    (args.output_dir / "timeline.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.output_dir / "timeline.md").write_text(render(result), encoding="utf-8")
    print(result["status"], "target events:", result["target_date_event_count"], "parse issues:", len(result["issues"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
