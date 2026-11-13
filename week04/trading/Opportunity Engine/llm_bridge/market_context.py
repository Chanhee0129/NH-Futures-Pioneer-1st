"""Read the existing frozen quant model and observations; never fit a new model."""
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from week04.trading.llm_decision.decision_logger import instant
from week04.trading.llm_decision.assets import candidate_identity


def _holding_horizon_seconds(candidate):
    """후보의 최대 보유 시간과 당일 강제 청산 중 먼저 오는 한도를 반환한다."""
    limit = candidate['risk_plan']['max_holding_seconds']
    remaining = (instant(candidate['risk_plan']['flatten_at']) - instant(candidate['created_at'])).total_seconds()
    if type(limit) is not int or limit <= 0 or remaining < 1:
        raise ValueError('No valid intraday holding horizon')
    return min(limit, int(remaining))


def review_context(candidate):
    """Only policy-validation attributes; never an executable order proposal."""
    return SimpleNamespace(candidate_id=candidate['candidate_id'],
        signal_time=instant(candidate['created_at']), valid_until=instant(candidate['expires_at']),
        expected_holding_seconds=_holding_horizon_seconds(candidate),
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
    return {'asset_context': candidate_identity(candidate), 'observed_at': current.observed_at.isoformat(), 'beta': signal['beta'],
        'r_squared': signal['r_squared'], 'beta_stability': 'NOT_MEASURED_BY_R_SQUARED',
        'residual': current_residual, 'z_score': signal['z_score'], **changes,
        'distance_to_baseline_change_5m': distance_change,
        'residual_state': 'UNKNOWN' if distance_change is None else 'WIDENING' if distance_change > 0 else
                          'NARROWING' if distance_change < 0 else 'STABLE',
        'frozen_statistical_baseline': deepcopy(signal['baseline']),
        'frozen_execution_baseline': {k: frozen[k] for k in ('mean', 'std', 'beta', 'reference_naver', 'reference_index')},
        'recent_completed_bars': points[-16:], 'snapshot': deepcopy(candidate['snapshot']),
        'holding_horizon_upper_bound_seconds': _holding_horizon_seconds(candidate),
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


def snapshot_id(snapshot):
    from week04.trading.llm_decision.decision_logger import digest
    return 'mkt_'+digest(snapshot)[:32]


class MarketCardBuilder:
    """Two explicitly separate Z paths using the original spread_value function."""
    def build(self, candidate, history, config):
        from math import isclose
        from opportunity.models import PairSnapshot
        from opportunity.engine import OpportunityEngine
        from opportunity.statistics import spread_value
        from .schemas import MarketCard, ZPath, HistoricalReversion
        c = candidate
        row = PairSnapshot.from_dict(c['snapshot'])
        asof = instant(c['created_at'])
        if row.observed_at != asof or row.naver.bar_end > asof or row.index.bar_end != row.naver.bar_end:
            raise ValueError('Invalid frozen snapshot time')
        model, signal, frozen = c['model'], c['signal'], c['frozen_spread']
        if signal['model_id'] != model['model_id'] or signal['beta'] != model['beta']:
            raise ValueError('Signal/model mismatch')
        past = {}
        for item in history:
            r = item if isinstance(item, PairSnapshot) else PairSnapshot.from_dict(item)
            if r.observed_at > asof or max(r.naver.bar_end, r.index.bar_end) > r.observed_at:
                raise ValueError('Future history')
            if ((r.naver.symbol, r.index.symbol) != (row.naver.symbol, row.index.symbol) or
                    OpportunityEngine._provenance(r) != OpportunityEngine._provenance(row)):
                raise ValueError('Mixed history contract or source')
            if (r.data_kind == 'synthetic') != (row.data_kind == 'synthetic'):
                raise ValueError('Mixed synthetic and real history')
            if r.naver.bar_end.date() == row.naver.bar_end.date() and r.naver.bar_end == r.index.bar_end:
                past[r.naver.bar_end] = r
        def prices(r, execution):
            if not execution:
                return r.naver.close, r.index.close
            legs = (r.naver, r.index)
            if any(q.bid is None or q.ask is None or q.quote_time is None or q.bid >= q.ask or
                not 0 <= (r.observed_at-q.quote_time).total_seconds() <= config.max_quote_age_seconds for q in legs):
                return None
            if abs((legs[0].quote_time-legs[1].quote_time).total_seconds()) > config.max_quote_skew_seconds:
                return None
            return tuple((q.bid+q.ask)/2 for q in legs)
        def path(execution):
            basis = frozen if execution else {**signal['baseline'], 'beta': model['beta'],
                'reference_naver': model['reference_naver'], 'reference_index': model['reference_index']}
            current_prices = prices(row, execution)
            if current_prices is None or basis['std'] <= 0:
                raise ValueError('Missing valid executable prices or baseline')
            def residual(p):
                return spread_value(*p, basis['beta'], basis['reference_naver'], basis['reference_index'])
            value = residual(current_prices)
            z = (value-basis['mean'])/basis['std']
            supplied = c['trade_estimate'] if execution else signal
            if not isclose(z, supplied['z_score'], rel_tol=1e-8, abs_tol=1e-8):
                raise ValueError('Supplied Z does not match its stated beta/price basis')
            changes = {}
            for minutes in (5, 15):
                p = past.get(row.naver.bar_end-timedelta(minutes=minutes))
                pp = prices(p, execution) if p else None
                delta = value-residual(pp) if pp else None
                changes[f'residual_change_{minutes}m'] = delta
                changes[f'z_{minutes}m_change'] = delta/basis['std'] if delta is not None else None
            return ZPath(basis='EFFECTIVE_BETA_MIDQUOTE' if execution else 'MODEL_BETA_CLOSE',
                **{k: basis[k] for k in ('beta', 'reference_naver', 'reference_index', 'mean', 'std')},
                residual=value, z_score=z, **changes,
                historical_price_basis='SNAPSHOT_MIDQUOTE' if execution else 'COMPLETED_CLOSE')
        sig, exe = path(False), path(True)
        distances = [abs(exe.z_score)-abs(exe.z_score-d) for d in (exe.z_5m_change, exe.z_15m_change) if d is not None]
        shape = ('UNKNOWN' if not distances else 'WIDENING' if all(d > 0 for d in distances) else
                 'NARROWING' if all(d < 0 for d in distances) else 'MIXED')
        ages = {role: (asof-q.quote_time).total_seconds() if q.quote_time else None
                for role, q in (('naver', row.naver), ('index', row.index))}
        sid = snapshot_id(c['snapshot'])
        horizon = _holding_horizon_seconds(c)
        return MarketCard(candidate_id=c['candidate_id'], as_of=asof, source_snapshot_id=sid,
            model_id=model['model_id'], signal=sig, execution=exe,
            model_calibration={**{key: model.get(key) for key in
                ('return_frequency', 'samples', 'r_squared', 'first_price_date', 'last_price_date')},
                'source': model.get('beta_source', model.get('source')),
                'market_source': model.get('market_source', model.get('source'))},
            signed_entry_z=exe.z_score*(1 if c['direction'] == 'SHORT_SPREAD' else -1),
            z_definition='DIRECTION_SIGNED_EFFECTIVE_BETA_MIDQUOTE', recent_shape=shape,
            historical_reversion=HistoricalReversion(horizon_seconds=horizon), quote_status='VALID',
            quote_ages_seconds=ages, quote_skew_seconds=abs((row.naver.quote_time-row.index.quote_time).total_seconds()),
            remaining_intraday_seconds=max(0, (instant(c['risk_plan']['flatten_at'])-asof).total_seconds()),
            holding_horizon_seconds=horizon, computed_from=[sid],
            unknowns=['Beta/regime thresholds have not been validated.',
                      'Independent episode outcomes, reversion probability and half-life are UNKNOWN.'])
