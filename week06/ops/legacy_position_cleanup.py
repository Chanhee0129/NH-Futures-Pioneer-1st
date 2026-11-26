"""LEGACY_POSITION_CLEANUP: Week06 시작 전 NH DEMO 계좌에 남아 있던 MGCZ26 잔고 정리(사용자 승인 2026-11-26).

Week06 전략 거래가 아니며 결과는 Week06 성과·통계에 포함하지 않는다.

* NH DEMO 호스트 전용(DemoBroker._check_demo). 실거래 경로 없음.
* week06 엔진과 같은 실행 잠금(results/trading/MGCZ26/engine.lock)을 잡아 동시에 실행되지 않게 한다.
* 1계약 시장가 청산 주문을 하나 보내고, 계좌 조회로 체결과 잔고 감소를 확인한 뒤에만 다음 주문을 보낸다.
* 거부·응답 불명확·예상 밖 잔고·미체결 잔존 시 즉시 중단한다. 같은 주문을 재전송하거나 자동 취소하지 않는다.
* 원본 기록(주문번호 포함)은 results/explorer/runtime/(git 제외), 마스킹 요약은 results/explorer/20261126/.

python -X utf8 week06/ops/legacy_position_cleanup.py --expect-long 45
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
import time

WEEK06 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEEK06.parent))

from week06.trading.locks import exclusive_run  # noqa: E402
from week06.trading.nh import SYMBOL, DemoBroker  # noqa: E402

UTC = timezone.utc
KST = timezone(timedelta(hours=9))


def now():
    return datetime.now(UTC)


def mask(order_id):
    text = str(order_id or "")
    return ("••" + text[-4:]) if len(text) > 4 else text


class Log:
    def __init__(self, raw_path: Path):
        self.raw_path = raw_path
        raw_path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, kind, **fields):
        row = {"time_utc": now().isoformat(), "kind": kind, **fields}
        with self.raw_path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        print(json.dumps({k: (mask(v) if k == "order_id" else v) for k, v in row.items()},
                         ensure_ascii=False, default=str), flush=True)


def active(snapshot):
    return [o for o in snapshot["orders"] if o["symbol"] == SYMBOL and (o["remaining"] or o["status"] == "UNKNOWN")]


def fresh_quote(broker, seconds=45):
    broker.start_stream()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        q = broker.get_quote()
        if q and q.get("book_received_at") and q.get("observed_at"):
            book_age = (now() - datetime.fromisoformat(q["book_received_at"])).total_seconds()
            trade_age = (now() - datetime.fromisoformat(q["observed_at"])).total_seconds()
            if book_age <= 15 and trade_age <= 30:
                return q, round(book_age, 2), round(trade_age, 2)
        time.sleep(1)
    return None, None, None


def write_summary(summary, snap, status):
    summary.update(status=status, final_position=snap["position"], final_active_orders=len(active(snap)),
                   finished_at=now().isoformat(), contracts_closed=len(summary["orders"]))
    prices = [o["average_price"] for o in summary["orders"] if o["average_price"]]
    cost = next((float(r["occurs1_avg_pric"]) for r in summary.get("before_open_interest", []) if r.get("occurs1_avg_pric")), None)
    summary["average_exit_price"] = round(sum(prices) / len(prices), 4) if prices else None
    summary["estimated_realized_usd_vs_avg_cost"] = (round(sum((p - cost) * 10 for p in prices), 2)
                                                    if prices and cost else None)
    summary["note"] = "Week06 전략 거래 아님. Week06 성과·거래 통계 제외. 체결가와 NH 평균단가 기준 추정, 수수료 미포함."
    out = WEEK06 / "results/explorer/20261126/legacy_position_cleanup.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return out


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--expect-long", type=int, required=True, help="정리 대상 LONG 수량(조회값과 다르면 중단)")
    cli.add_argument("--fill-timeout", type=float, default=30.0)
    args = cli.parse_args(argv)
    stamp = now().astimezone(KST).strftime("%Y%m%d_%H%M%S")
    log = Log(WEEK06 / "results/explorer/runtime" / f"legacy_cleanup_{stamp}.jsonl")
    summary = {"record_type": "LEGACY_POSITION_CLEANUP", "symbol": SYMBOL, "environment": "NH_DEMO",
               "approved_by_user": "2026-11-26 KST", "excluded_from_week06_statistics": True,
               "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "orders": []}
    with exclusive_run(WEEK06 / "results/trading/MGCZ26/engine.lock"):
        broker = DemoBroker(WEEK06, enable_orders=True, emit=lambda *a, **k: None)
        broker.authenticate()
        summary["account_tag"] = broker.account_tag  # 키 해시 앞 16자(엔진 소유 확인 값과 동일 방식)
        rows = [r for r in broker._pages("open-interest", {}) if str(r.get("occurs1_sym") or "").strip() == SYMBOL]
        summary["before_open_interest"] = [{k: r.get(k) for k in (
            "occurs1_trd_tp", "occurs1_opint_qty", "occurs1_cls_psb_qty", "occurs1_avg_pric", "occurs1_last_pric",
            "occurs1_pl_amt", "occurs1_td_opint_qty", "occurs1_pd_buy_opint_qty")} for r in rows]
        snap = broker.snapshot(SYMBOL)
        log("BEFORE", position=snap["position"], active_orders=len(active(snap)))
        if snap["position"] != args.expect_long:
            log("STOP", reason="POSITION_DIFFERS_FROM_APPROVED", expected=args.expect_long)
            return 2 if write_summary(summary, snap, "STOPPED_POSITION_DIFFERS") else 2
        if active(snap):
            log("STOP", reason="ACTIVE_ORDERS_PRESENT")
            write_summary(summary, snap, "STOPPED_ACTIVE_ORDERS")
            return 2
        quote, book_age, trade_age = fresh_quote(broker)
        if quote is None:
            log("STOP", reason="NO_FRESH_MARKET_DATA")
            write_summary(summary, snap, "STOPPED_MARKET_NOT_CONFIRMED")
            return 2
        log("MARKET_OK", bid=quote.get("bid"), ask=quote.get("ask"), last=quote.get("last"),
            book_age_s=book_age, trade_age_s=trade_age)
        summary["market_check"] = {"bid": quote.get("bid"), "ask": quote.get("ask"), "book_age_s": book_age,
                                   "trade_age_s": trade_age}
        position, known, status = snap["position"], {o["order_id"] for o in snap["orders"]}, "FLAT"
        while position > 0:
            sent_at = now()
            try:
                ack = broker.market("SHORT", closing=True)
            except Exception as exc:
                ack = {"outcome": "UNKNOWN", "order_id": None, "code": type(exc).__name__}
            log("ORDER_SENT", outcome=ack.get("outcome"), order_id=ack.get("order_id"), code=ack.get("code"),
                position_before=position)
            if ack.get("outcome") == "REJECTED":
                log("STOP", reason="ORDER_REJECTED", code=ack.get("code"))
                status = "STOPPED_REJECTED"
                break
            expected, resolved, deadline = position - 1, None, time.monotonic() + args.fill_timeout
            while time.monotonic() < deadline:
                time.sleep(1.0)
                try:
                    snap = broker.snapshot(SYMBOL)
                except Exception as exc:
                    log("SNAPSHOT_RETRY", error=type(exc).__name__)
                    continue
                if snap["position"] < expected:
                    resolved = "UNEXPECTED_POSITION"
                    break
                if snap["position"] == expected and not active(snap):
                    resolved = "FILLED"
                    break
            if resolved != "FILLED":
                log("STOP", reason=resolved or "FILL_NOT_CONFIRMED_WITHIN_TIMEOUT", position=snap["position"],
                    active_orders=len(active(snap)))
                status = "STOPPED_" + (resolved or "FILL_NOT_CONFIRMED")
                break
            new = [o for o in snap["orders"] if o["symbol"] == SYMBOL and o["order_id"] not in known]
            fill = next((o for o in snap["orders"] if o["order_id"] == ack.get("order_id")), None) or (
                new[0] if len(new) == 1 else None)
            known |= {o["order_id"] for o in snap["orders"]}
            summary["orders"].append({"n": len(summary["orders"]) + 1, "order_id": mask(ack.get("order_id")),
                                      "ack_outcome": ack.get("outcome"), "sent_at": sent_at.isoformat(),
                                      "confirmed_at": now().isoformat(),
                                      "average_price": (fill or {}).get("average_price"),
                                      "position_after": snap["position"]})
            log("FILL_CONFIRMED", order_id=ack.get("order_id"), average_price=(fill or {}).get("average_price"),
                position_after=snap["position"])
            position = snap["position"]
        final = broker.snapshot(SYMBOL)
        broker.stop_stream()
        if status == "FLAT" and (final["position"] != 0 or active(final)):
            status = "STOPPED_FINAL_CHECK_FAILED"
        out = write_summary(summary, final, status)
        log("DONE", status=status, final_position=final["position"], final_active_orders=len(active(final)),
            summary=out.as_posix())
        return 0 if status == "FLAT" else 2


if __name__ == "__main__":
    raise SystemExit(main())
