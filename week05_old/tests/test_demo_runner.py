"""Exercise the actual async runner with a real journal and fake external I/O."""
import asyncio
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
import json
import sqlite3
import threading

from week05_old import run_demo
from week05_old.tests.fixtures import Broker, NOW, candidate, edge, event, quote


def test_runner_records_entry_fill_shutdown_exit_and_flat_state(tmp_path, monkeypatch):
    """Synthetic plumbing test only: no NH authentication, HTTP or model calls."""
    instances = []
    manage_threads = []

    class Clock:
        @classmethod
        def now(cls, tz=None):
            return NOW

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def authenticate(self):
            return 'PASS'

    class FakeBroker(Broker):
        def __init__(self, client, config):
            super().__init__()
            self.client = client
            instances.append(self)

        def write_guard(self):
            pass

        def submit(self, symbol, side, quantity, price, decision_id):
            result = super().submit(symbol, side, quantity, price, decision_id)
            if side == 'SHORT':
                self.fill(price=1.3040)
            return result

    class Feed:
        def __init__(self, broker, symbol):
            self.broker = broker
            self.connected = True
            self.quote = quote()

        def bars(self, *args):
            return []

        async def run(self, seconds, callback):
            await callback(self, NOW)
            self.broker.fill()
            await callback(self, NOW)

    original_manage = run_demo.TradingEngine.manage

    def manage(engine, *args):
        manage_threads.append(threading.get_ident())
        return original_manage(engine, *args)

    monkeypatch.setattr(run_demo, 'datetime', Clock)
    monkeypatch.setattr(run_demo, 'DemoClient', Client)
    monkeypatch.setattr(run_demo, 'NHBroker', FakeBroker)
    monkeypatch.setattr(run_demo, 'MarketFeed', Feed)
    monkeypatch.setattr(run_demo, 'load', lambda path: ({'synthetic': False}, [], [event()]))
    monkeypatch.setattr(run_demo, 'reaction', lambda *args: object())
    monkeypatch.setattr(run_demo, 'candidates', lambda *args: ([candidate()], 'CANDIDATE'))
    monkeypatch.setattr(run_demo.TradingEngine, 'manage', manage)

    # Only the fake broker receives these test inputs; they are never exported
    # or offered to an NH transport as genuine validated trading evidence.
    evidence = asdict(edge())
    evidence['synthetic'] = False
    evidence['trained_until'] = evidence['trained_until'].isoformat()
    edge_file = tmp_path / 'fixture_edge.json'
    edge_file.write_text(json.dumps(evidence), encoding='utf-8')
    config = {'edge_evidence_file': str(edge_file), 'symbol': quote().symbol,
              'expiry_date': '2026-12-14', 'commission_per_side_usd': .5,
              'bar_labels_verified': True}
    args = SimpleNamespace(data=Path('unused-test-input'), event_id=event().event_id,
                           runtime=tmp_path, mode='QUANT_BASELINE', seconds=1)
    asyncio.run(run_demo.run(config, args))

    assert [row['side'] for row in instances[0].sent] == ['LONG', 'SHORT']
    assert instances[0].position == 0
    assert manage_threads and all(t != threading.get_ident() for t in manage_threads)
    with sqlite3.connect(tmp_path / 'orders.sqlite') as db:
        state = json.loads(db.execute('SELECT payload FROM state WHERE id=1').fetchone()[0])
        audit = [row[0] for row in db.execute('SELECT kind FROM audit')]
    assert state['position'] == 0 and state['pending'] is None
    assert audit.count('FILL_RECONCILED') == 2
    assert 'SHUTDOWN_FLAT_CONFIRMED' in audit
