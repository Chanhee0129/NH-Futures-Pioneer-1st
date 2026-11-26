"""거래 엔진 결과 폴더를 읽기 전용으로 수집한다.

안전 규칙
* 엔진 프로세스가 실행 중이면 append-only 파일(*.jsonl, trades.csv)만 연다. 엔진이 os.replace로
  교체하는 state.json, cache/MGCZ26.csv는 Windows에서 읽기 핸들만 열려 있어도 교체가 실패해
  엔진을 멈출 수 있으므로 실행 중에는 절대 열지 않는다.
* engine.lock, state.json.lock 등 잠금 파일은 열지 않는다(열면 파일이 생성되거나 잠금 경합이 생긴다).
* NH 서버, 주문 함수, 거래 모듈을 호출하지 않는다.
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import subprocess
import threading
import time

from .event_schema import (KST, TERMINAL_STATUSES, UTC, event_id, iso_kst, iso_utc, normalize, parse_time,
                           stage_of)

SYMBOL = "MGCZ26"


class JsonlTail:
    """마지막 오프셋부터 완성된 줄만 읽는다. 불완전한 마지막 줄은 다음 읽기까지 보류한다."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.offset = 0
        self.line_no = 0
        self.identity = None
        self.records: list[tuple[int, int, dict | None, str | None]] = []  # (offset, line, obj, error)
        self.replaced = 0
        self.pending_tail = 0

    def poll(self) -> int:
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            return 0
        identity = (getattr(stat, "st_ino", 0), getattr(stat, "st_ctime_ns", 0))
        if self.identity is not None and (identity[0] != self.identity[0] or stat.st_size < self.offset):
            # 파일 교체·잘림: 처음부터 다시 읽고 기록을 남긴다.
            self.offset, self.line_no, self.records = 0, 0, []
            self.replaced += 1
        self.identity = identity
        if stat.st_size <= self.offset:
            return 0
        with self.path.open("rb") as stream:
            stream.seek(self.offset)
            chunk = stream.read(stat.st_size - self.offset)
        added = 0
        position = 0
        while True:
            newline = chunk.find(b"\n", position)
            if newline < 0:
                break
            raw = chunk[position:newline]
            start = self.offset + position
            position = newline + 1
            self.line_no += 1
            text = raw.decode("utf-8", errors="replace").lstrip("﻿").strip()
            if not text:
                continue
            try:
                obj = json.loads(text)
                error = None if isinstance(obj, dict) else "NOT_OBJECT"
                obj = obj if isinstance(obj, dict) else None
            except json.JSONDecodeError:
                obj, error = None, "CORRUPT_JSON"
            self.records.append((start, self.line_no, obj, error))
            added += 1
        self.offset += position
        self.pending_tail = len(chunk) - position
        return added


def read_ledger(path: Path) -> tuple[list[dict], list[str]]:
    """trades.csv(UTF-8 BOM 허용). 중복 trade_id는 첫 행만 사용하고 경고를 남긴다."""
    issues: list[str] = []
    try:
        data = Path(path).read_bytes()
    except FileNotFoundError:
        return [], []
    text = data.decode("utf-8-sig", errors="replace")
    if text and not text.endswith("\n"):
        # 기록 중인 마지막 행은 제외한다.
        text = text[: text.rfind("\n") + 1]
        issues.append("INCOMPLETE_LAST_ROW")
    rows, seen = [], set()
    for number, row in enumerate(csv.DictReader(io.StringIO(text)), start=2):
        trade_id = (row.get("trade_id") or "").strip()
        if not trade_id:
            issues.append(f"MISSING_TRADE_ID:line{number}")
            continue
        if trade_id in seen:
            issues.append(f"DUPLICATE_TRADE_ID:{trade_id[:12]}:line{number}")
            continue
        seen.add(trade_id)
        row = {k: (v if v != "" else None) for k, v in row.items() if k is not None}
        row["_line"] = number
        rows.append(row)
    return rows, issues


def read_bars_csv(path: Path) -> list[dict]:
    """엔진이 멈춰 있을 때만 호출한다(cache/MGCZ26.csv는 os.replace 대상)."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return []
    bars = []
    for row in csv.DictReader(io.StringIO(text)):
        start = parse_time(str(row.get("start_utc", "")).replace(" ", "T"))
        try:
            bars.append({"start_utc": iso_utc(start), "open": float(row["open"]), "high": float(row["high"]),
                         "low": float(row["low"]), "close": float(row["close"]),
                         "volume": float(row.get("volume") or 0)})
        except (TypeError, ValueError, KeyError):
            continue
    return [bar for bar in bars if bar["start_utc"]]


class EngineProbe:
    """Win32_Process 목록만 읽어 week06 거래 엔진 실행 여부를 판단한다(핸들을 열지 않음)."""

    PATTERN = r"week06[\\/]run\.py.*--trade|week06\.trading\.run|-m week06\.run.*--trade"

    def __init__(self, interval=15.0, enabled=True):
        self.interval = interval
        self.enabled = enabled
        self.processes: list[dict] = []
        self.checked_at: datetime | None = None
        self.error: str | None = None
        self._lock = threading.Lock()
        self._last = 0.0

    def refresh(self, force=False):
        if not self.enabled:
            return self.processes
        if not force and time.monotonic() - self._last < self.interval:
            return self.processes
        self._last = time.monotonic()
        command = ("$p = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '"
                   + self.PATTERN.replace("'", "''") + "' -and $_.CommandLine -notmatch 'week06\\.explorer' }; "
                   "$p | Select-Object ProcessId,CreationDate,CommandLine | ConvertTo-Json -Compress")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                                 capture_output=True, text=True, timeout=20,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            text = out.stdout.strip()
            items = json.loads(text) if text else []
            items = [items] if isinstance(items, dict) else items
            found = []
            for item in items:
                line = str(item.get("CommandLine") or "")
                mode = ("PROBE" if "--probe" in line else "NH_DEMO" if "--demo-orders" in line else "OBSERVATION")
                found.append({"pid": item.get("ProcessId"), "mode": mode, "observe": "--observe" in line,
                              "created": str(item.get("CreationDate"))})
            with self._lock:
                self.processes, self.error = found, None
        except Exception as exc:  # 조회 실패는 UNKNOWN으로 표시한다.
            with self._lock:
                self.error = type(exc).__name__
        self.checked_at = datetime.now(UTC)
        return self.processes

    @property
    def running(self) -> bool | None:
        if not self.enabled:
            return False
        if self.error and not self.processes:
            return None
        return bool([p for p in self.processes if p["mode"] != "PROBE"]) or bool(self.processes)


class ResultsCollector:
    """한 종목 결과 루트(results/trading/MGCZ26)를 증분 수집한다."""

    def __init__(self, root: Path, *, source_mode: str, engine_running=lambda: False):
        self.root = Path(root)
        self.source_mode = source_mode
        self.engine_running = engine_running
        self.tails: dict[str, JsonlTail] = {}
        self.issues: list[str] = []
        self.state_snapshot: dict | None = None
        self.state_read_at: datetime | None = None
        self.state_skipped_reason: str | None = None
        self.lock = threading.RLock()

    def rel(self, path: Path) -> str:
        try:
            return path.relative_to(self.root.parents[2]).as_posix()  # week06/... 기준이 아닌 results/...
        except ValueError:
            return path.as_posix()

    def _tail(self, path: Path) -> JsonlTail:
        key = str(path)
        if key not in self.tails:
            self.tails[key] = JsonlTail(path)
        return self.tails[key]

    def dates(self) -> list[str]:
        if not self.root.exists():
            return []
        found = []
        for child in self.root.iterdir():
            if child.is_dir() and len(child.name) == 8 and child.name.isdigit():
                found.append(f"{child.name[:4]}-{child.name[4:6]}-{child.name[6:]}")
        return sorted(found)

    def poll(self):
        with self.lock:
            if not self.root.exists():
                return
            paths = [self.root / "events.jsonl"]
            for date in self.dates():
                folder = self.root / date.replace("-", "")
                paths += [folder / "runtime.jsonl", folder / "observation.jsonl"]
            for path in paths:
                if path.exists():
                    self._tail(path).poll()
            running = self.engine_running()
            if running is False and (self.root / "state.json").exists():
                try:
                    self.state_snapshot = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
                    self.state_read_at = datetime.now(UTC)
                    self.state_skipped_reason = None
                except (OSError, ValueError):
                    self.state_skipped_reason = "STATE_READ_FAILED"
            elif running is not False:
                self.state_skipped_reason = ("ENGINE_RUNNING_STATE_NOT_OPENED" if running
                                             else "ENGINE_STATUS_UNKNOWN_STATE_NOT_OPENED")

    # ---- 정규화 ------------------------------------------------------------------
    def raw_events(self, path: Path, kind: str) -> list[dict]:
        tail = self.tails.get(str(path))
        if not tail:
            return []
        out = []
        rel = self.rel(path)
        for offset, line, obj, error in tail.records:
            if obj is None:
                out.append({"event_id": event_id(rel, offset, "CORRUPT"), "event_type": "LOG_RECORD_CORRUPT",
                            "event_time_utc": None, "source_file": rel, "source_line": line,
                            "source_offset": offset, "error": error, "evidence_status": "RAW_LOG",
                            "source_mode": self.source_mode})
                continue
            event = normalize(obj, source_file=rel, source_offset=offset, source_line=line,
                              source_mode=self.source_mode)
            if event is None:
                continue
            event["log_kind"] = kind
            out.append(event)
        return out

    def observations(self, date: str) -> list[dict]:
        path = self.root / date.replace("-", "") / "observation.jsonl"
        tail = self.tails.get(str(path))
        rows = []
        for offset, line, obj, error in (tail.records if tail else []):
            if obj and parse_time(obj.get("time_utc")):
                rows.append({**obj, "_line": line})
        return rows

    def ledger(self, date: str):
        return read_ledger(self.root / date.replace("-", "") / "trades.csv")

    def bars(self, date: str) -> tuple[list[dict], str]:
        """5분봉: 관측 계측 → (엔진 정지 시) cache/MGCZ26.csv 순. 실행 중 캐시는 열지 않는다."""
        day = datetime.fromisoformat(date).replace(tzinfo=KST)
        lo, hi = day.astimezone(UTC), (day + timedelta(days=1)).astimezone(UTC)
        merged = {}
        source = "NONE"
        for row in self.observations(date):
            for bar in row.get("bars") or []:
                start = parse_time(bar.get("start_utc"))
                if start and lo - timedelta(hours=3) <= start < hi:
                    merged[iso_utc(start)] = {**bar, "start_utc": iso_utc(start)}
                    source = "OBSERVATION"
        running = self.engine_running()
        cache = self.root / "cache" / "MGCZ26.csv"
        used_cache = False
        if running is False and cache.exists():
            for bar in read_bars_csv(cache):
                start = parse_time(bar["start_utc"])
                if lo - timedelta(hours=3) <= start < hi:
                    merged.setdefault(bar["start_utc"], bar)
                    used_cache = True
        elif running is not False and cache.exists() and source == "NONE":
            source = "CACHE_NOT_OPENED_ENGINE_RUNNING"
        if used_cache:
            source = "CACHE" if source == "NONE" else source + "+CACHE"
        return [merged[key] for key in sorted(merged)], source


def dedupe(events_log: list[dict], runtime_log: list[dict]) -> list[dict]:
    """엔진 _event()는 events.jsonl(µs)과 runtime.jsonl(초 단위 KST)에 같은 이벤트를 쓴다.
    상태와 초 단위 시각이 같고, runtime 필드가 events 필드의 부분집합이면 하나로 합친다."""
    index: dict[tuple, list[dict]] = {}
    for event in events_log:
        if event.get("event_time_utc"):
            second = event["event_time_utc"][:19]
            index.setdefault((event["event_type"], second), []).append(event)
    merged = list(events_log)
    for event in runtime_log:
        if not event.get("event_time_utc"):
            merged.append(event)
            continue
        key = (event["event_type"], event["event_time_utc"][:19])
        match = None
        for candidate in index.get(key, []):
            if candidate.get("_merged"):
                continue
            payload = candidate["event_payload"]
            extra = {k: v for k, v in event["event_payload"].items() if k not in ("phase", "position")}
            if all(json.dumps(payload.get(k), sort_keys=True, default=str) == json.dumps(v, sort_keys=True, default=str)
                   for k, v in extra.items()):
                match = candidate
                break
        if match is None:
            merged.append(event)
            continue
        match["_merged"] = True
        if event.get("decision_id") and not match.get("decision_id"):
            match["decision_id"], match["verdict_basis"] = event["decision_id"], event.get("verdict_basis")
        match["sources"] = match["sources"] + event["sources"]
        match["duplicate_event_ids"] = match.get("duplicate_event_ids", []) + [event["event_id"]]
    for event in merged:
        event.pop("_merged", None)
    return merged


def build_sessions(runtime_events: list[dict], date: str) -> list[dict]:
    """runtime.jsonl 순서대로 세션을 나눈다: SCHEDULED가 새 실행을 시작하고 종료 상태가 닫는다."""
    sessions, current = [], None

    def start(event):
        when = parse_time(event["event_time_utc"])
        return {"session_id": f"{date.replace('-', '')}-{when.astimezone(KST).strftime('%H%M%S')}",
                "start_utc": event["event_time_utc"], "end_utc": event["event_time_utc"], "kind": "UNKNOWN",
                "mode": None, "terminal": None, "scheduled": None, "risk_policy": None, "probe": None,
                "event_count": 0}

    for event in sorted([e for e in runtime_events if e.get("event_time_utc")], key=lambda e: e["event_time_utc"]):
        status = event["event_type"]
        if current is None or current["terminal"] or (status == "SCHEDULED" and current["scheduled"]):
            if current is not None:
                sessions.append(current)
            current = start(event)
        current["end_utc"] = event["event_time_utc"]
        current["event_count"] += 1
        event["session_id"] = current["session_id"]
        payload = event["event_payload"]
        if status == "SCHEDULED":
            current["scheduled"] = {k: payload.get(k) for k in (
                "mode", "start_kst", "first_decision_kst", "last_entry_kst", "end_kst", "model_run",
                "model_sha256", "quantity", "threshold", "holding_minutes")}
            current["mode"] = payload.get("mode")
            current["kind"] = "DEMO" if payload.get("mode") == "NH_DEMO" else "OBSERVATION"
        elif status == "RISK_POLICY":
            current["risk_policy"] = payload
        elif status == "PROBE_COMPLETE":
            current["kind"] = "PROBE"
            current["probe"] = payload
        elif status in ("STARTUP_FAILED", "STARTUP_INTERRUPTED") and current["kind"] == "UNKNOWN":
            current["kind"] = "FAILED_START"
        if status in TERMINAL_STATUSES:
            current["terminal"] = status
    if current is not None:
        sessions.append(current)
    return sessions


def assign_sessions(events: list[dict], sessions: list[dict]):
    """events.jsonl 이벤트를 시각 구간으로 실행 세션에 배정한다(DEMO/OBSERVATION 세션만)."""
    ranges = []
    for session in sessions:
        lo, hi = parse_time(session["start_utc"]), parse_time(session["end_utc"]) + timedelta(seconds=5)
        ranges.append((lo, hi, session["session_id"]))
    for event in events:
        if event.get("session_id") or not event.get("event_time_utc"):
            continue
        when = parse_time(event["event_time_utc"])
        for lo, hi, sid in ranges:
            if lo <= when <= hi:
                event["session_id"] = sid
                break
        else:
            event["session_id"] = "UNASSIGNED"


LOOP_LEVEL = {"SIGNAL", "SIGNAL_EXPIRED", "SIGNAL_DATA_WAIT", "OBSERVATION_ONLY"}


def link_signal_verdicts(runtime_events: list[dict]):
    """run.py는 emit("SIGNAL") 직후 같은 스레드에서 engine.tick(signal)을 호출한다. runtime.jsonl
    줄 순서상 SIGNAL 다음, 다음 루프 수준 기록 전에 나온 엔진 판정은 그 신호의 판정이다(15초 이내)."""
    ordered = sorted([e for e in runtime_events if e.get("event_time_utc")], key=lambda e: e["source_offset"])
    current, started = None, None
    for event in ordered:
        status = event["event_type"]
        if status == "SIGNAL":
            current, started = event["event_payload"].get("decision_id"), parse_time(event["event_time_utc"])
            continue
        if status in LOOP_LEVEL or (status == "SIGNAL_SKIPPED_BUSY" and "decision_at" in event["event_payload"]):
            current = None
            continue
        if current and parse_time(event["event_time_utc"]) - started <= timedelta(seconds=15):
            if status != "NH_API" and not event.get("decision_id"):
                event["decision_id"] = current
                event["verdict_basis"] = "runtime.jsonl 순서: SIGNAL 직후 같은 tick의 엔진 판정"
        else:
            current = None


ENTRY_CHAIN_END = {"ENTRY_NOT_FILLED", "ENTRY_REJECTED", "EXIT_FILLED", "MANUAL_CLOSED"}


def link_trades(events: list[dict], ledger_rows: list[dict]) -> dict[str, dict]:
    """단일 포지션 엔진의 상태 전이로 이벤트를 거래에 연결한다. 시각 근접만으로는 연결하지 않는다.

    * SIGNAL.decision_id == trades.csv trade_id (엔진 _trade의 trade_id = entry_signal.decision_id)
    * ENTRY_REQUEST_DURABLE.decision_at == SIGNAL.decision_at → 같은 판단
    * 이후 엔진 이벤트는 같은 포지션 수명주기(EXIT_FILLED/진입 실패까지)에 속한다.
    * EXIT_FILL_RECONCILED.trade.trade_id가 연결을 확정한다. 불일치·근거 없음 → UNRESOLVED.
    """
    ledger = {row["trade_id"]: row for row in ledger_rows}
    by_decision_at = {}
    signals = {}
    for event in events:
        if event["event_type"] == "SIGNAL":
            payload = event["event_payload"]
            if payload.get("decision_id"):
                signals[payload["decision_id"]] = event
                by_decision_at[payload.get("decision_at")] = payload["decision_id"]
    links: dict[str, dict] = {}
    current = None
    orphan: list[dict] = []
    last_signal = None
    for event in sorted([e for e in events if e.get("event_time_utc")],
                        key=lambda e: (e["event_time_utc"], 0 if e.get("log_kind") == "events" else 1)):
        status = event["event_type"]
        payload = event["event_payload"]
        if status == "SIGNAL":
            last_signal = event
            did = payload.get("decision_id")
            event["decision_id"] = did
            if did in ledger:
                event["trade_id"] = did
                event["link_basis"] = "SIGNAL.decision_id = trades.csv trade_id"
            continue
        if status in ("SESSION_FLAT_CONFIRMED", "SHUTDOWN_FLAT_CONFIRMED", "SCHEDULED", "STARTUP_FAILED"):
            if orphan:
                for item in orphan:
                    item["trade_id"], item["link_basis"] = "UNRESOLVED", "세션 경계 전 거래 ID를 확인하지 못함"
                orphan = []
            if status == "SCHEDULED":
                current = None
            continue
        if status == "ENTRY_REQUEST_DURABLE":
            decision_at = payload.get("decision_at")
            did = by_decision_at.get(decision_at) if decision_at else None
            basis = "ENTRY_REQUEST_DURABLE.decision_at = SIGNAL.decision_at" if did else None
            if did is None and last_signal is not None and not decision_at:
                # 구버전 로그(decision_at 없음): 같은 tick의 직전 SIGNAL을 원장으로 확인할 때만 연결.
                candidate = last_signal["event_payload"].get("decision_id")
                if candidate in ledger and ledger[candidate].get("decision_at") == \
                        last_signal["event_payload"].get("decision_at"):
                    did, basis = candidate, "직전 SIGNAL + trades.csv decision_at 확인(구버전 로그)"
            if did is None and decision_at:
                matched = [row["trade_id"] for row in ledger_rows if row.get("decision_at") == decision_at]
                if len(matched) == 1:
                    did, basis = matched[0], "ENTRY_REQUEST_DURABLE.decision_at = trades.csv decision_at"
            current = {"trade_id": did or f"UNRESOLVED:{event['event_id']}", "basis": basis or "식별자 없음",
                       "resolved": bool(did)}
            links.setdefault(current["trade_id"], {"events": [], "basis": current["basis"]})
        position_related = status in ("ENTRY_ACKNOWLEDGED_NOT_FILLED", "ENTRY_FILL_RECONCILED", "ENTRY_FILLED",
                                      "ENTRY_NOT_FILLED", "ENTRY_REJECTED", "WAITING_FOR_FILL",
                                      "WAITING_ORDER_VISIBILITY", "WAITING_ACCOUNT_ORDER_SYNC", "HOLDING",
                                      "RISK_EXIT_BOOK_UNAVAILABLE", "RISK_EXIT_MONITOR_READY",
                                      "RISK_EXIT_LEVELS_UNAVAILABLE", "RISK_EXIT_TRIGGERED",
                                      "EXIT_REQUEST_DURABLE", "EXIT_ACKNOWLEDGED_NOT_FILLED", "EXIT_FILL_RECONCILED",
                                      "EXIT_FILLED", "EXIT_NOT_FILLED", "EXIT_REJECTED", "SIGNAL_SKIPPED_BUSY",
                                      "CANCEL_REQUEST_DURABLE", "CANCEL_REQUESTED", "CANCEL_REJECTED",
                                      "MANUAL_CLOSED", "EXIT_STATE_UNKNOWN", "ORDER_STATE_UNKNOWN",
                                      "ENTRY_REQUEST_DURABLE") or (
            event.get("log_kind") == "events" and payload.get("position") not in (0, None))
        if not position_related:
            continue
        if current is None:
            if status == "SIGNAL_SKIPPED_BUSY" and event.get("log_kind") == "runtime" and payload.get("position") in (0, None):
                continue
            orphan.append(event)
            if status == "EXIT_FILL_RECONCILED":
                trade = payload.get("trade") or {}
                tid = trade.get("trade_id")
                if tid:
                    links.setdefault(tid, {"events": [], "basis": "재시작 후 EXIT_FILL_RECONCILED.trade.trade_id"})
                    for item in orphan:
                        item["trade_id"], item["link_basis"] = tid, "단일 포지션 상태 + EXIT_FILL_RECONCILED.trade_id"
                        links[tid]["events"].append(item["event_id"])
                    orphan = []
                    current = {"trade_id": tid, "basis": "restart", "resolved": True}
            continue
        event["trade_id"] = current["trade_id"]
        event["link_basis"] = current["basis"]
        links[current["trade_id"]]["events"].append(event["event_id"])
        if status == "EXIT_FILL_RECONCILED":
            tid = (payload.get("trade") or {}).get("trade_id")
            if tid and tid != current["trade_id"]:
                if not current["resolved"]:
                    old = current["trade_id"]
                    links[tid] = {"events": links.pop(old)["events"], "basis": "EXIT_FILL_RECONCILED.trade.trade_id"}
                    for item in events:
                        if item.get("trade_id") == old:
                            item["trade_id"] = tid
                    current.update(trade_id=tid, resolved=True)
                else:
                    links[current["trade_id"]]["conflict"] = tid
                    event["link_basis"] = f"충돌: 원장 trade_id {tid[:12]}"
            elif tid:
                links[current["trade_id"]]["confirmed_by_exit_trade_id"] = True
        if status in ENTRY_CHAIN_END:
            current = None
    for item in orphan:
        item["trade_id"], item["link_basis"] = "UNRESOLVED", "포지션 이벤트지만 거래 식별자를 확인하지 못함"
    return links
