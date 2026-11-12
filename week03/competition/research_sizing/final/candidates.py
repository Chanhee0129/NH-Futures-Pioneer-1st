"""Candidate contest configurations and their offline pre-checks (no NH calls, no orders).

    python -m week03.competition.research_sizing.final.candidates write    # (re)generate candidates/*.json from config/default.json
    python -m week03.competition.research_sizing.final.candidates check    # pre-check every candidate against the NH snapshot

A candidate is config/default.json with only three risk keys changed (max_contracts, max_gross_krw,
strategy_loss_limit_usd). None of them is applied: the live runner reads config/default.json unless
it is started with --config, and a readiness file signed for one config is refused by another
(preflight.load_signed compares config hashes). Using a candidate needs the user's approval and a
fresh preflight with the same --config.
"""
from pathlib import Path
import argparse
import json

from ...common import ROOT, load_config, sha

HERE = Path(__file__).resolve().parent
DIR = HERE / 'candidates'
SNAPSHOT = HERE / 'results' / 'nh_snapshot_20261112.json'
RISK_KEYS = ('max_contracts', 'max_gross_krw', 'strategy_loss_limit_usd')
CANDIDATES = {
    'conservative': {'roots': 'MGC,MCL', 'risk': {}},
    'neutral_mgc2': {'roots': 'MGC', 'risk': {'max_contracts': 2, 'max_gross_krw': 200_000_000, 'strategy_loss_limit_usd': 300}},
    'aggressive_mgc3': {'roots': 'MGC', 'risk': {'max_contracts': 3, 'max_gross_krw': 200_000_000, 'strategy_loss_limit_usd': 500}},
}
# Worst planned loss per contract in the committed OOS ledgers: max stop distance x tick value + 2 x fee + spread + 2 x slippage.
WORST_PER_CONTRACT_USD = {'MGC': 49.0, 'MCL': 40.0}


def build(name):
    base = load_config()
    spec = CANDIDATES[name]
    config = json.loads(json.dumps(base))
    config['risk'].update(spec['risk'])
    config['candidate'] = {'name': name, 'status': 'NOT_APPLIED: needs user approval and preflight --config', 'roots': spec['roots'],
                           'base_config_sha': sha(base), 'changed': {k: [base['risk'][k], config['risk'][k]] for k in spec['risk']}}
    return config


def write():
    DIR.mkdir(exist_ok=True)
    out = {}
    for name in CANDIDATES:
        if name == 'conservative':
            continue                                    # conservative is config/default.json itself
        path = DIR / (name + '.json')
        path.write_text(json.dumps(build(name), indent=2, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
        out[name] = str(path.relative_to(ROOT.parent.parent))
    return out


def path_of(name):
    return ROOT / 'config' / 'default.json' if name == 'conservative' else DIR / (name + '.json')


def check(name, snapshot=None):
    """Offline pre-check of one candidate: config validation, then per root the checks the live order port will apply."""
    snap = snapshot or json.loads(SNAPSHOT.read_text(encoding='utf-8'))
    result = {'candidate': name, 'config': str(path_of(name).name), 'roots': CANDIDATES[name]['roots'], 'checks': [], 'snapshot_at_kst': snap['at_kst']}

    def add(check_name, ok, evidence, root=None, warn=False):
        result['checks'].append({'name': check_name, 'root': root, 'status': 'PASS' if ok else ('WARN' if warn else 'BLOCK'), 'evidence': evidence})

    try:
        config = load_config(path_of(name))
        add('config_loads', True, {k: config['risk'][k] for k in RISK_KEYS})
    except ValueError as exc:
        add('config_loads', False, str(exc))
        result['status'] = 'BLOCK'
        return result
    default = load_config()
    changed = {k for k in set(config) | set(default) if k not in ('risk', 'candidate') and config.get(k) != default.get(k)}
    changed |= {'risk.' + k for k in set(config['risk']) | set(default['risk']) if config['risk'].get(k) != default['risk'].get(k)}
    add('only_three_risk_keys_changed', changed <= {'risk.' + k for k in RISK_KEYS}, sorted(changed))
    q, cap, limit = config['risk']['max_contracts'], config['risk']['max_gross_krw'], float(config['risk']['strategy_loss_limit_usd'])
    equity = float(snap['deposit']['tot_acc_aset_wth_amt'])
    add('account_flat_in_snapshot', snap['account']['positions'] == 0 and snap['account']['pending'] == 0, snap['account'])
    for root in CANDIDATES[name]['roots'].split(','):
        inst = snap['instruments'][root]
        ask, tick = float(inst['book']['ask'][0][0]), inst['tick']
        notional = (ask + tick) * inst['multiplier'] * q * snap['usdkrw']
        margin = float(inst['public_margin']['ctr_mrgn_amt']) * q
        orderable = int(float(inst['orderable_buy']['new_buy_ord_psb_qty']))
        worst = WORST_PER_CONTRACT_USD[root] * q
        add('notional_under_cap', notional <= cap, {'quantity': q, 'notional_krw': round(notional), 'cap_krw': cap}, root)
        add('margin_with_buffer', equity >= margin + 100, {'margin_usd': margin, 'equity_usd': equity}, root)
        add('nh_orderable_quantity', orderable >= q, {'orderable': orderable, 'quantity': q}, root)
        add('worst_single_stop_within_limit', worst <= limit, {'worst_stop_usd': worst, 'limit_usd': limit}, root)
        add('three_worst_stops_within_limit', 3 * worst <= limit, {'three_stops_usd': 3 * worst, 'limit_usd': limit}, root, warn=True)
        best = min(inst['book']['ask'][0][1], inst['book']['bid'][0][1])
        add('best_size_covers_quantity_in_snapshot', best >= q, {'best_size_min_side': best, 'quantity': q,
                                                                 'note': 'live QUOTE_SIZE rejects the entry when best size < quantity'}, root, warn=True)
    result['status'] = 'BLOCK' if any(c['status'] == 'BLOCK' for c in result['checks']) else (
        'PASS_WITH_WARNINGS' if any(c['status'] == 'WARN' for c in result['checks']) else 'PASS')
    result['run_commands'] = commands(name)
    return result


def commands(name):
    """Manual commands for a candidate (competition_day.ps1 has no --config option and is left unchanged)."""
    cfg = str(path_of(name).relative_to(ROOT.parent.parent)).replace('\\', '/')
    roots = CANDIDATES[name]['roots']
    return [f'python -X utf8 -m week03.competition preflight --config {cfg} --clock <clock.json>',
            f'python -X utf8 -u -m week03.competition demo --config {cfg} --roots {roots} --edge-mode EXPERIMENTAL_DEMO --history <history> --demo-orders']


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('action', choices=('write', 'check'))
    args = p.parse_args(argv)
    if args.action == 'write':
        print(json.dumps(write(), indent=2))
        return 0
    results = [check(name) for name in CANDIDATES]
    (HERE / 'results' / 'candidate_checks.json').write_text(json.dumps(results, indent=2, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
    print(json.dumps([{'candidate': r['candidate'], 'status': r['status'],
                       'not_pass': [(c['root'], c['name'], c['status']) for c in r['checks'] if c['status'] != 'PASS']} for r in results], indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
