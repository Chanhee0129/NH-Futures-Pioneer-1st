"""신호 상품과 주문 상품의 분리 및 발표 전 기준가격 선택을 검증합니다.

모든 가격은 외부 전송 없는 테스트 입력이며 실제 시세가 아닙니다.
"""
import asyncio
from dataclasses import asdict, replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from week05_old import run_demo
from week05_old.execution.feed import MarketFeed
from week05_old.models import Bar, KST
from week05_old.tests.fixtures import I, NOW, T, candidate, event


@pytest.mark.parametrize('requested,expected', [
    (None, 'M6BZ26'), ('M6BZ26', 'M6BZ26'), ('6BZ26', '6BZ26'),
])
def test_signal_symbol_accepts_only_execution_or_matching_standard(requested, expected):
    assert run_demo.resolve_signal_symbol('M6BZ26', requested) == expected


@pytest.mark.parametrize('requested', ['6BH27', '6BZ25', 'M6BH27', 'MGCZ26', 'GBPUSD'])
def test_signal_symbol_rejects_other_expiries_or_products(requested):
    with pytest.raises(ValueError, match='INVALID_SIGNAL_SYMBOL'):
        run_demo.resolve_signal_symbol('M6BZ26', requested)


def reference_bar(start, close=1.3, **changes):
    # synthetic=False exercises the production selector in memory only.
    end = start + timedelta(minutes=1)
    result = Bar(I.symbol, start, close, close, close, close, 1,
                 end, end, 'fixture://signal-source-unit-test', synthetic=False)
    return replace(result, **changes)


def test_execution_reference_uses_latest_execution_bar_and_preserves_time():
    older = reference_bar(T - timedelta(minutes=5), 1.3)
    latest = reference_bar(T - timedelta(minutes=1), 1.31)
    price, start = run_demo.execution_pre_reference([latest, older], event(), I.symbol, NOW)
    assert price == latest.close
    assert start == latest.start


def test_execution_reference_excludes_unusable_or_other_instrument_bars():
    usable = reference_bar(T - timedelta(minutes=5), 1.3)
    unavailable = reference_bar(T - timedelta(minutes=1), 1.4,
                                received_at=NOW + timedelta(seconds=1),
                                available_at=NOW + timedelta(seconds=1))
    ignored = [
        reference_bar(T - timedelta(minutes=61), 1.4),
        reference_bar(T, 1.4),
        reference_bar(T - timedelta(seconds=30), 1.4),
        reference_bar(T - timedelta(minutes=1), 1.4, symbol='6BZ26'),
        reference_bar(T - timedelta(minutes=2), 1.4, label_verified=False),
        reference_bar(T - timedelta(minutes=3), 1.4, synthetic=True),
        unavailable,
    ]
    assert run_demo.execution_pre_reference(ignored + [usable], event(), I.symbol, NOW) == (
        usable.close, usable.start)
    with pytest.raises(ValueError, match='MISSING_EXECUTION_PRE_REFERENCE'):
        run_demo.execution_pre_reference(ignored, event(), I.symbol, NOW)


def test_execution_reference_includes_exact_history_boundary():
    earliest = reference_bar(T - timedelta(minutes=60), 1.29)
    assert run_demo.execution_pre_reference([earliest], event(), I.symbol, NOW) == (
        earliest.close, earliest.start)


def test_structure_mapping_copies_candidate_and_changes_only_reference():
    original = candidate()
    mapped = run_demo.map_execution_structure([original], 1.2987)
    assert len(mapped) == 1
    assert mapped[0] is not original
    expected = asdict(original)
    expected['structure_price'] = 1.2987
    assert asdict(mapped[0]) == expected
    assert original.structure_price == 1.3
    assert run_demo.map_execution_structure([], 1.2987) == []


def test_feed_keeps_original_symbol_for_signal_and_execution_queries():
    calls = []
    local_start = (T - timedelta(minutes=1)).astimezone(KST)

    class Query:
        def query(self, path, body):
            calls.append((path, dict(body)))
            return {'Occurs1': [{
                'occurs1_ref_dt': local_start.strftime('%Y%m%d'),
                'occurs1_exch_tm': local_start.strftime('%H%M%S'),
                'occurs1_open_pric': '1.3', 'occurs1_high_pric': '1.3',
                'occurs1_low_pric': '1.3', 'occurs1_close_pric': '1.3',
                'occurs1_cum_trd_qty': '2',
            }]}, {'received_at': NOW.isoformat()}

    feed = MarketFeed(Query(), I.symbol)
    feed.signal_symbol = '6BZ26'
    signal_bars = feed.bars(NOW, True)
    assert calls[-1][1]['sym'] == '6BZ26'
    assert signal_bars[0].symbol == '6BZ26'
    execution_bars = feed.bars(NOW, True, symbol=I.symbol)
    assert calls[-1][1]['sym'] == I.symbol
    assert execution_bars[0].symbol == I.symbol
    assert feed.symbol == I.symbol
    assert feed.signal_symbol == '6BZ26'


def proxy_preflight_setup(tmp_path, monkeypatch, checked_bars):
    """인증과 시세 조회, 주문 세션을 모두 메모리 안의 대역으로 교체합니다."""
    client = Mock()
    client.authenticate.return_value = 'PASS'
    feed = Mock()
    feed.bars.return_value = checked_bars
    session = AsyncMock(return_value={'entries_today': 0, 'position': 0,
                                     'pending': None, 'day_pnl': 0})

    class Clock:
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(run_demo, 'datetime', Clock)
    monkeypatch.setattr(run_demo, 'DemoClient', lambda *args, **kwargs: client)
    monkeypatch.setattr(run_demo, 'MarketFeed', lambda *args, **kwargs: feed)
    monkeypatch.setattr(run_demo, 'run_session', session)
    config = {'environment': 'DEMO', 'host': 'https://apidemo.futures.co.kr',
              'symbol': I.symbol, 'expiry_date': I.expiry,
              'commission_per_side_usd': None}
    args = SimpleNamespace(runtime=tmp_path, demo_orders=True, seconds=1,
                           signal_symbol='6BZ26', carry_pre_close=True)
    return client, feed, session, config, args


def test_proxy_preflight_reports_completed_bars_before_order_session(tmp_path, monkeypatch):
    bar = reference_bar(T - timedelta(minutes=1), symbol='6BZ26')
    client, feed, session, config, args = proxy_preflight_setup(tmp_path, monkeypatch, [bar])
    statuses = []
    result = asyncio.run(run_demo.run_research_demo(
        config, args, event=event(),
        on_status=lambda status, when, **fields: statuses.append((status, fields))))
    ready = next(fields for status, fields in statuses if status == 'SIGNAL_DATA_READY')
    assert ready['signal_symbol'] == '6BZ26'
    assert ready['execution_symbol'] == I.symbol
    assert ready['completed_bars'] == 1
    assert ready['latest_bar_start'] == bar.start.isoformat()
    assert feed.signal_symbol == '6BZ26'
    assert feed.history_start == T - timedelta(minutes=60)
    feed.bars.assert_called_once_with(NOW, True)
    session.assert_awaited_once()
    assert session.await_args.kwargs['signal_symbol'] == '6BZ26'
    assert result['position'] == 0
    client.session.post.assert_not_called()


def test_proxy_preflight_empty_bars_prevent_order_session(tmp_path, monkeypatch):
    client, feed, session, config, args = proxy_preflight_setup(tmp_path, monkeypatch, [])
    statuses = []
    with pytest.raises(RuntimeError, match='SIGNAL_DATA_UNAVAILABLE'):
        asyncio.run(run_demo.run_research_demo(
            config, args, event=event(),
            on_status=lambda status, when, **fields: statuses.append(status)))
    feed.bars.assert_called_once_with(NOW, True)
    session.assert_not_awaited()
    assert 'SIGNAL_DATA_READY' not in statuses
    client.session.post.assert_not_called()
