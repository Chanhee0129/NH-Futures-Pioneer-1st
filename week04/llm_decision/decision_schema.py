"""Versioned boundary contracts. All timestamps are timezone-aware; extras are errors."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, model_validator

Text = Annotated[str, Field(min_length=1)]
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Nonnegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Count = Annotated[int, Field(strict=True, gt=0)]
Mode = Literal['MOCK', 'SHADOW', 'MOCK_TRADE']


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, allow_inf_nan=False, revalidate_instances='always')


class Evidence(Contract):
    asset_id: Text | None = None
    evidence_id: Text
    event_id: Text
    source: Text
    document_type: Literal['EARNINGS', 'DISCLOSURE', 'NEWS', 'CONSENSUS', 'MARKET', 'BACKGROUND']
    published_at: AwareDatetime
    first_seen_at: AwareDatetime
    content_hash: Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]
    content_version: Count
    relevant_facts: list[Text]
    source_reference: Text
    text: Text
    verified: StrictBool
    verification_reference: str
    synthetic: StrictBool


class MaterialEvent(Contract):
    asset_id: Text | None = None
    event_id: Text
    expected_at: AwareDatetime
    observed_at: AwareDatetime
    required: StrictBool
    status: Literal['SCHEDULED', 'RELEASED_MISSING', 'DOWNLOAD_FAILED', 'PARSE_FAILED', 'REVIEWED']
    evidence_ids: list[str]
    source_reference: Text
    version: Count = 1


class EvidenceSnapshot(Contract):
    asset_id: Text | None = None
    asof: AwareDatetime
    knowledge_cutoff: AwareDatetime
    evidence: list[Evidence]
    events: list[MaterialEvent]
    coverage: Literal['COMPLETE', 'INCOMPLETE']
    missing_sources: list[str]

    @model_validator(mode='after')
    def point_in_time(self):
        if self.knowledge_cutoff > self.asof:
            raise ValueError('Knowledge cutoff is in the future')
        ids = {e.evidence_id for e in self.evidence}
        if len(ids) != len(self.evidence):
            raise ValueError('Duplicate evidence ID')
        if any(max(e.published_at, e.first_seen_at) > self.asof for e in self.evidence):
            raise ValueError('Future evidence')
        if any(e.observed_at > self.asof for e in self.events):
            raise ValueError('Future event state')
        if any(not set(e.evidence_ids) <= ids for e in self.events):
            raise ValueError('Unknown event evidence')
        if len({e.event_id for e in self.events}) != len(self.events):
            raise ValueError('Duplicate event state')
        for event in self.events:
            if any(e.event_id != event.event_id for e in self.evidence if e.evidence_id in event.evidence_ids):
                raise ValueError('Event references unrelated evidence')
            if event.status == 'REVIEWED' and (not event.evidence_ids or
                    any(not e.verified for e in self.evidence if e.evidence_id in event.evidence_ids)):
                raise ValueError('Reviewed event requires verified evidence')
        return self


class Quote(Contract):
    contract_code: Text
    bid: Positive
    ask: Positive
    bid_quantity: Nonnegative
    ask_quantity: Nonnegative
    volume: Nonnegative
    observed_at: AwareDatetime
    received_at: AwareDatetime
    source_reference: Text


class Instrument(Contract):
    role: Literal['NAVER', 'STOCK', 'INDEX']
    contract_code: Text
    product_name: Text
    contract_month: Annotated[str, Field(pattern=r'^\d{6}$')]
    expiry_date: date
    multiplier: Positive
    tick_size: Positive
    verified_at: AwareDatetime
    master_reference: Text
    session_reference: Text
    session_open: AwareDatetime
    entry_cutoff: AwareDatetime
    force_flat_at: AwareDatetime
    session_close: AwareDatetime
    synthetic: StrictBool

    @model_validator(mode='after')
    def session_order(self):
        if not self.session_open < self.entry_cutoff <= self.force_flat_at < self.session_close:
            raise ValueError('Invalid verified session window')
        if self.contract_month != self.expiry_date.strftime('%Y%m'):
            raise ValueError('Contract month and expiry disagree')
        kst = timezone(timedelta(hours=9))
        if self.session_open.astimezone(kst).date() != self.session_close.astimezone(kst).date():
            raise ValueError('This strategy requires same-day daytime sessions')
        return self


class Leg(Contract):
    instrument: Instrument
    side: Literal['BUY', 'SELL']
    quantity: Count
    entry_price: Positive
    target_price: Positive
    stop_price: Positive
    fee_per_contract_per_side: Nonnegative
    slippage_ticks_per_side: Nonnegative
    cost_verified_at: AwareDatetime
    cost_reference: Text


class MarketObservation(Contract):
    observed_at: AwareDatetime
    beta: Positive
    beta_stable: StrictBool
    residual: float
    z_score: float
    residual_change_5m: float
    residual_change_15m: float
    residual_state: Literal['WIDENING', 'NARROWING', 'STABLE']
    naver_return_since_event: float | None
    index_return_since_event: float | None
    quotes: list[Quote]
    source_reference: Text


class QuantCandidate(Contract):
    schema_version: Literal['1.0'] = '1.0'
    candidate_id: Text
    signal_time: AwareDatetime
    valid_until: AwareDatetime
    knowledge_cutoff: AwareDatetime
    thesis_version: Text
    legs: list[Leg]
    market: MarketObservation
    expected_holding_seconds: Count
    max_holding_seconds: Count
    max_position_loss_krw: Positive
    min_reward_risk: Positive
    expected_round_trip_cost_krw: Nonnegative
    quant_signal_valid: StrictBool
    quant_risk_valid: StrictBool
    invalidation_conditions: list[Text]
    conditional_expected_pnl_krw: float | None = None
    conditional_risk_krw: Nonnegative | None = None
    estimate_reference: str | None = None

    @model_validator(mode='after')
    def spread(self):
        if len(self.legs) != 2 or {x.instrument.role for x in self.legs} not in ({'NAVER', 'INDEX'}, {'STOCK', 'INDEX'}):
            raise ValueError('Exactly one STOCK (legacy NAVER) and one INDEX leg required')
        if len({x.instrument.contract_code for x in self.legs}) != 2:
            raise ValueError('Duplicate contracts')
        if len({x.side for x in self.legs}) != 2:
            raise ValueError('Spread legs must have opposite sides')
        if not self.knowledge_cutoff <= self.signal_time < self.valid_until:
            raise ValueError('Invalid candidate times')
        if self.market.observed_at > self.signal_time or any(
                q.observed_at > q.received_at or q.received_at > self.signal_time for q in self.market.quotes):
            raise ValueError('Market observations must be available at signal time')
        if any(max(l.cost_verified_at, l.instrument.verified_at) > self.signal_time for l in self.legs):
            raise ValueError('Contract/cost verification is later than signal time')
        if self.expected_holding_seconds > self.max_holding_seconds:
            raise ValueError('Expected holding exceeds maximum')
        if (self.conditional_expected_pnl_krw is not None or self.conditional_risk_krw is not None) and not self.estimate_reference:
            raise ValueError('Conditional estimates require quant validation provenance')
        return self


class Finding(Contract):
    topic: Literal['NEW_INFORMATION', 'ALREADY_KNOWN', 'RELATIVE_VALUE', 'TEMPORARY_FLOW',
                   'BETA', 'PRICE_CONFLICT', 'LIMITATIONS']
    classification: Literal['VERIFIED_FACT', 'SUPPORTED_HYPOTHESIS', 'UNKNOWN']
    statement: Text
    evidence_ids: list[str]


class Hypothesis(Contract):
    hypothesis: Literal['H1', 'H2']
    assessment: Literal['SUPPORTED', 'OPPOSED', 'UNRESOLVED']
    supporting_evidence_ids: list[str]
    opposing_evidence_ids: list[str]
    explanation: Text


class ConvergenceAnalysis(Contract):
    dislocation: Literal['TEMPORARY_SUPPORTED', 'STRUCTURAL_SUPPORTED', 'UNRESOLVED']
    baseline_validity: Literal['SUPPORTED', 'CONTRADICTED', 'NOT_ESTABLISHED']
    intraday_reversion: Literal['SUPPORTED', 'CONTRADICTED', 'NOT_ESTABLISHED']
    temporary_evidence_ids: list[str]
    structural_evidence_ids: list[str]
    baseline_evidence_ids: list[str]
    horizon_evidence_ids: list[str]
    market_evidence_ids: list[str]
    explanation: Text
    unknowns: list[str]


class ThesisAnalysis(Contract):
    evidence_asof: AwareDatetime
    findings: list[Finding]
    hypotheses: list[Hypothesis]
    market_conflict: Literal['OBSERVED', 'NOT_ESTABLISHED']
    causal_attribution: Literal['NOT_ESTABLISHED', 'SUPPORTED_BY_EXTERNAL_EVIDENCE']
    causal_evidence_ids: list[str]
    unknowns: list[str]
    convergence: ConvergenceAnalysis | None = None


class Citation(Contract):
    evidence_id: Text
    quote: Text


class Contradiction(Contract):
    reason_code: Literal['STRUCTURAL_REPRICING', 'MATERIAL_GUIDANCE_CHANGE', 'BETA_REGIME_BREAK']
    citations: list[Citation]
    naver_relative_value_effect: Literal['UP', 'DOWN']
    material: StrictBool
    direct_conflict: StrictBool
    economic_mechanism: Text
    horizon_start: AwareDatetime
    horizon_end: AwareDatetime
    horizon_rationale: Text
    priced_in_assessment: Literal['SUPPORTED', 'NOT_ESTABLISHED', 'PARTIAL']
    market_evidence_ids: list[str]


class TradeDecision(Contract):
    candidate_id: Text
    decision_id: Text
    evidence_asof: AwareDatetime
    action: Literal['FOLLOW_QUANT', 'VETO', 'PENDING']
    thesis_status: Literal['NOT_CONTRADICTED', 'CONTRADICTED', 'UNREVIEWED']
    reason_code: Literal['NO_VERIFIED_CONTRADICTION', 'STRUCTURAL_REPRICING', 'MATERIAL_GUIDANCE_CHANGE',
                         'BETA_REGIME_BREAK', 'MATERIAL_EVENT_UNAVAILABLE', 'REQUIRED_COLLECTION_FAILED']
    supporting_evidence_ids: list[str]
    contradicting_evidence_ids: list[str]
    material_event_status: Literal['NO_NEW_EVENT', 'REVIEWED', 'UNAVAILABLE']
    market_conflict: Literal['OBSERVED', 'NOT_ESTABLISHED']
    explanation: Text
    valid_until: AwareDatetime
    requires_quant_recheck: Literal[True]
    contradiction: Contradiction | None


class AccountCheck(Contract):
    checked_at: AwareDatetime
    environment: Literal['DEMO', 'REAL', 'UNKNOWN', 'SYNTHETIC']
    connected: StrictBool
    margin_ok: StrictBool
    position_limit_ok: StrictBool
    flat: StrictBool
    open_orders: StrictBool
    orderable_quantities: dict[str, Nonnegative]
    source_reference: Text


class Recheck(Contract):
    candidate_id: Text
    candidate_fingerprint: Text
    checked_at: AwareDatetime
    signal_valid: StrictBool
    risk_valid: StrictBool
    market: MarketObservation
    account: AccountCheck


class GuardResult(Contract):
    allowed: StrictBool
    reasons: list[str]
    round_trip_cost_krw: float
    target_net_pnl_krw: float
    stop_loss_krw: float
    reward_risk: float
    expected_utility_status: Literal['QUANT_VERIFIED', 'NOT_ESTIMATED']


class EngineResult(Contract):
    status: Literal['EVALUATED', 'BLOCKED', 'ERROR', 'EXPIRED']
    decision: TradeDecision | None
    guard: GuardResult
    cache_hit: StrictBool
    analysis_id: str | None
    revision_of: str | None
    error_code: str | None
    order_authority: Literal[False] = False


class PositionState(Contract):
    position_id: Text
    candidate: QuantCandidate
    opened_at: AwareDatetime
    initial_decision_id: Text
    reviewed_evidence_ids: list[str]
    stop_triggered: StrictBool
    quant_invalidation_triggered: StrictBool
    position_anomaly: StrictBool
    one_leg_filled: StrictBool
    market: MarketObservation

    @model_validator(mode='after')
    def entry_time(self):
        if not self.candidate.signal_time <= self.opened_at < self.candidate.valid_until:
            raise ValueError('Position entry must be within original candidate lifetime')
        return self


class PositionDecision(Contract):
    position_id: Text
    decision_id: Text
    revision_of: Text
    evidence_asof: AwareDatetime
    action: Literal['KEEP', 'EXIT_RECOMMEND']
    reason_code: Text
    evidence_ids: list[str]
    explanation: Text
    control_action: Literal['NONE', 'FORCE_EXIT', 'RECOVER_LEGS']
    review_status: Literal['REVIEWED', 'NO_NEW_EVENT', 'PENDING', 'ERROR', 'HARD_OVERRIDE']


def wire(value: BaseModel):
    return value.model_dump(mode='json')


def strict_json_schema(model):
    """Responses strict schema: every property required; nullable fields stay nullable."""
    schema = model.model_json_schema()
    def visit(node):
        if isinstance(node, dict):
            node.pop('default', None)
            if node.get('type') == 'object':
                node['additionalProperties'] = False
                node['required'] = list(node.get('properties', {}))
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)
    visit(schema)
    return schema
