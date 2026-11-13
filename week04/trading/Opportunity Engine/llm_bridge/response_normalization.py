"""모델이 재생성할 필요가 없는 시각·정확한 인용 위치만 검증 근거로 복원한다."""
from copy import deepcopy
from datetime import datetime


def _aware(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value


def normalize_response(raw, packet, *, stage):
    """원본을 보존하고, 유일한 정확 인용과 같은 초의 생략된 소수 시각만 복원한다.

    호출자는 먼저 원래 Pydantic 스키마를 검증하고, 반환값에도 기존 의미 검증을
    적용해야 한다. 사실·판단·식별자·인용문은 바꾸지 않는다. changes에는 본문이 없다.
    """
    result, changes = deepcopy(raw), []
    if not isinstance(result, dict) or stage not in {"event_analyst", "reversion_validator"}:
        return result, changes
    trusted = _aware(packet.as_of)
    supplied = _aware(result.get("as_of"))
    if (trusted is not None and supplied is not None and trusted.microsecond != 0
            and supplied.microsecond == 0 and supplied == trusted.replace(microsecond=0)):
        result["as_of"] = trusted.isoformat()
        changes.append({"field": "as_of", "reason": "omitted_fractional_seconds",
                        "original": supplied.isoformat(), "normalized": trusted.isoformat()})

    documents = {document.evidence_id: document for document in packet.documents}

    def citation(value, field):
        if not isinstance(value, dict) or not isinstance(value.get("source_id"), str):
            return
        document = documents.get(value["source_id"])
        if document is None or document.verified is not True:
            return
        quote, start, end = value.get("quote"), value.get("excerpt_start"), value.get("excerpt_end")
        if not isinstance(quote, str) or not quote or type(start) is not int or type(end) is not int:
            return
        if 0 <= start < end <= len(document.text) and document.text[start:end] == quote:
            return
        found = document.text.find(quote)
        if found < 0 or document.text.find(quote, found + 1) >= 0:
            return
        normalized_end = found + len(quote)
        value["excerpt_start"], value["excerpt_end"] = found, normalized_end
        changes.append({"field": field, "reason": "unique_exact_verified_quote",
                        "original": {"excerpt_start": start, "excerpt_end": end},
                        "normalized": {"excerpt_start": found, "excerpt_end": normalized_end}})

    if stage == "event_analyst":
        claims = result.get("fact_claims")
        if isinstance(claims, list):
            for claim_index, claim in enumerate(claims):
                if isinstance(claim, dict) and isinstance(claim.get("citations"), list):
                    for citation_index, item in enumerate(claim["citations"]):
                        citation(item, f"fact_claims[{claim_index}].citations[{citation_index}]")
    elif isinstance(result.get("citations"), list):
        for citation_index, item in enumerate(result["citations"]):
            citation(item, f"citations[{citation_index}]")
    return result, changes
