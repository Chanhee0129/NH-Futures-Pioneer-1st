import json
import threading
from datetime import timedelta
from unittest.mock import Mock
import pytest
from week04.llm_decision.decision_logger import DecisionLogger
from week04.llm_decision.decision_schema import wire, EvidenceSnapshot
from week04.llm_decision.mock_candidate import mock_candidate, MockProvider, MockQuantAdapter
from week04.llm_decision.evidence_builder import EvidenceBuilder, pending_reason
from week04.llm_decision.sources import poll_rss, snapshot_after_polls
from week04.llm_decision.llm_decision_engine import DecisionEngine
from week04.llm_decision.integration import DecisionBridge
from week04.llm_decision.position_monitor import PositionMonitor
from test_decision_engine import setup, earnings, snapshot, engine, position, contradiction


def test_recovery_same_timestamp_advances_event_version(setup):
    c, t, log, b = setup
    b.event(event_id='synthetic-earnings', expected_at=t[0]-timedelta(minutes=5), required=True,
        status='DOWNLOAD_FAILED', source_reference='fixture://release-calendar')
    assert pending_reason(snapshot(setup))
    earnings(setup)
    assert not pending_reason(snapshot(setup))
    b.event(event_id='synthetic-earnings', expected_at=t[0]-timedelta(minutes=5), required=True,
        status='DOWNLOAD_FAILED', source_reference='fixture://release-calendar')
    assert pending_reason(snapshot(setup))
    assert max(e['payload']['version'] for e in log.store.records('w4_event')) == 3


def test_document_content_reversion_is_new_version(setup):
    first = earnings(setup)
    setup[1][0] += timedelta(seconds=1)
    earnings(setup, text='SYNTHETIC correction')
    setup[1][0] += timedelta(seconds=1)
    restored = earnings(setup, text=first.text)
    assert restored.content_version == 3 and restored.evidence_id != first.evidence_id
    assert snapshot(setup).evidence[0].evidence_id == restored.evidence_id


def test_empty_news_feed_is_different_from_failed_feed(setup):
    c, t, _, b = setup
    empty = poll_rss(b, url='https://example.test/rss', source='News',
        fetch=lambda url: (b'<rss><channel></channel></rss>', 'application/xml'))
    assert empty['status'] == 'NO_RELEVANT_ITEMS'
    good = snapshot_after_polls(b, t[0], c.knowledge_cutoff, [empty])
    assert engine(setup).evaluate(c, good).decision.action == 'FOLLOW_QUANT'
    failed = poll_rss(b, url='https://example.test/rss', source='News',
        fetch=Mock(side_effect=TimeoutError()))
    missing = snapshot_after_polls(b, t[0], c.knowledge_cutoff, [failed])
    assert engine(setup).evaluate(c, missing).decision.action == 'PENDING'


def test_prompt_cache_invalidates_on_model_version(setup):
    p = MockProvider()
    engine(setup, p).evaluate(setup[0], snapshot(setup))
    p2 = MockProvider()
    p2.model_version = 'mock:another-version'
    r = engine(setup, p2).evaluate(setup[0], snapshot(setup))
    assert not r.cache_hit and len(p2.calls) == 2


def test_cross_process_lease_prevents_duplicate_review(setup):
    c, t, log, b = setup
    other = DecisionLogger(log.store.root, clock=lambda: t[0].isoformat())
    try:
        assert log.claim('same', t[0])
        assert not other.claim('same', t[0])
        log.release('same')
        assert other.claim('same', t[0])
    finally:
        other.close()


def test_mock_trade_requires_explicit_activation_and_verified_executor(setup, monkeypatch):
    c, t, log, b = setup
    # These are synthetic tests of dispatch gates, never a real account verification.
    legs = [l.model_copy(update={'instrument': l.instrument.model_copy(update={'synthetic': False})}) for l in c.legs]
    c = c.model_copy(update={'legs': legs})
    p = MockProvider()
    p.model_version = 'test:fake-transport'
    eng = DecisionEngine(p, log, mode='MOCK_TRADE')
    q = MockQuantAdapter(lambda: t[0])
    def recheck(c):
        r = q.recheck(c)
        return r.model_copy(update={'account': r.account.model_copy(update={'environment': 'DEMO'})})
    quant = Mock(recheck=recheck)
    executor = Mock(environment='DEMO', base_url='https://apidemo.futures.co.kr', paired_recovery_verified=True)
    executor.submit_pair.side_effect = lambda c, idempotency_key, final_guard: {'test_only': final_guard().allowed}
    bridge = DecisionBridge(eng, quant, executor)
    monkeypatch.delenv('WEEK04_ENABLE_MOCK_TRADE', raising=False)
    assert bridge.on_candidate(c, snapshot(setup))['dispatch'] == 'MOCK_TRADE_NOT_CONFIGURED'
    executor.submit_pair.assert_not_called()
    monkeypatch.setenv('WEEK04_ENABLE_MOCK_TRADE', 'YES')
    executor.base_url = 'https://api.futures.co.kr'
    assert bridge.on_candidate(c, snapshot(setup))['dispatch'] == 'MOCK_TRADE_NOT_CONFIGURED'
    executor.base_url = 'https://apidemo.futures.co.kr'
    assert bridge.on_candidate(c, snapshot(setup))['dispatch'] == 'DEMO_EXECUTOR'
    executor.submit_pair.assert_called_once()


def test_latest_account_and_expiration_are_checked_at_dispatch(setup):
    c, t, _, _ = setup
    def delayed(candidate):
        t[0] = candidate.valid_until
        return MockQuantAdapter(lambda: t[0]).recheck(candidate)
    bridge = DecisionBridge(engine(setup), Mock(recheck=delayed))
    assert bridge.on_candidate(c, snapshot(setup))['dispatch'] == 'BLOCKED_RECHECK'


def test_bad_account_blocks_even_valid_follow(setup):
    c, t, _, _ = setup
    def bad(candidate):
        r = MockQuantAdapter(lambda: t[0]).recheck(candidate)
        return r.model_copy(update={'account': r.account.model_copy(update={'margin_ok': False})})
    assert DecisionBridge(engine(setup), Mock(recheck=bad)).on_candidate(c, snapshot(setup))['dispatch'] == 'BLOCKED_RECHECK'


def test_position_risk_timer_does_not_wait_for_model(setup):
    earnings(setup)
    started, release = threading.Event(), threading.Event()
    p = MockProvider()
    original = p.complete
    def slow(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return original(*args, **kwargs)
    p.complete = slow
    controller = Mock()
    controller.latest_position.return_value = position(setup)
    monitor = PositionMonitor(engine(setup, p), controller)
    try:
        assert monitor.tick('p1', snapshot(setup)) == 'REVIEW_QUEUED'
        assert started.wait(2)
        controller.latest_position.return_value = position(setup, stop_triggered=True)
        assert monitor.tick('p1', snapshot(setup)) == 'FORCE_EXIT'
        controller.force_exit.assert_called_once()
    finally:
        release.set()
        monitor.close()


def test_no_extra_llm_calls_on_market_tick_or_cached_decision(setup):
    p = MockProvider()
    eng = engine(setup, p)
    eng.evaluate(setup[0], snapshot(setup))
    setup[1][0] += timedelta(seconds=15)
    r = eng.evaluate(setup[0], snapshot(setup))
    assert r.cache_hit and len(p.calls) == 2
    bridge = DecisionBridge(eng, MockQuantAdapter(lambda: setup[1][0]))
    assert bridge.on_candidate(setup[0], snapshot(setup))['dispatch'] == 'SHADOW_ONLY'


def test_fabricated_exact_quote_rejected(setup):
    e = earnings(setup)
    conflict = contradiction(e, setup[1][0])
    conflict['citations'][0]['quote'] = 'invented source excerpt'
    result = engine(setup, MockProvider(action='VETO', contradiction=conflict)).evaluate(setup[0], snapshot(setup))
    assert result.status == 'ERROR'
