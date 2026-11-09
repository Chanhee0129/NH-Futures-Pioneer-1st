"""Append-only redacted journal with a rebuildable SQLite index. No network calls."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROOT = ROOT / "week04" / "data" / "llm_risk"
UTC = timezone.utc
SCHEMA = "0.1.0"
_NOW = object()
SECRET_KEY = re.compile(
    r"^(authorization|cookie|set-cookie|password|passwd|app_?key|app_?secret|api_?key|"
    r"access_?token|refresh_?token|id_?token|websocket_?key|secret|credentials)$|"
    r"acnt|acct|account_?(no|number)|customer|cust_|계좌|성명", re.I)


def utcnow():
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def instant(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("A timestamp must include its timezone")
    return parsed.astimezone(UTC)


def timestamp(value):
    return instant(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def stable_id(kind, *parts):
    return kind + "_" + digest(list(parts))[:32]


def redact(value, secrets=()):
    if isinstance(value, dict):
        return {str(k): "[REDACTED]" if SECRET_KEY.search(str(k)) else redact(v, secrets)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v, secrets) for v in value]
    if isinstance(value, str):
        for secret in sorted((s for s in secrets if isinstance(s, str) and s), key=len, reverse=True):
            value = value.replace(secret, "[REDACTED]")
        value = re.sub(r"\bBearer\s+[^\s\"',}]+", "Bearer [REDACTED]", value, flags=re.I)
        value = re.sub(r"\bsk-[A-Za-z0-9_-]{16,}", "[REDACTED]", value)
        value = re.sub(r"(?i)((?:access_token|appsecret|appkey|api_key|password|secret|authorization|account_no|acnt_no)[\"']?\s*[:=]\s*[\"']?)[^\s&\"',}]+",
                       r"\1[REDACTED]", value)
    return value


class Store:
    def __init__(self, root=DEFAULT_ROOT, *, secrets=(), clock=utcnow):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "journal").mkdir(exist_ok=True)
        self.clock, self.secrets = clock, tuple(secrets)
        self.producer = uuid.uuid4().hex[:12]
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.root / "index.sqlite", timeout=2, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS records (
          id TEXT PRIMARY KEY, kind TEXT NOT NULL, created_at TEXT NOT NULL,
          available_at TEXT, capture_mode TEXT NOT NULL, payload TEXT NOT NULL,
          payload_hash TEXT NOT NULL, journal TEXT NOT NULL, offset INTEGER NOT NULL,
          byte_length INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS records_kind ON records(kind,created_at);
        CREATE INDEX IF NOT EXISTS records_available ON records(kind,available_at);
        CREATE TABLE IF NOT EXISTS links(child TEXT, parent TEXT, role TEXT,
          PRIMARY KEY(child,parent,role));
        CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, status TEXT NOT NULL,
          lease_until TEXT, attempts INTEGER NOT NULL DEFAULT 0, result_id TEXT);
        """)
        self.db.commit()

    def close(self):
        with self.lock:
            self.db.close()

    def get(self, record_id):
        with self.lock:
            row = self.db.execute("SELECT * FROM records WHERE id=?", (record_id,)).fetchone()
        if row is None:
            return None
        value = dict(row)
        value["payload"] = json.loads(value["payload"])
        return value

    def records(self, kind, *, after=None):
        with self.lock:
            if after:
                rows = self.db.execute("SELECT id FROM records WHERE kind=? AND created_at>? ORDER BY created_at,id",
                                       (kind, after)).fetchall()
            else:
                rows = self.db.execute("SELECT id FROM records WHERE kind=? ORDER BY created_at,id", (kind,)).fetchall()
        return [self.get(r["id"]) for r in rows]

    def put(self, kind, payload, *, record_id=None, refs=(), available_at=_NOW,
            capture_mode="prospective"):
        safe = redact(payload, self.secrets)
        encoded = canonical(safe)
        sha = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        record_id = record_id or kind + "_" + uuid.uuid4().hex
        links = [(p, role) for p, role in refs if p]
        with self.lock, self.db:
            # Serialize the ID check + durable append across collector/executor processes.
            # A Python lock alone only protects this connection, not another Store.
            self.db.execute("BEGIN IMMEDIATE")
            existing = self.get(record_id)
            if existing:
                if existing["payload_hash"] != sha or existing["kind"] != kind:
                    raise ValueError("Immutable record conflict: " + record_id)
                return record_id
            now = self.clock()
            available = now if available_at is _NOW else available_at
            if available is not None:
                available = timestamp(available)
            envelope = {"schema_version": SCHEMA, "id": record_id, "kind": kind,
                        "created_at": now, "available_at": available,
                        "capture_mode": capture_mode, "payload": safe,
                        "payload_hash": sha, "refs": links}
            envelope["envelope_hash"] = digest(envelope)
            line = (canonical(envelope) + "\n").encode("utf-8")
            name = f"journal/{instant(now):%Y%m%d_%H}_{self.producer}.jsonl"
            with (self.root / name).open("ab") as stream:
                offset = stream.tell()
                stream.write(line)
                stream.flush()
                os.fsync(stream.fileno())
            # Journal durability precedes index durability; recover() replays orphan lines.
            self._index(envelope, name, offset, len(line))
        return record_id

    def _index(self, obj, name, offset, length):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO records VALUES (?,?,?,?,?,?,?,?,?,?)",
                (obj["id"], obj["kind"], obj["created_at"], obj["available_at"], obj["capture_mode"],
                 canonical(obj["payload"]), obj["payload_hash"], name, offset, length))
            self.db.executemany("INSERT OR IGNORE INTO links VALUES (?,?,?)",
                               [(obj["id"], p, role) for p, role in obj["refs"]])
            if obj["kind"] == "llm_job":
                self.db.execute("INSERT OR IGNORE INTO jobs(id,status) VALUES (?, 'pending')", (obj["id"],))

    def state(self, key, default=None):
        with self.lock:
            row = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_state(self, key, value):
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO state VALUES (?,?)", (key, canonical(redact(value, self.secrets))))

    def recover(self):
        report = {"checked": 0, "reindexed": 0, "invalid": [], "missing_references": []}
        with self.lock:
            for path in sorted((self.root / "journal").glob("*.jsonl")):
                with path.open("rb") as stream:
                    while True:
                        offset = stream.tell()
                        line = stream.readline()
                        if not line:
                            break
                        try:
                            obj = json.loads(line)
                            sha = obj.pop("envelope_hash")
                            if not line.endswith(b"\n") or digest(obj) != sha or digest(obj["payload"]) != obj["payload_hash"]:
                                raise ValueError("Journal integrity error")
                            old = self.get(obj["id"])
                            if old and (old["payload_hash"] != obj["payload_hash"] or old["kind"] != obj["kind"]):
                                raise ValueError("Journal ID conflict")
                            if not old:
                                self._index(obj, path.relative_to(self.root).as_posix(), offset, len(line))
                                report["reindexed"] += 1
                            report["checked"] += 1
                        except (ValueError, KeyError, TypeError):
                            report["invalid"].append({"journal": path.name, "offset": offset, "bytes": len(line)})
            report["missing_references"] = [dict(x) for x in self.db.execute(
                "SELECT child,parent,role FROM links LEFT JOIN records ON parent=records.id WHERE records.id IS NULL")]
            if report["reindexed"]:
                # Rebuilt job rows must not repeat paid requests already durably assessed.
                for assessment in self.records("llm_assessment"):
                    p = assessment["payload"]
                    jid = p.get("job_id")
                    if jid:
                        self.finish_job(jid, assessment["id"],
                            "missing_credentials" if p.get("status") == "missing_credentials" else "done")
        return report

    def counts(self):
        with self.lock:
            return dict(self.db.execute("SELECT kind,COUNT(*) FROM records GROUP BY kind").fetchall())

    def claim_job(self, now, lease_until):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self.db.execute("UPDATE jobs SET status='exhausted' WHERE status='running' AND lease_until<? AND attempts>=3", (now,))
                row = self.db.execute("SELECT jobs.id FROM jobs JOIN records ON records.id=jobs.id "
                    "WHERE jobs.status='pending' OR (jobs.status='running' AND lease_until<?) "
                    "ORDER BY CASE WHEN json_extract(payload,'$.decision_deadline')>? THEN 0 "
                    "WHEN json_extract(payload,'$.decision_deadline') IS NULL THEN 1 ELSE 2 END, "
                    "json_extract(payload,'$.decision_deadline'),records.created_at LIMIT 1", (now, now)).fetchone()
                if row:
                    self.db.execute("UPDATE jobs SET status='running',lease_until=?,attempts=attempts+1 WHERE id=?",
                                    (lease_until, row[0]))
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise
        return self.get(row[0]) if row else None

    def finish_job(self, job_id, result_id, status="done"):
        with self.lock, self.db:
            self.db.execute("UPDATE jobs SET status=?,result_id=?,lease_until=NULL WHERE id=?",
                            (status, result_id, job_id))

    def reset_missing_key_jobs(self):
        with self.lock, self.db:
            self.db.execute("UPDATE jobs SET status='pending' WHERE status='missing_credentials'")
