"""날짜별 증빙 패키지 생성(읽기 전용 집계).

python -X utf8 -m week06.explorer.report --date 2026-11-26
→ week06/results/explorer/YYYYMMDD/ session_summary.json, decision_trace.jsonl, risk_execution_audit.csv,
  trade_summary.csv, session_reconciliation.json, screenshot_manifest.json, validation_report.json
→ week06/results/explorer/event_mapping.json

엔진이 실행 중이면 state.json·캐시를 열지 않는다(collector 규칙 그대로).
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import json
from pathlib import Path
import shutil

from .capture import verify_manifest
from .collector import EngineProbe, ResultsCollector
from .event_schema import CAPTURE_MAPPING, EVIDENCE, STAGES, STATUS_INFO, UTC, sanitize
from .metrics import SESSION_WINDOWS
from .replay import build_day, view

WEEK06 = Path(__file__).resolve().parents[1]
OUT = WEEK06 / "results" / "explorer"


def write_mapping(out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    data = {"capture_mapping": CAPTURE_MAPPING,
            "engine_status_to_stage": {k: {"stage": v[0], "category": v[1], "severity": v[2]} for k, v in STATUS_INFO.items()},
            "stages": STAGES, "evidence_status": EVIDENCE,
            "capture_classes": {"LIVE_DEMO_CAPTURE": "LIVE_DEMO 세션 중 이벤트 후 180초 이내 실시간 촬영",
                                "HISTORICAL_REPLAY_CAPTURE": "원본 로그·원장 사후 재생 촬영",
                                "REPORT_DERIVED_CAPTURE": "보고서 값으로 보완한 이벤트 촬영",
                                "TEST_FIXTURE_CAPTURE": "테스트 데이터(별도 폴더)"},
            "note": "statuses의 '이름:사유'는 event_payload.reason 조건, '@'는 Worker가 만드는 주기·종료 캡처"}
    (out / "event_mapping.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return out / "event_mapping.json"


def build(date: str, root: Path, out_root=OUT, probe=True):
    engine = EngineProbe(enabled=probe)
    engine.refresh(force=True)
    collector = ResultsCollector(root, source_mode="LIVE_DEMO", engine_running=lambda: engine.running)
    collector.poll()
    day = view(build_day(collector, date))
    out = out_root / date.replace("-", "")
    out.mkdir(parents=True, exist_ok=True)
    k = day["kpis"]
    trades = day["trades"]
    closed = [t for t in trades if t["status"] == "CLOSED"]
    stops = [t for t in closed if t["reason"] == "STOP_LOSS" and t.get("planned_loss_usd") is not None]
    summary = {
        "date": date, "generated_at": datetime.now(UTC).isoformat(), "symbol": "MGCZ26",
        "source_root": collector.rel(root) if root.exists() else str(root),
        "engine_running_when_generated": engine.running, "inventory": day["inventory"],
        "sessions": day["sessions"],
        "signals": {"signal_events": k["signal_count"], "entry_requests": k["entry_requests"],
                    "entry_acks": k["entry_acks"], "entry_fills": k["entry_fills"], "exit_requests": k["exit_requests"],
                    "exit_fills": k["exit_fills"], "blocked_total": k["blocked_total"], "blocked_by_reason": k["blocked"],
                    "order_unknown": k["order_unknown"], "risk_triggers": k["risk_triggers"],
                    "book_unavailable": k["book_unavailable"], "monitor_recovered": k["monitor_recovered"]},
        "order_success": {"entry_ack_rate": (k["entry_acks"] / k["entry_requests"]) if k["entry_requests"] else None,
                          "entry_fill_rate": (k["entry_fills"] / k["entry_requests"]) if k["entry_requests"] else None,
                          "exit_fill_rate": (k["exit_fills"] / k["exit_requests"]) if k["exit_requests"] else None},
        "performance": {key: k[key] for key in (
            "trade_count", "wins", "losses", "win_rate_pct", "gross_profit_usd", "gross_loss_usd", "gross_pnl_usd",
            "avg_pnl_usd", "avg_win_usd", "avg_loss_usd", "max_drawdown_usd", "stop_loss_count", "take_profit_count",
            "time_exit_count", "avg_holding_seconds", "fee", "estimated_net_pnl_usd", "actual_fee_recorded",
            "exit_reasons")},
        "planned_vs_actual_stop": [{"trade_no": t.get("trade_no"), "planned_loss_usd": t["planned_loss_usd"],
                                    "actual_gross_usd": float(t["gross_pnl_usd"]), **t["slippage"],
                                    "evidence": {x: t["evidence"].get(x) for x in ("stop_price", "trigger_price", "exit_price")}}
                                   for t in stops],
        "open_or_unresolved_trades": [t["trade_id"] for t in trades if t["status"] != "CLOSED"],
        "session_windows": SESSION_WINDOWS,
        "notes": ["손익은 체결 원장 gross_pnl_usd(수수료 전). 비용은 엔진 ROUND_TRIP_FEE_USD $4 추정치이며 실제 부과 수수료가 아니다.",
                  "백테스트($6 왕복 비용)·별도 검증 5일·전체 217일 결과와 합산하지 않는다."],
    }
    (out / "session_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    with (out / "decision_trace.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        for e in day["events"]:
            if e["noisy"]:
                continue
            row = {k2: e.get(k2) for k2 in ("seq", "event_id", "session_id", "decision_id", "trade_id", "event_type",
                                            "event_time_utc", "event_time_kst", "stage", "category", "evidence_status",
                                            "source_mode", "link_basis", "verdict_basis")}
            row["sources"] = e.get("sources")
            row["payload"] = sanitize(e["event_payload"])
            stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    audit_cols = ["trade_no", "trade_id", "side", "decision_at", "entry_request_at", "entry_ack_at", "entry_filled_at",
                  "entry_price", "stop_price", "target_price", "planned_loss_usd", "trigger_at", "trigger_price",
                  "exit_request_at", "exit_request_reason", "exit_ack_at", "exit_filled_at", "exit_price", "reason",
                  "gross_pnl_usd", "level_to_trigger_ticks", "trigger_to_fill_ticks", "signal_to_request_s",
                  "request_to_fill_s", "trigger_to_exit_request_s", "exit_request_to_fill_s", "holding_s",
                  "evidence_stop", "evidence_trigger", "link_basis", "status"]
    with (out / "risk_execution_audit.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=audit_cols)
        writer.writeheader()
        for t in trades:
            writer.writerow(_audit_row(t, audit_cols))
    with (out / "trade_summary.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        cols = ["trade_no", "side", "entry_filled_at_kst", "entry_price", "exit_filled_at_kst", "exit_price", "reason",
                "gross_pnl_usd", "cum_gross_usd", "holding_s"]
        writer = csv.DictWriter(stream, fieldnames=cols)
        writer.writeheader()
        cum = 0.0
        for t in closed:
            cum += float(t["gross_pnl_usd"])
            writer.writerow({"trade_no": t.get("trade_no"), "side": t["side"],
                             "entry_filled_at_kst": _kst(t["entry_filled_at"]), "entry_price": t["entry_price"],
                             "exit_filled_at_kst": _kst(t["exit_filled_at"]), "exit_price": t["exit_price"],
                             "reason": t["reason"], "gross_pnl_usd": t["gross_pnl_usd"], "cum_gross_usd": round(cum, 2),
                             "holding_s": t["latency"].get("holding_s")})
    rec = day["reconciliation"]
    (out / "session_reconciliation.json").write_text(json.dumps({
        "date": date, "status": rec["status"], "basis": rec["basis"],
        "terminal_event": {k2: (rec["event"] or {}).get(k2) for k2 in ("event_type", "event_time_kst", "evidence_status", "sources")},
        "order_unknown_count": rec["order_unknown_count"], "last_engine_position": rec["last_engine_position"],
        "last_engine_phase": rec["last_engine_phase"],
        "state_snapshot": {k2: (rec["state_snapshot"] or {}).get(k2) for k2 in ("position", "pending", "halted", "halt_reason", "phase")}
        if rec["state_snapshot"] else None, "state_read_at": rec["state_read_at"],
        "state_skipped_reason": rec["state_skipped_reason"],
        "pass_conditions": {"position_zero": rec["status"].startswith("PASS"), "open_orders_zero": rec["status"].startswith("PASS"),
                            "order_unknown_zero": rec["order_unknown_count"] == 0,
                            "account_confirmed": rec["status"] == "PASS"}}, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8")
    manifest = WEEK06 / "screenshots" / date.replace("-", "") / "screenshot_manifest.json"
    verification = None
    if manifest.exists():
        shutil.copyfile(manifest, out / "screenshot_manifest.json")
        verification = verify_manifest(manifest)
    validation = {"date": date, "generated_at": datetime.now(UTC).isoformat(),
                  "screenshot_verification": verification,
                  "ledger_issues": day["ledger_issues"], "corrupt_records": day["corrupt_records"],
                  "unresolved_links": sum(1 for e in day["events"] if str(e.get("trade_id") or "").startswith("UNRESOLVED")),
                  "link_conflicts": [t["trade_id"] for t in trades if t.get("link_conflict")],
                  "files_replaced": day["files_replaced"], "tail_pending_bytes": day["tail_pending_bytes"],
                  "reconciliation_status": rec["status"]}
    (out / "validation_report.json").write_text(json.dumps(validation, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    write_mapping(out_root)
    return out, summary


def _kst(value):
    from .event_schema import KST, parse_time
    when = parse_time(value)
    return when.astimezone(KST).isoformat(timespec="seconds") if when else None


def _audit_row(t, cols):
    row = {c: t.get(c) for c in cols}
    row.update({k: v for k, v in t["slippage"].items() if k in cols})
    row.update({k: v for k, v in t["latency"].items() if k in cols})
    row["evidence_stop"] = t["evidence"].get("stop_price")
    row["evidence_trigger"] = t["evidence"].get("trigger_price")
    row["trade_id"] = t["trade_id"][:16]
    return row


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--date", required=True)
    cli.add_argument("--root", default=str(WEEK06 / "results/trading/MGCZ26"))
    cli.add_argument("--out", default=str(OUT))
    args = cli.parse_args(argv)
    out, summary = build(args.date, Path(args.root), Path(args.out))
    print(json.dumps({"out": out.as_posix(), "trades": summary["performance"]["trade_count"],
                      "gross_pnl_usd": summary["performance"]["gross_pnl_usd"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
