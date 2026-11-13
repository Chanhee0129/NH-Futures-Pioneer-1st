"""Read the Gamma recorder output (research/gamma_collector.py) without ever writing to it.

Every observation keeps the market id, the receipt time at our side (the time we actually knew it),
the YES probability, best bid/ask, spread, liquidity, 24h volume and Gamma's own updatedAt.
Probability changes are computed only between two REAL observations; when no observation exists
at the start of a window the change is None and no signal can be made from it. Gamma's own
1h/24h change fields are never used as a minute history.
"""
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import time

UTC = timezone.utc


class GammaReader:
    FUTURE_TOLERANCE = timedelta(seconds=5)

    def __init__(self, folder, *, tolerance_seconds=90, clock=None):
        self.folder = Path(folder)
        self.tolerance = timedelta(seconds=tolerance_seconds)
        self.clock = clock or (lambda: datetime.now(UTC))
        self.offsets = {}                     # file name -> bytes already consumed
        self.obs = {}                         # market id -> list of observations sorted by receipt time
        self.times = {}                       # market id -> list of receipt datetimes (for bisect)
        self.markets = {}
        self.poll_errors = []
        self.last_poll_at = None
        # A complete line that cannot be used is quarantined (never silently dropped): it is kept here with its
        # place in the file, counted, and leaves a gap marker. A change window that contains a gap is incomplete.
        self.quarantine = []                  # {'file', 'offset', 'reason', 'after', 'sample'}
        self.gaps = []                        # receipt time of the last good poll before a quarantined line (sorted)
        self.counts = {'polls': 0, 'quarantined': 0, 'duplicate_or_older': 0, 'invalid_probability': 0}

    # ---- loading --------------------------------------------------------------------------
    def refresh(self):
        """Read new complete lines from every recorder file; returns the number of new polls.
        A corrupt line is quarantined and reading continues with the next line (one bad line used to stop H3 for good)."""
        self._load_markets()
        added = 0
        for path in sorted(self.folder.glob('gamma_*.jsonl')):
            start = self.offsets.get(path.name, 0)
            try:
                with path.open('rb') as f:
                    f.seek(start)
                    chunk = f.read()
            except OSError:
                continue
            end = chunk.rfind(b'\n')
            if end < 0:
                continue
            position = start
            for raw in chunk[:end + 1].split(b'\n')[:-1]:
                offset, position = position, position + len(raw) + 1
                if not raw.strip():
                    continue
                try:
                    record = json.loads(raw.decode('utf-8'))
                    if not isinstance(record, dict):
                        raise ValueError('NOT_AN_OBJECT')
                    added += self._ingest(record)
                except (ValueError, KeyError, TypeError) as exc:
                    self._quarantine(path.name, offset, type(exc).__name__ + ':' + str(exc)[:80], raw)
            self.offsets[path.name] = start + end + 1
        return added

    def _quarantine(self, name, offset, reason, raw=b''):
        self.counts['quarantined'] += 1
        marker = self.last_poll_at
        self.quarantine.append({'file': name, 'offset': offset, 'reason': reason, 'after': marker.isoformat() if marker else None,
                                'sample': raw[:120].decode('utf-8', 'replace') if isinstance(raw, bytes) else str(raw)[:120]})
        if marker is not None:
            self.gaps.insert(bisect_right(self.gaps, marker), marker)
        else:
            self.gaps.insert(0, datetime.min.replace(tzinfo=UTC))      # nothing good read yet: everything before is unknown

    def gap_between(self, t0, t1):
        """True when a quarantined line lies between two observations at t0 < t1 (its time is only known to be after
        the last good poll before it)."""
        k = bisect_right(self.gaps, t0 - timedelta(microseconds=1))
        return k < len(self.gaps) and self.gaps[k] < t1

    def _load_markets(self):
        path = self.folder / 'markets.json'
        for _ in range(5):                    # the recorder replaces this file atomically; retry a transient lock
            try:
                self.markets = json.loads(path.read_text(encoding='utf-8')).get('markets', {})
                return
            except (OSError, ValueError):
                time.sleep(0.1)

    def _ingest(self, record):
        if record.get('kind') == 'poll_error':
            self.poll_errors.append(record)
            return 0
        if record.get('kind') != 'poll':
            return 0
        received = datetime.fromisoformat(str(record['received_at']).replace('Z', '+00:00'))
        if received.tzinfo is None:
            raise ValueError('RECEIVED_AT_WITHOUT_TIMEZONE')
        if received > self.clock() + self.FUTURE_TOLERANCE:
            raise ValueError('RECEIVED_AT_IN_FUTURE')            # would block every later real observation
        if self.last_poll_at is not None and received <= self.last_poll_at:
            self.counts['duplicate_or_older'] += 1
            return 0                                              # duplicate or out-of-order poll: never rewrite history
        self.last_poll_at = received
        self.counts['polls'] += 1
        for m in record.get('markets', []):
            prices = m.get('prices') or []
            if not prices or prices[0] is None:
                continue
            p = float(prices[0])
            if not 0.0 <= p <= 1.0 or p != p:
                self.counts['invalid_probability'] += 1
                continue
            ob = {'t': received, 'market_id': str(m['id']), 'p': p, 'best_bid': m.get('best_bid'),
                  'best_ask': m.get('best_ask'), 'spread': m.get('spread'), 'liquidity': m.get('liquidity'),
                  'volume_24h': m.get('volume_24h'), 'last': m.get('last'), 'updated_at': m.get('updated_at'),
                  'closed': m.get('closed', False), 'active': m.get('active', True)}
            series = self.obs.setdefault(ob['market_id'], [])
            times = self.times.setdefault(ob['market_id'], [])
            if times and received <= times[-1]:
                continue                       # never rewrite history
            series.append(ob)
            times.append(received)
        return 1

    # ---- queries (all bounded by `now`: nothing after `now` is ever returned) ---------------
    def latest(self, market_id, now):
        times = self.times.get(market_id, [])
        k = bisect_right(times, now)
        return self.obs[market_id][k - 1] if k else None

    def at_or_before(self, market_id, when):
        """The last observation at or before `when`, only if it is within the tolerance of `when`."""
        times = self.times.get(market_id, [])
        k = bisect_right(times, when)
        if not k:
            return None
        ob = self.obs[market_id][k - 1]
        return ob if when - ob['t'] <= self.tolerance else None

    def change(self, market_id, now, minutes):
        """Probability change over `minutes` between two real observations, or None."""
        current = self.latest(market_id, now)
        if current is None:
            return None
        past = self.at_or_before(market_id, current['t'] - timedelta(minutes=minutes))
        if past is None:
            return None
        if self.gap_between(past['t'], current['t']):
            return None                        # a quarantined line inside the window: the change is incomplete
        times = self.times[market_id]
        inside = bisect_right(times, current['t']) - bisect_right(times, past['t'])
        return {'minutes': minutes, 'p_now': current['p'], 'p_past': past['p'], 'delta': current['p'] - past['p'],
                't_now': current['t'], 't_past': past['t'], 'observations_in_window': inside + 1}

    def last_move(self, market_id, now):
        """Receipt time of the most recent observation whose probability differs from the previous one."""
        times = self.times.get(market_id, [])
        k = bisect_right(times, now)
        series = self.obs.get(market_id, [])[:k]
        for a, b in zip(reversed(series[:-1]), reversed(series[1:])):
            if a['p'] != b['p']:
                return b['t']
        return None

    def history_span(self, market_id, now):
        times = self.times.get(market_id, [])
        k = bisect_right(times, now)
        return (times[0], times[k - 1]) if k else None
