"""Final-design v1 contracts. Generated prose cannot change quant quantities or PnL."""
from typing import Literal
from pydantic import AwareDatetime, Field, StrictBool, model_validator
from week04.trading.llm_decision.decision_schema import Contract, Text, MaterialEvent

Mode = Literal['MOCK', 'SHADOW', 'NH_DEMO_ORDER']


class ZPath(Contract):
    basis: Literal['MODEL_BETA_CLOSE', 'EFFECTIVE_BETA_MIDQUOTE']
    beta: float
    reference_naver: float
    reference_index: float
    mean: float
    std: float
    residual: float
    z_score: float
    residual_change_5m: float | None
    residual_change_15m: float | None
    z_5m_change: float | None
    z_15m_change: float | None
    historical_price_basis: Literal['COMPLETED_CLOSE', 'SNAPSHOT_MIDQUOTE']


class HistoricalReversion(Contract):
    horizon_seconds: int = Field(gt=0)
    n_independent_episodes: Literal[0] = 0
    target_first_count: None = None
    stop_first_count: None = None
    time_exit_count: None = None
    ambiguous_count: None = None
    target_first_rate: None = None
    stop_first_rate: None = None
    median_time_to_target_seconds: None = None
    half_life_seconds: None = None
    quality: Literal['UNESTIMABLE'] = 'UNESTIMABLE'
    reason: str = 'No validated independent multi-session episode ledger supplied.'


class MarketCard(Contract):
    model_calibration: dict[str, str | int | float | None] = Field(default_factory=dict)
    candidate_id: Text
    as_of: AwareDatetime
    source_snapshot_id: Text
    model_id: Text
    signal: ZPath
    execution: ZPath
    signed_entry_z: float
    z_definition: Literal['DIRECTION_SIGNED_EFFECTIVE_BETA_MIDQUOTE']
    recent_shape: Literal['WIDENING', 'NARROWING', 'MIXED', 'UNKNOWN']
    beta_status: Literal['UNKNOWN'] = 'UNKNOWN'
    regime_status: Literal['UNKNOWN'] = 'UNKNOWN'
    historical_reversion: HistoricalReversion
    quote_status: Literal['VALID', 'STALE', 'UNKNOWN']
    quote_ages_seconds: dict[str, float | None]
    quote_skew_seconds: float | None
    remaining_intraday_seconds: float
    holding_horizon_seconds: int
    computed_from: list[str]
    unknowns: list[str]


class EventDocument(Contract):
    evidence_id: Text
    event_id: Text
    source: Text
    url: Text
    document_type: Literal['EARNINGS', 'DISCLOSURE', 'NEWS', 'CONSENSUS', 'MARKET', 'BACKGROUND']
    published_at: AwareDatetime
    first_seen_at: AwareDatetime
    collected_at: AwareDatetime
    content_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    version: int = Field(gt=0)
    excerpt_range: tuple[int, int]
    asset: Text
    novelty: Literal['NEW', 'REPEATED', 'UNKNOWN']
    material_status: Literal['REVIEWED', 'UNVERIFIED']
    verified: StrictBool
    synthetic: StrictBool
    text: Text

    @model_validator(mode='after')
    def chronology(self):
        if not self.published_at <= self.first_seen_at <= self.collected_at:
            raise ValueError('Invalid publication/collection order')
        if self.excerpt_range != (0, len(self.text)):
            raise ValueError('Excerpt range does not match supplied text')
        return self


class EvidencePacket(Contract):
    asset_context: dict[str, str] | None = None
    as_of: AwareDatetime
    knowledge_cutoff: AwareDatetime
    documents: list[EventDocument]
    events: list[MaterialEvent]
    material_status: Literal['NO_NEW_EVENT', 'REVIEWED', 'MATERIAL_UNRESOLVED', 'SYSTEM_UNAVAILABLE']
    missing_sources: list[str]

    @model_validator(mode='after')
    def point_in_time(self):
        ids = {d.evidence_id for d in self.documents}
        if len(ids) != len(self.documents) or self.knowledge_cutoff > self.as_of:
            raise ValueError('Duplicate ID or future knowledge cutoff')
        if any(d.collected_at > self.as_of for d in self.documents):
            raise ValueError('Evidence acquired after frozen candidate time')
        if any(e.observed_at > self.as_of or not set(e.evidence_ids) <= ids for e in self.events):
            raise ValueError('Future event state or unknown evidence')
        return self


class SourceCitation(Contract):
    source_id: Text
    excerpt_start: int = Field(ge=0)
    excerpt_end: int = Field(gt=0)
    quote: Text


class FactClaim(Contract):
    classification: Literal['FACT', 'HYPOTHESIS', 'UNKNOWN']
    statement: str = Field(min_length=1, max_length=600)
    citations: list[SourceCitation]


class EventHypothesis(Contract):
    hypothesis: Literal['H1', 'H2', 'H3']
    assessment: Literal['SUPPORTED', 'NOT_ESTABLISHED', 'CONTRADICTED']
    supporting_evidence_ids: list[str]
    opposing_evidence_ids: list[str]
    rationale: str = Field(min_length=1, max_length=600)


class EventMemo(Contract):
    as_of: AwareDatetime
    fact_claims: list[FactClaim]
    hypotheses: list[EventHypothesis]
    counterarguments: list[str]
    unknowns: list[str]


class ReversionAssessment(Contract):
    candidate_id: Text
    as_of: AwareDatetime
    conflict: Literal['NONE', 'WEAK', 'STRONG', 'UNKNOWN']
    reversion_argument: str = Field(min_length=1, max_length=800)
    persistence_argument: str = Field(min_length=1, max_length=800)
    citations: list[SourceCitation]
    market_observation_ids: list[str]
    reason_code: Text
    material: StrictBool
    direct_conflict: StrictBool
    direction_effect: Literal['UP', 'DOWN', 'UNKNOWN']
    horizon_start: AwareDatetime | None
    horizon_end: AwareDatetime | None
    horizon_rationale: str
    causal_attribution: Literal['NOT_ESTABLISHED', 'SUPPORTED_BY_EXTERNAL_EVIDENCE']
    model_version: Text
    prompt_version: Text


class PolicyDecision(Contract):
    candidate_id: Text
    decision_id: Text
    evidence_asof: AwareDatetime
    valid_until: AwareDatetime
    action: Literal['FOLLOW_QUANT', 'VETO', 'PENDING']
    reason_code: Text
    explanation: Text
    evidence_ids: list[str]
    requires_quant_recheck: Literal[True] = True


def validate_citations(citations, packet, *, facts=False):
    documents = {d.evidence_id: d for d in packet.documents}
    for c in citations:
        d = documents.get(c.source_id)
        if d is None or not 0 <= c.excerpt_start < c.excerpt_end <= len(d.text):
            raise ValueError('Unknown source ID or invalid excerpt range')
        if d.text[c.excerpt_start:c.excerpt_end] != c.quote or (facts and not d.verified):
            raise ValueError('Fabricated excerpt or unverified fact')
