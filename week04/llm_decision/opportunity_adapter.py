"""Native cash-spread bridge for Chanhee's Opportunity Engine. SHADOW only.

Joint target/stop cash spreads remain joint boundaries: no invented leg exit prices.
All engine mutation and response acceptance stay on the caller's market-data thread.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import json
import sys

from pydantic import AwareDatetime
from .decision_schema import (Contract, Positive, EvidenceSnapshot, ThesisAnalysis, TradeDecision,
    Instrument, GuardResult, wire)
from .decision_logger import digest, instant
from .evidence_builder import EvidenceBuilder, pending_reason
from . import earnings_analyzer as stage_a
from . import thesis_validator as stage_b


def import_opportunity():
    folder = Path(__file__).resolve().parents[1] / 'Opportunity Engine'
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))


class CashSpreadRiskPolicy(Contract):
    max_position_loss_krw: Positive | None = None
    min_reward_risk: Positive | None = None
    instruments: list[Instrument] = []
    cost_verified_at: AwareDatetime | None = None
    cost_reference: str | None = None


def review_context(candidate):
    """Only policy-validation attributes; never an executable order proposal."""
    return SimpleNamespace(candidate_id=candidate['candidate_id'],
        signal_time=instant(candidate['created_at']), valid_until=instant(candidate['expires_at']),
        expected_holding_seconds=candidate['risk_plan']['max_holding_seconds'],
        legs=[SimpleNamespace(side=l['side'], instrument=SimpleNamespace(role=role))
              for role, l in zip(('NAVER', 'INDEX'), candidate['legs'])])


def market_context(candidate, history):
    import_opportunity()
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


def cash_spread_guard(candidate, config, snapshot, now, policy, mode):
    """Recompute native midpoint-basis costs/target/stop; do not double count spread."""
    import_opportunity()
    from opportunity.models import PairSnapshot
    row = snapshot if isinstance(snapshot, PairSnapshot) else PairSnapshot.from_dict(snapshot)
    reasons = []
    start, end = instant(candidate['created_at']), instant(candidate['expires_at'])
    if not start <= now < end:
        reasons.append('CANDIDATE_EXPIRED_OR_FUTURE')
    if mode not in {'MOCK', 'SHADOW'}:
        reasons.append('ORDER_MODE_NOT_SUPPORTED')
    if (candidate['data_kind'] == 'synthetic' or row.data_kind == 'synthetic') and mode != 'MOCK':
        reasons.append('SYNTHETIC_DATA')
    if row.source != candidate['source'] or ('synthetic' in {row.data_kind, candidate['data_kind']} and
                                            row.data_kind != candidate['data_kind']):
        reasons.append('DATA_PROVENANCE_CHANGED')
    if not candidate['model']['ready'] or not candidate['sizing']['ready'] or not candidate['trade_estimate']['ready']:
        reasons.append('QUANT_NOT_READY')
    if candidate['direction'] not in {'SHORT_SPREAD', 'LONG_SPREAD'}:
        raise ValueError('Unknown spread direction')
    expected_sides = ['SELL', 'BUY'] if candidate['direction'] == 'SHORT_SPREAD' else ['BUY', 'SELL']
    if len(candidate['legs']) != 2 or [l['side'] for l in candidate['legs']] != expected_sides:
        raise ValueError('Quant direction/legs mismatch')
    cash, cost, gross_notional = 0., 0., 0.
    dates = []
    for index, (leg, quote, instrument) in enumerate(zip(candidate['legs'], (row.naver, row.index),
                                                       (config.naver, config.index))):
        if leg['symbol'] != quote.symbol or quote.symbol != instrument.symbol or leg['multiplier'] != instrument.multiplier:
            raise ValueError('Quant contract/multiplier mismatch')
        if type(leg['quantity']) is not int or not 0 < leg['quantity'] <= instrument.max_contracts:
            raise ValueError('Invalid quant quantity')
        if any(x is None for x in (quote.bid, quote.ask, quote.bid_qty, quote.ask_qty, quote.quote_time,
                                   instrument.tick_size, instrument.fee_per_contract)):
            raise ValueError('Missing quote/cost metadata')
        if not 0 <= (now-quote.quote_time).total_seconds() <= config.max_quote_age_seconds or quote.quote_time > row.observed_at:
            reasons.append('STALE_OR_FUTURE_QUOTE')
        if quote.bid >= quote.ask:
            reasons.append('INVALID_BOOK')
        if (quote.bid_qty if leg['side'] == 'SELL' else quote.ask_qty) < leg['quantity']:
            reasons.append('INSUFFICIENT_DEPTH')
        if any(abs(price/instrument.tick_size-round(price/instrument.tick_size)) > 1e-6 for price in (quote.bid, quote.ask)):
            reasons.append('INVALID_TICK_PRICE')
        dates.append(quote.quote_time)
        scale = leg['quantity']*instrument.multiplier
        cash += (1 if index == 0 else -1)*scale*(quote.bid+quote.ask)/2
        cost += scale*(quote.ask-quote.bid) + 2*config.slippage_ticks*scale*instrument.tick_size + 2*leg['quantity']*instrument.fee_per_contract
        gross_notional += scale*quote.ask
        if mode != 'MOCK':
            verified = next((i for i in policy.instruments if i.contract_code == leg['symbol']), None)
            if verified is None:
                reasons.append('CONTRACT_SESSION_NOT_VERIFIED')
            else:
                from .decision_guard import KST
                if (verified.synthetic or verified.role != ('NAVER', 'INDEX')[index] or
                        verified.multiplier != instrument.multiplier or verified.tick_size != instrument.tick_size or
                        verified.contract_month != str(leg['contract_month']).replace('-', '') or
                        verified.expiry_date.isoformat() != leg['expiry_date']):
                    reasons.append('CONTRACT_VERIFICATION_MISMATCH')
                if verified.expiry_date <= now.astimezone(KST).date():
                    reasons.append('EXPIRY_DAY_OR_EXPIRED')
                if not 0 <= (now-verified.verified_at).total_seconds() <= 86400:
                    reasons.append('STALE_CONTRACT_VERIFICATION')
                if not verified.session_open <= now < verified.entry_cutoff:
                    reasons.append('OUTSIDE_VERIFIED_SESSION')
                if now+timedelta(seconds=config.max_holding_seconds) > verified.force_flat_at:
                    reasons.append('HOLDING_EXCEEDS_VERIFIED_SESSION')
    if abs((dates[0]-dates[1]).total_seconds()) > config.max_quote_skew_seconds:
        reasons.append('QUOTE_TIME_SKEW')
    if not 0 <= (now-row.naver.bar_end).total_seconds() <= config.max_bar_age_seconds:
        reasons.append('STALE_BAR')
    if gross_notional > config.max_gross_notional:
        reasons.append('GROSS_NOTIONAL_LIMIT')
    if now+timedelta(seconds=config.max_holding_seconds) > instant(candidate['risk_plan']['flatten_at']):
        reasons.append('HOLDING_EXCEEDS_DAY')
    if policy.max_position_loss_krw is None or policy.min_reward_risk is None:
        reasons.append('RISK_LIMITS_NOT_CONFIGURED')
    if mode != 'MOCK' and (not policy.cost_reference or policy.cost_verified_at is None or
                          not 0 <= (now-policy.cost_verified_at).total_seconds() <= 86400):
        reasons.append('COST_NOT_VERIFIED')
    sign = 1 if candidate['direction'] == 'SHORT_SPREAD' else -1
    net = sign*(cash-candidate['frozen_spread']['target_cash_spread'])-cost
    loss = sign*(candidate['frozen_spread']['stop_cash_spread']-cash)+cost
    ratio = net/loss if loss > 0 else 0.
    if net <= 0 or loss <= 0 or (policy.min_reward_risk is not None and ratio < policy.min_reward_risk):
        reasons.append('INVALID_NET_REWARD_RISK')
    if policy.max_position_loss_krw is not None and loss > policy.max_position_loss_krw:
        reasons.append('POSITION_LOSS_LIMIT')
    if now == start and abs(cost-candidate['trade_estimate']['round_trip_cost']) > 0.01:
        reasons.append('QUANT_COST_MISMATCH')
    return GuardResult(allowed=not reasons, reasons=sorted(set(reasons)), round_trip_cost_krw=cost,
        target_net_pnl_krw=net, stop_loss_krw=loss, reward_risk=ratio, expected_utility_status='NOT_ESTIMATED')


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


class OpportunityReviewer:
    def __init__(self, provider, logger, *, mode='SHADOW', risk_policy=None, max_evidence_age_seconds=120):
        if mode not in {'MOCK', 'SHADOW'} or (mode != 'MOCK' and provider.model_version.startswith('mock:')):
            raise ValueError('This adapter supports MOCK or model-backed SHADOW only')
        self.provider, self.log, self.mode = provider, logger, mode
        self.risk_policy = risk_policy or CashSpreadRiskPolicy()
        self.max_evidence_age = max_evidence_age_seconds

    def now(self):
        return instant(self.log.store.clock())

    def freeze(self, candidate, history, external):
        now = self.now()
        if self.mode != 'MOCK' and candidate['data_kind'] == 'synthetic':
            raise ValueError('Synthetic candidate in SHADOW')
        if external is None:
            external = EvidenceSnapshot(asof=now, knowledge_cutoff=candidate['model']['fitted_at'], evidence=[], events=[],
                coverage='COMPLETE' if self.mode == 'MOCK' else 'INCOMPLETE',
                missing_sources=[] if self.mode == 'MOCK' else ['external_evidence_not_configured'])
        external = EvidenceSnapshot.model_validate(external)
        if external.asof > now or external.knowledge_cutoff > instant(candidate['created_at']):
            raise ValueError('Future evidence/cutoff')
        if self.mode != 'MOCK' and any(e.synthetic for e in external.evidence):
            raise ValueError('Synthetic external evidence in SHADOW')
        missing = list(external.missing_sources)
        if (now-external.asof).total_seconds() > self.max_evidence_age:
            missing.append('external_evidence_snapshot_stale')
        market = market_context(candidate, history)
        body = json.dumps(market, ensure_ascii=False, sort_keys=True, allow_nan=False)
        e = EvidenceBuilder(self.log).ingest(event_id='native-market:'+candidate['model']['model_id'],
            source='OPPORTUNITY_ENGINE', document_type='MARKET', published_at=market['observed_at'],
            source_reference=market['source_reference'], text=body, relevant_facts=[], verified=True,
            verification_reference=market['source_reference'], synthetic=candidate['data_kind'] == 'synthetic')
        snapshot = EvidenceSnapshot(asof=self.now(), knowledge_cutoff=external.knowledge_cutoff,
            evidence=[x for x in external.evidence if x.evidence_id != e.evidence_id]+[e], events=external.events,
            coverage='INCOMPLETE' if missing else external.coverage, missing_sources=missing)
        return snapshot, market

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
                pending_reason(s), s.knowledge_cutoff.isoformat(), self.provider.model_version, stage_a.PROMPT_VERSION,
                digest([stage_a.SYSTEM, stage_b.SYSTEM]), wire(self.risk_policy), self.mode])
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
                d = TradeDecision(**envelope, action='PENDING', thesis_status='UNREVIEWED',
                    reason_code=pending_reason(s), supporting_evidence_ids=[], contradicting_evidence_ids=[],
                    material_event_status='UNAVAILABLE', market_conflict='NOT_ESTABLISHED',
                    explanation='Required external evidence collection is incomplete.',
                    requires_quant_recheck=True, contradiction=None)
            else:
                payload = {'evidence_asof': s.asof.isoformat(), 'knowledge_cutoff': s.knowledge_cutoff.isoformat(),
                    'evidence': [wire(e) for e in s.evidence], 'events': [wire(e) for e in s.events], 'market': market}
                raw = self.provider.complete('earnings_analysis', stage_a.SYSTEM, payload, ThesisAnalysis,
                    timeout=(ctx.valid_until-self.now()).total_seconds())
                analysis = stage_a.validate_analysis(raw, s)
                if analysis.convergence is None:
                    raise ValueError('Intraday convergence assessment is required')
                if self.now() >= ctx.valid_until:
                    raise TimeoutError()
                raw = self.provider.complete('trade_validator', stage_b.SYSTEM, {'candidate': c,
                    'stage_a': wire(analysis), 'evidence': wire(s), 'envelope': envelope}, TradeDecision,
                    timeout=(ctx.valid_until-self.now()).total_seconds())
                if self.now() >= ctx.valid_until:
                    raise TimeoutError()
                d = stage_b.validate_decision(raw, ctx, s, self.now(), expected_decision_id=did)
            if self.now() >= ctx.valid_until:
                raise TimeoutError()
            result.update(status='EVALUATED', decision=wire(d), analysis=wire(analysis) if analysis else None,
                suitability=suitability(d, analysis), evidence_snapshot=wire(s), reviewed_at=self.now().isoformat())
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


class AsyncOpportunityBridge:
    """submit/poll on the feed thread; only immutable snapshots reach the worker."""
    def __init__(self, engine, reviewer, emit, *, evidence_loader=lambda: None):
        self.engine, self.reviewer, self.emit = engine, reviewer, emit
        self.evidence_loader = evidence_loader
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='spread-thesis')
        self.jobs, self.seen = {}, set()
        self.next_evidence_check = None

    def submit(self, candidate):
        if self.engine.pending_candidate != candidate:
            raise ValueError('Candidate is not the active native quant proposal')
        try:
            external = self.evidence_loader()
            external = EvidenceSnapshot.model_validate(external) if external is not None else None
        except (OSError, ValueError, TypeError):
            # A required document transport/parser failure is a recorded PENDING,
            # not an absence of company news and not an exception that kills feeds.
            external = EvidenceSnapshot(asof=self.reviewer.now(), knowledge_cutoff=candidate['model']['fitted_at'],
                evidence=[], events=[], coverage='INCOMPLETE', missing_sources=['external_snapshot_read_or_parse_failed'])
        source_key = digest([external.knowledge_cutoff.isoformat(), [wire(e) for e in external.evidence],
            [wire(e) for e in external.events], external.coverage, external.missing_sources,
            (self.reviewer.now()-external.asof).total_seconds() > self.reviewer.max_evidence_age]) if external else 'missing'
        key = (candidate['candidate_id'], source_key)
        if key in self.seen or self.jobs:
            return False
        self.seen.add(key)
        self.jobs[key] = self.pool.submit(self.reviewer.review, deepcopy(candidate), self.engine.config,
                                         tuple(self.engine.history), external)
        return True

    def poll(self, now):
        # Callback reception time can precede a concurrently completed response.
        # Acceptance uses the actual current clock, never that older timestamp.
        now = max(now, self.reviewer.now())
        for key, future in list(self.jobs.items()):
            if not future.done():
                continue
            del self.jobs[key]
            try:
                result = future.result()
                self.apply(result, now)
            except Exception as exc:
                self.emit({'status': 'llm_review_error', 'error_type': type(exc).__name__, 'orders_sent': 0})
        # Poll evidence state at most once per second. Content identity prevents
        # model calls on price ticks; a missing document becoming available can
        # revise the same still-valid candidate without waiting for another signal.
        if self.engine.pending_candidate and not self.jobs and (
                self.next_evidence_check is None or now >= self.next_evidence_check):
            self.next_evidence_check = now+timedelta(seconds=1)
            self.submit(self.engine.pending_candidate)

    def apply(self, result, now):
        self.emit({'status': 'llm_shadow_review', 'review': deepcopy(result), 'orders_sent': 0})
        c = self.engine.pending_candidate
        if result['status'] != 'EVALUATED' or not c or digest(c) != result['candidate_fingerprint']:
            self.emit({'status': 'llm_not_applied', 'reason': 'invalid_expired_or_replaced_candidate', 'orders_sent': 0})
            return
        s = EvidenceSnapshot.model_validate(result['evidence_snapshot'])
        d = stage_b.validate_decision(result['decision'], review_context(c), s, now)
        action = {'FOLLOW_QUANT': 'ENTER', 'PENDING': 'WAIT', 'VETO': 'REJECT'}[d.action]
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
        ids = set(d.supporting_evidence_ids+d.contradicting_evidence_ids)
        # An observed market snapshot is valid reviewed evidence even when there is
        # no company news. Never fabricate a document to satisfy native ENTER input.
        if action == 'ENTER':
            ids.update(e.evidence_id for e in s.evidence if e.document_type == 'MARKET')
        evidence = [{'source': e.source_reference, 'published_at': e.published_at.isoformat(),
                     'collected_at': e.first_seen_at.isoformat()} for e in s.evidence if e.evidence_id in ids]
        payload = {'candidate_id': c['candidate_id'], 'decision': action, 'reason': d.explanation, 'evidence': evidence}
        native = self.engine.accept_decision(payload, now)
        self.reviewer.log.write('opportunity_native_recheck', {'decision_id': d.decision_id, 'native': native})
        self.emit(native)

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)
