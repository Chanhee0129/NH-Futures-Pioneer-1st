"""Command line for the week03 commodity competition strategy (MGC / MCL, NH overseas DEMO only).

  check      offline environment and state check (no network, no orders)
  preflight  read-only NH DEMO checks -> signed readiness.json (no orders)
  research   history quality, walk-forward OOS, cost stress, edge status (no orders)
  backtest   one fixed-parameter backtest over recorded history (no orders)
  paper      live quotes and bars, simulated fills (no order endpoint)
  demo       live loop; NH DEMO orders only with --demo-orders
  recover    reconcile an unfinished run and flatten (closing orders need --demo-orders)
  report     masked evidence, pnl.csv and summary.md under results/
  health     last heartbeat; --account adds a read-only account snapshot

Real-account trading does not exist in this program: the transport is fixed to the
DEMO host and NH_ENV other than DEMO aborts every command.
"""
from datetime import datetime
from pathlib import Path
import argparse
import csv
import json
import os
import subprocess
import sys

from .common import KST, REPO, RESULTS, RUNTIME, UTC, demo_only, kst, load_config, mask, phase, read_jsonl, stamp


def _print(value):
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def cmd_check(args):
    config = load_config(args.config)
    now = datetime.now(UTC)
    out = {'at': stamp(now), 'phase': phase(config, now), 'nh_env': os.environ.get('NH_ENV', 'DEMO (default)'),
           'python': sys.version.split()[0], 'cwd': os.getcwd()}
    try:
        demo_only()
        out['demo_only'] = True
    except ValueError:
        out['demo_only'] = False
    nh_config = Path.home() / 'NHFutures' / 'config' / 'config.yaml'
    out['nh_credentials_file_present'] = nh_config.is_file()          # presence only; never read here
    env = REPO / 'week04' / '.env'
    out['llm_env_file_present'] = env.is_file()
    out['llm_key_name_present'] = env.is_file() and any(
        line.split('=', 1)[0].strip() == 'ANTHROPIC_API_KEY' and line.split('=', 1)[1].strip()
        for line in env.read_text(encoding='utf-8-sig').splitlines() if '=' in line and not line.lstrip().startswith('#'))
    missing = []
    for module in ('websockets', 'pydantic', 'bs4'):
        try:
            __import__(module)
        except Exception:
            missing.append(module)
    out['missing_packages'] = missing
    try:
        git = lambda *a: subprocess.run(['git', *a], cwd=REPO, text=True, capture_output=True).stdout.strip()
        out['git'] = {'branch': git('rev-parse', '--abbrev-ref', 'HEAD'), 'commit': git('rev-parse', '--short', 'HEAD'),
                      'uncommitted_paths': len([x for x in git('status', '--short').splitlines() if x])}
    except Exception:
        out['git'] = None
    readiness = RUNTIME / 'readiness.json'
    if readiness.is_file():
        body = json.loads(readiness.read_text(encoding='utf-8'))
        out['readiness'] = {'status': body['status'], 'kst_date': body['kst_date'], 'tradable_roots': body['tradable_roots'],
                            'valid_today': body['kst_date'] == kst(now).date().isoformat()}
    else:
        out['readiness'] = None
    from .preflight import unfinished_runs
    from week04.overseas.demo_run import STATE_ROOT
    out['unfinished_runs'] = unfinished_runs()
    out['kill_switch'] = (STATE_ROOT / 'KILL').exists()
    from .execution.runner import latest_edge
    edge = latest_edge()
    out['edge'] = None
    if edge:
        e = json.loads(edge.read_text(encoding='utf-8'))
        out['edge'] = {'path': str(edge.relative_to(REPO)), 'edge_status': e['edge_status'],
                       'cells': {k: v['status'] for k, v in e['cells'].items()}}
    out['window_kst'] = config['window']
    out['limits'] = {k: config['risk'][k] for k in ('max_contracts', 'strategy_loss_limit_usd', 'max_gross_krw')}
    out['ok'] = bool(out['demo_only'] and out['nh_credentials_file_present'] and not missing and not out['unfinished_runs'])
    _print(out)
    return 0 if out['ok'] else 2


def cmd_preflight(args):
    from . import preflight
    body = preflight.run(args)
    _print({'at': body['at'], 'status': body['status'], 'tradable_roots': body['tradable_roots'], 'orders_sent': 0,
            'blocked': [{'name': c['name'], 'root': c['root'], 'evidence': c['evidence']} for c in body['blocked']],
            'instruments': {r: {k: v.get(k) for k in ('symbol', 'month', 'exchange_code', 'venue', 'delivery', 'first_notice', 'book',
                                                      'orderable', 'margin_usd', 'fee_per_side_usd', 'notional_krw')}
                            for r, v in body['instruments'].items()},
            'account': body['account'], 'usdkrw': body['usdkrw'], 'readiness_file': str(RUNTIME / 'readiness.json')})
    return 0 if body['status'] == 'PASS' else 2


def cmd_research(args):
    from .research import backtest
    result = backtest.research(args)
    _print(result['printable'])
    return 0


def cmd_backtest(args):
    from .research import backtest
    _print(backtest.single(args))
    return 0


def _live(args, mode):
    from .execution import runner
    try:
        result = runner.run(args, mode)
    except ValueError as exc:
        reason = str(exc)
        _print({'status': 'BLOCKED', 'reason': reason, 'orders_sent': 0,
                'hint': 'run `preflight` first' if reason.startswith('READINESS') else None})
        return 2
    status = result.get('status')
    if status == 'RECOVERY_REQUIRED':
        return 3
    return 0 if status in ('COMPLETED', 'ROUNDTRIP_COMPLETE', 'INTERRUPTED', 'OPERATOR_STOP') else 2


def cmd_paper(args):
    return _live(args, 'paper')


def cmd_demo(args):
    return _live(args, 'demo')


def cmd_recover(args):
    demo_only()
    from week04.overseas.api import ReadClient
    from week04.overseas.demo_run import STATE_ROOT, locks_and_prior_state
    from contextlib import ExitStack
    from .execution.broker import DemoBroker
    from .execution.machine import MANUAL, RecoveryRequired, TradeMachine
    from .execution.runner import valuation
    from .market.contracts import instruments as resolve
    config = load_config(args.config)
    readiness = json.loads((RUNTIME / 'readiness.json').read_text(encoding='utf-8'))
    discovery = json.loads(Path(readiness['discovery_path']).read_text(encoding='utf-8'))
    insts, _ = resolve(discovery, config)
    client = ReadClient()
    client.connect()
    report = {'at': stamp(client.clock()), 'orders_enabled': bool(args.demo_orders), 'runs': []}
    code = 0
    with ExitStack() as stack:
        if args.demo_orders:
            locks_and_prior_state(client, stack)
        broker = DemoBroker(client, insts, config, STATE_ROOT / 'KILL', orders_enabled=bool(args.demo_orders), margins=readiness['margins'])
        for path in sorted(RUNTIME.glob('*/state.json')):
            doc = json.loads(path.read_text(encoding='utf-8'))
            if doc.get('scope') != 'NH_DEMO' or (doc.get('trade') is None and doc.get('state') in ('READY',)):
                continue
            row = {'run': path.parent.name, 'state_before': doc.get('state'), 'open_trade': doc.get('trade') is not None}
            if args.demo_orders:
                machine = TradeMachine(broker, path.parent, config, insts, clock=client.clock, run_id=doc['run_id'])
                try:
                    machine.recover()
                    row['state_after'] = machine.data['state']
                except RecoveryRequired as exc:
                    row.update(state_after='RECOVERY_REQUIRED', reason=str(exc), manual=MANUAL)
                    code = 3
            report['runs'].append(row)
        snap = broker.snapshot()
        report['account'] = {'positions': snap['positions'], 'pending': snap['pending'],
                             'flat': not snap['positions'] and not snap['pending'], 'valuation': valuation(snap['deposit'])}
        if not report['account']['flat'] and not any(r.get('open_trade') for r in report['runs']):
            report['manual'] = MANUAL
            code = 3
    _print(report)
    return code


def cmd_report(args):
    runs = [RUNTIME / r for r in args.run] if args.run else sorted(
        p.parent for p in RUNTIME.glob('*/summary.json') if not p.parent.name.startswith('preflight'))
    exported = []
    for directory in runs:
        if not (directory / 'summary.json').is_file():
            continue
        summary = json.loads((directory / 'summary.json').read_text(encoding='utf-8'))
        target = RESULTS / directory.name
        target.mkdir(parents=True, exist_ok=True)
        for name in ('signals', 'events', 'orders', 'fills', 'positions', 'risk', 'llm_reviews'):
            rows = [mask(r) for r in read_jsonl(directory / (name + '.jsonl'))]
            with (target / (name + '.jsonl')).open('w', encoding='utf-8', newline='\n') as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False, default=str) + '\n')
        for name in ('summary.json', 'run.json', 'health.json', 'valuation_start.json'):
            if (directory / name).is_file():
                (target / name).write_text(json.dumps(mask(json.loads((directory / name).read_text(encoding='utf-8'))),
                                                      indent=2, ensure_ascii=False), encoding='utf-8')
        with (target / 'pnl.csv').open('w', encoding='utf-8', newline='') as f:
            fields = ['trade_id', 'scope', 'purpose', 'root', 'symbol', 'hypothesis', 'direction', 'quantity', 'opened_at', 'closed_at',
                      'entry_price', 'exit_price', 'exit_reason', 'gross_usd', 'fee_estimate_usd', 'fee_actual_usd', 'net_usd']
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            for t in summary.get('trades', []):
                writer.writerow({**{k: t.get(k) for k in fields}, 'scope': summary['mode']})
        after = summary.get('account_after', {})
        lines = ['# Run ' + directory.name, '',
                 '- mode: **%s** (strategy mode %s, edge status %s)' % (summary['mode'], summary.get('strategy_mode'), summary.get('edge_status')),
                 '- started: %s / finished: %s' % (summary['started']['kst'], (summary.get('finished') or {}).get('kst')),
                 '- status: %s%s' % (summary.get('status'), (' (' + str(summary.get('reason')) + ')') if summary.get('reason') else ''),
                 '- NH DEMO order requests: %s, acks: %s; simulated orders: %s' % (summary.get('nh_order_requests'), summary.get('nh_order_acks'), summary.get('simulated_orders')),
                 '- signals: %s, actionable: %s, filled trades: %s, realized net USD: %s' % (summary.get('signals'), summary.get('actionable_signals'), summary.get('filled_trades'), summary.get('realized_net_usd')),
                 '- blocked reasons: %s' % json.dumps(summary.get('blocked', {}), ensure_ascii=False),
                 '- account after (REST): positions %s, pending %s, flat %s' % (after.get('positions'), after.get('pending'), after.get('flat')),
                 '- valuation start: %s' % json.dumps(summary.get('valuation_start'), ensure_ascii=False),
                 '- valuation end: %s' % json.dumps(summary.get('valuation_end'), ensure_ascii=False),
                 '- LLM: %s' % json.dumps(summary.get('llm_usage'), ensure_ascii=False, default=str),
                 '- event feed: %s' % json.dumps(summary.get('event_feed'), ensure_ascii=False), '']
        if summary.get('trades'):
            lines += ['| trade | purpose | symbol | dir | qty | entry | exit | reason | net USD |', '|---|---|---|---|---|---|---|---|---|']
            lines += ['| %s | %s | %s | %s | %s | %s | %s | %s | %s |' % tuple(t.get(k) for k in (
                'trade_id', 'purpose', 'symbol', 'direction', 'quantity', 'entry_price', 'exit_price', 'exit_reason', 'net_usd'))
                for t in summary['trades']]
        (target / 'summary.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        exported.append(str(target.relative_to(REPO)))
    readiness = RUNTIME / 'readiness.json'
    if readiness.is_file():
        (RESULTS / 'readiness.json').write_text(json.dumps(mask(json.loads(readiness.read_text(encoding='utf-8'))), indent=2,
                                                           ensure_ascii=False), encoding='utf-8')
    _print({'exported': exported, 'readiness': str((RESULTS / 'readiness.json').relative_to(REPO)) if readiness.is_file() else None})
    return 0


def cmd_health(args):
    path = RUNTIME / 'health.json'
    out = {'heartbeat': None}
    now = datetime.now(UTC)
    if path.is_file():
        health = json.loads(path.read_text(encoding='utf-8'))
        age = (now - datetime.fromisoformat(health['at']['utc'])).total_seconds()
        out['heartbeat'] = {**health, 'age_seconds': round(age, 1), 'alive': age < 120}
    if args.account:
        demo_only()
        from week04.overseas.api import ReadClient
        from week04.overseas.catalog import account_snapshot
        from week04.overseas.demo_execution import positions
        from .execution.broker import deposit_view
        from .execution.runner import valuation
        client = ReadClient()
        client.connect()
        snap = account_snapshot(client)
        out['account'] = {'at': stamp(client.clock()), 'positions': positions(snap['positions']), 'pending': len(snap['pending']),
                          'orders_today': len(snap['orders']), 'valuation': valuation(deposit_view(snap['deposit'])), 'orders_sent': 0}
    _print(out)
    return 0 if (out['heartbeat'] or {}).get('alive') or args.account else 1


def parser():
    p = argparse.ArgumentParser(prog='python -m week03.competition', description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='command', required=True)

    def add(name, func, help_text):
        s = sub.add_parser(name, help=help_text)
        s.add_argument('--config', help='strategy config JSON (default week03/competition/config/default.json)')
        s.set_defaults(func=func)
        return s

    add('check', cmd_check, 'offline environment/state check')
    s = add('preflight', cmd_preflight, 'read-only NH DEMO checks, writes readiness.json')
    s.add_argument('--clock', required=True, help='clock.json from week04.overseas.market_data calibrate for MGC,MCL (<=24h old)')
    s.add_argument('--out', help='output directory (default runtime/preflight-<utc>)')
    for name, func, text in (('research', cmd_research, 'walk-forward research and edge status'),
                             ('backtest', cmd_backtest, 'single fixed-parameter backtest')):
        s = add(name, func, text)
        s.add_argument('--history', required=True, help='directory with MGC.jsonl / MCL.jsonl from week04.overseas.market_data history')
        s.add_argument('--discovery', required=True, help='discovery.json (contract identity for the history)')
        s.add_argument('--out', help='output directory (default results/research_<kst date>)')
        s.add_argument('--roots', default='MGC,MCL')
        s.add_argument('--hypotheses', default='H1,H2')
        if name == 'research':
            s.add_argument('--min-train-days', type=int, default=8, help='first OOS day index in the expanding walk-forward')
            s.add_argument('--llm-env', help='run the B3 replay with real Claude calls on OOS signals')
            s.add_argument('--llm-max-calls', type=int, default=12)
    for name, func, text in (('paper', cmd_paper, 'live data, simulated fills'), ('demo', cmd_demo, 'live loop on NH DEMO')):
        s = add(name, func, text)
        s.add_argument('--readiness', help='signed readiness.json (default runtime/readiness.json)')
        s.add_argument('--history', help='history directory for warm-up and the same-minute volume profile')
        s.add_argument('--edge', help='edge.json from research (default: newest results/research_*/edge.json)')
        s.add_argument('--edge-mode', choices=('VERIFIED_ONLY', 'EXPERIMENTAL_DEMO'), default='VERIFIED_ONLY',
                       help='EXPERIMENTAL_DEMO also trades cells whose edge is INSUFFICIENT (never FAIL), 1 contract')
        s.add_argument('--roots', help='subset of tradable roots, e.g. MGC')
        s.add_argument('--sizing', help='contract sizing JSON (e.g. week03/competition/config/sizing.json); default: risk.max_contracts')
        s.add_argument('--hypotheses', default='H1,H2')
        s.add_argument('--llm-env', help='env file with the Claude key; enables the async advisory reviewer')
        s.add_argument('--no-events', action='store_true', help='do not start the Polymarket event researcher')
        s.add_argument('--duration', type=int, help='stop after this many seconds (always stops at the window end)')
        if name == 'demo':
            s.add_argument('--demo-orders', action='store_true', help='explicitly allow NH DEMO orders (default: observe only)')
            s.add_argument('--roundtrip', choices=('MGC', 'MCL'), help='1-contract DEMO round-trip TEST (enter then close); needs --demo-orders')
    s = add('recover', cmd_recover, 'reconcile and flatten unfinished runs')
    s.add_argument('--demo-orders', action='store_true', help='allow cancel/closing orders; without it the command only reports')
    s = add('report', cmd_report, 'export masked evidence to results/')
    s.add_argument('--run', action='append', help='runtime run id (repeatable; default all)')
    s = add('health', cmd_health, 'heartbeat of the running loop')
    s.add_argument('--account', action='store_true', help='add a read-only NH DEMO account snapshot')
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    if getattr(args, 'roundtrip', None) and not getattr(args, 'demo_orders', False):
        print(json.dumps({'status': 'BLOCKED', 'reason': 'ROUNDTRIP_REQUIRES_DEMO_ORDERS_FLAG', 'orders_sent': 0}))
        return 2
    try:
        return args.func(args)
    except ValueError as exc:
        reason = str(exc) if str(exc).replace('_', '').replace(':', '').isalnum() else type(exc).__name__
        print(json.dumps({'status': 'BLOCKED', 'reason': reason}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
