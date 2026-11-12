"""Checks for the separate package and actual original StreamOpportunity callbacks."""
from copy import deepcopy
from datetime import timedelta
from threading import Event
from unittest.mock import Mock

import pytest

from week04.tests.test_opportunity_integration import native, external, reviewer, review
from week04.trading.llm_decision.mock_candidate import MockProvider
from week04.trading.llm_decision.decision_logger import instant
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot
from llm_bridge import MarketContextBuilder, EventEvidenceBuilder, DecisionAdapter, AsyncBridge
from opportunity.streaming import StreamOpportunity, MinuteBar


def test_market_missing_information_is_explicit_unknown(native):
    builder = MarketContextBuilder()
    empty = builder.build({}, [])
    assert empty['status'] == 'UNKNOWN' and empty['residual_state'] == 'UNKNOWN'
    partial = deepcopy(native[1])
    partial['snapshot']['naver']['quote_time'] = None
    partial['snapshot']['naver']['bid'] = None
    context = builder.build(partial, [])
    assert context['quote_status']['naver']['status'] == 'UNKNOWN'
    assert context['availability']['residual_change_5m'] == 'UNKNOWN'


def test_event_analysis_cache_requires_same_market_and_preserves_original_asof(native):
    engine, c, clock, log = native
    builder, provider = EventEvidenceBuilder(log, mode='MOCK'), MockProvider()
    first, market = builder.freeze(c, tuple(engine.history), external(native))
    analysis, hit, key = builder.analyze(first, market, provider, instant(c['expires_at']))
    assert not hit
    clock[0] += timedelta(seconds=1)
    second, same_market = builder.freeze(c, tuple(engine.history), external(native).model_copy(
        update={'knowledge_cutoff': first.knowledge_cutoff}))
    reused, hit, same_key = builder.analyze(second, same_market, provider, instant(c['expires_at']))
    assert hit and key == same_key and len(provider.calls) == 1
    assert reused.evidence_asof == second.asof and analysis.evidence_asof == first.asof
    assert instant(log.cached(key)['analysis']['evidence_asof']) == first.asof
    changed = {**market, 'residual': market['residual']+0.001}
    _, hit, _ = builder.analyze(second, changed, provider, instant(c['expires_at']))
    assert not hit and len(provider.calls) == 2
    provider.model_version = 'mock:different-version'
    _, hit, _ = builder.analyze(second, changed, provider, instant(c['expires_at']))
    assert not hit and len(provider.calls) == 3


def test_late_collection_does_not_make_old_news_new(native):
    _, _, clock, log = native
    builder = EventEvidenceBuilder(log, mode='MOCK')
    e = builder.collector.ingest(event_id='old', source='SYNTHETIC', document_type='NEWS',
        published_at=clock[0]-timedelta(days=2), source_reference='fixture://old', text='SYNTHETIC old news',
        relevant_facts=[], verified=True, verification_reference='fixture://checked', synthetic=True)
    s = builder.collector.snapshot(clock[0], clock[0]-timedelta(hours=1))
    assert builder.novelty(s)[e.evidence_id] == 'PREVIOUSLY_PUBLIC'
    assert e.first_seen_at == clock[0]
    with pytest.raises(ValueError):
        builder.collector.ingest(event_id='future', source='SYNTHETIC', document_type='NEWS',
            published_at=clock[0]+timedelta(days=1), source_reference='fixture://future', text='not public',
            relevant_facts=[], verified=False, synthetic=True)


def test_published_earnings_download_failure_pending_without_model(native):
    _, _, clock, log = native
    builder = EventEvidenceBuilder(log, mode='MOCK')
    def unavailable(url):
        raise OSError('fixture transport failure')
    state = builder.collect({'event_id': 'released', 'expected_at': clock[0].isoformat(),
        'required': True, 'source_reference': 'https://fixture.invalid/earnings.pdf'}, fetch=unavailable)
    assert state.status == 'DOWNLOAD_FAILED'
    snapshot = builder.snapshot_after_polls(clock[0]-timedelta(hours=1), [])
    provider = MockProvider()
    result = review(native, provider, snapshot)
    assert result['decision']['action'] == 'PENDING' and not provider.calls


def test_pending_duplicate_response_is_applied_once_and_expires(native):
    ext = external(native).model_copy(update={'coverage': 'INCOMPLETE', 'missing_sources': ['earnings']})
    result = review(native, external=ext)
    engine, c, clock, _ = native
    engine.accept_decision = Mock(wraps=engine.accept_decision)
    events = []
    adapter = DecisionAdapter(engine, reviewer(native), events.append)
    assert adapter.apply(result, clock[0])['status'] == 'waiting'
    adapter.apply(result, clock[0])
    assert engine.accept_decision.call_count == 1
    assert events[-1]['reason'] == 'duplicate_response'
    clock[0] = instant(c['expires_at'])
    assert engine.advance_time(clock[0])['status'] == 'expired'
    with pytest.raises(ValueError):
        DecisionAdapter.to_native(result['decision'], c,
            EvidenceSnapshot.model_validate(result['evidence_snapshot']), clock[0])


@pytest.mark.parametrize('blocked_component', ['provider', 'evidence'])
def test_real_stream_callbacks_continue_during_worker_delay(native, blocked_component):
    engine, c, clock, _ = native
    entered, release = Event(), Event()
    def wait():
        entered.set()
        assert release.wait(5)
    def delayed_model(result, payload):
        if blocked_component == 'provider':
            wait()
        return result
    def delayed_evidence():
        if blocked_component == 'evidence':
            wait()
        return None
    stream_events, decisions = [], []
    stream = StreamOpportunity(engine.config, stream_events.append, data_kind='synthetic', source=c['source'])
    stream.engine = engine  # Continue the existing engine; no replacement calculation.
    original = engine.latest
    stream.latest_closed = tuple(MinuteBar(q.bar_end, q.close, volume=q.volume, complete=True)
                                 for q in (original.naver, original.index))
    bridge = AsyncBridge(engine, reviewer(native, MockProvider(stage_a_hook=delayed_model)), decisions.append,
                         evidence_loader=delayed_evidence)
    engine.accept_decision = Mock(wraps=engine.accept_decision)
    try:
        assert bridge.submit(c) and entered.wait(3)
        for _ in range(3):
            clock[0] += timedelta(seconds=1)
            for q in (original.naver, original.index):
                stream.feed({'header': {'action_code': 'KB', 'action_sym': q.symbol}, 'body': {
                    'sym': q.symbol, 'exch_tm': clock[0].strftime('%H%M%S'), 'seq_no': '',
                    'bid_pric_1': str(q.bid), 'ask_pric_1': str(q.ask), 'bid_qty_1': '50', 'ask_qty_1': '50'}}, clock[0])
            bridge.poll(clock[0])
        assert sum(e['type'] == 'ws_message' for e in stream_events) == 6
        assert any(e['type'] == 'engine' and e['result']['status'] == 'quote_refreshed' for e in stream_events)
        assert engine.latest.naver.quote_time == clock[0]
        assert not next(iter(bridge.jobs.values())).done()
        release.set()
        result = next(iter(bridge.jobs.values())).result(timeout=5)
        bridge.poll(clock[0])
        assert any(d['status'] == 'reviewed_candidate' for d in decisions)
        assert engine.accept_decision.call_args.args[1] == clock[0]
        assert instant(result['response_received_at']) == clock[0]
        assert engine.accept_decision.call_args.args[0]['candidate_id'] == c['candidate_id']
    finally:
        release.set()
        bridge.close()


@pytest.mark.parametrize('age', [5.0, 5.000001])
def test_quote_at_least_five_seconds_old_blocks_even_valid_response(native, age):
    engine, c, clock, _ = native
    result = review(native)
    clock[0] += timedelta(seconds=age)
    events = []
    engine.accept_decision = Mock(wraps=engine.accept_decision)
    DecisionAdapter(engine, reviewer(native), events.append).apply(result, clock[0])
    assert 'STALE_OR_FUTURE_QUOTE' in next(e['guard']['reasons'] for e in events if e['status'] == 'llm_latest_guard')
    engine.accept_decision.assert_not_called()


def test_price_conflict_does_not_establish_causality(native):
    def chart_story(result, payload):
        market_id = next(e['evidence_id'] for e in payload['evidence'] if e['document_type'] == 'MARKET')
        result['market_conflict'] = 'OBSERVED'
        result['causal_attribution'] = 'SUPPORTED_BY_EXTERNAL_EVIDENCE'
        result['causal_evidence_ids'] = [market_id]
        return result
    result = review(native, MockProvider(stage_a_hook=chart_story))
    assert result['status'] == 'ERROR' and result['decision'] is None
    def uncertainty(result, payload):
        result['market_conflict'] = 'OBSERVED'
        return result
    result = review(native, MockProvider(action='PENDING', stage_a_hook=uncertainty))
    assert result['decision']['action'] == 'FOLLOW_QUANT'


def test_provider_outage_does_not_approve_entry(native):
    p = MockProvider()
    p.complete = Mock(side_effect=TimeoutError('fixture unavailable'))
    result = review(native, p)
    assert result['status'] == 'ERROR' and result['decision'] is None
    engine = native[0]
    engine.accept_decision = Mock(wraps=engine.accept_decision)
    DecisionAdapter(engine, reviewer(native), lambda e: None).apply(result, native[2][0])
    engine.accept_decision.assert_not_called()


def test_internal_evidence_has_original_id_and_timestamps(native):
    result = review(native)
    s = EvidenceSnapshot.model_validate(result['evidence_snapshot'])
    payload = DecisionAdapter.to_native(result['decision'], native[1], s, native[2][0])
    assert payload['decision'] == 'ENTER' and payload['candidate_id'] == native[1]['candidate_id']
    by_id = {e.evidence_id: e for e in s.evidence}
    assert payload['evidence']
    for item in payload['evidence']:
        e = by_id[item['evidence_id']]
        assert e.document_type == 'MARKET' and item['source'] == e.source_reference
        assert instant(item['collected_at']) == e.first_seen_at
        assert instant(item['published_at']) == e.published_at


def test_structured_schema_binds_all_references_without_mutating_shared_schema():
    from llm_bridge.output_schema import bind_evidence_ids
    from week04.trading.llm_decision.decision_schema import ThesisAnalysis, TradeDecision, strict_json_schema
    for model in (ThesisAnalysis, TradeDecision):
        before = model.model_json_schema()
        schema = strict_json_schema(bind_evidence_ids(model, ['ev_actual']))
        checked = []
        def walk(node):
            if isinstance(node, dict):
                for name, prop in node.get('properties', {}).items():
                    if name == 'evidence_id':
                        assert prop['enum'] == ['ev_actual']
                        checked.append(name)
                    elif name.endswith('evidence_ids'):
                        assert prop['items']['enum'] == ['ev_actual']
                        checked.append(name)
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
        walk(schema)
        assert checked and before == model.model_json_schema()


def test_no_new_verified_company_evidence_uses_policy_after_llm_not_second_call(native):
    provider = MockProvider(action='PENDING')
    result = review(native, provider, skip_unneeded_trade_call=True)
    assert result['decision']['action'] == 'FOLLOW_QUANT'
    assert result['decision_basis'] == 'POLICY_AFTER_LLM_ANALYSIS'
    assert [stage for stage, _ in provider.calls] == ['earnings_analysis']
    assert result['analysis']['convergence']['intraday_reversion'] == 'NOT_ESTABLISHED'


def test_new_verified_company_information_still_requires_directional_model_review(native):
    ext = external(native, text='SYNTHETIC: newly released company earnings data for testing.')
    provider = MockProvider()
    result = review(native, provider, ext, skip_unneeded_trade_call=True)
    assert result['decision_basis'] == 'MODEL_VALIDATED_TRADE'
    assert [stage for stage, _ in provider.calls] == ['earnings_analysis', 'trade_validator']
