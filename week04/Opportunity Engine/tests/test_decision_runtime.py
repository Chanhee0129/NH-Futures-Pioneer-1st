"""외부 모델·계좌 없이 판단 계약, 비동기 응답, 승인 전달 경계를 검사한다."""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import sys
import threading
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.decision_contract import candidate_fingerprint
from opportunity.decision_runtime import DecisionCoordinator
from opportunity.decision_providers import DecisionProviderError
from opportunity.engine import OpportunityEngine
from tests.helpers import config, shock, warm_engine


class Recorder:
    def __init__(self):
        self.owner = threading.get_ident()
        self.rows = []

    def emit(self, name, value):
        assert threading.get_ident() == self.owner
        assert name in {"events", "llm_decisions", "reviewed_candidates"}
        self.rows.append((name, deepcopy(value)))


class Execution:
    simulation = True

    def __init__(self):
        self.owner = threading.get_ident()
        self.calls = []

    def submit_reviewed(self, candidate, now=None):
        assert threading.get_ident() == self.owner
        self.calls.append((deepcopy(candidate), now))
        return True


class Provider:
    synthetic = True
    model_version = "mock:decision-v1"

    def __init__(self, decision="ENTER", *, delayed=False, modify=None, fail=False):
        self.decision, self.modify, self.fail = decision, modify, fail
        self.entered = threading.Event()
        self.release = threading.Event()
        self.returned = threading.Event()
        self.owner = threading.get_ident()
        self.request = None
        if not delayed:
            self.release.set()

    def review(self, request):
        assert threading.get_ident() != self.owner
        self.request = request
        self.entered.set()
        try:
            assert self.release.wait(2)
            if self.fail:
                raise RuntimeError("secret_token_must_not_be_recorded")
            response = {"schema_version": 1, "candidate_id": request["candidate_id"],
                        "candidate_fingerprint": request["candidate_fingerprint"],
                        "decision_id": "decision:" + request["candidate_id"],
                        "decision": self.decision, "reason": "합성 계약 검사",
                        "valid_until": request["expires_at"], "model_version": self.model_version,
                        "evidence": [{"source": "synthetic:test", "published_at": request["requested_at"],
                                      "collected_at": request["requested_at"]}]}
            if self.modify:
                self.modify(response)
            return response
        finally:
            self.returned.set()


@pytest.fixture
def setup():
    resources = []

    def make(*, provider=None, execution=None):
        cfg = config()
        engine = OpportunityEngine(cfg)
        rows, _ = warm_engine(engine)
        row = shock(rows)
        event = engine.update(row)
        assert event["status"] == "candidate"
        clock = [row.observed_at]
        provider = provider or Provider()
        execution = execution or Execution()
        recorder = Recorder()
        coordinator = DecisionCoordinator(cfg, engine, execution, provider, recorder, clock=lambda: clock[0])
        resources.append((coordinator, provider))
        return coordinator, provider, execution, engine, event, clock, recorder

    yield make
    for coordinator, provider in resources:
        provider.release.set()
        coordinator.close(timeout=1)


def finish(coordinator, provider):
    assert provider.returned.wait(1)
    deadline = time.monotonic() + 1
    events = []
    while coordinator.summary()["decision_pending"] and time.monotonic() < deadline:
        events.extend(coordinator.poll())
        time.sleep(0.001)
    assert not coordinator.summary()["decision_pending"]
    return events


def reasons(recorder):
    return [row.get("reason") for name, row in recorder.rows if name == "events"]


def test_enter_revalidates_and_forwards_complete_decision_metadata(setup):
    coordinator, provider, execution, engine, event, clock, recorder = setup()
    assert coordinator.capture({"type": "engine", "result": event})
    finish(coordinator, provider)
    assert len(execution.calls) == 1
    reviewed, at = execution.calls[0]
    decision = reviewed["llm_decision"]
    assert decision["decision_id"] == "decision:" + event["candidate"]["candidate_id"]
    assert decision["valid_until"] == event["candidate"]["expires_at"]
    assert decision["model_version"] == provider.model_version
    assert decision["synthetic"] is True
    assert reviewed["execution_allowed"] is False
    assert engine.pending_candidate is None
    assert coordinator.summary()["provider_calls"] == 1
    assert coordinator.summary()["mock_decisions"] == 1
    assert coordinator.summary()["llm_calls"] == 0
    assert coordinator.summary()["approvals_submitted"] == 1


@pytest.mark.parametrize("decision,expected", [("REJECT", "rejected"), ("WAIT", "waiting")])
def test_non_enter_decision_never_reaches_execution(setup, decision, expected):
    coordinator, provider, execution, engine, event, _, _ = setup(provider=Provider(decision))
    assert coordinator.capture(event)
    events = finish(coordinator, provider)
    assert any(item["status"] == expected for item in events)
    assert not execution.calls
    assert (engine.pending_candidate is not None) is (decision == "WAIT")


def test_slow_provider_keeps_owner_free_and_candidate_is_not_submitted_twice(setup):
    coordinator, provider, execution, engine, event, _, recorder = setup(provider=Provider(delayed=True))
    assert coordinator.capture(event)
    assert provider.entered.wait(1)
    assert coordinator.poll() == []
    assert not coordinator.capture(event)
    assert engine.refresh_quotes(engine.latest)["status"] == "quote_refreshed"
    assert "duplicate_candidate" in reasons(recorder)
    provider.release.set()
    finish(coordinator, provider)
    coordinator.poll()
    assert len(execution.calls) == 1
    assert coordinator.summary()["provider_calls"] == 1


@pytest.mark.parametrize("field,value,reason", [
    ("candidate_id", "other", "decision_candidate_mismatch"),
    ("candidate_fingerprint", "0" * 64, "decision_candidate_mismatch"),
    ("schema_version", True, "invalid_decision_schema"),
    ("decision", "BUY", "invalid_decision_action"),
    ("decision_id", "", "invalid_decision_id"),
    ("model_version", "other-model", "decision_model_mismatch"),
    ("evidence", [], "missing_decision_evidence"),
    ("valid_until", "2099-01-01T00:00:00+09:00", "decision_validity_extended"),
])
def test_invalid_response_is_blocked(setup, field, value, reason):
    provider = Provider(modify=lambda response: response.update({field: value}))
    coordinator, provider, execution, _, event, _, recorder = setup(provider=provider)
    assert coordinator.capture(event)
    finish(coordinator, provider)
    assert not execution.calls
    assert reason in reasons(recorder)


def test_original_pending_candidate_mutation_is_rejected(setup):
    coordinator, provider, execution, engine, event, _, recorder = setup(provider=Provider(delayed=True))
    assert coordinator.capture(event)
    assert provider.entered.wait(1)
    engine.pending_candidate["legs"][0]["quantity"] += 1
    provider.release.set()
    finish(coordinator, provider)
    assert not execution.calls
    assert "candidate_replaced_or_modified" in reasons(recorder)


def test_provider_request_mutation_does_not_change_engine_candidate(setup):
    coordinator, provider, execution, engine, event, _, _ = setup(provider=Provider(delayed=True))
    fingerprint = candidate_fingerprint(engine.pending_candidate)
    assert coordinator.capture(event)
    assert provider.entered.wait(1)
    provider.request["candidate"]["legs"][0]["quantity"] += 1
    provider.request["history"][0]["source"] = "changed-by-provider"
    assert candidate_fingerprint(engine.pending_candidate) == fingerprint
    assert engine.history[0].source != "changed-by-provider"
    provider.release.set()
    finish(coordinator, provider)
    assert len(execution.calls) == 1


def test_response_after_expiry_is_rejected(setup):
    coordinator, provider, execution, _, event, clock, recorder = setup(provider=Provider(delayed=True))
    assert coordinator.capture(event)
    assert provider.entered.wait(1)
    clock[0] += timedelta(seconds=31)
    provider.release.set()
    finish(coordinator, provider)
    assert not execution.calls
    assert "decision_expired_or_future" in reasons(recorder)


def test_approval_is_blocked_if_latest_quote_went_stale(setup):
    coordinator, provider, execution, _, event, clock, recorder = setup(provider=Provider(delayed=True))
    assert coordinator.capture(event)
    assert provider.entered.wait(1)
    clock[0] += timedelta(seconds=6)
    provider.release.set()
    finish(coordinator, provider)
    assert not execution.calls
    assert any(row.get("status") == "decision_blocked" for _, row in recorder.rows)


def test_close_is_bounded_and_late_approval_is_never_applied(setup):
    coordinator, provider, execution, engine, event, _, _ = setup(provider=Provider(delayed=True))
    assert coordinator.capture(event)
    assert provider.entered.wait(1)
    start = time.monotonic()
    assert coordinator.close(timeout=0) is False
    assert time.monotonic() - start < 0.5
    assert coordinator._thread.daemon
    provider.release.set()
    assert coordinator.close(timeout=1)
    coordinator.poll()
    assert not execution.calls
    assert engine.pending_candidate is not None


def test_provider_exception_does_not_leak_or_retry(setup):
    coordinator, provider, execution, _, event, _, recorder = setup(provider=Provider(fail=True))
    assert coordinator.capture(event)
    finish(coordinator, provider)
    assert "decision_provider_failed" in reasons(recorder)
    assert "secret_token" not in repr(recorder.rows)
    assert not coordinator.capture(event)
    assert not execution.calls
    assert coordinator.summary()["provider_calls"] == 1


@pytest.mark.parametrize("reason", ["llm_review_validation_failed", "llm_review_expired",
                                   "llm_quant_recheck_failed", "llm_review_unavailable"])
def test_classified_provider_failure_reaches_event_without_exception_text_or_retry(setup, reason):
    class FailingProvider(Provider):
        def review(self, request):
            self.request = request
            self.entered.set()
            try:
                raise DecisionProviderError("PRIVATE_API_KEY_RESPONSE_TEXT", failure_reason=reason)
            finally:
                self.returned.set()

    coordinator, provider, execution, _, event, _, recorder = setup(provider=FailingProvider())
    assert coordinator.capture(event)
    events = finish(coordinator, provider)
    assert any(row.get("reason") == reason for row in events)
    assert reason in reasons(recorder)
    assert "PRIVATE_API_KEY_RESPONSE_TEXT" not in repr(recorder.rows)
    assert not execution.calls
    assert coordinator.summary()["provider_calls"] == 1
    assert not coordinator.capture(event)


@pytest.mark.parametrize("tampered", ["PRIVATE_ACCESS_TOKEN_NEVER_REAL", [], {"secret": "PRIVATE"}])
def test_tampered_provider_error_reason_is_not_exposed(setup, tampered):
    class FailingProvider(Provider):
        def review(self, request):
            self.entered.set()
            try:
                error = DecisionProviderError("PRIVATE_ERROR_BODY")
                error.failure_reason = tampered
                raise error
            finally:
                self.returned.set()

    coordinator, provider, execution, _, event, _, recorder = setup(provider=FailingProvider())
    assert coordinator.capture(event)
    finish(coordinator, provider)
    assert "decision_provider_failed" in reasons(recorder)
    assert "PRIVATE" not in repr(recorder.rows)
    assert not execution.calls
    assert coordinator.summary()["provider_calls"] == 1


def test_arbitrary_exception_cannot_spoof_public_failure_classification(setup):
    class FailingProvider(Provider):
        def review(self, request):
            self.entered.set()
            try:
                error = RuntimeError("PRIVATE_ERROR_BODY")
                error.failure_reason = "llm_review_validation_failed"
                raise error
            finally:
                self.returned.set()

    coordinator, provider, execution, _, event, _, recorder = setup(provider=FailingProvider())
    assert coordinator.capture(event)
    finish(coordinator, provider)
    assert "decision_provider_failed" in reasons(recorder)
    assert "llm_review_validation_failed" not in reasons(recorder)
    assert "PRIVATE" not in repr(recorder.rows)
    assert not execution.calls


def test_mock_is_blocked_before_real_execution_or_model_call(setup):
    execution = Execution()
    execution.simulation = False
    coordinator, provider, execution, _, event, _, recorder = setup(execution=execution)
    assert not coordinator.capture(event)
    assert not provider.entered.is_set()
    assert "synthetic_decision_requires_simulation" in reasons(recorder)


def test_response_cannot_spoof_provider_synthetic_identity(setup):
    provider = Provider(modify=lambda response: response.update(synthetic=False))
    coordinator, provider, execution, _, event, _, _ = setup(provider=provider)
    assert coordinator.capture(event)
    finish(coordinator, provider)
    assert execution.calls[0][0]["llm_decision"]["synthetic"] is True


def test_provider_identity_change_during_review_is_blocked(setup):
    coordinator, provider, execution, _, event, _, recorder = setup(provider=Provider(delayed=True))
    assert coordinator.capture(event)
    assert provider.entered.wait(1)
    provider.synthetic = False
    provider.release.set()
    finish(coordinator, provider)
    assert not execution.calls
    assert "provider_identity_changed" in reasons(recorder)


def test_provider_review_does_not_imply_an_actual_model_call(setup):
    provider = Provider()
    provider.synthetic, provider.model_version = False, "offline-provider-contract-test"
    coordinator, provider, execution, _, event, _, _ = setup(provider=provider)
    assert coordinator.capture(event)
    finish(coordinator, provider)
    assert coordinator.summary()["provider_calls"] == 1
    assert coordinator.summary()["llm_calls"] is None
    assert coordinator.summary()["mock_decisions"] == 0
    assert execution.calls[0][0]["llm_decision"]["synthetic"] is False


@pytest.mark.parametrize("measured,expected", [(0, 0), (2, 2), (-1, None), (True, None), ("2", None)])
def test_actual_model_call_count_comes_only_from_provider(setup, measured, expected):
    provider = Provider()
    provider.synthetic, provider.model_version = False, "offline-provider-contract-test"
    provider.llm_calls = measured
    coordinator, provider, _, _, event, _, _ = setup(provider=provider)
    assert coordinator.capture(event)
    finish(coordinator, provider)
    assert coordinator.summary()["provider_calls"] == 1
    assert coordinator.summary()["llm_calls"] == expected


def test_future_evidence_is_rejected(setup):
    def future(response):
        response["evidence"][0]["collected_at"] = "2099-01-01T00:00:00+09:00"
    coordinator, provider, execution, _, event, _, recorder = setup(provider=Provider(modify=future))
    assert coordinator.capture(event)
    finish(coordinator, provider)
    assert not execution.calls
    assert "future_decision_evidence" in reasons(recorder)


def test_expired_capture_never_calls_provider(setup):
    coordinator, provider, execution, _, event, clock, _ = setup()
    clock[0] += timedelta(seconds=31)
    assert not coordinator.capture(event)
    assert coordinator.summary()["provider_calls"] == 0


def test_only_owner_thread_can_poll(setup):
    coordinator, _, _, _, _, _, _ = setup()
    errors = []
    def other_thread():
        try:
            coordinator.poll()
        except RuntimeError as exc:
            errors.append(type(exc).__name__)
    thread = threading.Thread(target=other_thread)
    thread.start()
    thread.join(1)
    assert errors == ["RuntimeError"]
