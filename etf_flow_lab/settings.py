"""Paths, credential-file loading and small shared helpers for ETF Flow Lab.

Credential values are only ever held in memory. Nothing in this module writes them anywhere.
`etf_flow_lab/.env` (git-ignored) holds PATHS to credential files, never secrets:

    EFL_NH_DOMESTIC_ENV=<path to a file with NH_ENV=DEMO, NH_APP_KEY, NH_APP_SECRET>
    EFL_OPENAI_ENV=<path to a file with OPENAI_API_KEY=...>
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

PKG = Path(__file__).resolve().parent
REPO = PKG.parent
ARTIFACTS = PKG / "artifacts"          # generated research data served by the website
RAW = PKG / "data" / "raw"             # raw downloads / NH pages (git-ignored)
REPORTS = PKG / "reports"
CONFIGS = PKG / "configs"
KST = ZoneInfo("Asia/Seoul")
UTC = timezone.utc

for _p in (ARTIFACTS, RAW, REPORTS):
    _p.mkdir(parents=True, exist_ok=True)


class ConfigError(RuntimeError):
    pass


def parse_env_file(path: Path) -> dict[str, str]:
    """Minimal KEY=VALUE parser (no interpolation). Raises ConfigError without echoing values."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError:
        raise ConfigError(f"cannot read env file: {Path(path).name}") from None
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.removeprefix("export ").partition("=")
        key = key.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        out[key] = value
    return out


def local_settings() -> dict[str, str]:
    env_path = PKG / ".env"
    values = parse_env_file(env_path) if env_path.exists() else {}
    for key, value in os.environ.items():
        if key.startswith("EFL_") and value:
            values[key] = value
    return values


def credential_file(name: str) -> Path | None:
    value = local_settings().get(name, "").strip()
    return Path(value) if value else None


def now_kst() -> datetime:
    return datetime.now(KST)


def now_kst_iso() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, obj, *, indent=2) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=indent, default=str), encoding="utf-8")
    os.replace(tmp, path)
    return path


def read_json(path: Path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))
