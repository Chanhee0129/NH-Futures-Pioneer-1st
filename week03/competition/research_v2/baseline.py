"""Regenerate the live H1 ledger from the recorded bars and check it against the stored research result.

The stored files are results/research_20261112/oos_trades_<root>_H1.jsonl (written by the first
research run and committed). If the regenerated walk-forward ledger is not identical trade for
trade, nothing else in research_v2 can be compared with the earlier numbers.
"""
import json
from pathlib import Path

from ..common import ROOT
from ..research import backtest, candidates_eval

KEYS = ('signal_bar_end', 'entry_time', 'exit_time', 'direction', 'entry', 'exit', 'reason', 'net_usd')


def h1_walk_forward(root, d, config, min_train):
    """(forced OOS trades by day, gated OOS trades by day, choices, OOS days) for the live H1 rule."""
    inst, rows, days = d['inst'], d['rows'], d['days']
    order = sorted(days)
    fill = backtest.Fill(config, root)
    exit_base = config['strategy']['exit']
    table = []
    for h_params, e_params in backtest.grid('H1'):
        exit_config = {**exit_base, **e_params}
        signals = backtest.generate(root, inst, rows, days, config, 'H1', h_params, exit_config)
        table.append({'h': h_params, 'e': e_params,
                      'per_day': {day: backtest.simulate_day(signals[day], rows, inst, config, fill, exit_config) for day in order}})
    forced, gated, choices = candidates_eval.walk_forward(table, order, min_train)
    oos_days = order[min_train:]
    by_day = lambda trades: {day: [t for t in trades if t['entry_time'][:10] == day.isoformat()] for day in oos_days}
    return by_day(forced), by_day(gated), choices, oos_days, forced


def h1_default(root, d, config):
    """Default-parameter H1: ({day: [(index, signal)]}, {day: [trades]}) on every recorded day."""
    inst, rows, days = d['inst'], d['rows'], d['days']
    exit_base = config['strategy']['exit']
    signals = backtest.generate(root, inst, rows, days, config, 'H1', {}, exit_base)
    fill = backtest.Fill(config, root)
    trades = {day: backtest.simulate_day(signals[day], rows, inst, config, fill, exit_base) for day in sorted(days)}
    return signals, trades


def compare_with_stored(root, regenerated, stored_dir=None):
    path = Path(stored_dir or ROOT / 'results' / 'research_20261112') / ('oos_trades_%s_H1.jsonl' % root)
    if not path.is_file():
        return {'status': 'STORED_LEDGER_MISSING', 'path': str(path)}
    stored = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    first = None
    for n, (a, b) in enumerate(zip(stored, regenerated)):
        if any(a[k] != b[k] for k in KEYS):
            first = {'index': n, 'stored': {k: a[k] for k in KEYS}, 'regenerated': {k: b[k] for k in KEYS}}
            break
    identical = first is None and len(stored) == len(regenerated)
    return {'status': 'IDENTICAL' if identical else 'DIFFERENT', 'stored_trades': len(stored), 'regenerated_trades': len(regenerated),
            'stored_net_usd': round(sum(t['net_usd'] for t in stored), 2),
            'regenerated_net_usd': round(sum(t['net_usd'] for t in regenerated), 2),
            'compared_fields': list(KEYS), 'first_difference': first, 'stored_file': path.name}
