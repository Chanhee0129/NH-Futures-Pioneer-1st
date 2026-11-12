"""Final v1 contract tests. Prices and earnings in these tests are synthetic only."""
import asyncio
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json
from threading import Event
from unittest.mock import Mock

import pytest
from week04.tests.test_opportunity_integration import native, external, policy
from week04.trading.llm_decision.decision_logger import instant
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot, MaterialEvent, wire
from llm_bridge.logging import AuditLogger
from llm_bridge.fixtures import FixtureProvider
from llm_bridge.reversion_validator import MarketGroundedValidator
from llm_bridge.market_context import MarketCardBuilder
from llm_bridge.decision_adapter import FinalDecisionAdapter
from llm_bridge.async_bridge import AsyncDecisionBridge
from llm_bridge.schemas import EvidencePacket, EventMemo
from llm_bridge.event_analyst import validate_memo
from opportunity.streaming import StreamOpportunity, MinuteBar
from opportunity.statistics import spread_value


@pytest.fixture
def setup(native, tmp_path):
    engine, c, clock, _ = native
    log = AuditLogger(tmp_path/'final', clock=lambda: clock[0].isoformat(), secrets=['private-test-secret'])
    provider = FixtureProvider()
    reviewer = MarketGroundedValidator(provider, log, mode='MOCK', risk_policy=policy())
    yield engine, c, clock, log, provider, reviewer
    log.close()


def review(s, ext=None):
    return s[5].review(s[1], s[0].config, tuple(s[0].history), ext)


def missing(s):
    c, now = s[1], s[2][0]
    event = MaterialEvent(event_id='synthetic-released-ir', expected_at=now, observed_at=now, required=True,
        status='RELEASED_MISSING', evidence_ids=[], source_reference='fixture://released-ir')
    return EvidenceSnapshot(asof=now, knowledge_cutoff=c['model']['fitted_at'], evidence=[], events=[event],
                            coverage='COMPLETE', missing_sources=[])


def test_no_event_follow_enter_original_candidate_and_native_evidence(setup):
    e, c, clock, log, p, r = setup
    before = deepcopy(c)
    result = review(setup)
    assert result['status'] == 'EVALUATED', result
    assert result['decision']['action'] == 'FOLLOW_QUANT'
    payload = FinalDecisionAdapter.to_native(result, c, clock[0])
    assert payload['candidate_id'] == c['candidate_id'] and payload['decision'] == 'ENTER'
    assert set(payload) == {'candidate_id', 'decision', 'reason', 'evidence'}
    assert set(payload['evidence'][0]) == {'source', 'published_at', 'collected_at'}
    accepted = FinalDecisionAdapter(e, r, lambda x: None).apply(result, clock[0])
    assert accepted['status'] == 'reviewed_candidate'
    assert accepted['candidate']['execution_allowed'] is False and c == before
    assert [x[0] for x in p.calls] == ['event_analyst', 'reversion_validator']


@pytest.mark.parametrize('conflict', ['NONE', 'WEAK', 'UNKNOWN', 'STRONG'])
def test_uncertain_profit_or_chart_only_cannot_veto(setup, conflict):
    setup[4].conflict = conflict
    result = review(setup)
    assert result['decision']['action'] == 'FOLLOW_QUANT'
    assert result['market_card']['recent_shape'] == 'WIDENING'


def test_verified_new_directional_evidence_veto_reject_and_disarms(setup, native):
    ext = external(native, text='SYNTHETIC ONLY: unexpectedly strong new earnings support persistent repricing.')
    setup[4].conflict = 'STRONG'
    result = review(setup, ext)
    assert result['decision']['action'] == 'VETO'
    e, c, clock, _, _, r = setup
    result = FinalDecisionAdapter(e, r, lambda x: None).apply(result, clock[0])
    assert result['status'] == 'rejected'
    assert e.pending_candidate is None and e.armed is False and e.cooldown_until > clock[0]


def test_required_missing_ir_wait_retains_pending_then_expires(setup):
    result = review(setup, missing(setup))
    assert result['decision']['action'] == 'PENDING' and not setup[4].calls
    e, c, clock, _, _, r = setup
    adapter = FinalDecisionAdapter(e, r, lambda x: None)
    assert adapter.apply(result, clock[0])['status'] == 'waiting'
    assert e.pending_candidate == c and not e.armed
    assert adapter.apply(result, clock[0])['reason'] == 'DUPLICATE_RESPONSE'
    assert e.advance_time(instant(c['expires_at']))['status'] == 'expired'
    assert e.pending_candidate is None and not e.armed


def test_scheduled_unpublished_event_is_not_released_missing(setup):
    ext = missing(setup)
    event = ext.events[0].model_copy(update={'status': 'SCHEDULED', 'expected_at': setup[2][0]+timedelta(days=3)})
    result = review(setup, ext.model_copy(update={'events': [event]}))
    assert result['decision']['action'] == 'FOLLOW_QUANT'


def test_evidence_monitor_failure_is_system_unavailable_not_pending(setup):
    ext = missing(setup).model_copy(update={'events': [], 'coverage': 'INCOMPLETE', 'missing_sources': ['rss_failed']})
    result = review(setup, ext)
    assert result['status'] == 'SYSTEM_UNAVAILABLE' and result['decision'] is None and not setup[4].calls


def test_direction_hidden_three_hypotheses_and_counterarguments(setup):
    result = review(setup)
    stage_a = json.dumps(setup[4].calls[0][1])
    for forbidden in ('candidate_id', 'direction', 'SELL', 'BUY', 'z_score', 'market_card', 'snapshot'):
        assert forbidden not in stage_a
    assert {h['hypothesis'] for h in result['event_memo']['hypotheses']} == {'H1', 'H2', 'H3'}
    assert result['event_memo']['counterarguments']


def test_both_sides_hypotheses_are_accepted_with_real_ids(setup, native):
    ext = external(native, text='SYNTHETIC ONLY: positive results but uncertain business outlook.')
    def both(stage, raw, payload):
        if stage == 'event_analyst':
            eid = payload['documents'][0]['evidence_id']
            for h in raw['hypotheses']:
                h.update(supporting_evidence_ids=[eid], opposing_evidence_ids=[eid])
        return raw
    setup[4].hook = both
    result = review(setup, ext)
    assert result['status'] == 'EVALUATED'
    assert all(h['supporting_evidence_ids'] and h['opposing_evidence_ids'] for h in result['event_memo']['hypotheses'])


def test_market_signal_and_execution_beta_and_frozen_5m_path(setup):
    e, c = setup[:2]
    card = MarketCardBuilder().build(c, e.history, e.config)
    assert card.signal.beta == c['model']['beta'] != card.execution.beta == c['sizing']['effective_beta']
    assert card.signal.z_score == pytest.approx(c['signal']['z_score'])
    assert card.execution.z_score == pytest.approx(c['trade_estimate']['z_score'])
    old = next(r for r in e.history if r.naver.bar_end == e.latest.naver.bar_end-timedelta(minutes=5))
    for path, prices in [(card.signal, (old.naver.close, old.index.close)),
                         (card.execution, ((old.naver.bid+old.naver.ask)/2, (old.index.bid+old.index.ask)/2))]:
        residual = spread_value(*prices, path.beta, path.reference_naver, path.reference_index)
        assert path.residual_change_5m == pytest.approx(path.residual-residual)
        assert path.z_5m_change == pytest.approx((path.residual-residual)/path.std)


def test_no_independent_episodes_no_invented_probability_or_half_life(setup):
    card = MarketCardBuilder().build(setup[1], [], setup[0].config)
    h = wire(card.historical_reversion)
    assert h['n_independent_episodes'] == 0 and h['quality'] == 'UNESTIMABLE'
    assert all(h[k] is None for k in ('target_first_rate', 'stop_first_rate', 'half_life_seconds'))
    assert card.signal.z_5m_change is None and card.recent_shape == 'UNKNOWN'


def test_future_source_and_future_history_rejected(setup, native):
    ext = external(native).model_copy(update={'asof': setup[2][0]+timedelta(seconds=1)})
    assert review(setup, ext)['status'] == 'SYSTEM_UNAVAILABLE'
    future = replace(setup[0].latest, observed_at=setup[2][0]+timedelta(seconds=1))
    with pytest.raises(ValueError, match='Future history'):
        MarketCardBuilder().build(setup[1], [future], setup[0].config)


@pytest.mark.parametrize('mutation', ['unknown_id', 'fake_quote', 'chart_cause', 'wrong_candidate', 'missing_field'])
def test_invalid_model_output_fail_closed(setup, mutation):
    def corrupt(stage, raw, payload):
        if stage == 'reversion_validator':
            if mutation == 'unknown_id':
                raw['market_observation_ids'] = ['nonexistent']
            if mutation == 'fake_quote':
                raw['citations'] = [{'source_id': raw['market_observation_ids'][0], 'excerpt_start': 0, 'excerpt_end': 4, 'quote': 'FAKE'}]
            if mutation == 'chart_cause':
                raw['causal_attribution'] = 'SUPPORTED_BY_EXTERNAL_EVIDENCE'
            if mutation == 'wrong_candidate':
                raw['candidate_id'] = 'not-the-quant-candidate'
            if mutation == 'missing_field':
                del raw['direct_conflict']
        return raw
    setup[4].hook = corrupt
    result = review(setup)
    assert result['status'] == 'SYSTEM_UNAVAILABLE' and result['decision'] is None


@pytest.mark.parametrize('age', [5, 5.001, 30])
def test_quote_age_and_candidate_ttl_block_at_response(setup, age):
    result = review(setup)
    e, _, clock, _, _, r = setup
    clock[0] += timedelta(seconds=age)
    e.accept_decision = Mock(wraps=e.accept_decision)
    status = FinalDecisionAdapter(e, r, lambda x: None).apply(result, clock[0])
    assert status['status'] == 'llm_not_applied'
    e.accept_decision.assert_not_called()


def test_skew_and_quant_risk_before_any_model_call(setup):
    e, c, clock, _, p, r = setup
    c['snapshot']['index']['quote_time'] = (clock[0]-timedelta(seconds=2.001)).isoformat()
    result = review(setup)
    assert result['status'] == 'REJECT_QUANT' and 'QUOTE_TIME_SKEW' in result['reason_codes'] and not p.calls


def test_loss_limit_failure_skips_llm(setup):
    setup[5].risk_policy = policy(max_position_loss_krw=1)
    result = review(setup)
    assert result['status'] == 'REJECT_QUANT' and not setup[4].calls


def test_model_exception_and_delayed_response_never_approve(setup):
    def failure(*args, **kwargs):
        raise OSError('private-test-secret')
    setup[4].complete = failure
    result = review(setup)
    assert result['status'] == 'SYSTEM_UNAVAILABLE' and result['decision'] is None
    assert 'private-test-secret' not in json.dumps(result)


def test_candidate_and_event_cache_preserve_original_memo(setup):
    result = review(setup)
    again = review(setup)
    assert again['cache_hit'] and again['decision'] == result['decision'] and len(setup[4].calls) == 2
    c = deepcopy(setup[1])
    c['candidate_id'] = 'another-synthetic-quant-candidate'
    second = setup[5].review(c, setup[0].config, setup[0].history)
    assert second['event_cache_hit'] and len(setup[4].calls) == 3
    assert setup[3].cached(second['event_memo_id'])['memo'] == result['event_memo']


def test_new_model_version_does_not_reuse_old_cache(setup):
    review(setup)
    setup[4].model_version = 'mock:changed'
    result = review(setup)
    assert not result['cache_hit'] and not result['event_cache_hit'] and len(setup[4].calls) == 4


def test_actual_stream_receives_while_async_queue_model_is_delayed(setup):
    e, c, clock, _, p, r = setup
    entered, release = Event(), Event()
    def delay(stage, raw, payload):
        if stage == 'event_analyst':
            entered.set()
            assert release.wait(5)
        return raw
    p.hook = delay
    events, decisions = [], []
    stream = StreamOpportunity(e.config, events.append, data_kind='synthetic', source=c['source'])
    stream.engine = e
    original = e.latest
    stream.latest_closed = tuple(MinuteBar(q.bar_end, q.close, volume=q.volume, complete=True) for q in (original.naver, original.index))
    bridge = AsyncDecisionBridge(e, r, decisions.append)
    e.accept_decision = Mock(wraps=e.accept_decision)
    async def receive():
        assert bridge.submit(c) and not bridge.submit(c)
        assert await asyncio.to_thread(entered.wait, 3)
        try:
            for _ in range(3):
                clock[0] += timedelta(seconds=1)
                for q in (original.naver, original.index):
                    stream.feed({'header': {'action_code': 'KB', 'action_sym': q.symbol}, 'body': {
                        'sym': q.symbol, 'exch_tm': clock[0].strftime('%H%M%S'), 'seq_no': '',
                        'bid_pric_1': str(q.bid), 'ask_pric_1': str(q.ask), 'bid_qty_1': '50', 'ask_qty_1': '50'}}, clock[0])
                bridge.poll(clock[0])
            assert sum(x['type'] == 'ws_message' for x in events) == 6
            assert e.latest.naver.quote_time == clock[0] and not e.accept_decision.called
        finally:
            release.set()
        await asyncio.wait_for(bridge.queue.join(), 5)
        bridge.poll(clock[0])
    asyncio.run(bridge.run(receive()))
    assert any(x['status'] == 'reviewed_candidate' for x in decisions)
    assert e.accept_decision.call_args.args[1] == clock[0]
    with pytest.raises(RuntimeError):
        bridge.poll(clock[0])


def test_log_privacy_named_ledgers_and_call_usage(setup):
    review(setup)
    log = setup[3]
    log.write('llm_decisions', {'api_key': 'private-test-secret', 'account_no': '123456789',
        'prose': 'private-test-secret Person mail@example.com 010-1234-5678 901231-1234567'})
    for path in log.store.root.rglob('*.jsonl'):
        text = path.read_text(encoding='utf-8')
        assert all(v not in text for v in ('private-test-secret', 'mail@example.com', '010-1234-5678', '901231-1234567', '123456789'))
    calls = [json.loads(x) for x in (log.ledger_root/'llm_calls.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len(calls) == 2 and all(x['latency_seconds'] >= 0 and x['usage_status'] == 'UNAVAILABLE' for x in calls)
    assert all((log.ledger_root/(name+'.jsonl')).exists() for name in log.NAMES)


def test_order_mode_disabled_and_mock_provider_not_shadow(setup):
    for mode in ('NH_DEMO_ORDER', 'SHADOW'):
        with pytest.raises(ValueError):
            MarketGroundedValidator(setup[4], setup[3], mode=mode)


def test_llm_response_after_original_deadline_is_expired(setup):
    def late(stage, raw, payload):
        setup[2][0] += timedelta(seconds=31)
        return raw
    setup[4].hook = late
    result = review(setup)
    assert result['status'] == 'EXPIRED' and result['decision'] is None
    assert len(setup[4].calls) == 1


@pytest.mark.parametrize('change', ['old_news', 'wrong_direction', 'outside_horizon'])
def test_strong_story_requires_novel_directional_intraday_evidence(setup, native, change):
    ext = external(native, text='SYNTHETIC ONLY: favorable earnings without guaranteed prices.')
    setup[4].conflict = 'STRONG'
    if change == 'old_news':
        ext = ext.model_copy(update={'knowledge_cutoff': setup[2][0]})
    def mutate(stage, raw, payload):
        if stage == 'reversion_validator':
            if change == 'wrong_direction':
                raw['direction_effect'] = 'DOWN'
            if change == 'outside_horizon':
                raw['horizon_start'] = (setup[2][0]+timedelta(days=1)).isoformat()
                raw['horizon_end'] = (setup[2][0]+timedelta(days=2)).isoformat()
        return raw
    setup[4].hook = mutate
    assert review(setup, ext)['decision']['action'] == 'FOLLOW_QUANT'


def test_evidence_order_does_not_change_decision_cache(setup, native):
    from week04.trading.llm_decision.evidence_builder import EvidenceBuilder
    first = external(native, text='SYNTHETIC ONLY: one company item.')
    builder = EvidenceBuilder(native[3])
    second = builder.ingest(event_id='synthetic-second', source='SYNTHETIC', document_type='NEWS',
        published_at=setup[2][0], source_reference='fixture://second', text='SYNTHETIC ONLY: second item.',
        relevant_facts=[], verified=True, verification_reference='fixture://checked', synthetic=True)
    ext = first.model_copy(update={'evidence': first.evidence+[second]})
    a = review(setup, ext)
    b = review(setup, ext.model_copy(update={'evidence': list(reversed(ext.evidence))}))
    assert b['cache_hit'] and a['decision'] == b['decision'] and len(setup[4].calls) == 2


def test_falsely_reviewed_event_is_schema_failure_without_approval(setup):
    ext = missing(setup)
    ext = ext.model_copy(update={'events': [ext.events[0].model_copy(update={'status': 'REVIEWED'})]})
    result = review(setup, ext)
    assert result['status'] == 'SYSTEM_UNAVAILABLE' and result['decision'] is None


def test_synthetic_market_rejected_in_configured_shadow(setup):
    setup[4].model_version = 'configured:test-transport'
    r = MarketGroundedValidator(setup[4], setup[3], mode='SHADOW', risk_policy=policy())
    result = r.review(setup[1], setup[0].config, setup[0].history)
    assert result['status'] == 'REJECT_QUANT' and 'SYNTHETIC_DATA' in result['reason_codes']


def test_final_adapter_uses_latest_native_z_cost_validation(setup):
    e, c, clock, _, _, r = setup
    result = review(setup)
    # A stopped native position/order state must block ENTER, whatever LLM says.
    e.position_active = True
    applied = FinalDecisionAdapter(e, r, lambda x: None).apply(result, clock[0])
    assert applied['status'] == 'decision_blocked' and applied['reason'] == 'position_or_orders_active'


def test_policy_is_stable_under_candidate_order_and_neutral_rewording(setup):
    from llm_bridge.decision_policy import decide
    from llm_bridge.schemas import MarketCard, ReversionAssessment
    result = review(setup)
    packet = EvidencePacket.model_validate(result['evidence_packet'])
    actions = []
    for order, wording in [(('a', 'b'), 'Future profit is uncertain.'),
                           (('b', 'a'), 'Available observations cannot establish future returns.')]:
        outcomes = {}
        for cid in order:
            c = {**setup[1], 'candidate_id': cid}
            card = MarketCard.model_validate({**result['market_card'], 'candidate_id': cid})
            assessment = ReversionAssessment.model_validate({**result['assessment'], 'candidate_id': cid,
                'conflict': 'WEAK', 'persistence_argument': wording})
            outcomes[cid] = decide(c, card, packet, assessment, model_version=setup[4].model_version).action
        actions.append(outcomes)
    assert actions[0] == actions[1] == {'a': 'FOLLOW_QUANT', 'b': 'FOLLOW_QUANT'}
