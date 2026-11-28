"""Paths, credential-file loading and small shared helpers.

Credential values are only ever held in memory. Nothing in this module writes them anywhere.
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
ARTIFACTS = PKG / "artifacts"          # generated research data (JSON/Parquet) served by the backend
RAW = ARTIFACTS / "raw"                # raw NH/vendor pages (git-ignored)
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
    for key in list(values):
        if os.environ.get(key):
            values[key] = os.environ[key]
    for key, value in os.environ.items():
        if key.startswith("FAG_") and key not in values:
            values[key] = value
    return values


def credential_file(name: str) -> Path | None:
    value = local_settings().get(name, "").strip()
    return Path(value) if value else None


def now_utc() -> datetime:
    return datetime.now(UTC)


def now_kst_iso() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, obj, *, indent=2) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(clean(obj), ensure_ascii=False, indent=indent, default=_json_default,
                              allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)
    return path


def clean(obj):
    """Replace NaN/inf with None recursively so the output is strict JSON."""
    import math
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    try:
        import numpy as np
        if isinstance(obj, np.floating):
            v = float(obj)
            return v if math.isfinite(v) else None
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.ndarray):
            return [clean(v) for v in obj.tolist()]
    except ImportError:
        pass
    return obj


def read_json(path: Path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _json_default(o):
    import math
    try:
        import numpy as np
        if isinstance(o, np.integer):
            return int(o)
        if isinstance(o, np.floating):
            v = float(o)
            return None if not math.isfinite(v) else v
        if isinstance(o, np.bool_):
            return bool(o)
        if isinstance(o, np.ndarray):
            return o.tolist()
    except ImportError:
        pass
    if isinstance(o, datetime):
        return o.isoformat()
    if hasattr(o, "isoformat"):
        return o.isoformat()
    if isinstance(o, Path):
        return str(o)
    if isinstance(o, set):
        return sorted(o)
    raise TypeError(f"not JSON serialisable: {type(o).__name__}")


def safe_name(s: str) -> str:
    """File-system safe version of an id (Windows forbids <>:"/\|?*)."""
    return s.replace(">", "_to_").replace("<", "_from_").replace(":", "_").replace("/", "_")
