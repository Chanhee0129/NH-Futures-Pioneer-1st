"""Transactional, append-only market observations and a crash-released OS lock."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import threading
from ..common import digest, iso


@contextmanager
def process_lock(root):
    path = Path(root) / 'collector.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        handle.seek(0)
        if not handle.read(1):
            handle.write(b'0'); handle.flush()
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.root/'observations.sqlite', timeout=10, check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('''
          CREATE TABLE IF NOT EXISTS observations(
            id TEXT PRIMARY KEY, stream TEXT NOT NULL, instrument TEXT NOT NULL,
            sent_at TEXT NOT NULL, received_at TEXT NOT NULL,
            quality TEXT NOT NULL, payload_hash TEXT NOT NULL, payload TEXT NOT NULL);
          CREATE INDEX IF NOT EXISTS by_stream ON observations(stream, instrument, received_at);
          CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, started_at TEXT, manifest TEXT);
        ''')

    def append(self, stream, instrument, sent, received, payload, quality='RAW_ONLY'):
        # A replay of the same receipt is idempotent; repeated real polls remain observations.
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False, sort_keys=True)
        key = digest([stream, instrument, iso(sent), iso(received), payload])
        with self.lock, self.db:
            cur = self.db.execute('INSERT OR IGNORE INTO observations VALUES(?,?,?,?,?,?,?,?)',
                (key, stream, instrument, iso(sent), iso(received), quality, digest(payload), body))
        return cur.rowcount == 1

    def get(self, key, default=None):
        with self.lock:
            row = self.db.execute('SELECT value FROM state WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        with self.lock, self.db:
            self.db.execute('INSERT OR REPLACE INTO state VALUES(?,?)',
                            (key, json.dumps(value, ensure_ascii=False, allow_nan=False)))

    def start_run(self, manifest):
        with self.lock, self.db:
            self.db.execute('INSERT INTO runs(started_at,manifest) VALUES(?,?)',
                            (manifest['started_at'], json.dumps(manifest, ensure_ascii=False)))

    def summary(self):
        with self.lock:
            rows = self.db.execute('SELECT stream,instrument,quality,COUNT(*),MIN(received_at),'
                                   'MAX(received_at) FROM observations GROUP BY stream,instrument,quality').fetchall()
            states = {k: json.loads(v) for k, v in self.db.execute('SELECT key,value FROM state')}
        return {'counts': [dict(zip(('stream','instrument','quality','rows','first','last'), r)) for r in rows],
                'state': states, 'orders': 0, 'llm_calls': 0,
                'data_kind': 'REAL', 'empirical_alpha': 'NOT_VERIFIED'}

    def close(self):
        self.db.close()
