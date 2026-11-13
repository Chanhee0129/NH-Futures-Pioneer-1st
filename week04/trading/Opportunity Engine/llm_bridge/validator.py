"""Direction-blind thesis analysis followed by quant-first trade validation."""
from copy import deepcopy
from uuid import uuid4
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot, ThesisAnalysis, TradeDecision, wire
from week04.trading.llm_decision.decision_logger import digest, instant
from week04.trading.llm_decision.evidence_builder import pending_reason
from week04.trading.llm_decision import earnings_analyzer as stage_a, thesis_validator as stage_b
from .event_evidence import EventEvidenceBuilder
from .market_context import review_context
from .risk import CashSpreadRiskPolicy, cash_spread_guard
from .prompts import ANALYSIS_SYSTEM, VALIDATION_SYSTEM, PROMPT_VERSION
from .output_schema import bind_evidence_ids

def suitability(decision, analysis):
    if decision.action == 'VETO':
        return 'UNSUITABLE_VERIFIED_CONTRADICTION'
    if decision.action == 'PENDING':
        return 'PENDING_REQUIRED_EVIDENCE'
    c = analysis.convergence if analysis else None
    if c and c.dislocation == 'TEMPORARY_SUPPORTED' and c.baseline_validity == 'SUPPORTED' and c.intraday_reversion == 'SUPPORTED':
        return 'SUPPORTED_INTRADAY_REVERSION'
    return 'QUANT_ELIGIBLE_UNCONTRADICTED'


def rank_suitability(reviews, now):
    """Preference among still-valid risk-qualified candidates, never order authorization.

    Stable sort preserves the quant input order within each evidence-based tier.
    Unknown reversion likelihood does not exclude a quantitatively valid proposal.
    """
    tiers = {'SUPPORTED_INTRADAY_REVERSION': 0, 'QUANT_ELIGIBLE_UNCONTRADICTED': 1}
    eligible = [r for r in reviews if r.get('suitability') in tiers and r.get('guard', {}).get('allowed') and
                r.get('decision') and r['decision']['action'] == 'FOLLOW_QUANT' and
                instant(r['decision']['evidence_asof']) <= now < instant(r['decision']['valid_until']) and
                r['status'] == 'EVALUATED']
    return [r['candidate_id'] for r in sorted(eligible, key=lambda r: tiers[r['suitability']])]


class SpreadReversionValidator:
    def __init__(self, provider, logger, *, mode='SHADOW', risk_policy=None, max_evidence_age_seconds=120,
                 skip_unneeded_trade_call=True):
        if mode not in {'MOCK', 'SHADOW'} or (mode != 'MOCK' and provider.model_version.startswith('mock:')):
            raise ValueError('This adapter supports MOCK or model-backed SHADOW only')
        self.provider, self.log, self.mode = provider, logger, mode
        self.risk_policy = risk_policy or CashSpreadRiskPolicy()
        self.max_evidence_age = max_evidence_age_seconds
        self.skip_unneeded_trade_call = skip_unneeded_trade_call
        self.evidence = EventEvidenceBuilder(logger, mode=mode, max_evidence_age_seconds=max_evidence_age_seconds)

    def now(self):
        return instant(self.log.store.clock())

    def freeze(self, candidate, history, external):
        return self.evidence.freeze(candidate, history, external)

    def review(self, candidate, config, history, external=None):
        c = deepcopy(candidate)
        ctx = review_context(c)
        cid = c['candidate_id']
        self.log.bind_candidate('opportunity:'+cid, digest(c))
        previous = self.log.store.state('opportunity_latest:'+cid)
        guard = cash_spread_guard(c, config, c['snapshot'], ctx.signal_time, self.risk_policy, self.mode)
        result = {'candidate_id': cid, 'candidate_fingerprint': digest(c), 'status': 'ERROR', 'decision': None,
            'analysis': None, 'guard': wire(guard), 'suitability': 'UNREVIEWED', 'cache_hit': False,
            'revision_of': previous, 'execution_allowed': False, 'orders_sent': 0}
        key = None
        claimed = False
        try:
            if self.now() >= ctx.valid_until:
                raise TimeoutError()
            s, market = self.freeze(c, history, external)
            key = digest([digest(c), [wire(e) for e in s.evidence], [wire(e) for e in s.events],
                pending_reason(s), s.knowledge_cutoff.isoformat(), self.provider.model_version, PROMPT_VERSION,
                digest([ANALYSIS_SYSTEM, VALIDATION_SYSTEM]), wire(self.risk_policy), self.mode,
                self.skip_unneeded_trade_call])
            cached = self.log.cached('opportunity:'+key)
            if cached:
                cached_snapshot = EvidenceSnapshot.model_validate(cached['evidence_snapshot'])
                stage_b.validate_decision(cached['decision'], ctx, cached_snapshot, self.now())
                if cached['analysis']:
                    stage_a.validate_analysis(cached['analysis'], cached_snapshot)
                result = {**cached, 'cache_hit': True}
                return result
            claimed = self.log.claim('opportunity:'+key, self.now())
            if not claimed:
                raise RuntimeError('REVIEW_IN_PROGRESS')
            did = 'decision_'+uuid4().hex
            envelope = {'candidate_id': cid, 'decision_id': did, 'evidence_asof': s.asof.isoformat(),
                        'valid_until': c['expires_at']}
            analysis = None
            if pending_reason(s):
                result['decision_basis'] = 'REQUIRED_EVIDENCE_UNAVAILABLE'
                d = TradeDecision(**envelope, action='PENDING', thesis_status='UNREVIEWED',
                    reason_code=pending_reason(s), supporting_evidence_ids=[], contradicting_evidence_ids=[],
                    material_event_status='UNAVAILABLE', market_conflict='NOT_ESTABLISHED',
                    explanation='Required external evidence collection is incomplete.',
                    requires_quant_recheck=True, contradiction=None)
            else:
                analysis, analysis_hit, memo = self.evidence.analyze(s, market, self.provider, ctx.valid_until)
                result.update(analysis_cache_hit=analysis_hit, analysis_memo_id=memo)
                if self.now() >= ctx.valid_until:
                    raise TimeoutError()
                new_company = [e for e in s.evidence if e.verified and
                    e.document_type in {'EARNINGS', 'DISCLOSURE', 'NEWS'} and e.published_at > s.knowledge_cutoff]
                if self.skip_unneeded_trade_call and not new_company:
                    # After real direction-blind LLM analysis, there is no evidence
                    # that could legally substantiate a VETO. Required-source status
                    # was checked above. Apply the user's quant-first default in code
                    # instead of spending the remaining TTL asking for price certainty.
                    result['decision_basis'] = 'POLICY_AFTER_LLM_ANALYSIS'
                    raw = {**envelope, 'action': 'FOLLOW_QUANT', 'thesis_status': 'NOT_CONTRADICTED',
                        'reason_code': 'NO_VERIFIED_CONTRADICTION',
                        'supporting_evidence_ids': [e.evidence_id for e in s.evidence if e.document_type == 'MARKET'],
                        'contradicting_evidence_ids': [], 'material_event_status': 'NO_NEW_EVENT',
                        'market_conflict': analysis.market_conflict,
                        'explanation': 'Quant-first policy follows the candidate after evidence-linked LLM thesis review; no verified new company evidence establishes a directional contradiction.',
                        'requires_quant_recheck': True, 'contradiction': None}
                else:
                    result['decision_basis'] = 'MODEL_VALIDATED_TRADE'
                    raw = self.provider.complete('trade_validator', VALIDATION_SYSTEM, {'candidate': c,
                        'stage_a': wire(analysis), 'evidence': wire(s), 'envelope': envelope},
                        bind_evidence_ids(TradeDecision, [e.evidence_id for e in s.evidence]),
                        timeout=(ctx.valid_until-self.now()).total_seconds())
                if self.now() >= ctx.valid_until:
                    raise TimeoutError()
                d = stage_b.validate_decision(raw, ctx, s, self.now(), expected_decision_id=did)
            if self.now() >= ctx.valid_until:
                raise TimeoutError()
            result.update(status='EVALUATED', decision=wire(d), analysis=wire(analysis) if analysis else None,
                suitability=suitability(d, analysis), evidence_snapshot=wire(s), reviewed_at=self.now().isoformat())
            self.log.write('spread_validated_decision', {'decision': wire(d), 'candidate_id': cid,
                'model_version': self.provider.model_version, 'prompt_version': PROMPT_VERSION,
                'analysis_memo_id': result.get('analysis_memo_id')})
            self.log.cache('opportunity:'+key, 'opportunity_review', result)
            self.log.store.set_state('opportunity_latest:'+cid, d.decision_id)
            return result
        except Exception as exc:
            result.update(status='EXPIRED' if self.now() >= ctx.valid_until else 'ERROR', error_type=type(exc).__name__)
            return result
        finally:
            if claimed:
                self.log.release('opportunity:'+key)
            self.log.write('opportunity_result', result)
