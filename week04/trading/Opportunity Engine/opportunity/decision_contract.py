"""교체 가능한 판단 제공자의 입력·응답 계약. 외부 연결이나 주문은 수행하지 않는다."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json

from .models import parse_time


class DecisionContractError(ValueError):
    """입력 원문을 포함하지 않는 고정 오류 코드."""


def candidate_fingerprint(candidate):
    """기존 LLM 패키지의 canonical JSON digest와 같은 후보 식별값."""
    if not isinstance(candidate, dict):
        raise DecisionContractError("invalid_candidate")
    try:
        encoded = json.dumps(candidate, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, OverflowError):
        raise DecisionContractError("candidate_not_json") from None
    return sha256(encoded).hexdigest()


def _text(value, code, maximum=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise DecisionContractError(code)
    return value


def _time(value, code):
    try:
        return parse_time(value)
    except (ValueError, TypeError, OverflowError, AttributeError):
        raise DecisionContractError(code) from None


def build_decision_request(candidate, history, requested_at):
    """판단 작업자에게 보낼 독립 복사본을 만든다. 원 후보는 변경하지 않는다."""
    fingerprint = candidate_fingerprint(candidate)
    candidate_id = _text(candidate.get("candidate_id"), "invalid_candidate_id", 256)
    at = _time(requested_at, "invalid_request_time")
    created = _time(candidate.get("created_at"), "invalid_candidate_time")
    expires = _time(candidate.get("expires_at"), "invalid_candidate_time")
    if not created <= at < expires:
        raise DecisionContractError("candidate_expired_or_future")
    try:
        rows = [deepcopy(row.to_dict() if hasattr(row, "to_dict") else row) for row in history]
        if len(rows) > 10000 or any(not isinstance(row, dict) for row in rows):
            raise DecisionContractError("invalid_decision_history")
        json.dumps(rows, allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        raise DecisionContractError("invalid_decision_history") from None
    return {"schema_version": 1, "candidate_id": candidate_id,
            "candidate_fingerprint": fingerprint, "candidate": deepcopy(candidate),
            "history": rows, "requested_at": at.isoformat(), "expires_at": expires.isoformat()}


def validate_decision_response(response, request, received_at, model_version):
    """응답을 검증하고 허용된 필드만 반환한다. synthetic 여부는 제공자가 결정한다."""
    if not isinstance(response, dict) or type(response.get("schema_version")) is not int or response["schema_version"] != 1:
        raise DecisionContractError("invalid_decision_schema")
    for field in ("candidate_id", "candidate_fingerprint"):
        if response.get(field) != request[field]:
            raise DecisionContractError("decision_candidate_mismatch")
    decision_id = _text(response.get("decision_id"), "invalid_decision_id", 256)
    decision = response.get("decision")
    if not isinstance(decision, str) or decision not in {"ENTER", "REJECT", "WAIT"}:
        raise DecisionContractError("invalid_decision_action")
    reason = _text(response.get("reason"), "invalid_decision_reason")
    version = _text(response.get("model_version"), "invalid_model_version", 256)
    if version != model_version:
        raise DecisionContractError("decision_model_mismatch")
    at = _time(received_at, "invalid_response_time")
    requested = _time(request["requested_at"], "invalid_request_time")
    expires = _time(request["expires_at"], "invalid_candidate_time")
    valid_until = _time(response.get("valid_until"), "invalid_decision_validity")
    if valid_until > expires:
        raise DecisionContractError("decision_validity_extended")
    if not requested <= at < valid_until:
        raise DecisionContractError("decision_expired_or_future")
    evidence = response.get("evidence")
    if not isinstance(evidence, list) or len(evidence) > 100:
        raise DecisionContractError("invalid_decision_evidence")
    normalized = []
    for item in evidence:
        if not isinstance(item, dict):
            raise DecisionContractError("invalid_decision_evidence")
        source = _text(item.get("source"), "invalid_evidence_source")
        published = _time(item.get("published_at"), "invalid_evidence_time")
        collected = _time(item.get("collected_at"), "invalid_evidence_time")
        if published > collected or collected > at:
            raise DecisionContractError("future_decision_evidence")
        normalized.append({"source": source, "published_at": published.isoformat(),
                           "collected_at": collected.isoformat()})
    if decision == "ENTER" and not normalized:
        raise DecisionContractError("missing_decision_evidence")
    return {"schema_version": 1, "candidate_id": request["candidate_id"],
            "candidate_fingerprint": request["candidate_fingerprint"],
            "decision_id": decision_id, "decision": decision, "reason": reason,
            "valid_until": valid_until.isoformat(), "model_version": version, "evidence": normalized}
