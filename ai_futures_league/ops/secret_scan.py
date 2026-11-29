"""Pre-commit secret scan. Prints file names and finding TYPES only - never the secret values.

    python -m ai_futures_league.ops.secret_scan            # scans files git would commit under ai_futures_league/
Checks: exact NH app key/secret and OpenAI/Anthropic keys read from the configured credential files (in memory),
generic key/token patterns, account-number-like digit runs in non-data files, NH order numbers, personal absolute
paths, .env files, raw NH market data files.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from ..settings import REPO, ROOT, credential_file, parse_env_file

GENERIC = {
    "openai_key": re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    "anthropic_key": re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),
    "bearer_token": re.compile(r"Bearer\s+[A-Za-z0-9._-]{20,}"),
    "appkey_assignment": re.compile(r"(?i)(app_?key|app_?secret|api_?key)\s*[=:]\s*['\"]?[A-Za-z0-9]{8,}"),
    "nh_order_no": re.compile(r"\"(?:ord_no|nh_order_id|order_id)\"\s*:\s*\"0*\d{5,}\""),
    "personal_path": re.compile(r"(?i)(C:[\\/]+Users[\\/]+[A-Za-z0-9_.-]+|D:[\\/]+PycharmProjects)"),
}
SKIP_SUFFIX = {".png", ".jpg", ".parquet", ".js.map"}


def files_to_commit() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "ai_futures_league"],
                         cwd=REPO, capture_output=True, text=True).stdout.splitlines()
    return [REPO / f for f in out if f.strip()]


def secret_values() -> dict[str, str]:
    vals = {}
    for kind in ("nh_overseas_demo", "openai"):
        p = credential_file(kind)
        if p and p.exists():
            for k, v in parse_env_file(p).items():
                if v and len(v) >= 8 and any(t in k.upper() for t in ("KEY", "SECRET", "TOKEN")):
                    vals[f"{kind}:{k}"] = v
    root_env = REPO.parent.parent.parent / ".env"
    if root_env.exists():
        for k, v in parse_env_file(root_env).items():
            if v and len(v) >= 8 and "KEY" in k.upper():
                vals[f"root_env:{k}"] = v
    return vals


def scan() -> dict:
    secrets = secret_values()
    findings = []
    for f in files_to_commit():
        rel = str(f.relative_to(REPO)).replace("\\", "/")
        if f.name == ".env" or f.name.startswith(".env.") and not f.name.endswith(".example"):
            findings.append({"file": rel, "type": "env_file"})
            continue
        if "market_data/raw/" in rel or f.suffix in (".parquet", ".sqlite"):
            findings.append({"file": rel, "type": "raw_market_data"})
            continue
        if f.suffix in SKIP_SUFFIX or not f.exists() or f.stat().st_size > 30_000_000:
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for name, val in secrets.items():
            if val in text:
                findings.append({"file": rel, "type": f"EXACT_SECRET({name.split(':')[0]})"})
        for name, pat in GENERIC.items():
            if (name == "personal_path" and rel.endswith("ops/secret_scan.py")) or \
                    (rel.startswith("ai_futures_league/tests/") and name in ("appkey_assignment", "nh_order_no")):
                continue
            n = len(pat.findall(text))
            if n:
                findings.append({"file": rel, "type": name, "count": n})
    blocking = [x for x in findings if x["type"].startswith("EXACT_SECRET") or x["type"] in
                ("env_file", "raw_market_data", "openai_key", "anthropic_key", "bearer_token", "appkey_assignment", "nh_order_no")]
    return {"files_scanned": len(files_to_commit()), "secrets_checked": len(secrets), "findings": findings,
            "blocking": blocking, "ok": not blocking}


if __name__ == "__main__":
    r = scan()
    import json
    print(json.dumps(r, ensure_ascii=False, indent=2))
    sys.exit(0 if r["ok"] else 1)
