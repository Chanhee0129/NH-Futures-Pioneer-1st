"""두 종목 모의 주문의 체결·복구·청산 상태기계. 외부 요청은 주입한 broker만 수행한다.

주문 접수는 체결이 아니다. 불명확한 응답이나 계좌 간섭은 자동 재주문 없이
RECOVERY_REQUIRED로 멈춘다. 이 모듈은 LLM을 호출하지 않는다.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, time
import json
import math
import os
from pathlib import Path

from .engine import OpportunityEngine
from .models import KST, PairSnapshot, parse_time


class ExecutionError(RuntimeError):
    pass


class _AccountLock:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open("a+b")
        self.file.seek(0, 2)
        if self.file.tell() == 0:
            self.file.write(b"0")
            self.file.flush()
        self.file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, IOError):
            self.file.close()
            raise ExecutionError("another_pair_executor_is_running") from None

    def close(self):
        if self.file.closed:
            return
        try:
            self.file.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        finally:
            self.file.close()


def _count(value):
    if type(value) is not int or value < 0:
        raise ExecutionError("invalid_account_quantity")
    return value


def _positive(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)


def _fee(instrument, price):
    if hasattr(instrument, "fee_at"):
        return instrument.fee_at(price)
    return instrument.fee_per_contract


class PairExecutor:
    """동기 상태기계. 외부 실행기는 step()을 제한된 간격의 별도 작업자에서 호출한다.

    enter(candidate)는 최신 snapshot을 포함한 퀀트 재검증 후보를 받는다.
    step(snapshot=None)는 주문/잔고를 대조한 뒤 청산조건을 평가한다.
    종료 시 close()는 파일만 닫는다. 미청산 상태를 청산 성공으로 바꾸지 않는다.
    """

    TERMINAL = frozenset({"IDLE", "CLOSED", "RECOVERY_REQUIRED"})

    def __init__(self, config, broker, journal_path, *, now=None, emit=None,
                 settlement_timeout_seconds=10, mode="DEMO", lock_path=None,
                 entry_risk_check=None):
        if mode != "DEMO" or getattr(broker, "environment", None) != "DEMO":
            raise ExecutionError("domestic_demo_only")
        if not _positive(settlement_timeout_seconds):
            raise ValueError("settlement_timeout_seconds must be positive")
        if entry_risk_check is not None and not callable(entry_risk_check):
            raise ValueError("entry_risk_check must be callable")
        self.config, self.broker = config, broker
        self._now = now or (lambda: datetime.now(KST))
        self.emit = emit or (lambda event: None)
        self.entry_guard = None
        self.snapshot_provider = None
        # 모델 호출 없이 최신 호가의 추가 손실·손익비 한도를 재검사한다.
        # callback(candidate, PairSnapshot, datetime)은 정확히 True를 반환해야 한다.
        self.entry_risk_check = entry_risk_check
        self.timeout = float(settlement_timeout_seconds)
        self.path = Path(journal_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = _AccountLock(lock_path or Path(__file__).resolve().parents[1] /
                                 "results" / "domestic_demo_execution.lock")
        self.phase, self.reason = "IDLE", "ready"
        self.candidate = None
        self.orders = {}
        self.baseline_ids = set()
        self.seen_candidates = set()
        self.last_at = None
        self.stage_at = self.opened_at = None
        self.order_attempts = self.orders_sent = self.cancel_attempts = 0
        self.exit_rounds = 0
        self.exit_reason = None
        self.flat_verified = False
        self._cancel_scope = "entry"
        self._closed = False
        self.latest = None
        self._gross_pnl = self._fees = self._net_pnl = None
        try:
            self._restore_guard()
            self.journal = self.path.open("a", encoding="utf-8")
            self._record("executor_started", parse_time(self._now()))
        except Exception:
            self.lock.close()
            raise

    def _restore_guard(self):
        if not self.path.exists() or self.path.stat().st_size == 0:
            return
        last = None
        try:
            with self.path.open(encoding="utf-8") as handle:
                for line in handle:
                    last = json.loads(line)
                    candidate_id = last.get("candidate_id")
                    if candidate_id:
                        self.seen_candidates.add(candidate_id)
        except (OSError, ValueError, TypeError):
            self.phase, self.reason = "RECOVERY_REQUIRED", "journal_unreadable"
            return
        if not last or last.get("phase") not in {"IDLE", "CLOSED"}:
            self.phase, self.reason = "RECOVERY_REQUIRED", "unfinished_previous_execution"

    def _time(self, now=None):
        if self._closed:
            raise ExecutionError("executor_closed")
        at = parse_time(self._now() if now is None else now)
        if self.last_at and at < self.last_at:
            raise ExecutionError("nonmonotonic_execution_clock")
        self.last_at = at
        return at

    def _record(self, event, at, **extra):
        value = {"event": event, "at": at.isoformat(), **self.summary(), **extra}
        self.journal.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n")
        self.journal.flush()
        os.fsync(self.journal.fileno())
        # 감사 기록 실패는 전파하지만 화면 출력 실패로 체결 관리가 중단되지는 않는다.
        try:
            self.emit(value)
        except Exception:
            pass
        return value

    def _transition(self, phase, reason, at):
        self.phase, self.reason, self.stage_at = phase, reason, at
        return self._record("state_changed", at)

    def _blocked(self, reason, at):
        self.reason = reason
        return self._record("entry_blocked", at)

    def _recovery(self, reason, at):
        return self._transition("RECOVERY_REQUIRED", reason, at)

    def _snapshot(self, value):
        return value if isinstance(value, PairSnapshot) else PairSnapshot.from_dict(value)

    def _validate_candidate(self, candidate, at):
        if not isinstance(candidate, dict) or not isinstance(candidate.get("candidate_id"), str):
            raise ExecutionError("invalid_candidate")
        if candidate["candidate_id"] in self.seen_candidates:
            raise ExecutionError("candidate_already_attempted")
        created, expires = parse_time(candidate["created_at"]), parse_time(candidate["expires_at"])
        if not created <= at < expires or created.date() != at.date():
            raise ExecutionError("candidate_expired_or_future")
        if not time.fromisoformat(self.config.entry_start) <= at.time().replace(tzinfo=None) < time.fromisoformat(self.config.entry_cutoff):
            raise ExecutionError("outside_entry_window")
        if candidate.get("model", {}).get("session_day") != at.date().isoformat():
            raise ExecutionError("candidate_session_mismatch")
        if candidate.get("data_kind") != "live_market" and not getattr(self.broker, "simulation", False):
            raise ExecutionError("live_market_candidate_required")
        frozen = candidate["frozen_spread"]
        for key in ("beta", "reference_naver", "reference_index", "std"):
            if not _positive(frozen.get(key)):
                raise ExecutionError("invalid_frozen_spread")
        for key in ("mean", "target_cash_spread", "stop_cash_spread"):
            value = frozen.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ExecutionError("invalid_frozen_spread")
        legs = candidate["legs"]
        instruments = (self.config.stock, self.config.index)
        direction = candidate["direction"]
        if direction not in {"SHORT_SPREAD", "LONG_SPREAD"} or len(legs) != 2:
            raise ExecutionError("invalid_pair_direction")
        if (frozen["target_cash_spread"] >= frozen["stop_cash_spread"]) if direction == "SHORT_SPREAD" else (frozen["target_cash_spread"] <= frozen["stop_cash_spread"]):
            raise ExecutionError("invalid_target_stop_order")
        sides = ("SELL", "BUY") if direction == "SHORT_SPREAD" else ("BUY", "SELL")
        for leg, instrument, side in zip(legs, instruments, sides):
            if leg["symbol"] != instrument.symbol or leg["side"] != side:
                raise ExecutionError("candidate_instrument_or_side_mismatch")
            if not 1 <= _count(leg["quantity"]) <= instrument.max_contracts:
                raise ExecutionError("candidate_quantity_limit")
            if not _positive(instrument.multiplier) or leg.get("multiplier") != instrument.multiplier:
                raise ExecutionError("unverified_instrument_multiplier")
            if not getattr(self.broker, "simulation", False):
                if instrument.expiry_date is None or instrument.expiry_date <= at.date().isoformat():
                    raise ExecutionError("unverified_or_expired_contract")
        snapshot = self._snapshot(candidate["snapshot"])
        if not getattr(self.broker, "simulation", False) and (snapshot.data_kind != "live_market" or snapshot.source != "NH_DOMESTIC_DEMO_WS"):
            raise ExecutionError("live_market_snapshot_required")
        if (snapshot.stock.symbol, snapshot.index.symbol) != tuple(i.symbol for i in instruments):
            raise ExecutionError("snapshot_instrument_mismatch")
        for instrument, quote in zip(instruments, (snapshot.stock, snapshot.index)):
            fee = _fee(instrument, quote.ask)
            if fee is None or not isinstance(fee, (int, float)) or not math.isfinite(fee) or fee < 0:
                raise ExecutionError("unverified_fees")
        check = self._trade_check(candidate, snapshot, at)
        if not check["ready"]:
            raise ExecutionError(check["reason"])
        return snapshot

    def _trade_check(self, candidate, snapshot, at):
        """전략 실행기는 엔진의 신호·비용 재평가를 그대로 사용한다. 하위 클래스가 교체할 수 있다."""
        return OpportunityEngine(self.config)._trade_evaluation(candidate, snapshot, at)

    def enter(self, candidate, now=None):
        at = self._time(now)
        if self.phase not in {"IDLE", "CLOSED"}:
            return self._blocked("execution_already_active", at)
        try:
            candidate = deepcopy(candidate)
            if self.snapshot_provider is not None:
                candidate["snapshot"] = self._snapshot(self.snapshot_provider()).to_dict()
            snapshot = self._validate_candidate(candidate, at)
            positions, orders = self.broker.positions(), self.broker.orders()
            if any(_count(row["quantity"]) > 0 for row in positions):
                return self._blocked("existing_account_position", at)
            if any(_count(row["remaining"]) > 0 for row in orders):
                return self._blocked("existing_account_open_order", at)
            for leg, quote in zip(candidate["legs"], (snapshot.stock, snapshot.index)):
                price = quote.ask if leg["side"] == "BUY" else quote.bid
                if _count(self.broker.orderable(leg["symbol"], leg["side"], price)) < leg["quantity"]:
                    return self._blocked("insufficient_orderable_quantity", at)
            # 계좌 조회가 오래 걸린 경우, 최초 호가로 주문하지 않는다.
            at = self._time(max(at, parse_time(self._now())))
            if self.snapshot_provider is not None:
                candidate["snapshot"] = self._snapshot(self.snapshot_provider()).to_dict()
            snapshot = self._validate_candidate(candidate, at)
        except (ExecutionError, ValueError, TypeError, KeyError) as exc:
            reason = str(exc) if isinstance(exc, ExecutionError) else "invalid_execution_input"
            return self._blocked(reason, at)
        except Exception:
            return self._blocked("account_precheck_failed", at)
        self.candidate, self.latest = deepcopy(candidate), snapshot
        self.seen_candidates.add(candidate["candidate_id"])
        self.baseline_ids = {str(row["id"]) for row in orders}
        self.orders = {}
        self.flat_verified = False
        self.exit_rounds = 0
        self.exit_reason = None
        self.opened_at = None
        self._cancel_scope = "entry"
        self._gross_pnl = self._fees = self._net_pnl = None
        self._transition("ENTERING", "entry_requested", at)
        for leg, quote in zip(candidate["legs"], (snapshot.stock, snapshot.index)):
            # 첫 레그 주문 뒤 두 번째 레그의 주문가능수량을 다시 확인한다.
            try:
                current = self._time(max(at, parse_time(self._now())))
                self._validate_active_entry(current)
                quote = self.latest.stock if leg["symbol"] == self.config.stock.symbol else self.latest.index
                price = quote.ask if leg["side"] == "BUY" else quote.bid
                if _count(self.broker.orderable(leg["symbol"], leg["side"], price)) < leg["quantity"]:
                    self._cancel_scope = "entry"
                    self._transition("CANCELLING", "second_leg_margin_changed", current)
                    break
            except Exception:
                self._cancel_scope = "entry"
                self._transition("CANCELLING", "entry_pre_send_check_failed", at)
                break
            if not self._send(leg["symbol"], leg["side"], leg["quantity"], "entry", current):
                break
        return self.summary()

    def _validate_active_entry(self, at):
        if self.entry_guard is not None and not self.entry_guard():
            raise ExecutionError("entry_guard_blocked")
        if self.snapshot_provider is not None:
            latest = self.snapshot_provider()
            if latest is None:
                raise ExecutionError("latest_snapshot_unavailable")
            self.latest = self._snapshot(latest)
            self.candidate["snapshot"] = self.latest.to_dict()
        candidate_id = self.candidate["candidate_id"]
        self.seen_candidates.remove(candidate_id)
        try:
            self._validate_candidate(self.candidate, at)
        finally:
            self.seen_candidates.add(candidate_id)
        if self.entry_risk_check is not None:
            try:
                allowed = self.entry_risk_check(deepcopy(self.candidate), deepcopy(self.latest), at)
            except Exception:
                raise ExecutionError("entry_risk_check_failed") from None
            if allowed is not True:
                raise ExecutionError("entry_risk_check_blocked")

    def _send(self, symbol, side, quantity, scope, at):
        if scope == "entry":
            try:
                at = self._time(max(at, parse_time(self._now())))
                self._validate_active_entry(at)
            except Exception:
                self._cancel_scope = "entry"
                self._transition("CANCELLING", "entry_pre_send_check_failed", at)
                return False
        self.order_attempts += 1
        self._record("order_intent", at, intent={"symbol": symbol, "side": side,
                      "quantity": quantity, "scope": scope})
        original_guard = getattr(self.broker, "before_order_send", None)
        def final_guard():
            current = self._time(max(at, parse_time(self._now())))
            self._validate_active_entry(current)
            return True
        try:
            self.broker.before_order_send = final_guard if scope == "entry" else None
            ack = self.broker.send_order(symbol, side, quantity)
        except Exception as exc:
            outcome = getattr(exc, "outcome", None)
            if outcome in {"rejected", "not_sent"} or getattr(exc, "rejected", False):
                if scope == "entry":
                    self._cancel_scope = "entry"
                    self._transition("CANCELLING", "entry_rejected_or_not_sent", at)
                else:
                    self._recovery("exit_rejected_or_not_sent", at)
            else:
                self._recovery("order_outcome_unknown", at)
            return False
        finally:
            self.broker.before_order_send = original_guard
        self.orders_sent += 1
        order_id = str(ack.get("id", "")).strip() if isinstance(ack, dict) else ""
        if not order_id or order_id in self.orders or order_id in self.baseline_ids:
            self._recovery("invalid_or_duplicate_order_ack", at)
            return False
        self.orders[order_id] = {"id": order_id, "symbol": symbol, "side": side,
            "quantity": quantity, "scope": scope, "filled": 0, "remaining": quantity,
            "cancelled": 0, "observed": False, "cancel_sent": False, "verified_price": None}
        self._record("order_acknowledged", at, order_id=order_id)
        return True

    def _observe(self, rows):
        seen = {}
        for row in rows:
            order_id = str(row["id"])
            if order_id in seen and seen[order_id] != row:
                raise ExecutionError("ambiguous_order_history")
            seen[order_id] = row
            if order_id not in self.orders:
                if order_id in self.baseline_ids:
                    if _count(row["remaining"]) > 0:
                        raise ExecutionError("external_order_interference")
                    continue
                if row.get("original_id") in self.orders and str(row.get("kind")) == "3":
                    continue
                if _count(row["remaining"]) or row.get("symbol") in {self.config.stock.symbol, self.config.index.symbol}:
                    raise ExecutionError("external_order_interference")
                continue
            order = self.orders[order_id]
            if (row["symbol"], row["side"], _count(row["quantity"])) != (order["symbol"], order["side"], order["quantity"]):
                raise ExecutionError("order_identity_mismatch")
            filled, remaining, cancelled = [_count(row[key]) for key in ("filled", "remaining", "cancelled")]
            if filled + remaining + cancelled > order["quantity"] or filled < order["filled"] or cancelled < order["cancelled"]:
                raise ExecutionError("inconsistent_order_quantities")
            price = None
            if _positive(row.get("avg_price")) and (row.get("avg_price_verified") is True or row.get("price_source") == "verified_average"
                    or (getattr(self.broker, "simulation", False) and row.get("price_source") == "synthetic_verified" and row.get("average_verified") is True)):
                price = row["avg_price"]
            elif filled == 1 and row.get("price_source") == "single_execution" and _positive(row.get("fill_price")):
                price = row["fill_price"]
            order.update(filled=filled, remaining=remaining, cancelled=cancelled,
                         observed=True, verified_price=price, broker_row=deepcopy(row))

    @staticmethod
    def _settled(order):
        return order["observed"] and order["remaining"] == 0 and order["filled"] + order["cancelled"] == order["quantity"]

    def _expected(self):
        result = {self.config.stock.symbol: 0, self.config.index.symbol: 0}
        for order in self.orders.values():
            result[order["symbol"]] += order["filled"] * (1 if order["side"] == "BUY" else -1)
        return result

    def _account_matches(self, positions):
        actual = {self.config.stock.symbol: 0, self.config.index.symbol: 0}
        closable = dict(actual)
        for row in positions:
            quantity, can_close = _count(row["quantity"]), _count(row["closable"])
            if can_close > quantity or row["side"] not in {"BUY", "SELL"}:
                raise ExecutionError("invalid_position_row")
            if row["symbol"] not in actual:
                if quantity:
                    raise ExecutionError("external_position_interference")
                continue
            actual[row["symbol"]] += quantity * (1 if row["side"] == "BUY" else -1)
            closable[row["symbol"]] += can_close
        expected = self._expected()
        return actual == expected, actual, closable

    def _elapsed(self, at):
        return self.stage_at is not None and (at - self.stage_at).total_seconds() >= self.timeout

    def step(self, snapshot=None, now=None):
        at = self._time(now)
        if snapshot is not None:
            try:
                self.latest = self._snapshot(snapshot)
            except (ValueError, TypeError, KeyError):
                self.latest = None
        if self.phase in self.TERMINAL:
            return self.summary()
        try:
            self._observe(self.broker.orders())
            positions = self.broker.positions()
            matches, actual, closable = self._account_matches(positions)
        except ExecutionError as exc:
            return self._recovery(str(exc), at)
        except Exception:
            return self._recovery("account_reconciliation_failed", at)
        self._record("account_reconciled", at, positions_match=matches)
        if not matches:
            if self._elapsed(at) or self.phase == "OPEN":
                return self._recovery("position_order_mismatch", at)
            return self.summary()
        if self.phase == "ENTERING":
            entry = list(self.orders.values())
            if len(entry) == 2 and all(self._settled(order) and order["filled"] == order["quantity"] for order in entry):
                self.opened_at = at
                self._transition("OPEN", "both_legs_filled", at)
            elif any(self._settled(order) and order["filled"] < order["quantity"] for order in entry) or self._elapsed(at):
                self._cancel_scope = "entry"
                self._transition("CANCELLING", "entry_incomplete", at)
        if self.phase == "CANCELLING":
            scope_orders = [order for order in self.orders.values() if order["scope"] == self._cancel_scope]
            if not all(order["observed"] for order in scope_orders):
                if self._elapsed(at):
                    return self._recovery("unobserved_order_cannot_cancel", at)
                return self.summary()
            for order in scope_orders:
                if order["remaining"] and not order["cancel_sent"]:
                    order["cancel_sent"] = True
                    self.cancel_attempts += 1
                    self._record("cancel_intent", at, order_id=order["id"])
                    try:
                        self.broker.cancel_order(order["broker_row"])
                    except Exception:
                        return self._recovery("cancel_outcome_unknown", at)
                    self._record("cancel_acknowledged", at, order_id=order["id"])
            if all(self._settled(order) for order in scope_orders):
                return self._begin_exit(actual, closable, self.exit_reason or self.reason, at)
            if self._elapsed(at):
                return self._recovery("cancel_not_confirmed", at)
        if self.phase == "EXITING":
            exits = [order for order in self.orders.values() if order["scope"] == "exit"]
            if all(self._settled(order) for order in self.orders.values()):
                if all(quantity == 0 for quantity in actual.values()):
                    return self._finish_flat(at)
                return self._begin_exit(actual, closable, self.exit_reason, at)
            if self._elapsed(at):
                self._cancel_scope = "exit"
                self._transition("CANCELLING", "exit_incomplete", at)
        if self.phase == "OPEN":
            reason = self._exit_signal(at)
            if reason:
                return self._begin_exit(actual, closable, reason, at)
        return self.summary()

    def _exit_signal(self, at):
        if at.date() != parse_time(self.candidate["created_at"]).date() or at.time().replace(tzinfo=None) >= time.fromisoformat(self.config.flatten_time):
            return "session_flatten"
        if self.opened_at and (at - self.opened_at).total_seconds() >= self.config.max_holding_seconds:
            return "max_holding_time"
        if not self.latest:
            return None
        if not getattr(self.broker, "simulation", False) and (self.latest.data_kind != "live_market" or self.latest.source != "NH_DOMESTIC_DEMO_WS"):
            return None
        if (self.latest.stock.symbol, self.latest.index.symbol) != (self.config.stock.symbol, self.config.index.symbol):
            return None
        if OpportunityEngine(self.config)._quote_problem(self.latest, at):
            return None
        stock, index = self.latest.stock, self.latest.index
        quantities = [leg["quantity"] for leg in self.candidate["legs"]]
        short = self.candidate["direction"] == "SHORT_SPREAD"
        prices = (stock.ask, index.bid) if short else (stock.bid, index.ask)
        cash = quantities[0] * self.config.stock.multiplier * prices[0] - quantities[1] * self.config.index.multiplier * prices[1]
        frozen = self.candidate["frozen_spread"]
        if (cash <= frozen["target_cash_spread"]) if short else (cash >= frozen["target_cash_spread"]):
            return "spread_target"
        if (cash >= frozen["stop_cash_spread"]) if short else (cash <= frozen["stop_cash_spread"]):
            return "spread_stop"
        return None

    def _begin_exit(self, actual, closable, reason, at):
        if not all(self._settled(order) for order in self.orders.values()):
            return self._recovery("unsettled_order_before_exit", at)
        if all(quantity == 0 for quantity in actual.values()):
            return self._finish_flat(at)
        if self.exit_rounds >= 2:
            return self._recovery("exit_recovery_round_limit", at)
        if any(closable[symbol] < abs(quantity) for symbol, quantity in actual.items()):
            return self._recovery("unavailable_closable_quantity", at)
        self.exit_reason = reason
        self.exit_rounds += 1
        self._transition("EXITING", reason, at)
        for symbol, quantity in actual.items():
            if quantity and not self._send(symbol, "SELL" if quantity > 0 else "BUY", abs(quantity), "exit", at):
                break
        return self.summary()

    def force_exit(self, reason="manual", now=None):
        at = self._time(now)
        if self.phase in self.TERMINAL:
            return self.summary()
        self.exit_reason = str(reason)
        if self.phase == "ENTERING":
            self._cancel_scope = "entry"
            self._transition("CANCELLING", "forced_exit_during_entry", at)
        elif self.phase == "OPEN":
            # 주문과 잔고를 먼저 다시 대조한 뒤 실제 보유량만 닫는다.
            try:
                self._observe(self.broker.orders())
                matches, actual, closable = self._account_matches(self.broker.positions())
                if not matches:
                    return self._recovery("position_order_mismatch", at)
                return self._begin_exit(actual, closable, self.exit_reason, at)
            except Exception:
                return self._recovery("account_reconciliation_failed", at)
        return self.step(now=at)

    def _finish_flat(self, at):
        if not all(self._settled(order) for order in self.orders.values()):
            return self._recovery("unsettled_order_before_flat", at)
        self.flat_verified = True
        gross, fees = 0.0, 0.0
        verified = True
        instruments = {self.config.stock.symbol: self.config.stock, self.config.index.symbol: self.config.index}
        for order in self.orders.values():
            if not order["filled"]:
                continue
            price, instrument = order["verified_price"], instruments[order["symbol"]]
            if price is None:
                verified = False
                continue
            gross += (1 if order["side"] == "SELL" else -1) * order["filled"] * price * instrument.multiplier
            fee = _fee(instrument, price)
            if fee is None:
                verified = False
            else:
                fees += order["filled"] * fee
        if verified:
            self._gross_pnl, self._fees, self._net_pnl = gross, fees, gross - fees
        return self._transition("CLOSED", self.exit_reason or "flat_confirmed", at)

    def summary(self):
        return {"execution_mode": "simulated_broker" if getattr(self.broker, "simulation", False) else "domestic_demo",
            "phase": self.phase, "state": self.phase, "reason": self.reason,
            "position_active": self.phase not in {"IDLE", "CLOSED"},
            "recovery_required": self.phase == "RECOVERY_REQUIRED",
            "candidate_id": self.candidate.get("candidate_id") if self.candidate else None,
            "order_attempts": self.order_attempts, "orders_sent": self.orders_sent,
            "cancel_attempts": self.cancel_attempts, "flat_verified": self.flat_verified,
            "gross_pnl_krw": self._gross_pnl, "fees_krw": self._fees,
            "net_pnl_krw": self._net_pnl, "fees_estimated": True,
            "pnl_price_verified": self._gross_pnl is not None,
            "fills_observed": sum(order["filled"] for order in self.orders.values()),
            "fills_generated": sum(order["filled"] for order in self.orders.values()) if getattr(self.broker, "simulation", False) else 0,
            "llm_calls": 0,
            "orders": [{key: value for key, value in order.items() if key != "broker_row"}
                       for order in self.orders.values()]}

    def close(self):
        if self._closed:
            return
        try:
            self._record("executor_closed", parse_time(self._now()))
        finally:
            self.journal.close()
            self.lock.close()
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
