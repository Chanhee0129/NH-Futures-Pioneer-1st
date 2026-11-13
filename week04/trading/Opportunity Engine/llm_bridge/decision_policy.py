"""Only code chooses FOLLOW_QUANT / VETO / PENDING. Uncertainty is not a veto."""
from datetime import timedelta
from uuid import uuid4
from week04.trading.llm_decision.decision_logger import instant
from .schemas import ReversionAssessment, PolicyDecision, validate_citations
from .event_analyst import PROMPT_VERSION


def decide(candidate, card, packet, assessment, *, model_version, decision_id=None):
    cid, asof = candidate['candidate_id'], instant(candidate['created_at'])
    if packet.as_of != asof or card.as_of != asof or card.candidate_id != cid:
        raise ValueError('Candidate/market/evidence envelope mismatch')
    envelope = dict(candidate_id=cid, decision_id=decision_id or 'decision_'+uuid4().hex,
                    evidence_asof=asof, valid_until=candidate['expires_at'])
    if packet.material_status == 'SYSTEM_UNAVAILABLE':
        raise RuntimeError('Required evidence monitor unavailable')
    if packet.material_status == 'MATERIAL_UNRESOLVED':
        return PolicyDecision(**envelope, action='PENDING', reason_code='RELEASED_REQUIRED_EVENT_UNRESOLVED',
            explanation='A required event was released, but its document has not been acquired and verified.', evidence_ids=[])
    a = ReversionAssessment.model_validate(assessment)
    if (a.candidate_id != cid or a.as_of != asof or a.model_version != model_version or
            a.prompt_version != PROMPT_VERSION):
        raise ValueError('Assessment envelope/model version mismatch')
    validate_citations(a.citations, packet)
    if not set(a.market_observation_ids) <= {card.source_snapshot_id}:
        raise ValueError('Unknown market observation ID')
    docs = {d.evidence_id: d for d in packet.documents}
    corporate = [docs[c.source_id] for c in a.citations if docs[c.source_id].document_type in
                 {'EARNINGS', 'DISCLOSURE', 'NEWS'} and docs[c.source_id].verified]
    if a.causal_attribution == 'SUPPORTED_BY_EXTERNAL_EVIDENCE' and not corporate:
        raise ValueError('Price observations alone cannot establish external causation')
    new_ids = sorted({d.evidence_id for d in corporate if d.novelty == 'NEW' and d.material_status == 'REVIEWED'})
    horizon_end = min(asof+timedelta(seconds=card.holding_horizon_seconds), instant(candidate['risk_plan']['flatten_at']))
    horizon_ok = (a.horizon_start is not None and a.horizon_end is not None and
                  a.horizon_start < a.horizon_end and a.horizon_start < horizon_end and
                  a.horizon_end > asof and bool(a.horizon_rationale.strip()))
    direction_ok = (candidate['direction'], a.direction_effect) in {('SHORT_SPREAD', 'UP'), ('LONG_SPREAD', 'DOWN')}
    strong = a.conflict == 'STRONG' and a.material and a.direct_conflict and direction_ok and horizon_ok and bool(new_ids)
    if strong:
        return PolicyDecision(**envelope, action='VETO', reason_code='VERIFIED_NEW_DIRECTIONAL_INTRADAY_CONTRADICTION',
            explanation=a.persistence_argument, evidence_ids=new_ids)
    return PolicyDecision(**envelope, action='FOLLOW_QUANT', reason_code='NO_VERIFIED_STRONG_CONTRADICTION',
        explanation='Quant-first: the supplied evidence does not establish a material new directional contradiction within the holding horizon. Future returns remain unknown.',
        evidence_ids=[card.source_snapshot_id])
