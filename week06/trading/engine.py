"""한 계약 모의 주문의 영속 상태와 체결 확인을 관리한다."""
from __future__ import annotations

from contextlib import suppress
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import os
from pathlib import Path
from threading import RLock
from zoneinfo import ZoneInfo

from .risk import (ENTRY_START_KST, HOLD_TIME, LAST_ENTRY_KST, SESSION_END_KST,
                   exit_levels, exit_reason, latest_entry_at, risk_ticks)

UTC = timezone.utc
KST = ZoneInfo("Asia/Seoul")
TERMINAL = {"FILLED", "CANCELLED", "REJECTED"}
STATUSES = {"ACCEPTED", "PARTIAL", "FILLED", "CANCELLED", "REJECTED", "UNKNOWN"}
QUOTE_MAX_AGE = timedelta(seconds=15)
# 이미 체결가에 반영된 슬리피지를 다시 빼지 않고, 수수료는 편도 $2로 가정한다.
ROUND_TRIP_FEE_USD = Decimal("4")


class ExecutionError(RuntimeError):
    pass


def moment(value):
    result = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(result, datetime) or result.tzinfo is None or result.utcoffset() is None:
        raise ExecutionError("시간은 시간대가 있는 값이어야 합니다.")
    return result.astimezone(UTC)


def positive(value):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def next_boundary(value):
    value = moment(value)
    return value.replace(minute=value.minute - value.minute % 5, second=0, microsecond=0) + timedelta(minutes=5)


class JsonStore:
    """같은 파일의 중복 실행을 막고 JSON과 상태 로그를 디스크에 확정한다."""

    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._mutex = RLock()
        self._closed = False
        self._lock = self.path.with_suffix(self.path.suffix + ".lock").open("a+b")
        self._lock.seek(0, os.SEEK_END)
        if self._lock.tell() == 0:
            self._lock.write(b"0")
            self._lock.flush()
        self._lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self._lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._lock.close()
            raise ExecutionError("같은 거래 상태 파일을 다른 실행이 사용 중입니다.") from None
        try:
            self._state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
            if not isinstance(self._state, dict):
                raise ExecutionError("거래 상태 파일 형식이 올바르지 않습니다.")
            self._claims = set(self._state.get("_claimed_ids", []))
        except BaseException:
            self.close()
            raise

    def load(self):
        with self._mutex:
            return json.loads(json.dumps(self._state, allow_nan=False))

    def save(self, state):
        with self._mutex:
            document = dict(state)
            self._claims.update(document.get("_claimed_ids", []))
            document["_claimed_ids"] = sorted(self._claims)
            temporary = self.path.with_suffix(self.path.suffix + ".tmp")
            try:
                with temporary.open("w", encoding="utf-8", newline="\n") as stream:
                    json.dump(document, stream, ensure_ascii=False, indent=2, allow_nan=False)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)
            self._state = document

    def event(self, kind, payload=None, **fields):
        with self._mutex:
            entry = {"status": kind, **(payload or {}), **fields}
            with (self.path.parent / "events.jsonl").open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())

    def claim(self, decision_id):
        with self._mutex:
            if decision_id in self._claims:
                return False
            self._claims.add(decision_id)
            self.save(self._state)
            return True

    def close(self):
        if self._closed:
            return
        self._closed = True
        with suppress(OSError):
            self._lock.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self._lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._lock.fileno(), fcntl.LOCK_UN)
        self._lock.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class TradingEngine:
    def __init__(self, broker, store, *, symbol="MGCZ26", model_hash: str,
                 enable_orders: bool, start_at, end_at, emit=None, clock=None, poll_interval=5):
        self.broker, self.store, self.symbol = broker, store, symbol
        self.model_hash, self.enable_orders, self.emit = str(model_hash), bool(enable_orders), emit
        self.start_at, self.end_at = moment(start_at), moment(end_at)
        if self.start_at >= self.end_at or not self.model_hash or symbol != "MGCZ26":
            raise ExecutionError("모의 거래 종목·모델·실행 시간을 확인하세요.")
        self.clock = clock or getattr(broker, "clock", None) or (lambda: datetime.now(UTC))
        self.poll_interval = max(0.0, float(poll_interval))
        self._last_snapshot = None
        self._snapshot = None
        self._write_forbidden = False
        self._risk_book_issue = None
        self.state = store.load()
        self._write_forbidden = bool(self.state.get("write_forbidden", False))
        if self.state and self.state.get("symbol") != symbol:
            raise ExecutionError("저장된 상태와 거래 종목이 다릅니다.")
        if not self.state:
            self.state = {"schema": 1, "symbol": symbol, "model_hash": self.model_hash,
                          "account_tag": getattr(broker, "account_tag", None), "phase": "BOOTSTRAP",
                          "position": 0, "pending": None, "halted": False, "account_verified": False,
                          "owned_order_ids": [], "exit_due": None, "entry_price": None,
                          "entry_filled_at": None, "entry_signal": None, "exit_attempts": 0,
                          "next_signal_after": self.start_at.isoformat(), "last_consumed_decision_at": None,
                          "shutdown_requested": False, "write_forbidden": False}
        self.state["account_verified"] = False
        if self.state.get("model_hash") != self.model_hash:
            self.state["model_hash_mismatch"] = True
            if not self.state.get("halted"):
                self.state.update(halted=True, halt_reason="MODEL_HASH_MISMATCH")
        tag = getattr(broker, "account_tag", None)
        if tag and self.state.get("account_tag") and tag != self.state["account_tag"]:
            self.state.update(halted=True, halt_reason="ACCOUNT_TAG_MISMATCH")
            self._write_forbidden = True
            self.state["write_forbidden"] = True
        if not self.state.get("position") and not self.state.get("pending") and not self.state.get("halted"):
            self.state["shutdown_requested"] = False
            self.state.pop("shutdown_reason", None)
        self.store.save(self.state)

    @property
    def complete(self):
        return (self.state.get("account_verified") is True and self.state.get("position") == 0
                and self.state.get("pending") is None and not self.state.get("halted")
                and not self._write_forbidden)

    def _event(self, status, now, **fields):
        if status in {"STALE_QUOTE", "QUOTE_UNAVAILABLE", "RISK_ENTRY_BOOK_UNAVAILABLE"}:
            fields = {**getattr(self, "_entry_quote_details", {}), **fields}
        self.state["last_status"] = status
        self.store.save(self.state)
        self.store.event(status, {"time_utc": moment(now).isoformat(), "phase": self.state["phase"],
                                  "position": self.state["position"], **fields})
        if self.emit:
            self.emit(status, moment(now), **fields)
        return status

    def _halt(self, status, now, *, forbid_writes=False):
        self.state.update(halted=True, halt_reason=status, phase="UNKNOWN")
        self._write_forbidden |= forbid_writes
        self.state["write_forbidden"] = self._write_forbidden
        return self._event(status, now)

    def _ack(self, ack):
        if not isinstance(ack, dict):
            return "UNKNOWN", None
        outcome = str(ack.get("outcome", "")).upper()
        order_id = str(ack.get("order_id") or "").strip()
        if outcome == "UNKNOWN":
            return "UNKNOWN", order_id or None
        if outcome == "REJECTED" or (not outcome and ack.get("rejected") is True):
            return "REJECTED", None
        if outcome in ("", "ACK") and order_id and set(order_id) != {"0"}:
            return "ACK", order_id
        return "UNKNOWN", order_id or None

    def _position(self, snapshot):
        position = snapshot.get("position")
        if type(position) is not int or position not in (-1, 0, 1):
            raise ExecutionError("예상 범위 밖 계좌 포지션입니다.")
        return position

    def _read_snapshot(self, now, force=False):
        if (not force and self._last_snapshot is not None
                and (now - self._last_snapshot).total_seconds() < self.poll_interval):
            return self._snapshot, None
        try:
            snapshot = self.broker.snapshot(self.symbol)
            self._position(snapshot)
            if not isinstance(snapshot.get("orders"), list):
                raise ExecutionError("주문 상태 목록이 없습니다.")
            tag = snapshot.get("account_tag") or getattr(self.broker, "account_tag", None)
            if tag and self.state.get("account_tag") and tag != self.state["account_tag"]:
                self.state["account_verified"] = False
                return None, self._halt("ACCOUNT_TAG_MISMATCH", now, forbid_writes=True)
            if tag and not self.state.get("account_tag"):
                self.state["account_tag"] = tag
            self.state["account_verified"] = True
            self._snapshot, self._last_snapshot = snapshot, now
            return snapshot, None
        except ExecutionError:
            self.state["account_verified"] = False
            return None, self._halt("ACCOUNT_STATE_INVALID", now, forbid_writes=True)
        except Exception:
            self.state["account_verified"] = False
            return None, self._event("SNAPSHOT_UNAVAILABLE", now)

    def _order(self, value):
        if not isinstance(value, dict) or value.get("symbol") != self.symbol:
            raise ExecutionError("주문 종목을 확인할 수 없습니다.")
        quantity, filled, remaining = value.get("quantity"), value.get("filled"), value.get("remaining")
        if (type(quantity) is not int or quantity != 1 or type(filled) is not int or type(remaining) is not int
                or filled not in (0, 1) or remaining not in (0, 1) or filled + remaining > quantity
                or value.get("side") not in ("LONG", "SHORT") or value.get("status") not in STATUSES):
            raise ExecutionError("주문 수량·체결 상태를 확인할 수 없습니다.")
        if value["status"] == "FILLED" and (filled != 1 or remaining != 0):
            raise ExecutionError("완전체결 상태와 수량이 일치하지 않습니다.")
        if value["status"] in TERMINAL and remaining != 0:
            raise ExecutionError("종료된 주문에 미체결 잔량이 남아 있습니다.")
        return value

    def _set_flat(self, now):
        self.state.update(position=0, pending=None, phase="FLAT_READY", exit_due=None,
                          next_signal_after=next_boundary(now).isoformat(), entry_price=None,
                          entry_filled_at=None, entry_signal=None, exit_attempts=0,
                          risk_exit=None, exit_recorded_at=None)
        self._risk_book_issue = None

    def _trade(self, now, exit_price, reason):
        signal = self.state.get("entry_signal")
        if not signal:
            return
        # 체결 기록 도중 재시작해도 같은 날짜와 거래 ID에 기록한다.
        if not self.state.get("exit_recorded_at"):
            self.state["exit_recorded_at"] = now.isoformat()
            self.store.save(self.state)
        recorded = moment(self.state["exit_recorded_at"])
        entry = positive(self.state.get("entry_price"))
        exit_price = positive(exit_price)
        sign = 1 if signal["side"] == "LONG" else -1
        gross = float(sign * (Decimal(str(exit_price)) - Decimal(str(entry))) * 10) if (
            entry is not None and exit_price is not None) else None
        trade_id = str(signal["decision_id"])
        destination = self.store.path.parent / recorded.astimezone(KST).strftime("%Y%m%d")
        destination.mkdir(parents=True, exist_ok=True)
        path = destination / "trades.csv"
        row = {"trade_id": trade_id, "symbol": self.symbol, "side": signal["side"], "quantity": 1,
               "decision_at": signal["decision_at"], "entry_filled_at": self.state.get("entry_filled_at"),
               "entry_price": entry, "exit_due": self.state.get("exit_due"),
               "exit_filled_at": recorded.isoformat(), "exit_price": exit_price,
               "reason": reason, "gross_pnl_usd": gross, "net_pnl_usd": None}
        self.state["last_trade"] = row
        if path.exists():
            with path.open(encoding="utf-8-sig", newline="") as stream:
                if any(old.get("trade_id") == trade_id for old in csv.DictReader(stream)):
                    return
        empty = not path.exists() or path.stat().st_size == 0
        with path.open("a", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(row))
            if empty:
                writer.writeheader()
            writer.writerow(row)
            stream.flush()
            os.fsync(stream.fileno())

    def _day_net(self, now):
        # 체결 원장을 매번 읽어 오전/야간 실행과 재시작 사이에도 같은 예산을 사용한다.
        day = now.astimezone(KST).date()
        path = self.store.path.parent / day.strftime("%Y%m%d") / "trades.csv"
        try:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                rows = csv.DictReader(stream, strict=True)
                if not {"trade_id", "symbol", "exit_filled_at", "gross_pnl_usd"}.issubset(rows.fieldnames or ()):
                    return None
                days_net, seen = Decimal(0), set()
                for row in rows:
                    gross = Decimal(row["gross_pnl_usd"])
                    if (not row["trade_id"] or row["trade_id"] in seen or row["symbol"] != self.symbol
                            or not gross.is_finite()
                            or moment(row["exit_filled_at"]).astimezone(KST).date() != day):
                        return None
                    seen.add(row["trade_id"])
                    days_net += gross - ROUND_TRIP_FEE_USD
                return days_net
        except FileNotFoundError:
            return Decimal(0)
        except (OSError, csv.Error, UnicodeError, ValueError, TypeError, InvalidOperation, ExecutionError):
            return None

    def _cancel(self, order, now):
        pending = self.state["pending"]
        if pending.get("cancel_sent"):
            return self._event("CANCEL_PENDING_CONFIRMATION", now)
        if (not self.enable_orders or self._write_forbidden
                or self.state.get("halted") and self.state.get("halt_reason") != "MODEL_HASH_MISMATCH"):
            return self._event("CANCEL_REQUIRES_ATTENTION", now)
        pending["cancel_sent"] = True
        self._event("CANCEL_REQUEST_DURABLE", now, order_id=order["order_id"])
        try:
            ack = self.broker.cancel(order)
            outcome = "ACK" if isinstance(ack, dict) and ack.get("outcome") == "ACK" else self._ack(ack)[0]
        except Exception:
            outcome = "UNKNOWN"
        if outcome == "UNKNOWN":
            return self._halt("CANCEL_STATE_UNKNOWN", now)
        return self._event("CANCEL_REQUESTED" if outcome == "ACK" else "CANCEL_REJECTED", now)

    def _reconcile(self, snapshot, now):
        position = self._position(snapshot)
        if any(not isinstance(row, dict) for row in snapshot["orders"]):
            return self._halt("ORDER_STATE_UNKNOWN", now, forbid_writes=True)
        orders = [row for row in snapshot["orders"] if row.get("symbol") == self.symbol]
        pending = self.state["pending"]
        owned = {pending["order_id"]} if pending and pending.get("order_id") else set()
        for row in orders:
            if row.get("status") == "UNKNOWN" or row.get("remaining", 0):
                if str(row.get("order_id")) not in owned:
                    return self._halt("FOREIGN_ACTIVE_ORDER", now, forbid_writes=True)
        if not pending:
            if position != self.state["position"]:
                if self.state["position"] and position == 0:
                    self._trade(now, None, "MANUAL_CLOSE")
                    self._set_flat(now)
                    return self._event("MANUAL_CLOSED", now)
                return self._halt("POSITION_MISMATCH", now, forbid_writes=True)
            self.state["phase"] = "HOLDING" if position else "FLAT_READY"
            return None
        order_id = pending.get("order_id")
        if not order_id:
            return self._halt("ORDER_STATE_UNKNOWN", now)
        matches = [row for row in orders if str(row.get("order_id")) == order_id]
        age = (now - moment(pending["submitted_at"])).total_seconds()
        if len(matches) != 1:
            if len(matches) > 1 or age > 30:
                return self._halt("ORDER_STATE_UNKNOWN", now)
            return self._event("WAITING_ORDER_VISIBILITY", now, order_id=order_id)
        try:
            order = self._order(matches[0])
        except ExecutionError:
            return self._halt("ORDER_STATE_UNKNOWN", now)
        if (order["side"] != pending["side"] or order["filled"] < pending.get("filled", 0)
                or order["status"] == "UNKNOWN"):
            return self._halt("ORDER_STATE_UNKNOWN", now)
        if pending.get("manual_flat") and order["filled"]:
            return self._halt("MANUAL_CLOSE_EXIT_RACE", now, forbid_writes=True)
        if pending["closing"] and position == 0 and order["filled"] == 0 and self.state["position"]:
            pending["manual_flat"] = True
            self._trade(now, None, "MANUAL_CLOSE_WITH_EXIT_PENDING")
            self.state["position"] = 0
            self._event("MANUAL_CLOSE_EXIT_PENDING", now)
        delta = order["filled"] - pending.get("filled", 0)
        expected = self.state["position"] + (1 if pending["side"] == "LONG" else -1) * delta
        if position != expected:
            if age > 30:
                return self._halt("FILL_POSITION_MISMATCH", now, forbid_writes=True)
            return self._event("WAITING_ACCOUNT_ORDER_SYNC", now)
        if delta:
            if pending["closing"]:
                reason = pending.get("reason") or "TIME_EXIT"
                self._trade(now, order.get("average_price"), reason)
                day_net = self._day_net(now)
                details = {"reason": reason, "trade": self.state.get("last_trade"),
                           "day_net_estimate_usd": str(day_net) if day_net is not None else None}
            else:
                self.state.update(entry_price=positive(order.get("average_price")),
                                  entry_filled_at=now.isoformat())
                side = pending["side"]
                plan = (self.state.get("entry_signal") or {}).get("risk_plan")
                levels = exit_levels(plan, side, self.state["entry_price"])
                details = {"risk_plan": plan, "stop_price": str(levels[0]) if levels else None,
                           "target_price": str(levels[1]) if levels else None}
            self.state["position"] = expected
            pending["filled"] = order["filled"]
            self._event("EXIT_FILL_RECONCILED" if pending["closing"] else "ENTRY_FILL_RECONCILED", now,
                        average_price=positive(order.get("average_price")), **details)
        terminal = order["status"] in TERMINAL and order["remaining"] == 0
        if terminal:
            self.state["pending"] = None
            if pending["closing"]:
                if self.state["position"] == 0:
                    self._set_flat(now)
                    return self._event("EXIT_FILLED" if order["filled"] else "MANUAL_CLOSED", now)
                self.state["phase"] = "HOLDING"
                return self._event("EXIT_NOT_FILLED", now)
            if self.state["position"]:
                self.state["phase"] = "HOLDING"
                return self._event("ENTRY_FILLED", now)
            self._set_flat(now)
            return self._event("ENTRY_NOT_FILLED", now)
        if age > 30:
            return self._halt("ORDER_STATE_UNKNOWN", now)
        if order["remaining"] and (pending.get("manual_flat") or self.state.get("shutdown_requested") or age >= 10):
            return self._cancel(order, now)
        return self._event("WAITING_FOR_FILL", now)

    def _signal_time(self, signal, now):
        try:
            decision = moment(signal["decision_at"])
            generated = moment(signal["generated_at"])
            bar = moment(signal["bar_start"])
            probability = float(signal["probability_up"])
            if (decision.second or decision.microsecond or decision.minute % 5 or decision - bar != timedelta(minutes=5)
                    or not isinstance(signal.get("decision_id"), str) or not signal["decision_id"]
                    or signal.get("model_hash") != self.model_hash
                    or not math.isfinite(probability) or not 0 <= probability <= 1
                    or signal.get("side") != ("LONG" if probability >= .5 else "SHORT")):
                raise ValueError()
            if generated < decision or generated > now or decision > now:
                return None, "FUTURE_SIGNAL"
            return decision, None
        except (ValueError, KeyError, TypeError, ExecutionError):
            return None, "INVALID_SIGNAL"

    def _consume(self, signal, decision):
        last = self.state.get("last_consumed_decision_at")
        if last and decision <= moment(last):
            return False
        self.state["last_consumed_decision_at"] = decision.isoformat()
        key = hashlib.sha256((self.symbol + "|" + self.model_hash + "|" + decision.isoformat()
                              + "|" + str(signal["decision_id"])).encode()).hexdigest()
        return self.store.claim(key)

    def _book_prices(self, quote, now):
        if not isinstance(quote, dict) or quote.get("connected") is not True or quote.get("symbol") != self.symbol:
            return None
        try:
            received = moment(quote.get("book_received_at"))
        except (ValueError, TypeError, ExecutionError):
            return None
        bid, ask = positive(quote.get("bid")), positive(quote.get("ask"))
        if bid is None or ask is None or bid >= ask or not timedelta(0) <= now - received <= QUOTE_MAX_AGE:
            return None
        return bid, ask, received

    def _time_exit_due(self, now):
        return (self.state.get("shutdown_requested") or now >= self.end_at
                or now >= moment(self.state["exit_due"]))

    def watch_risk(self, now):
        """메모리의 최우선호가만 읽고 최초 청산 발동을 저장한다."""
        if (not self.state["position"] or self.state["pending"] or self.state.get("risk_exit")
                or self.state.get("halted") or self._time_exit_due(moment(now))):
            return False
        plan = (self.state.get("entry_signal") or {}).get("risk_plan")
        side = "LONG" if self.state["position"] > 0 else "SHORT"
        entry = self.state.get("entry_price")
        levels = exit_levels(plan, side, entry)
        try:
            quote = self.broker.get_quote()
        except Exception:
            quote = None
        now = moment(self.clock())
        if self._time_exit_due(now):
            return False
        book = self._book_prices(quote, now)
        filled_at = self.state.get("entry_filled_at")
        issue = None
        if levels is None:
            issue = "RISK_EXIT_LEVELS_UNAVAILABLE"
        elif book is None or (filled_at and book[2] < moment(filled_at)):
            issue = "RISK_EXIT_BOOK_UNAVAILABLE"
        if issue:
            if issue != self._risk_book_issue:
                self._risk_book_issue = issue
                self._event(issue, now, exit_due=self.state["exit_due"])
            return False
        if self._risk_book_issue:
            self._risk_book_issue = None
            self._event("RISK_EXIT_MONITOR_READY", now)
        bid, ask, received = book
        trigger_price = bid if side == "LONG" else ask
        reason = exit_reason(plan, side, entry, trigger_price)
        if not reason:
            return False
        trigger = {"reason": reason, "trigger_price": trigger_price, "book_received_at": received.isoformat(),
                   "triggered_at": now.isoformat(), "side": side, "entry_price": entry,
                   "stop_price": str(levels[0]), "target_price": str(levels[1])}
        self.state["risk_exit"] = trigger
        self._event("RISK_EXIT_TRIGGERED", now, **trigger)
        return True

    def _entry_guard(self, signal, decision, now):
        # 시세를 먼저 복사하고 현재 시각을 읽는다. 조회·파일 저장 중 갱신된 시세를
        # 과거에 캡처한 검사 시각과 비교해 미래 시세로 오인하지 않게 한다.
        try:
            quote = self.broker.get_quote()
        except Exception:
            quote = None
        now = moment(self.clock())
        self._entry_quote_details = {"checked_at": now.isoformat()}
        if isinstance(quote, dict):
            self._entry_quote_details.update(
                quote_observed_at=quote.get("observed_at"),
                quote_received_at=quote.get("received_at"),
                book_received_at=quote.get("book_received_at"),
                quote_connected=quote.get("connected"))
        local = decision.astimezone(KST)
        clock = local.time()
        if (local.weekday() >= 5 or not ENTRY_START_KST <= clock <= LAST_ENTRY_KST
                or decision < self.start_at or now >= self.end_at
                or decision > latest_entry_at(self.end_at)
                or decision < moment(self.state["next_signal_after"])):
            return "OUTSIDE_ENTRY_WINDOW"
        if now < decision or now - decision > timedelta(seconds=15):
            return "STALE_SIGNAL"
        try:
            observed, received = moment(quote["observed_at"]), moment(quote["received_at"])
            self._entry_quote_details.update(
                quote_observed_age_seconds=(now - observed).total_seconds(),
                quote_received_age_seconds=(now - received).total_seconds())
            if (quote.get("connected") is not True or quote.get("symbol") != self.symbol
                    or positive(quote.get("last")) is None or observed > now or received > now
                    or now - observed > QUOTE_MAX_AGE or now - received > QUOTE_MAX_AGE):
                return "STALE_QUOTE"
        except Exception:
            return "QUOTE_UNAVAILABLE"
        if self._book_prices(quote, now) is None:
            return "RISK_ENTRY_BOOK_UNAVAILABLE"
        return None

    def _submit(self, side, now, *, closing, signal=None, reason=None):
        if not self.enable_orders:
            return self._event("ORDERS_DISABLED", now)
        if self._write_forbidden or not self.state["account_verified"]:
            return self._event("OWNERSHIP_NOT_VERIFIED", now)
        actual = moment(self.clock())
        if not closing:
            decision = moment(signal["decision_at"])
            problem = self._entry_guard(signal, decision, actual)
            if problem:
                return self._event(problem, actual)
            risk_plan = signal.get("risk_plan")
            risk_fields = {"risk_plan": risk_plan, "decision_at": decision.isoformat()}
            if risk_ticks(risk_plan) is None:
                return self._event("RISK_PLAN_UNAVAILABLE", actual, decision_at=decision.isoformat())
            end_of_day = datetime.combine(decision.astimezone(KST).date(), SESSION_END_KST, KST).astimezone(UTC)
            self.state.update(entry_signal=dict(signal), exit_due=min(decision + HOLD_TIME,
                                                                     self.end_at, end_of_day).isoformat(),
                              exit_attempts=0)
        else:
            if self.state.get("exit_attempts", 0) >= 3:
                return self._halt("EXIT_RETRY_LIMIT_ATTENTION", actual)
            self.state["exit_attempts"] = self.state.get("exit_attempts", 0) + 1
        pending = {"order_id": None, "side": side, "quantity": 1, "filled": 0,
                   "closing": closing, "submitted_at": actual.isoformat(), "cancel_sent": False,
                   "reason": reason, "attempt": self.state.get("exit_attempts", 0),
                   "decision_id": (signal["decision_id"] if signal else
                                   f"exit:{(self.state.get('entry_signal') or {}).get('decision_id')}:{self.state.get('exit_attempts', 0)}")}
        self.state.update(pending=pending, phase="EXIT_PENDING" if closing else "ENTRY_PENDING")
        self._event("EXIT_REQUEST_DURABLE" if closing else "ENTRY_REQUEST_DURABLE", actual,
                    **({"reason": reason} if closing else risk_fields))
        if not closing:
            actual = moment(self.clock())
            problem = self._entry_guard(signal, moment(signal["decision_at"]), actual)
            if problem:
                self._set_flat(actual)
                return self._event(problem, actual)
            def before_entry_send():
                checked_at = moment(self.clock())
                blocked = self._entry_guard(signal, moment(signal["decision_at"]), checked_at)
                if blocked:
                    pending["local_guard_problem"] = blocked
                return blocked is None
            self.broker.before_entry_send = before_entry_send
        # 결과가 불명확한 쓰기는 같은 주문을 재전송해서 복구하지 않는다.
        try:
            outcome, order_id = self._ack(self.broker.market(side, closing=closing))
        except Exception:
            outcome, order_id = "UNKNOWN", None
        actual = moment(self.clock())
        if order_id:
            pending["order_id"] = order_id
            if order_id not in self.state["owned_order_ids"]:
                self.state["owned_order_ids"].append(order_id)
        if outcome == "UNKNOWN":
            return self._halt("EXIT_STATE_UNKNOWN" if closing else "ORDER_STATE_UNKNOWN", actual)
        if outcome == "REJECTED":
            self.state["pending"] = None
            if closing:
                self.state["phase"] = "HOLDING"
            else:
                self._set_flat(actual)
            return self._event("EXIT_REJECTED" if closing else pending.get("local_guard_problem", "ENTRY_REJECTED"), actual)
        return self._event("EXIT_ACKNOWLEDGED_NOT_FILLED" if closing else "ENTRY_ACKNOWLEDGED_NOT_FILLED", actual,
                           order_id=order_id)

    def tick(self, now, signal=None):
        now = moment(now)
        was_busy = bool(self.state["position"] or self.state["pending"])
        decision, signal_error = self._signal_time(signal, now) if signal is not None else (None, None)
        duplicate = False
        if decision is not None:
            duplicate = not self._consume(signal, decision)
        self.watch_risk(now)
        now = moment(self.clock())
        due = bool(self.state["position"] and (self.state.get("risk_exit") or self._time_exit_due(now)))
        snapshot, problem = self._read_snapshot(now, force=bool(signal is not None or due))
        # 계좌 조회는 통신 대기로 시간이 흐를 수 있다. 이후 체결·진입·청산 판단에는 완료 시각을 쓴다.
        now = moment(self.clock())
        if snapshot is None:
            return problem or self._event("SNAPSHOT_UNAVAILABLE", now)
        status = self._reconcile(snapshot, now)
        if self._write_forbidden:
            return status or self._event("OWNERSHIP_NOT_VERIFIED", now)
        if self.state["pending"]:
            if signal is not None and decision is not None and not duplicate:
                self._event("SIGNAL_SKIPPED_BUSY", now)
            return status or self._event("WAITING_FOR_FILL", now)
        if self.state["position"]:
            trigger = self.state.get("risk_exit")
            due = trigger or self._time_exit_due(now)
            if due:
                if self.state.get("halted") and self.state.get("halt_reason") != "MODEL_HASH_MISMATCH":
                    return status or self._event("HALTED_REQUIRES_ATTENTION", now)
                side = "SHORT" if self.state["position"] > 0 else "LONG"
                reason = "TIME_EXIT"
                if self.state.get("shutdown_requested"):
                    reason = self.state.get("shutdown_reason") or "PROCESS_SHUTDOWN_EXIT"
                if trigger:
                    reason = trigger["reason"]
                return self._submit(side, now, closing=True, reason=reason)
            if signal is not None and decision is not None and not duplicate:
                return self._event("SIGNAL_SKIPPED_BUSY", now)
            return status or self._event("HOLDING", now)
        if signal is None:
            return status or self._event("HALTED" if self.state.get("halted") else "ACCOUNT_RECONCILED", now)
        if signal_error:
            return self._event(signal_error, now)
        if duplicate:
            return self._event("DUPLICATE_SIGNAL", now)
        if was_busy:
            return self._event("SIGNAL_SKIPPED_BUSY", now)
        if self.state.get("halted") or self.state.get("shutdown_requested"):
            return self._event("HALTED", now)
        problem = self._entry_guard(signal, decision, now)
        if problem:
            return self._event(problem, now)
        return self._submit(signal["side"], now, closing=False, signal=signal)

    def shutdown(self, now, *, reason="PROCESS_SHUTDOWN_EXIT"):
        self.state["shutdown_requested"] = True
        self.state.setdefault("shutdown_reason", reason)
        self._last_snapshot = None
        self.store.save(self.state)
        self.tick(now)
        return self.complete
