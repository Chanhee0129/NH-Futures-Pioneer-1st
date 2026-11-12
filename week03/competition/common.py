"""Shared constants and small helpers for the week03 commodity competition strategy.

Single-instrument directional trading of MGC / MCL on the NH overseas DEMO server.
Nothing here can reach a real-account endpoint: the transport is week03's fixed-host
DEMO adapter and every entry point re-checks NH_ENV.
"""
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import hashlib
import json
import os

KST = ZoneInfo('Asia/Seoul')
UTC = timezone.utc
ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
RUNTIME = ROOT / 'runtime'          # git-ignored: raw order numbers, quotes, state
RESULTS = ROOT / 'results'          # masked, reviewable evidence
DEMO_HOST = 'apidemo.futures.co.kr'
STRATEGY_ID = 'week03-competition-saed-mgc-mcl'
PRIVATE_KEYS = frozenset({'order_id', 'ord_no', 'org_ord_no', 'fill_ids', 'fill_id', 'exec_no',
                          'cancel_order_id', 'baseline_order_ids', 'ac_no', 'acnt_no', 'account',
                          'identity', 'checksum', 'token', 'access_token', 'appkey', 'appsecret'})


def now_utc():
    return datetime.now(UTC)


def kst(value):
    return value.astimezone(KST)


def stamp(value):
    """Both clocks, always from a real timezone-aware datetime."""
    return {'utc': value.astimezone(UTC).isoformat(timespec='seconds'),
            'kst': value.astimezone(KST).isoformat(timespec='seconds')}


def parse_hm(text):
    hour, minute = text.split(':')
    return time(int(hour), int(minute))


def sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, allow_nan=False).encode()).hexdigest()


def load_config(path=None):
    path = Path(path) if path else ROOT / 'config' / 'default.json'
    config = json.loads(path.read_text(encoding='utf-8'))
    w = config['window']
    order = [parse_hm(w[k]) for k in ('start', 'entry_cutoff', 'flatten', 'end')]
    if order != sorted(order) or len(set(order)) != 4:
        raise ValueError('WINDOW_ORDER_INVALID')
    r = config['risk']
    if not (type(r['max_contracts']) is int and 1 <= r['max_contracts'] <= 3):
        raise ValueError('MAX_CONTRACTS_OUT_OF_RANGE')
    if not 0 < float(r['strategy_loss_limit_usd']) <= 500:
        # week03/run.py treats --daily-loss-usd 0 as "unlimited"; never inherit that.
        raise ValueError('LOSS_LIMIT_MUST_BE_POSITIVE')
    if set(config['universe']) - {'MGC', 'MCL'}:
        raise ValueError('UNIVERSE_RESTRICTED_TO_MGC_MCL')
    return config


def window(config, day):
    """KST datetimes for one trading day: start, entry_cutoff, flatten, end."""
    w = config['window']
    return {k: datetime.combine(day, parse_hm(w[k]), KST) for k in ('start', 'entry_cutoff', 'flatten', 'end')}


def phase(config, at):
    local = kst(at)
    w = window(config, local.date())
    if local < w['start']:
        return 'PRE_WINDOW'
    if local < w['entry_cutoff']:
        return 'ENTRY_ALLOWED'
    if local < w['flatten']:
        return 'NO_NEW_ENTRY'
    if local < w['end']:
        return 'FLATTEN'
    return 'CLOSED'


def durable_json(path, data, *, attempts=40, delay=0.05):
    """Atomic JSON write that survives a transient Windows sharing violation.

    os.replace raises PermissionError while another process (antivirus, search indexer, an
    editor) briefly holds the destination. Found by the replay test on 2026-11-12: without a
    retry that transient error ended the run with a position still open. Up to 2 s of retries;
    a persistent failure is still raised.
    """
    import time
    from week03.run import atomic_json
    for attempt in range(attempts):
        try:
            return atomic_json(path, data)
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)


def append_jsonl(path, row):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(row, ensure_ascii=False, default=str, allow_nan=False) + '\n')
        f.flush()
        os.fsync(f.fileno())


def read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def mask(value):
    """Copy safe for Git: order/fill/account identifiers replaced by a short digest."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in PRIVATE_KEYS:
                out[k] = None if v in (None, '', []) else 'masked:' + sha(v)[:8]
            else:
                out[k] = mask(v)
        return out
    if isinstance(value, list):
        return [mask(v) for v in value]
    return value


def demo_only():
    if os.environ.get('NH_ENV', 'DEMO') != 'DEMO':
        raise ValueError('REAL_FORBIDDEN')
