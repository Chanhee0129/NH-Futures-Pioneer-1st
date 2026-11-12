"""Run the position-sizing study and write CSV / JSON results (offline, no orders, no NH calls).

    python -m week03.competition.research_sizing.run

Inputs are recorded files only: NH minute-bar history, the NH discovery snapshot, the FB book
capture, the committed 1-contract OOS ledgers and the masked 2026-11-12 DEMO ledger.
"""
from argparse import ArgumentParser, Namespace
from datetime import time
from pathlib import Path
import csv
import json

from ..common import KST, REPO, ROOT, load_config
from ..market import bars as bars_mod
from ..market.features import build
from ..research import backtest as bt
from . import depth as depth_mod
from .engine import Account, Policy, replay_day, summarize

HERE = Path(__file__).resolve().parent
DATA = REPO / 'week04' / 'data' / 'overseas_validation'
QUANTITIES = (1, 2, 3, 5)
SEEDS = 300
LIVE_RUN = 'demo-20261112T064159-ccc7'
FIELDS = ('trades', 'net_usd', 'mean_net_usd', 'win_rate', 'max_drawdown_usd', 'worst_day_usd', 'worst_trade_usd',
          'max_planned_loss_usd', 'return_pct', 'max_margin_usd', 'max_notional_krw', 'days_over_live_loss_limit',
          'trades_over_live_notional_cap', 'trades_planned_loss_over_budget', 'max_stop_overshoot_usd', 'blocked_total',
          'days_traded', 'mean_quantity')


def forced_rows(root, d, config, min_train_days):
    """The forced walk-forward choice of research/backtest.research for H1: one parameter row per OOS day."""
    inst, rows, days = d['inst'], d['rows'], d['days']
    order = sorted(days)
    fill = bt.Fill(config, root)
    table = []
    for h_params, e_params in bt.grid('H1'):
        exit_config = {**config['strategy']['exit'], **e_params}
        signals = bt.generate(root, inst, rows, days, config, 'H1', h_params, exit_config)
        per_day = {day: bt.simulate_day(signals[day], rows, inst, config, fill, exit_config) for day in order}
        table.append({'h': h_params, 'e': e_params, 'signals': signals, 'per_day': per_day, 'exit': exit_config})
    picks = []
    for k in range(min_train_days, len(order)):
        past = order[:k]
        ranked = [(bt.score([t for day in past for t in row['per_day'][day]]), i) for i, row in enumerate(table)]
        ranked = [x for x in ranked if x[0] is not None]
        row = table[max(ranked)[1]] if ranked else table[0]
        day = order[k]
        picks.append({'day': day, 'signals': row['signals'][day], 'exit': row['exit'], 'baseline': row['per_day'][day],
                      'params': {**row['h'], **row['e']}})
    return picks


def items(root, d, fill, pick):
    return [{'i': i, 's': s, 'rows': d['rows'], 'inst': d['inst'], 'fill': fill, 'exit': pick['exit']} for i, s in pick['signals']]


def combine(per_root, scores, roles):
    """Both roots in one time-ordered list per day; ties go to the higher edge score, then the primary root."""
    days = {}
    for root, day_items in per_root.items():
        for day, rows in day_items.items():
            days.setdefault(day, []).extend(rows)
    for day, rows in days.items():
        rows.sort(key=lambda x: (x['rows'][x['i']]['t'], -scores[x['s']['root']], 0 if roles[x['s']['root']] == 'primary' else 1))
    return days


def run_policy(day_items, config, policy, account):
    trades, blocked = [], []
    for day in sorted(day_items):
        t, b = replay_day(day_items[day], config, policy, account)
        trades += t
        blocked += b
    return trades, blocked


def same_trades(a, b):
    keys = ('entry_time', 'exit_time', 'entry', 'exit', 'reason', 'gross_usd', 'net_usd', 'signal_id')
    return len(a) == len(b) and all(all(x[k] == y[k] for k in keys) for x, y in zip(a, b))


def policies(q, config, slip_neutral, slip_cons, cap_krw):
    limit = config['risk']['strategy_loss_limit_usd']
    return {
        'B_slippage': Policy('B_slippage', q, loss_limit_usd=limit * q, slip=slip_neutral),
        'B_slippage_conservative': Policy('B_slippage_conservative', q, loss_limit_usd=limit * q, slip=slip_cons, stop_extra_ticks=2 if q > 1 else 0),
        'C_limit_150': Policy('C_limit_150', q, loss_limit_usd=limit, intratrade_limit=True, slip=slip_neutral),
        'D_budget_scaled': Policy('D_budget_scaled', q, loss_limit_usd=limit * q, intratrade_limit=True, slip=slip_neutral),
        'E_margin_notional': Policy('E_margin_notional', q, loss_limit_usd=limit, intratrade_limit=True, slip=slip_neutral,
                                    max_gross_krw=cap_krw, margin_check=True),
        'E_stress': Policy('E_stress', q, loss_limit_usd=limit, intratrade_limit=True, slip=slip_cons, stop_extra_ticks=2 if q > 1 else 0,
                           max_gross_krw=cap_krw, margin_check=True),
        'LIVE_CONFIG_AS_IS': Policy('LIVE_CONFIG_AS_IS', q, loss_limit_usd=limit, intratrade_limit=True, slip=slip_neutral,
                                    max_gross_krw=cap_krw, margin_check=True, max_contracts=config['risk']['max_contracts']),
    }


def quote_policy(q, config, slip_neutral, cap_krw, seed):
    return Policy('F_actual_path', q, loss_limit_usd=config['risk']['strategy_loss_limit_usd'], intratrade_limit=True, slip=slip_neutral,
                  max_gross_krw=cap_krw, margin_check=True, quote_pass=slip_neutral.pass_probability, seed=seed)


def adaptive_policies(config, slip_neutral, cap_krw):
    limit = config['risk']['strategy_loss_limit_usd']
    out = {}
    for budget in (50, 75, 100):
        out['ADAPTIVE_R%d_live_caps' % budget] = Policy('ADAPTIVE_R%d_live_caps' % budget, 'ADAPTIVE', loss_limit_usd=limit, intratrade_limit=True,
                                                         slip=slip_neutral, max_gross_krw=cap_krw, margin_check=True, risk_per_trade_usd=budget)
        out['ADAPTIVE_R%d_cap_lifted_offline' % budget] = Policy('ADAPTIVE_R%d_cap_lifted_offline' % budget, 'ADAPTIVE', loss_limit_usd=limit,
                                                                  intratrade_limit=True, slip=slip_neutral, margin_check=True, risk_per_trade_usd=budget)
    return out


MIXES = {'MIX_MGC1_MCL2': {'MGC': 1, 'MCL': 2}, 'MIX_MGC1_MCL3': {'MGC': 1, 'MCL': 3}}


def mix_policy(name, config, slip_neutral, cap_krw, seed=None):
    """One gold contract (the notional cap allows no more) with 2 or 3 crude contracts; live caps and loss limit."""
    return Policy(name, MIXES[name], loss_limit_usd=config['risk']['strategy_loss_limit_usd'], intratrade_limit=True, slip=slip_neutral,
                  max_gross_krw=cap_krw, margin_check=True, quote_pass=None if seed is None else slip_neutral.pass_probability,
                  seed=seed or 0)


def monte_row(scope, scenario, quantity, runs):
    nets = [m['net_usd'] for m in runs]
    return {'scope': scope, 'scenario': scenario, 'quantity': quantity, 'seeds': len(runs),
            'net_usd_mean': round(sum(nets) / len(nets), 2), 'net_usd_p05': quantile(nets, 0.05), 'net_usd_p50': quantile(nets, 0.5),
            'net_usd_p95': quantile(nets, 0.95), 'p_net_positive': round(sum(1 for x in nets if x > 0) / len(nets), 4),
            'trades_mean': round(sum(m['trades'] for m in runs) / len(runs), 2),
            'max_drawdown_usd_mean': round(sum(m['max_drawdown_usd'] for m in runs) / len(runs), 2),
            'max_drawdown_usd_p95': quantile([m['max_drawdown_usd'] for m in runs], 0.95),
            'worst_day_usd_mean': round(sum(m['worst_day_usd'] for m in runs) / len(runs), 2),
            'worst_day_usd_p05': quantile([m['worst_day_usd'] for m in runs], 0.05),
            'max_margin_usd': max(m['max_margin_usd'] for m in runs), 'max_notional_krw': max(m['max_notional_krw'] for m in runs),
            'blocked_quote_size_mean': round(sum(m['blocked'].get('QUOTE_SIZE', 0) for m in runs) / len(runs), 2),
            'blocked_notional_cap_mean': round(sum(m['blocked'].get('NOTIONAL_CAP', 0) for m in runs) / len(runs), 2),
            'blocked_total_mean': round(sum(m['blocked_total'] for m in runs) / len(runs), 2)}


def quantile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))]


def experiments(scopes, config, account, slip_neutral, slip_cons, cap_krw, seeds=SEEDS):
    """summary rows, trade rows and Monte-Carlo rows for every scope / scenario / quantity."""
    limit = config['risk']['strategy_loss_limit_usd']
    kw = {'equity_usd': account.equity_usd, 'live_limit_usd': limit, 'live_cap_krw': cap_krw}
    summary, ledger, monte, paths = [], [], [], []
    for scope, day_items in scopes.items():
        base_trades, base_blocked = run_policy(day_items, config, Policy.baseline(config), account)
        base_ids = [t['signal_id'] for t in base_trades]
        for q in QUANTITIES:
            linear = [{**t, 'quantity': q, **{k: round(t[k] * q, 4) for k in ('gross_usd', 'fees_usd', 'spread_cost_usd', 'slippage_cost_usd',
                                                                                 'net_usd', 'mae_usd', 'mfe_usd', 'notional_krw', 'margin_usd',
                                                                                 'planned_loss_usd')}} for t in base_trades]
            results = {'A_linear': (linear, base_blocked)}
            for name, policy in policies(q, config, slip_neutral, slip_cons, cap_krw).items():
                results[name] = run_policy(day_items, config, policy, account)
            for name, (trades, blocked) in results.items():
                m = summarize(trades, blocked, **kw)
                summary.append({'scope': scope, 'scenario': name, 'quantity': q, **{k: m[k] for k in FIELDS}, 'blocked': json.dumps(m['blocked'], sort_keys=True)})
                ids = [t['signal_id'] for t in trades]
                paths.append({'scope': scope, 'scenario': name, 'quantity': q, 'same_path_as_1_contract': ids == base_ids,
                              'trades_only_in_baseline': len(set(base_ids) - set(ids)), 'trades_only_in_this_path': len(set(ids) - set(base_ids)),
                              'exit_reason_changes': sum(1 for t in trades for b in base_trades if b['signal_id'] == t['signal_id'] and b['reason'] != t['reason'])})
                ledger += [{'scope': scope, 'scenario': name, 'size': q, **{k: v for k, v in t.items() if k != 'size_cuts'}} for t in trades]
            runs = [summarize(*run_policy(day_items, config, quote_policy(q, config, slip_neutral, cap_krw, seed), account), **kw) for seed in range(seeds)]
            monte.append(monte_row(scope, 'F_actual_path', q, runs))
        extra = dict(adaptive_policies(config, slip_neutral, cap_krw))
        if ':' not in scope:                                         # per-root mixes only make sense on the shared account
            for name in MIXES:
                extra[name] = mix_policy(name, config, slip_neutral, cap_krw)
                runs = [summarize(*run_policy(day_items, config, mix_policy(name, config, slip_neutral, cap_krw, seed + 1), account), **kw)
                        for seed in range(seeds)]
                monte.append(monte_row(scope, name + '_F_actual_path', 'mixed', runs))
        for name, policy in extra.items():
            trades, blocked = run_policy(day_items, config, policy, account)
            m = summarize(trades, blocked, **kw)
            summary.append({'scope': scope, 'scenario': name, 'quantity': 'mixed' if name in MIXES else 'adaptive', **{k: m[k] for k in FIELDS},
                            'blocked': json.dumps(m['blocked'], sort_keys=True)})
            ledger += [{'scope': scope, 'scenario': name, 'size': 'mixed' if name in MIXES else 'adaptive', **{k: v for k, v in t.items() if k != 'size_cuts'}} for t in trades]
    return summary, ledger, monte, paths


def feasibility(data, config, account, depth, cap_krw, prices, max_risk_ticks):
    """Which hard constraint binds for each root and quantity (current live configuration)."""
    rows = []
    limit = config['risk']['strategy_loss_limit_usd']
    for root, d in data.items():
        inst, fill = d['inst'], bt.Fill(config, root)
        for q in QUANTITIES:
            notional = prices[root] * inst['multiplier'] * q * account.usdkrw
            margin = account.margins[root] * q
            cost = 2 * fill.fee + (fill.spread + 2 * fill.slip) * inst['tick_value']
            worst = q * (max_risk_ticks[root] * inst['tick_value'] + cost)
            checks = {'max_contracts_config': q <= config['risk']['max_contracts'], 'notional_cap': notional <= cap_krw,
                      'margin': account.equity_usd >= margin + 100, 'planned_loss_within_150': worst <= limit}
            rows.append({'root': root, 'symbol': inst['symbol'], 'quantity': q, 'reference_price': prices[root],
                         'notional_krw': round(notional), 'notional_cap_krw': cap_krw, 'notional_ok': checks['notional_cap'],
                         'margin_usd': margin, 'margin_ok': checks['margin'],
                         'max_contracts_config': config['risk']['max_contracts'], 'max_contracts_ok': checks['max_contracts_config'],
                         'p_quote_size_buy': depth[root]['BUY'][str(q)]['p_best_size_ge_q'], 'p_quote_size_sell': depth[root]['SELL'][str(q)]['p_best_size_ge_q'],
                         'worst_planned_loss_usd': round(worst, 2), 'planned_loss_within_150': checks['planned_loss_within_150'],
                         'executable_today': all(checks.values()),
                         'executable_if_only_max_contracts_raised': all(v for k, v in checks.items() if k != 'max_contracts_config'),
                         'binding': ','.join(k for k, v in checks.items() if not v) or 'none'})
    return rows


def rehearsal_ledger(data, account, slip_neutral, slip_cons, cap_krw):
    """The five real 2026-11-12 fills: reproduce +197 and scale them (same signals, same fills)."""
    path = ROOT / 'results' / LIVE_RUN / 'pnl.csv'
    fills = list(csv.DictReader(path.open(encoding='utf-8')))
    out, check = [], 0.0
    for r in fills:
        inst = data[r['root']]['inst']
        sign = 1 if r['direction'] == 'LONG' else -1
        gross = (float(r['exit_price']) - float(r['entry_price'])) * sign * inst['multiplier'] * int(r['quantity'])
        check += gross - float(r['fee_actual_usd'])
        assert abs(gross - float(r['gross_usd'])) < 1e-6 and abs(gross - float(r['fee_actual_usd']) - float(r['net_usd'])) < 1e-6
    rows = []
    for q in QUANTITIES:
        for name, slip, capped in (('A_linear', None, False), ('B_slippage', slip_neutral, False), ('B_slippage_conservative', slip_cons, False),
                                   ('E_margin_notional', slip_neutral, True), ('E_stress', slip_cons, True)):
            net = gross_total = fees = 0.0
            taken = blocked = 0
            for r in fills:
                inst = data[r['root']]['inst']
                notional = float(r['entry_price']) * inst['multiplier'] * q * account.usdkrw
                if capped and notional > cap_krw:
                    blocked += 1
                    continue
                sign = 1 if r['direction'] == 'LONG' else -1
                extra = 0.0 if slip is None or q == 1 else slip.extra(r['root'], q)
                gross = ((float(r['exit_price']) - float(r['entry_price'])) * sign * inst['multiplier'] - 2 * extra * inst['tick_value']) * q
                fee = float(r['fee_actual_usd']) * q
                gross_total, fees, net, taken = gross_total + gross, fees + fee, net + gross - fee, taken + 1
            rows.append({'scenario': name, 'quantity': q, 'trades': taken, 'blocked_by_notional_cap': blocked, 'gross_usd': round(gross_total, 2),
                         'fees_usd': round(fees, 2), 'net_usd': round(net, 2), 'return_pct': round(100 * net / account.equity_usd, 4),
                         'basis': 'real fills x quantity; blocked trades removed, no replacement trades'})
    return round(check, 2), rows


def merged_rows(root, inst, base, evening):
    series, _ = bars_mod.load_history(Path(base) / (root + '.jsonl'), inst['symbol'], inst['exchange_code'])
    late, _ = bars_mod.load_history(Path(evening) / (root + '.jsonl'), inst['symbol'], inst['exchange_code'])
    index = {b['start']: b for b in series}
    revised = sum(1 for b in late if b['start'] in index and any(index[b['start']][k] != b[k] for k in ('open', 'high', 'low', 'close', 'volume')))
    index.update({b['start']: b for b in late})
    return build([index[k] for k in sorted(index)]), revised


def rehearsal_replay(data, config, account, slip_neutral, slip_cons, cap_krw, args, scores, roles):
    """Replay 2026-11-12 from recorded bars with the live parameters, entries from the live start (15:42 KST)."""
    live = json.loads((ROOT / 'results' / LIVE_RUN / 'summary.json').read_text(encoding='utf-8'))
    per_root, info = {}, {}
    for root, d in data.items():
        rows, revised = merged_rows(root, d['inst'], args.history, args.evening)
        days = bt.day_windows(rows, config)
        day = [x for x in days if x.isoformat() == '2026-11-12']
        if not day:
            return None
        params = live['live_params'][root + ':H1']
        exit_config = {**config['strategy']['exit'], **params['exit']}
        signals = bt.generate(root, d['inst'], rows, {day[0]: days[day[0]]}, config, 'H1', params['h'], exit_config)[day[0]]
        signals = [(i, s) for i, s in signals if rows[i]['t'].astimezone(KST).time() >= time(15, 42)]
        fill = bt.Fill(config, root)
        per_root[root] = {day[0]: [{'i': i, 's': s, 'rows': rows, 'inst': d['inst'], 'fill': fill, 'exit': exit_config} for i, s in signals]}
        info[root] = {'signals_from_1542': len(signals), 'revised_bars_between_files': revised, 'params': params}
    scopes = {'REHEARSAL_20261112_COMBINED': combine(per_root, scores, roles)}
    summary, ledger, monte, paths = experiments(scopes, config, account, slip_neutral, slip_cons, cap_krw)
    return {'summary': summary, 'ledger': ledger, 'monte': monte, 'paths': paths, 'info': info}


def write_csv(path, rows):
    if not rows:
        return
    keys = list(rows[0])
    for r in rows:
        keys += [k for k in r if k not in keys]
    with Path(path).open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def daily(ledger):
    """Net P&L per KST day for every scope / scenario / size."""
    days = {}
    for t in ledger:
        key = (t['scope'], t['scenario'], t['size'], t['entry_time'][:10])
        row = days.setdefault(key, {'scope': key[0], 'scenario': key[1], 'size': key[2], 'day': key[3], 'trades': 0, 'net_usd': 0.0})
        row['trades'] += 1
        row['net_usd'] = round(row['net_usd'] + t['net_usd'], 4)
    return [days[k] for k in sorted(days, key=lambda x: tuple(str(v) for v in x))]


def main(argv=None):
    p = ArgumentParser()
    p.add_argument('--discovery', default=str(DATA / 'discovery_20261112_mgcmcl' / 'discovery.json'))
    p.add_argument('--history', default=str(DATA / 'history_20261112_mgcmcl'))
    p.add_argument('--evening', default=str(DATA / 'history_20261112_mgcmcl_evening'))
    p.add_argument('--capture', default=str(DATA / 'clock_20261112_mgcmcl' / 'capture.jsonl'))
    p.add_argument('--out', default=str(HERE / 'results_20261112'))
    p.add_argument('--min-train-days', type=int, default=8)
    args = p.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    config = load_config()
    data = bt.load(Namespace(discovery=args.discovery, history=args.history, roots='MGC,MCL'), config)
    readiness = json.loads((ROOT / 'results' / 'readiness.json').read_text(encoding='utf-8'))
    account = Account(float(readiness['deposit']['dps_tot_amt']) if 'dps_tot_amt' in readiness.get('deposit', {}) else 100000.0,
                      readiness['usdkrw'], {root: readiness['instruments'][root]['margin_usd'] for root in data})
    cap_krw = config['risk']['max_gross_krw']
    edge = json.loads((ROOT / 'results' / 'research_20261112' / 'edge.json').read_text(encoding='utf-8'))
    scores = {root: edge['cells'][root + ':H1']['score'] for root in data}
    roles = {root: config['universe'][root]['role'] for root in data}

    # ---- book depth (estimate) ----
    depth_path = out / 'book_depth.json'
    if Path(args.capture).is_file():
        depth = depth_mod.build(args.capture, {root: {'symbol': d['inst']['symbol'], 'tick': d['inst']['tick']} for root, d in data.items()})
        depth_path.write_text(json.dumps({'source': 'NH DEMO FB capture 2026-11-12 15:07-15:12 KST (about 303 s); ESTIMATE', 'roots': depth},
                                         indent=2), encoding='utf-8', newline='\n')
    else:
        depth = json.loads(depth_path.read_text(encoding='utf-8'))['roots']
    base_slip = config['costs']['slippage_ticks']
    slip_neutral = depth_mod.SlipModel(depth, base_slip, 'neutral')
    slip_cons = depth_mod.SlipModel(depth, base_slip, 'conservative')

    # ---- 1-contract baseline must be reproduced exactly ----
    per_root, verification, max_risk_ticks, prices = {}, {}, {}, {}
    for root, d in data.items():
        picks = forced_rows(root, d, config, args.min_train_days)
        fill = bt.Fill(config, root)
        per_root[root] = {pick['day']: items(root, d, fill, pick) for pick in picks}
        committed = [json.loads(x) for x in (ROOT / 'results' / 'research_20261112' / ('oos_trades_%s_H1.jsonl' % root)).read_text(encoding='utf-8').splitlines()]
        recomputed = [t for pick in picks for t in pick['baseline']]
        replayed, _ = run_policy(per_root[root], config, Policy.baseline(config), account)
        verification[root + ':H1'] = {
            'committed_trades': len(committed), 'committed_net_usd': round(sum(t['net_usd'] for t in committed), 2),
            'recomputed_equals_committed': same_trades(recomputed, committed),
            'sizing_engine_equals_committed': same_trades(replayed, committed),
            'sizing_engine_net_usd': round(sum(t['net_usd'] for t in replayed), 2), 'oos_days': len(picks)}
        max_risk_ticks[root] = max(t['risk_ticks'] for t in committed)
        prices[root] = float(readiness['instruments'][root]['book']['ask'])
    scopes = {root + ':H1': v for root, v in per_root.items()}
    scopes['COMBINED_ACCOUNT'] = combine(per_root, scores, roles)

    summary, ledger, monte, paths = experiments(scopes, config, account, slip_neutral, slip_cons, cap_krw)
    reproduced, rehearsal = rehearsal_ledger(data, account, slip_neutral, slip_cons, cap_krw)
    verification['rehearsal_20261112'] = {'reproduced_net_usd_from_fills': reproduced, 'expected_net_usd': 197.0, 'match': reproduced == 197.0}
    replay = rehearsal_replay(data, config, account, slip_neutral, slip_cons, cap_krw, args, scores, roles) if Path(args.evening).is_dir() else None
    if replay:
        verification['rehearsal_20261112']['bar_replay'] = replay['info']
        write_csv(out / 'rehearsal_20261112_bar_replay_summary.csv', replay['summary'])
        write_csv(out / 'rehearsal_20261112_bar_replay_trades.csv', replay['ledger'])
        write_csv(out / 'rehearsal_20261112_bar_replay_montecarlo.csv', replay['monte'])
        write_csv(out / 'rehearsal_20261112_bar_replay_paths.csv', replay['paths'])
    write_csv(out / 'sizing_summary.csv', summary)
    write_csv(out / 'sizing_trades.csv', ledger)
    write_csv(out / 'sizing_daily.csv', daily(ledger))
    write_csv(out / 'sizing_montecarlo_quote_size.csv', monte)
    write_csv(out / 'sizing_paths.csv', paths)
    write_csv(out / 'rehearsal_20261112_fill_scaling.csv', rehearsal)
    write_csv(out / 'feasibility.csv', feasibility(data, config, account, depth, cap_krw, prices, max_risk_ticks))
    facts = {'account_equity_usd': account.equity_usd, 'usdkrw': account.usdkrw, 'margins_usd': account.margins, 'notional_cap_krw': cap_krw,
             'strategy_loss_limit_usd': config['risk']['strategy_loss_limit_usd'], 'max_contracts_config': config['risk']['max_contracts'],
             'reference_prices': prices, 'max_risk_ticks_in_oos': max_risk_ticks, 'edge_scores': scores,
             'instruments': {root: {k: d['inst'][k] for k in ('symbol', 'tick', 'tick_value', 'multiplier')} for root, d in data.items()},
             'costs': config['costs'], 'quantities': list(QUANTITIES), 'monte_carlo_seeds': SEEDS,
             'data_basis': {'measured': ['tick, multiplier (NH master)', 'margin per contract (NH published table)', 'usdkrw (NH deposit ref_exrt)',
                                         'fees 2 USD per side (deposit delta, MGC and MCL)', 'notional cap and loss limit (config/default.json)',
                                         '2026-11-12 fills (masked DEMO ledger)', '1-minute OHLCV bars (NH chart-minute)'],
                            'estimated': ['book depth and quote-size pass rates (one 303 s FB capture)', 'slippage for more than 1 contract (depth walk)',
                                          'intrabar order of stop and target (stop first)', 'spread per root (fixed from the 2026-11-12 observation)']}}
    (out / 'verification.json').write_text(json.dumps(verification, indent=2, default=str), encoding='utf-8', newline='\n')
    (out / 'facts.json').write_text(json.dumps(facts, indent=2), encoding='utf-8', newline='\n')
    print(json.dumps(verification, indent=2, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
