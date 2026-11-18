"""엔진이 사용하는 최소 브로커 인터페이스.

account(symbol) -> {"position": 부호 있는 수량, "avg_price": float|None, "pending": int}
orderable(symbol, side, price) -> int
market_order(symbol, side, qty) -> {"id": str}
order_status(order_id) -> {"found": bool, "filled": int, "remaining": int, "fill_price": float|None, "status": str}
"""
from __future__ import annotations

import itertools


class FakeBroker:
    """테스트 전용 가상 체결. 최신 호가의 반대편(매수=매도1호가)에서 즉시 전량 체결한다."""

    name = "FAKE"

    def __init__(self, quote_source):
        self.quote = quote_source  # () -> Book
        self.position = 0
        self.avg_price = None
        self.orders = {}
        self.ids = itertools.count(1)
        self.sent = []

    def account(self, symbol):
        return {"position": self.position, "avg_price": self.avg_price, "pending": 0}

    def orderable(self, symbol, side, price):
        return 10

    def market_order(self, symbol, side, qty):
        book = self.quote()
        price = book.best_ask if side == "BUY" else book.best_bid
        oid = f"F{next(self.ids):06d}"
        signed = qty if side == "BUY" else -qty
        new = self.position + signed
        if new == 0:
            self.avg_price = None
        elif self.position == 0:
            self.avg_price = price
        self.position = new
        self.orders[oid] = {"found": True, "filled": qty, "remaining": 0, "fill_price": price, "status": "filled"}
        self.sent.append({"id": oid, "side": side, "qty": qty, "price": price})
        return {"id": oid}

    def order_status(self, order_id):
        return self.orders.get(order_id, {"found": False, "filled": 0, "remaining": 0,
                                          "fill_price": None, "status": "unknown"})


class NHExecution:
    """OrderflowBroker(NH 국내 DEMO) 래퍼. 시장가 FAS 1계약만. 실패 응답은 재전송하지 않는다."""

    name = "NH_DEMO"

    def __init__(self, broker):
        self.broker = broker

    def account(self, symbol):
        positions = self.broker.positions()
        orders = self.broker.orders()
        pos, avg = 0, None
        for row in positions:
            if row["symbol"] == symbol and row["quantity"] > 0:
                pos += row["quantity"] if row["side"] == "BUY" else -row["quantity"]
                avg = float(row["avg_price"]) if row.get("avg_price") else avg
        other = [r for r in positions if r["symbol"] != symbol and r["quantity"] > 0]
        pending = sum(1 for o in orders if o["kind"] == "1" and o["remaining"] > 0)
        return {"position": pos, "avg_price": avg, "pending": pending, "other_positions": len(other)}

    def orderable(self, symbol, side, price):
        return self.broker.orderable(symbol, side, price)

    def market_order(self, symbol, side, qty):
        ack = self.broker.send_order(symbol, side, qty)
        return {"id": ack["id"]}

    def order_status(self, order_id):
        for row in self.broker.orders():
            if row["id"] == order_id:
                price = row.get("fill_price") or row.get("execution_price")
                return {"found": True, "filled": row["filled"], "remaining": row["remaining"],
                        "fill_price": float(price) if price else None, "status": row["status"],
                        "exchange_filled_time": row.get("exchange_filled_time")}
        return {"found": False, "filled": 0, "remaining": 0, "fill_price": None, "status": "not_found"}
