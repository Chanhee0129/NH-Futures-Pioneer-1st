"""Replay hypothetical event bars through the real rules and a fake broker."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from math import isclose

import pytest

from week05_old.backtest.costs import Costs
from week05_old.execution.engine import TradingEngine
from week05_old.execution.journal import Journal
from week05_old.features import reaction
from week05_old.models import Quote
from week05_old.strategies import candidates
from week05_old.tests.fixtures import Broker, I, NOW, T, bars, edge, event


def price_scenario(path='continuation'):
    # Use a three-tick pre-release range in closes. This gives the continuation
    # target enough room to pass the engine's estimated round-trip cost check.
    scenario = []
    previous = 1.3000
    for bar in bars(path):
        minute = int((bar.start - T).total_seconds() / 60)
        close = 1.3000 + (minute % 2) * 0.0003 if minute < 0 else bar.close
        scenario.append(replace(bar, open=previous, close=close,
                                high=max(previous, close) + I.tick,
                                low=min(previous, close) - I.tick))
        previous = close
    return scenario


def test_market_prices_drive_rule_independently_of_cpi_numbers():
    market = price_scenario()
    surprise_up = event()
    surprise_down = replace(surprise_up, actual=2.0)
    no_numbers = replace(surprise_up, actual=None, consensus=None,
                         consensus_available_at=None, first_release_verified=False)
    assert surprise_up.surprise(NOW) > 0 > surprise_down.surprise(NOW)
    paths = [candidates(reaction(market, e, I.symbol, NOW), e, I)
             for e in (surprise_up, surprise_down, no_numbers)]
    assert paths[0] == paths[1] == paths[2]
    assert paths[0][0][0].side == 'LONG'


def test_opening_window_and_missing_bars_block_signal():
    market = price_scenario()
    release = event()
    with pytest.raises(ValueError, match='INITIAL_OBSERVATION_WINDOW'):
        reaction(market, release, I.symbol, T + timedelta(minutes=2))
    with pytest.raises(ValueError, match='MISSING_BARS'):
        reaction(market[1:], release, I.symbol, NOW)
    early = T + timedelta(minutes=4, milliseconds=1)
    assert candidates(reaction(market, release, I.symbol, early), release, I) == ([], 'NO_TRADE')


@pytest.mark.parametrize('path, side, exit_bid, exit_ask, reason, expected_pnl', [
    ('continuation', 'LONG', 1.3060, 1.3061, 'TARGET_EXIT', 10.875),
    ('continuation', 'LONG', 1.3030, 1.3031, 'STOP_EXIT', -7.875),
    ('reversal', 'SHORT', 1.3001, 1.3002, 'TARGET_EXIT', 6.5),
])
def test_event_signal_to_fake_fill_and_db_restore(tmp_path, path, side, exit_bid,
                                                exit_ask, reason, expected_pnl):
    release = event()
    features = reaction(price_scenario(path), release, I.symbol, NOW)
    signals, status = candidates(features, release, I)
    assert status == 'CANDIDATE' and len(signals) == 1
    order = signals[0]
    assert (order.strategy, order.side) == (path, side)

    new_position = 1 if side == 'LONG' else -1
    entry_quote = Quote(I.symbol, features.current, round(features.current + I.tick, 4), NOW, NOW)
    entry_price = entry_quote.ask if side == 'LONG' else entry_quote.bid
    exit_price = exit_bid if side == 'LONG' else exit_ask
    later = NOW + timedelta(seconds=30)
    exit_quote = Quote(I.symbol, exit_bid, exit_ask, later, later)

    db_path = tmp_path / 'orders.sqlite'
    fake_broker = Broker()
    journal = Journal(db_path)
    engine = TradingEngine(fake_broker, journal, I, Costs(.5, 2, 1))
    try:
        assert engine.reconcile(NOW) == 'ACCOUNT_RECONCILED'
        with ThreadPoolExecutor(max_workers=1) as worker:
            # Check the real entry gate, then give only the fake broker fixture
            # evidence that is explicitly marked synthetic.
            assert worker.submit(engine.on_decision, release, signals, entry_quote,
                                 None, NOW).result() == 'UNVERIFIED_OR_INSUFFICIENT_EDGE'
            assert fake_broker.sent == []
            assert worker.submit(engine.on_decision, release, signals, entry_quote,
                                 edge(order), NOW).result() == 'ORDER_ACKNOWLEDGED_NOT_FILLED'
            assert engine.state['position'] == 0
            fake_broker.fill(price=entry_price)
            assert worker.submit(engine.poll, NOW).result() == 'ORDER_TERMINAL_RECONCILED'
            assert engine.state['position'] == new_position
            assert worker.submit(engine.manage, exit_quote, later).result() == 'ORDER_ACKNOWLEDGED_NOT_FILLED'
            fake_broker.fill(price=exit_price)
            assert worker.submit(engine.poll, later).result() == 'ORDER_TERMINAL_RECONCILED'
        assert [x['side'] for x in fake_broker.sent] == [side, 'SHORT' if side == 'LONG' else 'LONG']
        assert fake_broker.position == 0
        assert [r[0] for r in journal.db.execute('SELECT kind FROM audit WHERE kind = ?', (reason,))] == [reason]
    finally:
        journal.close()

    reopened = Journal(db_path)
    try:
        state = reopened.load()
        assert state['position'] == 0 and state['pending'] is None
        assert state['entries_today'] == 1
        assert isclose(state['day_pnl'], expected_pnl, abs_tol=1e-9)
    finally:
        reopened.close()
