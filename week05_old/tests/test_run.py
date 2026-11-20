"""Regression coverage for the scheduled rule-trading entry point."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from week05_old import run, run_demo
from week05_old.backtest.costs import Costs
from week05_old.data.feasibility.common import DemoClient
from week05_old.execution.engine import TradingEngine
from week05_old.execution.nh import NHBroker
from week05_old.execution.paper import PaperBroker
from week05_old.models import Quote
from week05_old.tests.fixtures import I, T
from week05_old.tests.test_event_paper_replay import price_scenario


def test_manual_event_uses_seoul_date_and_empty_macro_payload():
    launch = datetime(2026, 11, 17, 18, tzinfo=timezone.utc)
    event = run.manual_event('14:05', launch)

    assert event.event_time == datetime(2026, 11, 18, 5, 5, tzinfo=timezone.utc)
    assert event.schedule_available_at == launch
    assert event.published_at is None and event.actual is None and event.consensus is None
    assert run.manual_event('14:05', event.event_time + timedelta(minutes=29)).event_time == event.event_time
    with pytest.raises(ValueError):
        run.manual_event('14:05', event.event_time + timedelta(minutes=30))
    for invalid in ('14:5', '24:00', 'noon'):
        with pytest.raises(ValueError):
            run.manual_event(invalid, launch)


def test_shifted_paper_session_runs_real_rules_and_reconciles_exit(tmp_path, monkeypatch):
    shift = timedelta(hours=-2)
    anchor = T + shift
    launch = anchor - timedelta(minutes=10)
    event = run.manual_event('14:00', launch)
    bars = []
    for bar in price_scenario():
        # After the target exit the close holds flat, so it cannot confirm a second entry.
        close = 1.3040 if bar.start == T + timedelta(minutes=5) else bar.close
        bars.append(replace(bar, start=bar.start + shift, received_at=bar.received_at + shift,
                            available_at=bar.available_at + shift, close=close))
    bar_checks = []

    class Clock:
        value = launch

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
                self.sent.append(side)
            return ack

    class Feed:
        def __init__(self, broker, symbol):
            self.broker = broker
            self.connected = False
            self.quote = None

        def bars(self, now, label_verified):
            bar_checks.append((now, label_verified))
            return bars

        async def run(self, seconds, callback):
            await callback(self, launch)
            self.connected = True
            for offsets, price, sent in [
                ((2, 1), 1.3030, 0),
                ((4, 1), 1.3028, 0),
                ((5, 1), 1.3040, 1),
                ((5, 2), 1.3040, 1),
                ((6, 1), 1.3060, 2),
                ((6, 2), 1.3060, 2),
            ]:
                minutes, second = offsets
                now = anchor + timedelta(minutes=minutes, seconds=second)
                Clock.value = now
                self.quote = Quote(I.symbol, price, round(price + I.tick, 4), now, now)
                await callback(self, now)
                assert len(self.broker.sent) == sent

    monkeypatch.setattr(run_demo, 'datetime', Clock)
    monkeypatch.setattr(run_demo, 'MarketFeed', Feed)
    broker = OrderLog()
    path = tmp_path / 'paper.sqlite'
    asyncio.run(run_demo.run_session(event, broker, I, Costs(.5, 2, 1), 60, path,
                                     labels_verified=True, paper=True))

    checked_minutes = [int((time - anchor).total_seconds() // 60) for time, _ in bar_checks]
    assert 4 in checked_minutes and checked_minutes.count(5) == 1
    assert all(minute >= 3 for minute in checked_minutes)
    assert all(label_verified for _, label_verified in bar_checks)
    assert broker.sent == ['LONG', 'SHORT']
    with sqlite3.connect(path) as db:
        state = json.loads(db.execute('SELECT payload FROM state WHERE id=1').fetchone()[0])
        audit = [row[0] for row in db.execute('SELECT kind FROM audit')]
    assert state['position'] == 0 and state['pending'] is None
    assert audit.count('FILL_RECONCILED') == 2 and 'TARGET_EXIT' in audit
    assert state['day_pnl'] == pytest.approx(9.625)


def test_demo_order_cli_keeps_non_demo_gate_before_authentication(monkeypatch,tmp_path):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return T - timedelta(hours=2, minutes=10)

    def unexpected_auth(_):
        pytest.fail('NH authentication must follow execution admission')

    monkeypatch.setattr(run, 'datetime', Clock)
    monkeypatch.setattr(DemoClient, 'authenticate', unexpected_auth)
    config=json.loads((run.WEEK/'config/demo.example.json').read_text(encoding='utf-8'))
    config['environment']='REAL'
    path=tmp_path/'real_config.json'
    path.write_text(json.dumps(config),encoding='utf-8')
    with pytest.raises(SystemExit):
        run.main(['--demo-orders', '--event-time', '14:00','--config',str(path)])


def test_paper_mode_requires_simulated_broker():
    broker = NHBroker(object())
    with pytest.raises(ValueError, match='PAPER_MODE_REQUIRES_SIMULATED_BROKER'):
        TradingEngine(broker, None, I, Costs(.5, 2, 1), paper=True)
