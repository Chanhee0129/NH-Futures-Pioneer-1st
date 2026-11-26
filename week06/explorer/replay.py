"""날짜별 모델(이벤트·거래·봉·관측)을 만들고 재생 시각 이후 정보를 숨긴다."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path

from .collector import (ResultsCollector, assign_sessions, build_sessions, dedupe, link_signal_verdicts,
                        link_trades)
from .event_schema import (ENTRY_BLOCKS, KST, NOISY, ORDER_UNKNOWN, UTC, event_id, iso_kst, iso_utc,
                           parse_time, sanitize, stage_of)
from .metrics import (LIVE_FEE_ESTIMATE_USD, dec, exit_levels, ledger_metrics, slippage_breakdown, ticks,
                      window_for)

REPORT_DIR = Path(__file__).parent / "report_derived"


def load_report(date: str) -> dict | None:
    path = REPORT_DIR / (date.replace("-", "") + ".json")
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def kst_date(value: str | None) -> str | None:
    when = parse_time(value)
    return when.astimezone(KST).date().isoformat() if when else None


def _synthetic(kind, when, *, trade, row, rel, source_mode, evidence="LEDGER", payload=None):
    return {"event_id": event_id("ledger", trade["trade_id"], kind), "session_id": trade.get("session_id"),
            "decision_id": trade["trade_id"], "trade_id": trade["trade_id"], "event_type": kind,
            "event_time_utc": iso_utc(when), "event_time_kst": iso_kst(when), "time_precision": "microsecond",
            "recorded_at": None, "symbol": "MGCZ26", "side": trade["side"], "source_file": rel,
            "source_offset": None, "source_line": row.get("_line") if row else None, "source_mode": source_mode,
            "event_payload": payload or {}, "evidence_status": evidence, "stage": stage_of(kind)[0],
            "category": stage_of(kind)[1], "severity": stage_of(kind)[2],
            "sources": [{"file": rel, "line": row.get("_line") if row else None}],
            "link_basis": "trades.csv trade_id", "log_kind": "ledger"}


def build_day(collector: ResultsCollector, date: str) -> dict:
    folder = collector.root / date.replace("-", "")
    runtime = collector.raw_events(folder / "runtime.jsonl", "runtime")
    corrupt = [e for e in runtime if e["event_type"] == "LOG_RECORD_CORRUPT"]
    runtime = [e for e in runtime if e["event_type"] != "LOG_RECORD_CORRUPT"]
    engine_log = [e for e in collector.raw_events(collector.root / "events.jsonl", "events")
                  if e["event_type"] != "LOG_RECORD_CORRUPT" and kst_date(e["event_time_utc"]) == date]
    corrupt += [e for e in collector.raw_events(collector.root / "events.jsonl", "events")
                if e["event_type"] == "LOG_RECORD_CORRUPT"]
    link_signal_verdicts(runtime)
    events = dedupe(engine_log, runtime)
    sessions = build_sessions(runtime, date)
    assign_sessions(events, sessions)
    ledger_rows, ledger_issues = collector.ledger(date)
    links = link_trades(events, ledger_rows)
    report = load_report(date)
    by_id = {e["event_id"]: e for e in events}
    ledger_rel = collector.rel(folder / "trades.csv")
    source_mode = collector.source_mode

    trades = []
    trade_ids = [row["trade_id"] for row in sorted(ledger_rows, key=lambda r: r.get("entry_filled_at") or "")]
    trade_ids += [tid for tid in links if tid not in trade_ids]
    ledger_map = {row["trade_id"]: row for row in ledger_rows}
    report_trades = {t["trade_id"]: t for t in (report or {}).get("trades", [])}
    for tid in trade_ids:
        row = ledger_map.get(tid)
        linked = [by_id[i] for i in links.get(tid, {}).get("events", []) if i in by_id]
        linked.sort(key=lambda e: e["event_time_utc"])
        signal = next((e for e in events if e["event_type"] == "SIGNAL" and e["event_payload"].get("decision_id") == tid),
                      None)
        first = {}
        for e in linked:
            first.setdefault(e["event_type"], e)
        fill = first.get("ENTRY_FILL_RECONCILED")
        request = first.get("ENTRY_REQUEST_DURABLE")
        trigger = first.get("RISK_EXIT_TRIGGERED")
        exit_request = first.get("EXIT_REQUEST_DURABLE")
        exit_fill = first.get("EXIT_FILL_RECONCILED")
        evidence = {}
        side = (row or {}).get("side") or (signal or {}).get("event_payload", {}).get("side") or \
            (trigger or {}).get("event_payload", {}).get("side")
        plan = ((fill or {}).get("event_payload", {}).get("risk_plan")
                or (request or {}).get("event_payload", {}).get("risk_plan")
                or (signal or {}).get("event_payload", {}).get("risk_plan"))
        entry_price = (row or {}).get("entry_price") or (fill or {}).get("event_payload", {}).get("average_price")
        trade = {"trade_id": tid, "resolved": not tid.startswith("UNRESOLVED"), "side": side,
                 "decision_at": (row or {}).get("decision_at") or (signal or {}).get("event_payload", {}).get("decision_at")
                 or (request or {}).get("event_payload", {}).get("decision_at"),
                 "signal_generated_at": (signal or {}).get("event_payload", {}).get("generated_at"),
                 "probability_up": (signal or {}).get("event_payload", {}).get("probability_up"),
                 "entry_request_at": (request or {}).get("event_time_utc"),
                 "entry_ack_at": (first.get("ENTRY_ACKNOWLEDGED_NOT_FILLED") or {}).get("event_time_utc"),
                 "entry_order_id": (first.get("ENTRY_ACKNOWLEDGED_NOT_FILLED") or {}).get("event_payload", {}).get("order_id"),
                 "entry_filled_at": (row or {}).get("entry_filled_at") or (fill or {}).get("event_time_utc"),
                 "entry_price": entry_price, "exit_due": (row or {}).get("exit_due"),
                 "risk_plan": plan, "trigger": (trigger or {}).get("event_payload"),
                 "trigger_at": (trigger or {}).get("event_time_utc"),
                 "exit_request_at": (exit_request or {}).get("event_time_utc"),
                 "exit_request_reason": (exit_request or {}).get("event_payload", {}).get("reason"),
                 "exit_ack_at": (first.get("EXIT_ACKNOWLEDGED_NOT_FILLED") or {}).get("event_time_utc"),
                 "exit_order_id": (first.get("EXIT_ACKNOWLEDGED_NOT_FILLED") or {}).get("event_payload", {}).get("order_id"),
                 "exit_filled_at": (row or {}).get("exit_filled_at") or (exit_fill or {}).get("event_time_utc"),
                 "exit_price": (row or {}).get("exit_price") or (exit_fill or {}).get("event_payload", {}).get("average_price"),
                 "reason": (row or {}).get("reason") or (exit_fill or {}).get("event_payload", {}).get("reason"),
                 "gross_pnl_usd": (row or {}).get("gross_pnl_usd"), "net_pnl_usd": (row or {}).get("net_pnl_usd"),
                 "ledger_line": (row or {}).get("_line"), "ledger_source": ledger_rel if row else None,
                 "event_ids": [e["event_id"] for e in linked], "link_basis": links.get(tid, {}).get("basis")
                 if tid in links else ("trades.csv only" if row else None),
                 "link_conflict": links.get(tid, {}).get("conflict"),
                 "session_id": next((e.get("session_id") for e in linked if e.get("session_id")), None),
                 "status": "CLOSED" if row else ("OPEN" if first.get("ENTRY_FILLED") else
                                                 "NOT_FILLED" if first.get("ENTRY_NOT_FILLED") or first.get("ENTRY_REJECTED")
                                                 else "UNRESOLVED" if tid.startswith("UNRESOLVED") else "PENDING")}
        for key in ("entry_price", "exit_price", "gross_pnl_usd", "reason", "entry_filled_at", "exit_filled_at"):
            if trade.get(key) is not None:
                evidence[key] = "LEDGER" if row and row.get(key) is not None else "RAW_LOG"
        if plan:
            evidence["risk_plan"] = "RAW_LOG"
        stop = target = None
        if fill and fill["event_payload"].get("stop_price"):
            stop, target = fill["event_payload"]["stop_price"], fill["event_payload"].get("target_price")
            evidence["stop_price"] = evidence["target_price"] = "RAW_LOG"
        elif plan and side and entry_price:
            levels = exit_levels(side, entry_price, plan.get("stop_ticks"), plan.get("target_ticks"))
            if levels:
                stop, target = str(levels[0]), str(levels[1])
                evidence["stop_price"] = evidence["target_price"] = "DERIVED"
        trigger_price = (trade["trigger"] or {}).get("trigger_price")
        if trigger_price is not None:
            evidence["trigger_price"] = "RAW_LOG"
        rep = report_trades.get(tid)
        if rep:
            trade["report_citation"] = rep.get("citation")
            trade["trade_no_report"] = rep.get("trade_no")
            if stop is None and rep.get("stop_price"):
                stop = rep["stop_price"]
                evidence["stop_price"] = "REPORT_DERIVED"
            if trigger_price is None and rep.get("trigger_price"):
                trigger_price = rep["trigger_price"]
                evidence["trigger_price"] = "REPORT_DERIVED"
                trade["trigger_time_note"] = rep.get("trigger_time_note")
        trade["stop_price"], trade["target_price"], trade["trigger_price"] = stop, target, trigger_price
        if stop and entry_price and side:
            trade["stop_ticks_effective"] = abs(ticks(dec(entry_price) - dec(stop)))
            trade["planned_loss_usd"] = trade["stop_ticks_effective"]
            evidence["planned_loss_usd"] = evidence.get("stop_price")
        trade["slippage"] = slippage_breakdown(side, stop, trigger_price, trade["exit_price"], trade["reason"])
        decision = parse_time(trade["decision_at"])
        if decision:
            trade["window"] = window_for(decision.astimezone(KST).strftime("%H:%M"))
        latency = {}
        for a, b, name in (("decision_at", "entry_request_at", "signal_to_request_s"),
                           ("entry_request_at", "entry_ack_at", "request_to_ack_s"),
                           ("entry_request_at", "entry_filled_at", "request_to_fill_s"),
                           ("trigger_at", "exit_request_at", "trigger_to_exit_request_s"),
                           ("exit_request_at", "exit_filled_at", "exit_request_to_fill_s"),
                           ("decision_at", "entry_filled_at", "decision_to_fill_s"),
                           ("entry_filled_at", "exit_filled_at", "holding_s")):
            x, y = parse_time(trade.get(a)), parse_time(trade.get(b))
            latency[name] = round((y - x).total_seconds(), 3) if x and y else None
        trade["latency"] = latency
        trade["evidence"] = evidence
        trades.append(trade)
    # 원장·보고서 기반 합성 이벤트(원본 로그가 없는 거래만)
    synthetic = []
    closed_sorted = [t for t in trades if t["ledger_line"]]
    for no, trade in enumerate(closed_sorted, start=1):
        trade["trade_no"] = no
    for trade in trades:
        row = ledger_map.get(trade["trade_id"])
        if not row or trade["event_ids"]:
            continue
        for kind, key, extra in (("LEDGER_DECISION", "decision_at", {"side": trade["side"], "note": "SIGNAL 원본 로그 없음 — 확률·특징 미확인"}),
                                 ("LEDGER_ENTRY_FILL", "entry_filled_at", {"average_price": trade["entry_price"], "side": trade["side"]}),
                                 ("LEDGER_EXIT_FILL", "exit_filled_at", {"average_price": trade["exit_price"], "reason": trade["reason"],
                                                                         "gross_pnl_usd": trade["gross_pnl_usd"]})):
            when = parse_time(trade.get(key))
            if when:
                event = _synthetic(kind, when, trade=trade, row=row, rel=ledger_rel, source_mode=source_mode,
                                   payload=extra)
                synthetic.append(event)
                trade["event_ids"].append(event["event_id"])
    if report and report.get("session", {}).get("flat_confirmed_kst"):
        when = parse_time(report["session"]["flat_confirmed_kst"])
        synthetic.append({"event_id": event_id("report", date, "flat"), "session_id": None, "decision_id": None,
                          "trade_id": None, "event_type": "REPORT_SESSION_FLAT_CONFIRMED", "event_time_utc": iso_utc(when),
                          "event_time_kst": iso_kst(when), "time_precision": "second", "recorded_at": None,
                          "symbol": "MGCZ26", "side": None, "source_file": report["session"]["flat_citation"],
                          "source_offset": None, "source_line": None, "source_mode": source_mode,
                          "event_payload": {"final_position": report["session"]["final_position"],
                                            "final_open_orders": report["session"]["final_open_orders"],
                                            "citation": report["session"]["final_citation"]},
                          "evidence_status": "REPORT_DERIVED", "stage": "TRADE_RECONCILIATION", "category": "pass",
                          "severity": "info", "sources": [{"file": report["session"]["flat_citation"]}],
                          "link_basis": None, "log_kind": "report"})
    kind_order = {"events": 0, "runtime": 1, "ledger": 2, "report": 3}
    all_events = sorted(events + synthetic, key=lambda e: (e["event_time_utc"] or "", kind_order.get(e.get("log_kind"), 4),
                                                           e.get("source_offset") or 0))
    for seq, event in enumerate(all_events, start=1):
        event["seq"] = seq
        event["event_payload"] = sanitize(event["event_payload"])
        event["noisy"] = event["event_type"] in NOISY
    bars, bar_source = collector.bars(date)
    observations = collector.observations(date)
    inventory = {name: (folder / name).exists() for name in ("runtime.jsonl", "trades.csv", "observation.jsonl")}
    inventory["events.jsonl(root)"] = (collector.root / "events.jsonl").exists()
    inventory["state.json(root)"] = (collector.root / "state.json").exists()
    inventory["cache/MGCZ26.csv"] = (collector.root / "cache" / "MGCZ26.csv").exists()
    return {"date": date, "source_mode": source_mode, "sessions": sessions, "events": all_events,
            "trades": trades, "bars": bars, "bar_source": bar_source, "observations": observations,
            "ledger_issues": ledger_issues, "corrupt_records": [
                {k: e.get(k) for k in ("source_file", "source_line", "error")} for e in corrupt],
            "report": report, "inventory": inventory,
            "state_snapshot": sanitize(collector.state_snapshot) if collector.state_snapshot else None,
            "state_read_at": iso_utc(collector.state_read_at), "state_skipped_reason": collector.state_skipped_reason,
            "tail_pending_bytes": {Path(k).name: t.pending_tail for k, t in collector.tails.items() if t.pending_tail},
            "files_replaced": {Path(k).name: t.replaced for k, t in collector.tails.items() if t.replaced}}


def _hide_after(trade: dict, cut) -> dict | None:
    """재생 시각 이후의 진입·청산·발동 정보를 숨긴다."""
    # 거래로 이어진다는 사실 자체가 미래 정보이므로 진입 요청(없으면 진입 체결) 시각부터 표시한다.
    visible_from = parse_time(trade.get("entry_request_at")) or parse_time(trade.get("entry_filled_at"))
    if visible_from is None or visible_from > cut:
        return None
    t = copy.deepcopy(trade)
    entry = parse_time(t.get("entry_filled_at"))
    if entry is None or entry > cut:
        for key in ("entry_filled_at", "entry_price", "stop_price", "target_price", "planned_loss_usd",
                    "stop_ticks_effective"):
            t[key] = None
        t["status"] = "PENDING"
    exit_at = parse_time(t.get("exit_filled_at"))
    if exit_at is None or exit_at > cut:
        for key in ("exit_filled_at", "exit_price", "reason", "gross_pnl_usd", "net_pnl_usd", "exit_ack_at",
                    "exit_order_id", "ledger_line", "ledger_source", "link_conflict", "report_citation"):
            t[key] = None
        t["evidence"] = {k: v for k, v in t.get("evidence", {}).items()
                         if k not in ("exit_price", "gross_pnl_usd", "reason", "exit_filled_at")}
        t["slippage"] = {k: None for k in t.get("slippage", {})}
        if t["status"] == "CLOSED":
            t["status"] = "OPEN" if entry and entry <= cut else "PENDING"
        t["latency"] = {k: (v if k in ("signal_to_request_s", "request_to_ack_s", "request_to_fill_s",
                                       "decision_to_fill_s") else None) for k, v in t["latency"].items()}
    trigger_at = parse_time(t.get("trigger_at"))
    if trigger_at and trigger_at > cut:
        t["trigger"], t["trigger_at"] = None, None
        t["trigger_price"] = None
    elif not trigger_at and t.get("evidence", {}).get("trigger_price") == "REPORT_DERIVED" and (
            exit_at is None or exit_at > cut):
        t["trigger_price"] = None  # 시각 미상 보고서 값은 청산 체결 이후에만 표시
    for key in ("exit_request_at",):
        value = parse_time(t.get(key))
        if value and value > cut:
            t[key] = None
            t["exit_request_reason"] = None
    return t


def view(day: dict, as_of: str | None = None, *, include_noisy: bool = True) -> dict:
    cut = parse_time(as_of) if as_of else None
    out = dict(day)
    if cut is not None:
        out["events"] = [e for e in day["events"] if e["event_time_utc"] and parse_time(e["event_time_utc"]) <= cut]
        out["trades"] = [t for t in (_hide_after(t, cut) for t in day["trades"]) if t]
        visible = {t["trade_id"] for t in out["trades"]}
        for t in out["trades"]:
            t["event_ids"] = [i for i in t["event_ids"] if i in {e["event_id"] for e in out["events"]}]
        cleaned = []
        for e in out["events"]:
            if e.get("trade_id") and e["trade_id"] not in visible and not str(e["trade_id"]).startswith("UNRESOLVED"):
                e = {**e, "trade_id": None, "link_basis": None}
            cleaned.append(e)
        out["events"] = cleaned
        out["bars"] = [b for b in day["bars"] if parse_time(b["start_utc"]) + timedelta(minutes=5) <= cut]
        out["observations"] = [o for o in day["observations"] if parse_time(o["time_utc"]) <= cut]
        out["sessions"] = [s for s in day["sessions"] if parse_time(s["start_utc"]) <= cut]
        if day.get("state_snapshot"):
            out["state_snapshot"] = None
            out["state_hidden_reason"] = "state.json은 재생 시각 기준 값이 아니므로 재생 중 숨김"
    if not include_noisy:
        out["events"] = [e for e in out["events"] if not e["noisy"]]
    out["as_of"] = iso_utc(cut)
    out["kpis"] = kpis(out)
    out["risk_monitor"] = risk_monitor(out, cut)
    out["reconciliation"] = reconciliation(out)
    return out


def kpis(day: dict) -> dict:
    closed = [t for t in day["trades"] if t["status"] == "CLOSED"]
    report = day.get("report") or {}
    fee = Decimal(str(report.get("fee_estimate_per_trade_usd", LIVE_FEE_ESTIMATE_USD)))
    metrics = ledger_metrics(closed, fee)
    counts = {}
    for e in day["events"]:
        counts[e["event_type"]] = counts.get(e["event_type"], 0) + 1
    blocked = {k: v for k, v in counts.items() if k in ENTRY_BLOCKS}
    signal_ids = {e["event_payload"].get("decision_id") for e in day["events"] if e["event_type"] == "SIGNAL"}
    metrics.update(signal_count=len(signal_ids - {None}), ledger_decisions=counts.get("LEDGER_DECISION", 0),
                   entry_requests=counts.get("ENTRY_REQUEST_DURABLE", 0),
                   entry_acks=counts.get("ENTRY_ACKNOWLEDGED_NOT_FILLED", 0),
                   entry_fills=counts.get("ENTRY_FILLED", 0) or counts.get("LEDGER_ENTRY_FILL", 0),
                   exit_requests=counts.get("EXIT_REQUEST_DURABLE", 0),
                   exit_fills=counts.get("EXIT_FILLED", 0) or counts.get("LEDGER_EXIT_FILL", 0),
                   blocked=blocked, blocked_total=sum(blocked.values()),
                   order_unknown=sum(v for k, v in counts.items() if k in ORDER_UNKNOWN),
                   book_unavailable=counts.get("RISK_EXIT_BOOK_UNAVAILABLE", 0),
                   monitor_recovered=counts.get("RISK_EXIT_MONITOR_READY", 0),
                   risk_triggers=counts.get("RISK_EXIT_TRIGGERED", 0),
                   open_trades=sum(1 for t in day["trades"] if t["status"] == "OPEN"))
    return metrics


def latest_observation(day: dict, cut=None) -> dict | None:
    rows = day.get("observations") or []
    if cut is not None:
        rows = [o for o in rows if parse_time(o["time_utc"]) <= cut]
    return rows[-1] if rows else None


def risk_monitor(day: dict, cut) -> dict:
    now = cut or datetime.now(UTC)
    obs = latest_observation(day, cut)
    quote = (obs or {}).get("quote") or {}
    state = (obs or {}).get("state") or {}
    open_trades = [t for t in day["trades"] if t["status"] == "OPEN"]
    trade = open_trades[-1] if open_trades else None
    monitor = {"position": state.get("position") if obs else None, "observation_at": (obs or {}).get("time_utc"),
               "observation_age_s": round((now - parse_time(obs["time_utc"])).total_seconds(), 1) if obs else None,
               "quote": quote or None, "state": state or None, "trade": None, "evidence": "OBSERVATION" if obs else None}
    # 관측 행보다 최신인 엔진 이벤트(events.jsonl의 position)가 있으면 그 값을 쓴다(관측은 1~2초 간격 복사본).
    engine_rows = [e for e in day["events"] if e.get("log_kind") == "events" and "position" in e["event_payload"]]
    if engine_rows:
        last_engine = engine_rows[-1]
        if not obs or parse_time(last_engine["event_time_utc"]) > parse_time(obs["time_utc"]):
            monitor["position"] = last_engine["event_payload"]["position"]
            monitor["position_source"] = "RAW_LOG"
    book_at = parse_time(quote.get("book_received_at")) if quote else None
    monitor["book_age_s"] = round((now - book_at).total_seconds(), 1) if book_at else None
    monitor["book_fresh"] = monitor["book_age_s"] is not None and 0 <= monitor["book_age_s"] <= 15
    if not trade:
        return monitor
    side = trade["side"]
    exit_price = quote.get("bid") if side == "LONG" else quote.get("ask")
    info = {"trade_id": trade["trade_id"], "side": side, "entry_price": trade["entry_price"],
            "risk_plan": trade["risk_plan"], "stop_price": trade["stop_price"], "target_price": trade["target_price"],
            "exit_due": trade["exit_due"] or state.get("exit_due"), "window": trade.get("window"),
            "planned_loss_usd": trade.get("planned_loss_usd"), "executable_exit_price": exit_price,
            "executable_basis": "BEST_BID" if side == "LONG" else "BEST_ASK"}
    info["exit_due_basis"] = "LEDGER" if trade["exit_due"] else ("OBSERVATION" if state.get("exit_due") else None)
    if not info["exit_due"] and trade.get("decision_at"):
        # 엔진 규칙: min(신호+30분, 실행 종료, 당일 23:50). 실행 종료는 SCHEDULED end_kst.
        decision = parse_time(trade["decision_at"])
        ends = [parse_time(s["scheduled"]["end_kst"]) for s in day.get("sessions", [])
                if s.get("scheduled") and s["scheduled"].get("end_kst") and parse_time(s["start_utc"]) <= decision]
        due_at = decision + timedelta(minutes=30)
        if ends:
            due_at = min(due_at, ends[-1])
        info["exit_due"], info["exit_due_basis"] = iso_utc(due_at), "DERIVED"
    due = parse_time(info["exit_due"])
    info["remaining_hold_s"] = round((due - now).total_seconds()) if due else None
    if exit_price is not None and trade["entry_price"]:
        direction = 1 if side == "LONG" else -1
        pnl_ticks = ticks((dec(exit_price) - dec(trade["entry_price"])) * direction)
        info["unrealized_usd_at_book"] = pnl_ticks
        if trade["stop_price"]:
            info["ticks_to_stop"] = ticks((dec(exit_price) - dec(trade["stop_price"])) * direction)
        if trade["target_price"]:
            info["ticks_to_target"] = ticks((dec(trade["target_price"]) - dec(exit_price)) * direction)
    monitor["trade"] = info
    return monitor


def reconciliation(day: dict) -> dict:
    terminal = [e for e in day["events"] if e["event_type"] in (
        "SESSION_FLAT_CONFIRMED", "SHUTDOWN_FLAT_CONFIRMED", "UNRESOLVED_ACCOUNT_STATE",
        "REPORT_SESSION_FLAT_CONFIRMED")]
    last = terminal[-1] if terminal else None
    unknown = [e for e in day["events"] if e["event_type"] in ORDER_UNKNOWN]
    status, basis = "UNKNOWN", "세션 종료 대사 이벤트 없음"
    if last is not None:
        if last["event_type"] == "UNRESOLVED_ACCOUNT_STATE":
            status, basis = "SESSION_UNRESOLVED", "UNRESOLVED_ACCOUNT_STATE 기록"
        elif last["evidence_status"] == "REPORT_DERIVED":
            status, basis = "PASS_REPORT_DERIVED", "보고서 기록(원본 로그 없음)"
        else:
            status, basis = "PASS", (last["event_type"] + ": engine.complete = 계좌 확인 · 포지션 0 · 미체결 없음 · "
                                     "정지 아님")
    engine_events = [e for e in day["events"] if e.get("log_kind") == "events"]
    final = engine_events[-1]["event_payload"] if engine_events else {}
    return {"status": status, "basis": basis, "event": last, "order_unknown_count": len(unknown),
            "last_engine_position": final.get("position"), "last_engine_phase": final.get("phase"),
            "state_snapshot": day.get("state_snapshot"), "state_read_at": day.get("state_read_at"),
            "state_skipped_reason": day.get("state_skipped_reason")}
