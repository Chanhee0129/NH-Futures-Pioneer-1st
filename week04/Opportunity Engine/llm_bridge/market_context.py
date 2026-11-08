"""Read the existing frozen quant model and observations; never fit a new model."""
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from week04.llm_decision.decision_logger import instant

def review_context(candidate):
    """Only policy-validation attributes; never an executable order proposal."""
    return SimpleNamespace(candidate_id=candidate['candidate_id'],
        signal_time=instant(candidate['created_at']), valid_until=instant(candidate['expires_at']),
        expected_holding_seconds=candidate['risk_plan']['max_holding_seconds'],
        legs=[SimpleNamespace(side=l['side'], instrument=SimpleNamespace(role=role))
              for role, l in zip(('NAVER', 'INDEX'), candidate['legs'])])


def _observed_context(candidate, history):
    from opportunity.statistics import spread_value
    from opportunity.models import PairSnapshot
    frozen, signal = candidate['frozen_spread'], candidate['signal']
    current = PairSnapshot.from_dict(candidate['snapshot'])
    points = []
    for item in history:
        row = item if isinstance(item, PairSnapshot) else PairSnapshot.from_dict(item)
        if row.observed_at > current.observed_at:
            raise ValueError('Future quant history')
        value = spread_value(row.naver.close, row.index.close, signal['beta'],
                             frozen['reference_naver'], frozen['reference_index'])
        points.append({'bar_end': row.naver.bar_end.isoformat(), 'residual': value,
                       'naver_close': row.naver.close, 'index_close': row.index.close})
    current_residual = signal['spread']
    changes = {}
    for minutes in (5, 15):
        wanted = current.naver.bar_end-timedelta(minutes=minutes)
        prior = next((p for p in reversed(points) if instant(p['bar_end']) == wanted), None)
        changes[f'residual_change_{minutes}m'] = current_residual-prior['residual'] if prior else None
    delta = changes['residual_change_5m']
    distance_change = None if delta is None else abs(current_residual-signal['baseline']['mean']) - abs(
        current_residual-delta-signal['baseline']['mean'])
    return {'observed_at': current.observed_at.isoformat(), 'beta': signal['beta'],
        'r_squared': signal['r_squared'], 'beta_stability': 'NOT_MEASURED_BY_R_SQUARED',
        'residual': current_residual, 'z_score': signal['z_score'], **changes,
        'distance_to_baseline_change_5m': distance_change,
        'residual_state': 'UNKNOWN' if distance_change is None else 'WIDENING' if distance_change > 0 else
                          'NARROWING' if distance_change < 0 else 'STABLE',
        'frozen_statistical_baseline': deepcopy(signal['baseline']),
        'frozen_execution_baseline': {k: frozen[k] for k in ('mean', 'std', 'beta', 'reference_naver', 'reference_index')},
        'recent_completed_bars': points[-16:], 'snapshot': deepcopy(candidate['snapshot']),
        'holding_horizon_upper_bound_seconds': candidate['risk_plan']['max_holding_seconds'],
        'expected_time_to_reversion_seconds': None, 'reversion_probability': None,
        'flatten_at': candidate['risk_plan']['flatten_at'],
        'remaining_intraday_seconds': max(0, (instant(candidate['risk_plan']['flatten_at'])-current.observed_at).total_seconds()),
        'source_reference': 'quant://'+candidate['model']['model_id']+'/'+current.observed_at.isoformat()}



class MarketContextBuilder:
    def build(self, candidate, history):
        try:
            context = _observed_context(candidate, history)
        except (KeyError, TypeError):
            return {'status': 'UNKNOWN', 'unknowns': ['Required frozen model or snapshot fields unavailable'],
                'residual_change_5m': None, 'residual_change_15m': None, 'residual_state': 'UNKNOWN',
                'beta': None, 'reversion_probability': None, 'expected_time_to_reversion_seconds': None}
        context['status'] = 'OBSERVED'
        context['availability'] = {key: 'UNKNOWN' if context[key] is None else 'OBSERVED'
            for key in ('residual_change_5m', 'residual_change_15m', 'beta', 'residual', 'z_score')}
        context['quote_status'] = {}
        snapshot = context['snapshot']
        for role in ('naver', 'index'):
            q = snapshot[role]
            if any(q.get(k) is None for k in ('bid', 'ask', 'bid_qty', 'ask_qty', 'quote_time')):
                status = 'UNKNOWN'
            elif q['bid'] >= q['ask'] or instant(q['quote_time']) > instant(snapshot['observed_at']):
                status = 'INVALID'
            else:
                # Report age; the unchanged native config decides the valid threshold.
                status = 'OBSERVED'
            context['quote_status'][role] = {'status': status, 'age_at_snapshot_seconds':
                (instant(snapshot['observed_at'])-instant(q['quote_time'])).total_seconds() if q.get('quote_time') else None}
        return context


def market_context(candidate, history):
    return MarketContextBuilder().build(candidate, history)
