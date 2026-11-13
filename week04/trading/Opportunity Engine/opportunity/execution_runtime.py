"""시세 수신과 분리한 단일 모의 주문 작업자. LLM 호출은 하지 않는다.

엔진과 RunRecorder는 호출한 주 스레드만 사용한다. 작업자는 REST 계좌·주문
처리와 자체 상태 기록을 맡고, 결과는 drain()에서 주 스레드로 가져온다.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import math
from queue import Empty, SimpleQueue
import threading
import time

from .models import KST, PairSnapshot, parse_time


class TradeCoordinator:
    """모의 거래를 직렬 처리하고, 선택적으로 확인된 청산 뒤 다음 후보를 기다린다."""

    def __init__(self, config, engine, executor, recorder=None, *, poll_interval=2.0,
                 clock=None, approval_required=False, simulation=False, repeat_after_close=False,
                 approval_is_final=False):
        if not math.isfinite(poll_interval) or poll_interval < 2.0:
            raise ValueError("계좌 조회 간격은 최소 2초여야 합니다.")
        for instrument in (config.stock, config.index):
            if (not approval_is_final and instrument.fee_per_contract is None and
                    getattr(instrument, "fee_rate", None) is None):
                raise ValueError("두 종목의 확인된 수수료 설정이 필요합니다.")
        if getattr(executor, "mode", "DEMO") != "DEMO":
            raise ValueError("DEMO 실행기만 연결할 수 있습니다.")
        if any(type(value) is not bool for value in (approval_required, simulation, repeat_after_close, approval_is_final)):
            raise ValueError("승인·시뮬레이션·재진입 설정은 bool이어야 합니다.")
        if approval_is_final and not approval_required:
            raise ValueError("최종 승인 실행에는 LLM 승인 모드가 필요합니다.")
        if simulation and getattr(getattr(executor, "broker", None), "simulation", False) is not True:
            raise ValueError("시뮬레이션에는 가상 브로커가 필요합니다.")
        self.config, self.engine, self.executor = config, engine, executor
        self.approval_required, self.simulation = approval_required, simulation
        self.approval_is_final = approval_is_final
        self.repeat_after_close = repeat_after_close
        self._approval_consumed = False
        self._synthetic_approval_used = False
        self._decision_ids = set()
        self._approval_candidate_ids = set()
        self.recorder = recorder
        self.poll_interval = float(poll_interval)
        self.clock = clock or (lambda: datetime.now(KST))
        self._owner = threading.get_ident()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._events = SimpleQueue()
        self._thread = None
        self._latest = None
        self._pending = None
        self._admitted = False
        self._candidate_attempts = 0
        self._completed_pairs = 0
        self._cycle_completed = None
        self._stopping = False
        self._stop_reason = None
        self._feed_valid = True
        self._done = False
        self._unfinished = False
        self._fault = None
        self._engine_locked = False
        self._executor_summary = {}
        # 어떤 emit 함수가 주입되어 있었든 작업 스레드에서 기록기를 호출하지 않는다.
        self.executor.emit = self._queue_executor_event
        broker = getattr(self.executor, "broker", None)
        if callable(getattr(broker, "emit", None)):
            # 계좌·주문 오류도 작업자에서는 큐에만 넣고 주 스레드의 drain에서 기록한다.
            broker.emit = self._queue_executor_event
        self.executor.entry_guard = self.entry_guard
        self.executor.snapshot_provider = self.latest_snapshot

    def _assert_owner(self):
        if threading.get_ident() != self._owner:
            raise RuntimeError("이 메서드는 시세 수신 주 스레드에서 호출해야 합니다.")

    def _now(self):
        return parse_time(self.clock())

    def _event(self, status, reason, **extra):
        self._events.put({"status": status, "reason": reason,
                          "execution_mode": "simulated_broker" if self.simulation else "domestic_demo",
                          "llm_used": self._approval_consumed and not self._synthetic_approval_used,
                          "approval_required": self.approval_required,
                          "model_calls_by_coordinator": 0,
                          "observed_at": self._now().isoformat(), **extra})

    def _queue_executor_event(self, event):
        self._events.put(deepcopy(event))

    def start(self):
        self._assert_owner()
        with self._lock:
            if self._thread is not None or self._stopping:
                raise RuntimeError("거래 작업자는 다시 시작할 수 없습니다.")
            self._thread = threading.Thread(target=self._run,
                                            name="nh-demo-pair-execution", daemon=True)
            self._thread.start()
        return self

    def latest_snapshot(self):
        """작업자가 계좌 조회 후 다시 확인할 최신 불변 스냅샷."""
        with self._lock:
            return deepcopy(self._latest) if self._feed_valid else None

    def entry_guard(self):
        """계좌 조회가 진행되는 동안 발생한 종료·수신 단절도 신규 주문에 반영한다."""
        with self._lock:
            return not self._stopping and self._feed_valid and not self._done

    def update_snapshot(self, snapshot):
        self._assert_owner()
        row = PairSnapshot.from_dict(snapshot) if isinstance(snapshot, dict) else snapshot
        if not isinstance(row, PairSnapshot):
            raise TypeError("PairSnapshot 입력이 필요합니다.")
        with self._lock:
            if self._latest and row.observed_at < self._latest.observed_at:
                reversed_clock = True
            else:
                reversed_clock = False
                self._latest = deepcopy(row)
        if reversed_clock:
            self.invalidate_feed("execution_snapshot_clock_reversed")
        self._wake.set()

    def _snapshot_problem(self, candidate, row, now):
        try:
            created, expires = parse_time(candidate["created_at"]), parse_time(candidate["expires_at"])
            if not created <= now < expires:
                return "candidate_expired_or_future"
            if row is None:
                return "latest_snapshot_unavailable"
            if row.data_kind not in ({"synthetic", "live_market"} if self.simulation else {"live_market"}):
                return "live_market_required"
            if not 0 <= (now - row.observed_at).total_seconds() <= self.config.max_quote_age_seconds:
                return "stale_execution_snapshot"
            expected = (self.config.stock.symbol, self.config.index.symbol)
            if (row.stock.symbol, row.index.symbol) != expected:
                return "execution_contract_mismatch"
            if tuple(leg["symbol"] for leg in candidate["legs"]) != expected:
                return "candidate_contract_mismatch"
            quotes = (row.stock, row.index)
            if any(q.quote_time is None or not 0 <= (now-q.quote_time).total_seconds()
                   <= self.config.max_quote_age_seconds for q in quotes):
                return "stale_execution_quote"
            if abs((quotes[0].quote_time-quotes[1].quote_time).total_seconds()) > self.config.max_quote_skew_seconds:
                return "execution_quote_skew"
        except (KeyError, TypeError, ValueError):
            return "invalid_execution_candidate"
        return None

    def _approved_snapshot_problem(self, candidate, row):
        """최종 승인에는 가격 조건 대신 주문할 계약의 일치 여부만 확인한다."""
        try:
            if row is None:
                return "latest_snapshot_unavailable"
            if row.data_kind not in ({"synthetic", "live_market"} if self.simulation else {"live_market"}):
                return "live_market_required"
            expected = (self.config.stock.symbol, self.config.index.symbol)
            if (row.stock.symbol, row.index.symbol) != expected:
                return "execution_contract_mismatch"
            if tuple(leg["symbol"] for leg in candidate["legs"]) != expected:
                return "candidate_contract_mismatch"
        except (KeyError, TypeError, ValueError, AttributeError):
            return "invalid_execution_candidate"
        return None

    def capture(self, event, snapshot=None, now=None):
        """StreamOpportunity 이벤트를 받는다. 반환값은 후보 접수 여부이다."""
        self._assert_owner()
        if snapshot is not None:
            self.update_snapshot(snapshot)
        if event.get("type") == "snapshot":
            self.update_snapshot(event["snapshot"])
            return False
        if event.get("status") in {"stream_reset", "invalid_stream_record"}:
            self.invalidate_feed(event.get("reason", "stream_invalid"))
            return False
        result = event.get("result", event)
        if result.get("status") != "candidate" or not isinstance(result.get("candidate"), dict):
            return False
        at = parse_time(now) if now is not None else self._now()
        candidate = deepcopy(result["candidate"])
        if self.approval_required:
            self._event("execution_candidate_blocked", "llm_approval_required",
                        candidate_id=candidate.get("candidate_id"))
            return False
        return self._admit(candidate, at)

    def submit_reviewed(self, candidate, now=None):
        """검토가 완료된 ENTER만 접수한다. 모델 호출과 승인 생성은 이 모듈 밖의 책임이다."""
        self._assert_owner()
        if not self.approval_required:
            self._event("execution_candidate_blocked", "approval_mode_disabled")
            return False
        at = parse_time(now) if now is not None else self._now()
        candidate = deepcopy(candidate)
        candidate_id = candidate.get("candidate_id") if isinstance(candidate, dict) else None
        problem = None
        try:
            if not isinstance(candidate_id, str) or not candidate_id.strip():
                raise ValueError("invalid_candidate_id")
            decision = candidate["llm_decision"]
            if not isinstance(decision, dict):
                raise ValueError("invalid_approval")
            decision_id = decision.get("decision_id")
            if decision.get("decision") != "ENTER":
                problem = "llm_approval_not_enter"
            elif decision.get("candidate_id") != candidate_id:
                problem = "llm_approval_candidate_mismatch"
            elif not isinstance(decision_id, str) or not decision_id.strip():
                problem = "llm_approval_id_missing"
            elif not isinstance(decision.get("model_version"), str) or not decision["model_version"].strip():
                problem = "llm_approval_model_missing"
            elif decision_id in self._decision_ids or candidate_id in self._approval_candidate_ids:
                problem = "llm_approval_already_consumed"
            synthetic = decision.get("synthetic", False)
            if type(synthetic) is not bool:
                problem = problem or "invalid_synthetic_approval_flag"
            elif synthetic and not self.simulation:
                problem = problem or "synthetic_approval_forbidden"
            reviewed = parse_time(candidate["reviewed_at"])
            created, expires = parse_time(candidate["created_at"]), parse_time(candidate["expires_at"])
            if not created <= reviewed <= at:
                problem = problem or "llm_approval_review_time_invalid"
            expires = min(expires, parse_time(decision["valid_until"]))
            if self.approval_is_final and not created <= reviewed < expires:
                problem = problem or "llm_approval_expired_or_future"
            elif not self.approval_is_final and not created <= at < expires:
                problem = problem or "llm_approval_expired_or_future"
            candidate["expires_at"] = expires.isoformat()
        except (KeyError, TypeError, ValueError, OverflowError):
            problem = problem or "invalid_llm_approval"
        if problem:
            self._event("execution_candidate_blocked", problem, candidate_id=candidate_id)
            return False
        return self._admit(candidate, at, approval=decision)

    def _admit(self, candidate, at, *, approval=None):
        """최종 LLM 승인은 전략을 재판단하지 않고 주문 작업자에게 전달한다."""
        if self.approval_required and approval is None:
            self._event("execution_candidate_blocked", "llm_approval_required",
                        candidate_id=candidate.get("candidate_id"))
            return False
        with self._lock:
            if (self._thread is None or self._stopping or self._done or self._unfinished or
                    self._admitted or not self._feed_valid):
                allowed = False
            else:
                allowed = True
        if not allowed:
            self._event("execution_candidate_blocked", "coordinator_not_accepting",
                        candidate_id=candidate.get("candidate_id"))
            return False
        # 엔진의 최신 호가와 계산은 오직 주 스레드에서 접근한다.
        row = deepcopy(self.engine.latest) if self.engine.latest is not None else self.latest_snapshot()
        if self.approval_is_final:
            if row is None:
                try:
                    row = PairSnapshot.from_dict(candidate["snapshot"])
                except (KeyError, TypeError, ValueError):
                    row = None
            problem = self._approved_snapshot_problem(candidate, row)
            check = candidate.get("trade_estimate", {})
        else:
            problem = self._snapshot_problem(candidate, row, at)
        if problem is None and not self.approval_is_final:
            try:
                check = self.engine._trade_evaluation(candidate, row, at)
                if not check.get("ready"):
                    problem = check.get("reason", "entry_revalidation_failed")
            except (KeyError, TypeError, ValueError, OverflowError):
                problem = "invalid_execution_candidate"
        if problem:
            self._event("execution_candidate_blocked", problem,
                        candidate_id=candidate.get("candidate_id"))
            return False
        candidate["snapshot"] = row.to_dict()
        candidate["trade_estimate"] = deepcopy(check)
        candidate["decision_source"] = "llm_approved" if approval is not None else "quant_only"
        # worker가 시작하기 전에 후속 후보를 차단한다.
        self.engine.set_position_active(True, at)
        self._engine_locked = True
        with self._lock:
            self._admitted = True
            self._candidate_attempts += 1
            if approval is not None:
                self._decision_ids.add(approval["decision_id"])
                self._approval_candidate_ids.add(candidate["candidate_id"])
                self._approval_consumed = True
                self._synthetic_approval_used = approval.get("synthetic", False)
            self._latest = row
            self._pending = candidate
        self._event("execution_candidate_queued", ("llm_approval_final" if self.approval_is_final else
                    "llm_candidate_revalidated" if approval is not None else "quant_candidate_revalidated"),
                    candidate_id=candidate.get("candidate_id"))
        self._wake.set()
        return True

    def invalidate_feed(self, reason="stream_disconnected"):
        self._assert_owner()
        with self._lock:
            self._feed_valid = False
            self._latest = None
        self.request_stop(reason)

    def request_stop(self, reason="shutdown"):
        self._assert_owner()
        with self._lock:
            if not self._stopping:
                self._stopping = True
                self._stop_reason = str(reason)
        self._wake.set()

    def _save_summary(self):
        result = deepcopy(self.executor.summary())
        with self._lock:
            self._executor_summary = result
        return result

    def _poll_delay(self, state):
        delay = state.get("account_poll_delay_seconds", 0.0)
        if not isinstance(delay, (int, float)) or isinstance(delay, bool) or not math.isfinite(delay):
            delay = 0.0
        return max(self.poll_interval, float(delay))

    @staticmethod
    def _active(summary):
        return bool(summary.get("position_active", summary.get("active", False)))

    def _complete_cycle(self, state, candidate_id):
        # 이전 거래의 CLOSED나 주문 실패 후 비보유를 이번 청산 완료로 취급하지 않는다.
        if (not candidate_id or state.get("candidate_id") != candidate_id or
                state.get("phase") != "CLOSED" or state.get("flat_verified") is not True or
                state.get("recovery_required") or self._active(state)):
            return False
        with self._lock:
            self._completed_pairs += 1
            resume = (self.repeat_after_close and not self._stopping and
                      self._feed_valid and not self._unfinished)
            if resume:
                self._cycle_completed = candidate_id
        if resume:
            self._event("execution_cycle_completed", "flat_verified_waiting_for_next_signal",
                        candidate_id=candidate_id)
        return resume

    def _run(self):
        exit_requested = False
        candidate_id = None
        next_poll = 0.0
        try:
            self._save_summary()
            while True:
                with self._lock:
                    candidate, self._pending = self._pending, None
                    stopping = self._stopping
                    reason = self._stop_reason
                if candidate is not None:
                    candidate_id = candidate.get("candidate_id")
                    row, at = self.latest_snapshot(), self._now()
                    if self.approval_is_final:
                        if row is None:
                            row = PairSnapshot.from_dict(candidate["snapshot"])
                        problem = self._approved_snapshot_problem(candidate, row)
                    else:
                        problem = self._snapshot_problem(candidate, row, at)
                    if not self.entry_guard():
                        problem = "execution_stopping"
                    if problem:
                        self._event("execution_candidate_blocked", problem,
                                    candidate_id=candidate.get("candidate_id"))
                    else:
                        candidate["snapshot"] = row.to_dict()
                        self.executor.enter(candidate, now=at)
                    state = self._save_summary()
                    next_poll = time.monotonic() + self._poll_delay(state)
                    if not self._active(state):
                        if self._complete_cycle(state, candidate_id):
                            continue
                        break
                else:
                    with self._lock:
                        state = deepcopy(self._executor_summary)
                if state.get("recovery_required"):
                    break
                if self._active(state):
                    observe = getattr(self.executor, "observe_market", None)
                    if callable(observe):
                        observe(self.latest_snapshot(), now=self._now())
                        state = self._save_summary()
                if stopping and not self._active(state):
                    break
                # 종료 요청은 주문·조회 대기 중에도 한 번만 반영한다.
                if stopping and not exit_requested:
                    self.executor.force_exit(reason or "shutdown", now=self._now())
                    exit_requested = True
                    state = self._save_summary()
                    next_poll = time.monotonic() + self._poll_delay(state)
                    if state.get("recovery_required"):
                        break
                    if not self._active(state):
                        self._complete_cycle(state, candidate_id)
                        break
                if self._active(state) and time.monotonic() >= next_poll:
                    self.executor.step(snapshot=self.latest_snapshot(), now=self._now())
                    state = self._save_summary()
                    next_poll = time.monotonic() + self._poll_delay(state)
                    if state.get("recovery_required"):
                        break
                    if not self._active(state):
                        if self._complete_cycle(state, candidate_id):
                            continue
                        break
                wait = max(0.0, next_poll-time.monotonic()) if self._active(state) else self.poll_interval
                self._wake.wait(wait)
                self._wake.clear()
        except Exception as exc:
            # 알 수 없는 예외 뒤 주문을 재시도하거나 성공으로 간주하지 않는다.
            with self._lock:
                self._fault = type(exc).__name__
                self._unfinished = True
            self._event("execution_worker_failed", "execution_state_requires_review",
                        error_type=type(exc).__name__)
        finally:
            try:
                self._save_summary()
                self.executor.close()
            except Exception as exc:
                with self._lock:
                    self._fault = type(exc).__name__
                    self._unfinished = True
                self._event("execution_worker_failed", "execution_close_requires_review",
                            error_type=type(exc).__name__)
            with self._lock:
                self._done = True
            self._event("execution_worker_stopped", "worker_finished")

    def drain(self):
        """작업자 결과를 주 스레드에서 기록하고, 확인된 평탄 상태만 엔진에 반영한다."""
        self._assert_owner()
        events = []
        while True:
            try:
                event = self._events.get_nowait()
            except Empty:
                break
            events.append(event)
            if self.recorder is not None:
                self.recorder.emit("events", event)
        with self._lock:
            completed = self._cycle_completed
        # 완료 표식보다 오래된 요약을 읽고 표식을 잃지 않도록 이 순서를 유지한다.
        state = self.summary()
        cycle_flat = (completed is not None and completed == state.get("candidate_id") and
                      state.get("phase") == "CLOSED" and state.get("flat_verified") is True)
        if (self._engine_locked and (state["worker_finished"] or cycle_flat) and
                not state["recovery_required"] and not self._active(state)):
            at = self._now()
            if self.engine.last_seen is not None:
                at = max(at, self.engine.last_seen)
            self.engine.set_position_active(False, at)
            self._engine_locked = False
            if cycle_flat:
                with self._lock:
                    self._cycle_completed = None
                    if not self._stopping and not self._done and self._feed_valid and not self._unfinished:
                        self._admitted = False
                self._wake.set()
        return events

    def join(self, timeout=60.0):
        self._assert_owner()
        if not math.isfinite(timeout) or not 0 <= timeout <= 60:
            raise ValueError("종료 대기는 0~60초 범위여야 합니다.")
        if self._thread is None:
            return True
        self._thread.join(timeout)
        finished = not self._thread.is_alive()
        if not finished:
            with self._lock:
                self._unfinished = True
            self._event("execution_shutdown_incomplete", "shutdown_timeout")
        return finished

    def summary(self):
        with self._lock:
            result = deepcopy(self._executor_summary)
            result.update(execution_mode="simulated_broker" if self.simulation else "domestic_demo",
                          llm_used=self._approval_consumed and not self._synthetic_approval_used,
                          llm_use_basis=("synthetic_approval" if self._synthetic_approval_used else
                                         "configured_review_approval") if self._approval_consumed else "not_used",
                          approval_required=self.approval_required,
                           approval_is_final=self.approval_is_final,
                          approval_consumed=self._approval_consumed,
                          synthetic_approval_used=self._synthetic_approval_used,
                          model_calls_by_coordinator=0,
                          candidate_attempts=self._candidate_attempts,
                          completed_pairs=self._completed_pairs,
                          repeat_after_close=self.repeat_after_close,
                          worker_finished=self._done, stop_requested=self._stopping,
                          stop_reason=self._stop_reason, worker_error=self._fault,
                          account_poll_interval_seconds=self.poll_interval)
            result["recovery_required"] = bool(result.get("recovery_required") or self._unfinished)
            return result
