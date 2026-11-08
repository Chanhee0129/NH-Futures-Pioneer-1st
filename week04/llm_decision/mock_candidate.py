"""Explicitly SYNTHETIC fixtures. Codes below can never reach NH outside MOCK."""
from datetime import datetime, timedelta, timezone
from .decision_schema import (QuantCandidate, Instrument, Leg, Quote, MarketObservation,
    AccountCheck, Recheck, wire)
from .decision_guard import fingerprint

KST = timezone(timedelta(hours=9))


def mock_candidate(now=None, *, candidate_id='mock_naver_001', side='SELL'):
    now = (now or datetime(2026, 11, 12, 10, 0, tzinfo=KST)).astimezone(KST)
    legs, quotes = [], []
    for role, code, price, mult, tick, qty, trade_side, target, stop in [
        ('NAVER', 'SYNTHETIC_NAVER', 200000, 10, 100, 1, side,
         198000 if side == 'SELL' else 202100, 201000 if side == 'SELL' else 199100),
        ('INDEX', 'SYNTHETIC_MINI', 400, 10000, 0.02, 1, 'BUY' if side == 'SELL' else 'SELL',
         400.5 if side == 'SELL' else 399.5, 399.8 if side == 'SELL' else 400.2)]:
        # Arbitrary test prices, multipliers and session windows; no real specifications.
        instrument = Instrument(role=role, contract_code=code, product_name='SYNTHETIC '+role,
            contract_month='202612', expiry_date='2026-12-10', multiplier=mult, tick_size=tick,
            verified_at=now, master_reference='fixture://synthetic-master',
            session_reference='fixture://synthetic-session',
            session_open=now.replace(hour=9, minute=0, second=0),
            entry_cutoff=now.replace(hour=14, minute=0, second=0),
            force_flat_at=now.replace(hour=15, minute=0, second=0),
            session_close=now.replace(hour=15, minute=30, second=0), synthetic=True)
        quotes.append(Quote(contract_code=code, bid=price, ask=price+tick, bid_quantity=20,
            ask_quantity=20, volume=1000, observed_at=now, received_at=now, source_reference='fixture://book'))
        legs.append(Leg(instrument=instrument, side=trade_side, quantity=qty,
            entry_price=price+tick if trade_side == 'BUY' else price, target_price=target, stop_price=stop,
            fee_per_contract_per_side=100, slippage_ticks_per_side=1,
            cost_verified_at=now, cost_reference='fixture://fees'))
    market = MarketObservation(observed_at=now, beta=1.1, beta_stable=True, residual=0.025,
        z_score=2.5, residual_change_5m=0.002, residual_change_15m=0.004, residual_state='WIDENING',
        naver_return_since_event=None, index_return_since_event=None, quotes=quotes,
        source_reference='fixture://quant-observation')
    return QuantCandidate(candidate_id=candidate_id, signal_time=now, valid_until=now+timedelta(minutes=3),
        knowledge_cutoff=now-timedelta(hours=2), thesis_version='mock-convergence-v1', legs=legs, market=market,
        expected_holding_seconds=600, max_holding_seconds=1200, max_position_loss_krw=20000,
        min_reward_risk=1.2, expected_round_trip_cost_krw=2800,
        quant_signal_valid=True, quant_risk_valid=True,
        invalidation_conditions=['Synthetic quant stop boundary', 'Maximum holding 1200 seconds'])


class MockProvider:
    model_version = 'mock:deterministic-v1'

    def __init__(self, *, action='FOLLOW_QUANT', contradiction=None, stage_a_hook=None, hook=None):
        self.action, self.contradiction = action, contradiction
        self.stage_a_hook, self.hook = stage_a_hook, hook
        self.calls = []

    def complete(self, stage, system, payload, output_model, *, timeout=None):
        self.calls.append((stage, payload))
        if stage == 'earnings_analysis':
            result = {'evidence_asof': payload['evidence_asof'], 'findings': [
                {'topic': topic, 'classification': 'UNKNOWN', 'statement': 'SYNTHETIC: no verified conclusion.',
                 'evidence_ids': []} for topic in ('NEW_INFORMATION', 'ALREADY_KNOWN', 'RELATIVE_VALUE',
                    'TEMPORARY_FLOW', 'BETA', 'PRICE_CONFLICT', 'LIMITATIONS')],
                'hypotheses': [{'hypothesis': h, 'assessment': 'UNRESOLVED', 'supporting_evidence_ids': [],
                    'opposing_evidence_ids': [], 'explanation': 'Both remain possible in this synthetic fixture.'}
                    for h in ('H1', 'H2')], 'market_conflict': 'NOT_ESTABLISHED',
                'causal_attribution': 'NOT_ESTABLISHED', 'causal_evidence_ids': [],
                'convergence': {'dislocation': 'UNRESOLVED', 'baseline_validity': 'NOT_ESTABLISHED',
                    'intraday_reversion': 'NOT_ESTABLISHED', 'temporary_evidence_ids': [],
                    'structural_evidence_ids': [], 'baseline_evidence_ids': [], 'horizon_evidence_ids': [],
                    'market_evidence_ids': [], 'explanation': 'SYNTHETIC: no verified change to the convergence thesis.',
                    'unknowns': ['Probability and time to baseline reversion are not estimated.']},
                'unknowns': ['Future prices', 'No verified consensus']}
            return self.stage_a_hook(result, payload) if self.stage_a_hook else result
        env = payload['envelope']
        ids = [c['evidence_id'] for c in self.contradiction['citations']] if self.contradiction else []
        result = {**env, 'action': self.action,
            'thesis_status': 'CONTRADICTED' if self.action == 'VETO' else 'NOT_CONTRADICTED',
            'reason_code': self.contradiction['reason_code'] if self.contradiction else 'NO_VERIFIED_CONTRADICTION',
            'supporting_evidence_ids': [], 'contradicting_evidence_ids': ids,
            'material_event_status': 'REVIEWED' if payload['evidence']['evidence'] else 'NO_NEW_EVENT',
            'market_conflict': 'NOT_ESTABLISHED', 'explanation': 'SYNTHETIC: future price is uncertain; no verified contradiction.',
            'requires_quant_recheck': True, 'contradiction': self.contradiction}
        return self.hook(result, payload) if self.hook else result


class MockQuantAdapter:
    def __init__(self, clock):
        self.clock = clock

    def recheck(self, candidate):
        now = self.clock()
        market = candidate.market.model_copy(update={'observed_at': now, 'quotes': [
            q.model_copy(update={'observed_at': now, 'received_at': now}) for q in candidate.market.quotes]})
        return Recheck(candidate_id=candidate.candidate_id, candidate_fingerprint=fingerprint(candidate),
            checked_at=now, signal_valid=True, risk_valid=True, market=market,
            account=AccountCheck(checked_at=now, environment='SYNTHETIC', connected=True, margin_ok=True,
                position_limit_ok=True, flat=True, open_orders=False,
                orderable_quantities={l.instrument.contract_code: 20 for l in candidate.legs},
                source_reference='fixture://account'))
