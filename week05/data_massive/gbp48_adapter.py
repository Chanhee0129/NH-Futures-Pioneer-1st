"""Read-only adapter for the locally recovered GBP48 Massive 6B history.

Source: branch ``feat/week05-gbp48-zip-verify`` @ 00df3b7 (Claude B). The raw vendor
responses exist only in that worktree's gitignored ``_private/massive`` folder; nothing
here copies them into Git (Massive licence: no redistribution).

Representation rules
--------------------
* Real vendor bars -> ``Bar(..., synthetic=False, source='MASSIVE')``.
* A minute with no vendor bar is represented ONLY when B's audit proved it a no-trade
  minute (session 1-minute volume sum == 1session volume): a flat bar at the previous
  real close, ``volume=0``, ``synthetic=True``, ``source='PROVEN_NO_TRADE_CARRY'``.
  These exist so window/feature code can run; they are never an executable price.
  Use :func:`executable` to filter fills.
* Events whose gaps are unexplained are excluded.
* ``sealed_test`` events are never loaded unless ``include_sealed_test=True`` is passed
  explicitly; research code in this branch never passes it.
* Replay assumption: a bar is available at its close (vendor receipt times are absent).
"""
from __future__ import annotations

import csv
import glob
import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from week05.models import Bar, Event

SOURCE_BRANCH = "feat/week05-gbp48-zip-verify"
SOURCE_COMMIT = "00df3b7426e9dbb3bac9e4ff2b6adbe81f6610d4"
DEFAULT_DIR = Path(r"D:\PycharmProjects\nhrestapipionner\.claude\worktrees"
                   r"\gbp48-history-restoration-8f439c\week05\results\gbp48_recovery")
FIRST, END = -30, 65
UTC = timezone.utc


class DataUnavailable(RuntimeError):
    pass


def source_dir() -> Path:
    return Path(os.environ.get("WEEK05_GBP48_DIR", DEFAULT_DIR))


def _from_ns(v):
    return datetime.fromtimestamp(int(v) / 1e9, tz=UTC)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True)
class GbpEvent:
    event: Event
    partition: str
    contract: str
    bars: tuple
    proven_no_trade_minutes: tuple
    real_bar_count: int


def provenance(root: Path | None = None) -> dict:
    root = root or source_dir()
    rec = root / "_private" / "massive" / "recovered_6B.json"
    pages = sorted(glob.glob(str(root / "_private" / "massive" / "pages" / "*.json")))
    master = root / "event_master.csv"
    status = "PRESENT" if rec.exists() and pages and master.exists() else "MISSING"
    return {"source_branch": SOURCE_BRANCH, "source_commit": SOURCE_COMMIT, "root": str(root), "status": status,
            "recovered_sha256": _sha(rec) if rec.exists() else None, "minute_pages": len(pages),
            "event_master_sha256": _sha(master) if master.exists() else None,
            "raw_in_git": False, "licence": "Massive personal/non-commercial; raw not redistributed"}


def _minute_index(root: Path) -> dict:
    """{ticker: {start: bar_dict}} from every cached 1-minute page (vendor bars only)."""
    out: dict = {}
    for p in glob.glob(str(root / "_private" / "massive" / "pages" / "*.json")):
        rec = json.loads(Path(p).read_text(encoding="utf-8"))
        url = rec["url"]
        if "resolution=1min" not in url:
            continue
        ticker = urlsplit(url).path.rsplit("/", 1)[-1]
        for b in rec["body"].get("results") or []:
            out.setdefault(ticker, {})[_from_ns(b["window_start"])] = b
    return out


def load(root: Path | None = None, *, include_sealed_test: bool = False, partitions=("train", "validation")):
    root = root or source_dir()
    prov = provenance(root)
    if prov["status"] != "PRESENT":
        raise DataUnavailable(f"GBP48_PRIVATE_DATA_MISSING at {root}")
    if "sealed_test" in partitions and not include_sealed_test:
        raise ValueError("SEALED_TEST_REQUIRES_EXPLICIT_RELEASE")
    rec = json.loads((root / "_private" / "massive" / "recovered_6B.json").read_text(encoding="utf-8"))
    master = {r["event_id"]: r for r in csv.DictReader(open(root / "event_master.csv", encoding="utf-8-sig"))}
    minutes = _minute_index(root)
    out, excluded = [], []
    for eid, r in rec.items():
        part = master[eid]["partition"]
        if part not in partitions:
            continue
        status = r.get("status")
        gap_class = r.get("gap_class")
        if status != "PRICE_WINDOW_COMPLETE" and gap_class != "NO_TRADE_CONSISTENT":
            excluded.append({"event_id": eid, "partition": part, "reason": f"{status}/{gap_class}"})
            continue
        if r.get("bad_ohlcv_rel"):
            excluded.append({"event_id": eid, "partition": part, "reason": "BAD_OHLCV"})
            continue
        t = datetime.fromisoformat(r["event_time"])
        sym = r["selected"]
        series = minutes.get(sym, {})
        real = {s: b for s, b in series.items() if t + timedelta(minutes=FIRST - 60) <= s < t + timedelta(minutes=END + 5)}
        gaps = set(r.get("gaps_rel") or [])
        bars, proven = [], []
        prev = None
        for s in sorted(real):
            if s < t + timedelta(minutes=FIRST):
                prev = real[s]
        for i in range(FIRST, END + 5):
            s = t + timedelta(minutes=i)
            b = real.get(s)
            end = s + timedelta(minutes=1)
            if b is not None:
                bars.append(Bar(sym, s, float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"]),
                                float(b["volume"]), end, end, "MASSIVE"))
                prev = b
            elif i < END and i in gaps:
                if prev is None:
                    break
                c = float(prev["close"])
                bars.append(Bar(sym, s, c, c, c, c, 0.0, end, end, "PROVEN_NO_TRADE_CARRY", synthetic=True))
                proven.append(i)
            elif i < END:
                break   # unexplained hole inside the window: never filled
        else:
            pass
        window = [b for b in bars if t + timedelta(minutes=FIRST) <= b.start < t + timedelta(minutes=END)]
        if len(window) != END - FIRST:
            excluded.append({"event_id": eid, "partition": part, "reason": "WINDOW_NOT_CONTIGUOUS_OR_NO_SEED"})
            continue
        ev = Event(eid, master[eid]["event_type"], t, None, None, None, "ONS release calendar",
                   schedule_available_at=t - timedelta(days=7))
        out.append(GbpEvent(ev, part, sym, tuple(bars), tuple(proven), sum(not b.synthetic for b in window)))
    out.sort(key=lambda g: g.event.event_time)
    return out, excluded, prov


def executable(bars):
    """Only real vendor bars may supply fill prices."""
    return [b for b in bars if not b.synthetic]
