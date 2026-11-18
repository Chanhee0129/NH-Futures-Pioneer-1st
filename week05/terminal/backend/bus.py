"""Normalized event bus with a persistent, resumable event store.

Every event gets a server-side monotonically increasing `seq`. Entity events
also carry a deterministic `uid` (e.g. the engine's decision id), which makes
publishing idempotent: re-reading the engine files after a terminal restart
does not create duplicate events. SSE clients resume from `Last-Event-ID`.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from collections import deque
from pathlib import Path

from .util import iso, now

CHANNELS = (
    'market_tick', 'candle_update', 'economic_event', 'quant_signal', 'thesis_update',
    'llm_decision', 'risk_decision', 'order_update', 'fill_update', 'position_update',
    'pnl_update', 'system_health',
)


class EventBus:
    def __init__(self, db_path: Path, ring_size: int = 20000, keep_rows: int = 200000):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(str(db_path), check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS stream_events (seq INTEGER PRIMARY KEY, uid TEXT, '
                        'channel TEXT NOT NULL, instrument TEXT, published_at TEXT NOT NULL, payload TEXT NOT NULL)')
        self.db.execute('CREATE UNIQUE INDEX IF NOT EXISTS stream_events_uid ON stream_events(uid) WHERE uid IS NOT NULL')
        self.db.commit()
        self.keep_rows = keep_rows
        self.seq = self.db.execute('SELECT COALESCE(MAX(seq), 0) FROM stream_events').fetchone()[0]
        rows = self.db.execute('SELECT seq, uid, channel, instrument, published_at, payload FROM stream_events '
                               'ORDER BY seq DESC LIMIT ?', (ring_size,)).fetchall()
        self.ring: deque[dict] = deque((self._row(r) for r in reversed(rows)), maxlen=ring_size)
        self._waiters: set[asyncio.Event] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self.published = 0
        self.deduplicated = 0

    @staticmethod
    def _row(r) -> dict:
        return {'seq': r[0], 'uid': r[1], 'channel': r[2], 'instrument': r[3], 'published_at': r[4],
                'payload': json.loads(r[5])}

    def bind_loop(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop

    def subscribe(self) -> asyncio.Event:
        ev = asyncio.Event()
        self._waiters.add(ev)
        return ev

    def unsubscribe(self, ev: asyncio.Event):
        self._waiters.discard(ev)

    def publish(self, channel: str, payload: dict, uid: str | None = None, instrument: str | None = None) -> dict | None:
        if channel not in CHANNELS:
            raise ValueError(f'UNKNOWN_CHANNEL:{channel}')
        with self.lock:
            published_at = iso(now())
            try:
                cur = self.db.execute('INSERT INTO stream_events(uid, channel, instrument, published_at, payload) '
                                      'VALUES (?,?,?,?,?)',
                                      (uid, channel, instrument, published_at, json.dumps(payload, default=str)))
            except sqlite3.IntegrityError:
                self.deduplicated += 1
                return None
            self.db.commit()
            self.seq = cur.lastrowid
            event = {'seq': self.seq, 'uid': uid, 'channel': channel, 'instrument': instrument,
                     'published_at': published_at, 'payload': payload}
            self.ring.append(event)
            self.published += 1
            if self.seq % 5000 == 0:
                self.db.execute('DELETE FROM stream_events WHERE seq <= ?', (self.seq - self.keep_rows,))
                self.db.commit()
        self._notify()
        return event

    def _notify(self):
        if self._loop is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        for ev in list(self._waiters):
            if running is self._loop:
                ev.set()
            else:
                self._loop.call_soon_threadsafe(ev.set)

    def since(self, cursor: int, channels: set[str] | None = None, instrument: str | None = None,
              limit: int = 2000) -> tuple[list[dict], bool, int]:
        """Events with seq > cursor -> (events, resync_required, scanned_to).
        resync_required is True when the cursor is older than the retained history (or from another
        store generation): the client must reload its REST snapshot. scanned_to is the cursor to use next."""
        with self.lock:
            if cursor > self.seq:
                return [], True, self.seq  # cursor from another store generation
            if not self.ring or cursor + 1 >= self.ring[0]['seq']:
                events = [e for e in self.ring if e['seq'] > cursor]
            else:
                db_oldest = self.db.execute('SELECT MIN(seq) FROM stream_events').fetchone()[0]
                if cursor > 0 and (db_oldest is None or db_oldest > cursor + 1):
                    return [], True, self.seq
                rows = self.db.execute('SELECT seq, uid, channel, instrument, published_at, payload FROM stream_events '
                                       'WHERE seq > ? ORDER BY seq LIMIT ?', (cursor, limit * 5)).fetchall()
                events = [self._row(r) for r in rows]
        events = events[:limit]
        scanned_to = events[-1]['seq'] if events else cursor
        out = [e for e in events
               if (channels is None or e['channel'] in channels)
               and (instrument is None or e['instrument'] in (None, instrument))]
        return out, False, scanned_to

    def stats(self) -> dict:
        return {'seq': self.seq, 'ring': len(self.ring), 'published': self.published,
                'deduplicated': self.deduplicated}
