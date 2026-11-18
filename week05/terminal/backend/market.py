"""Market data normalization and display candles built from real NH FA/FB messages.

Input: lines of `runtime/market_ticks.jsonl` written by `week05.live_cpi.market`
(raw NH WebSocket bodies + collector receive time). Nothing is interpolated:
minutes without an accepted trade simply have no candle.
"""
from __future__ import annotations

from collections import Counter, deque
from datetime import datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from .util import UTC, iso, now, parse_ts

SCHEMA_VERSION = 1
SYMBOLS = ('M6BZ26', '6BZ26')
TICK_SIZE = {'M6BZ26': 0.0001, '6BZ26': 0.0001, 'MGCZ26': 0.1}
CT = ZoneInfo('America/Chicago')
STALE_SECONDS = 10.0


def _f(value):
    if value in (None, ''):
        return None
    try:
        return float(str(value).replace('+', ''))
    except ValueError:
        return None


def cme_fx_session(t: datetime) -> str:
    """CME Globex FX hours: Sun 17:00 CT – Fri 16:00 CT, daily break 16:00–17:00 CT.
    Exchange holidays are NOT modelled; a holiday shows as STALE, not MARKET_CLOSED."""
    c = t.astimezone(CT)
    wd = c.weekday()
    if wd == 5 or (wd == 6 and c.hour < 17) or (wd == 4 and c.hour >= 16):
        return 'MARKET_CLOSED'
    if c.hour == 16:
        return 'MARKET_CLOSED'
    return 'OPEN'


def normalize(rec: dict, processed_at: datetime) -> dict | None:
    channel, symbol, body = rec.get('channel'), rec.get('symbol'), rec.get('body') or {}
    if channel not in ('FA', 'FB') or not symbol:
        return None
    received = parse_ts(rec.get('received_at'))
    source = parse_ts(rec.get('source_at'))
    if channel == 'FA':
        uid = f"FA:{symbol}:{body.get('ko_trd_dt')}{body.get('ko_exec_tm')}:{body.get('cum_trd_qty')}"
        price = {'bid': _f(body.get('bid_best_pric')), 'ask': _f(body.get('ask_best_pric')),
                 'last': _f(body.get('last_pric')), 'bid_size': _f(body.get('bid_qty')),
                 'ask_size': _f(body.get('ask_qty')), 'volume': _f(body.get('exec_qty')),
                 'cum_volume': _f(body.get('cum_trd_qty'))}
        seq = body.get('seq_no')
    else:
        uid = f"FB:{symbol}:{rec.get('received_at')}"
        price = {'bid': _f(body.get('bid_pric_1')), 'ask': _f(body.get('ask_pric_1')), 'last': None,
                 'bid_size': _f(body.get('bid_qty_1')), 'ask_size': _f(body.get('ask_qty_1')),
                 'volume': None, 'cum_volume': None,
                 'depth': [{'bid': _f(body.get(f'bid_pric_{i}')), 'bid_size': _f(body.get(f'bid_qty_{i}')),
                            'ask': _f(body.get(f'ask_pric_{i}')), 'ask_size': _f(body.get(f'ask_qty_{i}'))}
                           for i in range(1, 6)]}
        seq = None
    return {
        'event_id': uid, 'event_type': 'TRADE' if channel == 'FA' else 'QUOTE', 'instrument': symbol,
        'exchange': 'CME', 'event_time_utc': iso(source), 'received_at_utc': iso(received),
        'processed_at_utc': iso(processed_at), 'source': f'NH_WS_{channel}', 'sequence_number': seq,
        'schema_version': SCHEMA_VERSION,
        # NH sends exchange local time-of-day (exch_tm) without a date; kept raw, not converted.
        'exchange_timestamp': None, 'exchange_time_raw': body.get('exch_tm'),
        'receive_timestamp': iso(received), 'clock_basis': rec.get('clock_basis'),
        'source_age_ms': rec.get('latency_ms'),
        'flags': {'duplicate': bool(rec.get('duplicate')), 'out_of_order': bool(rec.get('out_of_order')),
                  'accepted': bool(rec.get('accepted', True)), 'volume_gap': bool(rec.get('volume_gap', False))},
        **price,
    }


class MarketBook:
    def __init__(self, keep_minutes: int = 24 * 60):
        self.quotes: dict[str, dict] = {}
        self.trades: dict[str, dict] = {}
        self.candles: dict[str, dict[int, dict]] = {s: {} for s in SYMBOLS}
        self.quote_minutes: dict[str, dict[int, dict]] = {s: {} for s in SYMBOLS}
        self.engine_bars: dict[tuple[str, int], dict] = {}
        self.invalidated: set[tuple[str, int]] = set()
        self.ages: dict[str, deque] = {s: deque(maxlen=600) for s in SYMBOLS}
        self.proc_ms: deque = deque(maxlen=600)
        self.counts: Counter = Counter()
        self.recent_uids: deque = deque(maxlen=20000)
        self.recent_set: set = set()
        self.last_received: datetime | None = None
        self.last_received_by_symbol: dict[str, datetime] = {}
        self.keep_minutes = keep_minutes

    def _seen(self, uid: str) -> bool:
        if uid in self.recent_set:
            return True
        if len(self.recent_uids) == self.recent_uids.maxlen:
            self.recent_set.discard(self.recent_uids[0])
        self.recent_uids.append(uid)
        self.recent_set.add(uid)
        return False

    def ingest(self, rec: dict, processed_at: datetime | None = None) -> tuple[dict | None, dict | None]:
        """Returns (normalized tick or None if dropped, updated candle or None)."""
        processed_at = processed_at or now()
        try:
            tick = normalize(rec, processed_at)
        except (ValueError, TypeError):
            self.counts['malformed'] += 1
            return None, None
        if tick is None:
            self.counts['ignored_channel'] += 1
            return None, None
        sym = tick['instrument']
        if sym not in self.candles:
            self.candles[sym] = {}
            self.quote_minutes[sym] = {}
            self.ages[sym] = deque(maxlen=600)
        if tick['flags']['duplicate'] or self._seen(tick['event_id']):
            self.counts['duplicate_dropped'] += 1
            return None, None
        received = parse_ts(tick['received_at_utc'])
        if self.last_received is None or received > self.last_received:
            self.last_received = received
        self.last_received_by_symbol[sym] = max(received, self.last_received_by_symbol.get(sym, received))
        if tick['source_age_ms'] is not None:
            self.ages[sym].append(float(tick['source_age_ms']))
        self.proc_ms.append((processed_at - received).total_seconds() * 1000)
        self.counts[f"{sym}_{tick['event_type']}"] += 1
        candle = None
        if tick['event_type'] == 'QUOTE':
            if tick['bid'] is not None and tick['ask'] is not None:
                prev = self.quotes.get(sym)
                if prev is None or tick['received_at_utc'] >= prev['received_at_utc']:
                    self.quotes[sym] = tick
                    # last observed top-of-book per minute (by collector receive time); no interpolation
                    minute = int(received.replace(second=0, microsecond=0).timestamp())
                    self.quote_minutes[sym][minute] = {'time': minute, 'bid': tick['bid'], 'ask': tick['ask'],
                                                       'mid': round((tick['bid'] + tick['ask']) / 2, 6)}
        else:
            prev = self.trades.get(sym)
            if prev is None or (tick['event_time_utc'] or '') >= (prev['event_time_utc'] or ''):
                self.trades[sym] = tick
            if not tick['flags']['accepted'] or tick['flags']['out_of_order']:
                self.counts['trade_excluded_from_candles'] += 1
            elif tick['last'] is not None and tick['event_time_utc']:
                candle = self._candle_update(sym, tick)
        return tick, candle

    def _candle_update(self, sym: str, tick: dict) -> dict:
        t = parse_ts(tick['event_time_utc'])
        minute = int(t.replace(second=0, microsecond=0).timestamp())
        price, vol = tick['last'], tick['volume'] or 0.0
        c = self.candles[sym].get(minute)
        if c is None:
            c = {'time': minute, 'open': price, 'high': price, 'low': price, 'close': price, 'volume': 0.0,
                 'trades': 0, 'last_event_time': tick['event_time_utc'], 'source': 'NH_WS_FA_TICK_AGGREGATION'}
            self.candles[sym][minute] = c
            cutoff = minute - self.keep_minutes * 60
            for k in [k for k in self.candles[sym] if k < cutoff]:
                del self.candles[sym][k]
        c['high'] = max(c['high'], price)
        c['low'] = min(c['low'], price)
        if tick['event_time_utc'] >= c['last_event_time']:
            c['close'] = price
            c['last_event_time'] = tick['event_time_utc']
        c['volume'] += vol
        c['trades'] += 1
        return self.decorate(sym, c)

    def decorate(self, sym: str, c: dict) -> dict:
        key = (sym, c['time'])
        out = dict(c, instrument=sym, interval='1m')
        eb = self.engine_bars.get(key)
        out['engine_confirmed'] = eb is not None
        out['engine_invalidated'] = key in self.invalidated
        if eb is not None:
            out['engine_bar'] = {k: eb.get(k) for k in ('open', 'high', 'low', 'close', 'volume', 'source', 'available_at')}
        return out

    def on_engine_bar(self, bar: dict):
        start = parse_ts(bar['start'])
        self.engine_bars[(bar['symbol'], int(start.timestamp()))] = bar

    def on_invalidated(self, rec: dict):
        start = parse_ts(rec['start'])
        self.invalidated.add((rec['symbol'], int(start.timestamp())))

    def candles_for(self, sym: str, interval_min: int = 1, until: datetime | None = None, limit: int = 1500) -> list[dict]:
        rows = []
        merged = {k: v for k, v in self.candles.get(sym, {}).items()}
        # Engine-confirmed bars (e.g. REST-sourced) fill minutes the tick stream did not see.
        for (s, minute), eb in self.engine_bars.items():
            if s == sym and minute not in merged:
                merged[minute] = {'time': minute, 'open': eb['open'], 'high': eb['high'], 'low': eb['low'],
                                  'close': eb['close'], 'volume': eb.get('volume') or 0.0, 'trades': None,
                                  'last_event_time': None, 'source': eb.get('source', 'ENGINE_COMPLETED_BAR')}
        for minute in sorted(merged):
            if until is not None and minute + 60 > until.timestamp():
                continue  # replay: only minutes fully closed before t
            rows.append(self.decorate(sym, merged[minute]))
        if interval_min > 1:
            rows = resample(rows, interval_min)
        return rows[-limit:]

    def quote_line(self, sym: str, until: datetime | None = None, limit: int = 1500) -> list[dict]:
        rows = [v for k, v in sorted(self.quote_minutes.get(sym, {}).items())
                if until is None or k + 60 <= until.timestamp()]
        return rows[-limit:]

    def latency(self) -> dict:
        out = {}
        for sym, vals in self.ages.items():
            v = sorted(vals)
            out[sym] = None if not v else {
                'n': len(v), 'p50_ms': round(median(v), 1), 'p95_ms': round(v[int(0.95 * (len(v) - 1))], 1),
                'max_ms': round(v[-1], 1),
                'definition': 'collector receive time minus NH source time (1-second resolution); '
                              'not a pure exchange->backend network latency'}
        p = sorted(self.proc_ms)
        out['backend_processing'] = None if not p else {
            'n': len(p), 'p50_ms': round(median(p), 1), 'p95_ms': round(p[int(0.95 * (len(p) - 1))], 1),
            'definition': 'terminal processing time minus collector receive time (includes file-tail polling interval)'}
        return out

    def feed_status(self, at: datetime, collector_alive: bool | None, snapshot_only: bool) -> dict:
        session = cme_fx_session(at)
        age = (at - self.last_received).total_seconds() if self.last_received else None
        if snapshot_only:
            status = 'SNAPSHOT'
        elif self.last_received is None:
            status = 'NO_DATA'
        elif collector_alive is False:
            status = 'DISCONNECTED'
        elif session == 'MARKET_CLOSED':
            status = 'MARKET_CLOSED'
        elif age is not None and age > STALE_SECONDS:
            status = 'STALE'
        else:
            status = 'LIVE'
        per_symbol = {}
        for sym in self.candles:
            last = self.last_received_by_symbol.get(sym)
            q = self.quotes.get(sym)
            qa = (at - parse_ts(q['received_at_utc'])).total_seconds() if q else None
            per_symbol[sym] = {'last_message_at': iso(last),
                               'age_s': round((at - last).total_seconds(), 1) if last else None,
                               'quote_age_s': round(qa, 1) if qa is not None else None,
                               'quote_fresh': qa is not None and qa <= 3.0}
        return {'status': status, 'session': session, 'last_market_message_at': iso(self.last_received),
                'age_s': round(age, 1) if age is not None else None, 'stale_after_s': STALE_SECONDS,
                'symbols': per_symbol}


def resample(rows: list[dict], interval_min: int) -> list[dict]:
    out: dict[int, dict] = {}
    step = interval_min * 60
    for r in rows:
        k = r['time'] - r['time'] % step
        c = out.get(k)
        if c is None:
            out[k] = dict(r, time=k, interval=f'{interval_min}m', minutes=1,
                          engine_confirmed=r.get('engine_confirmed', False))
            out[k].pop('engine_bar', None)
        else:
            c['high'] = max(c['high'], r['high'])
            c['low'] = min(c['low'], r['low'])
            c['close'] = r['close']
            c['volume'] = (c['volume'] or 0) + (r['volume'] or 0)
            c['minutes'] += 1
            c['engine_confirmed'] = c['engine_confirmed'] and r.get('engine_confirmed', False)
            c['engine_invalidated'] = c.get('engine_invalidated') or r.get('engine_invalidated')
    return [out[k] for k in sorted(out)]


def bars_to_candles(bars: list[dict], sym: str) -> list[dict]:
    """Historical engine/dataset bars -> chart candles (no interpolation)."""
    out = []
    for b in bars:
        if b.get('symbol') != sym:
            continue
        t = int(parse_ts(b['start']).timestamp())
        out.append({'time': t, 'open': b['open'], 'high': b['high'], 'low': b['low'], 'close': b['close'],
                    'volume': b.get('volume') or 0.0, 'instrument': sym, 'interval': '1m',
                    'source': b.get('source'), 'available_at': b.get('available_at'),
                    'label_verified': b.get('label_verified'), 'synthetic': bool(b.get('synthetic'))})
    out.sort(key=lambda c: c['time'])
    return out


def minute_floor(t: datetime) -> datetime:
    return t.replace(second=0, microsecond=0, tzinfo=t.tzinfo or UTC)


__all__ = ['MarketBook', 'normalize', 'cme_fx_session', 'resample', 'bars_to_candles', 'SYMBOLS', 'TICK_SIZE',
           'timedelta']
