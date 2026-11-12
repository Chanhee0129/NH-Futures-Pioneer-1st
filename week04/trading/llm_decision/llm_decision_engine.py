"""Orchestrates event-driven two-stage review. Never submits an order."""
from __future__ import annotations

import threading
from datetime import timedelta
from uuid import uuid4
from .decision_schema import (QuantCandidate, EvidenceSnapshot, ThesisAnalysis, TradeDecision,
    EngineResult, PositionDecision, wire)
from .decision_logger import digest, instant
from .decision_guard import DecisionGuard, fingerprint, forced_position_action
from .evidence_builder import pending_reason
from . import earnings_analyzer as stage_a
from . import thesis_validator as stage_b


class DecisionEngine:
    def __init__(self, provider, logger, *, mode='SHADOW', guard=None):
        if mode not in {'MOCK', 'SHADOW', 'MOCK_TRADE'}:
            raise ValueError('Live trading is not supported')
        if mode != 'MOCK' and provider.model_version.startswith('mock:'):
            raise ValueError('Synthetic provider is restricted to MOCK')
        self.provider, self.log, self.mode = provider, logger, mode
        self.guard = guard or DecisionGuard()
        self.lock = threading.RLock()

    def now(self):
        return instant(self.log.store.clock())

    def evaluate(self, candidate, snapshot):
        c = QuantCandidate.model_validate(candidate)
        s = EvidenceSnapshot.model_validate(snapshot)
        with self.lock:
            now = self.now()
            if s.asof > now or s.asof < c.signal_time or s.knowledge_cutoff != c.knowledge_cutoff:
                raise ValueError('Candidate and evidence cutoff mismatch')
            if self.mode != 'MOCK' and any(e.synthetic for e in s.evidence):
                raise ValueError('Synthetic evidence is forbidden outside MOCK')
            self.log.bind_candidate(c.candidate_id, fingerprint(c))
            guard = self.guard.check(c, now, self.mode)
            previous = self.log.store.state('w4_latest:' + c.candidate_id)
            original_guard = self.guard.check(c, c.signal_time, self.mode)
            if not original_guard.allowed:
                return self._result(c, 'BLOCKED', None, original_guard, False, None, previous, 'INVALID_SIGNAL_INPUTS')
            # Immutable signal-time books are retained for analysis. They may be
            # stale at a later reuse; a current execution recheck must replace them.
            hard_failure = set(guard.reasons) - {'STALE_MARKET', 'STALE_OR_FUTURE_QUOTE'}
            if hard_failure:
                return self._result(c, 'EXPIRED' if now >= c.valid_until else 'BLOCKED', None,
                                    guard, False, None, previous, 'HARD_GUARD')
            event_key = digest({'evidence': [wire(e) for e in s.evidence],
                'events': [wire(e) for e in s.events], 'coverage': s.coverage,
                'missing': s.missing_sources, 'pending': pending_reason(s),
                'knowledge_cutoff': s.knowledge_cutoff.isoformat(),
                'thesis_version': c.thesis_version, 'model_version': self.provider.model_version,
                'prompt_version': stage_a.PROMPT_VERSION,
                'prompt_hash': digest([stage_a.SYSTEM, stage_b.SYSTEM])})
            key = digest([fingerprint(c), event_key])
            cached = self.log.cached('decision:' + key)
            if cached:
                old_snapshot = EvidenceSnapshot.model_validate(cached['snapshot'])
                d = stage_b.validate_decision(cached['decision'], c, old_snapshot, now)
                return self._result(c, 'EVALUATED' if guard.allowed else 'BLOCKED', d, guard, True, cached['analysis_id'],
                                    cached['revision_of'], None)
            # A process lease prevents duplicate model calls across engine instances.
            if not self.log.claim(key, now):
                return self._result(c, 'ERROR', None, guard, False, None, previous, 'REVIEW_IN_PROGRESS')
            aid = None
            try:
                did = 'decision_' + uuid4().hex
                if pending_reason(s):
                    d = TradeDecision(candidate_id=c.candidate_id, decision_id=did, evidence_asof=s.asof,
                        action='PENDING', thesis_status='UNREVIEWED', reason_code=pending_reason(s),
                        supporting_evidence_ids=[], contradicting_evidence_ids=[],
                        material_event_status='UNAVAILABLE', market_conflict='NOT_ESTABLISHED',
                        explanation='Required event evidence must be collected and verified.',
                        valid_until=c.valid_until, requires_quant_recheck=True, contradiction=None)
                else:
                    analysis, aid = self._analyze(c, s, event_key)
                    if self.now() >= c.valid_until:
                        raise TimeoutError('Candidate expired during Stage A')
                    payload = {'candidate': wire(c), 'stage_a': wire(analysis), 'evidence': wire(s),
                        'envelope': {'candidate_id': c.candidate_id, 'decision_id': did,
                            'evidence_asof': s.asof.isoformat(), 'valid_until': c.valid_until.isoformat()}}
                    raw = self.provider.complete('trade_validator', stage_b.SYSTEM, payload, TradeDecision,
                        timeout=(c.valid_until-self.now()).total_seconds())
                    if self.now() >= c.valid_until:
                        raise TimeoutError('Candidate expired during Stage B')
                    d = stage_b.validate_decision(raw, c, s, self.now(), expected_decision_id=did)
                    if wire(d) != raw:
                        self.log.write('policy_normalization', {'decision_id': did, 'raw': raw, 'validated': wire(d)})
                finished_guard = self.guard.check(c, self.now(), self.mode)
                self.log.cache('decision:' + key, 'decision', {'decision': wire(d), 'snapshot': wire(s),
                    'analysis_id': aid, 'revision_of': previous})
                self.log.store.set_state('w4_latest:' + c.candidate_id, d.decision_id)
                return self._result(c, 'EVALUATED' if finished_guard.allowed else 'BLOCKED', d,
                                    finished_guard, False, aid, previous, None)
            except Exception as exc:
                finished = self.now()
                guard = self.guard.check(c, finished, self.mode)
                code = 'CANDIDATE_EXPIRED' if finished >= c.valid_until else type(exc).__name__
                self.log.write('validation_error', {'candidate_id': c.candidate_id, 'error_code': code})
                return self._result(c, 'EXPIRED' if finished >= c.valid_until else 'ERROR', None,
                                    guard, False, aid, previous, code)
            finally:
                self.log.release(key)

    def _analyze(self, c, s, event_key):
        # Only invoked for candidates/events, never by a price-tick subscription.
        key = 'analysis:' + digest([event_key, wire(c.market)])
        cached = self.log.cached(key)
        if cached:
            frozen = EvidenceSnapshot.model_validate(cached['snapshot'])
            return stage_a.validate_analysis(cached['analysis'], frozen), cached['analysis_id']
        raw = self.provider.complete('earnings_analysis', stage_a.SYSTEM,
            stage_a.stage_a_input(s, c.market), ThesisAnalysis,
            timeout=(c.valid_until-self.now()).total_seconds())
        analysis = stage_a.validate_analysis(raw, s)
        aid = 'analysis_' + uuid4().hex
        self.log.cache(key, 'analysis', {'analysis_id': aid, 'analysis': wire(analysis), 'snapshot': wire(s)})
        return analysis, aid

    def _result(self, c, status, decision, guard, hit, aid, revision, error):
        result = EngineResult(status=status, decision=decision, guard=guard, cache_hit=hit,
            analysis_id=aid, revision_of=revision, error_code=error)
        self.log.write('evaluation', {'candidate_id': c.candidate_id, 'mode': self.mode, **wire(result)})
        return result

    def review_position(self, position, snapshot):
        from .decision_schema import PositionState
        p = PositionState.model_validate(position)
        s = EvidenceSnapshot.model_validate(snapshot)
        now = self.now()
        control, reason = forced_position_action(p, now)
        previous = self.log.store.state('w4_position_latest:' + p.position_id, p.initial_decision_id)
        def emit(action, reason_code, ids, explanation, status, control_action='NONE'):
            d = PositionDecision(position_id=p.position_id, decision_id='position_' + uuid4().hex,
                revision_of=previous, evidence_asof=s.asof, action=action, reason_code=reason_code,
                evidence_ids=ids, explanation=explanation, control_action=control_action, review_status=status)
            self.log.write('position_decision', d)
            self.log.store.set_state('w4_position_latest:' + p.position_id, d.decision_id)
            return d
        if control != 'NONE':
            return emit('KEEP', reason, [], 'Existing quant exit/recovery must execute immediately.',
                        'HARD_OVERRIDE', control)
        if s.asof > now:
            raise ValueError('Future position evidence')
        if self.mode != 'MOCK' and (any(e.synthetic for e in s.evidence) or
                                   any(l.instrument.synthetic for l in p.candidate.legs)):
            raise ValueError('Synthetic position evidence is forbidden outside MOCK')
        missing = pending_reason(s)
        if missing:
            return emit('KEEP', missing, [], 'Event review pending; quant exits remain active.', 'PENDING')
        new = [e for e in s.evidence if e.verified and e.document_type in {'EARNINGS', 'DISCLOSURE', 'NEWS'}
               and e.evidence_id not in p.reviewed_evidence_ids and e.published_at > p.opened_at]
        if not new:
            return emit('KEEP', 'NO_NEW_MATERIAL_EVIDENCE', [], 'Maintain quant position rules.', 'NO_NEW_EVENT')
        # A short, non-orderable validation envelope for the original unchanged leg directions.
        deadline = min(now+timedelta(seconds=90), p.opened_at+timedelta(seconds=p.candidate.max_holding_seconds),
                       *(leg.instrument.force_flat_at for leg in p.candidate.legs))
        c = p.candidate.model_copy(update={'signal_time': now, 'valid_until': deadline,
            'knowledge_cutoff': p.opened_at, 'market': p.market,
            'expected_holding_seconds': min(p.candidate.expected_holding_seconds,
                max(1, int((p.opened_at+timedelta(seconds=p.candidate.max_holding_seconds)-now).total_seconds())))})
        s = s.model_copy(update={'asof': now, 'knowledge_cutoff': p.opened_at})
        key = 'position:' + digest([p.position_id, [wire(e) for e in new], p.candidate.thesis_version,
                                   self.provider.model_version, stage_a.PROMPT_VERSION])
        cached = self.log.cached(key)
        if cached and now < instant(cached['valid_until']):
            saved = PositionDecision.model_validate(cached['decision'])
            # Reuse event memo only; every call has already enforced current hard exits above.
            return emit(saved.action, saved.reason_code, saved.evidence_ids, saved.explanation, saved.review_status)
        try:
            analysis, _ = self._analyze(c, s, key)
            did = 'review_' + uuid4().hex
            raw = self.provider.complete('trade_validator', stage_b.SYSTEM, {'candidate': wire(c),
                'stage_a': wire(analysis), 'evidence': wire(s), 'envelope': {
                    'candidate_id': c.candidate_id, 'decision_id': did, 'evidence_asof': s.asof.isoformat(),
                    'valid_until': deadline.isoformat()}}, TradeDecision,
                timeout=(deadline-self.now()).total_seconds())
            control, reason = forced_position_action(p, self.now())
            if control != 'NONE':
                return emit('KEEP', reason, [], 'Quant exit overrides delayed model review.', 'HARD_OVERRIDE', control)
            d = stage_b.validate_decision(raw, c, s, self.now(), expected_decision_id=did)
            result = emit('EXIT_RECOMMEND' if d.action == 'VETO' else 'KEEP', d.reason_code,
                d.contradicting_evidence_ids, d.explanation, 'REVIEWED')
            memo_deadline = min(deadline, d.contradiction.horizon_end) if d.contradiction else deadline
            self.log.cache(key, 'position_memo', {'decision': wire(result), 'valid_until': memo_deadline.isoformat()})
            return result
        except Exception as exc:
            return emit('KEEP', type(exc).__name__, [], 'Review failed; existing quant exits remain active.', 'ERROR')
