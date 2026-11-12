"""One-command competition runner: discovery -> clock capture -> calibration -> strategy_run.

Every step reuses the existing modules; nothing here sends an order unless
--demo-strategy-orders is passed through to strategy_run, and even then only a
natural Quant candidate approved by the configured Claude review and re-checked by
the native engine/executor can reach the NH DEMO order port.

Default window is the 2026-11-13 contest slot (KST 15:00-18:00): entries from
15:00 until 17:25, 30-minute maximum hold, forced flatten at 17:55.
"""
import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace

from .api import ReadClient
from .catalog import discover
from .market_data import verify_clock
from .stream import capture
from . import strategy_run


def fresh(path, hours=24):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        at = datetime.fromisoformat(data.get('at') or data.get('verified_at'))
        return 0 <= (datetime.now(timezone.utc)-at).total_seconds() <= hours*3600
    except Exception:
        return False


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pair', default='M2K/MYM')
    p.add_argument('--out', default='week04/data/overseas_validation')
    p.add_argument('--label', default=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S'))
    p.add_argument('--llm-env', required=True, help='local .env with WEEK04_LLM_PROVIDER=anthropic and the key')
    p.add_argument('--llm-mode', choices=['quantharness', 'two-stage'], default='quantharness')
    p.add_argument('--duration', type=int, default=7200, help='strategy_run observation seconds (60..7200)')
    p.add_argument('--capture-seconds', type=int, default=200)
    p.add_argument('--entry-start', default='15:00'); p.add_argument('--entry-cutoff', default='17:25')
    p.add_argument('--flatten-time', default='17:55'); p.add_argument('--max-holding', type=int, default=1800)
    p.add_argument('--entry-z', type=float, default=2.0); p.add_argument('--exit-z', type=float, default=0.5)
    p.add_argument('--stop-z', type=float, default=3.5); p.add_argument('--min-confidence', type=float, default=0.0)
    p.add_argument('--candidate-ttl', type=int, default=90, help='candidate validity in seconds; must cover Claude latency + account checks + two sequential legs')
    p.add_argument('--daily-loss-limit', type=float, default=150.0, help='USD; new entries stop at -limit realised net for the run')
    p.add_argument('--min-days', type=int, default=7)
    p.add_argument('--reuse-discovery', help='existing discovery.json (<24h) instead of a new read-only discovery')
    p.add_argument('--reuse-clock', help='existing clock.json (<24h) instead of a new capture')
    p.add_argument('--demo-strategy-orders', action='store_true', help='allow approved natural candidates to reach NH DEMO orders')
    p.add_argument('--no-competition-mode', action='store_true', help='keep the intraday OOS gate (requires --qualification)')
    p.add_argument('--qualification')
    a = p.parse_args()
    if os.environ.get('NH_ENV', 'DEMO') != 'DEMO':
        raise SystemExit('REAL_FORBIDDEN')
    roots = tuple(a.pair.split('/'))
    out = Path(a.out)
    # 1. read-only discovery of the exact contracts (rolled months included)
    if a.reuse_discovery and fresh(a.reuse_discovery):
        discovery_path = Path(a.reuse_discovery)
    else:
        folder = out/('discovery_'+a.label)
        discover(ReadClient(), folder, roots=list(roots), months=('202612', '202701', '202702', '202703'), min_days=a.min_days)
        discovery_path = folder/'discovery.json'
    discovery = json.loads(discovery_path.read_text(encoding='utf-8'))
    bad = [r for r in roots if discovery['contracts'].get(r, {}).get('status') != 'READ_VERIFIED']
    if bad:
        raise SystemExit('PRODUCT_UNVERIFIED:'+','.join(bad))
    # 2. clock capture + calibration (24h validity, verified per instrument)
    if a.reuse_clock and fresh(a.reuse_clock):
        clock_path = Path(a.reuse_clock)
    else:
        folder = out/('clock_'+a.label)
        asyncio.run(capture(folder, a.capture_seconds, roots, discovery))
        records = [json.loads(line) for line in (folder/'capture.jsonl').read_text(encoding='utf-8').splitlines()]
        contracts = {r: discovery['contracts'][r]['master'] for r in roots}
        result = verify_clock(records, contracts, datetime.now(timezone.utc))
        clock_path = folder/'clock.json'
        clock_path.write_text(json.dumps(result, indent=2), encoding='utf-8')
        if result['status'] != 'VERIFIED_START_KST':
            raise SystemExit('CLOCK_NOT_VERIFIED:'+json.dumps({k: v['verified'] for k, v in result['instruments'].items()}))
    # 3. strategy run (paper by default)
    args = SimpleNamespace(discovery=str(discovery_path), bar_clock=str(clock_path), qualification=a.qualification,
                           llm_env=a.llm_env, out=str(out), duration=a.duration, llm_model=None,
                           demo_strategy_orders=a.demo_strategy_orders, pair=a.pair, llm_mode=a.llm_mode,
                           competition_mode=not a.no_competition_mode, entry_start=a.entry_start,
                           entry_cutoff=a.entry_cutoff, flatten_time=a.flatten_time, max_holding=a.max_holding,
                           entry_z=a.entry_z, exit_z=a.exit_z, stop_z=a.stop_z, min_confidence=a.min_confidence,
                           candidate_ttl=a.candidate_ttl, daily_loss_limit=a.daily_loss_limit)
    if a.no_competition_mode and not a.qualification:
        raise SystemExit('QUALIFICATION_REQUIRED_WITHOUT_COMPETITION_MODE')
    result = asyncio.run(strategy_run.run(args))
    return 0 if result.get('error') is None else 2


if __name__ == '__main__':
    raise SystemExit(main())
