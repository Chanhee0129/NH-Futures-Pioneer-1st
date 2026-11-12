"""Model A: order-flow imbalance (OFI) and quote imbalance (QI).

What the recorded data allows, stated before any number:

* The 22/17-day minute history contains OHLCV only. There are no historical quotes, so
  OFI and QI over those days are UNAVAILABLE and are not estimated from bars.
* One quote log exists: the 2026-11-12 websocket capture (about 300 s) with five-level
  book snapshots on every change (FB) and trades with the aggressor flag (FA). On that
  window OFI (from best bid/ask price and size CHANGES, Cont-Kukanov-Stoikov 2014),
  QI (from L1 sizes only) and signed trade volume can be computed and are reported as
  DESCRIPTIVE statistics. Five minutes of one session cannot validate a forecast.
* A bar-volume proxy (bulk volume classification) is evaluated separately in models.py
  and is always labelled as a proxy, never as OFI.
"""
from datetime import timedelta
from math import sqrt

import numpy as np

from . import data


def ofi_events(books):
    """Per-update OFI contributions from consecutive best quotes."""
    out = []
    for prev, cur in zip(books, books[1:]):
        e = 0.0
        if cur['bid'] >= prev['bid']:
            e += cur['bid_qty']
        if cur['bid'] <= prev['bid']:
            e -= prev['bid_qty']
        if cur['ask'] <= prev['ask']:
            e -= cur['ask_qty']
        if cur['ask'] >= prev['ask']:
            e += prev['ask_qty']
        out.append((cur['t'], e))
    return out


def quote_imbalance(book, depth=False):
    b, a = (book['bid_depth5'], book['ask_depth5']) if depth else (book['bid_qty'], book['ask_qty'])
    return (b - a) / (b + a) if b + a else 0.0


def buckets(books, trades, tick, seconds=10):
    """Fixed-width buckets: OFI sum, signed trade volume, end-of-bucket QI, and mid change in ticks."""
    if len(books) < 2:
        return []
    events = ofi_events(books)
    start = books[0]['t']
    width = timedelta(seconds=seconds)
    count = int((books[-1]['t'] - start) / width)
    rows = []
    for k in range(count):
        lo, hi = start + k * width, start + (k + 1) * width
        inside = [b for b in books if lo <= b['t'] < hi]
        before = [b for b in books if b['t'] < hi]
        if not before:
            continue
        last = before[-1]
        first = [b for b in books if b['t'] < lo]
        open_mid = (first[-1]['bid'] + first[-1]['ask']) / 2 if first else (books[0]['bid'] + books[0]['ask']) / 2
        close_mid = (last['bid'] + last['ask']) / 2
        rows.append({'start': lo, 'updates': len(inside), 'ofi': sum(e for t, e in events if lo <= t < hi),
                     'signed_trade_volume': sum(t['qty'] * t['side'] for t in trades if lo <= t['t'] < hi),
                     'qi_l1': quote_imbalance(last), 'qi_depth5': quote_imbalance(last, depth=True),
                     'mid_change_ticks': (close_mid - open_mid) / tick})
    return rows


def _corr(x, y):
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    n = len(x)
    if n < 5 or x.std() == 0 or y.std() == 0:
        return {'n': n, 'corr': None, 't': None}
    r = float(np.corrcoef(x, y)[0, 1])
    return {'n': n, 'corr': round(r, 3), 't': round(r * sqrt((n - 2) / max(1e-12, 1 - r * r)), 2)}


def analyze(capture, instruments, seconds=10):
    out = {}
    for root, inst in instruments.items():
        books, trades = data.load_quotes(capture, inst['symbol'])
        if len(books) < 50:
            out[root] = {'ofi_status': 'UNAVAILABLE', 'reason': 'no usable book-change log for %s' % inst['symbol'], 'book_updates': len(books)}
            continue
        rows = buckets(books, trades, inst['tick'], seconds)
        span = (books[-1]['t'] - books[0]['t']).total_seconds()
        ofi = [r['ofi'] for r in rows]
        change = [r['mid_change_ticks'] for r in rows]
        out[root] = {
            'symbol': inst['symbol'], 'log_start': books[0]['t'].isoformat(), 'log_end': books[-1]['t'].isoformat(),
            'log_seconds': round(span, 1), 'book_updates': len(books), 'trades': len(trades), 'bucket_seconds': seconds, 'buckets': len(rows),
            'spread_ticks_median': float(np.median([(b['ask'] - b['bid']) / inst['tick'] for b in books])),
            'l1_size_median': {'bid': float(np.median([b['bid_qty'] for b in books])), 'ask': float(np.median([b['ask_qty'] for b in books]))},
            'descriptive_only': {
                'ofi_vs_same_bucket_mid_change': _corr(ofi, change),
                'ofi_vs_next_bucket_mid_change': _corr(ofi[:-1], change[1:]),
                'qi_l1_vs_next_bucket_mid_change': _corr([r['qi_l1'] for r in rows][:-1], change[1:]),
                'qi_depth5_vs_next_bucket_mid_change': _corr([r['qi_depth5'] for r in rows][:-1], change[1:]),
                'signed_trade_volume_vs_next_bucket_mid_change': _corr([r['signed_trade_volume'] for r in rows][:-1], change[1:]),
                'warning': 'one %.0f-second window, in-sample, overlapping microstructure effects; not a forecast test' % span},
            'ofi_status': 'COMPUTED_ON_CAPTURE_ONLY',
            'qi_status': 'COMPUTED_ON_CAPTURE_ONLY (L1 sizes; five-level depth also present)',
            'predictive_validation': 'UNAVAILABLE',
            'predictive_validation_reason': 'no quote history for the 15-18 KST research days; %.0f s of quotes on one day cannot support a '
                                            'walk-forward, a purge/embargo split or a trading-day bootstrap' % span,
            'what_would_make_it_testable': 'record FB/FA for whole 15:00-18:00 sessions on >= 20 trading days (the running loop does not persist quotes)'}
    return out
