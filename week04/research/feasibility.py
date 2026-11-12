"""Instrument feasibility table for every leg of the candidate pairs.

Sources, all read-only: the board scan (futures_board.csv), /domestic/product-detail
(tick value, multiplier, hours, margin) and the DEMO account's orderable quantity per
symbol and side. No order or cancel is sent (the broker client has orders disabled).

    python -X utf8 -m week04.research.feasibility
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

from .adaptive_report import OUT, board
from .nh_readonly import NHReadOnly, ReadOnlyError
from .universe_pairs import BOARD_REJECTS, PAIRS

WEEK04 = Path(__file__).resolve().parents[1]
ENGINE = WEEK04 / "Opportunity Engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))
KST = timezone(timedelta(hours=9))
DETAIL_NAMES = {"01": "코스피200선물", "05": "미니 코스피200선물", "06": "코스닥150선물", "08": "KRX300선물"}
HEADER = ["checked_at", "symbol", "name", "used_in_pairs", "exchange", "contract_month", "last_trading_day",
          "trading_hours", "trading_hours_source", "multiplier", "tick", "tick_value_krw", "tick_bps", "last", "bid",
          "ask", "quoted_spread_ticks", "quoted_spread_bps", "bid_qty", "ask_qty", "volume", "traded_value_krw",
          "open_interest", "contract_notional_krw", "initial_margin_rate", "maintenance_margin_rate",
          "initial_margin_per_contract_krw", "margin_source", "demo_orderable_buy", "demo_orderable_sell",
          "demo_orderable_status", "listed_on_nh_board", "feasibility_problem"]


def _number(value):
    try:
        return float(str(value).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None


def collect(symbols, board_rows, env_file=None):
    """Product detail (one request) and orderable quantity (two account reads per symbol)."""
    from opportunity.demo_broker import DemoPairBroker
    detail = {}
    try:
        for row in NHReadOnly(env_file).rows("/trade/v1/domestic/product-detail", {}):
            detail[str(row.get("occurs1_dtl_cd_ko_nm", "")).strip()] = {
                key.replace("occurs1_", ""): value for key, value in row.items()}
    except ReadOnlyError as exc:
        detail = {"error": exc.category}
    broker = DemoPairBroker(env_file=env_file or str(WEEK04 / ".env"), orders_enabled=False)
    orderable = {}
    for symbol in symbols:
        price = _number((board_rows.get(symbol) or {}).get("last"))
        entry = {"price_used": price}
        if not price:
            entry["status"] = "no_board_price"
        else:
            try:
                entry.update(buy=broker.orderable(symbol, "BUY", price), sell=broker.orderable(symbol, "SELL", price),
                             status="ok")
            except Exception as exc:        # fixed category only
                entry["status"] = "failed:" + str(getattr(exc, "args", ["error"])[0])[:40]
        orderable[symbol] = entry
    return {"checked_at": datetime.now(KST).isoformat(timespec="seconds"), "environment": "DEMO",
            "orders_sent": 0, "requests": broker.requests_attempted, "product_detail": detail, "orderable": orderable}


def table(board_rows, collected):
    usage = {}
    for key, pair in PAIRS.items():
        for leg in (pair["a"], pair["b"]):
            usage.setdefault(leg.order_symbol, []).append(key)
    for key, item in BOARD_REJECTS.items():
        for symbol in item["legs"]:
            usage.setdefault(symbol, []).append(key)
    detail, orderable = collected.get("product_detail", {}), collected.get("orderable", {})
    rows = []
    for symbol, pairs in sorted(usage.items()):
        b = board_rows.get(symbol)
        if b is None:
            rows.append([collected.get("checked_at"), symbol, None, ";".join(pairs)] + [None] * 27 + [False, "NH 시세판에 없음"])
            continue
        info = detail.get(DETAIL_NAMES.get(b["product_code"], ""), {}) if isinstance(detail, dict) else {}
        last, tick, multiplier = _number(b["last"]), _number(b["tick"]), _number(b["multiplier"])
        account = orderable.get(symbol, {})
        margin, margin_source = _number(info.get("ctr_init_mrgn")), "NH product-detail" if info else None
        if margin is None and account.get("buy"):
            margin, margin_source = 100_000_000 / account["buy"], "예수금 1억원 / DEMO 주문가능수량(추정)"
        problems = []
        if not _number(b["volume"]):
            problems.append("당일 거래량 0")
        if _number(b["quoted_spread_ticks"]) and _number(b["quoted_spread_ticks"]) > 5:
            problems.append(f"호가폭 {b['quoted_spread_ticks']}틱")
        if last and multiplier and last * multiplier > 100_000_000:
            problems.append("1계약 명목이 총명목 한도 1억원 초과")
        if account.get("status") not in (None, "ok"):
            problems.append("DEMO 주문가능수량 조회 실패")
        rows.append([collected.get("checked_at"), symbol, b["name"], ";".join(pairs), "KRX", b["contract_month"],
                     b["last_trading_day"],
                     info.get("cd_val_inf_4") or ("09:00~15:45" if b["kind"] == "stock" else None),
                     "NH product-detail" if info.get("cd_val_inf_4") else "KRX 규정(NH 응답에 없음)",
                     multiplier, tick, None if not (tick and multiplier) else tick * multiplier, _number(b["tick_bps"]),
                     last, _number(b["bid"]), _number(b["ask"]), _number(b["quoted_spread_ticks"]),
                     _number(b["quoted_spread_bps"]), _number(b["bid_qty"]), _number(b["ask_qty"]),
                     _number(b["volume"]), _number(b["traded_value_krw"]), _number(b["open_interest"]),
                     _number(b["contract_notional_krw"]), _number(info.get("init_mrgn")), _number(info.get("mtn_mrgn")),
                     margin, margin_source, account.get("buy"), account.get("sell"), account.get("status", "not_checked"),
                     True, "; ".join(problems) or None])
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description="후보 상품 실행 가능성 표(읽기 전용 조회)")
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument("--offline", action="store_true", help="저장된 demo_feasibility.json만 사용")
    args = parser.parse_args(argv)
    out = Path(args.out)
    board_rows = board(out / "futures_board.csv")
    symbols = sorted({leg.order_symbol for pair in PAIRS.values() for leg in (pair["a"], pair["b"])}
                     | {s for item in BOARD_REJECTS.values() for s in item["legs"]})
    store = out / "demo_feasibility.json"
    if args.offline:
        collected = json.loads(store.read_text(encoding="utf-8"))
    else:
        collected = collect(symbols, board_rows)
        store.write_text(json.dumps(collected, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    rows = table(board_rows, collected)
    with (out / "instrument_feasibility.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(HEADER)
        writer.writerows(rows)
    print(json.dumps({"instruments": len(rows), "account_requests": collected.get("requests"),
                      "orderable": {k: (v.get("buy"), v.get("sell"), v.get("status")) for k, v in collected["orderable"].items()}},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
