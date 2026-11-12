"""Bundle everything known about one DEMO trade into results/evidence/trades/<trade_id>/trade.json.

Sources: the executor ledger (order intents / acknowledgements / reconciliations), the
run folder of the trade (candidate, quotes), and read-only account snapshots taken
before, during and after it. Nothing is estimated except fees (rate x notional), and
that is labelled. Offline: no network.

    python -X utf8 -m week04.evidence.trade_evidence --trade-id smoke-... --run domestic_demo_smoke_20261112_dec \
        --pre <account json> --post <account json> [--open <account json>]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from week04.reporting import ENGINE_RESULTS, LEDGER, mask_id, read_jsonl

WEEK04 = Path(__file__).resolve().parents[1]
TRADES = WEEK04 / "results" / "evidence" / "trades"
MULTIPLIER = {"A116C000": 10.0, "A056C000": 50_000.0}
FEE_RATE = {"A116C000": 8.5e-05, "A056C000": 1.45e-05}


def classify(trade_id):
    """Category of a ledger trade. Order-path smoke trades are never strategy trades."""
    validation = str(trade_id).startswith("smoke-")
    return {"trade_category": "validation" if validation else "strategy",
            "strategy_trade": not validation, "operator_approved_demo_validation": validation,
            "counts_for_strategy_performance": not validation, "counts_for_execution_evidence": True}


def _load(path):
    if not path:
        return None
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    data["_file"] = Path(path).name
    return data


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _quotes_at(run_dir, stamp):
    """Last recorded pair snapshot at or before `stamp` (ISO time) in the trade's run folder."""
    best = None
    path = Path(run_dir) / "observations.jsonl"
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("observed_at", "") <= stamp:
                best = row
            else:
                break
    if best is None:
        return None
    return {"observed_at": best["observed_at"],
            **{leg["symbol"]: {key: leg.get(key) for key in ("close", "bid", "ask", "bid_qty", "ask_qty", "bar_end")}
               for leg in (best.get("naver") or {}, best.get("index") or {}) if leg.get("symbol")}}


def build(trade_id, run_name, *, pre=None, opened=None, post=None, approval=None, ledger=LEDGER):
    events = [row for row in read_jsonl(ledger) if row.get("candidate_id") == trade_id]
    if not events:
        raise SystemExit(f"거래 {trade_id}의 원장 기록이 없습니다.")
    run_dir = ENGINE_RESULTS / run_name
    final = next(row for row in reversed(events) if row.get("orders"))
    pre_snapshot, open_snapshot, post_snapshot = _load(pre), _load(opened), _load(post)
    history = {row.get("order_id_masked"): row for row in (post_snapshot or {}).get("order_history", [])}
    acks, intents, pending = {}, [], None
    for row in events:
        if row.get("event") == "order_intent":
            pending = {"at": row["at"], **(row.get("intent") or {})}
            intents.append(pending)
        elif row.get("event") == "order_acknowledged" and pending is not None:
            acks[mask_id(row.get("order_id"))] = {"ack_at": row["at"], **pending}
    orders, gross, fees, priced = [], 0.0, 0.0, True
    for order in final["orders"]:
        masked = mask_id(order.get("id"))
        account = history.get(masked, {})
        price = _number(account.get("fill_price"))
        multiplier = MULTIPLIER.get(order["symbol"])
        orders.append({"scope": order.get("scope"), "symbol": order["symbol"], "side": order["side"],
                       "order_type": "시장가(ord_tp_cd 2)", "quantity": order["quantity"], "filled": order["filled"],
                       "remaining": order["remaining"], "order_id_masked": masked,
                       "requested_at": (acks.get(masked) or {}).get("at"),
                       "acknowledged_at": (acks.get(masked) or {}).get("ack_at"),
                       "exchange_filled_time": account.get("exchange_filled_time"), "fill_price": price,
                       "price_source": account.get("price_source"),
                       "fill_source": "account order-history" if account else "not found in account snapshot"})
        if price is None or multiplier is None:
            priced = False
            continue
        notional = order["filled"] * multiplier * price
        gross += notional if order["side"] == "SELL" else -notional
        fees += notional * FEE_RATE.get(order["symbol"], 0.0)

    def cash(snapshot, key="ord_psb_tot_amt"):
        return None if snapshot is None else _number((snapshot.get("deposit") or {}).get(key))

    before, after = cash(pre_snapshot), cash(post_snapshot)
    fee_before, fee_after = cash(pre_snapshot, "fee"), cash(post_snapshot, "fee")
    summary = {}
    if (run_dir / "summary.json").exists():
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    candidate = summary.get("candidate") or {}
    entry_time = next((row["at"] for row in events if row.get("event") == "order_intent"), None)
    opened_at = next((row["at"] for row in events if row.get("phase") == "OPEN"), None)
    closed_at = next((row["at"] for row in events if row.get("phase") == "CLOSED"), None)
    fills = sorted((o["exchange_filled_time"] for o in orders if o["exchange_filled_time"]))
    record = {
        "trade_id": trade_id, **classify(trade_id), "date": events[0]["at"][:10], "run_folder": run_name,
        "approval": approval,
        "instruments": {"leg_a": "A116C000 삼성전자 주식선물 2026-12", "leg_b": "A056C000 미니코스피200 선물 2026-12"},
        "direction": candidate.get("direction"), "sizing": candidate.get("sizing"),
        "candidate_created_at": candidate.get("created_at"), "beta": summary.get("beta"),
        "entry_requested_at": entry_time, "position_open_confirmed_at": opened_at, "closed_at": closed_at,
        "first_fill_time": fills[0] if fills else None, "last_fill_time": fills[-1] if fills else None,
        "hold_seconds_requested": summary.get("hold_seconds"),
        "final_phase": final.get("phase"), "exit_reason": final.get("reason"),
        "flat_verified": final.get("flat_verified"), "recovery_required": final.get("recovery_required"),
        "orders_sent": final.get("orders_sent"), "fills_observed": final.get("fills_observed"),
        "orders": orders,
        "timeline": [{"at": row["at"], "event": row.get("event"), "phase": row.get("phase"),
                      "reason": row.get("reason"), "positions_match": row.get("positions_match")} for row in events],
        "quotes_before_entry": _quotes_at(run_dir, entry_time) if entry_time else None,
        "pnl": {"gross_krw": round(gross, 2) if priced else None,
                "fees_estimated_krw": round(fees, 2) if priced else None,
                "net_computed_krw": round(gross - fees, 2) if priced else None,
                "basis": "계좌 주문내역의 체결가 × 수량 × 승수, 수수료는 공개 요율 추정",
                "account_cash_before_krw": before, "account_cash_after_krw": after,
                "account_cash_change_krw": None if before is None or after is None else after - before,
                "account_fee_before_krw": fee_before, "account_fee_after_krw": fee_after,
                "account_fee_change_krw": None if fee_before is None or fee_after is None else fee_after - fee_before,
                "executor_net_pnl_krw": final.get("net_pnl_krw")},
        "account_snapshots": {
            "pre": None if pre_snapshot is None else {
                "file": pre_snapshot["_file"], "taken_at": pre_snapshot.get("taken_at"),
                "open_position_count": pre_snapshot.get("open_position_count"),
                "pending_order_count": pre_snapshot.get("pending_order_count")},
            "position_open": None if open_snapshot is None else {
                "file": open_snapshot["_file"], "taken_at": open_snapshot.get("taken_at"),
                "positions": open_snapshot.get("positions"),
                "pending_order_count": open_snapshot.get("pending_order_count")},
            "post": None if post_snapshot is None else {
                "file": post_snapshot["_file"], "taken_at": post_snapshot.get("taken_at"),
                "open_position_count": post_snapshot.get("open_position_count"),
                "pending_order_count": post_snapshot.get("pending_order_count"),
                "order_history_count": post_snapshot.get("order_history_count")}},
    }
    pnl = record["pnl"]
    if pnl["net_computed_krw"] is not None and pnl["account_cash_change_krw"] is not None:
        pnl["account_minus_computed_krw"] = round(pnl["account_cash_change_krw"] - pnl["net_computed_krw"], 2)
        pnl["reconciled"] = abs(pnl["account_minus_computed_krw"]) < 1.0
    out = TRADES / trade_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "trade.json").write_text(json.dumps(record, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description="DEMO 거래 1건의 증거 묶음 생성(오프라인)")
    parser.add_argument("--trade-id", required=True)
    parser.add_argument("--run", required=True, help="Opportunity Engine/results 아래 실행 폴더 이름")
    parser.add_argument("--pre")
    parser.add_argument("--open", dest="opened")
    parser.add_argument("--post")
    parser.add_argument("--approval", help="승인 근거를 적은 한 줄")
    args = parser.parse_args(argv)
    record = build(args.trade_id, args.run, pre=args.pre, opened=args.opened, post=args.post,
                   approval=args.approval)
    print(json.dumps({key: record[key] for key in ("trade_id", "trade_category", "orders_sent", "flat_verified")}
                     | {"pnl": record["pnl"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
