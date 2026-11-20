"""Bounded, read-only DEMO transport. Never persist credentials or auth bodies."""
from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path
import re
import time
from datetime import datetime, timezone

import requests
import yaml

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT.parents[1] / "runtime" / "feasibility"
ENV_FILE = ROOT.parents[1] / ".env"
DEMO_KEY_NAME = "NH_DEMO_OVERSEAS_APP_KEY"
DEMO_SECRET_NAME = "NH_DEMO_OVERSEAS_APP_SECRET"
DEMO = "https://apidemo.futures.co.kr"
ALLOWED = {
    ("POST", "/auth-service/v1/token"),
    ("GET", "/permission/v1/web-socket-key"),
    *[("POST", "/trade/v1/overseas/" + name) for name in (
        "product-detail", "market-operations", "product-expiry", "price",
        "bid-price", "chart-minute", "chart-tick", "orderable-quantity")],
}
SENSITIVE = re.compile(r"token|secret|app.?key|access.?key|ac_?no|acnt|account|cust|user_?id|user_?nm|ac_nm|ip_addr|mac_addr|ord_id", re.I)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def csv_write(path, rows, fields):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def redact(value, secrets=()):
    if isinstance(value, dict):
        return {k: "<REDACTED>" if SENSITIVE.search(k) else redact(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, secrets) for v in value]
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "<REDACTED>")
        value = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<IP_REDACTED>", value)
    return value


def read_env_settings(path):
    """Read literal KEY=VALUE settings without changing the process environment."""
    settings = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, value = line.removeprefix("export ").partition("=")
        name, value = name.strip(), value.strip()
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError("Invalid .env assignment")
        if value.startswith('"'):
            quoted_value, end = json.JSONDecoder().raw_decode(value)
            tail = value[end:].strip()
            value = quoted_value
        elif value.startswith("'"):
            value, separator, tail = value[1:].partition("'")
            if not separator:
                raise ValueError("Invalid .env quoted value")
            tail = tail.strip()
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
            tail = ""
        if tail and not tail.startswith("#"):
            raise ValueError("Invalid .env quoted value")
        settings[name] = value
    return settings


def credentials():
    """Prefer a dedicated Week05 file and only use overseas DEMO credentials."""
    if ENV_FILE.exists():
        source = "week05_old/.env"
        try:
            settings = read_env_settings(ENV_FILE)
            if settings.get("NH_ENV", "DEMO").strip().upper() != "DEMO":
                raise ValueError("NH_ENV must be DEMO")
        except (OSError, ValueError) as exc:
            return None, None, {"source": source, "app_key_present": False,
                                "app_secret_present": False, "config_error_type": type(exc).__name__}
        key, secret = settings.get(DEMO_KEY_NAME), settings.get(DEMO_SECRET_NAME)
        return key, secret, {"source": source, "app_key_present": bool(key), "app_secret_present": bool(secret)}

    key, secret = os.getenv(DEMO_KEY_NAME), os.getenv(DEMO_SECRET_NAME)
    source = "environment"
    if not (key and secret):
        p = Path.home() / "NHFutures/config/config.yaml"
        source = "~/NHFutures/config/config.yaml:paper.overseas"
        if p.exists():
            try:
                d = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("paper", {}).get("overseas", {})
            except (OSError,yaml.YAMLError,AttributeError) as exc:
                return None,None,{"source":source,"app_key_present":False,"app_secret_present":False,"config_error_type":type(exc).__name__}
            key, secret = d.get("app_key"), d.get("app_secret")
    return key, secret, {"source": source, "app_key_present": bool(key), "app_secret_present": bool(secret)}


class DemoClient:
    def __init__(self, out=RESULTS, budget=120, gap=0.8):
        self.out = Path(out)
        self.out.mkdir(parents=True, exist_ok=True)
        self.budget, self.gap = budget, max(0.7, gap)
        previous = self.out / "nh_api_probe.json"
        self.log = json.loads(previous.read_text(encoding="utf-8")).get("calls", []) if previous.exists() else []
        self.initial_count = len(self.log)
        self.secrets, self.token = [], None
        self.last = 0.0
        self.session = requests.Session()

    def call(self, path, body=None, *, method="POST", label="", form=False):
        if (method, path) not in ALLOWED:
            raise ValueError("Endpoint is not on the read-only allowlist")
        if len(self.log) - self.initial_count >= self.budget:
            raise RuntimeError("REQUEST_BUDGET_EXHAUSTED")
        time.sleep(max(0, self.gap - (time.monotonic() - self.last)))
        self.last = time.monotonic()
        started = now()
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        rec = {"id": len(self.log) + 1, "label": label, "method": method, "path": path,
               "sent_at": started, "request": "<AUTH_FORM_OMITTED>" if form else body}
        data = {}
        try:
            r = self.session.request(method, DEMO + path, headers=headers,
                                     data=body if form else None, json=None if form else body,
                                     timeout=(6, 15), allow_redirects=False)
            rec.update(http_status=r.status_code, server_date=r.headers.get("Date"))
            try:
                data = r.json()
            except ValueError:
                data = {"non_json_response": r.text[:500]}
            if isinstance(data, dict):
                for name in ("access_token", "access_key", "refresh_token"):
                    if data.get(name):
                        self.secrets.append(str(data[name]))
            rec["response"] = redact(data, self.secrets)
        except requests.RequestException as e:
            # Exception text may contain credential-bearing URLs; type only.
            rec.update(http_status=None, error_type=type(e).__name__)
        rec.update(received_at=now(), elapsed_ms=round((time.monotonic() - self.last) * 1000, 2))
        self.log.append(rec)
        dump(self.out / "nh_api_probe.json", {"host": DEMO, "calls": self.log, "request_budget": self.budget})
        print(f"{rec['id']:03d} {label} HTTP={rec['http_status']} ms={rec['elapsed_ms']}", flush=True)
        return data if isinstance(data, dict) else {"unexpected_response_type": type(data).__name__}, rec

    def authenticate(self):
        key, secret, meta = credentials()
        dump(self.out / "environment_check.json", {**meta, "checked_at": now(), "environment": "DEMO",
              "orders_enabled": False, "te_api_key_present": bool(os.getenv("TE_API_KEY"))})
        if not key or not secret:
            return "BLOCKED_CREDENTIALS"
        self.secrets.extend([key, secret])
        data, rec = self.call("/auth-service/v1/token", {
            "grant_type": "client_credentials", "appkey": key, "appsecret": secret}, form=True, label="auth")
        if rec["http_status"] == 200 and data.get("access_token"):
            self.token = data["access_token"]
            return "PASS"
        return "AUTH_FAILED" if rec["http_status"] is not None else "NETWORK_FAILED"


def response_rows(data):
    return data.get("Occurs1", []) if isinstance(data.get("Occurs1", []), list) else []


def response_status(data, rec):
    if rec.get("http_status") is None:
        return "NETWORK_ERROR"
    if rec["http_status"] in (401, 403):
        return "PERMISSION_ERROR"
    if rec["http_status"] != 200 or data.get("errorCode"):
        return "API_ERROR"
    return "PASS" if response_rows(data) else "EMPTY"
