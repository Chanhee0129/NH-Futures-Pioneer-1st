"""Append-only, hash-chained objective logs.

Agents never get file or tool access, so they cannot write these files. The hash chain (`prev_sha256`,
`sha256`) additionally makes any later edit detectable (`verify_chain`). AI-written interpretations live only in
memory files, never here.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from ..settings import canonical_json, iso, sha256_text

_locks: dict[str, threading.Lock] = {}
_glock = threading.Lock()


def _lock(path: Path) -> threading.Lock:
    with _glock:
        return _locks.setdefault(str(path), threading.Lock())


class EventLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _tail(self) -> tuple[int, str]:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return 0, "GENESIS"
        with self.path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 65536))
            lines = [x for x in f.read().splitlines() if x.strip()]
        last = json.loads(lines[-1].decode("utf-8"))
        return int(last["seq"]), last["sha256"]

    def append(self, record: dict) -> dict:
        with _lock(self.path):
            seq, prev = self._tail()
            rec = {"seq": seq + 1, "logged_at": iso(), **record, "prev_sha256": prev}
            rec["sha256"] = sha256_text(canonical_json({k: v for k, v in rec.items() if k != "sha256"}))
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            return rec

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines() if x.strip()]


def verify_chain(path: Path) -> dict:
    prev, n = "GENESIS", 0
    for rec in EventLog(path).read():
        n += 1
        body = {k: v for k, v in rec.items() if k != "sha256"}
        if rec.get("prev_sha256") != prev or sha256_text(canonical_json(body)) != rec.get("sha256"):
            return {"ok": False, "records": n, "broken_at_seq": rec.get("seq")}
        prev = rec["sha256"]
    return {"ok": True, "records": n}
