"""삼성전자 후보·증거 경계 검사. 시세·문서·모델 응답은 모두 합성 자료다."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest

from week04.tests.test_opportunity_integration import native, external, policy
from week04.trading.llm_decision.assets import candidate_identity
from week04.trading.llm_decision.evidence_builder import EvidenceBuilder
from week04.trading.llm_decision.sources import poll_rss, snapshot_after_polls
from week04.trading.llm_decision import environment
from llm_bridge.fixtures import FixtureProvider
from llm_bridge.logging import AuditLogger
from llm_bridge.reversion_validator import MarketGroundedValidator
from llm_bridge.decision_adapter import FinalDecisionAdapter
from llm_bridge.market_context import MarketCardBuilder
from llm_bridge.risk import cash_spread_guard
from week04.trading.riskcollector.codex_provider import clean_environment


def samsung(native):
    engine, old, clock, _ = native
    config = replace(engine.config, naver=replace(engine.config.naver,
                     symbol='SYN_SAMSUNG', name='삼성전자 주식선물 합성 자료'))
    def rename(row):
        return replace(row, naver=replace(row.naver, symbol=config.naver.symbol))
    engine.config = config
    engine.history = [rename(row) for row in engine.history]
    engine.latest = rename(engine.latest)
    c = deepcopy(old)
    c['candidate_id'] += '-samsung'
    c['legs'][0].update(symbol=config.naver.symbol, name=config.naver.name)
    c['snapshot']['naver']['symbol'] = config.naver.symbol
    engine.pending_candidate = deepcopy(c)
    return engine, c, clock


def test_samsung_identity_is_sent_and_native_response_preserves_legs(native, tmp_path):
    engine, c, clock = samsung(native)
    provider = FixtureProvider()
    with_logger = AuditLogger(tmp_path/'samsung', clock=lambda: clock[0].isoformat())
    try:
        reviewer = MarketGroundedValidator(provider, with_logger, mode='MOCK', risk_policy=policy())
        result = reviewer.review(c, engine.config, engine.history)
        assert result['status'] == 'EVALUATED', result
        stage_a = provider.calls[0][1]
        assert stage_a['asset_context']['asset_id'] == 'SAMSUNG_ELECTRONICS'
        assert stage_a['assets'][0] == '삼성전자'
        assert stage_a['asset_context']['stock_contract_code'] == 'SYN_SAMSUNG'
        assert all(d['asset'] == 'SAMSUNG_ELECTRONICS_INDEX_PAIR'
                   for d in result['evidence_packet']['documents'])
        accepted = FinalDecisionAdapter(engine, reviewer, lambda event: None).apply(result, clock[0])
        assert accepted['status'] == 'reviewed_candidate'
        assert accepted['candidate']['legs'] == c['legs']
        assert accepted['candidate']['execution_allowed'] is False
    finally:
        with_logger.close()


@pytest.mark.parametrize('scope', [None, 'NAVER'])
def test_samsung_rejects_unscoped_or_naver_evidence_before_model(native, tmp_path, scope):
    ext = external(native, text='SYNTHETIC NAVER earnings upgrade.').model_copy(update={'asset_id': scope})
    engine, c, clock = samsung(native)
    provider = FixtureProvider()
    log = AuditLogger(tmp_path/'scope', clock=lambda: clock[0].isoformat())
    try:
        result = MarketGroundedValidator(provider, log, mode='MOCK', risk_policy=policy()).review(
            c, engine.config, engine.history, ext)
        assert result['status'] == 'SYSTEM_UNAVAILABLE'
        assert not provider.calls
    finally:
        log.close()


@pytest.mark.parametrize('document_scope', [None, 'NAVER'])
def test_other_company_document_cannot_hide_in_samsung_snapshot(native, tmp_path, document_scope):
    ext = external(native, text='SYNTHETIC NAVER earnings upgrade.')
    ext = ext.model_copy(update={'asset_id': 'SAMSUNG_ELECTRONICS',
                                'evidence': [ext.evidence[0].model_copy(update={'asset_id': document_scope})]})
    engine, c, clock = samsung(native)
    provider = FixtureProvider()
    log = AuditLogger(tmp_path/'mixed', clock=lambda: clock[0].isoformat())
    try:
        result = MarketGroundedValidator(provider, log, mode='MOCK', risk_policy=policy()).review(
            c, engine.config, engine.history, ext)
        assert result['status'] == 'SYSTEM_UNAVAILABLE' and not provider.calls
    finally:
        log.close()


def test_empty_document_cache_is_separate_for_each_company(native, tmp_path):
    engine, c, clock, _ = native
    provider = FixtureProvider()
    log = AuditLogger(tmp_path/'cache', clock=lambda: clock[0].isoformat())
    try:
        reviewer = MarketGroundedValidator(provider, log, mode='MOCK', risk_policy=policy())
        first = reviewer.review(c, engine.config, engine.history)
        engine, c, _ = samsung(native)
        second = reviewer.review(c, engine.config, engine.history)
        assert first['status'] == second['status'] == 'EVALUATED'
        assert first['event_memo_id'] != second['event_memo_id']
        assert second['event_cache_hit'] is False
        assert len(provider.calls) == 4
    finally:
        log.close()


def test_final_adapter_rejects_changed_company_context(native, tmp_path):
    engine, c, clock = samsung(native)
    provider = FixtureProvider()
    log = AuditLogger(tmp_path/'adapter-company', clock=lambda: clock[0].isoformat())
    try:
        reviewer = MarketGroundedValidator(provider, log, mode='MOCK', risk_policy=policy())
        result = reviewer.review(c, engine.config, engine.history)
        result['evidence_packet']['asset_context']['asset_id'] = 'NAVER'
        with pytest.raises(ValueError, match='company context'):
            FinalDecisionAdapter.to_native(result, c, clock[0])
    finally:
        log.close()


def test_rss_filters_exact_company_and_scopes_snapshot(native):
    engine, c, clock = samsung(native)
    titles = ['삼성전자 합성 뉴스', 'NAVER 합성 뉴스', '삼성생명 합성 뉴스', 'Samsung Electronics synthetic news']
    pub = (clock[0]-timedelta(minutes=1)).strftime('%a, %d %b %Y %H:%M:%S %z')
    items = ''.join(f'<item><title>{title}</title><link>https://example.com/{i}</link>'
                    f'<pubDate>{pub}</pubDate></item>' for i, title in enumerate(titles))
    raw = ('<rss><channel>'+items+'</channel></rss>').encode('utf-8')
    builder = EvidenceBuilder(native[3])
    result = poll_rss(builder, candidate=c, url='https://example.com/rss', source='SYNTHETIC',
                      fetch=lambda url: (raw, 'application/rss+xml'))
    assert result['status'] == 'OK' and len(result['evidence_ids']) == 2
    snapshot = snapshot_after_polls(builder, clock[0], clock[0]-timedelta(minutes=30), [result])
    assert snapshot.asset_id == 'SAMSUNG_ELECTRONICS'
    assert all(e.asset_id == 'SAMSUNG_ELECTRONICS' and not e.verified for e in snapshot.evidence)


def test_week04_env_isolated_from_other_week_and_process_keys(tmp_path, monkeypatch):
    week04 = tmp_path/'week04'
    week02 = tmp_path/'week02'
    week04.mkdir(); week02.mkdir()
    (week02/'.env').write_text('OPENAI_API_KEY=old-week-key\nOPENAI_MODEL=old-model\n', encoding='utf-8')
    (week04/'.env').write_text('OPENAI_MODEL=explicit-model\nNH_APP_KEY=private-test-key\n', encoding='utf-8')
    monkeypatch.setattr(environment, 'DEFAULT_ENV_FILE', week04/'.env')
    monkeypatch.setenv('OPENAI_API_KEY', 'process-other-key')
    values = environment.llm_settings()
    assert values == {'OPENAI_MODEL': 'explicit-model'}
    with pytest.raises(FileNotFoundError):
        environment.llm_settings(week04/'missing.env')


def test_codex_child_does_not_inherit_nh_secrets(monkeypatch):
    monkeypatch.setenv('NH_ACCESS_TOKEN', 'test-token')
    monkeypatch.setenv('NH_ACCOUNT_NO', 'test-account')
    monkeypatch.setenv('NH_APP_SECRET', 'test-secret')
    assert not any(key.upper().startswith('NH_') for key in clean_environment())


def test_rest_warmup_and_ws_live_share_provenance_and_expose_daily_beta(native):
    engine, c, _ = samsung(native)
    c = deepcopy(c)
    c['snapshot'].update(source='NH_DOMESTIC_DEMO_WS', data_kind='live_market')
    c['model'].update(beta_source='daily_returns', return_frequency='daily', samples=20,
                      first_price_date='2026-10-08', last_price_date='2026-11-06')
    historical = [replace(row, source='NH_DOMESTIC_DEMO_REST', data_kind='recorded_market')
                  for row in engine.history]
    card = MarketCardBuilder().build(c, historical, engine.config)
    assert card.model_calibration['source'] == 'daily_returns'
    assert card.model_calibration['return_frequency'] == 'daily'
    assert card.model_calibration['samples'] == 20
    assert card.signal.z_5m_change is not None
    with pytest.raises(ValueError, match='Mixed history'):
        MarketCardBuilder().build(c, [replace(historical[0], source='OTHER_BROKER')], engine.config)
    with pytest.raises(ValueError, match='Mixed history'):
        MarketCardBuilder().build(c, [replace(historical[0], data_kind='synthetic')], engine.config)


def test_stock_tick_boundary_uses_larger_tick_for_slippage(native):
    engine, c, clock = samsung(native)
    config = replace(engine.config, naver=replace(engine.config.naver, tick_size=100,
                                                tick_rule='krx_stock_futures'))
    c = deepcopy(c)
    c['snapshot']['naver'].update(bid=199900, ask=200000)
    c['trade_estimate']['round_trip_cost'] = 0  # recompute the engine-equivalent check value below
    result = cash_spread_guard(c, config, c['snapshot'], clock[0], policy(), 'MOCK')
    a, b = c['snapshot']['naver'], c['snapshot']['index']
    na, nb = c['legs'][0]['quantity'], c['legs'][1]['quantity']
    expected = na*config.naver.multiplier*((a['ask']-a['bid'])+2*config.slippage_ticks*500)
    expected += nb*config.index.multiplier*((b['ask']-b['bid'])+2*config.slippage_ticks*config.index.tick_size)
    expected += 2*(na*config.naver.fee_per_contract+nb*config.index.fee_per_contract)
    assert result.round_trip_cost_krw == pytest.approx(expected)
    assert 'INVALID_TICK_PRICE' not in result.reasons
    c['snapshot']['naver']['ask'] = 200100
    invalid = cash_spread_guard(c, config, c['snapshot'], clock[0], policy(), 'MOCK')
    assert 'INVALID_TICK_PRICE' in invalid.reasons


def test_shared_collector_publishes_only_the_requested_company(native):
    builder = EvidenceBuilder(native[3])
    now = native[2][0]
    for asset, company in [('NAVER', 'NAVER'), ('SAMSUNG_ELECTRONICS', '삼성전자')]:
        e = builder.ingest(asset_id=asset, event_id='synthetic-'+asset, source='SYNTHETIC',
            document_type='NEWS', published_at=now, source_reference='fixture://'+asset,
            text=company+' 합성 뉴스', relevant_facts=[], verified=False, synthetic=True)
        builder.event(asset_id=asset, event_id=e.event_id, expected_at=now, required=True,
            status='RELEASED_MISSING', evidence_ids=[e.evidence_id], source_reference='fixture://'+asset)
    snapshot = builder.snapshot(now, now-timedelta(minutes=1), asset_id='SAMSUNG_ELECTRONICS')
    assert len(snapshot.evidence) == len(snapshot.events) == 1
    assert snapshot.evidence[0].asset_id == snapshot.events[0].asset_id == 'SAMSUNG_ELECTRONICS'
