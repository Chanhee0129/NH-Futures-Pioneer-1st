"""공통 판단 제공자 계약을 검사한다. 모델·뉴스·계좌의 외부 호출은 없다."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from opportunity.decision_contract import build_decision_request, validate_decision_response
from opportunity.decision_providers import (ConfiguredDecisionProvider, DecisionProviderError,
                                            MockDecisionProvider)
from opportunity.models import KST
from tests.helpers import config


AT = datetime(2026, 11, 9, 10, 0, 0, tzinfo=KST)


@pytest.fixture
def request_packet():
    candidate = {"candidate_id": "candidate-one", "created_at": AT.isoformat(),
                 "expires_at": (AT+timedelta(seconds=30)).isoformat()}
    return build_decision_request(candidate, [], AT)


@pytest.mark.parametrize("action", ["ENTER", "REJECT", "WAIT"])
def test_mock_uses_same_schema_and_identifies_synthetic_evidence(request_packet, action):
    provider = MockDecisionProvider(action, clock=lambda: AT)
    response = provider.review(request_packet)
    checked = validate_decision_response(response, request_packet, AT, provider.model_version)
    assert provider.synthetic is True
    assert provider.llm_calls == 0
    assert checked["decision"] == action
    assert checked["evidence"][0]["source"].startswith("simulated://")
    assert checked["evidence"][0]["published_at"] == AT.isoformat()
    assert checked["valid_until"] == request_packet["expires_at"]


def test_mock_rejects_changed_candidate_and_expiry_instead_of_approving(request_packet):
    provider = MockDecisionProvider()
    changed = deepcopy(request_packet)
    changed["candidate"]["changed_after_freeze"] = True
    with pytest.raises(DecisionProviderError, match="invalid_decision_request"):
        provider.review(changed)
    provider = MockDecisionProvider(clock=lambda: AT+timedelta(seconds=30))
    with pytest.raises(DecisionProviderError, match="expired"):
        provider.review(request_packet)


@pytest.fixture
def settings_files(tmp_path):
    cfg = config()
    evidence = {"asset_id": "SAMSUNG_ELECTRONICS", "asof": AT.isoformat(),
                "knowledge_cutoff": (AT-timedelta(hours=1)).isoformat(),
                "evidence": [], "events": [], "coverage": "COMPLETE", "missing_sources": []}
    instruments = []
    for role, instrument in (("STOCK", cfg.stock), ("INDEX", cfg.index)):
        instruments.append({"role": role, "contract_code": instrument.symbol,
                            "product_name": instrument.name, "contract_month": "202611",
                            "expiry_date": "2026-11-12", "multiplier": instrument.multiplier,
                            "tick_size": instrument.tick_size, "verified_at": AT.isoformat(),
                            "master_reference": "test-master", "session_reference": "test-session",
                            "session_open": AT.replace(hour=9).isoformat(),
                            "entry_cutoff": AT.replace(hour=15).isoformat(),
                            "force_flat_at": AT.replace(hour=15, minute=30).isoformat(),
                            "session_close": AT.replace(hour=15, minute=45).isoformat(), "synthetic": False})
    risk = {"max_position_loss_krw": 10000, "min_reward_risk": 1.0,
            "instruments": instruments, "cost_verified_at": AT.isoformat(), "cost_reference": "test-fees"}
    paths = {"audit_dir": tmp_path/"llm_audit", "evidence_path": tmp_path/"evidence.json",
             "risk_path": tmp_path/"risk.json", "env_file": tmp_path/"settings.env"}
    paths["evidence_path"].write_text(json.dumps(evidence), encoding="utf-8")
    paths["risk_path"].write_text(json.dumps(risk), encoding="utf-8")
    paths["env_file"].write_text("WEEK04_LLM_PROVIDER=openai\nOPENAI_MODEL=unit-test-model\nOPENAI_API_KEY=unit-test-key\n", encoding="utf-8")
    return cfg, paths


class FakeTransport:
    def __init__(self, logger, config):
        self.model_version = "openai:"+config["OPENAI_MODEL"]

    def complete(self, *args, **kwargs):
        raise AssertionError("외부 모델 호출을 하지 않아야 합니다.")


class FakeReviewer:
    def __init__(self, provider, logger, *, mode, risk_policy):
        assert mode == "SHADOW"
        self.provider = provider
        self.risk_policy = risk_policy
        self.calls = []
        self.status = "EVALUATED"
        self.error_type = None
        self.model_override = None
        self.fingerprint_override = None

    def review(self, candidate, config, history, external=None):
        from opportunity.decision_contract import candidate_fingerprint
        self.calls.append((deepcopy(candidate), deepcopy(history), external))
        result = {"status": self.status, "candidate_id": candidate["candidate_id"],
                  "candidate_fingerprint": self.fingerprint_override or candidate_fingerprint(candidate),
                  "model_version": self.model_override or self.provider.model_version,
                  "decision": {"decision_id": "actual-review-one"}}
        if self.error_type is not None:
            result["error_type"] = self.error_type
        candidate["reviewer_mutated_its_copy"] = True
        return result


@pytest.fixture
def configured(settings_files):
    cfg, paths = settings_files
    with patch("week04.trading.llm_decision.providers.ConfiguredProvider", FakeTransport), \
            patch("llm_bridge.reversion_validator.MarketGroundedValidator", FakeReviewer):
        provider = ConfiguredDecisionProvider(cfg, **paths, clock=lambda: AT)
        try:
            yield provider
        finally:
            provider.close()


def native_response(request_packet, decision="ENTER"):
    return {"candidate_id": request_packet["candidate_id"], "decision": decision,
            "reason": "기존 검토 정책을 통과했습니다.",
            "evidence": [{"source": "test-market-snapshot", "published_at": AT.isoformat(),
                          "collected_at": AT.isoformat()}]}


def test_configured_initialization_never_calls_model_or_reviewer(configured):
    assert configured.synthetic is False
    assert configured.model_version == "openai:unit-test-model"
    assert configured.reviewer.calls == []
    assert configured.llm_calls == 0
    assert configured.log.store.clock() == AT.isoformat()


def test_configured_reuses_original_adapter_without_applying_to_engine(configured, request_packet):
    original = deepcopy(request_packet)
    with patch("llm_bridge.decision_adapter.FinalDecisionAdapter.to_native",
               return_value=native_response(request_packet)) as adapter, \
            patch("llm_bridge.decision_adapter.FinalDecisionAdapter.apply", side_effect=AssertionError("no engine mutation")):
        response = configured.review(request_packet)
    checked = validate_decision_response(response, request_packet, AT, configured.model_version)
    assert checked["decision"] == "ENTER"
    assert checked["decision_id"] == "actual-review-one"
    assert request_packet == original
    adapter.assert_called_once()
    assert configured.reviewer.calls[0][0] == original["candidate"]


@pytest.mark.parametrize("status", ["SYSTEM_UNAVAILABLE", "EXPIRED", "REJECT_QUANT"])
def test_failed_actual_review_never_falls_back_to_mock(configured, request_packet, status):
    configured.reviewer.status = status
    with patch("llm_bridge.decision_adapter.FinalDecisionAdapter.to_native") as adapter, \
            patch.object(MockDecisionProvider, "review", side_effect=AssertionError("no fallback")):
        with pytest.raises(DecisionProviderError, match="review_not_evaluated:"+status):
            configured.review(request_packet)
    adapter.assert_not_called()
    assert configured.llm_calls == 0


@pytest.mark.parametrize("status,error_type,expected", [
    ("SYSTEM_UNAVAILABLE", "ValueError", "llm_review_validation_failed"),
    ("SYSTEM_UNAVAILABLE", "ValidationError", "llm_review_validation_failed"),
    ("SYSTEM_UNAVAILABLE", "AnthropicProviderError", "llm_review_unavailable"),
    ("SYSTEM_UNAVAILABLE", "PRIVATE_RESPONSE_SHOULD_NOT_APPEAR", "llm_review_unavailable"),
    ("EXPIRED", "ValueError", "llm_review_expired"),
    ("REJECT_QUANT", None, "llm_quant_recheck_failed"),
    ("UNRECOGNIZED_PRIVATE_STATUS", None, "llm_review_unavailable"),
])
def test_failed_review_exposes_only_fixed_public_reason(configured, request_packet, status, error_type, expected):
    configured.reviewer.status = status
    configured.reviewer.error_type = error_type
    with patch("llm_bridge.decision_adapter.FinalDecisionAdapter.to_native") as adapter:
        with pytest.raises(DecisionProviderError) as caught:
            configured.review(request_packet)
    error = caught.value
    assert error.failure_reason == expected
    assert str(error).startswith("review_not_evaluated:")
    assert "PRIVATE" not in str(error)
    assert configured.llm_calls == 0
    adapter.assert_not_called()


def test_review_count_is_distinct_from_two_model_stage_calls(configured, request_packet):
    original_review = configured.reviewer.review

    def two_stages(*args, **kwargs):
        for stage in ("event_analyst", "reversion_validator"):
            configured.reviewer.provider.complete(stage, "system", {}, object)
        return original_review(*args, **kwargs)

    with patch.object(configured.reviewer.provider.transport, "complete", return_value={}) as transport, \
            patch.object(configured.reviewer, "review", side_effect=two_stages), \
            patch("llm_bridge.decision_adapter.FinalDecisionAdapter.to_native", return_value=native_response(request_packet)):
        configured.review(request_packet)
    assert len(configured.reviewer.calls) == 1
    assert transport.call_count == configured.llm_calls == 2


def test_cached_review_adds_no_model_call_and_failed_transport_counts_attempt(configured, request_packet):
    with patch("llm_bridge.decision_adapter.FinalDecisionAdapter.to_native", return_value=native_response(request_packet)):
        configured.review(request_packet)  # 이 대역은 캐시 적중처럼 전송기를 호출하지 않는다.
    assert configured.llm_calls == 0

    def failed_stage(*args, **kwargs):
        configured.reviewer.provider.complete("event_analyst", "system", {}, object)

    with patch.object(configured.reviewer.provider.transport, "complete", side_effect=TimeoutError()), \
            patch.object(configured.reviewer, "review", side_effect=failed_stage):
        with pytest.raises(DecisionProviderError, match="configured_review_failed:TimeoutError"):
            configured.review(request_packet)
    assert configured.llm_calls == 1


def test_changed_model_or_candidate_result_is_rejected(configured, request_packet):
    for attribute, value in (("model_override", "openai:another-model"), ("fingerprint_override", "wrong-fingerprint")):
        setattr(configured.reviewer, attribute, value)
        with pytest.raises(DecisionProviderError, match="identity_mismatch"):
            configured.review(request_packet)
        setattr(configured.reviewer, attribute, None)


def test_expired_request_does_not_invoke_actual_model(configured, request_packet):
    configured.clock = lambda: AT+timedelta(seconds=30)
    with pytest.raises(DecisionProviderError, match="expired"):
        configured.review(request_packet)
    assert configured.reviewer.calls == []


def test_evidence_file_is_reloaded_for_each_review(configured, request_packet):
    with patch("llm_bridge.decision_adapter.FinalDecisionAdapter.to_native", return_value=native_response(request_packet)):
        configured.review(request_packet)
        evidence = json.loads(configured.evidence_path.read_text(encoding="utf-8"))
        evidence["coverage"] = "INCOMPLETE"
        evidence["missing_sources"] = ["news-unavailable"]
        configured.evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
        configured.review(request_packet)
    assert configured.reviewer.calls[0][2].coverage == "COMPLETE"
    assert configured.reviewer.calls[1][2].coverage == "INCOMPLETE"


@pytest.mark.parametrize("missing", ["evidence_path", "risk_path", "env_file"])
def test_missing_required_files_block_initialization_without_calls(settings_files, missing):
    cfg, paths = settings_files
    paths[missing].unlink()
    with patch("week04.trading.llm_decision.providers.ConfiguredProvider") as transport:
        with pytest.raises(DecisionProviderError, match="initialization_failed"):
            ConfiguredDecisionProvider(cfg, **paths, clock=lambda: AT)
    transport.assert_not_called()
    assert not paths["audit_dir"].exists()


def test_missing_model_key_or_risk_limits_are_initialization_errors(settings_files):
    cfg, paths = settings_files
    paths["env_file"].write_text("WEEK04_LLM_PROVIDER=openai\nOPENAI_MODEL=unit-test-model\n", encoding="utf-8")
    with pytest.raises(DecisionProviderError, match="initialization_failed"):
        ConfiguredDecisionProvider(cfg, **paths, clock=lambda: AT)
    paths["env_file"].write_text("OPENAI_MODEL=unit-test-model\nOPENAI_API_KEY=unit-test-key\n", encoding="utf-8")
    paths["risk_path"].write_text("{}", encoding="utf-8")
    with pytest.raises(DecisionProviderError, match="initialization_failed"):
        ConfiguredDecisionProvider(cfg, **paths, clock=lambda: AT)


def test_closed_providers_cannot_review(configured, request_packet):
    configured.close()
    configured.close()
    with pytest.raises(DecisionProviderError, match="provider_closed"):
        configured.review(request_packet)
    mock = MockDecisionProvider()
    mock.close()
    with pytest.raises(DecisionProviderError, match="provider_closed"):
        mock.review(request_packet)
