"""Persistent annotation cache and atomic KST daily attempt budget, including failures."""
import json
from contextlib import contextmanager
from pathlib import Path
import sqlite3
from ..common import KST, digest, stamp
from .semantic import annotate, semantic_input, validate_response


class LocalAnnotationStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS judgments (key TEXT PRIMARY KEY, record TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS attempts (day TEXT, key TEXT, PRIMARY KEY(day,key))')

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def evaluate(self, candidate, policy, client, *, clock, input_builder=None,
                 annotator=None, response_validator=None):
        # Explicit policy hooks let PECO reuse the same reservation/cache machinery
        # without changing B4's schema, horizon, input or default annotation path.
        build_input = input_builder or semantic_input
        annotate_input = annotator or annotate
        check_response = response_validator or validate_response
        if policy['provider'] != 'ollama_local' or client.provider != 'ollama_local':
            raise ValueError('llm_local_cache_requires_local_provider')
        now = clock()
        payload = build_input(candidate, max_description_chars=policy['max_description_chars'])
        key = digest([digest(policy), payload])
        day = stamp(now).astimezone(KST).date().isoformat()
        blocked = None
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            saved = db.execute('SELECT record FROM judgments WHERE key=?', (key,)).fetchone()
            if saved:
                try:
                    r = json.loads(saved[0])
                    check = dict(r)
                    expected = check.pop('record_hash')
                    if (digest(check) != expected or r['policy_hash'] != digest(policy)
                            or r['input_hash'] != digest(payload) or digest(r['input']) != digest(payload)
                            or r['model_digest'] != policy['model_digest'] or r['status'] != 'OK'
                            or r['provider'] != client.provider or r['model'] != policy['model']
                            or r['inference_kind'] != client.inference_kind or r['tool_calls'] != 0):
                        raise ValueError('bad_cache')
                    check_response(r['response'], policy)
                    age = (stamp(now) - stamp(r['completed_at'])).total_seconds()
                    if age < 0:
                        blocked = 'llm_cache_from_future'
                    elif age <= policy['judgment_ttl_seconds']:
                        # Return the ORIGINAL timestamps and hash. Never renew a judgment.
                        return {'record': r, 'cache_hit': True, 'inference_attempted': False}
                except (ValueError, KeyError, TypeError):
                    blocked = 'llm_cache_integrity_failed'
            if not blocked:
                if db.execute('SELECT 1 FROM attempts WHERE day=? AND key=?', (day, key)).fetchone():
                    blocked = 'llm_attempt_already_reserved_today'
                elif db.execute('SELECT COUNT(*) FROM attempts WHERE day=?', (day,)).fetchone()[0] >= policy['daily_max_calls']:
                    blocked = 'llm_daily_call_budget_exhausted'
                else:
                    # Commit BEFORE inference; a process crash/timeout still consumes a slot.
                    db.execute('INSERT INTO attempts(day,key) VALUES (?,?)', (day, key))
        if blocked:
            class Denied:
                provider = 'ollama_local'
                inference_kind = 'NO_INFERENCE'
                def infer(self, payload, policy):
                    raise ValueError(blocked)
            return {'record': annotate_input(candidate, policy, Denied(), clock=clock),
                    'cache_hit': False, 'inference_attempted': False}
        r = annotate_input(candidate, policy, client, clock=clock)
        if r['status'] == 'OK':
            with self.connect() as db:
                db.execute('INSERT OR REPLACE INTO judgments VALUES (?,?)',
                           (key, json.dumps(r, ensure_ascii=False, allow_nan=False)))
        return {'record': r, 'cache_hit': False, 'inference_attempted': True}
