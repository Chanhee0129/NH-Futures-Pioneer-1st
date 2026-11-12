"""Native Opportunity Engine integration; prices/news below are SYNTHETIC only."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from threading import Event
import importlib.util
import json
from pathlib import Path

import pytest

from week04.trading.llm_decision.decision_logger import DecisionLogger, instant
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot
from week04.trading.llm_decision.evidence_builder import EvidenceBuilder
from week04.trading.llm_decision.mock_candidate import MockProvider
from week04.trading.llm_decision.opportunity_adapter import (
    import_opportunity, OpportunityReviewer, AsyncOpportunityBridge, CashSpreadRiskPolicy,
    cash_spread_guard, market_context, rank_suitability)

import_opportunity()
from opportunity.engine import OpportunityEngine
from opportunity.synthetic import demo_config, demo_snapshots


@pytest.fixture
def native(tmp_path):
    engine = OpportunityEngine(demo_config())
    for row in demo_snapshots():
        event = engine.update(row)
        if event['status'] == 'candidate':
            break
    candidate = event['candidate']
    clock = [row.observed_at]
    log = DecisionLogger(tmp_path, clock=lambda: clock[0].isoformat())
    yield engine, candidate, clock, log
    log.close()


def policy(**updates):
    return CashSpreadRiskPolicy(max_position_loss_krw=updates.get('max_position_loss_krw', 1_000_000),
                               min_reward_risk=updates.get('min_reward_risk', 0.1))


def reviewer(native, provider=None, **kwargs):
    return OpportunityReviewer(provider or MockProvider(), native[3], mode='MOCK',
        risk_policy=kwargs.pop('risk_policy', policy()),
        skip_unneeded_trade_call=kwargs.pop('skip_unneeded_trade_call', False), **kwargs)


def review(native, provider=None, external=None, **kwargs):
    engine, c, _, _ = native
    return reviewer(native, provider, **kwargs).review(c, engine.config, tuple(engine.history), external)


def external(native, *, text=None):
    engine, c, clock, log = native
    builder = EvidenceBuilder(log)
    evidence = []
    if text:
        evidence.append(builder.ingest(event_id='fixture-earnings', source='SYNTHETIC earnings',
            document_type='EARNINGS', published_at=clock[0], source_reference='fixture://earnings',
            text=text, relevant_facts=[text], verified=True, verification_reference='fixture://checked', synthetic=True))
    return EvidenceSnapshot(asof=clock[0], knowledge_cutoff=clock[0]-timedelta(minutes=30),
        evidence=evidence, events=[], coverage='COMPLETE', missing_sources=[])


def test_native_candidate_unchanged_and_exact_cash_costs(native):
    engine, c, clock, _ = native
    before = deepcopy(c)
    result = review(native)
    assert result['status'] == 'EVALUATED'
    assert result['decision']['action'] == 'FOLLOW_QUANT'
    assert result['suitability'] == 'QUANT_ELIGIBLE_UNCONTRADICTED'
    guard = result['guard']
    assert guard['allowed'] and guard['expected_utility_status'] == 'NOT_ESTIMATED'
    assert guard['round_trip_cost_krw'] == pytest.approx(c['trade_estimate']['round_trip_cost'])
    assert guard['target_net_pnl_krw'] == pytest.approx(c['trade_estimate']['net_profit_if_target_reached'])
    sign = 1 if c['direction'] == 'SHORT_SPREAD' else -1
    assert guard['stop_loss_krw'] == pytest.approx(sign*(c['frozen_spread']['stop_cash_spread']-
        c['trade_estimate']['cash_spread'])+guard['round_trip_cost_krw'])
    assert c == before == engine.pending_candidate
    events = []
    bridge = AsyncOpportunityBridge(engine, reviewer(native), events.append)
    try:
        bridge.apply(result, clock[0])
    finally:
        bridge.close()
    accepted = next(e['candidate'] for e in events if e['status'] == 'reviewed_candidate')
    assert accepted['legs'] == before['legs'] and accepted['frozen_spread'] == before['frozen_spread']
    assert accepted['execution_allowed'] is False and accepted['requires_independent_risk_check']
    assert accepted['llm_decision']['evidence'][0]['source'].startswith('quant://')


def test_stage_a_direction_blind_and_exact_history(native):
    engine, c, _, _ = native
    p = MockProvider()
    assert review(native, p)['status'] == 'EVALUATED'
    payload = p.calls[0][1]
    text = json.dumps(payload)
    for forbidden in ('candidate_id', 'direction', 'quantity', 'target_cash_spread', 'stop_cash_spread', 'SELL', 'BUY'):
        assert forbidden not in text
    market = payload['market']
    past = next(x for x in market['recent_completed_bars'] if instant(x['bar_end']) ==
        instant(c['snapshot']['naver']['bar_end'])-timedelta(minutes=5))
    assert market['residual_change_5m'] == pytest.approx(market['residual']-past['residual'])
    assert market['residual_change_15m'] is not None
    assert market['reversion_probability'] is None and market['expected_time_to_reversion_seconds'] is None
    assert market_context(c, [])['residual_change_5m'] is None


def test_future_history_is_rejected(native):
    engine, c, clock, _ = native
    future = replace(engine.latest, observed_at=clock[0]+timedelta(minutes=1))
    with pytest.raises(ValueError, match='Future quant history'):
        market_context(c, [future])


def test_unknown_prices_do_not_imply_pending(native):
    result = review(native, MockProvider(action='PENDING'))
    assert result['decision']['action'] == 'FOLLOW_QUANT'


@pytest.mark.parametrize('field,value,ids', [
    ('dislocation', 'TEMPORARY_SUPPORTED', 'temporary_evidence_ids'),
    ('baseline_validity', 'SUPPORTED', 'baseline_evidence_ids'),
    ('intraday_reversion', 'SUPPORTED', 'horizon_evidence_ids')])
def test_convergence_claim_requires_real_evidence(native, field, value, ids):
    def unsupported(r, payload):
        r['convergence'][field] = value
        r['convergence'][ids] = ['invented-id']
        return r
    assert review(native, MockProvider(stage_a_hook=unsupported))['status'] == 'ERROR'


@pytest.mark.parametrize('field,value,ids', [
    ('dislocation', 'STRUCTURAL_SUPPORTED', 'structural_evidence_ids'),
    ('baseline_validity', 'CONTRADICTED', 'baseline_evidence_ids')])
def test_market_alone_cannot_establish_structural_failure(native, field, value, ids):
    def chart_only(r, payload):
        r['convergence'][field] = value
        r['convergence'][ids] = [payload['evidence'][0]['evidence_id']]
        return r
    assert review(native, MockProvider(stage_a_hook=chart_only))['status'] == 'ERROR'


def test_evidence_based_suitability_rank_and_expiry(native):
    ext = external(native, text='SYNTHETIC: a temporary auction imbalance cleared within 10 minutes in observed episodes.')
    def supported(r, payload):
        eid = ext.evidence[0].evidence_id
        r['convergence'].update(dislocation='TEMPORARY_SUPPORTED', baseline_validity='SUPPORTED',
            intraday_reversion='SUPPORTED', temporary_evidence_ids=[eid], baseline_evidence_ids=[eid],
            horizon_evidence_ids=[eid])
        return r
    basic = review(native)
    supported_result = review(native, MockProvider(stage_a_hook=supported), ext)
    assert supported_result['suitability'] == 'SUPPORTED_INTRADAY_REVERSION'
    basic = {**basic, 'candidate_id': 'second-quant-candidate'}
    blocked = {**basic, 'candidate_id': 'risk-failed', 'guard': {'allowed': False}}
    vetoed = {**basic, 'candidate_id': 'vetoed', 'suitability': 'UNSUITABLE_VERIFIED_CONTRADICTION'}
    assert rank_suitability([basic, supported_result, blocked, vetoed], native[2][0]) == [native[1]['candidate_id'], 'second-quant-candidate']
    assert rank_suitability([basic, supported_result], instant(native[1]['expires_at'])) == []
    mislabeled = deepcopy(supported_result)
    mislabeled['decision']['action'] = 'VETO'
    assert rank_suitability([mislabeled], native[2][0]) == []
    assert rank_suitability([supported_result], native[2][0]-timedelta(seconds=1)) == []
    assert supported_result['revision_of'] == basic['decision']['decision_id']


def test_verified_new_earnings_directional_veto(native):
    ext = external(native, text='SYNTHETIC: recurring profit guidance increased materially.')
    e = ext.evidence[0]
    clock = native[2][0]
    conflict = {'reason_code': 'MATERIAL_GUIDANCE_CHANGE', 'citations': [{'evidence_id': e.evidence_id, 'quote': e.text}],
        'naver_relative_value_effect': 'UP' if native[1]['direction'] == 'SHORT_SPREAD' else 'DOWN',
        'material': True, 'direct_conflict': True, 'economic_mechanism': 'SYNTHETIC: new baseline conflicts with old convergence level.',
        'horizon_start': clock.isoformat(), 'horizon_end': (clock+timedelta(hours=1)).isoformat(),
        'horizon_rationale': 'Synthetic immediate repricing within the intraday horizon.',
        'priced_in_assessment': 'NOT_ESTABLISHED', 'market_evidence_ids': []}
    result = review(native, MockProvider(action='VETO', contradiction=conflict), ext, skip_unneeded_trade_call=True)
    assert result['decision']['action'] == 'VETO'
    events = []
    bridge = AsyncOpportunityBridge(native[0], reviewer(native), events.append)
    try:
        bridge.apply(result, clock)
    finally:
        bridge.close()
    assert any(e['status'] == 'rejected' for e in events)


def test_required_evidence_missing_waits_without_model(native):
    ext = external(native).model_copy(update={'coverage': 'INCOMPLETE', 'missing_sources': ['earnings_pdf']})
    p = MockProvider()
    result = review(native, p, ext)
    assert result['decision']['action'] == 'PENDING' and not p.calls
    events = []
    bridge = AsyncOpportunityBridge(native[0], reviewer(native), events.append)
    try:
        bridge.apply(result, native[2][0])
    finally:
        bridge.close()
    assert any(e['status'] == 'waiting' for e in events) and native[0].pending_candidate


def test_stale_or_future_evidence(native):
    ext = external(native)
    stale = ext.model_copy(update={'asof': ext.asof-timedelta(minutes=3)})
    assert review(native, external=stale)['decision']['action'] == 'PENDING'
    future = ext.model_copy(update={'asof': ext.asof+timedelta(seconds=1)})
    assert review(native, external=future)['status'] == 'ERROR'


def test_repeated_candidate_and_event_reuses_decision(native):
    p = MockProvider()
    first, second = review(native, p), review(native, p)
    assert second['cache_hit'] and len(p.calls) == 2
    assert first['decision']['decision_id'] == second['decision']['decision_id']


def test_candidate_mutation_with_same_id_rejected(native):
    review(native)
    native[1]['legs'][0]['quantity'] += 1
    with pytest.raises(ValueError):
        review(native)


def test_unknown_id_rejected(native):
    def invalid(r, payload):
        r['supporting_evidence_ids'] = ['unknown']
        return r
    assert review(native, MockProvider(hook=invalid))['status'] == 'ERROR'


def test_deadline_between_stages_no_stage_b(native):
    def slow(r, payload):
        native[2][0] = instant(native[1]['expires_at'])
        return r
    p = MockProvider(stage_a_hook=slow)
    result = review(native, p)
    assert result['status'] == 'EXPIRED' and len(p.calls) == 1 and result['decision'] is None


@pytest.mark.parametrize('change', ['stale', 'loss_limit', 'quant_signal', 'disconnect'])
def test_latest_quant_or_risk_overrides_follow(native, change):
    engine, c, clock, _ = native
    r = reviewer(native)
    result = r.review(c, engine.config, tuple(engine.history))
    assert result['decision']['action'] == 'FOLLOW_QUANT'
    if change == 'stale':
        clock[0] += timedelta(seconds=6)
    elif change == 'loss_limit':
        r.risk_policy = policy(max_position_loss_krw=1)
    elif change == 'quant_signal':
        # Valid tick prices, refreshed books, but away from the frozen entry band.
        row = engine.latest
        leg = replace(row.naver, bid=row.naver.bid-10000, ask=row.naver.ask-10000)
        engine.refresh_quotes(replace(row, naver=leg))
    else:
        engine.invalidate_feed(clock[0], 'fixture_disconnect')
    events = []
    bridge = AsyncOpportunityBridge(engine, r, events.append)
    try:
        bridge.apply(result, clock[0])
    finally:
        bridge.close()
    assert not any(e['status'] == 'reviewed_candidate' for e in events)


def test_feed_does_not_wait_for_model_and_expired_response_is_not_applied(native):
    engine, c, clock, _ = native
    entered, release = Event(), Event()
    def pause(r, payload):
        entered.set()
        assert release.wait(5)
        return r
    events = []
    bridge = AsyncOpportunityBridge(engine, reviewer(native, MockProvider(stage_a_hook=pause)), events.append)
    try:
        assert bridge.submit(c) and entered.wait(5)
        assert not bridge.submit(c)
        clock[0] += timedelta(seconds=1)
        row = engine.latest
        refreshed = replace(row, observed_at=clock[0],
            naver=replace(row.naver, quote_time=clock[0]), index=replace(row.index, quote_time=clock[0]))
        assert engine.refresh_quotes(refreshed)['status'] == 'quote_refreshed'
        clock[0] = instant(c['expires_at'])
        assert engine.advance_time(clock[0])['status'] == 'expired'
        release.set()
        next(iter(bridge.jobs.values())).result(timeout=5)
        bridge.poll(clock[0])
    finally:
        release.set()
        bridge.close()
    assert any(e['status'] == 'llm_not_applied' for e in events)
    assert not any(e['status'] == 'reviewed_candidate' for e in events)


def test_external_parse_failure_waits_for_new_candidate_after_recovery(native):
    available = [False]
    def loader():
        if not available[0]:
            raise ValueError('invalid snapshot JSON')
        return external(native)
    p, events = MockProvider(), []
    bridge = AsyncOpportunityBridge(native[0], reviewer(native, p), events.append, evidence_loader=loader)
    try:
        assert bridge.submit(native[1])
        pending = next(iter(bridge.jobs.values())).result(timeout=5)
        assert pending['decision']['action'] == 'PENDING' and not p.calls
        bridge.poll(native[2][0])
        assert not bridge.jobs  # same broken file does not trigger another call
        available[0] = True
        native[2][0] += timedelta(seconds=1)
        bridge.poll(native[2][0])
        assert not bridge.jobs and not p.calls  # evidence update/price poll is not a candidate event
        assert not bridge.submit(native[1])  # duplicate event cannot resubmit
        native[2][0] = instant(native[1]['expires_at'])
        native[0].advance_time(native[2][0])
        for row in demo_snapshots():
            if row.observed_at <= native[2][0]:
                continue
            native[2][0] = row.observed_at
            event = native[0].update(row)
            if event['status'] == 'candidate':
                assert bridge.submit(event['candidate'])
                break
        follow = next(iter(bridge.jobs.values())).result(timeout=5)
        assert follow['decision']['action'] == 'FOLLOW_QUANT'
        assert follow['candidate_id'] != pending['candidate_id']
        bridge.poll(native[2][0])
    finally:
        bridge.close()


def test_shadow_rejects_synthetic_or_unverified_risk(native):
    with pytest.raises(ValueError):
        OpportunityReviewer(MockProvider(), native[3], mode='SHADOW')
    with pytest.raises(ValueError):
        OpportunityReviewer(MockProvider(), native[3], mode='MOCK_TRADE')
    g = cash_spread_guard(native[1], native[0].config, native[0].latest, native[2][0], CashSpreadRiskPolicy(), 'SHADOW')
    assert not g.allowed
    assert {'SYNTHETIC_DATA', 'RISK_LIMITS_NOT_CONFIGURED', 'CONTRACT_SESSION_NOT_VERIFIED', 'COST_NOT_VERIFIED'} <= set(g.reasons)


def test_both_native_directions_end_to_end(tmp_path):
    from week04.trading.llm_decision.opportunity_demo import run
    folder, summary = run(output=tmp_path/'run')
    rows = [json.loads(line) for line in (folder/'candidates.jsonl').read_text(encoding='utf-8').splitlines()]
    assert {c['direction'] for c in rows} == {'LONG_SPREAD', 'SHORT_SPREAD'}
    assert summary['native_reviewed'] == 2 and summary['actions'] == ['FOLLOW_QUANT']*2
    assert summary['orders_sent'] == 0 and summary['execution_allowed'] is False


def test_live_parser_llm_is_opt_in(monkeypatch):
    path = Path(__file__).resolve().parents[1]/'trading'/'Opportunity Engine'/'run.py'
    spec = importlib.util.spec_from_file_location('native_run_integration', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    seen = []
    monkeypatch.setattr(module, 'execute_live', lambda args: (seen.append(args) or Path('.'), {'statuses': {}}))
    assert module.main(['live', '--config', 'unused.json']) == 0
    assert not seen[-1].llm_shadow and seen[-1].llm_evidence is None
    assert module.main(['live', '--config', 'unused.json', '--llm-shadow']) == 0
    assert seen[-1].llm_shadow


def preflight_module():
    path = Path(__file__).resolve().parents[1]/'trading'/'Opportunity Engine'/'preflight.py'
    spec = importlib.util.spec_from_file_location('native_preflight_integration', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_preflight_reports_missing_metadata_and_never_prints_keys(native):
    module = preflight_module()
    secret = 'fixture-private-key'
    result = module.check(native[0].config, {'NH_APP_KEY': secret, 'NH_APP_SECRET': secret}, native[2][0].date())
    assert not result['offline_configuration_ready'] and result['credential_values_present']
    assert secret not in json.dumps(result)
    assert result['minimum_prior_completed_bars'] == 61 and result['network_checked'] is False


def test_preflight_marks_expiry_and_real_environment(native):
    module = preflight_module()
    expiry = native[2][0].date().isoformat()
    cfg = replace(native[0].config, naver=replace(native[0].config.naver, expiry_date=expiry))
    result = module.check(cfg, {'NH_ENV': 'REAL'}, native[2][0].date())
    assert 'naver: expiry day or expired' in result['problems']
    assert 'DEMO environment required' in result['problems']


def test_atomic_snapshot_preserves_pit_and_failed_validation_preserves_previous(native, tmp_path):
    from week04.trading.llm_decision.sources import publish_snapshot
    path = tmp_path/'publish'/'evidence.json'
    initial = external(native)
    publish_snapshot(initial, path)
    assert EvidenceSnapshot.model_validate_json(path.read_text(encoding='utf-8')) == initial
    bad = initial.model_copy(update={'knowledge_cutoff': initial.asof+timedelta(days=1)})
    with pytest.raises(ValueError):
        publish_snapshot(bad, path)
    assert EvidenceSnapshot.model_validate_json(path.read_text(encoding='utf-8')) == initial
    updated = initial.model_copy(update={'coverage': 'INCOMPLETE', 'missing_sources': ['news']})
    publish_snapshot(updated, path)
    assert EvidenceSnapshot.model_validate_json(path.read_text(encoding='utf-8')) == updated
