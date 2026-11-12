"""운영자 파일 명령 채널(엔진 쪽). 대시보드는 요청만 쓰고 브로커를 호출하지 않는다.

대시보드는 실행 폴더의 control_commands.jsonl에 요청을 한 줄씩 추가한다. 이 모듈은
시세 수신 주 스레드에서 약 1초 간격으로 새 줄만 읽는다. 실행기·브로커가 필요한 작업은
TradeCoordinator.submit_operator_task()로 주문 작업자에게 넘겨 기존 직렬 처리 순서를
그대로 따른다. 명령 처리 실패는 기록만 하고 매매 루프와 청산을 중단하지 않는다.

- halt_entries / resume_entries: 신규 진입만 막거나 푼다. 보유 포지션 관리는 계속된다.
- flatten: 진입을 막은 뒤 종료·시간 청산과 같은 PairExecutor.force_exit() 경로를 쓴다.
- requery_orders / reconcile: 실행기 대조가 쓰는 broker.orders()/positions() 조회만 한다.

모든 명령은 events.jsonl에 status=operator_command 응답을 남기고 id당 한 번만 실행한다.
"""
from __future__ import annotations

from datetime import datetime
import json
import math
from pathlib import Path
import re
import threading
import time

from .models import KST

COMMAND_FILE = "control_commands.jsonl"
ACK_FILE = "control_acks.jsonl"
COMMANDS = ("halt_entries", "resume_entries", "flatten", "requery_orders", "reconcile")
_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}\Z")
_WORD = re.compile(r"[A-Za-z0-9_.:+-]{1,48}\Z")
_ACK_PREFIX = b'{"status":"operator_command"'
_MAX_LINE = 4096
_MAX_READ = 262144
_ORDER_KEYS = ("id", "symbol", "side", "quantity", "filled", "remaining", "cancelled", "status")
_POSITION_KEYS = ("symbol", "side", "quantity", "closable", "avg_price")


def _plain(value):
    """계좌 응답에서 정해진 항목의 단순 값만 남긴다."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return value if isinstance(value, str) and len(value) <= 32 else None


def _rows(values, keys, limit=20):
    return [{key: _plain(row.get(key)) for key in keys} for row in values[:limit] if isinstance(row, dict)]


def flatten_position(executor, now):
    """주문 작업자에서 실행한다. 확인된 보유 포지션만 기존 강제 청산 경로로 닫는다."""
    before = executor.summary()
    if before["recovery_required"]:
        return {"result": "rejected", "reason": "recovery_required", "phase": before["phase"]}
    if not before["position_active"]:
        return {"result": "no_position", "phase": before["phase"]}
    executor.force_exit("operator_flatten", now=now)
    after = executor.summary()
    return {"result": "recovery_required" if after["recovery_required"] else "exit_requested",
            "phase_before": before["phase"], "phase": after["phase"],
            "executor_reason": after["reason"] if _WORD.match(str(after["reason"])) else None,
            "orders_sent": after["orders_sent"]}


def account_report(executor, command):
    """주문 작업자에서 실행한다. 조회만 하며 실행기 상태를 바꾸지 않는다."""
    state = executor.summary()
    broker = executor.broker
    orders = [row for row in broker.orders() if isinstance(row, dict)]
    tracked = {str(order["id"]) for order in state["orders"]}
    waiting = [row for row in orders if type(row.get("remaining")) is int and row["remaining"] > 0]
    body = {"result": "ok", "phase": state["phase"],
            "simulated_broker": getattr(broker, "simulation", False) is True,
            "orders_total": len(orders), "open_order_count": len(waiting),
            "open_orders": _rows(waiting, _ORDER_KEYS),
            "tracked_orders": _rows([row for row in orders if str(row.get("id")) in tracked], _ORDER_KEYS)}
    if command != "reconcile":
        return body
    symbols = (executor.config.stock.symbol, executor.config.index.symbol)
    expected, actual, other = dict.fromkeys(symbols, 0), dict.fromkeys(symbols, 0), 0
    for order in state["orders"]:
        expected[order["symbol"]] += order["filled"] * (1 if order["side"] == "BUY" else -1)
    positions = [row for row in broker.positions() if isinstance(row, dict)]
    for row in positions:
        quantity = row.get("quantity")
        if type(quantity) is not int or quantity < 0 or row.get("side") not in {"BUY", "SELL"}:
            raise ValueError("invalid_position_row")
        if row.get("symbol") in actual:
            actual[row["symbol"]] += quantity * (1 if row["side"] == "BUY" else -1)
        elif quantity:
            other += 1
    match = actual == expected and other == 0
    body.update(result="ok" if match else "mismatch", positions=_rows(positions, _POSITION_KEYS),
                expected_net=expected, actual_net=actual, other_symbol_positions=other,
                positions_match=match,
                flat=not any(actual.values()) and other == 0 and not waiting)
    return body


class OperatorControl:
    """주 스레드에서만 호출한다. emit(event)는 실행 기록기의 events 스트림에 쓴다."""

    def __init__(self, directory, execution, emit, *, clock=None, mode=None, interval=1.0,
                 query_interval=5.0, monotonic=time.monotonic):
        directory = Path(directory)
        self.path, self.ack_path = directory / COMMAND_FILE, directory / ACK_FILE
        self.execution, self._emit = execution, emit
        self.clock = clock or (lambda: datetime.now(KST))
        self.mode = mode
        self.interval, self.query_interval = float(interval), float(query_interval)
        self._monotonic = monotonic
        self._next_poll = 0.0
        self._last_query = None
        self._offset = 0
        self._processed = set()
        self._flattening = []
        self._channel_failed = False
        self.halted = False
        self.executed = self.ignored = 0
        self._restore(directory / "events.jsonl")
        if self.halted:
            self.execution.set_entry_halt(True)
        self._safe_emit({"status": "operator_control_ready", "pipeline_mode": mode,
                         "command_file": COMMAND_FILE, "entries_halted": self.halted,
                         "restored_commands": len(self._processed), "observed_at": self._now()})

    def _now(self):
        try:
            return self.clock().isoformat()
        except Exception:
            return None

    def _safe_emit(self, event):
        try:
            self._emit(event)
        except Exception:
            pass

    def _restore(self, events_path):
        """같은 실행 폴더로 다시 시작해도 처리한 명령을 반복하지 않고 중지 상태를 유지한다."""
        for path, prefix in ((self.ack_path, b""), (events_path, _ACK_PREFIX)):
            try:
                with path.open("rb") as handle:
                    for raw in handle:
                        if not raw.startswith(prefix) or not raw.endswith(b"\n"):
                            continue
                        try:
                            row = json.loads(raw.decode("utf-8"))
                        except (ValueError, UnicodeError, RecursionError):
                            continue
                        if not isinstance(row, dict):
                            continue
                        if isinstance(row.get("id"), str):
                            self._processed.add(row["id"])
                        if type(row.get("offset_end")) is int:
                            self._offset = max(self._offset, row["offset_end"])
                        if type(row.get("entries_halted")) is bool:
                            self.halted = row["entries_halted"]
            except OSError:
                continue

    def _journal(self, identifier, command, end, halted=None):
        """실행 전에 남긴다. 기록하지 못하면 예외를 올려 그 명령을 실행하지 않는다."""
        row = {"id": identifier, "command": command, "offset_end": end,
               "entries_halted": self.halted if halted is None else halted, "dispatched_at": self._now()}
        with self.ack_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    def _row(self, command, identifier, body, extra=None, halted=None):
        return {"status": "operator_command", "command": command, "id": identifier, **body,
                "entries_halted": self.halted if halted is None else halted,
                "pipeline_mode": self.mode, **(extra or {}), "observed_at": self._now()}

    def _ack(self, command, identifier, result, extra=None, **body):
        if result == "ignored":
            self.ignored += 1
        self._safe_emit(self._row(command, identifier, {"result": result, **body}, extra))

    def blocks(self, event):
        """신규 진입 중지 중의 규칙 후보를 operator_halt로 기록하고 모델 검토로 넘기지 않게 한다."""
        if not self.halted:
            return False
        try:
            result = event.get("result", event)
            if result.get("status") != "candidate" or not isinstance(result.get("candidate"), dict):
                return False
            self._safe_emit({"status": "execution_candidate_blocked", "reason": "operator_halt",
                             "candidate_id": result["candidate"].get("candidate_id"),
                             "llm_review_skipped": True, "observed_at": self._now()})
            return True
        except Exception:
            return False

    def poll(self):
        """새 명령을 읽어 처리한다. 어떤 실패도 호출한 매매 루프로 전달하지 않는다."""
        now = self._monotonic()
        if now < self._next_poll:
            return 0
        self._next_poll = now + self.interval
        try:
            lines = self._read_new()
            self._channel_failed = False
        except Exception as exc:
            if not self._channel_failed:
                self._channel_failed = True
                self._ack(None, None, "failed", reason="command_channel_unreadable",
                          error_type=type(exc).__name__)
            return 0
        for raw, end in lines:
            try:
                self._handle(raw, end)
            except Exception as exc:
                self._ack(None, None, "failed", reason="command_handler_error",
                          error_type=type(exc).__name__)
        return len(lines)

    def _read_new(self):
        try:
            size = self.path.stat().st_size
        except FileNotFoundError:
            return []
        if size < self._offset:
            self._offset = 0  # 파일이 교체되었다. 처리한 id는 다시 실행하지 않는다.
        if size == self._offset:
            return []
        with self.path.open("rb") as handle:
            handle.seek(self._offset)
            data = handle.read(min(size - self._offset, _MAX_READ))
        lines, start = [], 0
        while (end := data.find(b"\n", start)) >= 0:
            lines.append((data[start:end], self._offset + end + 1))
            start = end + 1
        if len(data) - start > _MAX_LINE:
            # 줄바꿈 없이 길기만 한 조각은 명령이 아니다. 다음 줄을 막지 않도록 버린다.
            lines.append((data[start:], self._offset + len(data)))
            start = len(data)
        self._offset += start  # 덜 쓰인 마지막 줄은 다음 차례에 다시 읽는다.
        return lines

    def _handle(self, raw, end):
        text = raw.strip()
        if not text:
            return
        request = None
        if len(text) <= _MAX_LINE:
            try:
                request = json.loads(text.decode("utf-8"))
            except (ValueError, UnicodeError, RecursionError):
                request = None
        if not isinstance(request, dict):
            # 잘못된 줄의 내용은 기록에 옮기지 않는다.
            return self._ack(None, None, "ignored", reason="malformed_command", line_bytes=len(text))
        command = request.get("command") if request.get("command") in COMMANDS else None
        identifier = request.get("id")
        if not isinstance(identifier, str) or not _ID.match(identifier):
            return self._ack(command, None, "ignored", reason="invalid_command_id")
        if identifier in self._processed:
            return self._ack(command, identifier, "ignored", reason="duplicate_command_id")
        extra = {key: request[key] for key in ("requested_at", "source")
                 if isinstance(request.get(key), str) and _WORD.match(request[key])}
        self._processed.add(identifier)
        if command is None:
            self._journal(identifier, None, end)
            return self._ack(None, identifier, "ignored", extra, reason="unknown_command")
        target = self.halted
        if command == "resume_entries":
            reason = self._resume_problem()
            if reason:
                self._journal(identifier, command, end)
                return self._ack(command, identifier, "rejected", extra, reason=reason)
            target = False
        elif command in {"halt_entries", "flatten"}:
            target = True
        self._journal(identifier, command, end, target)
        self.executed += 1
        if command in {"halt_entries", "resume_entries", "flatten"}:
            # 주문 연결기에 먼저 반영한 뒤 표시 상태를 바꾼다. 실패하면 둘 다 그대로 둔다.
            self.execution.set_entry_halt(target)
            self.halted = target
        if command == "halt_entries":
            return self._ack(command, identifier, "halted", extra)
        if command == "resume_entries":
            return self._ack(command, identifier, "resumed", extra)
        if command == "flatten":
            return self._dispatch(command, identifier, extra, flatten_position)
        now = self._monotonic()
        if self._last_query is not None and now - self._last_query < self.query_interval:
            return self._ack(command, identifier, "rejected", extra, reason="rate_limited")
        self._last_query = now
        self._dispatch(command, identifier, extra, lambda executor, at: account_report(executor, command))

    def _resume_problem(self):
        state = self.execution.summary()
        if state.get("recovery_required"):
            return "recovery_required"
        if state.get("stop_requested") or state.get("worker_finished"):
            return "execution_stopping"
        self._flattening = [done for done in self._flattening if not done.is_set()]
        return "flatten_in_progress" if self._flattening else None

    def _dispatch(self, command, identifier, extra, work):
        done, halted = threading.Event(), self.halted

        def task(executor, now):
            # 주문 작업자에서 실행된다. 반환한 응답은 주 스레드의 drain()이 기록한다.
            try:
                body = ({"result": "failed", "reason": "execution_worker_stopped"}
                        if executor is None else work(executor, now))
            except Exception as exc:
                reason = str(exc)
                body = {"result": "failed", "error_type": type(exc).__name__,
                        "reason": reason if _WORD.match(reason) else "command_handler_error"}
            finally:
                done.set()
            return self._row(command, identifier, body, extra, halted)

        if not self.execution.submit_operator_task(task):
            return self._ack(command, identifier, "failed", extra, reason="execution_worker_not_running")
        if command == "flatten":
            self._flattening.append(done)

    def summary(self):
        return {"entries_halted": self.halted, "commands_executed": self.executed,
                "commands_ignored": self.ignored}
