"""One operator-approved DEMO validation round trip with evidence capture.

This is NOT a strategy trade. It runs the existing order-path smoke command
(`run.py smoke-demo`: two market legs in, short hold, two market legs out, account
reconciliation) on the NH domestic DEMO account and records every step. It refuses to
start unless the operator flag is given, the account is flat, the daily limit of
validation round trips is not reached and there is enough time before the close.

    python -X utf8 -m week04.evidence.validation_trade --operator-approved "<approval text>" \
        --config "<engine config json>" --hold-seconds 20

The SHADOW run must be stopped first (one websocket session per account); restart it
afterwards. Exit code 0 = round trip closed flat, 2 = no order was sent, 1 = needs attention.
"""
from __future__ import annotations

import argparse
from datetime import datetime, time as dtime
import json
from pathlib import Path
import subprocess
import sys
import threading
import time

from week04.evidence import capture, pages, trade_evidence
from week04.reporting import LEDGER, read_jsonl

WEEK04 = Path(__file__).resolve().parents[1]
ENGINE = WEEK04 / "Opportunity Engine"
ACCOUNT = WEEK04 / "results" / "account"
MAX_VALIDATION_ROUND_TRIPS_PER_DAY = 2
LATEST_START = dtime(14, 40)


def validation_round_trips(day, ledger=LEDGER):
    """Distinct smoke trades that sent at least one order on `day` (YYYY-MM-DD)."""
    return sorted({row.get("candidate_id") for row in read_jsonl(ledger)
                   if str(row.get("candidate_id", "")).startswith("smoke-") and str(row.get("at", ""))[:10] == day
                   and (row.get("orders_sent") or 0) > 0})


def refusal(now, trips, account):
    """Reason not to start, or None. Pure so it can be tested."""
    if now.weekday() >= 5 or not dtime(9, 5) <= now.time().replace(tzinfo=None) <= LATEST_START:
        return "outside_validation_window"
    if len(trips) >= MAX_VALIDATION_ROUND_TRIPS_PER_DAY:
        return "daily_validation_limit_reached"
    if account is None:
        return "account_snapshot_missing"
    if account.get("open_position_count") != 0 or account.get("pending_order_count") != 0:
        return "account_not_flat"
    return None


def account_snapshot(label):
    done = subprocess.run([sys.executable, "-X", "utf8", "-m", "week04.account_snapshot", "--label", label],
                          cwd=str(WEEK04.parent), capture_output=True, text=True, encoding="utf-8", timeout=120)
    files = sorted(ACCOUNT.glob(f"account_*_{label}.json"))
    if done.returncode != 0 or not files:
        return None, None
    return files[-1], json.loads(files[-1].read_text(encoding="utf-8"))


MILESTONES = (("entry_order", "04_order_entry_dashboard", "order_entry_dashboard", "진입 주문 접수 시점의 운영 대시보드"),
              ("position_open", "07_position_open_dashboard", "position_open_dashboard", "두 레그 체결·포지션 보유 시점의 운영 대시보드"),
              ("exit_order", "08_exit_order_dashboard", "exit_order_dashboard", "청산 주문 접수 시점의 운영 대시보드"),
              ("closed", "09_exit_fill_dashboard", "exit_fill_dashboard", "청산 체결·평탄 확인 시점의 운영 대시보드"))


def milestones(rows):
    """Which steps of the round trip the ledger rows show so far."""
    reached = set()
    for row in rows:
        event, phase = row.get("event"), row.get("phase")
        if event == "order_acknowledged" and phase == "ENTERING":
            reached.add("entry_order")
        if phase == "OPEN":
            reached.add("position_open")
        if event == "order_acknowledged" and phase == "EXITING":
            reached.add("exit_order")
        if phase == "CLOSED":
            reached.add("closed")
    return reached


def watch(process, started_at, ledger=LEDGER, poll=0.5):
    """While the trade runs, screenshot the live dashboard at each step (one thread per step)."""
    done, threads = set(), []
    while True:
        finished = process.poll() is not None
        rows = [row for row in read_jsonl(ledger) if str(row.get("candidate_id", "")).startswith("smoke-")
                and str(row.get("at", "")) >= started_at]
        trade_id = rows[0]["candidate_id"] if rows else ""
        reached = milestones(rows)
        for index, (key, name, event, caption) in enumerate(MILESTONES):
            if key in reached and key not in done:
                done.add(key)
                thread = threading.Thread(target=capture.capture_dashboard, args=(name, event, caption), daemon=True,
                                          kwargs={"stamp": True, "operator_approved_demo_validation": True,
                                                  "related_trade_id": trade_id, "profile_tag": f"_{index}",
                                                  "notes": "taken while the validation trade was running"})
                thread.start()
                threads.append(thread)
        if finished:
            break
        time.sleep(poll)
    for thread in threads:
        thread.join(timeout=90)
    return sorted(done)


def main(argv=None):
    parser = argparse.ArgumentParser(description="운영자 승인 DEMO 검증 거래 1회 + 증거 수집 (전략 거래 아님)")
    parser.add_argument("--operator-approved", required=True, help="승인 근거 문구(누가·언제·어떤 범위)")
    parser.add_argument("--config", required=True)
    parser.add_argument("--hold-seconds", type=float, default=15)
    parser.add_argument("--wait-seconds", type=float, default=240)
    parser.add_argument("--max-seconds", type=float, default=180)
    args = parser.parse_args(argv)
    now = capture.now()
    day, stamp = now.date().isoformat(), now.strftime("%Y%m%d_%H%M%S")
    trips = validation_round_trips(day)
    pre_path, pre = account_snapshot(f"validation_pre_{stamp}")
    reason = refusal(now, trips, pre)
    extra = {"operator_approved_demo_validation": True, "strategy_trade": False}
    if pre_path:
        capture.capture_account(f"03_pre_trade_account_{stamp}", "pre_trade_account_check",
                                "검증 거래 직전 계좌 — 보유 0·미체결 0 확인", pre_path, **extra)
    if reason:
        print(json.dumps({"started": False, "reason": reason, "validation_round_trips_today": len(trips)},
                         ensure_ascii=False))
        return 2
    name = f"domestic_demo_validation_{stamp}"
    output = ENGINE / "results" / name
    command = [sys.executable, "-X", "utf8", str(ENGINE / "run.py"), "smoke-demo", "--demo-orders",
               "--config", str(Path(args.config).resolve()), "--env-file", str(WEEK04 / ".env"),
               "--wait-seconds", str(args.wait_seconds), "--max-seconds", str(args.max_seconds),
               "--hold-seconds", str(args.hold_seconds), "--output", str(output)]
    with (ENGINE / "results" / f"{name}.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(command, cwd=str(WEEK04.parent), stdout=log, stderr=subprocess.STDOUT)
        dashboard_steps = watch(process, now.isoformat())
        code = process.wait(timeout=60)
    try:
        summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        summary = {}
    post_path, post = account_snapshot(f"validation_post_{stamp}")
    result = {"started": True, "run_folder": name, "exit_code": code, "orders_sent": summary.get("orders_sent"),
              "success": summary.get("success"), "error": summary.get("error"),
              "dashboard_steps_captured": dashboard_steps,
              "failure_stage": summary.get("failure_stage"), "flat_verified": summary.get("flat_verified"),
              "recovery_required": summary.get("recovery_required"),
              "account_after": None if post is None else {"open_position_count": post.get("open_position_count"),
                                                         "pending_order_count": post.get("pending_order_count")}}
    trade_id = (summary.get("candidate") or {}).get("candidate_id")
    if not summary.get("orders_sent") or not trade_id:
        capture.record({"file_name": "", "captured_at": capture.now().isoformat(timespec="seconds"),
                        "instrument_a": capture.INSTRUMENT_A, "instrument_b": capture.INSTRUMENT_B,
                        "month": capture.MONTH, "event_type": "validation_attempt_no_order",
                        "source_kind": "run summary", "operator_approved_demo_validation": True,
                        "caption": "검증 거래 시도 — 사전 조건 미충족으로 주문 0건",
                        "notes": f"run {name}; error {summary.get('error')}; stage {summary.get('failure_stage')}",
                        "status": "no_order_sent"})
        print(json.dumps(result, ensure_ascii=False))
        return 2
    open_path = None
    if summary.get("position_open_snapshot"):
        open_path = ACCOUNT / f"account_{stamp}_validation_position_open.json"
        open_path.write_text(json.dumps(summary["position_open_snapshot"], ensure_ascii=False, indent=1, default=str),
                             encoding="utf-8")
    record = trade_evidence.build(trade_id, name, pre=pre_path, opened=open_path, post=post_path,
                                  approval=args.operator_approved)
    rows = pages.render(trade_id, open_snapshot_path=open_path)
    if post_path:
        capture.capture_account(f"09b_post_trade_account_{stamp}", "post_trade_account_check",
                                "검증 거래 직후 계좌 — 보유 0·미체결 0, 주문내역 반영", post_path,
                                related_trade_id=trade_id, **extra)
    result.update(trade_id=trade_id, pnl=record["pnl"], evidence=[row["file_name"] for row in rows])
    print(json.dumps(result, ensure_ascii=False, default=str))
    flat = post is not None and post.get("open_position_count") == 0 and post.get("pending_order_count") == 0
    return 0 if summary.get("success") and flat else 1


if __name__ == "__main__":
    raise SystemExit(main())
