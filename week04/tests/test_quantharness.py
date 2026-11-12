"""Offline regression for the QuantHarness single-call provider and pair generalization.

No test here contacts NH or Claude. The fixture transport is explicit and is
never a fallback for a failed model call.
"""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from week04.overseas.quantharness import (FixtureTransport, QuantHarnessDecisionProvider, QuantHarnessReview,
                                          price_features, rsi, macd, slope)
from week04.overseas.strategy_rehearsal import candidate_fixture
from week04.overseas.strategy_execution import StrategyRisk, pair_roots, verify_review, NO_OOS
from week04.overseas.qualification import config_for
from week04.overseas.catalog import fee_per_side_usd, select_month, MICRO_ROOTS, SPECS
from week04.overseas.market import SOURCE
from week03.archive.src.common import digest
from opportunity.decision_contract import build_decision_request, validate_decision_response
from opportunity.decision_runtime import DecisionCoordinator
from opportunity.decision_providers import DecisionProviderError


def provider_fixture(tmp_path, transport=None, **kw):
    engine, c, now = candidate_fixture()
    p = QuantHarnessDecisionProvider(engine.config, audit_dir=tmp_path/'audit',
                                     clock=lambda: now+timedelta(seconds=1),
                                     transport=transport or FixtureTransport(), **kw)
    request = build_decision_request(c, engine.history, now+timedelta(seconds=1))
    return engine, c, now, p, request


def test_indicator_arithmetic_is_deterministic():
    up = [float(i) for i in range(40)]
    assert rsi(up) == 100.0 and rsi([1.0]*5) is None
    flat = rsi([1.0]*40)
    assert flat == 50.0
    m = macd(up)
    assert m and m['macd'] > 0 and set(m) == {'macd', 'signal', 'histogram', 'histogram_change'}
    s = slope(up[:20])
    assert s['slope_per_bar'] == pytest.approx(1.0) and s['r_squared'] == pytest.approx(1.0)
    assert slope([1.0, 2.0]) is None


def test_price_features_match_native_signal_and_hash():
    engine, c, now = candidate_fixture()
    f = price_features(engine.history, c, engine.config)
    assert f['z_now'] == pytest.approx(c['signal']['z_score'])
    assert f['direction'] == c['direction'] and f['bars_used'] == len(engine.history)
    assert f['indicator']['rsi_14_of_spread'] is not None and f['indicator']['macd_in_std_units'] is not None
    assert f['z_signed_toward_excursion'] >= engine.config.entry_z
    again = price_features(engine.history, c, engine.config)
    assert again['feature_hash'] == f['feature_hash']
    with pytest.raises(ValueError, match='history_too_short'):
        price_features(engine.history[:10], c, engine.config)


@pytest.mark.parametrize('verdict,risk,expected,policy', [
    ('ALLOW', 'LOW', 'ENTER', 'allow'),
    ('ALLOW', 'HIGH', 'WAIT', 'allow_but_high_risk'),
    ('DEFER', 'LOW', 'WAIT', 'defer'),
    ('VETO', 'LOW', 'REJECT', 'veto'),
])
def test_verdict_mapping_is_deterministic(tmp_path, verdict, risk, expected, policy):
    engine, c, now, p, request = provider_fixture(tmp_path, FixtureTransport(verdict, risk))
    response = p.review(request)
    decision = validate_decision_response(response, request, now+timedelta(seconds=2), p.model_version)
    assert decision['decision'] == expected and policy in decision['reason']
    assert p.llm_calls == 1 and p.synthetic is True
    assert (c['candidate_id'] in p.approval_contexts) == (expected == 'ENTER')
    assert decision['evidence'][0]['source'].startswith('quantharness://price-features/')
    p.close()


def test_low_confidence_follow_quant_waits(tmp_path):
    engine, c, now, p, request = provider_fixture(tmp_path, FixtureTransport('ALLOW', 'LOW', .3), min_confidence=.6)
    assert p.review(request)['decision'] == 'WAIT'


def test_model_call_receives_only_computed_numbers(tmp_path):
    t = FixtureTransport()
    engine, c, now, p, request = provider_fixture(tmp_path, t)
    p.review(request)
    stage, payload = t.calls[0]
    assert stage == 'quantharness_review'
    assert set(payload) == {'as_of', 'strategy', 'convergence', 'costs_usd', 'position_and_risk', 'events', 'candidate', 'features', 'prompt_version'}
    assert 'snapshot' not in payload['candidate'] and 'frozen_spread' not in payload['candidate']
    assert payload['candidate']['legs'][0]['quantity'] == c['legs'][0]['quantity']


def test_identity_mismatch_and_transport_failures_are_classified(tmp_path):
    class Wrong(FixtureTransport):
        def complete(self, stage, system, payload, output_model, *, timeout=None):
            out = super().complete(stage, system, payload, output_model, timeout=timeout)
            return {**out, 'candidate_id': 'other'}
    engine, c, now, p, request = provider_fixture(tmp_path, Wrong())
    with pytest.raises(DecisionProviderError) as e:
        p.review(request)
    assert e.value.failure_reason == 'llm_review_validation_failed'

    class Down(FixtureTransport):
        def complete(self, *a, **k):
            raise RuntimeError('socket')
    engine, c, now, p2, request = provider_fixture(tmp_path/'b', Down())
    with pytest.raises(DecisionProviderError) as e:
        p2.review(request)
    assert e.value.failure_reason == 'llm_review_unavailable'


def test_expired_candidate_is_not_reviewed(tmp_path):
    engine, c, now = candidate_fixture()
    p = QuantHarnessDecisionProvider(engine.config, audit_dir=tmp_path/'audit', transport=FixtureTransport(),
                                     clock=lambda: now+timedelta(seconds=60))
    request = build_decision_request(c, engine.history, now+timedelta(seconds=1))
    with pytest.raises(DecisionProviderError, match='expired'):
        p.review(request)


def test_recheck_risk_reruns_native_evaluation(tmp_path):
    engine, c, now, p, request = provider_fixture(tmp_path)
    p.review(request)
    assert p.recheck_risk(c, engine.latest, now+timedelta(seconds=2)) is True
    changed = deepcopy(c); changed['legs'] = []
    assert p.recheck_risk(changed, engine.latest, now+timedelta(seconds=2)) is False
    assert p.recheck_risk(c, None, now) is False


def test_coordinator_forwards_quantharness_approval(tmp_path):
    engine, c, now, p, request = provider_fixture(tmp_path)
    forwarded = []
    execution = SimpleNamespace(simulation=True, submit_reviewed=lambda cand, now: forwarded.append(cand) or True)
    co = DecisionCoordinator(engine.config, engine, execution, p, clock=lambda: now+timedelta(seconds=1))
    assert co.capture({'status': 'candidate', 'candidate': c})
    import time
    events = []
    for _ in range(200):
        events += co.poll()
        if forwarded:
            break
        time.sleep(.02)
    assert co.close(5)
    assert forwarded and forwarded[0]['llm_decision']['decision'] == 'ENTER'
    assert any(e.get('status') == 'reviewed_candidate' for e in events)
    assert forwarded[0]['llm_decision']['evidence'][0]['source'].startswith('quantharness://')


def test_actual_model_version_satisfies_execution_binding(tmp_path):
    engine, c, now = candidate_fixture()
    actual = FixtureTransport(); actual.synthetic = False; actual.model_version = 'anthropic:claude-sonnet-5-5'
    p = QuantHarnessDecisionProvider(engine.config, audit_dir=tmp_path/'audit', transport=actual,
                                     clock=lambda: now+timedelta(seconds=1))
    request = build_decision_request(c, engine.history, now+timedelta(seconds=1))
    response = p.review(request)
    live = deepcopy(c); live['data_kind'] = 'live_market'; live['source'] = SOURCE
    live['llm_decision'] = {'decision_id': response['decision_id']}
    p.approval_contexts[c['candidate_id']]['original'] = deepcopy(live)
    assert verify_review(live, p, now+timedelta(seconds=2))
    assert p.model_version == 'anthropic:claude-sonnet-5-5:quantharness-v2'


def test_review_schema_is_strict_json_schema_compatible():
    from week04.llm_decision.decision_schema import strict_json_schema
    from week04.llm_decision.anthropic_provider import prepare_schema
    schema = prepare_schema(strict_json_schema(QuantHarnessReview))
    assert schema['additionalProperties'] is False and {'decision','market_regime','evidence_timestamp','review_valid_until'} <= set(schema['required'])


# ----------------------------------------------------------------- generalization
def discovery_fixture(engine, roots=('M2K', 'MYM'), at='2026-11-10T09:00:00+00:00'):
    d = {'at': at if isinstance(at, str) else at.isoformat(), 'usdkrw': 1355.7, 'contracts': {}}
    for root, i in zip(roots, (engine.config.stock, engine.config.index)):
        d['contracts'][root] = {'status': 'READ_VERIFIED',
            'master': {'code': i.symbol, 'comd': root, 'tick': i.tick_size, 'multiplier': i.multiplier, 'enam': i.name},
            'hours': {'occurs1_trd_tm_inf': '08:00 ~ 07:00'},
            'expiry': [{'occurs1_sym': i.symbol, 'occurs1_exp_dt': '20261218', 'occurs1_fst_ntf_dt': '20261218'}]}
    return d


def test_pair_roots_resolves_from_selected_symbols():
    engine, c, now = candidate_fixture()
    d = discovery_fixture(engine)
    assert pair_roots(d, engine.config) == ['M2K', 'MYM']
    d['contracts']['MYM']['master']['code'] = 'MYMH27'
    with pytest.raises(ValueError, match='PAIR_NOT_IN_DISCOVERY'):
        pair_roots(d, engine.config)


def test_config_for_accepts_pair_and_window_overrides():
    engine, c, now = candidate_fixture()
    d = discovery_fixture(engine)
    base = config_for(d, {'M2K': 2, 'MYM': 2})
    comp = config_for(d, {'M2K': 2, 'MYM': 2}, ('M2K', 'MYM'), entry_start='15:00', entry_cutoff='17:25',
                      flatten_time='17:55', max_holding_seconds=1800)
    assert base.entry_start == '08:15' and comp.entry_start == '15:00' and comp.max_holding_seconds == 1800
    assert digest(base.to_dict()) != digest(comp.to_dict())
    assert comp.stock.symbol == engine.config.stock.symbol
    with pytest.raises(ValueError, match='PAIR_ROOTS_REQUIRED'):
        config_for(d, {}, ('M2K',))
    d['contracts']['MYM']['status'] = 'UNVERIFIED'
    with pytest.raises(ValueError, match='PRODUCT_UNVERIFIED_MYM'):
        config_for(d, {'M2K': 2, 'MYM': 2})


def test_competition_plan_records_disabled_gates(tmp_path):
    engine, c, now = candidate_fixture(); c = deepcopy(c)
    c['data_kind'] = 'live_market'; c['source'] = SOURCE; c['llm_decision'] = {'decision_id': 'fx'}
    p = SimpleNamespace(synthetic=False, model_version='anthropic:claude-sonnet-5-5:quantharness-v2',
                        approval_contexts={c['candidate_id']: {'original': deepcopy(c), 'response': {'decision': 'ENTER', 'decision_id': 'fx'}}})
    d = discovery_fixture(engine, at=now-timedelta(hours=1))
    costs = {'verified_at': now.isoformat(), 'micro_fee_per_side_usd': 2, 'standard_fee_per_side_usd': 8,
             'margins': {r: {'apl_dt': '20261110', 'ctr_mrgn_amt': '1000'} for r in ('M2K', 'MYM')}}
    client = SimpleNamespace(clock=lambda: now, authentication={'demo_scope_confirmed': True})
    risk = StrategyRisk(client, d, costs, tmp_path/'KILL', engine.config, c, p, None, None)
    risk.books = lambda: {l.symbol: {'bid': Decimal(str(l.bid)), 'ask': Decimal(str(l.ask)), 'bid_qty': 50, 'ask_qty': 50, 'at': now}
                          for l in (engine.latest.stock, engine.latest.index)}
    risk.gate = lambda *a: ({'round_trip_cost': 12}, 50)
    with patch('week04.overseas.strategy_execution.account_snapshot',
               return_value={'positions': [], 'pending': [], 'deposit': {'ref_exrt': '1355.7', 'ord_psb_amt': '1000000'}}):
        plan = risk.prepare('test')
    assert plan['oos_report_hash'] == NO_OOS
    assert plan['gates_disabled'] == ['intraday_oos_qualification', 'macro_event_evidence']


def test_strategy_gate_still_requires_review_without_oos(tmp_path):
    engine, c, now = candidate_fixture(); c = deepcopy(c)
    p = SimpleNamespace(synthetic=False, model_version='anthropic:claude-sonnet-5-5:quantharness-v2', approval_contexts={})
    d = discovery_fixture(engine)
    client = SimpleNamespace(clock=lambda: now, authentication={'demo_scope_confirmed': True})
    risk = StrategyRisk(client, d, {}, tmp_path/'KILL', engine.config, c, p, None, None)
    with pytest.raises(ValueError, match='REAL_NATIVE_CANDIDATE_REQUIRED'):
        risk.gate(engine.latest, now)


def test_fee_lookup_by_product_class():
    costs = {'micro_fee_per_side_usd': 2, 'standard_fee_per_side_usd': 8}
    assert fee_per_side_usd('MCL', costs) == 2 and fee_per_side_usd('NG', costs) == 8
    assert {'NG', 'SI', 'QG', 'QM'}.isdisjoint(MICRO_ROOTS) and 'MCL' in MICRO_ROOTS
    assert SPECS['NG'][:3] == (10000, .001, 10) and SPECS['SI'][:3] == (5000, .005, 25)


def test_select_month_skips_contracts_inside_expiry_window():
    from datetime import date
    rows = {'202612': {'code': 'MCLZ26'}, '202701': {'code': 'MCLF27'}}
    expiry = {'MCLZ26': [{'occurs1_sym': 'MCLZ26', 'occurs1_exp_dt': '20261119', 'occurs1_fst_ntf_dt': '20261119'}],
              'MCLF27': [{'occurs1_sym': 'MCLF27', 'occurs1_exp_dt': '20261218', 'occurs1_fst_ntf_dt': '20261218'}]}
    client = SimpleNamespace(rows=lambda name, p: expiry[p['sym']])
    c, rows_, roll = select_month(client, 'MCL', rows, date(2026, 11, 12), 8)
    assert c['code'] == 'MCLF27' and roll['selected_month'] == '202701'
    assert roll['rejected_months'][0]['reason'] == 'EXPIRY_OR_DELIVERY_WINDOW'
    with pytest.raises(ValueError, match='no_month_beyond_expiry_window'):
        select_month(client, 'MCL', rows, date(2026, 12, 15), 8)


def test_candidate_ttl_is_configured_not_hardcoded():
    engine, c, now = candidate_fixture(); c = deepcopy(c)
    c['data_kind'] = 'live_market'; c['source'] = SOURCE; c['llm_decision'] = {'decision_id': 'fx'}
    c['expires_at'] = (now+timedelta(seconds=90)).isoformat()
    p = SimpleNamespace(synthetic=False, model_version='anthropic:claude-sonnet-5-5:quantharness-v2',
                        approval_contexts={c['candidate_id']: {'original': deepcopy(c), 'response': {'decision': 'ENTER', 'decision_id': 'fx'}}})
    with pytest.raises(ValueError, match='TTL_CHANGED'):
        verify_review(c, p, now+timedelta(seconds=1))
    assert verify_review(c, p, now+timedelta(seconds=1), 90)
    with pytest.raises(ValueError, match='TTL_LIMIT_INVALID'):
        verify_review(c, p, now+timedelta(seconds=1), 301)
    d = discovery_fixture(engine)
    cfg = config_for(d, {'M2K': 2, 'MYM': 2}, candidate_ttl_seconds=90)
    assert cfg.candidate_ttl_seconds == 90 and digest(cfg.to_dict()) != digest(config_for(d, {'M2K': 2, 'MYM': 2}).to_dict())
