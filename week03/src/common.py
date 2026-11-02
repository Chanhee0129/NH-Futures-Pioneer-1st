"""Small shared primitives; all internal timestamps are aware UTC."""
from __future__ import annotations
import csv
import hashlib
import json
import math
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import yaml
from .instruments import SPECS, trade_symbol

UTC = timezone.utc
KST = ZoneInfo("Asia/Seoul")
CT = ZoneInfo("America/Chicago")
ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parents[1]

def stamp(value):
    if isinstance(value, datetime):
        result = value
    else:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("naive_timestamp")
    return result.astimezone(UTC)

def iso(value):
    return stamp(value).isoformat()

def finite(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    allow_nan=False).encode()).hexdigest()

def load_config(path=None):
    path = Path(path or ROOT / "config/strategy.yaml")
    c = yaml.safe_load(path.read_text(encoding="utf-8"))
    if c["risk"]["quantity"] != 1 or c["risk"]["max_position"] != 1:
        raise ValueError("only_one_contract")
    if stamp(c["event"]["start"]) >= stamp(c["event"]["end"]):
        raise ValueError("invalid_event_window")
    for name, spec in c['instruments'].items():
        expected = SPECS.get(name)
        if not expected or any(spec[k] != expected[k] for k in ('multiplier', 'tick', 'tick_value', 'exchange')):
            raise ValueError("contract_spec_mismatch")
    if trade_symbol(c) not in c['instruments']:
        raise ValueError('trade_instrument_missing')
    if c.get('universe', {}).get('asset_class') == 'commodities':
        if trade_symbol(c) != 'MCL' or c['universe'].get('confirmation') is not None:
            raise ValueError('commodity_universe_must_be_MCL_only')
        if c['research'].get('confirmation_mode') != 'range_expansion':
            raise ValueError('commodity_confirmation_rule_missing')
        if not finite(c['research'].get('max_signal_tr_atr')) or c['research']['max_signal_tr_atr'] <= 0:
            raise ValueError('invalid_range_expansion_limit')
    if c["research"]["train_end"] >= c["research"]["test_start"]:
        raise ValueError("date_split_overlap")
    # Include the actual calendar contents in the experimental configuration hash.
    c["_calendar_sha256"] = hashlib.sha256(
        (path.parent / c["event"]["calendar"]).read_bytes()).hexdigest()
    if c['polymarket']['selection_file']:
        selected = json.loads((path.parent.parent / c['polymarket']['selection_file']).read_text(encoding='utf-8'))
        check = dict(selected)
        expected = check.pop('selection_hash')
        if digest(check) != expected:
            raise ValueError('selection_hash_mismatch')
        c['_selection'] = selected
    for section, names in {
        'quality': ['probability_max_age_seconds', 'probability_max_spread', 'quote_max_age_seconds',
                    'quote_max_spread_ticks', 'bar_max_age_seconds', 'cross_market_skew_seconds', 'atr_max_points'],
        'risk': ['max_daily_entries', 'max_planned_loss_usd', 'daily_loss_usd', 'holding_seconds',
                 'atr_period', 'stop_min_ticks', 'stop_max_ticks', 'entry_timeout_seconds'],
        'research': ['shock_seconds', 'shock_threshold', 'shock_asof_tolerance_seconds', 'breakout_bars']
    }.items():
        if any(not finite(c[section][name]) or c[section][name] <= 0 for name in names):
            raise ValueError('invalid_positive_configuration')
    if c['risk']['stop_min_ticks'] > c['risk']['stop_max_ticks']:
        raise ValueError('invalid_stop_bounds')
    if any(not finite(v) or v < 0 for key in ('slippage_ticks_per_side', 'assumed_commission_scenarios_per_side_usd') for v in c['costs'][key]):
        raise ValueError('invalid_cost_scenario')
    return c

def git_info():
    def run(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT.parent,
                                       text=True, stderr=subprocess.DEVNULL).strip()
    try:
        return {"commit_sha": run("rev-parse", "HEAD"),
                "working_tree_dirty": bool(run("status", "--porcelain", "--", "week03"))}
    except (OSError, subprocess.CalledProcessError):
        return {"commit_sha": None, "working_tree_dirty": True}

def code_hash():
    paths = sorted((ROOT / "src").rglob("*.py"))
    return digest({str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in paths})

def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2,
                                   allow_nan=False) + "\n", encoding="utf-8", newline='\n')

def date_split(at, config):
    day = stamp(at).astimezone(KST).date().isoformat()
    if day <= config['research']['train_end']:
        return 'train'
    return 'test' if day >= config['research']['test_start'] else 'purged_gap'

def write_csv(path, rows, fields):
    rows = list(rows)
    keys = list(dict.fromkeys(list(fields) + [k for r in rows for k in r]))
    with Path(path).open("w", encoding="utf-8", newline="") as f:
        out = csv.DictWriter(f, fieldnames=keys, lineterminator='\n')
        out.writeheader()
        for row in rows:
            out.writerow({k: "N/A" if v is None else
                          json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                          for k, v in row.items()})

def session_reason(at, config, *, event_required=True):
    at = stamp(at)
    local = at.astimezone(CT)
    minute = local.hour * 60 + local.minute
    wd = local.weekday()
    if wd == 5 or (wd == 6 and minute < 17*60) or (wd == 4 and minute >= 16*60):
        return "exchange_weekend"
    if 16*60 <= minute < 17*60:
        return "exchange_maintenance"
    if 17*60 <= minute < 17*60 + config["event"]["reopen_blackout_minutes"]:
        return "reopen_blackout"
    # Conservative legacy equity halt; actual broker session must also be open.
    if config.get('universe', {}).get('asset_class') != 'commodities' and 15*60+15 <= minute < 15*60+30:
        return "conservative_intraday_halt"
    kst = at.astimezone(KST)
    if kst.hour < 7:
        return "outside_assignment_demo_hours"
    if event_required and not stamp(config["event"]["start"]) <= at < stamp(config["event"]["end"]):
        return "outside_event_window"
    return None
