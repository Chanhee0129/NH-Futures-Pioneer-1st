"""Empirical book-depth statistics from a recorded NH DEMO FB (5-level book) capture.

The capture is short (about five minutes on one afternoon), so every number derived here is an
ESTIMATE of depth, not a measurement of what a larger order would have paid.
"""
from pathlib import Path
import json

LEVELS = (1, 2, 3, 4, 5)
SIDES = {'BUY': 'ask', 'SELL': 'bid'}          # a buy consumes asks, a sell consumes bids


def snapshots(path, symbols):
    """{symbol: [{'BUY': [(ticks_from_best, qty)...], 'SELL': [...], 'spread_ticks': x}]} from FB rows."""
    out = {s: [] for s in symbols}
    ticks = symbols
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        row = json.loads(line)
        if row.get('api') != 'FB' or row.get('symbol') not in out:
            continue
        raw, tick = row['raw'], ticks[row['symbol']]
        snap = {}
        try:
            for side, name in SIDES.items():
                levels = [(float(raw['%s_pric_%d' % (name, k)]), int(float(raw['%s_qty_%d' % (name, k)]))) for k in LEVELS]
                levels = [(p, q) for p, q in levels if p > 0 and q > 0]
                if not levels:
                    raise ValueError('EMPTY_SIDE')
                best = levels[0][0]
                snap[side] = [(round(abs(p - best) / tick), q) for p, q in levels]
            snap['spread_ticks'] = round((float(raw['ask_pric_1']) - float(raw['bid_pric_1'])) / tick, 6)
        except (KeyError, ValueError):
            continue
        if snap['spread_ticks'] > 0:
            out[row['symbol']].append(snap)
    return out


def walk(levels, quantity):
    """(average extra ticks per contract versus the best price, contracts not covered by the 5 levels)."""
    left, cost = quantity, 0.0
    for distance, size in levels:
        take = min(left, size)
        cost += take * distance
        left -= take
        if not left:
            break
    if left:                                    # beyond the visible book: one tick past the last visible level
        cost += left * (levels[-1][0] + 1)
    return cost / quantity, left


def quantile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else None


def statistics(snaps, quantities=(1, 2, 3, 4, 5)):
    """Per side and quantity: P(best size >= q), P(q fits within one tick of best), depth-walk slippage."""
    out = {'snapshots': len(snaps), 'spread_ticks_mean': round(sum(s['spread_ticks'] for s in snaps) / len(snaps), 3) if snaps else None}
    for side in SIDES:
        per = {}
        for q in quantities:
            extra = [walk(s[side], q)[0] for s in snaps]
            per[str(q)] = {
                'p_best_size_ge_q': round(sum(1 for s in snaps if s[side][0][1] >= q) / len(snaps), 4),
                'p_fits_within_1_tick': round(sum(1 for s in snaps if sum(n for d, n in s[side] if d <= 1) >= q) / len(snaps), 4),
                'p_fits_in_5_levels': round(sum(1 for s in snaps if walk(s[side], q)[1] == 0) / len(snaps), 4),
                'extra_ticks_mean': round(sum(extra) / len(extra), 4),
                'extra_ticks_median': round(quantile(extra, 0.5), 4),
                'extra_ticks_p90': round(quantile(extra, 0.9), 4)}
        out[side] = per
        out[side + '_best_size_median'] = quantile([s[side][0][1] for s in snaps], 0.5)
    return out


def build(capture, instruments):
    """instruments: {root: {'symbol', 'tick'}} -> {root: statistics}."""
    snaps = snapshots(capture, {i['symbol']: i['tick'] for i in instruments.values()})
    return {root: statistics(snaps[i['symbol']]) for root, i in instruments.items()}


class SlipModel:
    """Slippage ticks per contract and side as a function of quantity.

    base is the backtest's 1-contract assumption (config costs.slippage_ticks); the extra is the
    depth-walk estimate, averaged over the buy and sell side. 'conservative' uses the 90th percentile
    plus one more tick.
    """

    def __init__(self, depth, base, mode='neutral'):
        self.depth, self.base, self.mode = depth, base, mode

    def extra(self, root, quantity):
        q = str(min(int(quantity), 5))
        d = self.depth[root]
        key = 'extra_ticks_mean' if self.mode == 'neutral' else 'extra_ticks_p90'
        value = (d['BUY'][q][key] + d['SELL'][q][key]) / 2
        return value + (1 if self.mode == 'conservative' and quantity > 1 else 0)

    def __call__(self, root, quantity):
        return self.base + (0 if quantity <= 1 else self.extra(root, quantity))

    def pass_probability(self, root, side, quantity):
        """P(best size >= quantity): the live entry check QUOTE_SIZE (execution/broker.py)."""
        return self.depth[root][side][str(min(int(quantity), 5))]['p_best_size_ge_q']
