"""Shared pieces: causal feature vectors, model signals in the live signal format, cost-identical simulation.

Every strategy in research_v2 is simulated by the SAME function as the live H1 research
(research/backtest.py: simulate_day), so fees, half-spread, slippage, the single position,
cooldown, 17:50 entry cutoff, 17:55 flatten, loss limit and daily trade cap are identical.
"""
from math import ceil, erf, log, sqrt

import numpy as np

from ..common import KST, parse_hm
from ..research import backtest
from ..strategy.hypotheses import LONG, SHORT
from . import stats

FEATURES = ('ret1_z', 'ret5_z', 'ret15_z', 'ema_gap_atr', 'rsi_c', 'macd_hist_atr', 'vwap_dist_atr', 'range_pos_c', 'vol_q_c',
            'log_rv5_60', 'log_rv15_60', 'trend5m_atr', 'brk_hi_atr', 'brk_lo_atr', 'bvc_imb5', 'tod')


def bvc_imbalance(rows, window=5):
    """Bulk-volume-classification proxy per bar: signed volume share over the last `window` bars.

    A bar's buy fraction is Phi(ret1 / rv15). This is a BAR-VOLUME PROXY, not order-flow imbalance:
    no quote changes are involved. Uses only bars up to and including the current one.
    """
    out, signed, volume = [], [], []
    for f in rows:
        if f['ret1'] is None or not f['rv15']:
            signed.append(0.0)
        else:
            z = f['ret1'] / f['rv15']
            signed.append(f['volume'] * (2 * (0.5 * (1 + erf(z / sqrt(2)))) - 1))
        volume.append(f['volume'])
        v = sum(volume[-window:])
        out.append(sum(signed[-window:]) / v if v else 0.0)
    return out


def efficiency_ratio(rows, window=15):
    """Kaufman efficiency ratio of closes over the last `window` bars (1 = straight line, 0 = pure noise)."""
    out = []
    closes = [f['close'] for f in rows]
    for i in range(len(rows)):
        if i < window:
            out.append(None)
            continue
        path = sum(abs(closes[j] - closes[j - 1]) for j in range(i - window + 1, i + 1))
        out.append(abs(closes[i] - closes[i - window]) / path if path else 0.0)
    return out


def feature_vector(f, bvc):
    """Causal feature vector of one completed bar, or None when an input is missing."""
    if not f['ready'] or f['vol_q'] is None or f['ema21_5m'] is None or not f['rv60'] or not f['rv15'] or not f['rv5'] or not f['atr']:
        return None
    if f['hh30'] is None or f['ret15'] is None or f['rsi'] is None:
        return None
    local = f['t'].astimezone(KST)
    clip = lambda v, m=10.0: max(-m, min(m, v))
    return [clip(f['ret1'] / f['rv15']), clip(f['ret5'] / (f['rv15'] * sqrt(5))), clip(f['ret15'] / (f['rv15'] * sqrt(15))),
            clip(f['ema_gap_atr']), (f['rsi'] - 50) / 50, clip(f['macd_hist'] / f['atr']), clip(f['vwap_dist_atr']),
            f['range_pos'] - 0.5, f['vol_q'] - 0.5, clip(log(f['rv5'] / f['rv60']), 5), clip(log(f['rv15'] / f['rv60']), 5),
            clip((f['ema9_5m'] - f['ema21_5m']) / f['atr']), clip((f['close'] - f['hh30']) / f['atr']),
            clip((f['close'] - f['ll30']) / f['atr']), bvc, ((local.hour - 15) * 60 + local.minute) / 170]


def model_signal(root, inst, f, direction, name, variant, config, *, stop_atr=2.5):
    """A model decision in the live signal format: protective ATR stop, no price target (time exit)."""
    exit_cfg = config['strategy']['exit']
    ticks = min(max(ceil(stop_atr * f['atr'] / inst['tick'] - 1e-9), exit_cfg['min_stop_ticks']), exit_cfg['max_stop_ticks'])
    return {'signal_id': '%s-%s-%s' % (root, f['t'].strftime('%Y%m%dT%H%M'), name), 'root': root, 'symbol': inst['symbol'],
            'hypothesis': name, 'variant': variant, 'decision': direction, 'direction': direction, 'bar_end': f['t'],
            'reference_price': f['close'], 'atr': f['atr'], 'weight': 1.0,
            'plan': {'risk_ticks': ticks, 'target_ticks': 10 * ticks}}


def horizon_exit(config, minutes):
    """Exit set for fixed-horizon models: leave after `minutes`, protective stop only, no trailing."""
    return {**config['strategy']['exit'], 'max_holding_seconds': minutes * 60, 'trail_after_r': 99}


def round_trip_cost(config, root, inst):
    fill = backtest.Fill(config, root)
    return (fill.spread + 2 * fill.slip) * inst['tick_value'] + 2 * fill.fee


def simulate(signals_by_day, rows, inst, config, root, exit_config, days):
    """{day: [trades]} for time-ordered (index, signal) lists, with the live position rules and costs."""
    fill = backtest.Fill(config, root)
    return {day: backtest.simulate_day(sorted(signals_by_day.get(day, []), key=lambda x: x[0]), rows, inst, config, fill, exit_config)
            for day in days}


def standalone_outcome(i, signal, rows, inst, config, root, exit_config):
    """Net P&L of one signal traded on its own (no position overlap), or None if it could not be filled."""
    trades = backtest.simulate_day([(i, signal)], rows, inst, config, backtest.Fill(config, root), exit_config)
    return trades[0] if trades else None


def summarize(trades_by_day, days, baseline_by_day=None):
    """Trading metrics on a fixed set of evaluation days, with trading-day bootstrap intervals."""
    days = sorted(days)
    nets = {d: [t['net_usd'] for t in trades_by_day.get(d, [])] for d in days}
    flat = [x for d in days for x in nets[d]]
    n = len(flat)
    mean, ci = stats.mean_ci(flat)
    out = {'days': len(days), 'trades': n, 'trades_per_day': round(n / len(days), 2) if days else None,
           'win_rate': round(sum(1 for x in flat if x > 0) / n, 4) if n else None,
           'mean_net_usd': mean, 'ci95_per_trade_normal': ci, 'net_usd': round(sum(flat), 2),
           'max_drawdown_usd': stats.max_drawdown(flat),
           'gross_usd': round(sum(t['gross_usd'] for d in days for t in trades_by_day.get(d, [])), 2),
           'ci95_total_net_day_bootstrap': stats.day_bootstrap(nets, stats.total),
           'ci95_per_trade_day_bootstrap': stats.day_bootstrap(nets, stats.per_trade) if n else None,
           'long': _side(trades_by_day, days, LONG), 'short': _side(trades_by_day, days, SHORT)}
    low = out['ci95_total_net_day_bootstrap']
    out['better_than_H0'] = bool(n and low and low[0] > 0)       # H0 = no trade = 0 USD
    out['equals_H0_no_trades'] = n == 0
    if baseline_by_day is not None:
        diff = {d: [sum(nets[d]) - sum(t['net_usd'] for t in baseline_by_day.get(d, []))] for d in days}
        interval = stats.day_bootstrap(diff, stats.total)
        out['net_minus_H1_usd'] = round(sum(v[0] for v in diff.values()), 2)
        out['ci95_net_minus_H1_day_bootstrap'] = interval
        # a strategy that never trades is H0, not an improvement of the model over H1
        out['better_than_H1'] = bool(n and interval and interval[0] > 0)
        out['H0_better_than_H1'] = bool(n == 0 and interval and interval[0] > 0)
    return out


def _side(trades_by_day, days, direction):
    nets = [t['net_usd'] for d in days for t in trades_by_day.get(d, []) if t['direction'] == direction]
    return {'trades': len(nets), 'net_usd': round(sum(nets), 2)}


def accuracy_ci(correct_by_day):
    """Day-bootstrap interval of pooled accuracy from {day: [0/1, ...]}."""
    pooled = lambda lists: (float(np.mean([x for v in lists for x in v])) if any(lists) else None)
    return stats.day_bootstrap(correct_by_day, pooled)
