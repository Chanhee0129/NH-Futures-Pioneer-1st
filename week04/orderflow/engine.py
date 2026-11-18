"""상태기계: 실제 KB → 1분 불균형 → 후보 → Claude 판단 → 위험 검사 → 주문 → 체결 확인 → 청산 → 계좌 대사.

브로커가 진실의 원천이다. 주문 결과가 불명확하거나 계좌가 내부 상태와 다르면 신규 진입을 영구 차단하고
(hard block) 계좌 포지션을 채택해 청산 관리만 계속한다.
"""
from __future__ import annotations

from datetime import datetime, time as dtime, timedelta
import time as _time

from .book import Book, BookError, MinuteBars, parse_kb, persistent_signal
from .config import StrategyConfig
from .llm import ENTRY_ALLOWED, POSITION_ALLOWED

NOT_SENT = {"BrokerNotSent"}
REJECTED = {"BrokerRejected"}


def _hm(text):
    return dtime.fromisoformat(text)


class Engine:
    def __init__(self, cfg: StrategyConfig, broker, decider, log, *, sleep=_time.sleep, orders_live=False):
        self.cfg, self.broker, self.decider, self.log, self.sleep = cfg, broker, decider, log, sleep
        self.orders_live = orders_live
        self.bars = MinuteBars(min_snapshots=cfg.min_snapshots_per_bar)
        self.book: Book | None = None
        self.last_trade = None
        self.stream_up = False
        self.stream_down_since = None
        self.stream_delay_s = None
        self.hard_blocks: list[str] = []
        self.position = None  # {"side","qty","entry_price","entered_at","trade_id"}
        self.entries_today = 0
        self.realized_pnl = 0.0
        self.last_exit_at = None
        self.trade_seq = 0
        self.exit_attempts = 0
        self.last_exit_try = None
        self.book_errors = 0
        self.finished = False

    # ---------- market data ----------
    def on_market(self, message: dict, received_at: datetime):
        code = message.get("header", {}).get("action_code")
        body = message.get("body", {})
        if self.stream_down_since is not None:
            self.log("stream_restored", down_since=self.stream_down_since.isoformat())
        self.stream_up, self.stream_down_since = True, None
        if code == "KA":
            self.last_trade = {"price": body.get("last_pric"), "qty": body.get("exec_qty"),
                               "exch_tm": body.get("exch_tm"), "received_at": received_at.isoformat()}
            return
        if code != "KB":
            return
        try:
            book = parse_kb(body, received_at, self.cfg.symbol)
        except BookError as exc:
            self.book_errors += 1
            if self.book_errors <= 20 or self.book_errors % 100 == 0:
                self.log("book_rejected", reason=str(exc), count=self.book_errors)
            return
        self.book = book
        self.stream_delay_s = self._delay(book)
        for bar in self.bars.add(book):
            self._on_bar(bar, received_at)

    def on_disconnect(self, at: datetime, reason: str):
        if self.stream_up or self.stream_down_since is None:
            self.stream_down_since = at
        self.stream_up = False
        self.log("stream_down", reason=reason)

    def _delay(self, book):
        tm = book.exch_tm
        if len(tm) < 6 or not tm[:6].isdigit():
            return None
        try:
            ex = book.received_at.replace(hour=int(tm[:2]), minute=int(tm[2:4]), second=int(tm[4:6]), microsecond=0)
        except ValueError:
            return None
        return round((book.received_at - ex).total_seconds(), 3)

    # ---------- clock ----------
    def step(self, now: datetime):
        for bar in self.bars.advance(now):
            self._on_bar(bar, now)
        if self.position:
            self._check_exits(now)

    def _on_bar(self, bar, now):
        self.log("bar", **bar.to_dict())
        if self.position:
            self._review_position(now)
            return
        cand = persistent_signal(self.bars.closed, self.cfg.lookback_bars, self.cfg.entry_threshold)
        if cand:
            self._try_entry(cand, now)

    # ---------- gates ----------
    def _quote_ok(self, now):
        reasons = []
        if self.book is None:
            return ["no_book"]
        age = (now - self.book.received_at).total_seconds()
        if not self.stream_up:
            reasons.append("stream_down")
        if age > self.cfg.max_quote_age_seconds:
            reasons.append(f"quote_stale:{age:.1f}s")
        if self.stream_delay_s is not None and self.stream_delay_s > 5.0:
            reasons.append(f"stream_delay:{self.stream_delay_s}s")
        if self.book.spread > self.cfg.max_spread_ticks * self.cfg.tick_size + 1e-9:
            reasons.append(f"spread_wide:{self.book.spread / self.cfg.tick_size:.1f}ticks")
        return reasons

    def _pre_gates(self, now):
        c, reasons = self.cfg, []
        t = now.time()
        if not (_hm(c.entry_start) <= t < _hm(c.entry_cutoff)):
            reasons.append("outside_entry_window")
        if self.hard_blocks:
            reasons.append("hard_block:" + ",".join(self.hard_blocks))
        if self.entries_today >= c.max_entries_per_day:
            reasons.append("max_entries_reached")
        if self.realized_pnl <= -c.max_daily_loss_krw:
            reasons.append("daily_loss_limit")
        if self.last_exit_at and (now - self.last_exit_at).total_seconds() < c.cooldown_seconds:
            reasons.append("cooldown")
        return reasons + self._quote_ok(now)

    def cost_estimate(self):
        c, b = self.cfg, self.book
        notional = b.mid * c.multiplier * c.max_contracts
        spread_cost = b.spread * c.multiplier * c.max_contracts
        fees = 2 * c.fee_rate * notional
        return {"notional_krw": round(notional), "round_trip_spread_krw": round(spread_cost),
                "round_trip_fee_krw_est": round(fees), "round_trip_total_krw": round(spread_cost + fees),
                "breakeven_ticks": round((spread_cost + fees) / c.tick_value, 2),
                "fee_rate_source": "NH 공개 HTS 요율(계좌 실제 요율 미검증)"}

    def _payload(self, now, cand=None):
        c = self.cfg
        recent = [b.to_dict() for b in self.bars.closed[-6:]]
        p = {"time_kst": now.isoformat(timespec="seconds"), "symbol": c.symbol, "name": c.name,
             "validation_status": c.validation_status,
             "book": self.book.to_dict() if self.book else None, "recent_bars": recent,
             "last_trade": self.last_trade, "tick_size": c.tick_size, "tick_value_krw": c.tick_value,
             "costs": self.cost_estimate() if self.book else None,
             "limits": {"max_contracts": c.max_contracts, "max_hold_seconds": c.max_hold_seconds,
                        "stop_loss_ticks": c.stop_loss_ticks, "flatten_time": c.flatten_time}}
        if self.position:
            pos = self.position
            mark = self.book.best_bid if pos["side"] == "LONG" else self.book.best_ask
            d = 1 if pos["side"] == "LONG" else -1
            p.update(state="IN_POSITION", allowed_decisions=list(POSITION_ALLOWED),
                     position={**{k: v for k, v in pos.items() if k != "entered_at"},
                               "held_seconds": int((now - pos["entered_at"]).total_seconds()),
                               "unrealized_ticks": round(d * (mark - pos["entry_price"]) / c.tick_size, 1)})
        else:
            p.update(state="FLAT", allowed_decisions=list(ENTRY_ALLOWED), candidate=cand.to_dict())
        return p

    # ---------- entry ----------
    def _try_entry(self, cand, now):
        self.log("signal", **cand.to_dict())
        pre = self._pre_gates(now)
        if pre:
            self.log("risk_block", stage="pre_llm", reasons=pre, candidate_side=cand.side)
            return
        self.trade_seq += 1
        tid = f"T{now:%H%M}-{self.trade_seq}"
        decision = self.decider(self._payload(now, cand))
        self.log("llm_decision", trade_id=tid, stage="entry", **decision)
        want = "ENTER_" + cand.side
        if decision["decision"] != want:
            self.log("no_trade", trade_id=tid, reason="llm:" + str(decision["decision"]))
            return
        side = "BUY" if cand.side == "LONG" else "SELL"
        checks, reasons = self._final_risk(now, side)
        self.log("risk_check", trade_id=tid, passed=not reasons, reasons=reasons, checks=checks)
        if reasons:
            return
        self.entries_today += 1
        fill = self._execute(tid, side, "entry", now)
        if fill is None:
            return
        self.position = {"side": cand.side, "qty": self.cfg.max_contracts, "entry_price": fill,
                         "entered_at": now, "trade_id": tid, "entry_imbalance": cand.mean_imbalance}
        self.exit_attempts = 0
        self.log("position_open", trade_id=tid, side=cand.side, entry_price=fill)
        self._reconcile(tid, expected=self._signed(), now=now)

    def _final_risk(self, now, side):
        c = self.cfg
        reasons = self._pre_gates(now)
        checks = {}
        if self.book is not None:
            price = self.book.best_ask if side == "BUY" else self.book.best_bid
            notional = price * c.multiplier * c.max_contracts
            checks.update(price=price, notional_krw=round(notional), cost=self.cost_estimate())
            if notional > c.max_notional_krw:
                reasons.append("notional_over_1e8")
            if c.max_contracts != 1:
                reasons.append("max_contracts_must_be_1")
        if self.position is not None:
            reasons.append("already_in_position")
        try:
            acct = self.broker.account(c.symbol)
            checks["account"] = acct
            if acct["position"] != 0:
                reasons.append("account_not_flat")
            if acct["pending"]:
                reasons.append("pending_orders_exist")
            if acct.get("other_positions"):
                reasons.append("other_symbol_positions")
            if self.book is not None:
                qty = self.broker.orderable(c.symbol, side, checks["price"])
                checks["orderable_qty"] = qty
                if qty < c.max_contracts:
                    reasons.append("orderable_qty_insufficient(margin)")
        except Exception as exc:
            reasons.append("account_query_failed:" + type(exc).__name__)
        return checks, reasons

    # ---------- execution ----------
    def _signed(self):
        if not self.position:
            return 0
        return self.position["qty"] if self.position["side"] == "LONG" else -self.position["qty"]

    def _execute(self, tid, side, purpose, now):
        """시장가 1건 전송 → 체결 확인. 체결가를 반환하고 실패 시 None. 재전송 없음."""
        qty = self.cfg.max_contracts
        self.log("order_send", trade_id=tid, purpose=purpose, side=side, qty=qty, broker=self.broker.name,
                 orders_live=self.orders_live)
        try:
            ack = self.broker.market_order(self.cfg.symbol, side, qty)
        except Exception as exc:
            kind = type(exc).__name__
            self.log("order_error", trade_id=tid, purpose=purpose, error=kind, reason=str(exc)[:80])
            if kind in NOT_SENT:
                return None
            if kind in REJECTED:
                if purpose == "entry":
                    return None
                return None
            self._block("order_status_unknown")
            self._reconcile(tid, expected=None, now=now)
            return None
        self.log("order_ack", trade_id=tid, purpose=purpose, order_id=ack["id"])
        deadline = _time.monotonic() + self.cfg.fill_confirm_seconds
        status = None
        while True:
            try:
                status = self.broker.order_status(ack["id"])
            except Exception as exc:
                status = {"found": False, "status": "query_failed:" + type(exc).__name__}
            if status.get("found") and status.get("filled") == qty and status.get("remaining") == 0:
                break
            if _time.monotonic() >= deadline:
                self.log("fill_unconfirmed", trade_id=tid, purpose=purpose, order_id=ack["id"], status=status)
                self._block("fill_unconfirmed")
                self._reconcile(tid, expected=None, now=now)
                return None
            self.sleep(1.0)
        price = status.get("fill_price")
        if price is None:
            acct = self.broker.account(self.cfg.symbol)
            price = acct.get("avg_price") or (self.book.mid if self.book else None)
            status["fill_price_source"] = "account_avg_or_mid"
        self.log("fill", trade_id=tid, purpose=purpose, order_id=ack["id"], side=side, qty=qty,
                 price=price, status=status)
        return price

    def _reconcile(self, tid, expected, now):
        try:
            acct = self.broker.account(self.cfg.symbol)
        except Exception as exc:
            self.log("reconcile", trade_id=tid, ok=False, error=type(exc).__name__)
            self._block("account_query_failed")
            return False
        ok = expected is not None and acct["position"] == expected and acct["pending"] == 0
        self.log("reconcile", trade_id=tid, ok=ok, expected=expected, account=acct)
        if not ok:
            if expected is not None:
                self._block("account_mismatch")
            # 브로커 포지션 채택: 남은 포지션은 청산 관리 대상으로 둔다.
            pos = acct["position"]
            if pos == 0:
                self.position = None
            elif self._signed() != pos:
                self.position = {"side": "LONG" if pos > 0 else "SHORT", "qty": abs(pos),
                                 "entry_price": acct.get("avg_price") or (self.book.mid if self.book else 0.0),
                                 "entered_at": now, "trade_id": tid, "adopted_from_account": True}
                self.log("position_adopted", **{k: v for k, v in self.position.items() if k != "entered_at"})
        return ok

    def _block(self, reason):
        if reason not in self.hard_blocks:
            self.hard_blocks.append(reason)
            self.log("hard_block", reason=reason, note="신규 진입 영구 차단. 수동 확인 필요")

    # ---------- position management ----------
    def _review_position(self, now):
        if not self.position or self._quote_ok(now):
            return
        decision = self.decider(self._payload(now))
        self.log("llm_decision", trade_id=self.position["trade_id"], stage="position", **decision)
        if decision["decision"] == "EXIT":
            self._exit("llm_exit", now)

    def _check_exits(self, now):
        c, pos = self.cfg, self.position
        reason = None
        if now.time() >= _hm(c.flatten_time):
            reason = "forced_flatten_time"
        elif (now - pos["entered_at"]).total_seconds() >= c.max_hold_seconds:
            reason = "max_hold_10min"
        elif not self.stream_up and self.stream_down_since and \
                (now - self.stream_down_since).total_seconds() >= c.stream_down_flatten_seconds:
            reason = "stream_down_flatten"
        elif self.book and (now - self.book.received_at).total_seconds() <= c.max_quote_age_seconds:
            stop = c.stop_loss_ticks * c.tick_size
            if pos["side"] == "LONG" and self.book.best_bid <= pos["entry_price"] - stop + 1e-9:
                reason = "stop_loss"
            elif pos["side"] == "SHORT" and self.book.best_ask >= pos["entry_price"] + stop - 1e-9:
                reason = "stop_loss"
        if reason:
            self._exit(reason, now)

    def _exit(self, reason, now):
        pos = self.position
        if pos is None:
            return
        if self.last_exit_try and (now - self.last_exit_try).total_seconds() < 5:
            return
        self.last_exit_try = now
        self.exit_attempts += 1
        if self.exit_attempts > 5:
            self._block("exit_failed_manual_intervention")
            return
        tid = pos["trade_id"]
        self.log("exit_trigger", trade_id=tid, reason=reason, attempt=self.exit_attempts)
        side = "SELL" if pos["side"] == "LONG" else "BUY"
        fill = self._execute(tid, side, "exit:" + reason, now)
        if fill is None:
            return  # 다음 step에서 재평가(불명확 응답이면 계좌 대사 후 채택된 포지션 기준)
        d = 1 if pos["side"] == "LONG" else -1
        gross = d * (fill - pos["entry_price"]) * self.cfg.multiplier * pos["qty"]
        fees = self.cfg.fee_rate * self.cfg.multiplier * pos["qty"] * (fill + pos["entry_price"])
        self.realized_pnl += gross - fees
        self.log("position_closed", trade_id=tid, reason=reason, entry_price=pos["entry_price"], exit_price=fill,
                 pnl_ticks=round(d * (fill - pos["entry_price"]) / self.cfg.tick_size, 1),
                 gross_krw=round(gross), fee_krw_est=round(fees), net_krw_est=round(gross - fees),
                 day_realized_krw_est=round(self.realized_pnl))
        self.position = None
        self.last_exit_at = now
        self._reconcile(tid, expected=0, now=now)

    def shutdown(self, now):
        """종료: 포지션·미체결 0 확인. 포지션이 남아 있으면 청산을 시도한다."""
        if self.position:
            self.last_exit_try = None
            self._exit("shutdown_flatten", now)
        try:
            acct = self.broker.account(self.cfg.symbol)
        except Exception as exc:
            acct = {"error": type(exc).__name__}
        flat = acct.get("position") == 0 and acct.get("pending") == 0 and not acct.get("other_positions")
        self.log("final_reconcile", flat=flat, account=acct, entries=self.entries_today,
                 day_realized_krw_est=round(self.realized_pnl), hard_blocks=self.hard_blocks)
        self.finished = True
        return flat
