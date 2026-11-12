"""Quant adaptive sizing study (offline, no orders, no NH calls).

    python -m week03.competition.research_sizing.quant.study [--data <recorded NH data>] [--night <capture.jsonl>]

Policies: A fixed 1, B fixed N (1-20 and the broker/margin maximum), C volatility target, D ATR risk,
E liquidity-aware (one shot / three child orders), F momentum-conditioned (walk-forward gated / forced),
G hybrid, R random sizes. Daily loss budgets 150-2000 USD. No contract cap except what NH, margin,
liquidity, cost and the stop risk impose.

Evaluation:
* decomposition runs (same price, no loss limit) keep the 1-contract trade path, so policy P&L splits exactly into
  leverage (mean size x 1-contract P&L) and selection (sum of (q - mean q) x per-contract P&L);
  random permutations of the same sizes give the null distribution of the selection effect;
* realistic runs apply the loss budget (realized + unrealized), the live limit price (touch + 1 tick, rest cancelled),
  book-sweep slippage and the strategy rules; day-level bootstrap against fixed 1 contract;
* validation (first half of the OOS days) chooses, test (second half) reports.
"""
from argparse import ArgumentParser
from datetime import date
from pathlib import Path
import json
import random

from ...common import ROOT
from ..engine import Account, Policy, summarize
from ..run import run_policy, write_csv
from . import audit as audit_mod
from . import context
from .sizing import Books, Execution, Gate, Sizer, precompute_strength, take, within

HERE = Path(__file__).resolve().parent
OUT = HERE / 'results'
BUDGETS = (150, 300, 500, 750, 1000, 1500, 2000)
FIXED = (1, 2, 3, 5, 10, 15, 20)
SCOPES = ('COMBINED_OOS', 'MGC_OOS', 'MCL_OOS', 'REHEARSAL_20261112', 'REHEARSAL_MGC')
BOOT, PERM = 2000, 2000
REALISTIC_MODE = 'LIMIT_1TICK_PARTIAL_CANCEL'


def facts_from(ctx):
    snap, data = ctx['snapshot'], ctx['data']
    return {'equity': float(snap['deposit']['tot_acc_aset_wth_amt']), 'usdkrw': snap['usdkrw'],
            'margins': {r: float(snap['instruments'][r]['public_margin']['ctr_mrgn_amt']) for r in data},
            'maintenance': {r: float(snap['instruments'][r]['public_margin']['mtn_mrgn']) for r in data},
            'orderable': {r: int(float(snap['instruments'][r]['orderable_buy']['new_buy_ord_psb_qty'])) for r in data},
            'symbols': {r: d['inst']['symbol'] for r, d in data.items()}, 'ticks': {d['inst']['symbol']: d['inst']['tick'] for d in data.values()},
            'snapshot_at_kst': snap['at_kst']}


def policies(budget, facts, books, strengths, gate, source='AFTERNOON'):
    kw = dict(budget=budget, facts=facts, books=books, source=source, strength=strengths)
    out = {'A_FIXED_1': Sizer('A_FIXED_1', 'FIXED', n=1, **kw)}
    for n in FIXED[1:]:
        out['B_FIXED_%d' % n] = Sizer('B_FIXED_%d' % n, 'FIXED', n=n, **kw)
    out['B_FIXED_MAX'] = Sizer('B_FIXED_MAX', 'FIXED', n=min(facts['orderable'].values()), **kw)
    out['C_VOL_TARGET'] = Sizer('C_VOL_TARGET', 'VOL_TARGET', **kw)
    out['D_ATR_RISK'] = Sizer('D_ATR_RISK', 'ATR_RISK', **kw)
    out['E_LIQUIDITY'] = Sizer('E_LIQUIDITY', 'LIQUIDITY', **kw)
    out['E_LIQUIDITY_SPLIT3'] = Sizer('E_LIQUIDITY_SPLIT3', 'LIQUIDITY', liquidity_shots=3, **kw)
    out['F_MOMENTUM_GATED'] = Sizer('F_MOMENTUM_GATED', 'MOMENTUM', gate=gate, momentum='GATED', **kw)
    out['F_MOMENTUM_FORCED'] = Sizer('F_MOMENTUM_FORCED', 'MOMENTUM', momentum='FORCED', **kw)
    out['G_HYBRID'] = Sizer('G_HYBRID', 'HYBRID', gate=gate, momentum='GATED', **kw)
    return out


class RandomSizer:
    """R: uniform random size in [1, 2 x mean size of D - 1] per signal (deterministic hash), capped by margin and broker."""

    def __init__(self, mean, facts, seed=0):
        self.hi, self.facts, self.seed, self.name = max(1, int(round(2 * mean - 1))), facts, seed, 'R_RANDOM'

    def __call__(self, ctx):
        s = ctx['signal']
        rnd = random.Random('%s|%s' % (self.seed, s['signal_id']))
        q = min(rnd.randint(1, self.hi), self.facts['orderable'][s['root']])
        return q, {'policy': self.name, 'root': s['root'], 'recommended': q, 'reasons': ['random 1..%d' % self.hi], 'tradable': True}


def engine_policy(name, sizer, *, budget, mode, books, source, facts, path_free=False, seed=0, stop_delay=0):
    fill_fn = None if mode == 'FULL_SAME_PRICE' else Execution(books, source, mode, facts['symbols'])
    return Policy(name, sizer, loss_limit_usd=1e9 if path_free else budget, intratrade_limit=not path_free, margin_check=True,
                  fill_fn=fill_fn, seed=seed, stop_extra_ticks=stop_delay)


def daily(trades):
    out = {}
    for t in trades:
        out[t['entry_time'][:10]] = out.get(t['entry_time'][:10], 0.0) + t['net_usd']
    return out


def metrics(trades, blocked, facts, budget):
    m = summarize(trades, blocked, equity_usd=facts['equity'], live_limit_usd=budget, live_cap_krw=float('inf'))
    by_day = daily(trades)
    ordered = sum(t['ordered_quantity'] for t in trades)
    filled = sum(t['quantity'] for t in trades)
    over = [-v - budget for v in by_day.values() if v < -budget]
    qs = [t['quantity'] for t in trades]
    return {'trades': m['trades'], 'net_usd': m['net_usd'], 'gross_usd': round(sum(t['gross_usd'] for t in trades), 2),
            'fees_usd': round(sum(t['fees_usd'] for t in trades), 2), 'mean_q': round(sum(qs) / len(qs), 2) if qs else 0.0,
            'max_q': max(qs, default=0), 'fill_rate': round(filled / ordered, 3) if ordered else None,
            'net_per_contract': round(m['net_usd'] / filled, 3) if filled else None,
            'net_per_risk_dollar': round(m['net_usd'] / sum(t['planned_loss_usd'] for t in trades), 4) if trades else None,
            'max_drawdown_usd': m['max_drawdown_usd'], 'worst_day_usd': m['worst_day_usd'], 'best_day_usd': round(max(by_day.values()), 2) if by_day else 0.0,
            'positive_days': sum(1 for v in by_day.values() if v > 0), 'days_traded': len(by_day),
            'max_intraday_unrealized_usd': round(min((t['realized_before_usd'] + t['mae_usd'] for t in trades), default=0.0), 2),
            'days_over_budget': len(over), 'max_overshoot_usd': round(max(over), 2) if over else 0.0,
            'return_pct': m['return_pct'], 'max_margin_usd': m['max_margin_usd'], 'max_margin_pct': round(100 * m['max_margin_usd'] / facts['equity'], 2),
            'max_notional_krw': m['max_notional_krw'], 'max_expected_stop_loss_usd': max((t['planned_loss_usd'] for t in trades), default=0.0),
            'blocked': json.dumps(m['blocked'], sort_keys=True)}


def split_days(day_items):
    days = sorted(day_items)
    half = len(days) // 2
    return set(days[:half]), set(days[half:])


def boot_diff(a, b, days, n=BOOT, seed=11):
    """Day-level bootstrap of sum(a) - sum(b) over the same days: (mean, p05, p95, P(diff > 0))."""
    rng = random.Random(seed)
    diffs = [a.get(d, 0.0) - b.get(d, 0.0) for d in days]
    if not diffs:
        return None
    sims = sorted(sum(rng.choice(diffs) for _ in diffs) for _ in range(n))
    return {'diff_usd': round(sum(diffs), 2), 'boot_p05': round(sims[int(0.05 * n)], 2), 'boot_p95': round(sims[int(0.95 * n)], 2),
            'boot_p_positive': round(sum(1 for x in sims if x > 0) / n, 3)}


def decomposition(trades, base_by_id, rng_seed=5):
    """Exact split on a shared trade path: net = mean_q x sum(n_i) + sum((q_i - mean_q) n_i) (+ slippage effect, zero at the same price)."""
    pairs = [(t['quantity'], base_by_id[t['signal_id']]['net_usd'], t['entry_time'][:10]) for t in trades if t['signal_id'] in base_by_id]
    if not pairs:
        return None
    qs = [q for q, _, _ in pairs]
    mean_q = sum(qs) / len(qs)
    leverage = mean_q * sum(n for _, n, _ in pairs)
    selection = sum((q - mean_q) * n for q, n, _ in pairs)
    rng = random.Random(rng_seed)
    nets = [n for _, n, _ in pairs]
    perms = []
    for _ in range(PERM):
        shuffled = qs[:]
        rng.shuffle(shuffled)
        perms.append(sum((q - mean_q) * n for q, n in zip(shuffled, nets)))
    p_value = sum(1 for x in perms if x >= selection) / PERM
    by_day = {}
    for q, n, d in pairs:
        by_day.setdefault(d, []).append((q - mean_q) * n)
    days = list(by_day)
    brng = random.Random(rng_seed + 1)
    sims = sorted(sum(sum(by_day[brng.choice(days)]) for _ in days) for _ in range(BOOT))
    return {'shared_path_trades': len(pairs), 'mean_q': round(mean_q, 3), 'leverage_effect_usd': round(leverage, 2), 'selection_effect_usd': round(selection, 2),
            'selection_perm_p_value': round(p_value, 4), 'selection_boot_p05': round(sims[int(0.05 * BOOT)], 2),
            'selection_boot_p95': round(sims[int(0.95 * BOOT)], 2), 'corr_q_vs_net_per_contract': round(_corr(qs, nets), 4)}


def _corr(a, b):
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (va * vb) ** 0.5 if va and vb else 0.0


def liquidity_table(books, facts, ctx, sources):
    rows = []
    from datetime import time
    from ...common import KST
    for root, sym in facts['symbols'].items():
        vols = sorted(r['volume'] for r in ctx['data'][root]['rows'] if time(15, 0) <= r['start'].astimezone(KST).time() < time(18, 0))
        for src in sources:
            for side in ('BUY', 'SELL'):
                q = lambda m, p: books.quantile(src, sym, side, m, p)
                five = lambda lv: sum(n for _, n in lv)
                rows.append({'root': root, 'source': src, 'side': side, 'snapshots': len(books.snaps(src, sym)),
                             'equity_usd': facts['equity'], 'initial_margin_usd': facts['margins'][root], 'maintenance_margin_usd': facts['maintenance'][root],
                             'margin_capacity': int((facts['equity'] * 0.9) // facts['margins'][root]), 'nh_orderable': facts['orderable'][root],
                             'best_size_p20': q(lambda lv: lv[0][1], 0.2), 'best_size_p50': q(lambda lv: lv[0][1], 0.5),
                             'within_1_tick_p20': q(within, 0.2), 'within_1_tick_p50': q(within, 0.5),
                             'five_levels_p20': q(five, 0.2), 'five_levels_p50': q(five, 0.5),
                             'window_minute_volume_p50': vols[len(vols) // 2], 'participation_20pct_cap': max(1, int(0.2 * vols[len(vols) // 2])),
                             **{'sweep_extra_ticks_p50_q%d' % k: (lambda k=k: q(lambda lv: take(lv, k)[1] if take(lv, k)[0] == k else None or 99.0, 0.5))()
                                for k in (2, 5, 10, 20)}})
    return rows


def main(argv=None):
    p = ArgumentParser()
    p.add_argument('--data')
    p.add_argument('--night', help='optional extra FB capture (night session, labelled NIGHT)')
    p.add_argument('--out', default=str(OUT))
    args = p.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ctx = context.load(args.data)
    audit = audit_mod.run(ctx)
    (out / 'audit.json').write_text(json.dumps(audit, indent=2, default=str), encoding='utf-8', newline='\n')
    facts = facts_from(ctx)
    account = Account(facts['equity'], facts['usdkrw'], facts['margins'])
    sources = {'AFTERNOON': ctx['base'] / 'clock_20261112_mgcmcl' / 'capture.jsonl', 'MORNING': ctx['base'] / 'clock_20261112_a' / 'capture.jsonl'}
    if args.night and Path(args.night).is_file():
        sources['NIGHT'] = Path(args.night)
    books = Books(sources, facts['ticks'])
    scopes = ctx['scopes']
    config = ctx['config']

    # causal strength for every signal (OOS days, then 2026-11-12 ranked against them) and the 1-contract outcomes
    merged = {}
    for scope in ('COMBINED_OOS', 'REHEARSAL_20261112'):
        for day, its in scopes[scope].items():
            merged.setdefault(day, []).extend(its)
    strengths = precompute_strength(merged)
    base = {scope: run_policy(scopes[scope], config, Policy.baseline(config), account)[0] for scope in SCOPES}
    base_by_id = {t['signal_id']: t for scope in SCOPES for t in base[scope]}
    outcomes = {t['signal_id']: (date.fromisoformat(t['entry_time'][:10]), strengths.get(t['signal_id'], (None,))[0], t['net_usd'])
                for t in base['COMBINED_OOS']}
    gate = Gate(outcomes)

    comparison, decisions, decomp_rows = [], [], []
    realistic_daily = {}
    for budget in BUDGETS:
        pols = policies(budget, facts, books, strengths, gate)
        for scope in SCOPES:
            val, test = split_days(scopes[scope]) if scope.endswith('OOS') else (set(), set())
            for name, sizer in pols.items():
                # decomposition run: shared path, same price
                trades, blocked = run_policy(scopes[scope], config, engine_policy(name, sizer, budget=budget, mode='FULL_SAME_PRICE', books=books,
                                                                                   source='AFTERNOON', facts=facts, path_free=True), account)
                dec = decomposition(trades, base_by_id) if scope.endswith('OOS') else None
                if dec:
                    decomp_rows.append({'scope': scope, 'budget_usd': budget, 'policy': name, 'net_usd_same_price': round(sum(t['net_usd'] for t in trades), 2),
                                        'same_path_as_1_contract': [t['signal_id'] for t in trades] == [t['signal_id'] for t in base[scope]], **dec})
                # realistic run
                trades, blocked = run_policy(scopes[scope], config, engine_policy(name, sizer, budget=budget, mode=REALISTIC_MODE, books=books,
                                                                                   source='AFTERNOON', facts=facts), account)
                m = metrics(trades, blocked, facts, budget)
                by_day = daily(trades)
                realistic_daily[(scope, budget, name)] = by_day
                row = {'scope': scope, 'budget_usd': budget, 'policy': name, 'execution': REALISTIC_MODE, **m}
                if scope.endswith('OOS'):
                    row['net_validation_usd'] = round(sum(v for d, v in by_day.items() if date.fromisoformat(d) in val), 2)
                    row['net_test_usd'] = round(sum(v for d, v in by_day.items() if date.fromisoformat(d) in test), 2)
                comparison.append(row)
                if budget in (500, 1000) and scope in ('COMBINED_OOS', 'REHEARSAL_20261112', 'MGC_OOS', 'REHEARSAL_MGC') and name in ('D_ATR_RISK', 'G_HYBRID'):
                    for t in trades:
                        d = t.get('decision') or {}
                        decisions.append({'scope': scope, 'budget_usd': budget, 'policy': name, 'signal_id': t['signal_id'], 'entry_time': t['entry_time'],
                                          'root': t['root'], 'direction': t['direction'], 'recommended': d.get('recommended'),
                                          'filled': t['quantity'], 'margin_usd': d.get('margin_usd'), 'notional_krw': d.get('notional_krw'),
                                          'expected_stop_loss_usd': d.get('expected_stop_loss_usd'), 'expected_extra_slip_ticks': d.get('expected_extra_slip_ticks'),
                                          'orderable': d.get('orderable'), 'capacities': json.dumps(d.get('capacities')), 'binding': ','.join(d.get('binding') or []),
                                          'strength': d.get('strength'), 'reasons': ' | '.join(d.get('reasons') or []), 'tradable': True,
                                          'net_usd': t['net_usd'], 'exit_reason': t['reason']})
                    for b in blocked:
                        if 'decision' in b:
                            d = b['decision']
                            decisions.append({'scope': scope, 'budget_usd': budget, 'policy': name, 'signal_id': b['signal_id'], 'entry_time': b['entry_time'],
                                              'root': b['root'], 'direction': d.get('direction'), 'recommended': 0, 'filled': 0,
                                              'capacities': json.dumps(d.get('capacities')), 'binding': ','.join(d.get('binding') or []),
                                              'reasons': ' | '.join(d.get('reasons') or []), 'tradable': False, 'exit_reason': b['reason']})
            # R: random sizes with the mean of D at this budget
            d_mean = next((r['mean_q'] for r in comparison if r['scope'] == scope and r['budget_usd'] == budget and r['policy'] == 'D_ATR_RISK'), 1.0) or 1.0
            rnd = RandomSizer(d_mean, facts)
            trades, blocked = run_policy(scopes[scope], config, engine_policy('R_RANDOM', rnd, budget=budget, mode=REALISTIC_MODE, books=books,
                                                                               source='AFTERNOON', facts=facts), account)
            m = metrics(trades, blocked, facts, budget)
            realistic_daily[(scope, budget, 'R_RANDOM')] = daily(trades)
            comparison.append({'scope': scope, 'budget_usd': budget, 'policy': 'R_RANDOM', 'execution': REALISTIC_MODE, **m})

    # bootstrap of every realistic policy against fixed 1 contract and against D (simple volatility-risk sizing)
    for r in comparison:
        days = sorted(set(realistic_daily[(r['scope'], r['budget_usd'], 'A_FIXED_1')]) | set(realistic_daily[(r['scope'], r['budget_usd'], r['policy'])]))
        b1 = boot_diff(realistic_daily[(r['scope'], r['budget_usd'], r['policy'])], realistic_daily[(r['scope'], r['budget_usd'], 'A_FIXED_1')], days)
        bd = boot_diff(realistic_daily[(r['scope'], r['budget_usd'], r['policy'])], realistic_daily[(r['scope'], r['budget_usd'], 'D_ATR_RISK')], days)
        r.update({('vs_fixed1_' + k): v for k, v in (b1 or {}).items()})
        r.update({('vs_atr_' + k): v for k, v in (bd or {}).items()})

    # equal mean size: fixed N with N = round(mean size of the adaptive policy), same budget
    equal = []
    for r in comparison:
        if r['policy'] in ('C_VOL_TARGET', 'D_ATR_RISK', 'E_LIQUIDITY', 'E_LIQUIDITY_SPLIT3', 'F_MOMENTUM_GATED', 'F_MOMENTUM_FORCED', 'G_HYBRID') and r['mean_q']:
            n = max(1, int(round(r['mean_q'])))
            sizer = Sizer('B_FIXED_EQ', 'FIXED', n=n, budget=r['budget_usd'], facts=facts, books=books)
            trades, blocked = run_policy(scopes[r['scope']], config, engine_policy('B_FIXED_EQ', sizer, budget=r['budget_usd'], mode=REALISTIC_MODE,
                                                                                    books=books, source='AFTERNOON', facts=facts), account)
            m = metrics(trades, blocked, facts, r['budget_usd'])
            equal.append({'scope': r['scope'], 'budget_usd': r['budget_usd'], 'policy': r['policy'], 'policy_net_usd': r['net_usd'],
                          'policy_mean_q': r['mean_q'], 'fixed_n': n, 'fixed_net_usd': m['net_usd'], 'fixed_mean_q': m['mean_q'],
                          'policy_net_per_risk_dollar': r['net_per_risk_dollar'], 'fixed_net_per_risk_dollar': m['net_per_risk_dollar'],
                          'policy_mdd': r['max_drawdown_usd'], 'fixed_mdd': m['max_drawdown_usd'],
                          'policy_minus_fixed_usd': round(r['net_usd'] - m['net_usd'], 2)})

    # execution stress: every mode and book source for fixed sizes and the hybrid policy
    stress = []
    modes = Execution.MODES + ('STOP_DELAY_P95', 'COST_STRESS')
    stop_p95 = {'MGC': 30, 'MCL': 13}
    for src in sources:
        for root, sym in facts['symbols'].items():
            for q in (1, 2, 3, 5, 10, 15, 20, 30, 45):
                for side in ('BUY', 'SELL'):
                    snaps = books.snaps(src, sym)
                    full_1tick = sum(1 for s in snaps if within(s[side]) >= q) / len(snaps)
                    full_5 = sum(1 for s in snaps if take(s[side], q)[0] == q) / len(snaps)
                    best = sum(1 for s in snaps if s[side][0][1] >= q) / len(snaps)
                    frac_1tick = sum(min(q, within(s[side])) for s in snaps) / (q * len(snaps))
                    ex = sorted(take(s[side], q)[1] for s in snaps if take(s[side], q)[0] == q)
                    stress.append({'kind': 'BOOK', 'source': src, 'root': root, 'side': side, 'quantity': q, 'snapshots': len(snaps),
                                   'p_best_size_ge_q': round(best, 3), 'p_fill_within_1_tick': round(full_1tick, 3), 'mean_fill_fraction_1_tick': round(frac_1tick, 3),
                                   'p_fill_in_5_levels': round(full_5, 3), 'sweep_extra_ticks_p50': ex[len(ex) // 2] if ex else None,
                                   'verdict': ('MEASURED_IN_BOOK' if full_1tick >= 0.8 else 'PARTIAL_LIKELY' if full_5 >= 0.8 else
                                               'UNVERIFIED_INSUFFICIENT_DEPTH')})
    for scope in ('COMBINED_OOS', 'MGC_OOS', 'REHEARSAL_20261112', 'REHEARSAL_MGC'):
        for budget in (500, 1000, 2000):
            for name in ('A_FIXED_1', 'B_FIXED_3', 'B_FIXED_5', 'B_FIXED_10', 'B_FIXED_20', 'D_ATR_RISK', 'G_HYBRID'):
                for mode in modes:
                    sizer = policies(budget, facts, books, strengths, gate)[name]
                    exec_mode = {'STOP_DELAY_P95': 'MULTI_LEVEL', 'COST_STRESS': 'ADVERSE'}.get(mode, mode)
                    pol = engine_policy(name, sizer, budget=budget, mode=exec_mode, books=books, source='AFTERNOON', facts=facts)
                    if mode == 'STOP_DELAY_P95':
                        pol.stop_extra_ticks = stop_p95
                    if mode == 'COST_STRESS':
                        pol.stop_extra_ticks = 2
                    trades, blocked = run_policy(scopes[scope], config, pol, account)
                    m = metrics(trades, blocked, facts, budget)
                    stress.append({'kind': 'PATH', 'scope': scope, 'budget_usd': budget, 'policy': name, 'mode': mode,
                                   **{k: m[k] for k in ('trades', 'net_usd', 'mean_q', 'max_q', 'fill_rate', 'max_drawdown_usd', 'worst_day_usd',
                                                         'days_over_budget', 'max_overshoot_usd', 'blocked')}})

    # risk budget table (realistic, combined account and gold only)
    budgets_rows = []
    for budget in BUDGETS:
        for scope in ('COMBINED_OOS', 'MGC_OOS'):
            for name in ('D_ATR_RISK', 'G_HYBRID', 'E_LIQUIDITY'):
                r = next(x for x in comparison if x['scope'] == scope and x['budget_usd'] == budget and x['policy'] == name)
                reh_scope = 'REHEARSAL_20261112' if scope == 'COMBINED_OOS' else 'REHEARSAL_MGC'
                reh = next(x for x in comparison if x['scope'] == reh_scope and x['budget_usd'] == budget and x['policy'] == name)
                budgets_rows.append({'budget_usd': budget, 'pct_of_equity': round(100 * budget / facts['equity'], 2), 'scope': scope, 'policy': name,
                                     'per_trade_risk_usd': round(budget / 3, 2), 'mean_q': r['mean_q'], 'max_q': r['max_q'],
                                     'max_expected_stop_loss_usd': r['max_expected_stop_loss_usd'],
                                     'three_stops_usd': round(3 * r['max_expected_stop_loss_usd'], 2),
                                     'max_intraday_unrealized_usd': r['max_intraday_unrealized_usd'], 'worst_day_usd': r['worst_day_usd'],
                                     'mdd_usd': r['max_drawdown_usd'], 'days_over_budget': r['days_over_budget'], 'max_overshoot_usd': r['max_overshoot_usd'],
                                     'oos_net_usd': r['net_usd'], 'return_pct': r['return_pct'], 'max_margin_pct': r['max_margin_pct'],
                                     'loss_to_maintenance_call_usd': round(facts['equity'] - r['max_q'] * max(facts['maintenance'].values()), 2),
                                     'rehearsal_1112_net_usd': reh['net_usd'], 'rehearsal_1112_mean_q': reh['mean_q'],
                                     'vs_fixed1_boot_p_positive': r.get('vs_fixed1_boot_p_positive')})

    write_csv(out / 'policy_comparison.csv', comparison)
    write_csv(out / 'sizing_decomposition.csv', decomp_rows)
    write_csv(out / 'equal_size_comparison.csv', equal)
    write_csv(out / 'risk_budget_comparison.csv', budgets_rows)
    write_csv(out / 'margin_liquidity_analysis.csv', liquidity_table(books, facts, ctx, list(sources) + ['POOLED']))
    write_csv(out / 'execution_stress.csv', stress)
    write_csv(out / 'adaptive_sizing_decisions.csv', decisions)
    (out / 'facts.json').write_text(json.dumps({**facts, 'sources': {k: Path(v).parent.name + '/' + Path(v).name for k, v in sources.items()}, 'budgets': BUDGETS, 'fixed': FIXED,
                                                'realistic_execution': REALISTIC_MODE, 'bootstrap': BOOT, 'permutations': PERM,
                                                'audit_overall': audit['overall']}, indent=2, default=str), encoding='utf-8', newline='\n')
    print(json.dumps({'audit': audit['overall'], 'rows': len(comparison), 'decisions': len(decisions)}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
