"""Scan files staged/tracked under event_to_alpha/ for credentials, tokens, account numbers and raw licensed data.

python event_to_alpha/scripts/secret_scan.py   -> exit 1 on findings
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATTERNS = {
    "nh_app_key_assignment": re.compile(r"(APP_KEY|APP_SECRET|appsecret|appkey)\s*[=:]\s*['\"]?[A-Za-z0-9+/]{16,}", re.I),
    "bearer_token": re.compile(r"Bearer\s+[A-Za-z0-9\-_.]{20,}"),
    "jwt": re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "openai_key": re.compile(r"sk-[A-Za-z0-9]{20,}"),
    "anthropic_key": re.compile(r"sk-ant-[A-Za-z0-9\-_]{20,}"),
    "datagokr_service_key": re.compile(r"serviceKey=[A-Za-z0-9%+/=]{30,}", re.I),
    "account_number_like": re.compile(r"(?<!RT-)\b\d{8}-\d{2}\b|\bac_no\"?\s*[:=]\s*\"?\d{6,}"),
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "credential_path": re.compile(r"secrets[\\/][A-Za-z0-9_]+\.env"),
}
SKIP_EXT = {".png", ".jpg", ".parquet", ".zip", ".gz"}


def files() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "event_to_alpha"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.split("\n")
    return [ROOT / f for f in out if f and Path(f).suffix not in SKIP_EXT and "vendor/" not in f]


def main() -> int:
    hits = []
    for f in files():
        try:
            txt = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for name, pat in PATTERNS.items():
            for m in pat.finditer(txt):
                if f.name == "secret_scan.py":
                    continue
                hits.append(f"{f.relative_to(ROOT)}: {name}: {m.group(0)[:40]}...")
    # licensed raw data must not be tracked
    tracked = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "event_to_alpha"], cwd=ROOT,
                             capture_output=True, text=True).stdout
    for bad in ["data_local/", ".parquet", "configs/local.json", "news/gfg", "news/gkg"]:
        if bad in tracked:
            hits.append(f"would track restricted path pattern: {bad}")
    print("\n".join(hits) if hits else "secret scan: 0 findings")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
