"""가짜 시세와 PaperBroker로 신호 종목과 주문 종목의 분리를 검증한다."""

import asyncio
from dataclasses import replace
from datetime import timedelta
import json
import sqlite3

import pytest

from week05_old import run_demo
from week05_old.backtest.costs import Costs
from week05_old.execution.paper import PaperBroker
from week05_old.models import Quote
from week05_old.tests.fixtures import I, T, event
from week05_old.tests.test_event_paper_replay import price_scenario


def proxy_session(tmp_path, monkeypatch, *, stale=False, missing_reference=False):
    signal_symbol = '6BZ26'
    reference_price = 1.3006
    signal_bars = [replace(bar, symbol=signal_symbol,
                           close=1.3040 if bar.start == T + timedelta(minutes=5) else bar.close)
                   for bar in price_scenario()]
    # 아래 표식은 선택 함수의 입력 조건을 검증하기 위한 가짜 레코드다.
    # 데이터와 주문은 모두 이 테스트 안에만 있고 NH 전송은 사용하지 않는다.
    reference = replace(price_scenario()[29], open=reference_price, high=reference_price,
                        low=reference_price, close=reference_price, synthetic=False)
    execution_bars = [] if missing_reference else [reference]
    queries = []
    feed_instances = []

    class Clock:
        value = T - timedelta(minutes=10)

        @classmethod
        def now(cls, tz=None):
            return cls.value

    class OrderLog(PaperBroker):
        def __init__(self):
            super().__init__(object(), clock=Clock.now)
            self.sent = []

        def submit(self, symbol, side, quantity, price, decision_id):
            ack = super().submit(symbol, side, quantity, price, decision_id)
            if ack.get('order_id'):
                self.sent.append((symbol, side, quantity, price))
            return ack

    class Feed:
        def __init__(self, broker, symbol):
            self.broker = broker
            self.symbol = symbol
            self.connected = False
            self.quote = None
            feed_instances.append(self)

        def bars(self, now, label_verified, *, symbol=None):
            requested = symbol or self.signal_symbol
            queries.append((requested, now, label_verified))
            return execution_bars if requested == I.symbol else signal_bars

        async def run(self, seconds, callback):
            await callback(self, Clock.value)
            self.connected = True
            for minute, second, price in [(4, 1, 1.3028), (5, 1, 1.3040),
                                          (5, 2, 1.3040), (6, 1, 1.3060),
                                          (6, 2, 1.3060)]:
                now = T + timedelta(minutes=minute, seconds=second)
                Clock.value = now
                observed = now - timedelta(seconds=4) if stale else now
                self.quote = Quote(I.symbol, price, round(price + I.tick, 4), observed, observed)
                await callback(self, now)

    monkeypatch.setattr(run_demo, 'datetime', Clock)
    monkeypatch.setattr(run_demo, 'MarketFeed', Feed)
    broker = OrderLog()
    path = tmp_path / 'proxy.sqlite'
    state = asyncio.run(run_demo.run_session(event(), broker, I, Costs(.5, 2, 1), 60, path,
                                             labels_verified=True, paper=True,
                                             signal_symbol=signal_symbol))
    with sqlite3.connect(path) as db:
        audit = [(kind, json.loads(payload)) for kind, payload in
                 db.execute('SELECT kind, payload FROM audit ORDER BY seq')]
    return state, broker, audit, queries, feed_instances[0], reference_price


def test_6b_signal_enters_and_exits_only_m6b_using_m6b_structure(tmp_path, monkeypatch):
    state, broker, audit, queries, feed, reference_price = proxy_session(tmp_path, monkeypatch)
    kinds = [kind for kind, _ in audit]

    assert feed.symbol == I.symbol and feed.signal_symbol == '6BZ26'
    assert feed.history_start == T - timedelta(minutes=60)
    assert queries[0][0] == I.symbol
    assert [symbol for symbol, _, _ in queries].count(I.symbol) == 1
    assert any(symbol == '6BZ26' for symbol, _, _ in queries)
    assert [(symbol, side, quantity) for symbol, side, quantity, _ in broker.sent] == [
        (I.symbol, 'LONG', 1), (I.symbol, 'SHORT', 1)]
    assert state['structure_price'] == reference_price
    assert state['structure_price'] != price_scenario()[29].close
    assert state['entries_today'] == 1 and state['position'] == 0 and state['pending'] is None
    assert kinds.count('FILL_RECONCILED') == 2 and 'TARGET_EXIT' in kinds
    assert state['day_pnl'] == pytest.approx(9.625)
    source = next(payload for kind, payload in audit if kind == 'SIGNAL_SOURCE')
    assert source['signal_symbol'] == '6BZ26' and source['execution_symbol'] == I.symbol


def test_6b_source_cannot_trade_with_stale_m6b_quote(tmp_path, monkeypatch):
    state, broker, audit, queries, _, _ = proxy_session(tmp_path, monkeypatch, stale=True)

    assert broker.sent == [] and queries == []
    assert state['entries_today'] == 0 and state['position'] == 0 and state['pending'] is None
    assert 'WAITING_FOR_FRESH_QUOTE' in [kind for kind, _ in audit]


def test_6b_source_requires_observed_m6b_pre_event_reference(tmp_path, monkeypatch):
    state, broker, audit, queries, _, _ = proxy_session(tmp_path, monkeypatch,
                                                       missing_reference=True)

    assert broker.sent == []
    assert queries and all(symbol == I.symbol for symbol, _, _ in queries)
    assert state['entries_today'] == 0 and state['position'] == 0 and state['pending'] is None
    assert 'MISSING_EXECUTION_PRE_REFERENCE' in [kind for kind, _ in audit]
