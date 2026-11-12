"""Final contract-size study for the 2026-11-13 contest (offline, no orders, no NH calls).

    python -m week03.competition.research_sizing.final.study

Inputs: recorded NH minute bars, the committed 1-contract OOS ledgers, the masked 2026-11-12 DEMO
ledger, the 303 s FB book capture, and the read-only NH snapshot taken by snapshot.py
(results/nh_snapshot_20261112.json). The H1 signals and exit rules are the committed ones; only
quantity, limits and fill assumptions change.
"""
from argparse import ArgumentParser, Namespace
from datetime import time
from pathlib import Path
import csv
import json

from ...common import KST, ROOT, load_config
from ...research import backtest as bt
from .. import depth as depth_mod
from ..engine import Account, Policy, summarize
from ..run import DATA, LIVE_RUN, combine, forced_rows, items, merged_rows, quantile, run_policy, same_trades, write_csv

HERE = Path(__file__).resolve().parent
OUT = HERE / 'results'
QUANTITIES = (1, 2, 3, 5, 8, 10)
CAPS = {'A_1e8': 1e8, 'B_2e8': 2e8, 'C_3e8': 3e8, 'D_5e8': 5e8, 'E_risk_based': None}
BUDGETS = (150, 300, 500, 750, 1000)
SEEDS = 100
MODES = ('base', 'conservative', 'extreme')
PARTIAL = (0.2, 0.5)                    # extreme mode: 20 % of entries fill only half (no NH evidence either way)
CODE_MAX_CONTRACTS, CODE_MAX_LOSS_LIMIT = 3, 500    # common.load_config rejects larger values
EXECUTION_SCOPES = ('COMBINED_ACCOUNT', 'REHEARSAL_20261112', 'MGC:H1', 'REHEARSAL_MGC_ONLY')
METRICS = ('trades', 'net_usd', 'mean_net_usd', 'win_rate', 'max_drawdown_usd', 'worst_day_usd', 'worst_trade_usd', 'max_planned_loss_usd',
           'return_pct', 'max_margin_usd', 'max_notional_krw', 'max_stop_overshoot_usd', 'blocked_total', 'days_traded', 'mean_quantity')


class Slip(depth_mod.SlipModel):
    """Depth-walk slippage up to 10 contracts. base: mean walk; conservative: p90 walk + 1 tick; extreme: p90 walk + 2 ticks.
    The added ticks apply to every quantity, including 1 contract."""

    ADD = {'base': 0, 'conservative': 1, 'extreme': 2}

    def extra(self, root, quantity):
        d = self.depth[root]
        q = str(min(int(quantity), 10))
        key = 'extra_ticks_mean' if self.mode == 'base' else 'extra_ticks_p90'
        walk = (d['BUY'][q][key] + d['SELL'][q][key]) / 2 if quantity > 1 else 0.0
        return walk + self.ADD[self.mode]

    def __call__(self, root, quantity):
        return self.base + self.extra(root, quantity)

    def pass_probability(self, root, side, quantity):
        return self.depth[root][side][str(min(int(quantity), 10))]['p_best_size_ge_q']


def admitting_cap(q, unit_krw):
    """Smallest notional-cap scenario that lets q MGC contracts through (E has no notional cap)."""
    for name, cap in CAPS.items():
        if cap is None or q * unit_krw <= cap:
            return name
    return 'E_risk_based'


def scaled_budget(q):
    """Smallest candidate budget of at least 150 USD per contract (1000 at most)."""
    return next((b for b in BUDGETS if b >= 150 * q), BUDGETS[-1])


def make_policy(name, q, *, cap, budget, slip=None, stop_extra=0, quote=None, seed=0, partial=None):
    """Live risk rules (loss budget incl. unrealized, consecutive losses, 6 trades, cooldown, 17:50 / 17:55) plus the cap scenario.
    E_risk_based replaces the notional cap with a per-trade limit: q x (stop + costs + stop delay) <= budget / 3."""
    cap_krw = CAPS[cap]
    return Policy(name, q, loss_limit_usd=budget, intratrade_limit=True, max_gross_krw=cap_krw, margin_check=True, slip=slip,
                  quote_pass=quote, seed=seed, stop_extra_ticks=stop_extra, partial=partial,
                  max_planned_loss_usd=budget / 3 if cap_krw is None else None)


def extra_metrics(trades, budget):
    by_day = {}
    for t in trades:
        by_day[t['entry_time'][:10]] = by_day.get(t['entry_time'][:10], 0.0) + t['net_usd']
    intraday = min((t.get('realized_before_usd', 0.0) + t['mae_usd'] for t in trades), default=0.0)
    over = [-v - budget for v in by_day.values() if v < -budget]
    days = len(by_day)
    return {'days_over_budget': len(over), 'max_overshoot_beyond_budget_usd': round(max(over), 2) if over else 0.0,
            'max_intraday_unrealized_usd': round(intraday, 2), 'best_day_usd': round(max(by_day.values()), 2) if by_day else 0.0,
            'mean_day_usd': round(sum(by_day.values()) / days, 2) if days else 0.0,
            'positive_days': sum(1 for v in by_day.values() if v > 0)}


def row(scope, experiment, q, cap, budget, trades, blocked, account, base_ids):
    m = summarize(trades, blocked, equity_usd=account.equity_usd, live_limit_usd=budget, live_cap_krw=CAPS[cap] or float('inf'))
    ids = [t['signal_id'] for t in trades]
    return {'scope': scope, 'experiment': experiment, 'quantity': q, 'notional_cap': cap, 'loss_budget_usd': budget,
            **{k: m[k] for k in METRICS}, **extra_metrics(trades, budget), 'blocked': json.dumps(m['blocked'], sort_keys=True),
            'same_path_as_1_contract': ids == base_ids}


def monte(day_items, config, account, make, budget, seeds=SEEDS):
    """Quote-size gate (and partial fills in extreme mode) drawn per signal with sha256-seeded Bernoulli trials."""
    runs = []
    for seed in range(seeds):
        trades, blocked = run_policy(day_items, config, make(seed), account)
        m = summarize(trades, blocked, equity_usd=account.equity_usd, live_limit_usd=budget, live_cap_krw=float('inf'))
        runs.append({**m, **extra_metrics(trades, budget)})
    nets = [r['net_usd'] for r in runs]
    return {'mc_seeds': seeds, 'mc_net_mean': round(sum(nets) / seeds, 2), 'mc_net_p05': quantile(nets, 0.05), 'mc_net_p50': quantile(nets, 0.5),
            'mc_net_p95': quantile(nets, 0.95), 'mc_p_net_positive': round(sum(1 for x in nets if x > 0) / seeds, 3),
            'mc_trades_mean': round(sum(r['trades'] for r in runs) / seeds, 2),
            'mc_mdd_p95': quantile([r['max_drawdown_usd'] for r in runs], 0.95),
            'mc_worst_day_p05': quantile([r['worst_day_usd'] for r in runs], 0.05),
            'mc_days_over_budget_mean': round(sum(r['days_over_budget'] for r in runs) / seeds, 2),
            'mc_quote_size_blocks_mean': round(sum(r['blocked'].get('QUOTE_SIZE', 0) for r in runs) / seeds, 2)}


def linear(base_trades, q):
    keys = ('gross_usd', 'fees_usd', 'spread_cost_usd', 'slippage_cost_usd', 'net_usd', 'mae_usd', 'mfe_usd', 'notional_krw', 'margin_usd',
            'planned_loss_usd', 'realized_before_usd')
    return [{**t, 'quantity': q, **{k: round(t[k] * q, 4) for k in keys}} for t in base_trades]


def window_rows(rows):
    return [r for r in rows if time(15, 0) <= r['start'].astimezone(KST).time() < time(18, 0)]


def adverse_moves(data):
    """One-minute adverse excursions (ticks) inside the 15:00-18:00 window: the stop-delay and spike stress inputs."""
    out = {}
    for root, d in data.items():
        tick = d['inst']['tick']
        rows = window_rows(d['rows'])
        moves = sorted(max(r['open'] - r['low'], r['high'] - r['open']) / tick for r in rows)
        five = sorted(abs(b['open'] - a['open']) / tick for a, b in zip(rows, rows[5:]) if (b['start'] - a['start']).total_seconds() == 300)
        out[root] = {'bars': len(moves), 'one_min_p50': round(quantile(moves, 0.5), 1), 'one_min_p95': round(quantile(moves, 0.95), 1),
                     'one_min_p99': round(quantile(moves, 0.99), 1), 'one_min_max': round(moves[-1], 1),
                     'five_min_p99': round(quantile(five, 0.99), 1), 'five_min_max': round(five[-1], 1)}
    return out


def day_regimes(data, extended=None):
    """Efficiency ratio of each root's 15:00-18:00 path: |net move| / sum of |minute moves|.

    The first rule (TREND if ER >= 0.3, fixed before looking) put every day into RANGE, including 2026-11-12
    (gold -514 ticks, ER 0.27), because one-minute noise keeps ER low. Days are therefore ranked per root:
    top third TREND, bottom third RANGE, the rest MIXED. Both labels are kept in the output.
    """
    out = {}
    for root, d in data.items():
        days = {}
        for r in window_rows((extended or {}).get(root) or d['rows']):
            days.setdefault(r['start'].astimezone(KST).date().isoformat(), []).append(r)
        for day, rows in days.items():
            path = sum(abs(b['close'] - a['close']) for a, b in zip(rows, rows[1:]))
            er = abs(rows[-1]['close'] - rows[0]['open']) / path if path else 0.0
            out[(root, day)] = {'er': round(er, 3), 'regime_fixed_0_3': 'TREND' if er >= 0.3 else 'RANGE', 'bars': len(rows),
                                'move_ticks': round((rows[-1]['close'] - rows[0]['open']) / d['inst']['tick'], 1)}
        ranked = sorted(v['er'] for (r, _), v in out.items() if r == root)
        low, high = quantile(ranked, 1 / 3), quantile(ranked, 2 / 3)
        for (r, _), v in out.items():
            if r == root:
                v['regime'] = 'TREND' if v['er'] >= high else 'RANGE' if v['er'] <= low else 'MIXED'
                v['er_rank_pct'] = round(100 * sum(1 for x in ranked if x <= v['er']) / len(ranked))
    return out


def rehearsal_items(data, config, args, scores, roles):
    """2026-11-12 from recorded bars with the live parameters, entries from the live start (15:42 KST)."""
    live = json.loads((ROOT / 'results' / LIVE_RUN / 'summary.json').read_text(encoding='utf-8'))
    per_root, extended = {}, {}
    for root, d in data.items():
        rows, _ = merged_rows(root, d['inst'], args.history, args.evening)
        days = bt.day_windows(rows, config)
        day = [x for x in days if x.isoformat() == '2026-11-12'][0]
        params = live['live_params'][root + ':H1']
        exit_config = {**config['strategy']['exit'], **params['exit']}
        signals = bt.generate(root, d['inst'], rows, {day: days[day]}, config, 'H1', params['h'], exit_config)[day]
        signals = [(i, s) for i, s in signals if rows[i]['t'].astimezone(KST).time() >= time(15, 42)]
        per_root[root] = {day: [{'i': i, 's': s, 'rows': rows, 'inst': d['inst'], 'fill': bt.Fill(config, root), 'exit': exit_config}
                                for i, s in signals]}
        extended[root] = rows
    return combine(per_root, scores, roles), extended, per_root


def rehearsal_fills(data):
    fills = list(csv.DictReader((ROOT / 'results' / LIVE_RUN / 'pnl.csv').open(encoding='utf-8')))
    net, by_root = 0.0, {}
    for r in fills:
        sign = 1 if r['direction'] == 'LONG' else -1
        value = ((float(r['exit_price']) - float(r['entry_price'])) * sign * data[r['root']]['inst']['multiplier'] * int(r['quantity'])
                 - float(r['fee_actual_usd']))
        net += value
        cell = by_root.setdefault(r['root'], {'trades': 0, 'net_usd': 0.0})
        cell['trades'] += 1
        cell['net_usd'] = round(cell['net_usd'] + value, 2)
    return round(net, 2), by_root


def main(argv=None):
    p = ArgumentParser()
    p.add_argument('--discovery', default=str(DATA / 'discovery_20261112_mgcmcl' / 'discovery.json'))
    p.add_argument('--history', default=str(DATA / 'history_20261112_mgcmcl'))
    p.add_argument('--evening', default=str(DATA / 'history_20261112_mgcmcl_evening'))
    p.add_argument('--capture', default=str(DATA / 'clock_20261112_mgcmcl' / 'capture.jsonl'))
    p.add_argument('--snapshot', default=str(OUT / 'nh_snapshot_20261112.json'))
    p.add_argument('--seeds', type=int, default=SEEDS)
    p.add_argument('--out', default=str(OUT))
    args = p.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    config = load_config()
    snap = json.loads(Path(args.snapshot).read_text(encoding='utf-8'))
    data = bt.load(Namespace(discovery=args.discovery, history=args.history, roots='MGC,MCL'), config)
    equity = float(snap['deposit']['tot_acc_aset_wth_amt'])
    margins = {r: float(snap['instruments'][r]['public_margin']['ctr_mrgn_amt']) for r in data}
    maint = {r: float(snap['instruments'][r]['public_margin']['mtn_mrgn']) for r in data}
    account = Account(equity, snap['usdkrw'], margins)
    prices = {r: float(snap['instruments'][r]['book']['ask'][0][0]) for r in data}
    unit_krw = {r: (prices[r] + data[r]['inst']['tick']) * data[r]['inst']['multiplier'] * account.usdkrw for r in data}
    edge = json.loads((ROOT / 'results' / 'research_20261112' / 'edge.json').read_text(encoding='utf-8'))
    scores = {r: edge['cells'][r + ':H1']['score'] for r in data}
    roles = {r: config['universe'][r]['role'] for r in data}

    symbols = {d['inst']['symbol']: d['inst']['tick'] for d in data.values()}
    snaps = depth_mod.snapshots(args.capture, symbols)
    depth = {r: depth_mod.statistics(snaps[d['inst']['symbol']], quantities=tuple(range(1, 11))) for r, d in data.items()}
    slips = {m: Slip(depth, config['costs']['slippage_ticks'], m) for m in MODES}
    moves = adverse_moves(data)

    def stop_ticks(mode, root=None):
        """Stop delay in ticks: 0 / 2 / each root's p95 one-minute adverse move ({root: ticks} when root is None)."""
        if mode != 'extreme':
            return {'base': 0, 'conservative': 2}[mode]
        return moves[root]['one_min_p95'] if root else {r: moves[r]['one_min_p95'] for r in data}

    # ---- baselines ----
    per_root, verification, risk_ticks = {}, {}, {}
    for root, d in data.items():
        picks = forced_rows(root, d, config, 8)
        fill = bt.Fill(config, root)
        per_root[root] = {pk['day']: items(root, d, fill, pk) for pk in picks}
        path = ROOT / 'results' / 'research_20261112' / ('oos_trades_%s_H1.jsonl' % root)
        committed = [json.loads(x) for x in path.read_text(encoding='utf-8').splitlines()]
        replayed, _ = run_policy(per_root[root], config, Policy.baseline(config), account)
        verification[root + ':H1'] = {'committed_trades': len(committed), 'committed_net_usd': round(sum(t['net_usd'] for t in committed), 2),
                                      'engine_trades': len(replayed), 'engine_net_usd': round(sum(t['net_usd'] for t in replayed), 2),
                                      'engine_equals_committed': same_trades(replayed, committed), 'oos_days': len(picks)}
        risk_ticks[root] = sorted(t['risk_ticks'] for t in committed)
    reh_items, extended, reh_roots = rehearsal_items(data, config, args, scores, roles)
    scopes = {'MGC:H1': per_root['MGC'], 'MCL:H1': per_root['MCL'], 'COMBINED_ACCOUNT': combine(per_root, scores, roles),
              'REHEARSAL_20261112': reh_items, 'REHEARSAL_MGC_ONLY': reh_roots['MGC'], 'REHEARSAL_MCL_ONLY': reh_roots['MCL']}
    fills_net, fills_by_root = rehearsal_fills(data)
    reh_base, _ = run_policy(reh_items, config, Policy.baseline(config), account)
    verification['rehearsal_20261112'] = {
        'net_from_fills_usd': fills_net, 'expected_usd': 197.0, 'match': fills_net == 197.0, 'by_root': fills_by_root,
        'bar_replay_1_contract': {'trades': len(reh_base), 'net_usd': round(sum(t['net_usd'] for t in reh_base), 2),
                                  'detail': [{k: t[k] for k in ('root', 'direction', 'entry_time', 'exit_time', 'entry', 'exit', 'reason', 'net_usd')}
                                             for t in reh_base]}}

    # ---- sizing comparison: A linear, B risk rules (cap x budget grid), C execution (current and scaled limits) ----
    comparison, ledgers = [], {}
    for scope, day_items in scopes.items():
        base_trades, base_blocked = run_policy(day_items, config, Policy.baseline(config), account)
        base_ids = [t['signal_id'] for t in base_trades]
        for q in QUANTITIES:
            comparison.append(row(scope, 'A_linear', q, 'A_1e8', 150, linear(base_trades, q), base_blocked, account, base_ids))
            for cap in CAPS:
                for budget in BUDGETS:
                    trades, blocked = run_policy(day_items, config, make_policy('B', q, cap=cap, budget=budget), account)
                    comparison.append(row(scope, 'B_risk_rules', q, cap, budget, trades, blocked, account, base_ids))
                    ledgers[(scope, 'B_risk_rules', q, cap, budget)] = trades
            if scope not in EXECUTION_SCOPES:
                continue
            for label, cap, budget in (('current_limits', 'A_1e8', 150), ('scaled_limits', admitting_cap(q, unit_krw['MGC']), scaled_budget(q))):
                for mode in MODES:
                    def make(seed, mode=mode, cap=cap, budget=budget):
                        return make_policy('C', q, cap=cap, budget=budget, slip=slips[mode], stop_extra=stop_ticks(mode),
                                           quote=slips[mode].pass_probability, seed=seed, partial=PARTIAL if mode == 'extreme' else None)
                    trades, blocked = run_policy(day_items, config, make_policy('C', q, cap=cap, budget=budget, slip=slips[mode],
                                                                                stop_extra=stop_ticks(mode)), account)
                    r = row(scope, 'C_execution_%s_%s' % (mode, label), q, cap, budget, trades, blocked, account, base_ids)
                    r.update(monte(day_items, config, account, make, budget, args.seeds))
                    comparison.append(r)

    # ---- margin and notional feasibility ----
    worst_unit, median_unit = {}, {}
    for root, d in data.items():
        fill, tv = bt.Fill(config, root), d['inst']['tick_value']
        cost = 2 * fill.fee + (fill.spread + 2 * fill.slip) * tv
        worst_unit[root] = max(risk_ticks[root]) * tv + cost
        median_unit[root] = risk_ticks[root][len(risk_ticks[root]) // 2] * tv + cost
    feasibility = []
    for root, d in data.items():
        inst = d['inst']
        orderable = int(float(snap['instruments'][root]['orderable_buy']['new_buy_ord_psb_qty']))
        best = {s: snap['instruments'][root]['book'][k][0][1] for s, k in (('BUY', 'ask'), ('SELL', 'bid'))}
        for q in QUANTITIES:
            notional = q * unit_krw[root]
            r = {'root': root, 'symbol': inst['symbol'], 'quantity': q, 'price': prices[root], 'notional_krw': round(notional),
                 'notional_usd': round(notional / account.usdkrw, 2), 'notional_to_equity': round(notional / account.usdkrw / equity, 3),
                 'initial_margin_usd': margins[root] * q, 'maintenance_margin_usd': maint[root] * q,
                 'margin_use_pct': round(100 * margins[root] * q / equity, 2),
                 'loss_to_maintenance_call_usd': round(equity - maint[root] * q, 2),
                 'adverse_ticks_to_maintenance_call': round((equity - maint[root] * q) / (q * inst['tick_value'])),
                 'nh_orderable_qty': orderable, 'nh_orderable_ok': q <= orderable}
            for cap, value in CAPS.items():
                r['cap_' + cap + '_ok'] = value is None or notional <= value
            r.update({'median_planned_loss_usd': round(q * median_unit[root], 2), 'worst_planned_loss_usd': round(q * worst_unit[root], 2),
                      'worst_3_stops_usd': round(3 * q * worst_unit[root], 2)})
            for b in BUDGETS:
                r['three_stops_within_%d' % b] = 3 * q * worst_unit[root] <= b
            r.update({'p_best_size_ge_q_buy_capture': depth[root]['BUY'][str(q)]['p_best_size_ge_q'],
                      'p_best_size_ge_q_sell_capture': depth[root]['SELL'][str(q)]['p_best_size_ge_q'],
                      'best_size_snapshot_buy': best['BUY'], 'best_size_snapshot_sell': best['SELL'],
                      'live_code_max_contracts_ok': q <= CODE_MAX_CONTRACTS, 'live_config_max_contracts_ok': q <= config['risk']['max_contracts']})
            binding = [k for k, ok in (('config_max_contracts_1', r['live_config_max_contracts_ok']), ('notional_cap_1e8', r['cap_A_1e8_ok']),
                                       ('code_max_contracts_3', r['live_code_max_contracts_ok']), ('nh_orderable', r['nh_orderable_ok'])) if not ok]
            r['binding_now'] = ','.join(binding) or 'none'
            r['tomorrow'] = ('EXECUTABLE_NOW' if not binding else
                             'CONFIG_CHANGE_ONLY' if r['live_code_max_contracts_ok'] and r['nh_orderable_ok'] else 'CODE_CHANGE_REQUIRED')
            feasibility.append(r)

    # ---- risk budgets: the largest equal quantity whose three worst stops fit the budget ----
    budgets = []
    for b in BUDGETS:
        q_single = {r: min(10, int(b // worst_unit[r])) for r in data}
        q_three = {r: min(10, int(b // (3 * worst_unit[r]))) for r in data}
        q = max(1, min(q_three.values()))
        out_row = {'loss_budget_usd': b, 'pct_of_equity': round(100 * b / equity, 3),
                   'max_q_single_stop_MGC': q_single['MGC'], 'max_q_single_stop_MCL': q_single['MCL'],
                   'max_q_three_stops_MGC': q_three['MGC'], 'max_q_three_stops_MCL': q_three['MCL'], 'chosen_equal_quantity': q,
                   'live_code_allows': q <= CODE_MAX_CONTRACTS and b <= CODE_MAX_LOSS_LIMIT,
                   'notional_cap_needed': admitting_cap(q, unit_krw['MGC']),
                   'stop_loss_per_trade_worst_MGC_usd': round(q * worst_unit['MGC'], 2),
                   'stop_loss_per_trade_worst_MCL_usd': round(q * worst_unit['MCL'], 2),
                   'stop_loss_per_trade_median_MGC_usd': round(q * median_unit['MGC'], 2),
                   'three_stops_worst_usd': round(3 * q * max(worst_unit.values()), 2),
                   'margin_use_pct_MGC': round(100 * q * margins['MGC'] / equity, 2), 'notional_krw_MGC': round(q * unit_krw['MGC']),
                   'loss_to_maintenance_call_usd': round(equity - q * maint['MGC'], 2)}
        for scope in ('COMBINED_ACCOUNT', 'REHEARSAL_20261112'):
            trades, blocked = run_policy(scopes[scope], config, make_policy('R', q, cap='E_risk_based', budget=b), account)
            m = summarize(trades, blocked, equity_usd=equity, live_limit_usd=b, live_cap_krw=float('inf'))
            x = extra_metrics(trades, b)
            if scope == 'REHEARSAL_20261112':
                out_row.update({'replay_1112_trades': m['trades'], 'replay_1112_net_usd': m['net_usd']})
                continue
            out_row.update({'oos_trades': m['trades'], 'oos_net_usd': m['net_usd'], 'oos_mdd_usd': m['max_drawdown_usd'],
                            'oos_worst_day_usd': m['worst_day_usd'], 'oos_best_day_usd': x['best_day_usd'], 'oos_mean_day_usd': x['mean_day_usd'],
                            'oos_max_intraday_unrealized_usd': x['max_intraday_unrealized_usd'], 'oos_days_over_budget': x['days_over_budget'],
                            'oos_max_overshoot_beyond_budget_usd': x['max_overshoot_beyond_budget_usd'],
                            'oos_max_stop_overshoot_usd': m['max_stop_overshoot_usd'], 'oos_blocked': json.dumps(m['blocked'], sort_keys=True)})

            def make(seed, q=q, b=b):
                return make_policy('R', q, cap='E_risk_based', budget=b, slip=slips['conservative'], stop_extra=2,
                                   quote=slips['conservative'].pass_probability, seed=seed)
            mc = monte(scopes[scope], config, account, make, b, args.seeds)
            out_row.update({'conservative_' + k: mc[k] for k in ('mc_net_mean', 'mc_net_p05', 'mc_net_p95', 'mc_worst_day_p05',
                                                                 'mc_days_over_budget_mean', 'mc_quote_size_blocks_mean')})
        out_row['p_breach_estimable'] = 'NO: 14 OOS days; observed frequency only'
        budgets.append(out_row)

    # ---- execution stress per unit, then the account paths ----
    stress = []
    for root, d in data.items():
        inst, fill = d['inst'], bt.Fill(config, root)
        for q in QUANTITIES:
            for mode in MODES:
                slip, sx = slips[mode](root, q), stop_ticks(mode, root)
                unit_cost = 2 * fill.fee + (fill.spread + 2 * slip) * inst['tick_value']
                stress.append({'scope': root, 'quantity': q, 'mode': mode, 'slippage_ticks_per_side': round(slip, 3), 'stop_delay_ticks': sx,
                               'p_entry_passes_quote_size': round((slips[mode].pass_probability(root, 'BUY', q)
                                                                   + slips[mode].pass_probability(root, 'SELL', q)) / 2, 3),
                               'p_partial_fill_assumed': PARTIAL[0] if mode == 'extreme' and q > 1 else 0.0,
                               'round_trip_cost_usd': round(q * unit_cost, 2),
                               'worst_stop_loss_usd': round(q * (max(risk_ticks[root]) * inst['tick_value'] + unit_cost + sx * inst['tick_value']), 2),
                               'spike_one_min_max_usd': round(q * moves[root]['one_min_max'] * inst['tick_value'], 2),
                               'spike_five_min_max_usd': round(q * moves[root]['five_min_max'] * inst['tick_value'], 2),
                               'basis': 'depth from one 303 s FB capture (ESTIMATE); stop delay from window 1-min adverse moves; partial fill is an assumption'})
    for r in comparison:
        if r['experiment'].startswith('C_execution'):
            stress.append({'scope': r['scope'], 'quantity': r['quantity'], 'mode': r['experiment'].replace('C_execution_', ''),
                           'notional_cap': r['notional_cap'], 'loss_budget_usd': r['loss_budget_usd'], 'net_usd_deterministic': r['net_usd'],
                           'worst_day_usd_deterministic': r['worst_day_usd'], **{k: r[k] for k in r if k.startswith('mc_')}})

    # ---- regimes (fixed ER threshold), mixed quantities, adaptive sizing ----
    regimes = day_regimes(data, extended)
    regime_rows = []
    for q in QUANTITIES:
        cap, budget = admitting_cap(q, unit_krw['MGC']), scaled_budget(q)
        for scope in ('MGC:H1', 'MCL:H1', 'COMBINED_ACCOUNT', 'REHEARSAL_20261112'):
            agg = {}
            for t in ledgers[(scope, 'B_risk_rules', q, cap, budget)]:
                key = (t['root'], regimes.get((t['root'], t['entry_time'][:10]), {'regime': 'UNKNOWN'})['regime'])
                a = agg.setdefault(key, [0, 0.0])
                a[0] += 1
                a[1] += t['net_usd']
            for (root, g), (n, net) in sorted(agg.items()):
                regime_rows.append({'scope': scope, 'quantity': q, 'notional_cap': cap, 'loss_budget_usd': budget, 'root': root, 'regime': g,
                                    'trades': n, 'net_usd': round(net, 2), 'net_per_trade_usd': round(net / n, 2)})
    regime_days = [{'root': k[0], 'day': k[1], **v} for k, v in sorted(regimes.items())]

    mixes = []
    for qm in (1, 2, 3, 5):
        for qc in (1, 2, 3, 5):
            cap, budget = admitting_cap(qm, unit_krw['MGC']), scaled_budget(max(qm, qc))
            for scope in ('COMBINED_ACCOUNT', 'REHEARSAL_20261112'):
                trades, blocked = run_policy(scopes[scope], config, make_policy('MIX', {'MGC': qm, 'MCL': qc}, cap=cap, budget=budget), account)
                r = row(scope, 'MIX_MGC%d_MCL%d' % (qm, qc), 'MGC%d/MCL%d' % (qm, qc), cap, budget, trades, blocked, account, [])
                r['live_code'] = ('NO CHANGE' if qm == qc == 1 else 'CONFIG ONLY' if qm == qc <= CODE_MAX_CONTRACTS else 'CODE CHANGE (per-root quantity)')
                mixes.append(r)

    adaptive = []
    for b in BUDGETS:
        for cap in ('A_1e8', 'E_risk_based'):
            for scope in ('COMBINED_ACCOUNT', 'REHEARSAL_20261112'):
                pol = Policy('ADAPTIVE', 'ADAPTIVE', loss_limit_usd=b, intratrade_limit=True, max_gross_krw=CAPS[cap], margin_check=True,
                             slip=slips['conservative'], stop_extra_ticks=2, risk_per_trade_usd=b / 3, adaptive_cap=10)
                trades, blocked = run_policy(scopes[scope], config, pol, account)
                r = row(scope, 'ADAPTIVE_R%d' % round(b / 3), 'adaptive', cap, b, trades, blocked, account, [])
                r.update({'risk_per_trade_usd': round(b / 3, 2), 'max_quantity': max((t['quantity'] for t in trades), default=0),
                          'live_code': 'CODE CHANGE (per-trade quantity)'})
                adaptive.append(r)

    write_csv(out / 'sizing_comparison.csv', comparison)
    write_csv(out / 'risk_budget_comparison.csv', budgets)
    write_csv(out / 'margin_feasibility.csv', feasibility)
    write_csv(out / 'execution_stress.csv', stress)
    write_csv(out / 'regime_breakdown.csv', regime_rows)
    write_csv(out / 'regime_days.csv', regime_days)
    write_csv(out / 'mixed_quantities.csv', mixes)
    write_csv(out / 'adaptive_sizing.csv', adaptive)
    facts = {'snapshot_at_kst': snap['at_kst'], 'equity_usd': equity, 'usdkrw': account.usdkrw, 'margins_initial_usd': margins,
             'margins_maintenance_usd': maint, 'prices_ask': prices, 'notional_krw_per_contract_at_limit_price': {k: round(v) for k, v in unit_krw.items()},
             'max_risk_ticks_oos': {r: max(v) for r, v in risk_ticks.items()}, 'median_risk_ticks_oos': {r: v[len(v) // 2] for r, v in risk_ticks.items()},
             'worst_planned_loss_per_contract_usd': {r: round(v, 2) for r, v in worst_unit.items()},
             'median_planned_loss_per_contract_usd': {r: round(v, 2) for r, v in median_unit.items()}, 'adverse_moves_ticks': moves,
             'depth_capture': {r: {s: {q: depth[r][s][q] for q in ('1', '2', '3', '5', '8', '10')} for s in ('BUY', 'SELL')} for r in depth},
             'depth_snapshots': {r: depth[r]['snapshots'] for r in depth}, 'quantities': QUANTITIES, 'caps': CAPS, 'budgets': BUDGETS,
             'seeds': args.seeds, 'partial_assumption': PARTIAL,
             'code_limits': {'max_contracts': CODE_MAX_CONTRACTS, 'strategy_loss_limit_usd': CODE_MAX_LOSS_LIMIT},
             'admitting_cap': {q: admitting_cap(q, unit_krw['MGC']) for q in QUANTITIES}, 'scaled_budget': {q: scaled_budget(q) for q in QUANTITIES}}
    (out / 'verification.json').write_text(json.dumps(verification, indent=2, default=str), encoding='utf-8', newline='\n')
    (out / 'facts.json').write_text(json.dumps(facts, indent=2, default=str), encoding='utf-8', newline='\n')
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != 'bar_replay_1_contract'} for k, v in verification.items()}, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
