"""동일한 후보·응답 계약을 사용하는 모의 제공자와 친구의 LLM 검토 연결기.

실제 제공자는 기존 두 단계 검토와 FinalDecisionAdapter를 재사용한다.
이 모듈은 엔진 상태나 주문을 변경하지 않으며 장애를 모의 승인으로 바꾸지 않는다.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
import threading
from uuid import uuid4

from .models import KST, parse_time


PROVIDER_FAILURE_REASONS = frozenset({
    "decision_provider_failed", "llm_review_validation_failed", "llm_review_expired",
    "llm_quant_recheck_failed", "llm_review_unavailable",
})


class DecisionProviderError(RuntimeError):
    """기존 오류 문구와 별도로 공개 가능한 고정 분류만 전달한다."""

    def __init__(self, message="", *, failure_reason="decision_provider_failed"):
        super().__init__(message)
        self.failure_reason = (failure_reason if isinstance(failure_reason, str)
                               and failure_reason in PROVIDER_FAILURE_REASONS else "decision_provider_failed")


def public_failure_reason(exc):
    """임의 예외·메시지·조작된 속성이 판단 작업자 로그로 전달되지 않게 한다."""
    if isinstance(exc, DecisionProviderError):
        try:
            reason = exc.failure_reason
        except Exception:
            reason = None
        if isinstance(reason, str) and reason in PROVIDER_FAILURE_REASONS:
            return reason
    return "decision_provider_failed"


class _CountingTransport:
    """기존 전송기의 단계별 호출 시도를 센다. 성공 응답 수와는 다르다."""

    def __init__(self, transport, on_call):
        self.transport, self.on_call = transport, on_call
        self.model_version = transport.model_version

    def complete(self, *args, **kwargs):
        self.on_call()
        return self.transport.complete(*args, **kwargs)


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _request(request):
    """호출자가 전달한 후보와 봉투가 같은 제안을 가리키는지 검사한다."""
    try:
        if not isinstance(request, dict) or type(request.get("schema_version")) is not int or request["schema_version"] != 1:
            raise ValueError()
        value = deepcopy(request)
        candidate = value["candidate"]
        if not isinstance(candidate, dict) or not isinstance(candidate.get("candidate_id"), str) or not candidate["candidate_id"]:
            raise ValueError()
        if value["candidate_id"] != candidate["candidate_id"] or value["candidate_fingerprint"] != _fingerprint(candidate):
            raise ValueError()
        if not isinstance(value["history"], list) or any(not isinstance(row, dict) for row in value["history"]):
            raise ValueError()
        created = parse_time(candidate["created_at"])
        expires, requested = parse_time(candidate["expires_at"]), parse_time(value["requested_at"])
        if parse_time(value["expires_at"]) != expires or not created <= requested < expires:
            raise ValueError()
        return value
    except (ValueError, TypeError, KeyError, OverflowError):
        raise DecisionProviderError("invalid_decision_request") from None


def _response(request, *, decision_id, decision, reason, model_version, evidence):
    return {"schema_version": 1, "candidate_id": request["candidate_id"],
            "candidate_fingerprint": request["candidate_fingerprint"],
            "decision_id": decision_id, "decision": decision, "reason": reason,
            "valid_until": request["candidate"]["expires_at"], "model_version": model_version,
            "evidence": deepcopy(evidence)}


class MockDecisionProvider:
    """명시적으로 선택하는 합성 응답. 실제 모델 오류의 대체 수단이 아니다."""

    synthetic = True
    model_version = "mock:decision-v1"
    llm_calls = 0

    def __init__(self, decision="ENTER", *, clock=None):
        if decision not in {"ENTER", "REJECT", "WAIT"}:
            raise ValueError("모의 응답은 ENTER/REJECT/WAIT 중 하나여야 합니다.")
        self.decision, self.clock = decision, clock
        self.closed = False

    def review(self, request):
        if self.closed:
            raise DecisionProviderError("provider_closed")
        value = _request(request)
        at = parse_time(self.clock()) if self.clock else parse_time(value["requested_at"])
        if not parse_time(value["candidate"]["created_at"]) <= at < parse_time(value["expires_at"]):
            raise DecisionProviderError("candidate_expired_or_future")
        created = value["candidate"]["created_at"]
        evidence = [{"source": "simulated://decision-provider/explicit-fixture",
                     "published_at": created, "collected_at": created}]
        return _response(value, decision_id="mock_"+uuid4().hex, decision=self.decision,
                         reason="명시적으로 선택한 합성 응답입니다. 실제 모델 판단이 아닙니다.",
                         model_version=self.model_version, evidence=evidence)

    def close(self):
        self.closed = True


class ConfiguredDecisionProvider:
    """친구의 MarketGroundedValidator를 공통 요청·응답 형식에 연결한다."""

    synthetic = False

    def __init__(self, config, *, audit_dir, evidence_path=None, risk_path=None, env_file=None, clock=None):
        # Opportunity Engine 폴더에서 직접 실행해도 기존 week04 패키지를 찾는다.
        root = Path(__file__).resolve().parents[4]
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from llm_bridge.logging import AuditLogger
        from llm_bridge.reversion_validator import MarketGroundedValidator
        from llm_bridge.risk import CashSpreadRiskPolicy
        from week04.trading.llm_decision.environment import llm_settings, provider_name
        from week04.trading.llm_decision.providers import ConfiguredProvider

        self.config = config
        self.clock = clock or (lambda: datetime.now(KST))
        self.closed = False
        self.log = None
        self.collector = self.evidence_log = None
        self._call_lock = threading.Lock()
        self._llm_calls = 0
        self._risk_lock = threading.Lock()
        self._risk_contexts = {}
        try:
            self.evidence_path = self._required_file(evidence_path) if evidence_path is not None else None
            self.risk_path = self._required_file(risk_path) if risk_path is not None else None
            settings_path = self._required_file(env_file or root/"week04"/".env")
            settings = llm_settings(settings_path)
            self.settings = settings
            name = provider_name(settings)
            if name == "openai":
                if not settings.get("OPENAI_MODEL", "").strip() or not settings.get("OPENAI_API_KEY", "").strip():
                    raise ValueError("configured_model_credentials_missing")
            elif name == "codex_cli":
                from week04.trading.riskcollector.codex_provider import model_settings
                if not model_settings(settings).get("model"):
                    raise ValueError("configured_model_missing")
            elif name == "anthropic":
                if not settings.get("ANTHROPIC_API_KEY", "").strip():
                    raise DecisionProviderError("ANTHROPIC_API_KEY가 비어 있습니다. week04/.env에 입력하세요.")
            else:
                raise ValueError("unsupported_model_provider")
            risk = (CashSpreadRiskPolicy.model_validate_json(self.risk_path.read_text(encoding="utf-8-sig"))
                    if self.risk_path is not None else CashSpreadRiskPolicy())
            if self.risk_path is not None and (risk.max_position_loss_krw is None or risk.min_reward_risk is None or
                    not risk.cost_reference or risk.cost_verified_at is None or
                    not {config.stock.symbol, config.index.symbol} <= {i.contract_code for i in risk.instruments}):
                raise ValueError("required_risk_settings_missing")
            if self.evidence_path is not None:
                self._read_evidence()
            self.log = AuditLogger(audit_dir, clock=lambda: parse_time(self.clock()).isoformat())
            transport = ConfiguredProvider(self.log, config=settings)
            self.transport = transport
            self.model_version = transport.model_version
            if not self.model_version or self.model_version.startswith("mock:"):
                raise ValueError("actual_model_required")
            self.reviewer = MarketGroundedValidator(_CountingTransport(transport, self._count_call),
                                                    self.log, mode="SHADOW", risk_policy=risk)
            if self.evidence_path is None:
                from week04.trading.llm_decision.live_evidence import LiveEvidenceCollector
                from week04.trading.llm_decision.decision_logger import DecisionLogger
                self.evidence_log = DecisionLogger(Path(audit_dir)/"source_collection",
                                                   clock=lambda: parse_time(self.clock()).isoformat())
                self.collector = LiveEvidenceCollector(self.evidence_log,
                    destination=Path(audit_dir)/"evidence.latest.json", clock=self.clock)
                self.collector.poll_once()
                self.collector.start()
        except Exception as exc:
            joined = self.collector.close(timeout=35) if self.collector is not None else True
            if self.evidence_log is not None and joined:
                self.evidence_log.close()
            if self.log is not None:
                self.log.close()
            if isinstance(exc, DecisionProviderError):
                raise
            raise DecisionProviderError("configured_provider_initialization_failed:"+type(exc).__name__) from None

    def _count_call(self):
        with self._call_lock:
            self._llm_calls += 1

    @property
    def llm_calls(self):
        """실제 설정 모델의 complete 호출 시도 수. 캐시·사전 차단은 증가시키지 않는다."""
        with self._call_lock:
            return self._llm_calls

    @staticmethod
    def _required_file(value):
        if value is None:
            raise ValueError("required_file_missing")
        path = Path(value)
        if not path.is_file():
            raise FileNotFoundError("required_file_missing")
        return path

    def _read_evidence(self, candidate_at=None):
        from week04.trading.llm_decision.decision_schema import EvidenceSnapshot
        if self.evidence_path is None:
            snapshot = self.collector.select_snapshot(candidate_at)
            if snapshot is None:
                raise DecisionProviderError("후보 시점 이전 120초 이내에 수집된 기업 자료가 없습니다.")
        else:
            snapshot = EvidenceSnapshot.model_validate_json(self.evidence_path.read_text(encoding="utf-8-sig"))
        if any(item.synthetic for item in snapshot.evidence):
            raise ValueError("synthetic_evidence_not_allowed")
        return snapshot

    def review(self, request):
        if self.closed:
            raise DecisionProviderError("provider_closed")
        value = _request(request)
        from llm_bridge.decision_adapter import FinalDecisionAdapter
        try:
            now = parse_time(self.clock())
            if not parse_time(value["candidate"]["created_at"]) <= now < parse_time(value["expires_at"]):
                raise DecisionProviderError("candidate_expired_or_future")
            # 수집기가 교체한 최신 증거 파일을 후보마다 읽고 기존 시점 검사를 적용한다.
            snapshot = self._read_evidence(parse_time(value["candidate"]["created_at"]))
            if self.collector is not None:
                # 새 정보의 기준은 가격 모델의 기준 시점이다. 수집 완료시각을 쓰면
                # 모든 기사가 이미 알려진 정보가 되어 반대 근거를 판단할 수 없다.
                reference = parse_time(value["candidate"]["model"]["reference_time"])
                snapshot = snapshot.model_copy(update={"knowledge_cutoff": min(reference, snapshot.asof)})
                self.log.write("evidence_memos", {"kind": "candidate_evidence_cutoff",
                    "candidate_id": value["candidate_id"], "basis": "quant_model_reference_time",
                    "knowledge_cutoff": snapshot.knowledge_cutoff.isoformat(),
                    "collection_asof": snapshot.asof.isoformat()})
            if self.risk_path is None:
                from .llm_runtime_context import build_runtime_risk
                self.reviewer.risk_policy = build_runtime_risk(self.config, value["candidate"], now, self.settings)
            with self._risk_lock:
                self._risk_contexts = {key: context for key, context in self._risk_contexts.items()
                                       if parse_time(context[0]["expires_at"]) > now}
                self._risk_contexts[value["candidate_id"]] = (deepcopy(value["candidate"]), self.reviewer.risk_policy)
            result = self.reviewer.review(deepcopy(value["candidate"]), self.config,
                                          deepcopy(value["history"]), external=snapshot)
            if result.get("status") != "EVALUATED":
                status = result.get("status")
                code = status if status in {"EXPIRED", "REJECT_QUANT", "SYSTEM_UNAVAILABLE"} else "INVALID_RESULT"
                if code == "EXPIRED":
                    reason = "llm_review_expired"
                elif code == "REJECT_QUANT":
                    reason = "llm_quant_recheck_failed"
                elif (code == "SYSTEM_UNAVAILABLE" and isinstance(result.get("error_type"), str)
                      and result["error_type"] in {"ValueError", "ValidationError"}):
                    reason = "llm_review_validation_failed"
                else:
                    reason = "llm_review_unavailable"
                raise DecisionProviderError("review_not_evaluated:"+code, failure_reason=reason)
            if (result.get("candidate_id") != value["candidate_id"] or
                    result.get("candidate_fingerprint") != value["candidate_fingerprint"] or
                    result.get("model_version") != self.model_version):
                raise DecisionProviderError("review_identity_mismatch")
            # apply()는 호출하지 않는다. 엔진 반영과 주문 권한은 상위 실행기가 담당한다.
            native = FinalDecisionAdapter.to_native(result, value["candidate"], parse_time(self.clock()))
            if (native.get("candidate_id") != value["candidate_id"] or
                    native.get("decision") not in {"ENTER", "REJECT", "WAIT"} or
                    not isinstance(native.get("reason"), str) or not native["reason"].strip()):
                raise DecisionProviderError("invalid_native_decision")
            decision_id = result["decision"]["decision_id"]
            if not isinstance(decision_id, str) or not decision_id:
                raise DecisionProviderError("invalid_decision_id")
            response = _response(value, decision_id=decision_id, decision=native["decision"],
                                 reason=native["reason"], model_version=self.model_version,
                                 evidence=native["evidence"])
            self.log.write("llm_decisions", {"kind": "common_provider_response", "response": response,
                                              "execution_allowed": False, "orders_sent": 0})
            return response
        except DecisionProviderError:
            raise
        except Exception as exc:
            raise DecisionProviderError("configured_review_failed:"+type(exc).__name__) from None

    def close(self):
        if not self.closed:
            self.closed = True
            joined = self.collector.close(timeout=35) if self.collector is not None else True
            if self.evidence_log is not None and joined:
                self.evidence_log.close()
            self.log.close()

    def usage_summary(self):
        return self.transport.usage_summary() if hasattr(self.transport, "usage_summary") else None

    def recheck_risk(self, candidate, snapshot, now):
        """모델 검토 때의 정책을 승인 시점과 각 신규 주문 직전 최신 호가에 적용한다."""
        from llm_bridge.risk import cash_spread_guard
        with self._risk_lock:
            context = self._risk_contexts.get(candidate.get("candidate_id"))
        if context is None or snapshot is None:
            return False
        original, policy = context
        if any(candidate.get(key) != original.get(key) for key in
               ("legs", "direction", "frozen_spread", "model", "risk_plan", "source", "data_kind")):
            return False
        try:
            guard = cash_spread_guard(original, self.config, snapshot, parse_time(now), policy, "SHADOW")
            self.log.write("risk_recheck", {"candidate_id": original["candidate_id"],
                                           "checked_at": parse_time(now).isoformat(),
                                           "guard": guard.model_dump(mode="json")})
            return guard.allowed is True
        except Exception:
            return False

    def context_summary(self):
        return {"evidence": self.collector.summary() if self.collector is not None else {"mode": "external_file"},
                "risk_basis": "native_quant" if self.risk_path is None else "manual_verified"}
