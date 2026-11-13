"""합성 응답의 시각·인용 위치만 복원하고 기존 거래 판단 검증을 유지한다."""
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
import json
import sys

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from llm_bridge.event_analyst import EventAnalyst, validate_memo
from llm_bridge.output_schema import bind_evidence_ids
from llm_bridge.response_normalization import normalize_response
from llm_bridge.schemas import EventDocument, EvidencePacket, EventMemo, ReversionAssessment
from opportunity.models import KST


NOW = datetime(2026, 11, 10, 11, 49, 2, 160962, tzinfo=KST)
QUOTE = "SYNTHETIC_UNIQUE_SOURCE_QUOTE_NEVER_IN_NORMALIZATION_LOG"


def packet(*, text=None, verified=True):
    text = text or "SYNTHETIC PREFIX " + QUOTE + " SYNTHETIC SUFFIX"
    document = EventDocument(evidence_id="synthetic-company-1", event_id="synthetic-event-1",
        source="SYNTHETIC", url="fixture://synthetic-company", document_type="NEWS",
        published_at=NOW-timedelta(minutes=2), first_seen_at=NOW-timedelta(minutes=1), collected_at=NOW,
        content_hash="a"*64, version=1, excerpt_range=(0,len(text)), asset="SYNTHETIC",
        novelty="NEW", material_status="REVIEWED" if verified else "UNVERIFIED",
        verified=verified, synthetic=True, text=text)
    return EvidencePacket(as_of=NOW, knowledge_cutoff=NOW-timedelta(hours=1), documents=[document],
                          events=[], material_status="REVIEWED", missing_sources=[])


def memo(p, *, citation=True):
    return {"as_of": p.as_of.replace(microsecond=0).isoformat(), "fact_claims": [
        {"classification": "FACT", "statement": "합성 근거의 사실 주장", "citations": [
            {"source_id": p.documents[0].evidence_id, "excerpt_start": 0, "excerpt_end": 1,
             "quote": QUOTE}]}] if citation else [],
        "hypotheses": [{"hypothesis": h, "assessment": "NOT_ESTABLISHED",
                        "supporting_evidence_ids": [], "opposing_evidence_ids": [],
                        "rationale": "합성 검증용 불확실성"} for h in ("H1", "H2", "H3")],
        "counterarguments": ["반대 가설 미확정"], "unknowns": ["수익률 미확정"]}


def normalize_memo(raw, p):
    typed = EventMemo.model_validate(raw)
    return normalize_response(typed.model_dump(mode="json"), p, stage="event_analyst")


def test_same_second_precision_and_unique_quote_recover_without_mutating_raw():
    p = packet()
    raw = memo(p)
    before = deepcopy(raw)
    normalized, changes = normalize_memo(raw, p)
    accepted = validate_memo(normalized, p)
    assert raw == before
    assert accepted.as_of == p.as_of
    citation = accepted.fact_claims[0].citations[0]
    assert p.documents[0].text[citation.excerpt_start:citation.excerpt_end] == QUOTE
    assert len(changes) == 2
    assert QUOTE not in json.dumps(changes)
    assert "source_id" not in json.dumps(changes)


def test_correct_timestamp_and_offsets_are_unchanged():
    p = packet()
    raw = memo(p)
    raw["as_of"] = NOW.isoformat()
    start = p.documents[0].text.index(QUOTE)
    raw["fact_claims"][0]["citations"][0].update(excerpt_start=start, excerpt_end=start+len(QUOTE))
    normalized, changes = normalize_memo(raw, p)
    assert changes == []
    assert validate_memo(normalized, p).as_of == NOW


@pytest.mark.parametrize("change", [timedelta(seconds=-1), timedelta(seconds=1), timedelta(microseconds=1)])
def test_different_second_or_fraction_is_not_rebound(change):
    p = packet()
    raw = memo(p, citation=False)
    raw["as_of"] = (NOW+change).isoformat()
    normalized, changes = normalize_memo(raw, p)
    assert changes == []
    with pytest.raises(ValueError):
        validate_memo(normalized, p)


def test_naive_timestamp_still_fails_original_schema():
    p = packet()
    raw = memo(p)
    raw["as_of"] = NOW.replace(tzinfo=None).isoformat()
    with pytest.raises(ValidationError):
        normalize_memo(raw, p)


@pytest.mark.parametrize("kind", ["missing", "duplicate", "overlapping", "unknown_source", "unverified"])
def test_unproven_or_ambiguous_quotes_still_fail(kind):
    p = packet(verified=kind != "unverified")
    raw = memo(p)
    raw["as_of"] = NOW.isoformat()
    citation = raw["fact_claims"][0]["citations"][0]
    if kind == "missing":
        citation["quote"] = "ABSENT_SYNTHETIC_TEXT"
    elif kind == "duplicate":
        p = packet(text=QUOTE+" AND "+QUOTE)
    elif kind == "overlapping":
        p = packet(text="SYNTHETIC banana")
        citation["quote"] = "ana"
    elif kind == "unknown_source":
        citation["source_id"] = "unknown-synthetic-source"
    normalized, changes = normalize_memo(raw, p)
    assert changes == []
    with pytest.raises(ValueError):
        validate_memo(normalized, p)


def test_invalid_offset_shape_is_not_repaired_before_schema_validation():
    p = packet()
    raw = memo(p)
    raw["fact_claims"][0]["citations"][0]["excerpt_start"] = -1
    with pytest.raises(ValidationError):
        normalize_memo(raw, p)


def test_schema_binds_exact_asof_without_mutating_original_model_schema():
    original = deepcopy(EventMemo.model_json_schema())
    bound = bind_evidence_ids(EventMemo, ["synthetic-company-1"], as_of=NOW)
    assert bound.model_json_schema()["properties"]["as_of"]["enum"] == [NOW.isoformat()]
    assert EventMemo.model_json_schema() == original
    assert "enum" not in bind_evidence_ids(EventMemo, []).model_json_schema()["properties"]["as_of"]


class MemoryLog:
    def __init__(self):
        self.records = []
    def cached(self, key):
        return None
    def call(self, provider, *args, **kwargs):
        kwargs.pop("prompt_version")
        return provider.complete(*args, **kwargs)
    def write(self, kind, value):
        self.records.append((kind, deepcopy(value)))
    def cache(self, key, kind, value):
        pass


def test_event_analyst_audits_only_recalculated_metadata_and_does_not_retry():
    p = packet()
    raw = memo(p)
    before = deepcopy(raw)
    class Provider:
        model_version = "mock:normalization"
        calls = 0
        def complete(self, stage, system, payload, output_model, **kwargs):
            self.calls += 1
            assert output_model.model_json_schema()["properties"]["as_of"]["enum"] == [NOW.isoformat()]
            return raw
    provider, log = Provider(), MemoryLog()
    accepted, _, _ = EventAnalyst(provider, log).analyze(p, 3600, 30)
    assert accepted.as_of == NOW and provider.calls == 1 and raw == before
    assert log.records[0][0] == "response_normalization"
    assert QUOTE not in json.dumps(log.records)


# 기존 합성 시세·위험 정책을 사용하는 전체 두 단계 검토 경로 검증.
from week04.tests.test_opportunity_integration import native, external, policy
from llm_bridge.fixtures import FixtureProvider
from llm_bridge.logging import AuditLogger
from llm_bridge.reversion_validator import MarketGroundedValidator
from week04.trading.llm_decision.decision_logger import instant


@pytest.mark.parametrize("identity_error", [None, "candidate_id", "model_version", "market_observation_ids"])
def test_both_stages_recover_metadata_and_keep_identity_guards(native, tmp_path, identity_error):
    engine, candidate, clock, _ = native
    clock[0] += timedelta(microseconds=160962)
    candidate["created_at"] = clock[0].isoformat()
    candidate["snapshot"]["observed_at"] = clock[0].isoformat()
    candidate["expires_at"] = (instant(candidate["expires_at"])+timedelta(microseconds=160962)).isoformat()
    ext = external(native, text="SYNTHETIC PREFIX "+QUOTE+" SYNTHETIC SUFFIX")
    returned = []
    def hook(stage, raw, payload):
        raw["as_of"] = instant(raw["as_of"]).replace(microsecond=0).isoformat()
        documents = payload.get("documents", payload.get("evidence_packet", {}).get("documents", []))
        document = next(d for d in documents if d["document_type"] != "MARKET")
        citation = {"source_id": document["evidence_id"], "excerpt_start": 0, "excerpt_end": 1, "quote": QUOTE}
        if stage == "event_analyst":
            raw["fact_claims"] = [{"classification": "FACT", "statement": "합성 검증용 사실", "citations": [citation]}]
        else:
            raw["citations"] = [citation]
            if identity_error:
                raw[identity_error] = ["unknown-market"] if identity_error == "market_observation_ids" else "wrong-identity"
        returned.append(deepcopy(raw))
        return raw
    provider = FixtureProvider(hook=hook)
    log = AuditLogger(tmp_path/"normalization", clock=lambda: clock[0].isoformat())
    try:
        result = MarketGroundedValidator(provider, log, mode="MOCK", risk_policy=policy()).review(
            candidate, engine.config, engine.history, ext)
        assert len(provider.calls) == 2
        assert result["orders_sent"] == 0 and result["execution_allowed"] is False
        if identity_error:
            assert result["status"] == "SYSTEM_UNAVAILABLE" and result["decision"] is None
        else:
            assert result["status"] == "EVALUATED", result
            assert instant(result["event_memo"]["as_of"]) == clock[0]
            assert instant(result["assessment"]["as_of"]) == clock[0]
            assert result["decision"]["action"] == "FOLLOW_QUANT"
        assert all(instant(raw["as_of"]).microsecond == 0 for raw in returned)
    finally:
        log.close()
