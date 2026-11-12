"""Order state machine: normal path, rejects, unknown responses, partial fills, cancel races,
restart recovery, loss limits and time flatten - all against a scripted broker."""
from datetime import datetime, timedelta
from decimal import Decimal
import json

import pytest

from week03.competition.common import KST, UTC, read_jsonl
from week03.competition.execution.machine import RecoveryRequired, TradeMachine
from .fakes import Clock, FakeBroker, config, instruments, signal


def make(tmp_path, **kw):
    clock = Clock()
    broker = FakeBroker(clock, **kw)
    machine = TradeMachine(broker, tmp_path, config(), instruments(), clock=clock, sleep=lambda s: None, run_id='t')
    machine.start()
    return machine, broker, clock


def test_round_trip_reconciles_flat_with_real_fill_prices(tmp_path):
    m, b, clock = make(tmp_path)
    assert m.open(signal(), 1) is True
    assert m.data['state'] == 'MANAGE' and m.trade['entry_price'] == 4000.2
    assert m.trade['levels'] == {'stop': 3999.2, 'target': 4001.7, 'initial_stop': 3999.2}
    b.bid, b.ask = 4001.8, 4002.0
    assert m.manage(b.book('MGCZ26'), clock()) == 'TARGET'
    t = m.close('TARGET')
    assert t['state'] == 'BROKER_RECONCILED_FLAT' and t['exit_price'] == 4001.8
    assert t['gross_usd'] == 16.0 and t['net_usd'] == 16.0 - 2 * m.config['costs']['fee_per_side_usd']
    assert m.data['state'] == 'READY' and m.trade is None and b.snapshot()['positions'] == {}
    states = [e['state'] for e in read_jsonl(tmp_path / 'events.jsonl')]
    for expected in ('READY', 'INTENT', 'SUBMITTED', 'ACK', 'FILLED', 'MANAGE', 'EXIT', 'BROKER_RECONCILED_FLAT'):
        assert expected in states
    assert states.index('INTENT') < states.index('SUBMITTED') < states.index('ACK')
    assert len(read_jsonl(tmp_path / 'fills.jsonl')) == 2


def test_intent_is_durable_before_the_wire_call(tmp_path):
    m, b, clock = make(tmp_path)
    seen = {}
    original = b.place

    def place(req, **kw):
        seen['state_on_disk'] = json.loads((tmp_path / 'state.json').read_text())['trade']['orders'][0]['state']
        return original(req, **kw)
    b.place = place
    m.open(signal(), 1)
    assert seen['state_on_disk'] == 'INTENT'


def test_stop_and_short_side(tmp_path):
    m, b, clock = make(tmp_path)
    m.open(signal('SHORT'), 1)
    assert m.trade['entry_price'] == 4000.0 and m.trade['levels']['stop'] == 4001.0
    b.bid, b.ask = 4000.9, 4001.1
    assert m.manage(b.book('MGCZ26'), clock()) == 'STOP'      # short exits at the ask
    t = m.close('STOP')
    assert t['net_usd'] < 0 and m.data['consecutive_losses'] == 1


def test_reject_leaves_no_position_and_no_retry(tmp_path):
    m, b, clock = make(tmp_path)
    b.script['t-T1-entry'] = 'reject'
    assert m.open(signal(), 1) is False
    assert m.data['state'] == 'READY' and b.wire_requests == 0
    assert m.data['trades'][0]['exit_reason'].startswith('ENTRY_REJECTED')
    assert [s['key'] for s in b.sent] == ['t-T1-entry']


def test_unknown_response_is_reconciled_by_inquiry_not_resent(tmp_path):
    m, b, clock = make(tmp_path)
    b.script['t-T1-entry'] = 'unknown_filled'
    assert m.open(signal(), 1) is True                        # found in order history, adopted
    assert sum(1 for s in b.sent if not s['closing']) == 1    # never re-sent
    assert m.trade['orders'][0]['order_id'] and m.trade['orders'][0]['state'] == 'FILLED'


def test_unknown_response_that_never_reached_the_broker(tmp_path):
    m, b, clock = make(tmp_path)
    b.script['t-T1-entry'] = 'unknown_lost'
    assert m.open(signal(), 1) is False                       # inquiry: nothing pending, positions consistent
    assert sum(1 for s in b.sent if not s['closing']) == 1    # never re-sent
    o = m.data['trades'][0]['orders'][0]
    assert o['state'] == 'CANCELLED' and o['reject_reason'] == 'UNKNOWN_RESPONSE_NOT_FOUND_AT_BROKER'
    assert m.data['state'] == 'READY'


def test_crash_between_intent_and_wire_is_recovered(tmp_path):
    m, b, clock = make(tmp_path)

    def crash(req, **kw):
        raise KeyboardInterrupt()
    b.place = crash
    with pytest.raises(KeyboardInterrupt):
        m.open(signal(), 1)
    m2 = TradeMachine(b, tmp_path, config(), instruments(), clock=clock, sleep=lambda s: None, run_id='t')
    assert m2.trade['orders'][0]['state'] == 'INTENT'
    m2.recover()                                              # nothing pending, positions consistent -> resolved
    assert m2.data['state'] == 'READY' and m2.trade is None


def test_partial_entry_is_cancelled_and_only_the_filled_quantity_is_closed(tmp_path):
    cfg = config()
    cfg['risk']['max_contracts'] = 2
    clock = Clock()
    b = FakeBroker(clock)
    m = TradeMachine(b, tmp_path, cfg, instruments(), clock=clock, sleep=lambda s: None, run_id='t')
    m.start()
    b.script['t-T1-entry'] = 'partial:1'
    assert m.open(signal(), 2) is True
    assert m.trade['quantity'] == 1 and m.trade['partial_entry'] is True
    t = m.close('TEST')
    closes = [o for o in t['orders'] if o['closing']]
    assert [o['quantity'] for o in closes] == [1] and b.snapshot()['positions'] == {}


def test_fill_racing_the_cancel_is_kept_as_a_position(tmp_path):
    m, b, clock = make(tmp_path)
    b.script['t-T1-entry'] = 'fill_on_cancel'
    assert m.open(signal(), 1) is True
    assert m.trade['orders'][0]['cancel_attempted'] and m.trade['quantity'] == 1


def test_vanished_cancel_counts_only_when_account_is_consistent(tmp_path):
    m, b, clock = make(tmp_path)
    b.script['t-T1-entry'] = 'vanish_on_cancel'               # NH DEMO drops cancelled overseas orders (F36)
    assert m.open(signal(), 1) is False
    assert m.data['trades'][0]['orders'][0]['state'] == 'CANCELLED' and m.data['state'] == 'READY'


def test_close_that_does_not_fill_is_never_reported_flat(tmp_path):
    m, b, clock = make(tmp_path)
    m.open(signal(), 1)
    for i in range(1, 6):
        b.script[f't-T1-close-{i}'] = 'rest'
    with pytest.raises(RecoveryRequired):
        m.close('STOP')
    assert m.data['state'] == 'RECOVERY_REQUIRED' and m.trade is not None
    assert b.snapshot()['positions'] == {'MGCZ26': 1}
    with pytest.raises(ValueError):
        m.entry_guard()                                       # no new entries while recovery is required


def test_restart_recovers_and_flattens_without_reentry(tmp_path):
    m, b, clock = make(tmp_path)
    m.open(signal(), 1)
    m2 = TradeMachine(b, tmp_path, config(), instruments(), clock=clock, sleep=lambda s: None, run_id='t')
    with pytest.raises(ValueError):
        m2.start()                                            # an existing ledger must be recovered, not restarted
    t = m2.recover()
    assert t['exit_reason'] == 'RECOVERY_FLATTEN' and b.snapshot()['positions'] == {}
    assert sum(1 for s in b.sent if not s['closing'] and not s['cancel_id']) == 1


def test_foreign_order_stops_the_machine(tmp_path):
    m, b, clock = make(tmp_path)
    b.foreign.append({'order_id': '777', 'symbol': 'MGCZ26', 'side': 'BUY', 'quantity': 1, 'filled': 1, 'remaining': 0,
                      'cancelled': 0, 'average_price': '4000', 'fill_id': '777', 'status': '1', 'kind': '1',
                      'original_id': '0', 'limit_price': '4000', 'server_received_at': '', 'server_filled_at': ''})
    with pytest.raises(RecoveryRequired):
        m.refresh()
    assert m.data['state'] == 'RECOVERY_REQUIRED'


def test_start_requires_flat_account(tmp_path):
    clock = Clock()
    b = FakeBroker(clock)
    b.foreign.append({'order_id': '5', 'symbol': 'MGCZ26', 'side': 'BUY', 'quantity': 1, 'filled': 1, 'remaining': 0,
                      'cancelled': 0, 'average_price': '4000', 'fill_id': '5', 'status': '1', 'kind': '1',
                      'original_id': '0', 'limit_price': '4000', 'server_received_at': '', 'server_filled_at': ''})
    m = TradeMachine(b, tmp_path, config(), instruments(), clock=clock, sleep=lambda s: None, run_id='t')
    with pytest.raises(ValueError, match='ACCOUNT_NOT_FLAT'):
        m.start()


def test_loss_limit_consecutive_losses_and_time_flatten(tmp_path):
    m, b, clock = make(tmp_path)
    m.data['realized_net_usd'] = -150.0
    with pytest.raises(ValueError, match='STRATEGY_LOSS_LIMIT'):
        m.entry_guard()
    m.data['realized_net_usd'] = 0.0
    m.data['consecutive_losses'] = 3
    with pytest.raises(ValueError, match='CONSECUTIVE_LOSS_STOP'):
        m.entry_guard()
    m.data['consecutive_losses'] = 0
    m.open(signal(), 1)
    late = datetime(2026, 11, 12, 17, 55, 1, tzinfo=KST).astimezone(UTC)
    assert m.manage(b.book('MGCZ26'), late) == 'TIME_FLATTEN'
    clock.advance(2500)
    assert m.manage(b.book('MGCZ26'), clock()) == 'MAX_HOLDING'


def test_unrealized_loss_hits_strategy_loss_limit(tmp_path):
    m, b, clock = make(tmp_path)
    m.data['realized_net_usd'] = -145.0
    m.open(signal(risk_ticks=40), 1)
    b.bid, b.ask = 3999.6, 3999.8                              # -6 USD on one contract, total below -150
    assert m.manage(b.book('MGCZ26'), clock()) == 'STRATEGY_LOSS_LIMIT'


def test_same_key_is_never_sent_twice(tmp_path):
    m, b, clock = make(tmp_path)
    m.open(signal(), 1)
    o = m.trade['orders'][0]
    again = m._submit({'symbol': 'MGCZ26', 'side': 'BUY', 'quantity': 1, 'limit_price': '4000'}, o['key'], closing=False)
    assert again is o and len([s for s in b.sent if s['key'] == o['key']]) == 1
