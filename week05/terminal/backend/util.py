from __future__ import annotations

import ctypes
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

UTC = timezone.utc


def now() -> datetime:
    return datetime.now(UTC)


def iso(t: datetime | None) -> str | None:
    return t.astimezone(UTC).isoformat() if t else None


def parse_ts(value) -> datetime | None:
    """Parse ISO timestamps written by the engine ('+00:00' or ' ' separators)."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC)
    text = str(value).replace('Z', '+00:00')
    t = datetime.fromisoformat(text)
    if t.tzinfo is None:
        raise ValueError('NAIVE_TIME')
    return t.astimezone(UTC)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str | None:
    try:
        return sha256_bytes(Path(path).read_bytes())
    except OSError:
        return None


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return default


class JsonlTail:
    """Incremental, lock-free reader of an append-only JSONL file.

    Only complete lines are consumed; a partially written last line is kept in a
    buffer until its newline arrives. Truncation resets the cursor.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self.offset = 0
        self.buf = b''
        self.bad_lines = 0

    def read_new(self, max_bytes: int | None = None) -> list[dict]:
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        if size < self.offset:
            self.offset, self.buf = 0, b''
        if size == self.offset:
            return []
        to_read = size - self.offset if max_bytes is None else min(size - self.offset, max_bytes)
        with open(self.path, 'rb') as f:
            f.seek(self.offset)
            data = f.read(to_read)
        self.offset += len(data)
        lines = (self.buf + data).split(b'\n')
        self.buf = lines.pop()
        out = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                self.bad_lines += 1
        return out


def pid_alive(pid) -> bool | None:
    """Query (never signal) a process. On Windows os.kill(pid, 0) would TERMINATE it,
    so this uses OpenProcess + GetExitCodeProcess instead."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if sys.platform == 'win32':
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return None
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    return Path(f'/proc/{pid}').exists()
