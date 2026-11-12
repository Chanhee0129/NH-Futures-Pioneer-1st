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
    def __init__(self, folder, *, tolerance_seconds=90):
        self.folder = Path(folder)
        self.tolerance = timedelta(seconds=tolerance_seconds)
        self.offsets = {}                     # file name -> bytes already consumed
        self.obs = {}                         # market id -> list of observations sorted by receipt time
        self.times = {}                       # market id -> list of receipt datetimes (for bisect)
        self.markets = {}
        self.poll_errors = []
        self.last_poll_at = None

    # ---- loading --------------------------------------------------------------------------
    def refresh(self):
        """Read new complete lines from every recorder file; returns the number of new polls."""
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
            for line in chunk[:end + 1].decode('utf-8').splitlines():
                if line.strip():
                    added += self._ingest(json.loads(line))
            self.offsets[path.name] = start + end + 1
        return added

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
        received = datetime.fromisoformat(record['received_at'])
        self.last_poll_at = received
        for m in record.get('markets', []):
            prices = m.get('prices') or []
            if not prices or prices[0] is None:
                continue
            ob = {'t': received, 'market_id': m['id'], 'p': float(prices[0]), 'best_bid': m.get('best_bid'),
                  'best_ask': m.get('best_ask'), 'spread': m.get('spread'), 'liquidity': m.get('liquidity'),
                  'volume_24h': m.get('volume_24h'), 'last': m.get('last'), 'updated_at': m.get('updated_at'),
                  'closed': m.get('closed', False)}
            series = self.obs.setdefault(m['id'], [])
            times = self.times.setdefault(m['id'], [])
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
