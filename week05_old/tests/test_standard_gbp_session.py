"""가짜 표준 파운드 시세로 실제 규칙과 모의 체결·청산을 검증한다."""

import asyncio
from dataclasses import replace
from datetime import timedelta
import json
import sqlite3

import pytest

from week05_old import run_demo
from week05_old.backtest.costs import Costs
from week05_old.execution.paper import PaperBroker
from week05_old.models import Quote, gbp_instrument
from week05_old.risk import Limits, limits_for_instrument
from week05_old.tests.fixtures import I, T, event
from week05_old.tests.test_event_paper_replay import price_scenario


def standard_session(tmp_path, monkeypatch, *, stale=False):
    instrument = gbp_instrument('6BZ26', I.expiry)
    scenario = [replace(bar, symbol=instrument.symbol,
                        close=1.3040 if bar.start == T + timedelta(minutes=5) else bar.close)
                for bar in price_scenario()]
    seen = {'queries': [], 'orders': [], 'engines': []}

    class Clock:
        value = T - timedelta(minutes=10)

        @classmethod
        def now(cls, tz=None):
            return cls.value

    class OrderLog(PaperBroker):
        def __init__(self):
            super().__init__(object(), clock=Clock.now)

        def submit(self, symbol, side, quantity, price, decision_id):
            ack = super().submit(symbol, side, quantity, price, decision_id)
            if ack.get('order_id'):
                seen['orders'].append((symbol, side, quantity, price))
            return ack

    class Engine(run_demo.TradingEngine):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            seen['engines'].append(self)

    class Feed:
        def __init__(self, broker, symbol):
            self.broker = broker
            self.symbol = symbol
            self.connected = False
            self.quote = None
            seen['feed'] = self

        def bars(self, now, label_verified, *, symbol=None):
            requested = symbol or self.signal_symbol
            seen['queries'].append(requested)
            assert requested == instrument.symbol
            return scenario

        async def run(self, seconds, callback):
            await callback(self, Clock.value)
            self.connected = True
            for minute, second, price in [(4, 1, 1.3028), (5, 1, 1.3040),
                                          (5, 2, 1.3040), (6, 1, 1.3060),
                                          (6, 2, 1.3060)]:
                now = T + timedelta(minutes=minute, seconds=second)
                Clock.value = now
                observed = now - timedelta(seconds=4) if stale else now
                self.quote = Quote(instrument.symbol, price, round(price + instrument.tick, 4),
                                   observed, observed)
                await callback(self, now)

    monkeypatch.setattr(run_demo, 'datetime', Clock)
    monkeypatch.setattr(run_demo, 'MarketFeed', Feed)
    monkeypatch.setattr(run_demo, 'TradingEngine', Engine)
    broker = OrderLog()
    path = tmp_path / 'standard_gbp.sqlite'
    state = asyncio.run(run_demo.run_session(event(), broker, instrument, Costs(.5, 2, 1),
                                             60, path, labels_verified=True, paper=True))
    with sqlite3.connect(path) as db:
        audit = [(kind, json.loads(payload)) for kind, payload in
                 db.execute('SELECT kind, payload FROM audit ORDER BY seq')]
    return instrument, state, broker, audit, seen


def test_standard_6b_rules_use_standard_risk_and_reconcile_entry_exit(tmp_path, monkeypatch):
    instrument, state, broker, audit, seen = standard_session(tmp_path, monkeypatch)
    kinds = [kind for kind, _ in audit]

    assert instrument.product == '6B'
    assert instrument.multiplier == 62500 and instrument.tick_value == 6.25
    assert seen['engines'][0].limits == limits_for_instrument(instrument)
    assert seen['engines'][0].limits.loss_per_trade > Limits().loss_per_trade
    assert seen['feed'].symbol == seen['feed'].signal_symbol == instrument.symbol
    assert seen['queries'] and all(symbol == '6BZ26' for symbol in seen['queries'])
    assert [(symbol, side, quantity) for symbol, side, quantity, _ in seen['orders']] == [
        ('6BZ26', 'LONG', 1), ('6BZ26', 'SHORT', 1)]
    assert state['entries_today'] == 1 and state['position'] == 0 and state['pending'] is None
    assert broker.snapshot('6BZ26')['position'] == 0
    assert kinds.count('FILL_RECONCILED') == 2 and 'TARGET_EXIT' in kinds
    assert state['day_pnl'] == pytest.approx(105.25)
    source = next(payload for kind, payload in audit if kind == 'SIGNAL_SOURCE')
    assert source['signal_symbol'] == source['execution_symbol'] == '6BZ26'


def test_standard_6b_stale_quote_prevents_entry(tmp_path, monkeypatch):
    _, state, _, audit, seen = standard_session(tmp_path, monkeypatch, stale=True)

    assert seen['orders'] == [] and seen['queries'] == []
    assert state['entries_today'] == 0 and state['position'] == 0 and state['pending'] is None
    assert 'WAITING_FOR_FRESH_QUOTE' in [kind for kind, _ in audit]
