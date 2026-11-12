"""Explicit synthetic model responses for contract tests; never a live fallback."""
from copy import deepcopy
from datetime import timedelta
from week04.trading.llm_decision.decision_logger import instant


class FixtureProvider:
    model_version = 'mock:final-v1'

    def __init__(self, *, conflict='NONE', hook=None):
        self.conflict, self.hook, self.calls = conflict, hook, []

    def complete(self, stage, system, payload, output_model, *, timeout=None):
        self.calls.append((stage, deepcopy(payload)))
        if stage == 'event_analyst':
            raw = {'as_of': payload['as_of'], 'fact_claims': [], 'hypotheses': [
                {'hypothesis': h, 'assessment': 'NOT_ESTABLISHED', 'supporting_evidence_ids': [],
                 'opposing_evidence_ids': [], 'rationale': 'Synthetic contract fixture: insufficient evidence.'}
                for h in ('H1', 'H2', 'H3')], 'counterarguments': ['Both temporary pressure and persistence remain possible.'],
                'unknowns': ['Future prices and beta stability are unknown.']}
        else:
            e = payload['envelope']
            raw = {**e, 'conflict': self.conflict, 'reversion_argument': 'Synthetic fixture: quant hypothesis not disproven.',
                'persistence_argument': 'Synthetic fixture: supplied company evidence may persist within the holding horizon.',
                'citations': [], 'market_observation_ids': [payload['market_card']['source_snapshot_id']],
                'reason_code': 'FIXTURE_ASSESSMENT', 'material': self.conflict == 'STRONG',
                'direct_conflict': self.conflict == 'STRONG', 'direction_effect': 'UP',
                'horizon_start': e['as_of'], 'horizon_end': (instant(e['as_of'])+timedelta(minutes=20)).isoformat(),
                'horizon_rationale': 'Synthetic fixture assumes impact during the next twenty minutes.',
                'causal_attribution': 'NOT_ESTABLISHED'}
            corporate = [d for d in payload['evidence_packet']['documents'] if d['document_type'] != 'MARKET']
            if self.conflict == 'STRONG' and corporate:
                d = corporate[0]
                raw['citations'] = [{'source_id': d['evidence_id'], 'excerpt_start': 0,
                    'excerpt_end': len(d['text']), 'quote': d['text']}]
        return self.hook(stage, raw, payload) if self.hook else raw
