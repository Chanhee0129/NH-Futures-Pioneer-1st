"""Read-only access to the recorded data: minute bars (history JSONL) and the quote capture.

Minute bars come through the existing loader so features are byte-for-byte the ones the
live engine and the earlier research used. The quote capture is the 300-second NH
websocket recording made for the bar-clock calibration: FB = book snapshots with five
levels of price/size on every change, FA = trades with the aggressor flag.
"""
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import hashlib
import json

from ..common import KST, UTC, load_config, parse_hm
from ..research import backtest


def load_bars(history, discovery, roots='MGC,MCL', config=None):
    """{root: {'inst', 'rows' (feature rows), 'days', 'report'}} exactly as research/backtest.py loads it."""
    config = config or load_config()
    args = SimpleNamespace(history=str(history), discovery=str(discovery), roots=roots)
    return backtest.load(args, config), config


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:              # binary read only
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def load_quotes(capture, symbol):
    """(book updates, trades) for one symbol from a capture.jsonl, in arrival order."""
    books, trades = [], []
    with open(capture, encoding='utf-8') as f:
        for line in f:
            if '"' + symbol + '"' not in line:
                continue
            r = json.loads(line)
            if r.get('symbol') != symbol or r.get('api') not in ('FB', 'FA'):
                continue
            at = datetime.fromisoformat(r['received_at'])
            raw = r['raw']
            if r['api'] == 'FB':
                try:
                    books.append({'t': at, 'bid': float(raw['bid_pric_1']), 'ask': float(raw['ask_pric_1']),
                                  'bid_qty': float(raw['bid_qty_1']), 'ask_qty': float(raw['ask_qty_1']),
                                  'bid_depth5': sum(float(raw['bid_qty_%d' % i]) for i in range(1, 6)),
                                  'ask_depth5': sum(float(raw['ask_qty_%d' % i]) for i in range(1, 6))})
                except (KeyError, ValueError):
                    continue
            else:
                try:
                    trades.append({'t': at, 'price': float(raw['last_pric']), 'qty': float(raw['exec_qty']),
                                   'side': {'+': 1, '-': -1}.get(raw.get('exec_div'), 0)})
                except (KeyError, ValueError):
                    continue
    return books, trades


def decision_bars(rows, days, config):
    """{day: [row indices]} of bars on which an entry may be decided (bar end in [start, entry cutoff))."""
    start, cutoff = parse_hm(config['window']['start']), parse_hm(config['window']['entry_cutoff'])
    out = {}
    for day, span in sorted(days.items()):
        out[day] = [i for i in span['window'] if start <= rows[i]['t'].astimezone(KST).time() < cutoff]
    return out


def forward_label(rows, i, horizon, flatten):
    """(direction label, log return, label end time) of bar i's close to the close `horizon` bars later.

    None when the path is not contiguous, leaves the session window, or the move is exactly zero.
    The label uses only bars after bar i; it is never an input feature.
    """
    j = i + horizon
    if j >= len(rows):
        return None
    if rows[j]['start'] - rows[i]['start'] != timedelta(minutes=horizon):
        return None                                          # a gap: no clean horizon
    if rows[j]['t'].astimezone(KST).time() > flatten or rows[j]['t'].astimezone(KST).date() != rows[i]['t'].astimezone(KST).date():
        return None
    move = rows[j]['close'] - rows[i]['close']
    if move == 0:
        return None
    from math import log
    return (1 if move > 0 else 0), log(rows[j]['close'] / rows[i]['close']), rows[j]['t']
