"""BROKER_DIAGNOSTIC_ORDER cycle on the synthetic broker (never an NH fill)."""
from datetime import timedelta

import pytest

from week05.backtest.costs import Costs
from week05.execution.diagnostic import DiagnosticCycle
from week05.execution.engine import TradingEngine
from week05.execution.journal import Journal
from week05.tests.fixtures import Broker, I, NOW, quote


@pytest.fixture
def cyc(tmp_path):
    j = Journal(tmp_path / 'd.sqlite'); b = Broker()
    e = TradingEngine(b, j, I, Costs(1, 2, 1)); e.reconcile(NOW)
    c = DiagnosticCycle(e, I, hold_seconds=30, decision_id='diag-test')
    yield c, e, b
    j.close()


def test_full_cycle_entry_fill_exit_reconcile(cyc):
    c, e, b = cyc
    assert c.step(quote(), NOW) == 'entry_pending' and b.sent[-1]['side'] == 'LONG'
    assert e.state['position'] == 0                    # ack is not a fill
    b.fill(price=1.3041)
    assert c.step(quote(), NOW) == 'holding' and e.state['position'] == 1
    t = NOW + timedelta(seconds=31)
    assert c.step(quote(t), t) == 'exit_pending' and b.sent[-1]['side'] == 'SHORT'
    b.fill(price=1.3040)
    assert c.step(quote(t), t) == 'flat'
    assert c.step(quote(t), t) == 'done' and e.state['position'] == 0 and not e.state['pending']
    kinds = [x['kind'] for x in c.events]
    assert kinds[0] == 'DIAGNOSTIC_ENTRY_REQUEST' and 'DIAGNOSTIC_FINAL_RECONCILE' in kinds
    assert len(b.sent) == 2


def test_duplicate_run_blocked_by_journal_claim(cyc, tmp_path):
    c, e, b = cyc
    c.step(quote(), NOW); b.fill(); c.step(quote(), NOW)
    c2 = DiagnosticCycle(e, I, decision_id='diag-test')
    e.state['position'] = 0; e.state['pending'] = None
    c2.step(quote(), NOW)
    assert len(b.sent) == 1                             # same decision id never resubmitted


def test_blocks_open_position_unreconciled_and_cutoff(cyc):
    c, e, b = cyc
    e.state['position'] = 1
    assert c.step(quote(), NOW) == 'blocked' and b.sent == []
    c.phase = 'await_quote'; e.state['position'] = 0; e.state['reconciled'] = False
    assert c.step(quote(), NOW) == 'blocked' and b.sent == []
    late = NOW.replace(hour=8, minute=31)              # 17:31 KST
    c.phase = 'await_quote'; e.state['reconciled'] = True
    assert c.step(quote(late), late) == 'blocked' and b.sent == []


def test_stale_quote_waits_without_order(cyc):
    c, e, b = cyc
    assert c.step(quote(NOW - timedelta(seconds=10)), NOW) == 'await_quote' and b.sent == []


def test_unfilled_entry_is_cancelled_not_resent(cyc):
    c, e, b = cyc
    c.step(quote(), NOW)
    later = NOW + timedelta(seconds=11)
    c.step(quote(later), later)
    assert b.cancelled and len(b.sent) == 1
