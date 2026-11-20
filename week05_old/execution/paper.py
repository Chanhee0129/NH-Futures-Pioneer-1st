"""Simulate fills locally against live quotes for one scheduled session."""

from datetime import datetime, timezone

from week05_old.execution.nh import NHMarketData
from week05_old.models import finite


class PaperBroker(NHMarketData):
    synthetic = True

    def __init__(self, client, *, clock=None):
        super().__init__(client)
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)
        self.current_quote = lambda: None
        self._positions = {}
        self._orders = {}

    def snapshot(self, symbol, owned_order=None):
        return {"position": self._positions.get(symbol, 0), "foreign_orders": False}

    def submit(self, symbol, side, quantity, price, decision_id):
        if quantity != 1 or side not in ("LONG", "SHORT") or not finite(price) or price <= 0:
            raise ValueError("INVALID_PAPER_ORDER")

        order_id = f"paper-{decision_id}"
        if order_id in self._orders:
            return {"order_id": order_id}

        quote = self.current_quote()
        if quote is None or quote.symbol != symbol or not quote.valid(self.clock()):
            return {"rejected": True}
        marketable = quote.ask <= price if side == "LONG" else quote.bid >= price
        position = self._positions.get(symbol, 0) + (1 if side == "LONG" else -1) * quantity
        if not marketable or abs(position) > 1:
            return {"rejected": True}

        # Use the protection limit as the conservative simulated fill price.
        self._orders[order_id] = {
            "status": "FILLED",
            "filled": quantity,
            "remaining": 0,
            "average_price": price,
        }
        self._positions[symbol] = position
        return {"order_id": order_id}

    def order(self, order_id):
        return self._orders[order_id].copy()

    def cancel(self, order_id, symbol, side, remaining, price):
        raise ValueError("PAPER_ORDERS_HAVE_NO_PENDING_REMAINDER")
