"""Offline regression for the KST-window walk-forward backtest (no network)."""
from datetime import datetime, timedelta
import math

import pytest

from week04.overseas.market import KST
from week04.overseas.window_backtest import Variant, simulate_day, summarize, leg_pnl, friction_usd
from opportunity.models import EngineConfig, Instrument


def config(**kw):
    return EngineConfig(naver=Instrument('M2KZ26', 'Micro Russell', 5, .1, 2, 30, '2026-12', '2026-12-18'),
                        index=Instrument('MYMZ26', 'Micro Dow', .5, 1, 2, 30, '2026-12', '2026-12-18'),
                        max_gross_notional=100000000/1343.3, entry_start='15:00', entry_cutoff='17:25',
                        flatten_time='17:55', max_holding_seconds=1800, candidate_ttl_seconds=90, **kw)


def synthetic_day(day='2026-11-11', bars=270, excursion_at=150, amplitude=.004):
    start = datetime(2026, 11, 11, 13, 30, tzinfo=KST)
    rows = []
    for i in range(bars):
        end = start+timedelta(minutes=i+1)
        market = .002*math.sin(i*.37)
        resid = .0004*math.sin(i*.9)
        d = abs(i-excursion_at)
        if d <= 6:
            resid += amplitude*(1-d/7)
        a = round((2850*(1+.9*market+resid))/.1)*.1
        b = round(52500*(1+market))
        rows.append(({'symbol': 'M2KZ26', 'bar_end': end.isoformat(), 'close': a, 'volume': 20, 'exchange_session': day},
                     {'symbol': 'MYMZ26', 'bar_end': end.isoformat(), 'close': float(b), 'volume': 20, 'exchange_session': day}))
    return rows


def test_pnl_and_friction_arithmetic():
    assert leg_pnl('SHORT_SPREAD', 2, 1, (2850.0, 52500.0), (2849.0, 52500.0), 5, .5) == pytest.approx(10.0)
    assert leg_pnl('LONG_SPREAD', 2, 1, (2850.0, 52500.0), (2849.0, 52500.0), 5, .5) == pytest.approx(-10.0)
    assert friction_usd([(2, .5), (1, .5)]) == pytest.approx(3.0)


def test_walk_forward_day_trades_mean_reversion_and_records_gates():
    cfg = config()
    v = [Variant('MR_quant_only', strategy='MR'), Variant('MR_no_cost_filter', strategy='MR', cost_filter=False),
         Variant('MOM_relative', strategy='MOM')]
    stats = simulate_day('2026-11-11', synthetic_day(), cfg, v, (.5, .5))
    assert stats['z_observations'] > 100 and stats['entry_band_bars'] > 0
    mr = v[1]
    assert mr.gates['signal'] >= 1 and mr.trades, mr.gates
    t = mr.trades[0]
    assert t['exit_time'] > t['entry_time'] and t['hold_seconds'] >= 60
    assert t['fees_usd'] == 2*2*(t['qa']+t['qb']) and t['net_usd'] == pytest.approx(t['gross_usd']-t['fees_usd'], abs=.01)
    s = summarize(mr.trades)
    assert s['trades'] == len(mr.trades) and 'max_drawdown_usd' in s and 'forced_flatten_pnl_usd' in s


def test_entries_only_inside_window_and_fill_is_next_bar():
    cfg = config()
    v = [Variant('MR_no_cost_filter', strategy='MR', cost_filter=False)]
    simulate_day('2026-11-11', synthetic_day(excursion_at=60), cfg, v, (.5, .5))   # excursion at ~14:30, before 15:00
    assert not v[0].trades and v[0].gates.get('outside_entry_window', 0) >= 1
    v = [Variant('MR_no_cost_filter', strategy='MR', cost_filter=False)]
    simulate_day('2026-11-11', synthetic_day(excursion_at=150), cfg, v, (.5, .5))
    for t in v[0].trades:
        assert datetime.fromisoformat(t['entry_time']) >= datetime(2026, 11, 11, 15, 0, tzinfo=KST)
        assert datetime.fromisoformat(t['exit_time']) <= datetime(2026, 11, 11, 17, 56, tzinfo=KST)


def test_reviewer_veto_moves_trade_to_skipped():
    cfg = config()
    calls = []
    def veto(engine, row, sig, metrics, now):
        calls.append(now); return {'decision': 'REJECT', 'reason': 'fixture veto'}
    v = [Variant('MR_quant_llm_veto', strategy='MR', cost_filter=False, reviewer=veto)]
    simulate_day('2026-11-11', synthetic_day(), cfg, v, (.5, .5))
    assert calls and not v[0].trades and v[0].skipped and v[0].llm['REJECT'] == len(calls)
    assert all(t['llm']['decision'] == 'REJECT' for t in v[0].skipped)
