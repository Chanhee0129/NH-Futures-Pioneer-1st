"""판단 제공자의 느린 응답을 시세 수신과 분리하고 승인만 주문 연결기에 전달한다."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import math
from queue import Empty, Full, Queue, SimpleQueue
import threading

from .decision_contract import (DecisionContractError, build_decision_request,
                                candidate_fingerprint, validate_decision_response)
from .decision_providers import public_failure_reason
from .models import KST, parse_time


class DecisionCoordinator:
    """엔진·기록기·주문 연결기의 메서드는 소유 스레드에서만 호출한다."""

    def __init__(self, config, engine, execution, provider, recorder=None, clock=None, *,
                 approval_is_final=False):
        if type(approval_is_final) is not bool:
            raise ValueError("approval_is_final must be bool")
        if type(getattr(provider, "synthetic", None)) is not bool:
            raise ValueError("provider.synthetic must be bool")
        version = getattr(provider, "model_version", None)
        if not isinstance(version, str) or not version.strip() or len(version) > 256:
            raise ValueError("provider.model_version must be a nonempty string")
        if not callable(getattr(provider, "review", None)):
            raise ValueError("provider.review must be callable")
        self.config, self.engine, self.execution = config, engine, execution
        self.provider, self.recorder = provider, recorder
        self.approval_is_final = approval_is_final
        self.clock = clock or (lambda: datetime.now(KST))
        self.synthetic, self.model_version = provider.synthetic, version
        self._owner = threading.get_ident()
        self._lock = threading.Lock()
        self._requests = Queue(maxsize=1)
        self._results = SimpleQueue()
        self._stop = threading.Event()
        self._stop_reason = None
        self._thread = None
        self._active = None
        self._seen_candidates, self._seen_decisions = set(), set()
        self._counts = {"requests_submitted": 0, "provider_calls": 0, "mock_decisions": 0,
                        "decisions_applied": 0,
                        "approvals_submitted": 0, "responses_blocked": 0}

    def _assert_owner(self):
        if threading.get_ident() != self._owner:
            raise RuntimeError("판단 연결기는 시세 수신 주 스레드에서 호출해야 합니다.")

    def _now(self):
        return parse_time(self.clock())

    def _count(self, key):
        with self._lock:
            self._counts[key] += 1

    def _event(self, status, reason, **extra):
        row = {"status": status, "reason": reason, "observed_at": self._now().isoformat(),
               "model_version": self.model_version, "synthetic": self.synthetic, **extra}
        if self.recorder is not None:
            self.recorder.emit("events", row)
        return row

    def _blocked(self, reason, candidate_id=None):
        self._count("responses_blocked")
        return self._event("decision_response_blocked", reason, candidate_id=candidate_id)

    def _provider_problem(self):
        if (type(getattr(self.provider, "synthetic", None)) is not bool or
                self.provider.synthetic != self.synthetic or
                getattr(self.provider, "model_version", None) != self.model_version):
            return "provider_identity_changed"
        if self.synthetic and getattr(self.execution, "simulation", None) is not True:
            return "synthetic_decision_requires_simulation"
        return None

    def capture(self, event):
        """candidate만 접수한다. 시세 갱신은 실행 연결기에 별도로 전달한다."""
        self._assert_owner()
        result = event.get("result", event) if isinstance(event, dict) else {}
        if result.get("status") != "candidate" or not isinstance(result.get("candidate"), dict):
            return False
        candidate = result["candidate"]
        candidate_id = candidate.get("candidate_id")
        if self._stop.is_set():
            self._blocked("decision_coordinator_stopped", candidate_id)
            return False
        problem = self._provider_problem()
        if problem:
            self._blocked(problem, candidate_id)
            return False
        if not isinstance(candidate_id, str):
            self._blocked("invalid_candidate_id")
            return False
        if candidate_id in self._seen_candidates:
            self._blocked("duplicate_candidate", candidate_id)
            return False
        if self._active is not None:
            self._blocked("decision_worker_busy", candidate_id)
            return False
        try:
            request = build_decision_request(candidate, self.engine.history, self._now())
            pending = self.engine.pending_candidate
            if not pending or candidate_fingerprint(pending) != request["candidate_fingerprint"]:
                raise DecisionContractError("candidate_replaced_or_modified")
        except (DecisionContractError, ValueError, TypeError, KeyError):
            self._blocked("invalid_or_inactive_candidate", candidate_id)
            return False
        self._active = request
        self._seen_candidates.add(candidate_id)
        self._requests.put_nowait(deepcopy(request))
        self._count("requests_submitted")
        self._event("decision_requested", "candidate_submitted", candidate_id=candidate_id,
                    candidate_fingerprint=request["candidate_fingerprint"],
                    requested_at=request["requested_at"], expires_at=request["expires_at"])
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="opportunity-decision", daemon=True)
            self._thread.start()
        return True

    def _run(self):
        while not self._stop.is_set():
            request = self._requests.get()
            if request is None or self._stop.is_set():
                break
            self._count("provider_calls")
            try:
                response = deepcopy(self.provider.review(deepcopy(request)))
                outcome = {"request": request, "response": response}
            except Exception as exc:
                # 예외 원문·서버 응답·인증정보를 작업 결과에 담지 않는다.
                outcome = {"request": request, "error": public_failure_reason(exc)}
            if self._stop.is_set():
                break
            self._results.put(outcome)

    def poll(self):
        """도착한 응답을 현재 후보·시세에 대조하고 승인 후보를 주문기로 전달한다."""
        self._assert_owner()
        events = []
        while True:
            try:
                outcome = self._results.get_nowait()
            except Empty:
                break
            request = outcome["request"]
            candidate_id = request["candidate_id"]
            active, self._active = self._active, None
            if self._stop.is_set():
                events.append(self._blocked("decision_coordinator_stopped", candidate_id))
                continue
            if active is None or active["candidate_fingerprint"] != request["candidate_fingerprint"]:
                events.append(self._blocked("unexpected_decision_response", candidate_id))
                continue
            if "error" in outcome:
                if outcome["error"] != "decision_provider_failed":
                    # Preserve the aggregate audit event for existing monitors,
                    # alongside the classified failure; count the block once.
                    events.append(self._event("decision_provider_error", "decision_provider_failed",
                                              candidate_id=candidate_id,
                                              failure_reason=outcome["error"]))
                events.append(self._blocked(outcome["error"], candidate_id))
                continue
            problem = self._provider_problem()
            if problem:
                events.append(self._blocked(problem, candidate_id))
                continue
            at = self._now()
            try:
                decision = validate_decision_response(outcome["response"], request, at, self.model_version)
                pending = self.engine.pending_candidate
                if not pending or candidate_fingerprint(pending) != request["candidate_fingerprint"]:
                    raise DecisionContractError("candidate_replaced_or_modified")
                if decision["decision_id"] in self._seen_decisions:
                    raise DecisionContractError("duplicate_decision_id")
            except DecisionContractError as exc:
                events.append(self._blocked(str(exc), candidate_id))
                continue
            self._seen_decisions.add(decision["decision_id"])
            decision["synthetic"] = self.synthetic
            if self.synthetic:
                self._count("mock_decisions")
            if self.recorder is not None:
                self.recorder.emit("llm_decisions", {**decision, "received_at": at.isoformat()})
            check = getattr(self.provider, "recheck_risk", None)
            if not self.approval_is_final and decision["decision"] == "ENTER" and callable(check):
                try:
                    allowed = check(deepcopy(pending), deepcopy(self.engine.latest), at) is True
                except Exception:
                    allowed = False
                if not allowed:
                    events.append(self._blocked("additional_risk_recheck_failed", candidate_id))
                    continue
            if self.approval_is_final:
                native = self.engine.accept_decision(deepcopy(decision), at, recheck_market=False)
            else:
                native = self.engine.accept_decision(deepcopy(decision), at)
            self._count("decisions_applied")
            if self.recorder is not None:
                self.recorder.emit("events", native)
            events.append(native)
            if native.get("status") == "reviewed_candidate":
                if self.approval_is_final:
                    events.append(self._event("decision_approved", "llm_approved_direct_entry",
                                              candidate_id=candidate_id, decision_id=decision["decision_id"]))
                reviewed = native["candidate"]
                if self.recorder is not None:
                    self.recorder.emit("reviewed_candidates", reviewed)
                try:
                    accepted = self.execution.submit_reviewed(deepcopy(reviewed), now=at)
                except Exception:
                    # 부작용 발생 여부를 알 수 없어 동일 승인을 재시도하지 않는다.
                    events.append(self._blocked("execution_submission_failed", candidate_id))
                    self.request_stop("execution_submission_failed")
                    continue
                if accepted:
                    self._count("approvals_submitted")
                events.append(self._event("decision_execution_submitted" if accepted else "decision_execution_blocked",
                                          "reviewed_candidate_forwarded" if accepted else "execution_declined_candidate",
                                          candidate_id=candidate_id, decision_id=decision["decision_id"]))
        return events

    def request_stop(self, reason="shutdown"):
        self._assert_owner()
        if not self._stop.is_set():
            self._stop_reason = str(reason)
            self._stop.set()
            self._active = None
            try:
                self._requests.put_nowait(None)
            except Full:
                pass
            self._event("decision_stopped", "stop_requested", stop_reason=self._stop_reason)

    def close(self, timeout=0.0):
        """늦은 승인을 차단하고 최대 60초만 기다린다. 잔여 작업자는 daemon이다."""
        self._assert_owner()
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 <= timeout <= 60:
            raise ValueError("판단 작업자 종료 대기는 0~60초 범위여야 합니다.")
        self.request_stop()
        if self._thread is not None:
            self._thread.join(timeout)
        return self._thread is None or not self._thread.is_alive()

    def summary(self):
        with self._lock:
            counts = dict(self._counts)
        # review() 1회가 캐시 적중이면 모델 0회, 여러 분석을 거치면 모델 여러 회일 수 있다.
        # 제공자가 실측 횟수를 제공하지 않으면 호출 수를 추정하지 않는다.
        try:
            measured = getattr(self.provider, "llm_calls", None)
        except Exception:
            measured = None
        llm_calls = 0 if self.synthetic else (measured if type(measured) is int and measured >= 0 else None)
        return {**counts, "llm_calls": llm_calls,
                "model_version": self.model_version, "synthetic": self.synthetic,
                "approval_is_final": self.approval_is_final,
                "decision_pending": self._active is not None,
                "decision_stopped": self._stop.is_set(), "decision_stop_reason": self._stop_reason,
                "decision_worker_running": self._thread is not None and self._thread.is_alive()}
