"""Read-only preflight. Sends zero orders and writes a signed readiness.json.

Every check is PASS / BLOCK / WARN with its evidence. A root is tradable only when
all of its own checks pass; the run is PASS when the global checks pass and at
least one root is tradable. The signature binds the report to its KST date, so a
readiness file from another day never authorises DEMO orders.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
import json
import os

from week03.run import atomic_json
from week03.archive.src.execution import nh_demo
from week04.overseas.api import ReadClient
from week04.overseas.catalog import discover
from week04.overseas.demo_execution import DemoOrderPort, DurableExecution
from week04.overseas.demo_risk import book as parse_book, public_costs
from week04.overseas.demo_run import STATE_ROOT
from week04.overseas.market_data import verify_evidence

from .common import DEMO_HOST, KST, RUNTIME, UTC, demo_only, kst, load_config, sha, stamp
from .execution.broker import deposit_view
from .market import bars as bars_mod
from .market.contracts import instruments as resolve, public as public_instrument


def unfinished_runs():
    """Own runs whose ledger still holds a trade or needs recovery."""
    out = []
    for path in sorted(RUNTIME.glob('*/state.json')):
        try:
            doc = json.loads(path.read_text(encoding='utf-8'))
        except Exception:
            out.append({'run': path.parent.name, 'state': 'UNREADABLE'})
            continue
        if doc.get('scope') == 'NH_DEMO' and (doc.get('trade') is not None or doc.get('state') == 'RECOVERY_REQUIRED'):
            out.append({'run': path.parent.name, 'state': doc.get('state')})
    return out


def real_path_blocked():
    """Evidence that no code path reaches a non-DEMO endpoint."""
    evidence = {'fixed_host': nh_demo.DEMO_HOST, 'nh_env': os.environ.get('NH_ENV', 'DEMO (default)')}
    ok = nh_demo.DEMO_HOST == 'https://' + DEMO_HOST
    try:
        DemoOrderPort(object(), {}, None, environment='REAL')
        ok = False
    except ValueError as exc:
        evidence['order_port_real'] = str(exc)
    try:
        nh_demo.NHBrokerDemo(environment='REAL')
        ok = False
    except Exception as exc:
        evidence['transport_real'] = type(exc).__name__
    previous = os.environ.get('NH_ENV')
    os.environ['NH_ENV'] = 'REAL'
    try:
        demo_only()
        ok = False
    except ValueError as exc:
        evidence['env_real'] = str(exc)
    finally:
        if previous is None:
            del os.environ['NH_ENV']
        else:
            os.environ['NH_ENV'] = previous
    evidence['redirects'] = 'NoRedirect handler on every NH request'
    return ok, evidence


def run(args):
    demo_only()
    config = load_config(getattr(args, 'config', None))
    started = datetime.now(UTC)
    run_id = 'preflight-' + started.strftime('%Y%m%dT%H%M%S')
    out = Path(args.out) if getattr(args, 'out', None) else RUNTIME / run_id
    out.mkdir(parents=True, exist_ok=True)
    checks = []

    def check(name, ok, evidence=None, *, root=None, warn=False):
        status = 'PASS' if ok else ('WARN' if warn else 'BLOCK')
        checks.append({'name': name, 'root': root, 'status': status, 'evidence': evidence})
        return ok

    ok, evidence = real_path_blocked()
    check('real_account_path_blocked', ok, evidence)
    client = ReadClient()
    discovery = discover(client, out / 'discovery', roots=list(config['universe']), months=tuple(config['months']),
                         min_days=config['min_days_to_deadline'])
    check('demo_authentication', bool(client.authentication.get('demo_scope_confirmed')),
          {k: client.authentication.get(k) for k in ('environment', 'credential_scope', 'bearer_confirmed', 'demo_scope_confirmed')})
    account = discovery['account']
    check('account_flat', account['positions'] == 0 and account['pending'] == 0, account)
    insts, blocks = resolve(discovery, config)
    try:
        costs = public_costs(client.clock)
        check('public_fee_tariff', costs['micro_fee_per_side_usd'] == config['costs']['fee_per_side_usd'],
              {'micro_fee_per_side_usd': costs['micro_fee_per_side_usd'], 'source': costs['fee_source'],
               'account_fee_actual': costs['account_fee_actual']})
    except Exception as exc:
        costs = None
        check('public_fee_tariff', False, {'error': str(exc) if isinstance(exc, ValueError) else type(exc).__name__})
    clock_path = Path(args.clock) if getattr(args, 'clock', None) else None
    clock = json.loads(clock_path.read_text(encoding='utf-8')) if clock_path and clock_path.is_file() else None
    check('bar_clock_file', clock is not None, {'path': str(clock_path) if clock_path else None,
                                                'hint': 'run week04.overseas.stream + market_data calibrate for MGC,MCL'})
    now = client.clock()
    today = kst(now).date()
    report_roots = {}
    for root, spec in config['universe'].items():
        info = {'expected_symbol': spec['expected_symbol']}
        report_roots[root] = info
        inst = insts.get(root)
        check('contract_resolved_from_nh_master', inst is not None and root not in blocks,
              blocks.get(root) or {'symbol': inst['symbol'], 'month': inst['month'], 'exchange_code': inst['exchange_code']}, root=root)
        if inst is None:
            continue
        info.update(public_instrument(inst))
        days = (inst['deadline'] - today).days
        check('expiry_and_first_notice', days > config['min_days_to_deadline'],
              {'expiry': inst['expiry'].isoformat(), 'first_notice': inst['first_notice'].isoformat(),
               'days_to_first_deadline': days, 'delivery': inst['delivery'],
               'note': 'PHYSICAL delivery: never hold into the first-notice window' if inst['delivery'] == 'PHYSICAL' else None},
              root=root)
        master = inst['master']
        try:
            raw = client.read('bid-price', {'exch_cd': master['ExchName'], 'sym': inst['symbol']})
            b = parse_book(raw, master, client.last_received)
            spread = float((b['ask'] - b['bid']) / Decimal(str(inst['tick'])))
            info['book'] = {'bid': str(b['bid']), 'ask': str(b['ask']), 'bid_qty': b['bid_qty'], 'ask_qty': b['ask_qty'],
                            'quote_time_kst': b['at'].isoformat(), 'received_at': client.last_received.isoformat(),
                            'spread_ticks': spread, 'exchange_in_response': raw.get('exch_cd')}
            check('fresh_book_on_tick_grid', True, info['book'], root=root)
            check('spread_within_limit', spread <= config['risk']['max_spread_ticks'], {'spread_ticks': spread}, root=root)
            oq = client.read('orderable-quantity', {'sym': inst['symbol'], 'glb_ord_tp_cd': '2',
                                                    'ord_pric': str(b['ask']), 'stop_pric': ''})
            orderable = {k: int(float(oq[k])) for k in ('new_buy_ord_psb_qty', 'new_sel_ord_psb_qty')}
            info['orderable'] = orderable
            check('orderable_both_sides', oq.get('cur_cd') == 'USD' and min(orderable.values()) >= config['risk']['max_contracts'],
                  orderable, root=root)
            notional = float(b['ask']) * inst['multiplier'] * config['risk']['max_contracts'] * discovery['usdkrw']
            info['notional_krw'] = round(notional)
            check('notional_under_cap', notional <= config['risk']['max_gross_krw'], {'notional_krw': round(notional)}, root=root)
        except Exception as exc:
            check('fresh_book_on_tick_grid', False, {'error': str(exc) if isinstance(exc, ValueError) else type(exc).__name__}, root=root)
        margin = (costs or {}).get('margins', {}).get(root)
        info['margin_usd'] = margin.get('ctr_mrgn_amt') if margin else None
        info['fee_per_side_usd'] = (costs or {}).get('micro_fee_per_side_usd')
        check('margin_published', bool(margin) and float(margin['ctr_mrgn_amt']) > 0,
              {'ctr_mrgn_amt': margin.get('ctr_mrgn_amt'), 'apl_dt': margin.get('apl_dt'),
               'source': costs['margin_source']} if margin else None, root=root)
        try:
            verify_evidence(clock, master, now)
            check('bar_clock_verified_start_kst', True, {'verified_at': clock['verified_at'],
                                                         'FA_matches': clock['instruments'][root]['FA_matches']}, root=root)
        except Exception as exc:
            check('bar_clock_verified_start_kst', False, {'error': str(exc) if isinstance(exc, ValueError) else type(exc).__name__}, root=root)
        try:
            body = client.chart(inst['symbol'], kst(now) - timedelta(days=1), kst(now), 300) if master['ExchName'] == 'FCME' else None
            got, counts = bars_mod.parse_body(body, inst['symbol'], master['ExchName'], client.last_received)
            age = (client.last_received - got[-1]['end']).total_seconds()
            info['bars'] = {'completed': len(got), 'last_bar_end_kst': kst(got[-1]['end']).isoformat(), 'age_seconds': round(age, 1), **counts}
            check('minute_bars_fresh', age <= config['risk']['bar_ttl_seconds'], info['bars'], root=root)
        except Exception as exc:
            check('minute_bars_fresh', False, {'error': str(exc) if isinstance(exc, ValueError) else type(exc).__name__}, root=root)
    week04_open = []
    if STATE_ROOT.exists():
        for p in STATE_ROOT.glob('*/execution-*.json'):
            try:
                if DurableExecution(p).data['state'] != 'RECONCILED':
                    week04_open.append(p.name)
            except Exception:
                week04_open.append(p.name + ':UNREADABLE')
    check('no_unreconciled_week04_execution', not week04_open, {'count': len(week04_open)})
    own = unfinished_runs()
    check('no_unfinished_competition_run', not own, own)
    check('kill_switch_absent', not (STATE_ROOT / 'KILL').exists(), {'path': str(STATE_ROOT / 'KILL')})
    snap_deposit = None
    try:
        dep = client.read('deposit', {'cur_cd': 'USD', 'cvs_div': '1'})
        snap_deposit = deposit_view(dep)
    except Exception as exc:
        check('deposit_read', False, {'error': type(exc).__name__})
    global_ok = all(c['status'] != 'BLOCK' for c in checks if c['root'] is None)
    tradable = [r for r in config['universe'] if r in insts
                and all(c['status'] != 'BLOCK' for c in checks if c['root'] == r)]
    body = {'run_id': run_id, 'at': stamp(now), 'kst_date': today.isoformat(), 'environment': 'DEMO', 'orders_sent': 0,
            'status': 'PASS' if global_ok and tradable else 'BLOCK', 'tradable_roots': tradable,
            'blocked': [c for c in checks if c['status'] == 'BLOCK'], 'checks': checks, 'instruments': report_roots,
            'usdkrw': discovery['usdkrw'], 'fx_basis': discovery['fx_basis'], 'account': account, 'deposit': snap_deposit,
            'discovery_path': str(out / 'discovery' / 'discovery.json'), 'clock_path': str(clock_path) if clock_path else None,
            'margins': {r: report_roots[r].get('margin_usd') for r in report_roots},
            'rest_calls': client.calls, 'config_hash': sha(config)}
    body['signature'] = sha({'body': body, 'date': today.isoformat(), 'strategy': config['strategy_id']})
    atomic_json(out / 'readiness.json', body)
    atomic_json(RUNTIME / 'readiness.json', body)
    return body


def load_signed(config, now, path=None):
    """Today's PASS readiness, or ValueError(code)."""
    path = Path(path) if path else RUNTIME / 'readiness.json'
    if not path.is_file():
        raise ValueError('READINESS_MISSING')
    body = json.loads(path.read_text(encoding='utf-8'))
    signature = body.pop('signature', None)
    today = kst(now).date().isoformat()
    if signature != sha({'body': body, 'date': today, 'strategy': config['strategy_id']}):
        raise ValueError('READINESS_NOT_SIGNED_FOR_TODAY')
    if body['status'] != 'PASS' or body['config_hash'] != sha(config):
        raise ValueError('READINESS_NOT_PASS_OR_CONFIG_CHANGED')
    body['signature'] = signature
    return body
