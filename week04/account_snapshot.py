"""Read-only NH domestic DEMO account snapshot: today's order history, positions, deposit.

Sends no order and no cancel (the broker client is created with orders disabled).
Order numbers are hashed; account numbers and credentials are never written.

    python -X utf8 -m week04.account_snapshot --label after_smoke
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys

WEEK04 = Path(__file__).resolve().parent
ENGINE = WEEK04 / "Opportunity Engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

KST = timezone(timedelta(hours=9))
ORDER_FIELDS = ("symbol", "side", "quantity", "filled", "remaining", "cancelled", "status", "kind", "date",
                "avg_price", "fill_price", "price_source", "exchange_received_time", "exchange_filled_time",
                "average_field_usage")


def mask(value):
    return None if value in (None, "") else "ord_" + hashlib.sha256(str(value).encode()).hexdigest()[:10]


def snapshot(env_file):
    from opportunity.demo_broker import DemoPairBroker
    broker = DemoPairBroker(env_file=env_file, orders_enabled=False)
    taken_at = datetime.now(KST).isoformat()
    orders = [{"order_id_masked": mask(row.get("id")), "original_id_masked": mask(row.get("original_id")),
               **{key: row.get(key) for key in ORDER_FIELDS}} for row in broker.orders()]
    positions = broker.positions()
    deposit = broker.deposit()
    return {"taken_at": taken_at, "environment": "DEMO", "orders_sent": 0, "cancels_sent": 0,
            "requests_attempted": broker.requests_attempted,
            "order_history": orders, "order_history_count": len(orders),
            "pending_order_count": sum(1 for row in orders if (row.get("remaining") or 0) > 0),
            "positions": positions, "open_position_count": len(positions),
            "deposit": {key: deposit.get(key) for key in ("business_date", "ord_psb_tot_amt", "ord_psb_csh_amt",
                                                          "fee", "dps_csh_amt")}}


def main(argv=None):
    parser = argparse.ArgumentParser(description="국내 DEMO 계좌 스냅샷(읽기 전용)")
    parser.add_argument("--label", required=True, help="파일 이름에 붙일 구분어")
    parser.add_argument("--env-file", default=str(WEEK04 / ".env"))
    parser.add_argument("--out", default=str(WEEK04 / "results" / "account"))
    args = parser.parse_args(argv)
    result = snapshot(args.env_file)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S")
    path = out / f"account_{stamp}_{args.label}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"file": str(path), "order_history_count": result["order_history_count"],
                      "pending_order_count": result["pending_order_count"],
                      "open_position_count": result["open_position_count"], "deposit": result["deposit"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
