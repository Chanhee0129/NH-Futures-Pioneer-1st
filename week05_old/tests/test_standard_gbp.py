"""표준 파운드의 명시적 선택과 계약 규모별 리스크를 외부 통신 없이 검사한다."""
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from week05_old import run, run_demo
from week05_old import models, risk
from week05_old.execution.nh import HOST, NHBroker
from week05_old.tests.fixtures import I, NOW, T, candidate, event, quote


@pytest.mark.parametrize('symbol,product,tick_value,multiplier', [
    ('M6BZ26', 'M6B', .625, 6250),
    ('6BZ26', '6B', 6.25, 62500),
])
def test_factory_uses_contract_specific_values(symbol, product, tick_value, multiplier):
    instrument = models.gbp_instrument(symbol, expiry='2026-12-14')
    assert instrument.symbol == symbol
    assert instrument.product == product
    assert instrument.tick == .0001
    assert instrument.tick_value == tick_value
    assert instrument.multiplier == multiplier
    assert instrument.expiry == '2026-12-14'


@pytest.mark.parametrize('symbol', ['MGCZ26', 'GBPUSD', '6BA26', '6BZ6', 'M6BZ2026'])
def test_factory_rejects_unrelated_or_malformed_symbols(symbol):
    with pytest.raises(ValueError):
        models.gbp_instrument(symbol)


def standard():
    return models.gbp_instrument('6BZ26', expiry='2026-12-14')


def account():
    return {'position': 0, 'pending': None, 'blocked': False, 'reconciled': True,
            'ownership_ok': True, 'day_pnl': 0., 'unrealized': 0., 'entries_today': 0}


def standard_check(c=None, *, explicit=True, limits=None):
    instrument = standard()
    return risk.check_entry(c or candidate(), event(), instrument,
                            replace(quote(), symbol=instrument.symbol), account(), None,
                            39.5, NOW, limits or risk.limits_for_instrument(instrument),
                            require_edge=False, allow_research_demo=True,
                            allow_standard_gbp=explicit)


def test_standard_profile_scales_money_limits_but_preserves_contract_controls():
    micro = risk.limits_for_instrument(I)
    standard_limits = risk.limits_for_instrument(standard())
    assert (micro.loss_per_trade, micro.loss_per_day, micro.max_notional) == (25, 75, 10000)
    assert (standard_limits.loss_per_trade, standard_limits.loss_per_day,
            standard_limits.max_notional) == (250, 750, 100000)
    assert standard_limits.max_contracts == micro.max_contracts == 1
    assert standard_limits.entries_per_day == micro.entries_per_day == 3
    assert standard_limits.max_spread_ticks == micro.max_spread_ticks == 3
    assert standard_limits.max_holding_minutes == micro.max_holding_minutes == 30


def test_standard_contract_requires_explicit_execution_path():
    assert standard_check(explicit=False) == 'UNVALIDATED_INSTRUMENT_RISK'
    assert standard_check() == 'PASS'


def test_standard_trade_loss_and_notional_guards_still_apply():
    assert standard_check(replace(candidate(), stop_ticks=40, target_ticks=100)) == 'TRADE_LOSS_LIMIT'
    limits = replace(risk.limits_for_instrument(standard()), max_notional=60000)
    assert standard_check(limits=limits) == 'NOTIONAL_LIMIT'


def demo_config(symbol='6BZ26'):
    return {'environment': 'DEMO', 'host': HOST, 'symbol': symbol,
            'expiry_date': '2026-12-14', 'commission_per_side_usd': None}


def test_research_admission_and_broker_accept_explicit_standard_without_transport():
    config = demo_config()
    assert run_demo.research_admission(config) == []
    client = Mock()
    broker = NHBroker(client, config, research_demo=True, explicit_cli_approval=True)
    assert broker.write_guard() is None
    client.call.assert_not_called()
    client.session.post.assert_not_called()
    with pytest.raises(ValueError):
        NHBroker(client, config, research_demo=True).write_guard()


@pytest.mark.parametrize('environment,host', [('REAL', HOST), ('DEMO', 'https://api.futures.co.kr')])
def test_standard_research_preserves_real_account_rejection(environment, host):
    config = {**demo_config(), 'environment': environment, 'host': host}
    assert 'NON_DEMO_BLOCKED' in run_demo.research_admission(config)
    client = Mock()
    with pytest.raises(ValueError, match='NON_DEMO'):
        NHBroker(client, config, research_demo=True, explicit_cli_approval=True).write_guard()
    client.call.assert_not_called()
    client.session.post.assert_not_called()


def test_cli_standard_selection_changes_runtime_config_without_authentication(monkeypatch):
    seen = {}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return T - timedelta(minutes=10)

    async def start(event_arg, config, args):
        seen.update(symbol=config['symbol'], signal_symbol=args.signal_symbol,
                    demo_orders=args.demo_orders)

    client = Mock()
    monkeypatch.setattr(run, 'datetime', Clock)
    monkeypatch.setattr(run, 'start', start)
    monkeypatch.setattr(run_demo, 'DemoClient', client)
    run.main(['--demo-orders', '--symbol', '6BZ26', '--signal-symbol', '6BZ26',
              '--event-time', '16:00'])
    assert seen == {'symbol': '6BZ26', 'signal_symbol': '6BZ26', 'demo_orders': True}
    client.assert_not_called()
