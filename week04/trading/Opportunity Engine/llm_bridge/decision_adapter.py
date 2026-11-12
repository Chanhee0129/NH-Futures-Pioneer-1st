"""Validated FOLLOW/VETO/PENDING to the original ENTER/REJECT/WAIT interface."""
from copy import deepcopy
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot, wire
from week04.trading.llm_decision.decision_logger import digest
from week04.trading.llm_decision import thesis_validator as stage_b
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


class FinalDecisionAdapter:
    """Strict final-design mapping; called only on the engine's owning event loop."""
    def __init__(self, engine, reviewer, emit):
        self.engine, self.reviewer, self.emit = engine, reviewer, emit
        self.applied = set()

    @staticmethod
    def to_native(result, candidate, now):
        from .schemas import PolicyDecision, EvidencePacket, MarketCard
        from .decision_policy import decide
        from .market_context import snapshot_id
        from week04.trading.llm_decision.assets import candidate_identity
        from week04.trading.llm_decision.decision_logger import instant
        d = PolicyDecision.model_validate(result['decision'])
        packet = EvidencePacket.model_validate(result['evidence_packet'])
        card = MarketCard.model_validate(result['market_card'])
        identity = candidate_identity(candidate)
        if packet.asset_context != identity or any(
                e.asset != identity['asset_id'] for e in packet.documents if e.document_type != 'MARKET'):
            raise ValueError('Decision company context differs from the candidate')
        if (d.candidate_id != candidate['candidate_id'] or d.valid_until != instant(candidate['expires_at']) or
                not d.evidence_asof <= now < d.valid_until or card.model_id != candidate['model']['model_id'] or
                card.source_snapshot_id != snapshot_id(candidate['snapshot'])):
            raise ValueError('Expired or mismatched decision/candidate/model')
        expected = decide(candidate, card, packet, result.get('assessment'),
                          model_version=result['model_version'], decision_id=d.decision_id)
        if d != expected:
            raise ValueError('Policy decision was changed after validation')
        docs = {e.evidence_id: e for e in packet.documents}
        if not set(d.evidence_ids) <= docs.keys():
            raise ValueError('Unknown decision evidence ID')
        evidence = []
        for eid in d.evidence_ids:
            e = docs[eid]
            if not e.verified or e.collected_at > d.evidence_asof:
                raise ValueError('Unverified or future evidence')
            evidence.append({'source': e.url, 'published_at': e.published_at.isoformat(),
                             'collected_at': e.collected_at.isoformat()})
        action = {'FOLLOW_QUANT': 'ENTER', 'VETO': 'REJECT', 'PENDING': 'WAIT'}[d.action]
        if action == 'ENTER' and not evidence:
            raise ValueError('ENTER requires actual evidence')
        return {'candidate_id': d.candidate_id, 'decision': action, 'reason': d.explanation, 'evidence': evidence}

    def apply(self, result, now):
        cid = result['candidate_id']
        def blocked(reason):
            row = {'status': 'llm_not_applied', 'candidate_id': cid, 'reason': reason, 'orders_sent': 0}
            self.reviewer.log.write('blocked_reasons', row)
            self.emit(row)
            return row
        if cid in self.applied:
            return blocked('DUPLICATE_RESPONSE')
        self.applied.add(cid)
        self.emit({'status': 'llm_shadow_review', 'review': deepcopy(result), 'orders_sent': 0})
        c = self.engine.pending_candidate
        if (result['status'] != 'EVALUATED' or not c or c['candidate_id'] != cid or
                digest(c) != result['candidate_fingerprint']):
            return blocked(result['status'] if result['status'] != 'EVALUATED' else 'CANDIDATE_REPLACED_OR_EXPIRED')
        try:
            payload = self.to_native(result, c, now)
        except (ValueError, TypeError, KeyError):
            return blocked('INVALID_OR_EXPIRED_DECISION')
        if payload['decision'] == 'ENTER':
            if self.engine.latest is None:
                return blocked('LATEST_QUANT_SNAPSHOT_MISSING')
            guard = cash_spread_guard(c, self.engine.config, self.engine.latest, now,
                                     self.reviewer.risk_policy, self.reviewer.mode)
            if not guard.allowed:
                return blocked('REJECT_QUANT:'+','.join(guard.reasons))
        before = {'pending_candidate_id': cid, 'armed': self.engine.armed}
        self.emit({'status': 'llm_adapter_payload', 'payload': payload, 'received_at': now.isoformat(),
                   'synthetic_response': self.reviewer.provider.model_version.startswith('mock:'), 'orders_sent': 0})
        native = self.engine.accept_decision(payload, now)
        self.reviewer.log.write('llm_decisions', {'kind': 'native_recheck', 'candidate_id': cid,
            'decision_id': result['decision']['decision_id'], 'accepted_at': now.isoformat(),
            'response_received_at': result.get('response_received_at'), 'payload': payload, 'native': native,
            'before': before, 'after': {'pending_candidate_id': (self.engine.pending_candidate or {}).get('candidate_id'),
                'armed': self.engine.armed}, 'execution_allowed': False})
        if native['status'] == 'reviewed_candidate':
            self.reviewer.log.write('reviewed_candidates', native)
        self.emit(native)
        return native
