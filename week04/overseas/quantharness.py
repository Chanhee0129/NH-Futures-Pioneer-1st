"""QuantHarness-style single-call price review for the native spread candidate.

QuantHarness (arXiv:2509.09995) separates indicator, pattern, trend and risk
agents. This adapter keeps that division of labour inside ONE Claude call: the
native Quant engine computes every number (RSI, MACD, momentum, trend slope,
range/breakout flags, realised volatility) from completed one-minute bars, and
the model only interprets the computed table. The model never sets prices,
quantities, margin, target or stop; FOLLOW_QUANT maps to ENTER, VETO to REJECT,
WAIT to WAIT, and the existing engine/executor re-validate every ENTER.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, pstdev
import sys
import threading
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from .market import SOURCE  # noqa: F401  (installs the Opportunity Engine package path)
from opportunity.decision_providers import DecisionProviderError, _CountingTransport, _request, _response
from opportunity.engine import OpportunityEngine
from opportunity.models import PairSnapshot, parse_time
from opportunity.statistics import spread_value
from week03.archive.src.common import digest

PROMPT_VERSION = 'quantharness-v2'
SYSTEM = '''You are the QuantHarness review for a two-leg futures spread (mean-reversion of a
beta-hedged cash spread). A deterministic Quant engine already computed every number in
the payload from completed one-minute bars: the entry signal (z-score of the spread
against its rolling baseline), the executable z from live bid/ask, hedge sizing,
conditional profit at target, round-trip cost, and a feature table. Your job is to
interpret the table like four QuantHarness agents and return ONE structured review:
- indicator: read RSI, MACD and momentum of the SPREAD. Overstretched readings that are
  already turning support reversion; readings still accelerating away argue against it.
- pattern: read range position, breakout and reversal flags. A fresh breakout of the
  spread beyond its range with no reversal bar argues against entering now.
- trend: read the slope / EMA relation of the spread and of each leg. A strong,
  persistent spread trend in the excursion direction argues against reversion.
- risk: state how likely the reversion hypothesis fails before target within the
  holding limit, and the main reason.
Rules: use only the payload; do not invent news, prices, sizes or probabilities beyond
the features. Monetary values are USD. "SHORT_SPREAD" means the primary leg is sold and
the hedge leg bought because the spread is above baseline; "LONG_SPREAD" is the reverse.
Decision ALLOW only when indicator/pattern/trend do not clearly contradict the
candidate strategy; VETO when the table shows a strong, consistent move against it
(for mean reversion: accelerating momentum, fresh breakout and strong trend all
aligned with the excursion); DEFER when the picture is mixed or a reversal has not
yet started. You never create trades: the only question is whether this Quant
candidate may proceed. market_regime classifies the spread over the lookback as
MEAN_REVERTING, TRENDING, UNSTABLE or UNKNOWN. evidence and counter_evidence list
the specific feature values you relied on; evidence_timestamp is the last_bar_end
of the feature table; review_valid_until must not exceed the candidate expires_at.
Keep text short and specific to the numbers. Never output anything but the JSON object.'''


class AgentView(BaseModel):
    model_config = ConfigDict(extra='forbid')
    assessment: Literal['SUPPORTS_REVERSION', 'NEUTRAL', 'AGAINST_REVERSION']
    note: str = Field(max_length=400)


class RiskView(BaseModel):
    model_config = ConfigDict(extra='forbid')
    failure_likelihood: Literal['LOW', 'MEDIUM', 'HIGH']
    main_risk: str = Field(max_length=400)


class QuantHarnessReview(BaseModel):
    """Required contract (brief section 5) plus the four QuantHarness agent views."""
    model_config = ConfigDict(extra='forbid')
    candidate_id: str = Field(max_length=256)
    decision: Literal['ALLOW', 'VETO', 'DEFER']
    market_regime: Literal['MEAN_REVERTING', 'TRENDING', 'UNSTABLE', 'UNKNOWN']
    reason: str = Field(max_length=800)
    evidence: list[str] = Field(max_length=8)
    counter_evidence: list[str] = Field(max_length=8)
    evidence_timestamp: str = Field(max_length=64)
    confidence: float = Field(ge=0, le=1)
    review_valid_until: str = Field(max_length=64)
    indicator: AgentView
    pattern: AgentView
    trend: AgentView
    risk: RiskView


# ---------------------------------------------------------------- indicators
def _ema(values, span):
    k = 2 / (span + 1)
    out = []
    for v in values:
        out.append(v if not out else out[-1] + k * (v - out[-1]))
    return out


def rsi(values, period=14):
    if len(values) < period + 1:
        return None
    deltas = [b - a for a, b in zip(values, values[1:])]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for g, l in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100 - 100 / (1 + rs)


def macd(values, fast=12, slow=26, signal=9):
    if len(values) < slow + signal:
        return None
    line = [f - s for f, s in zip(_ema(values, fast), _ema(values, slow))]
    sig = _ema(line[slow - 1:], signal)
    hist = line[-1] - sig[-1]
    prev_hist = line[-2] - sig[-2] if len(sig) >= 2 else hist
    return {'macd': line[-1], 'signal': sig[-1], 'histogram': hist, 'histogram_change': hist - prev_hist}


def slope(values):
    n = len(values)
    if n < 3:
        return None
    xs = list(range(n))
    mx, my = mean(xs), mean(values)
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, values))
    syy = sum((y - my) ** 2 for y in values)
    b = sxy / sxx
    r2 = (sxy * sxy / (sxx * syy)) if syy > 0 else 0.0
    return {'slope_per_bar': b, 'r_squared': min(1.0, max(0.0, r2))}


def _runs(values):
    """Number of consecutive final bars moving in the same direction (signed)."""
    count, sign = 0, 0
    for a, b in reversed(list(zip(values, values[1:]))):
        d = (b > a) - (b < a)
        if d == 0:
            break
        if sign == 0:
            sign = d
        if d != sign:
            break
        count += 1
    return sign * count


def price_features(history_rows, candidate, config):
    """Deterministic feature table; raises ValueError when the history is unusable."""
    rows = [PairSnapshot.from_dict(r) if isinstance(r, dict) else r for r in history_rows]
    rows = [r for r in rows if r.data_kind != 'synthetic' or candidate.get('data_kind') == 'synthetic']
    if len(rows) < 40:
        raise ValueError('quantharness_history_too_short')
    model = candidate['model']
    baseline = candidate['signal']['baseline']
    beta, ref_a, ref_b = model['beta'], model['reference_naver'], model['reference_index']
    std = baseline['std']
    if not std or std <= 0:
        raise ValueError('quantharness_zero_baseline_std')
    closes_a = [r.stock.close for r in rows]
    closes_b = [r.index.close for r in rows]
    spread = [spread_value(a, b, beta, ref_a, ref_b) for a, b in zip(closes_a, closes_b)]
    z = [(s - baseline['mean']) / std for s in spread]
    last_z = z[-1]
    sign = 1 if candidate['direction'] == 'SHORT_SPREAD' else -1
    signed_z = [sign * v for v in z]          # positive = excursion direction
    unit = lambda v: None if v is None else v / std

    def leg_return(series, n):
        return (series[-1] / series[-1 - n] - 1) * 100 if len(series) > n else None

    m = macd(spread)
    window20 = spread[-21:-1]
    prior_high, prior_low = (max(window20), min(window20)) if window20 else (None, None)
    rng = (prior_high - prior_low) if window20 else 0.0
    range_position = ((spread[-1] - prior_low) / rng) if rng else None
    diffs = [b - a for a, b in zip(spread, spread[1:])]
    vol20 = pstdev(diffs[-20:]) if len(diffs) >= 20 else None
    vol60 = pstdev(diffs[-60:]) if len(diffs) >= 60 else None
    run = _runs(signed_z)
    reversal = run < 0 and max(signed_z[-6:-1]) >= abs(candidate['signal']['z_score']) - 0.25
    sma_fast = mean(spread[-10:])
    sma_slow = mean(spread[-30:])
    trend20 = slope(signed_z[-20:])
    leg_trend = {}
    for name, series in (('primary', closes_a), ('hedge', closes_b)):
        t = slope(series[-20:])
        leg_trend[name] = {'slope_pct_per_bar': (t['slope_per_bar'] / series[-1] * 100) if t else None,
                           'r_squared': t['r_squared'] if t else None,
                           'return_5_bars_pct': leg_return(series, 5),
                           'return_15_bars_pct': leg_return(series, 15),
                           'return_30_bars_pct': leg_return(series, 30)}
    vols = {}
    for name, key in (('primary', 'stock'), ('hedge', 'index')):
        v = [getattr(r, key).volume for r in rows]
        base = mean(v[-60:]) if len(v) >= 60 else mean(v)
        vols[name] = {'last_5_bars_vs_60_bar_average': (mean(v[-5:]) / base) if base else None}
    half_life = None; phi = None
    if len(spread) >= 30:
        xs, ys = spread[-61:-1], spread[-60:]
        xs = xs[-len(ys):]
        mx, my = mean(xs), mean(ys)
        sxx = sum((x - mx) ** 2 for x in xs)
        if sxx > 0:
            phi = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
            if 0 < phi < 1:
                from math import log
                half_life = -log(2) / log(phi)
    features = {
        'convergence': {'ar1_phi': phi, 'half_life_bars': half_life},
        'bars_used': len(rows), 'bar_seconds': config.bar_seconds,
        'last_bar_end': rows[-1].stock.bar_end.isoformat(),
        'direction': candidate['direction'],
        'z_now': last_z, 'z_signed_toward_excursion': signed_z[-1],
        'z_path_last_10': [round(v, 3) for v in signed_z[-10:]],
        'z_max_abs_last_60': max(abs(v) for v in z[-60:]),
        'entry_z': config.entry_z, 'exit_z': config.exit_z, 'stop_z': config.stop_z,
        'indicator': {
            'rsi_14_of_spread': rsi(spread, 14),
            'rsi_reading': 'spread RSI above 70 or below 30 means overstretched in the excursion direction '
                           'when it agrees with the sign of z',
            'macd_in_std_units': {k: unit(v) for k, v in m.items()} if m else None,
            'momentum_std_units': {'5_bars': unit(spread[-1] - spread[-6]) * sign,
                                   '15_bars': unit(spread[-1] - spread[-16]) * sign,
                                   '30_bars': unit(spread[-1] - spread[-31]) * sign if len(spread) > 31 else None},
            'momentum_note': 'positive = still moving away from baseline in the excursion direction',
        },
        'pattern': {
            'range_position_20_bars': range_position,
            'breakout_above_20_bar_range': bool(window20) and spread[-1] > prior_high if sign > 0 else bool(window20) and spread[-1] < prior_low,
            'consecutive_bars_in_excursion_direction': max(run, 0),
            'consecutive_bars_reversing': max(-run, 0),
            'reversal_bar_after_excursion': bool(reversal),
            'reversal_note': 'True when the last bars moved back toward baseline right after the excursion peak',
        },
        'trend': {
            'spread_slope_20_bars_std_per_bar_toward_excursion': trend20['slope_per_bar'] if trend20 else None,
            'spread_slope_r_squared': trend20['r_squared'] if trend20 else None,
            'sma10_minus_sma30_std_units_toward_excursion': unit(sma_fast - sma_slow) * sign,
            'legs': leg_trend,
        },
        'volatility': {
            'spread_diff_std_20_over_60': (vol20 / vol60) if vol20 is not None and vol60 else None,
            'volume': vols,
        },
    }
    features['feature_hash'] = digest(features)
    return features


# ------------------------------------------------------------------ provider
class FixtureTransport:
    """Deterministic offline stand-in; never a fallback for a failed model call."""
    synthetic = True
    name = 'fixture'
    model_version = 'mock:quantharness-fixture'

    def __init__(self, verdict='ALLOW', risk='LOW', confidence=.8):
        self.verdict, self.risk, self.confidence, self.calls = verdict, risk, confidence, []

    def complete(self, stage, system, payload, output_model, *, timeout=None):
        self.calls.append((stage, deepcopy(payload)))
        view = {'assessment': 'NEUTRAL', 'note': 'fixture'}
        return output_model.model_validate({'candidate_id': payload['candidate']['candidate_id'],
            'decision': self.verdict, 'market_regime': 'UNKNOWN',
            'reason': 'Synthetic fixture review; not a model judgement.',
            'evidence': ['fixture'], 'counter_evidence': [],
            'evidence_timestamp': payload['features']['last_bar_end'],
            'confidence': self.confidence, 'review_valid_until': payload['candidate']['expires_at'],
            'indicator': view, 'pattern': view, 'trend': view,
            'risk': {'failure_likelihood': self.risk, 'main_risk': 'fixture'}}).model_dump(mode='json')

    def usage_summary(self):
        return {'reported_calls': len(self.calls), 'estimated_cost_usd': 0.0, 'scope': 'fixture'}


class QuantHarnessDecisionProvider:
    """Common decision-provider contract: review(request) -> ENTER/REJECT/WAIT."""

    def __init__(self, config, *, audit_dir, env_file=None, clock=None, transport=None,
                 model_override=None, min_confidence=0.0, veto_on_high_risk=True):
        root = Path(__file__).resolve().parents[2]
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from llm_bridge.logging import AuditLogger
        self.config = config
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.min_confidence, self.veto_on_high_risk = float(min_confidence), bool(veto_on_high_risk)
        self.closed = False
        self.approval_contexts = {}
        self._lock = threading.Lock()
        self._llm_calls = 0
        self.log = AuditLogger(audit_dir, clock=lambda: parse_time(self.clock()).isoformat())
        if transport is None:
            from week04.llm_decision.environment import llm_settings, provider_name
            from week04.llm_decision.providers import ConfiguredProvider
            if env_file is None or not Path(env_file).is_file():
                self.log.close()
                raise DecisionProviderError('llm_env_file_required')
            settings = llm_settings(Path(env_file))
            if provider_name(settings) != 'anthropic' or not settings.get('ANTHROPIC_API_KEY', '').strip():
                self.log.close()
                raise DecisionProviderError('anthropic_configuration_required')
            if model_override is not None:
                settings = {**settings, 'ANTHROPIC_MODEL': model_override}
            self.settings = settings
            transport = ConfiguredProvider(self.log, config=settings)
        self.transport = transport
        self.synthetic = bool(getattr(transport, 'synthetic', False))
        self.model_version = transport.model_version + ':' + PROMPT_VERSION
        self.counted = _CountingTransport(transport, self._count)

    def _count(self):
        with self._lock:
            self._llm_calls += 1

    @property
    def llm_calls(self):
        with self._lock:
            return self._llm_calls

    def _payload(self, value, now):
        c = value['candidate']
        features = price_features(value['history'], c, self.config)
        est = c.get('trade_estimate', {})
        flatten = parse_time(c['risk_plan']['flatten_at'])
        remaining = max(0.0, (flatten - now).total_seconds())
        return {'as_of': now.isoformat(), 'strategy': 'SPREAD_MEAN_REVERSION',
                'convergence': {**features.pop('convergence'),
                                'remaining_trading_seconds': remaining,
                                'holding_limit_seconds': c['risk_plan']['max_holding_seconds'],
                                'note': 'half-life from AR(1) of the spread over the lookback; None when not mean-reverting in sample'},
                'costs_usd': {'round_trip_total': est.get('round_trip_cost'), 'components': est.get('cost_components'),
                              'fees_per_side_per_contract': [self.config.stock.fee_per_contract, self.config.index.fee_per_contract],
                              'basis': 'public NH tariff + bid/ask + 1 tick slippage per fill; account fees reconcile after fills'},
                'position_and_risk': {'position_active': bool(getattr(self, 'position_active', False)),
                                      'max_position_loss_usd': 150, 'stop_z': self.config.stop_z,
                                      'realized_net_usd_today': getattr(self, 'realized_net_usd', None)},
                'events': {'provided': False, 'note': 'no news or macro events are supplied in price-only mode; do not assume any'},
                'candidate': {
                    'candidate_id': c['candidate_id'], 'created_at': c['created_at'], 'expires_at': c['expires_at'],
                    'direction': c['direction'],
                    'legs': [{k: l[k] for k in ('symbol', 'name', 'side', 'quantity', 'multiplier')} for l in c['legs']],
                    'signal_z': c['signal']['z_score'], 'beta': c['model']['beta'], 'beta_r_squared': c['model']['r_squared'],
                    'baseline_samples': c['signal']['baseline']['samples'],
                    'executable_z': est.get('z_score'), 'round_trip_cost_usd': est.get('round_trip_cost'),
                    'gross_profit_if_target_reached_usd': est.get('gross_profit_if_target_reached'),
                    'net_profit_if_target_reached_usd': est.get('net_profit_if_target_reached'),
                    'cost_filter_passed': est.get('cost_filter_passed'),
                    'max_holding_seconds': c['risk_plan']['max_holding_seconds'], 'flatten_at': c['risk_plan']['flatten_at'],
                    'target_exit_z': self.config.exit_z, 'stop_z': self.config.stop_z},
                'features': features, 'prompt_version': PROMPT_VERSION}, features

    def review(self, request):
        if self.closed:
            raise DecisionProviderError('provider_closed')
        value = _request(request)
        try:
            now = parse_time(self.clock())
            created, expires = parse_time(value['candidate']['created_at']), parse_time(value['expires_at'])
            if not created <= now < expires:
                raise DecisionProviderError('candidate_expired_or_future')
            payload, features = self._payload(value, now)
            remaining = (expires - now).total_seconds() - 1
            if remaining <= 2:
                raise DecisionProviderError('candidate_ttl_too_short_for_review', failure_reason='llm_review_expired')
            started = datetime.now(timezone.utc)
            raw = self.counted.complete('quantharness_review', SYSTEM, payload, QuantHarnessReview,
                                        timeout=min(25.0, remaining))
            review = QuantHarnessReview.model_validate(raw)
            if review.candidate_id != value['candidate_id']:
                raise DecisionProviderError('review_identity_mismatch', failure_reason='llm_review_validation_failed')
            try:
                valid_until = min(parse_time(review.review_valid_until), expires)
                evidence_at = parse_time(review.evidence_timestamp)
            except Exception:
                raise DecisionProviderError('review_time_fields_invalid', failure_reason='llm_review_validation_failed') from None
            if evidence_at > now or evidence_at != parse_time(features['last_bar_end']):
                raise DecisionProviderError('review_evidence_timestamp_mismatch', failure_reason='llm_review_validation_failed')
            if valid_until <= now:
                raise DecisionProviderError('review_already_expired', failure_reason='llm_review_expired')
            decision, policy = self._map(review)
            decision_id = 'qh_' + uuid4().hex
            evidence = [{'source': 'quantharness://price-features/' + features['feature_hash'],
                         'published_at': features['last_bar_end'], 'collected_at': now.isoformat()}]
            reason = (f"{review.decision}->{decision} ({policy}); regime={review.market_regime}; risk={review.risk.failure_likelihood}; "
                      f"indicator={review.indicator.assessment}; pattern={review.pattern.assessment}; "
                      f"trend={review.trend.assessment}; confidence={review.confidence:.2f}. {review.reason}")[:4000]
            response = _response(value, decision_id=decision_id, decision=decision, reason=reason,
                                 model_version=self.model_version, evidence=evidence)
            response['valid_until'] = valid_until.isoformat()
            if decision == 'ENTER':
                self.approval_contexts[value['candidate_id']] = {
                    'original': deepcopy(value['candidate']), 'response': deepcopy(response),
                    'candidate_hash': digest(value['candidate']), 'ready_at': now.isoformat()}
            self.log.write('llm_decisions', {'kind': 'quantharness_review', 'candidate_id': value['candidate_id'],
                'decision_id': decision_id, 'review': review.model_dump(mode='json'), 'policy': policy,
                'decision': decision, 'features_hash': features['feature_hash'],
                'started_at': started.isoformat(), 'completed_at': datetime.now(timezone.utc).isoformat(),
                'model_version': self.model_version, 'execution_allowed': False, 'orders_sent': 0})
            return response
        except DecisionProviderError:
            raise
        except ValueError as exc:
            raise DecisionProviderError('quantharness_review_failed:' + type(exc).__name__,
                                        failure_reason='llm_review_validation_failed') from None
        except Exception as exc:
            raise DecisionProviderError('quantharness_review_failed:' + type(exc).__name__,
                                        failure_reason='llm_review_unavailable') from None

    def _map(self, review):
        """Deterministic decision policy; the model never bypasses it."""
        if review.decision == 'VETO':
            return 'REJECT', 'veto'
        if review.decision == 'DEFER':
            return 'WAIT', 'defer'
        if self.veto_on_high_risk and review.risk.failure_likelihood == 'HIGH':
            return 'WAIT', 'allow_but_high_risk'
        if review.confidence < self.min_confidence:
            return 'WAIT', 'confidence_below_minimum'
        return 'ENTER', 'allow'

    def recheck_risk(self, candidate, snapshot, now):
        """Re-run the native trade evaluation on the latest quotes for the approved candidate."""
        ctx = self.approval_contexts.get(candidate.get('candidate_id'))
        if ctx is None or snapshot is None:
            return False
        original = ctx['original']
        if any(candidate.get(k) != original.get(k) for k in
               ('legs', 'direction', 'frozen_spread', 'model', 'risk_plan', 'source', 'data_kind')):
            return False
        try:
            check = OpportunityEngine(self.config)._trade_evaluation(original, snapshot, parse_time(now))
            self.log.write('risk_recheck', {'candidate_id': original['candidate_id'],
                                            'checked_at': parse_time(now).isoformat(), 'check': check})
            return check.get('ready') is True
        except Exception:
            return False

    def usage_summary(self):
        return self.transport.usage_summary() if hasattr(self.transport, 'usage_summary') else None

    def context_summary(self):
        return {'evidence': {'mode': 'price_features_only', 'prompt_version': PROMPT_VERSION},
                'risk_basis': 'native_quant'}

    def close(self):
        if not self.closed:
            self.closed = True
            self.log.close()
