"""Shared paths, clock and configuration loading for AI Futures League.

Secrets never live in this package. `configs/local.json` (git-ignored) only stores *paths* to credential files
that already exist elsewhere on this PC (e.g. the week06 overseas DEMO .env). See configs/local.example.json.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
KST = ZoneInfo("Asia/Seoul")
UTC = timezone.utc

CONFIGS = ROOT / "configs"
PROMPTS = ROOT / "prompts"
AGENTS_DIR = ROOT / "agents"
DATABASE = ROOT / "database"
RUNTIME = ROOT / "runtime"          # git-ignored: locks, live state, STOP flags, approvals
MARKET_RAW = ROOT / "market_data" / "raw"   # git-ignored: NH bars copied/collected locally
REPORTS = ROOT / "reports"


class ConfigError(RuntimeError):
    pass


def now_utc() -> datetime:
    return datetime.now(UTC)


def now_kst() -> datetime:
    return datetime.now(KST)


def iso(dt: datetime | None = None) -> str:
    return (dt or now_utc()).astimezone(KST).isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def canonical_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def load_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def league_config() -> dict:
    return load_json(CONFIGS / "league.json")


def config_hash(cfg: dict | None = None) -> str:
    return sha256_text(canonical_json(cfg if cfg is not None else league_config()))[:16]


def local_paths() -> dict:
    p = CONFIGS / "local.json"
    if not p.exists():
        return {}
    return load_json(p)


def credential_file(kind: str) -> Path | None:
    """Return the configured credential file path for `kind` ("nh_overseas_demo", "openai")."""
    env_override = os.environ.get("AFL_" + kind.upper() + "_ENV")
    value = env_override or local_paths().get(kind)
    return Path(value) if value else None


def parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.removeprefix("export ").partition("=")
        key = key.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        out[key] = value
    return out
