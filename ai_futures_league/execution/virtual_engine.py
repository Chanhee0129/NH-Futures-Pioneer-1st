"""Virtual Execution Engine: independent virtual accounts filled against real market data.

Replay (5-minute bars, no bid/ask):
  * MARKET orders created at decision time T fill at the OPEN of the first bar starting >= T, plus
    `replay_slippage_ticks_per_side` adverse ticks (+ half of the assumed spread is folded into that tick).
  * LIMIT orders fill only if a later bar trades THROUGH the limit (strictly beyond), before expiry.
  * Stops: if a bar opens beyond the stop, fill at the open (gap) minus slippage; else if the bar range touches the
    stop, fill at the stop minus slippage. If stop and take-profit are both inside one bar, the STOP is assumed first.
  * Take-profit fills at the take-profit price only if the bar trades at least one tick beyond it.
  * The entry bar is also checked for the stop (conservative: unknown intra-bar path).
Live (quotes): MARKET buys fill at ask, sells at bid; stops trigger on the executable side (bid for long exits).
"""
from __future__ import annotations

from dataclasses import dataclass

from ..league.accounts import PendingOrder, Position, VirtualAccount
from ..market_data.specs import Spec


@dataclass
class Fill:
    agent: str
    kind: str          # ENTRY | EXIT
    product: str
    price: float
    time: str
    reason: str


class VirtualEngine:
    def __init__(self, accounts: dict[str, VirtualAccount], specs: dict[str, Spec], cfg: dict, mode: str,
                 on_event=None):
        self.accounts, self.specs, self.cfg, self.mode = accounts, specs, cfg, mode
        self.fee = cfg["costs"]["commission_usd_per_side"]
        self.slip_ticks = cfg["costs"]["replay_slippage_ticks_per_side"] if mode == "REPLAY" else cfg["costs"]["live_slippage_ticks_per_side"]
        self.on_event = on_event or (lambda ev: None)
        self.counters: dict[str, int] = {}
        self.marks: dict[str, float] = {}

    def _next(self, key: str) -> int:
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    def submit_entry(self, agent: str, intent: dict, *, decision_id: str, created_at: str, expires_at: str,
                     generation: int) -> PendingOrder:
        acct = self.accounts[agent]
        n = self._next("ord-" + agent)
        o = PendingOrder(order_id=f"ORD-V-{generation:03d}-{agent}-{n}", decision_id=decision_id,
                         product=intent["product"], contract=intent["contract"], side=intent["side"], qty=1,
                         entry_type=intent["entry_type"], limit_price=intent.get("limit_price"),
                         stop_loss=intent["stop_loss"], take_profit=intent.get("take_profit"), created_at=created_at,
                         expires_at=expires_at)
        acct.pending.append(o)
        self.on_event({"type": "ORDER_SUBMITTED", "agent": agent, "order_id": o.order_id, "state": "SUBMITTED",
                       "product": o.product, "contract": o.contract, "side": o.side, "entry_type": o.entry_type,
                       "limit_price": o.limit_price, "decision_id": decision_id, "venue": "VIRTUAL"})
        return o

    def submit_close(self, agent: str, *, decision_id: str | None, created_at: str, reason: str, generation: int):
        acct = self.accounts[agent]
        if not acct.position or any(p.purpose == "CLOSE" for p in acct.pending):
            return None
        n = self._next("ord-" + agent)
        p = acct.position
        o = PendingOrder(order_id=f"ORD-V-{generation:03d}-{agent}-{n}", decision_id=decision_id or reason,
                         product=p.product, contract=p.contract, side="SHORT" if p.side == "LONG" else "LONG", qty=1,
                         entry_type="MARKET", limit_price=None, stop_loss=0.0, take_profit=None, created_at=created_at,
                         expires_at="", purpose="CLOSE")
        o.state = reason
        acct.pending.append(o)
        p.status = "EXIT_PENDING"
        self.on_event({"type": "ORDER_SUBMITTED", "agent": agent, "order_id": o.order_id, "state": "SUBMITTED",
                       "product": o.product, "side": o.side, "purpose": "CLOSE", "reason": reason, "venue": "VIRTUAL"})
        return o

    def cancel_expired_entries(self, now_iso: str, reason="EXPIRED") -> list[PendingOrder]:
        out = []
        for agent, acct in self.accounts.items():
            for o in list(acct.pending):
                if o.purpose == "ENTRY" and o.expires_at and o.expires_at <= now_iso:
                    acct.pending.remove(o)
                    out.append(o)
                    self.on_event({"type": "ORDER_CANCELLED", "agent": agent, "order_id": o.order_id, "state": "CANCELLED",
                                   "product": o.product, "reason": reason, "decision_id": o.decision_id, "venue": "VIRTUAL"})
        return out

    # ------------------------------------------------------------------ replay bars
    def _slip(self, spec: Spec, price: float, side_buy: bool) -> float:
        return spec.round_to_tick(price + (1 if side_buy else -1) * self.slip_ticks * spec.tick_size)

    def process_bar(self, product: str, bar: dict, bar_time: str) -> list[dict]:
        """bar: {"open","high","low","close"}; bar_time: ISO KST of bar start. Returns closed-trade dicts."""
        spec = self.specs[product]
        o_, h, l = float(bar["open"]), float(bar["high"]), float(bar["low"])
        closed = []
        for agent, acct in self.accounts.items():
            # 1) pending orders for this product
            for od in list(acct.pending):
                if od.product != product:
                    continue
                if od.purpose == "ENTRY":
                    if od.expires_at and bar_time >= od.expires_at:
                        continue                         # cancel_expired_entries handles it
                    price = None
                    if od.entry_type == "MARKET":
                        price = self._slip(spec, o_, od.side == "LONG")
                    elif od.side == "LONG" and l < od.limit_price:
                        price = min(od.limit_price, o_)
                    elif od.side == "SHORT" and h > od.limit_price:
                        price = max(od.limit_price, o_)
                    if price is None:
                        continue
                    acct.pending.remove(od)
                    n = self._next("trd-" + agent)
                    gen = od.order_id.split("-")[2]
                    pos = Position(product, od.contract, od.side, 1, price, bar_time, od.stop_loss, od.take_profit,
                                   self.fee, od.decision_id, f"TRD-{gen}-{agent}-{n}")
                    acct.open(pos)
                    self.on_event({"type": "FILL", "agent": agent, "order_id": od.order_id, "state": "FILLED",
                                   "kind": "ENTRY", "trade_id": pos.trade_id, "product": product,
                                   "contract": od.contract, "side": od.side, "price": price, "time": bar_time,
                                   "fee_usd": self.fee, "venue": "VIRTUAL", "decision_id": od.decision_id})
                elif od.purpose == "CLOSE" and acct.position and acct.position.product == product:
                    acct.pending.remove(od)
                    price = self._slip(spec, o_, acct.position.side == "SHORT")
                    closed.append(self._close(agent, acct, spec, price, bar_time, od.state, od.order_id))
            # 2) stop / take-profit for an open position (includes the entry bar)
            p = acct.position
            if p is None or p.product != product:
                continue
            exit_price, reason = None, None
            if p.side == "LONG":
                if o_ <= p.stop_loss:
                    exit_price, reason = self._slip(spec, o_, False), "STOP_GAP"
                elif l <= p.stop_loss:
                    exit_price, reason = self._slip(spec, p.stop_loss, False), "STOP"
                elif p.take_profit is not None and h >= p.take_profit + spec.tick_size - 1e-9:
                    exit_price, reason = p.take_profit, "TAKE_PROFIT"
            else:
                if o_ >= p.stop_loss:
                    exit_price, reason = self._slip(spec, o_, True), "STOP_GAP"
                elif h >= p.stop_loss:
                    exit_price, reason = self._slip(spec, p.stop_loss, True), "STOP"
                elif p.take_profit is not None and l <= p.take_profit - spec.tick_size + 1e-9:
                    exit_price, reason = p.take_profit, "TAKE_PROFIT"
            if exit_price is not None:
                for od in [x for x in acct.pending if x.purpose == "CLOSE"]:
                    acct.pending.remove(od)
                closed.append(self._close(agent, acct, spec, exit_price, bar_time, reason, None))
        self.marks[product] = float(bar["close"])
        return closed

    # ------------------------------------------------------------------ live quotes
    def process_quote(self, product: str, bid: float, ask: float, now_iso: str) -> list[dict]:
        spec = self.specs[product]
        closed = []
        for agent, acct in self.accounts.items():
            for od in list(acct.pending):
                if od.product != product:
                    continue
                if od.purpose == "ENTRY":
                    if od.expires_at and now_iso >= od.expires_at:
                        continue
                    px = None
                    if od.entry_type == "MARKET":
                        px = ask if od.side == "LONG" else bid
                    elif od.side == "LONG" and ask <= od.limit_price:
                        px = od.limit_price
                    elif od.side == "SHORT" and bid >= od.limit_price:
                        px = od.limit_price
                    if px is None:
                        continue
                    acct.pending.remove(od)
                    n = self._next("trd-" + agent)
                    gen = od.order_id.split("-")[2]
                    pos = Position(product, od.contract, od.side, 1, px, now_iso, od.stop_loss, od.take_profit, self.fee,
                                   od.decision_id, f"TRD-{gen}-{agent}-{n}")
                    acct.open(pos)
                    self.on_event({"type": "FILL", "agent": agent, "order_id": od.order_id, "state": "FILLED",
                                   "kind": "ENTRY", "trade_id": pos.trade_id, "product": product, "contract": od.contract,
                                   "side": od.side, "price": px, "time": now_iso, "fee_usd": self.fee, "venue": "VIRTUAL",
                                   "decision_id": od.decision_id})
                elif od.purpose == "CLOSE" and acct.position and acct.position.product == product:
                    acct.pending.remove(od)
                    px = bid if acct.position.side == "LONG" else ask
                    closed.append(self._close(agent, acct, spec, px, now_iso, od.state, od.order_id))
            p = acct.position
            if p is None or p.product != product:
                continue
            exit_px, reason = None, None
            if p.side == "LONG":
                if bid <= p.stop_loss:
                    exit_px, reason = bid, "STOP"
                elif p.take_profit is not None and bid >= p.take_profit:
                    exit_px, reason = bid, "TAKE_PROFIT"
            else:
                if ask >= p.stop_loss:
                    exit_px, reason = ask, "STOP"
                elif p.take_profit is not None and ask <= p.take_profit:
                    exit_px, reason = ask, "TAKE_PROFIT"
            if exit_px is not None:
                for od in [x for x in acct.pending if x.purpose == "CLOSE"]:
                    acct.pending.remove(od)
                closed.append(self._close(agent, acct, spec, exit_px, now_iso, reason, None))
        self.marks[product] = (bid + ask) / 2
        return closed

    def _close(self, agent, acct: VirtualAccount, spec: Spec, price: float, t: str, reason: str, order_id):
        p = acct.position
        res = acct.close(spec, price, self.fee)
        trade = {"type": "TRADE_CLOSED", "agent": agent, "trade_id": p.trade_id, "order_id": order_id,
                 "decision_id": p.decision_id, "product": p.product, "contract": p.contract, "side": p.side,
                 "qty": p.qty, "entry_price": p.entry_price, "entry_time": p.entry_time, "exit_price": price,
                 "exit_time": t, "stop_loss": p.stop_loss, "take_profit": p.take_profit, "exit_reason": reason,
                 **res, "venue": "VIRTUAL"}
        self.on_event(trade)
        return trade

    def mark_all(self) -> dict:
        out = {}
        for agent, acct in self.accounts.items():
            p = acct.position
            mark = self.marks.get(p.product) if p else None
            eq = acct.equity(self.specs[p.product] if p else None, mark)
            acct.update_drawdown(eq)
            out[agent] = {"equity": eq, "unrealized": round(eq - acct.cash_usd, 6)}
        return out
