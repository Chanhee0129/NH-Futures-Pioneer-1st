"""Replay adaptive-size trades through the live order state machine (execution/machine.TradeMachine) on a scripted
fake broker: every trade opens with its own quantity, closes, and must reconcile flat with the engine's P&L.

This proves only that the state machine handles a different quantity per trade. The live runner does not: it calls
machine.open(signal, config['risk']['max_contracts']) for every entry, so per-trade sizing needs a runner change.
"""
from datetime import datetime
from pathlib import Path
import tempfile

from ....execution.machine import TradeMachine
from ....tests.fakes import Clock, FakeBroker, config, instruments, signal

FEE = 2.0


def replay(trades, folder=None):
    """trades: engine trade dicts for MGC. Returns per-trade comparison rows and the final account state."""
    cfg = config()
    cfg['risk'].update(strategy_loss_limit_usd=1e12, max_consecutive_losses=10 ** 9, max_trades_per_day=10 ** 9, max_contracts=10 ** 6)
    folder = Path(folder or tempfile.mkdtemp(prefix='fake_replay_'))
    trades = sorted(trades, key=lambda t: t['entry_time'])
    clock = Clock(datetime.fromisoformat(trades[0]['entry_time']))
    broker = FakeBroker(clock)
    machine = TradeMachine(broker, folder, cfg, instruments(), clock=clock, sleep=lambda s: None, run_id='replay')
    machine.start()
    rows = []
    for n, t in enumerate(trades, 1):
        assert t['root'] == 'MGC'
        clock.at = datetime.fromisoformat(t['entry_time'])
        long = t['direction'] == 'LONG'
        entry, exit_ = round(t['entry'], 6), round(t['exit'], 6)
        broker.bid, broker.ask = (entry - 0.1, entry) if long else (entry, entry + 0.1)
        sig = {**signal(t['direction'], entry, t['risk_ticks'], 2 * t['risk_ticks']), 'signal_id': 'REPLAY-%d' % n}
        held = machine.open(sig, t['quantity'])
        clock.at = datetime.fromisoformat(t['exit_time'])
        broker.bid, broker.ask = (exit_, exit_ + 0.1) if long else (exit_ - 0.1, exit_)
        closed = machine.close(t['reason']) if held else None
        if closed is None:
            rows.append({'n': n, 'entry_time': t['entry_time'], 'direction': t['direction'], 'quantity': t['quantity'], 'held': held,
                         'state': 'ENTRY_NOT_HELD', 'flat_after': broker.snapshot()['positions'] == {}})
            continue
        expected_gross = round((exit_ - entry) * (1 if long else -1) * 10 * t['quantity'], 4)
        rows.append({'n': n, 'entry_time': t['entry_time'], 'direction': t['direction'], 'quantity': t['quantity'], 'held': held,
                     'machine_quantity': closed['quantity'], 'machine_gross_usd': round(closed['gross_usd'], 4), 'engine_gross_usd': expected_gross,
                     'machine_net_usd': round(closed['net_usd'], 4), 'engine_net_usd': round(expected_gross - 2 * FEE * t['quantity'], 4),
                     'state': closed['state'], 'flat_after': broker.snapshot()['positions'] == {}})
    snap = broker.snapshot()
    return rows, {'positions': snap['positions'], 'pending': snap['pending'], 'wire_requests': broker.wire_requests,
                  'entries': sum(1 for s in broker.sent if not s['closing'] and not s['cancel_id']), 'machine_state': machine.data['state']}
