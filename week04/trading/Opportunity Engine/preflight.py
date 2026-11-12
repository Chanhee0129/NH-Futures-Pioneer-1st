"""Offline live-run readiness check. Prints no credential values; opens no network."""
from datetime import datetime, date
from importlib.metadata import version, PackageNotFoundError
from pathlib import Path
import argparse
import json
import subprocess
import sys

from opportunity.models import EngineConfig, KST
from opportunity.io import read_json
from opportunity.environment import load_live_environment

BASE = Path(__file__).resolve().parent


def check(config, credentials, trade_date):
    problems = []
    # Preserve the old diagnostic slot name; actual company is reported separately.
    for role, instrument in [('naver', config.stock), ('index', config.index)]:
        if 'REQUIRED' in instrument.symbol or instrument.symbol.startswith('SYN_'):
            problems.append(role+': actual contract code required')
        for field in ('multiplier', 'contract_month', 'expiry_date'):
            if getattr(instrument, field) is None:
                problems.append(role+': missing '+field)
        if instrument.fee_per_contract is None and instrument.fee_rate is None:
            problems.append(role+': missing fee_per_contract or fee_rate')
        if instrument.tick_size is None and instrument.tick_rule is None:
            problems.append(role+': missing tick_size/tick_rule')
        if instrument.expiry_date and date.fromisoformat(instrument.expiry_date) <= trade_date:
            problems.append(role+': expiry day or expired')
        if instrument.expiry_date and instrument.contract_month and not instrument.expiry_date.startswith(instrument.contract_month):
            problems.append(role+': month/expiry mismatch')
    if config.bar_seconds != 60:
        problems.append('live requires bar_seconds=60')
    auth_present = bool(credentials.get('NH_ACCESS_TOKEN', '').strip() or (
        credentials.get('NH_APP_KEY', '').strip() and credentials.get('NH_APP_SECRET', '').strip()))
    if not auth_present:
        problems.append('DEMO credentials missing')
    if str(credentials.get('NH_ENV', 'DEMO')).upper() != 'DEMO':
        problems.append('DEMO environment required')
    return {'offline_configuration_ready': not problems, 'problems': problems,
        'stock_name': config.stock.name, 'stock_symbol': config.stock.symbol,
        'credential_values_present': auth_present, 'trade_date': trade_date.isoformat(),
        'minimum_prior_completed_bars': config.baseline_window if config.beta_calibration else max(config.beta_window+1, config.baseline_window),
        'warmup_notice': 'Use --warmup for verified REST seed; this offline check does not fetch or validate history.',
        'beta_source': 'daily_returns' if config.beta_calibration else 'intraday_returns',
        'candidate_ttl_seconds': config.candidate_ttl_seconds, 'network_checked': False,
        'contracts_verified_by_this_check': False, 'orders_sent': 0, 'llm_required': False}


def runtime_check():
    problems = []
    try:
        installed = version('websockets')
        if int(installed.split('.')[0]) != 15:
            problems.append('install requirements.txt: websockets>=15,<16')
    except PackageNotFoundError:
        installed = None
        problems.append('websockets not installed')
    try:
        subprocess.run([sys.executable, '-c', 'import asyncio; asyncio.run(asyncio.sleep(0))'],
                       timeout=5, check=True, capture_output=True)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError, OSError):
        problems.append('asyncio event loop probe failed or exceeded 5 seconds')
    return installed, problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--env-file')
    parser.add_argument('--trade-date', type=date.fromisoformat, default=datetime.now(KST).date())
    args = parser.parse_args(argv)
    try:
        cfg = EngineConfig.from_dict(read_json(args.config))
        credentials = load_live_environment(BASE.parent.parent/'.env', env_file=args.env_file)
        result = check(cfg, credentials, args.trade_date)
        installed, errors = runtime_check()
        result['websockets_version'] = installed
        result['problems'].extend(errors)
        result['offline_configuration_ready'] = not result['problems']
    except (ValueError, TypeError, KeyError, OSError) as exc:
        result = {'offline_configuration_ready': False, 'error_type': type(exc).__name__,
                  'problems': ['Check config schema and DEMO environment file.'], 'network_checked': False, 'orders_sent': 0}
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result['offline_configuration_ready'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
