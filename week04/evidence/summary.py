"""End-of-day close-run outputs, all derived from recorded files (offline).

    python -X utf8 -m week04.evidence.summary --day 20261112

Writes into week04/results/evidence/:
  close_run_summary.json / .md   daily operation, signals, trades (strategy and validation
                                 kept apart), account reconciliation, README tables A-C
  trade_log_enriched.csv         one row per DEMO trade with its category flags
  evidence_manifest.csv          final list of evidence files (latest row per file, existence checked)
  account_reconciliation_end.json
  shadow_signal_log.csv          (rewritten from the run folders)
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import json
from pathlib import Path

from week04.evidence import daydata
from week04.evidence.capture import EVIDENCE, FIELDS, WEEK04
from week04.evidence.figures import cost_bp
from week04.reporting import ENGINE_RESULTS

ACCOUNT = WEEK04 / "results" / "account"
SCREENSHOTS = WEEK04 / "screenshots"
TRADE_FIELDS = ["trade_id", "date", "trade_category", "strategy_trade", "operator_approved_demo_validation",
                "counts_for_strategy_performance", "counts_for_execution_evidence", "approval", "direction",
                "leg_a_symbol", "leg_a_quantity", "leg_b_symbol", "leg_b_quantity", "order_type", "orders_sent",
                "entry_requested_at", "position_open_confirmed_at", "closed_at", "first_fill_time", "last_fill_time",
                "holding_seconds_fill_to_fill", "leg_a_entry_price", "leg_b_entry_price", "leg_a_exit_price",
                "leg_b_exit_price", "exit_reason", "gross_krw", "fees_estimated_krw", "net_computed_krw",
                "account_cash_change_krw", "account_fee_change_krw", "account_minus_computed_krw", "reconciled",
                "flat_verified", "recovery_required", "position_open_snapshot", "run_folder"]


def _json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def trades(day):
    stamp = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    found = []
    for path in sorted((EVIDENCE / "trades").glob("*/trade.json")) if (EVIDENCE / "trades").exists() else []:
        trade = _json(path)
        if trade and trade.get("date") == stamp:
            found.append(trade)
    return sorted(found, key=lambda item: item.get("entry_requested_at") or "")


def trade_row(trade):
    def leg(scope, symbol_index):
        legs = [o for o in trade["orders"] if (o["scope"] == "entry") == (scope == "entry")]
        return legs[symbol_index] if symbol_index < len(legs) else {}
    fills = sorted(o["exchange_filled_time"] for o in trade["orders"] if o.get("exchange_filled_time"))
    held = None
    if len(fills) >= 2:
        parse = lambda value: datetime.fromisoformat(f"{trade['date']}T{value}")
        held = round((parse(fills[-1]) - parse(fills[0])).total_seconds(), 3)
    pnl = trade["pnl"]
    return {**{key: trade.get(key) for key in TRADE_FIELDS if key in trade},
            "leg_a_symbol": leg("entry", 0).get("symbol"), "leg_a_quantity": leg("entry", 0).get("quantity"),
            "leg_b_symbol": leg("entry", 1).get("symbol"), "leg_b_quantity": leg("entry", 1).get("quantity"),
            "order_type": "market", "holding_seconds_fill_to_fill": held,
            "leg_a_entry_price": leg("entry", 0).get("fill_price"), "leg_b_entry_price": leg("entry", 1).get("fill_price"),
            "leg_a_exit_price": leg("exit", 0).get("fill_price"), "leg_b_exit_price": leg("exit", 1).get("fill_price"),
            **{key: pnl.get(key) for key in ("gross_krw", "fees_estimated_krw", "net_computed_krw", "account_cash_change_krw",
                                             "account_fee_change_krw", "account_minus_computed_krw", "reconciled")},
            "position_open_snapshot": bool((trade.get("account_snapshots") or {}).get("position_open"))}


def split_pnl(rows):
    """Strategy and validation results are never added together."""
    out = {}
    for category in ("strategy", "validation"):
        chosen = [row for row in rows if row["trade_category"] == category]
        values = [row["net_computed_krw"] for row in chosen]
        out[category] = {"trades": len(chosen), "orders": sum(row.get("orders_sent") or 0 for row in chosen),
                         "net_krw": None if any(v is None for v in values) else round(sum(values), 2),
                         "trade_ids": [row["trade_id"] for row in chosen]}
    out["strategy"]["counts_for_strategy_performance"] = True
    out["validation"]["counts_for_strategy_performance"] = False
    return out


def supervision(day, results=ENGINE_RESULTS):
    """Runs, restarts and stop reasons from the supervisor journals of the day."""
    stamp = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    runs, reasons, halts = [], {}, []
    for journal in sorted(Path(results).glob(f"*{day}*_supervisor.jsonl")):
        started = {}
        for line in journal.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not str(event.get("at", "")).startswith(stamp):
                continue
            if event.get("event") == "run_started":
                started[event["output"]] = event
                if event.get("operator_halt_carried"):
                    halts.append({"at": event["at"], "run": event["output"]})
            elif event.get("event") == "run_finished":
                begin = started.get(event["output"], {}).get("at")
                seconds = None if not begin else (datetime.fromisoformat(event["at"]) - datetime.fromisoformat(begin)).total_seconds()
                runs.append({"run": event["output"], "started_at": begin, "finished_at": event["at"], "seconds": seconds,
                             "reason": event.get("reason"), "observations": event.get("observations") or 0,
                             "candidates": event.get("candidates") or 0, "orders_sent": event.get("orders_sent") or 0})
                reasons[event.get("reason")] = reasons.get(event.get("reason"), 0) + 1
    productive = [run for run in runs if run["observations"] > 0]
    return {"supervised_runs": len(runs), "runs_with_live_observations": len(productive),
            "runs_without_live_observations": len(runs) - len(productive),
            "live_observation_minutes": round(sum(run["seconds"] or 0 for run in productive) / 60, 1),
            "stop_reasons": reasons, "orders_sent_by_shadow": sum(run["orders_sent"] for run in runs),
            "operator_halt_carried_into_restarts": halts,
            "first_run_started": min((run["started_at"] for run in runs if run["started_at"]), default=None),
            "last_run_finished": max((run["finished_at"] for run in runs), default=None), "runs": runs}


def final_manifest():
    """Latest row per file; rows without a file (attempt notes) are kept; existence is checked."""
    path = EVIDENCE / "screenshots_manifest.jsonl"
    rows, order = {}, []
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        key = row.get("file_name") or f"(no file) {row.get('captured_at')} {row.get('event_type')}"
        if key not in rows:
            order.append(key)
        rows[key] = row
    out = []
    for key in order:
        row = dict(rows[key])
        file = SCREENSHOTS / row["file_name"] if row.get("file_name") else None
        row["file_exists"] = bool(file and file.is_file())
        row["file_bytes"] = file.stat().st_size if file and file.is_file() else 0
        # A page rendered after the fact keeps the time of the event it shows in its notes.
        notes = str(row.get("notes") or "")
        row["event_at"] = (notes.split("event time ", 1)[1].split(";", 1)[0].strip()[:19]
                           if "event time " in notes else str(row.get("captured_at") or "")[:19])
        out.append(row)
    return sorted(out, key=lambda item: (item["event_at"], item.get("file_name") or ""))


def table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    for row in rows:
        lines.append("| " + " | ".join("" if value is None else str(value).replace("|", "/") for value in row) + " |")
    return chr(10).join(lines)


def money(value):
    return "기록 없음" if value is None else f"{float(value):,.0f}"


def build(day):
    stamp = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    cost = cost_bp()
    _, signals = daydata.write_signal_log(day, EVIDENCE / "shadow_signal_log.csv", cost)
    rows = [trade_row(trade) for trade in trades(day)]
    with (EVIDENCE / "trade_log_enriched.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=TRADE_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    split = split_pnl(rows)
    manifest = final_manifest()
    with (EVIDENCE / "evidence_manifest.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS + ["event_at", "file_exists", "file_bytes"], extrasaction="ignore")
        writer.writeheader()
        writer.writerows(manifest)
    accounts = sorted(ACCOUNT.glob(f"account_{day}_*.json"))
    first, last = (_json(accounts[0]), _json(accounts[-1])) if accounts else (None, None)
    cash = lambda snap: None if not snap else float((snap.get("deposit") or {}).get("ord_psb_tot_amt") or "nan")
    fee = lambda snap: None if not snap else float((snap.get("deposit") or {}).get("fee") or "nan")
    computed = [row["net_computed_krw"] for row in rows]
    total = None if any(v is None for v in computed) else round(sum(computed), 2)
    change = None if not accounts else round(cash(last) - cash(first), 2)
    reconciliation = {
        "date": stamp, "start_snapshot": accounts[0].name if accounts else None,
        "end_snapshot": accounts[-1].name if accounts else None,
        "start_taken_at": (first or {}).get("taken_at"), "end_taken_at": (last or {}).get("taken_at"),
        "open_positions_at_end": (last or {}).get("open_position_count"),
        "pending_orders_at_end": (last or {}).get("pending_order_count"),
        "order_history_count_at_end": (last or {}).get("order_history_count"),
        "orders_in_trade_ledger": sum(row.get("orders_sent") or 0 for row in rows),
        "cash_start_krw": cash(first), "cash_end_krw": cash(last), "cash_change_krw": change,
        "fee_start_krw": fee(first), "fee_end_krw": fee(last),
        "net_computed_from_trades_krw": total,
        "account_minus_computed_krw": None if change is None or total is None else round(change - total, 2),
        "flat_at_end": bool(last) and last.get("open_position_count") == 0 and last.get("pending_order_count") == 0,
        "strategy_pnl_krw": split["strategy"]["net_krw"], "validation_pnl_krw": split["validation"]["net_krw"],
        "note": "검증 거래 손익은 전략 성과에 넣지 않는다. 수수료는 공개 요율 추정이며 계좌 누적 수수료 변화와 비교했다."}
    # The account keeps whole won per trade while the computation keeps fractions of the fee
    # estimate, so the allowed difference is one won per trade.
    reconciliation["tolerance_krw"] = float(max(1, len(rows)))
    reconciliation["reconciled"] = (reconciliation["flat_at_end"] and reconciliation["account_minus_computed_krw"] is not None
                                    and abs(reconciliation["account_minus_computed_krw"]) < reconciliation["tolerance_krw"]
                                    and reconciliation["order_history_count_at_end"] == reconciliation["orders_in_trade_ledger"])
    (EVIDENCE / "account_reconciliation_end.json").write_text(json.dumps(reconciliation, ensure_ascii=False, indent=1),
                                                             encoding="utf-8")
    ops = supervision(day)
    selection = _json(WEEK04 / "results" / "cost_aware" / "selected_pair_strategy.json") or {}
    halt = _json(EVIDENCE / "operator_halt_persistence.json") or {}
    stages = {"SHADOW_EVIDENCE_COLLECTED": signals.get("bars", 0) > 0 and any(r["event_type"].startswith("shadow") or "dashboard" in r["event_type"] for r in manifest),
              "DEMO_VALIDATION_EVIDENCE_COLLECTED": split["validation"]["trades"] > 0 and all(row["reconciled"] for row in rows if row["trade_category"] == "validation"),
              "STRATEGY_TRADE_EXECUTED": split["strategy"]["trades"] > 0,
              "END_OF_DAY_RECONCILED": bool(reconciliation["reconciled"]) and str(reconciliation["end_taken_at"] or "")[11:16] >= "15:30"}
    summary = {"date": stamp, "pair": "A116C000 삼성전자 주식선물 2026-12 – A056C000 미니코스피200 선물 2026-12",
               "default_mode": "SHADOW", "strategy_selection": {key: selection.get(key) for key in ("decision", "live_mode", "reason")},
               "operation": {key: value for key, value in ops.items() if key != "runs"},
               "signals": signals, "trades": split, "trade_rows": rows, "account_reconciliation": reconciliation,
               "operator_halt_persistence": halt.get("finding"), "evidence_files": sum(1 for r in manifest if r["file_exists"]),
               "stages_completed": stages}
    (EVIDENCE / "close_run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (EVIDENCE / "close_run_runs.json").write_text(json.dumps(ops["runs"], ensure_ascii=False, indent=1), encoding="utf-8")

    a = [("운영일 / 대상", f"{stamp} · 삼성전자 주식선물 12월(A116C000) – 미니코스피200 선물 12월(A056C000)"),
         ("기본 운용 상태", "SHADOW (선정 전략 없음 → 자동 주문 없음)"),
         ("감독 구간 (감독 프로세스 기록 기준)", f"{str(ops['first_run_started'])[11:19]} ~ {str(ops['last_run_finished'])[11:19]}"),
         ("감독 실행 수 (실시간 수신 있음 / 없음)", f"{ops['supervised_runs']} ({ops['runs_with_live_observations']} / {ops['runs_without_live_observations']})"),
         ("실시간 수신 운영 시간", f"{ops['live_observation_minutes']}분"),
         ("중단 사유", ", ".join(f"{k} {v}회" for k, v in sorted(ops["stop_reasons"].items(), key=lambda kv: -kv[1]))),
         ("기록 분봉 (웹소켓 / REST 보충)", f"{signals.get('bars')} ({signals.get('ws_bars')} / {signals.get('rest_only_bars')})"),
         ("엔진 실시간 판정 봉", signals.get("bars_with_live_decision")),
         ("Z 범위", f"{signals.get('z_min'):+.2f} ~ {signals.get('z_max'):+.2f}" if signals.get("z_min") is not None else "기록 없음"),
         ("진입 구간 봉 / 비용 차감 후 남는 봉", f"{signals.get('entry_band_bars')} / {signals.get('positive_net_if_target_bars')}"),
         ("전략 후보 / 전략 주문", f"{signals.get('candidates')} / {split['strategy']['orders']}"),
         ("운영자 승인 검증 거래", f"{split['validation']['trades']}건 · 주문 {split['validation']['orders']}건 · 손익 {money(split['validation']['net_krw'])}원 (전략 성과 제외)"),
         ("전략 신호 거래", f"{split['strategy']['trades']}건 · 손익 {money(split['strategy']['net_krw'])}원"),
         ("종료 시 보유 / 미체결", f"{reconciliation['open_positions_at_end']} / {reconciliation['pending_orders_at_end']}"),
         ("계좌 현금 변화 / 원장 계산 / 차이", f"{money(change)} / {money(total)} / {reconciliation['account_minus_computed_krw']}원"),
         ("신규 진입 중지의 재시작 후 유지", "확인" if (halt.get("finding") or {}).get("halt_carried_across_restarts") else "기록 없음")]
    b = [(r["event_at"][11:19], str(r.get("captured_at"))[11:19], r.get("event_type"),
          f"`week04/screenshots/{r['file_name']}`" if r.get("file_name") else "(파일 없음)",
          "검증" if str(r.get("operator_approved_demo_validation")) == "True" else ("전략" if str(r.get("strategy_trade")) == "True" else "운영"),
          r.get("caption")) for r in manifest if r.get("file_exists") or not r.get("file_name")]
    c = []
    for trade in trades(day):
        for order in trade["orders"]:
            c.append((trade["trade_id"][:14] + "…", "검증" if trade["trade_category"] == "validation" else "전략",
                      "진입" if order["scope"] == "entry" else "청산", order["symbol"], order["side"], order["quantity"],
                      "시장가", order.get("exchange_filled_time"), order.get("fill_price"), order["remaining"], order["order_id_masked"]))
    text = [f"# 장 마감 운영 요약 — {stamp}", "",
            "모든 값은 기록 파일에서 계산했다(`week04/evidence/summary.py`). 전략 성과와 주문 경로 검증 거래의 손익은 합치지 않는다.", "",
            "## 표 A. 일일 운영 요약", "", table(["항목", "값"], a), "",
            "## 표 B. 이벤트 증거 목록", "", table(["이벤트 시각", "캡처 시각", "이벤트", "파일", "구분", "설명"], b), "",
            "## 표 C. 거래 상세", "",
            table(["거래", "구분", "단계", "종목", "매매", "수량", "유형", "거래소 체결시각", "체결가", "미체결", "주문번호(해시)"], c) if c else "거래 없음", "",
            "## 손익 분리", "",
            table(["구분", "거래 수", "주문 수", "순손익(원)", "전략 성과 포함"],
                  [("전략 신호 거래", split["strategy"]["trades"], split["strategy"]["orders"], money(split["strategy"]["net_krw"]), "예"),
                   ("운영자 승인 검증 거래", split["validation"]["trades"], split["validation"]["orders"], money(split["validation"]["net_krw"]), "아니오")]), "",
            "## 완료 단계", "", table(["단계", "완료"], [(key, "예" if value else "아니오") for key, value in stages.items()]), ""]
    (EVIDENCE / "close_run_summary.md").write_text(chr(10).join(text), encoding="utf-8")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="장 마감 운영 요약·거래 로그·증거 목록 생성(오프라인)")
    parser.add_argument("--day", required=True, help="YYYYMMDD")
    args = parser.parse_args(argv)
    summary = build(args.day)
    print(json.dumps({"stages_completed": summary["stages_completed"], "trades": summary["trades"],
                      "account": {key: summary["account_reconciliation"][key] for key in
                                  ("flat_at_end", "cash_change_krw", "net_computed_from_trades_krw",
                                   "account_minus_computed_krw", "reconciled")}}, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
