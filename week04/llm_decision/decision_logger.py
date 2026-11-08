"""Reuse the repository's durable, append-only, redacted journal and SQLite index."""
from riskcollector.store import Store, canonical, digest, instant, utcnow
from .decision_schema import wire
from datetime import timedelta
from uuid import uuid4


class DecisionLogger:
    def __init__(self, root='data/week04_decision', *, clock=utcnow, secrets=()):
        self.store = Store(root, clock=clock, secrets=secrets)
        self.owner = uuid4().hex
        self.store.db.execute('CREATE TABLE IF NOT EXISTS w4_leases (key TEXT PRIMARY KEY, owner TEXT, expires TEXT)')
        self.store.db.execute('CREATE TABLE IF NOT EXISTS w4_candidates (id TEXT PRIMARY KEY, fingerprint TEXT)')
        self.store.db.commit()

    def bind_candidate(self, candidate_id, fingerprint):
        with self.store.lock, self.store.db:
            self.store.db.execute('BEGIN IMMEDIATE')
            self.store.db.execute('INSERT OR IGNORE INTO w4_candidates VALUES (?, ?)', (candidate_id, fingerprint))
            row = self.store.db.execute('SELECT fingerprint FROM w4_candidates WHERE id=?', (candidate_id,)).fetchone()
            if row['fingerprint'] != fingerprint:
                raise ValueError('Candidate ID reused with changed quant proposal')

    def claim(self, key, now):
        with self.store.lock, self.store.db:
            self.store.db.execute('BEGIN IMMEDIATE')
            row = self.store.db.execute('SELECT owner, expires FROM w4_leases WHERE key=?', (key,)).fetchone()
            if row and instant(row['expires']) > now:
                return False
            self.store.db.execute('INSERT OR REPLACE INTO w4_leases VALUES (?, ?, ?)',
                (key, self.owner, (now+timedelta(minutes=3)).isoformat()))
        return True

    def release(self, key):
        with self.store.lock, self.store.db:
            self.store.db.execute('DELETE FROM w4_leases WHERE key=? AND owner=?', (key, self.owner))

    def write(self, kind, value, **kwargs):
        return self.store.put('w4_' + kind, wire(value) if hasattr(value, 'model_dump') else value, **kwargs)

    def cached(self, key):
        rid = self.store.state('w4_cache:' + key)
        row = self.store.get(rid) if rid else None
        return row['payload'] if row else None

    def cache(self, key, kind, value):
        rid = self.write(kind, value)
        self.store.set_state('w4_cache:' + key, rid)
        return rid

    def close(self):
        self.store.close()
