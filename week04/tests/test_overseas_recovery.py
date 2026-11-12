"""Offline regression for the 2026-11-12 recovery fixes: vanished cancels and close-key reuse."""
from copy import deepcopy
from decimal import Decimal

import pytest

from week04.overseas.demo_execution import DurableExecution, PairExecution, positions
from week04.overseas.demo_risk import SmokeRisk
from week04.tests.test_overseas_demo_e2e import AT, Broker, plan, priced


class VanishingBroker(Broker):
    """First close order of each symbol never fills; its cancel removes the row entirely (NH F36)."""
    def __init__(self, fill_vanished=False, vanish=('M6EZ26',)):
        # Symbols not listed fill normally, so one recovery pass can finish.
        super().__init__(); self.unfilled = {s for s in ('M6EZ26', 'MCDZ26') if s not in vanish}; self.fill_vanished = fill_vanished
    def place(self, req, closing=False, cancel_id=None):
        if cancel_id:
            self.cancel_calls += 1
            r = next(r for r in self.rows if r['occurs1_ord_no'] == cancel_id)
            if self.fill_vanished:
                self.fill(r, int(r['occurs1_ord_qty']))  # a racing fill that the history then hides
            self.rows.remove(r)
            return str(900+self.cancel_calls)
        if closing and req['symbol'] not in self.unfilled:
            self.unfilled.add(req['symbol'])
            self.calls += 1; oid = str(100+self.calls)
            r = {f'occurs1_{k}': str(v) for k, v in dict(ord_no=oid, sym=req['symbol'], trd_tp='1' if req['side'] == 'BUY' else '2',
                 ord_qty=req['quantity'], exec_qty=0, ord_rem_qty=req['quantity'], cxl_qty=0, ord_avg_pric=0, exec_no=0,
                 ord_pric=req['limit_price'], ord_sts=1, qt_tp=1, org_ord_no=0, ord_rcv_tm='20261110180000', exec_tm='20261110180001').items()}
            self.rows.append(r)
            return oid
        return super().place(req, closing, cancel_id)


def test_vanished_cancel_is_resolved_only_with_consistent_positions(tmp_path):
    b = VanishingBroker(); s = DurableExecution(tmp_path/'state.json', clock=lambda: AT)
    e = PairExecution(b, s, wait_seconds=0, sleep=lambda _: None); e.start(plan())
    assert e.enter(priced)
    with pytest.raises(ValueError, match='CANCEL_NOT_CONFIRMED'):
        e.close(priced)
    stuck = [o for o in e.data['orders'] if o['closing']][0]
    assert stuck['state'] == 'UNKNOWN_ORDER_STATE' and stuck['cancel_attempted']
    # restart: the vanished order is accepted as cancelled because nothing is pending and
    # the broker positions equal the journal's known fills; then both legs are flattened.
    e2 = PairExecution(b, DurableExecution(s.path, clock=lambda: AT), wait_seconds=0, sleep=lambda _: None)
    e2.recover(priced)
    resolved = [o for o in e2.data['orders'] if o['key'] == stuck['key']][0]
    assert resolved['state'] == 'CANCELLED' and resolved['cancelled'] == resolved['quantity']
    assert any(t.get('reason') == 'VANISHED_AFTER_CANCEL_POSITIONS_CONSISTENT' for t in e2.data['transitions'])
    assert e2.data['state'] == 'RECONCILED' and not positions(b.snapshot()['positions'])
    retried = [o['key'] for o in e2.data['orders'] if o['closing'] and o['state'] == 'FILLED']
    assert 'close-0-0-r1' in retried and 'close-0-1' in retried, retried


def test_vanished_cancel_with_hidden_fill_is_not_declared_cancelled(tmp_path):
    b = VanishingBroker(fill_vanished=True); s = DurableExecution(tmp_path/'state.json', clock=lambda: AT)
    e = PairExecution(b, s, wait_seconds=0, sleep=lambda _: None); e.start(plan())
    assert e.enter(priced)
    with pytest.raises(ValueError, match='CANCEL_NOT_CONFIRMED'):
        e.close(priced)
    e2 = PairExecution(b, DurableExecution(s.path, clock=lambda: AT), wait_seconds=0, sleep=lambda _: None)
    with pytest.raises(ValueError):
        e2.recover(priced)
    stuck = [o for o in e2.data['orders'] if o['closing']][0]
    assert stuck['state'] != 'CANCELLED'
    assert not any(t.get('reason') == 'VANISHED_AFTER_CANCEL_POSITIONS_CONSISTENT' for t in e2.data['transitions'])


def test_rejected_close_key_does_not_block_a_fresh_close(tmp_path):
    b = Broker(); s = DurableExecution(tmp_path/'state.json', clock=lambda: AT)
    e = PairExecution(b, s, wait_seconds=0, sleep=lambda _: None); e.start(plan()); assert e.enter(priced)
    # Inject a locally rejected close exactly as DemoOrderPort records it.
    leg = plan()['legs'][0]
    e.data['orders'].append({**priced({**leg, 'side': 'SELL'}, True), 'key': 'close-0-0', 'closing': True,
                             'state': 'REJECTED', 'filled': 0, 'remaining': 0, 'cancelled': 0,
                             'reject_reason': 'LOCAL_PRECHECK_PRICE_PROTECTION_ENVELOPE'})
    e.store.save()
    r = e.close(priced)
    assert r['positions'] == 0 and e.data['state'] == 'RECONCILED'
    keys = [o['key'] for o in e.data['orders'] if o['closing']]
    assert 'close-0-0-r1' in keys and sum(o['filled'] for o in e.data['orders'] if o['closing']) == 5


def test_smoke_envelope_applies_to_entry_only():
    r = SmokeRisk.__new__(SmokeRisk)
    r.contracts = {'M2KZ26': {'tick': .1}}; r.plan = {'legs': [{'symbol': 'M2KZ26', 'anchor_mid': '2800.0', 'tick': .1}], 'price_protection_ticks': 10}
    r.client = type('C', (), {'clock': staticmethod(lambda: AT)})()
    r._window = lambda closing: (AT, None)
    far = {'bid': Decimal('2810.0'), 'ask': Decimal('2810.2'), 'bid_qty': 5, 'ask_qty': 5, 'at': AT}
    r.books = lambda: {'M2KZ26': far}; r.exit_book = lambda s: far
    leg = {'symbol': 'M2KZ26', 'side': 'SELL', 'quantity': 2}
    with pytest.raises(ValueError, match='PRICE_PROTECTION_ENVELOPE'):
        r.price_request(leg, False)
    assert r.price_request(leg, True)['limit_price'] == '2809.9'
    assert SmokeRisk.entry_ttl_seconds == 30
