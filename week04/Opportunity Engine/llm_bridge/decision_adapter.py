"""Validated FOLLOW/VETO/PENDING to the original ENTER/REJECT/WAIT interface."""
from copy import deepcopy
from week04.llm_decision.decision_schema import EvidenceSnapshot, wire
from week04.llm_decision.decision_logger import digest
from week04.llm_decision import thesis_validator as stage_b
from .market_context import review_context
from .risk import cash_spread_guard

class DecisionAdapter:
    def __init__(self, engine, reviewer, emit):
        self.engine, self.reviewer, self.emit = engine, reviewer, emit
        self.applied = set()

    @staticmethod
    def to_native(decision, candidate, snapshot, now):
        d = stage_b.validate_decision(decision, review_context(candidate), snapshot, now)
        action = {'FOLLOW_QUANT': 'ENTER', 'PENDING': 'WAIT', 'VETO': 'REJECT'}[d.action]
        ids = set(d.supporting_evidence_ids+d.contradicting_evidence_ids)
        if action == 'ENTER':
            ids.update(e.evidence_id for e in snapshot.evidence if e.document_type == 'MARKET')
        evidence = [{'source': e.source_reference, 'published_at': e.published_at.isoformat(),
                     'collected_at': e.first_seen_at.isoformat(), 'evidence_id': e.evidence_id}
                    for e in snapshot.evidence if e.evidence_id in ids]
        return {'candidate_id': candidate['candidate_id'], 'decision': action,
                'reason': d.explanation, 'evidence': evidence}

    def apply(self, result, now):
        response_id = (result['candidate_id'], (result.get('decision') or {}).get('decision_id'))
        if response_id in self.applied:
            self.emit({'status': 'llm_not_applied', 'reason': 'duplicate_response', 'orders_sent': 0})
            return
        self.applied.add(response_id)
        self.emit({'status': 'llm_shadow_review', 'review': deepcopy(result), 'orders_sent': 0})
        c = self.engine.pending_candidate
        if (result['status'] != 'EVALUATED' or not c or result['candidate_id'] != c['candidate_id'] or
                digest(c) != result['candidate_fingerprint']):
            self.emit({'status': 'llm_not_applied', 'reason': 'invalid_expired_or_replaced_candidate', 'orders_sent': 0})
            return
        s = EvidenceSnapshot.model_validate(result['evidence_snapshot'])
        payload = self.to_native(result['decision'], c, s, now)
        action = payload['decision']
        if action == 'ENTER':
            if self.engine.latest is None:
                self.emit({'status': 'decision_blocked', 'reason': 'latest_quant_snapshot_missing', 'orders_sent': 0})
                return
            guard = cash_spread_guard(c, self.engine.config, self.engine.latest, now,
                                     self.reviewer.risk_policy, self.reviewer.mode)
            self.emit({'status': 'llm_latest_guard', 'candidate_id': c['candidate_id'], 'guard': wire(guard), 'orders_sent': 0})
            if not guard.allowed:
                self.emit({'status': 'decision_blocked', 'reason': 'independent_cash_spread_guard', 'orders_sent': 0})
                return
        native = self.engine.accept_decision(payload, now)
        self.reviewer.log.write('opportunity_native_recheck', {'decision_id': result['decision']['decision_id'],
            'response_received_at': result.get('response_received_at'), 'accepted_at': now.isoformat(), 'native': native})
        self.emit(native)
        return native
