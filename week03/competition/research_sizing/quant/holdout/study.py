"""Pre-registered holdout test of quant adaptive sizing (PREREGISTRATION.md, commit 2e59111). Offline, no orders.

    python -m week03.competition.research_sizing.quant.holdout.study [--data <week04/data/overseas_validation>]

Unused data: H1 signals in the 09:00-12:00 and 19:00-22:00 KST sessions of the recorded NH minute history (every
earlier study evaluated only the 15:00-18:00 contest window), with the 2026-11-12 live H1 parameters held fixed.
"""
from argparse import ArgumentParser
from datetime import date
from pathlib import Path
import copy
import json

from ....common import ROOT
from ....research import backtest as bt
from ...engine import Account, Policy, replay_day
from ...run import combine, merged_rows, run_policy, write_csv
from .. import context
from ..sizing import Books, Gate, Sizer, Strength
from . import fake_replay
from ..study import PERM, REALISTIC_MODE, decomposition, engine_policy, facts_from, metrics

HERE = Path(__file__).resolve().parent
OUT = HERE / 'results'
LIVE_RUN = 'demo-20261112T064159-ccc7'
SESSIONS = {   # name: (order key within a day, window); same internal structure as the contest window
    'ASIA_0900': (0, {'warmup_from': '07:30', 'start': '09:00', 'entry_cutoff': '11:50', 'flatten': '11:55', 'end': '12:00'}),
    'EU_1900': (3, {'warmup_from': '17:30', 'start': '19:00', 'entry_cutoff': '21:50', 'flatten': '21:55', 'end': '22:00'}),
}
WINDOW_ORDER = 2
BUDGETS = (500, 1000)
ADAPTIVE = ('D_ATR_RISK', 'E_LIQUIDITY', 'F_MOMENTUM_GATED', 'F_MOMENTUM_FORCED', 'G_HYBRID', 'F_MOMENTUM_SLOPE', 'Q_INTEGRATED')
FIXED = ('A_FIXED_1', 'B_FIXED_2', 'B_FIXED_3')
ALPHA = 0.05


class Strength7(Strength):
    """The six fork features plus the EMA21 slope over 5 minutes in ATR units, direction aligned."""

    KEYS = Strength.KEYS + ('slope',)

    def features(self, item):
        out = super().features(item)
        rows, i, s = item['rows'], item['i'], item['s']
        f = rows[i]
        sign = 1 if s['direction'] == 'LONG' else -1
        past = rows[i - 5] if i >= 5 else rows[0]
        out['slope'] = sign * ((f['ema21'] - past['ema21']) / f['atr']) if f.get('atr') else 0.0
        return out


def strengths(scope_days, cls):
    """{signal_id: (strength, features)}: ranked against earlier sessions / days only (keys sort chronologically)."""
    st, out = cls(), {}
    for key in sorted(scope_days):
        for item in sorted(scope_days[key], key=lambda x: x['rows'][x['i']]['t']):
            out[item['s']['signal_id']] = st.score(item, key)
    return out


def session_config(config, window):
    c = copy.deepcopy(config)
    c['window'] = dict(window)
    return c


def holdout_items(ctx, args):
    """{session: {(date, order): [items]}} per root, with the live H1 parameters, from the merged old and new history."""
    config, data = ctx['config'], ctx['data']
    live = json.loads((ROOT / 'results' / LIVE_RUN / 'summary.json').read_text(encoding='utf-8'))
    per_root, info = {}, {}
    for root, d in data.items():
        rows, revised = merged_rows(root, d['inst'], args.history, args.fresh)
        params = live['live_params'][root + ':H1']
        for name, (order, window) in SESSIONS.items():
            cfg = session_config(config, window)
            exit_config = {**cfg['strategy']['exit'], **params['exit']}
            days = bt.day_windows(rows, cfg)
            signals = bt.generate(root, d['inst'], rows, days, cfg, 'H1', params['h'], exit_config)
            fill = bt.Fill(cfg, root)
            per_root.setdefault(root, {}).setdefault(name, {})
            for day, sig in signals.items():
                per_root[root][name][(day, order)] = [{'i': i, 's': s, 'rows': rows, 'inst': d['inst'], 'fill': fill, 'exit': exit_config}
                                                      for i, s in sig]
            info[root + ':' + name] = {'sessions': len(days), 'signals': sum(len(v) for v in signals.values()),
                                       'first': min(days).isoformat() if days else None, 'last': max(days).isoformat() if days else None}
        info[root + ':revised_bars_between_files'] = revised
    return per_root, info


def run_scope(scope, policy_factory, account):
    """scope: {session: {key: items}}; each session replays with its own window."""
    trades, blocked = [], []
    for name, day_items in scope.items():
        cfg = session_config(CONFIG, SESSIONS[name][1])
        for key in sorted(day_items):
            t, b = replay_day(day_items[key], cfg, policy_factory(), account)
            for x in t:
                x['session'] = name
                x['session_key'] = '%s/%s' % (key[0].isoformat(), name)
            trades += t
            blocked += b
    return trades, blocked


CONFIG = None


def sizers(budget, facts, books, s6, s7, gate):
    kw = dict(budget=budget, facts=facts, books=books, source='AFTERNOON')
    return {
        'A_FIXED_1': Sizer('A_FIXED_1', 'FIXED', n=1, strength=s6, **kw),
        'B_FIXED_2': Sizer('B_FIXED_2', 'FIXED', n=2, strength=s6, **kw),
        'B_FIXED_3': Sizer('B_FIXED_3', 'FIXED', n=3, strength=s6, **kw),
        'D_ATR_RISK': Sizer('D_ATR_RISK', 'ATR_RISK', strength=s6, **kw),
        'E_LIQUIDITY': Sizer('E_LIQUIDITY', 'LIQUIDITY', strength=s6, **kw),
        'F_MOMENTUM_GATED': Sizer('F_MOMENTUM_GATED', 'MOMENTUM', strength=s6, gate=gate, momentum='GATED', **kw),
        'F_MOMENTUM_FORCED': Sizer('F_MOMENTUM_FORCED', 'MOMENTUM', strength=s6, momentum='FORCED', **kw),
        'G_HYBRID': Sizer('G_HYBRID', 'HYBRID', strength=s6, gate=gate, momentum='GATED', **kw),
        'F_MOMENTUM_SLOPE': Sizer('F_MOMENTUM_SLOPE', 'MOMENTUM', strength=s7, momentum='FORCED', **kw),
        'Q_INTEGRATED': Sizer('Q_INTEGRATED', 'HYBRID', strength=s7, momentum='FORCED', **kw),
    }


def equal_risk(trades, base_by_id):
    """M3: policy net - k x fixed-1 net on the shared path, k = sum(q x risk) / sum(risk)."""
    pairs = [(t['quantity'], base_by_id[t['signal_id']]) for t in trades if t['signal_id'] in base_by_id]
    if not pairs:
        return None, None
    risk = sum(b['planned_loss_usd'] for _, b in pairs)
    k = sum(q * b['planned_loss_usd'] for q, b in pairs) / risk if risk else 0.0
    return round(sum(q * b['net_usd'] for q, b in pairs) - k * sum(b['net_usd'] for _, b in pairs), 2), round(k, 3)


def holm(pvalues):
    """{name: adjusted p} (Holm step-down)."""
    order = sorted(pvalues, key=pvalues.get)
    out, running = {}, 0.0
    m = len(order)
    for rank, name in enumerate(order):
        running = max(running, min(1.0, (m - rank) * pvalues[name]))
        out[name] = round(running, 4)
    return out


def average_ranks(x):
    """Ranks with ties sharing their mean rank (the fork's _spearman ranks ties by position, which is wrong for sizes)."""
    order = sorted(range(len(x)), key=lambda k: x[k])
    r = [0.0] * len(x)
    pos = 0
    while pos < len(order):
        end = pos
        while end + 1 < len(order) and x[order[end + 1]] == x[order[pos]]:
            end += 1
        for k in order[pos:end + 1]:
            r[k] = (pos + end) / 2
        pos = end + 1
    return r


def spearman(a, b):
    """Tie-aware Spearman rho; None when either side is constant or too short."""
    if len(a) < 3 or len(set(a)) < 2 or len(set(b)) < 2:
        return None
    ra, rb = average_ranks(a), average_ranks(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return round(cov / (va * vb), 4)


def main(argv=None):
    global CONFIG
    p = ArgumentParser()
    p.add_argument('--data')
    p.add_argument('--out', default=str(OUT))
    args = p.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ctx = context.load(args.data)
    CONFIG = ctx['config']
    base_dir = ctx['base']
    args.history, args.fresh = str(base_dir / 'history_20261112_mgcmcl'), str(base_dir / 'history_20261113_holdout')
    facts = facts_from(ctx)
    account = Account(facts['equity'], facts['usdkrw'], facts['margins'])
    books = Books({'AFTERNOON': base_dir / 'clock_20261112_mgcmcl' / 'capture.jsonl'}, facts['ticks'])
    per_root, info = holdout_items(ctx, args)

    scopes = {'HOLDOUT_COMBINED': {name: combine({r: per_root[r][name] for r in per_root}, ctx['scores'], ctx['roles']) for name in SESSIONS},
              'HOLDOUT_MGC': {name: per_root['MGC'][name] for name in SESSIONS}}
    ids = [it['s']['signal_id'] for sc in scopes['HOLDOUT_COMBINED'].values() for its in sc.values() for it in its]
    assert len(ids) == len(set(ids)), 'signal ids must be unique across sessions'

    # strength reference: contest-window OOS days and the 11/12 replay, then the holdout sessions, all in time order
    merged = {}
    for scope in ('COMBINED_OOS', 'REHEARSAL_20261112'):
        for day, its in ctx['scopes'][scope].items():
            merged.setdefault((day, WINDOW_ORDER), []).extend(its)
    for name in SESSIONS:
        for key, its in scopes['HOLDOUT_COMBINED'][name].items():
            merged.setdefault(key, []).extend(its)
    s6, s7 = strengths(merged, Strength), strengths(merged, Strength7)
    # gate: frozen to the contest-window OOS outcomes (fork definition), queried with the holdout date
    window_base = run_policy(ctx['scopes']['COMBINED_OOS'], CONFIG, Policy.baseline(CONFIG), account)[0]
    gate = Gate({t['signal_id']: (date.fromisoformat(t['entry_time'][:10]), s6.get(t['signal_id'], (None,))[0], t['net_usd']) for t in window_base})

    rows, decisions, verdict_rows, daily_rows = [], [], [], []
    replay_trades = []
    base = {sc: run_scope(scopes[sc], lambda: Policy.baseline(CONFIG), account)[0] for sc in scopes}
    base_by_id = {t['signal_id']: t for sc in base for t in base[sc]}
    for budget in BUDGETS:
        pols = sizers(budget, facts, books, s6, s7, gate)
        for sc, scope in scopes.items():
            for name, sizer in pols.items():
                free, _ = run_scope(scope, lambda: engine_policy(name, sizer, budget=budget, mode='FULL_SAME_PRICE', books=books, source='AFTERNOON',
                                                                 facts=facts, path_free=True), account)
                dec = decomposition(free, base_by_id) or {}
                m3, k = equal_risk(free, base_by_id)
                pairs = [(t['quantity'], base_by_id[t['signal_id']]['net_usd']) for t in free if t['signal_id'] in base_by_id]
                real, blocked = run_scope(scope, lambda: engine_policy(name, sizer, budget=budget, mode=REALISTIC_MODE, books=books, source='AFTERNOON',
                                                                       facts=facts), account)
                m = metrics(real, blocked, facts, budget)
                if (sc, budget, name) == ('HOLDOUT_MGC', 500, 'Q_INTEGRATED'):
                    replay_trades = real
                n_eq = max(1, int(round(m['mean_q']))) if m['mean_q'] else 1
                eq_sizer = Sizer('B_FIXED_EQ', 'FIXED', n=n_eq, budget=budget, facts=facts, books=books)
                eq, eq_blocked = run_scope(scope, lambda: engine_policy('B_FIXED_EQ', eq_sizer, budget=budget, mode=REALISTIC_MODE, books=books,
                                                                        source='AFTERNOON', facts=facts), account)
                eq_net = round(sum(t['net_usd'] for t in eq), 2)
                by_session = {}
                for t in real:
                    by_session[t['session']] = by_session.get(t['session'], 0.0) + t['net_usd']
                rows.append({'scope': sc, 'budget_usd': budget, 'policy': name, **m,
                             'net_asia_0900_usd': round(by_session.get('ASIA_0900', 0.0), 2), 'net_eu_1900_usd': round(by_session.get('EU_1900', 0.0), 2),
                             'M1_selection_usd': dec.get('selection_effect_usd'), 'M1_perm_p': dec.get('selection_perm_p_value'),
                             'M1_boot_p05': dec.get('selection_boot_p05'), 'M1_boot_p95': dec.get('selection_boot_p95'),
                             'leverage_effect_usd': dec.get('leverage_effect_usd'), 'shared_path_trades': dec.get('shared_path_trades'),
                             'shared_path_mean_q': dec.get('mean_q'), 'spearman_q_vs_1contract_net': spearman([a for a, _ in pairs], [b for _, b in pairs]),
                             'M2_equal_mean_fixed_n': n_eq, 'M2_equal_mean_fixed_net_usd': eq_net, 'M2_policy_minus_equal_mean_usd': round(m['net_usd'] - eq_net, 2),
                             'M3_policy_minus_equal_risk_usd': m3, 'M3_risk_multiplier_k': k})
                sess = {}
                for t in real:
                    sess[t['session_key']] = sess.get(t['session_key'], 0.0) + t['net_usd']
                daily_rows += [{'scope': sc, 'budget_usd': budget, 'policy': name, 'session': k_, 'net_usd': round(v, 2)} for k_, v in sorted(sess.items())]
                if sc == 'HOLDOUT_COMBINED' and budget == 500 and name in ('G_HYBRID', 'Q_INTEGRATED', 'D_ATR_RISK'):
                    for t in real:
                        d = t.get('decision') or {}
                        decisions.append({'policy': name, 'session': t['session'], 'signal_id': t['signal_id'], 'entry_time': t['entry_time'], 'root': t['root'],
                                          'direction': t['direction'], 'recommended': d.get('recommended'), 'filled': t['quantity'],
                                          'strength': d.get('strength'), 'features': json.dumps(d.get('features')), 'binding': ','.join(d.get('binding') or []),
                                          'expected_stop_loss_usd': d.get('expected_stop_loss_usd'), 'margin_usd': d.get('margin_usd'),
                                          'net_usd': t['net_usd'], 'net_1_contract_usd': base_by_id.get(t['signal_id'], {}).get('net_usd'),
                                          'reasons': ' | '.join(d.get('reasons') or [])})

    # pre-registered decision
    primary = {r['policy']: r for r in rows if r['scope'] == 'HOLDOUT_COMBINED' and r['budget_usd'] == 500 and r['policy'] in ADAPTIVE}
    at1000 = {r['policy']: r for r in rows if r['scope'] == 'HOLDOUT_COMBINED' and r['budget_usd'] == 1000 and r['policy'] in ADAPTIVE}
    fixed1 = next(r for r in rows if r['scope'] == 'HOLDOUT_COMBINED' and r['budget_usd'] == 500 and r['policy'] == 'A_FIXED_1')
    adjusted = holm({k: v['M1_perm_p'] for k, v in primary.items() if v['M1_perm_p'] is not None})
    for name, r in primary.items():
        p_raw, p_adj = r['M1_perm_p'], adjusted.get(name)
        verified = (r['M1_selection_usd'] or 0) > 0 and p_adj is not None and p_adj < ALPHA and r['M2_policy_minus_equal_mean_usd'] > 0 \
            and (r['M3_policy_minus_equal_risk_usd'] or 0) > 0 and (at1000[name]['M1_selection_usd'] or 0) > 0
        label = 'SELECTION_VERIFIED' if verified else 'ADVERSE' if (r['M1_selection_usd'] or 0) < 0 and p_raw is not None and p_raw > 0.95 else 'NO_EVIDENCE'
        verdict_rows.append({'policy': name, 'verdict': label, 'M1_selection_usd': r['M1_selection_usd'], 'M1_perm_p': p_raw, 'M1_holm_p': p_adj,
                             'M2_policy_minus_equal_mean_usd': r['M2_policy_minus_equal_mean_usd'], 'M3_policy_minus_equal_risk_usd': r['M3_policy_minus_equal_risk_usd'],
                             'M1_selection_at_1000_usd': at1000[name]['M1_selection_usd'], 'net_usd': r['net_usd'], 'fixed1_net_usd': fixed1['net_usd'],
                             'net_minus_fixed1_usd': round(r['net_usd'] - fixed1['net_usd'], 2), 'mean_q': r['mean_q'], 'max_q': r['max_q']})
    overall = 'SELECTION_VERIFIED' if any(v['verdict'] == 'SELECTION_VERIFIED' for v in verdict_rows) else 'INSUFFICIENT'
    go = {'adaptive_sizing_for_1500_today': 'NO-GO',
          'conditions': {'selection_verified_policy': overall == 'SELECTION_VERIFIED',
                         'verified_policy_beats_fixed1_on_holdout': any(v['verdict'] == 'SELECTION_VERIFIED' and v['net_minus_fixed1_usd'] > 0 for v in verdict_rows),
                         'live_runner_supports_per_trade_quantity': False, 'tested_on_demo_with_more_than_one_contract': False, 'user_approval': False},
          'contest_window_unused_data': 'NONE (INSUFFICIENT for window-specific claims)'}
    go['adaptive_sizing_for_1500_today'] = 'GO' if all(go['conditions'].values()) else 'NO-GO'

    write_csv(out / 'holdout_policy_comparison.csv', rows)
    write_csv(out / 'holdout_verdict.csv', verdict_rows)
    write_csv(out / 'holdout_session_pnl.csv', daily_rows)
    write_csv(out / 'holdout_decisions.csv', decisions)
    replay_rows, account_after = fake_replay.replay(replay_trades)
    write_csv(out / 'fake_broker_replay.csv', replay_rows)
    replay_summary = {'policy': 'Q_INTEGRATED', 'scope': 'HOLDOUT_MGC', 'budget_usd': 500, 'trades': len(replay_rows),
                      'quantities': sorted({r['quantity'] for r in replay_rows}),
                      'all_quantities_match': all(r['machine_quantity'] == r['quantity'] for r in replay_rows),
                      'all_pnl_match': all(abs(r['machine_net_usd'] - r['engine_net_usd']) < 1e-6 for r in replay_rows),
                      'all_flat_after_each_trade': all(r['flat_after'] for r in replay_rows), 'account_after': account_after}
    summary = {'preregistration_commit': '2e59111', 'data': info, 'sessions': {k: v[1] for k, v in SESSIONS.items()}, 'budgets': BUDGETS,
               'permutations': PERM, 'alpha': ALPHA, 'overall': overall, 'go_no_go': go,
               'baseline_1_contract': {sc: {'trades': len(base[sc]), 'net_usd': round(sum(t['net_usd'] for t in base[sc]), 2),
                                            'by_session': {n: round(sum(t['net_usd'] for t in base[sc] if t['session'] == n), 2) for n in SESSIONS}}
                                       for sc in base},
               'fake_broker_replay': replay_summary,
               'holdout_sessions_by_scope': {sc: {n: len(scopes[sc][n]) for n in SESSIONS} for sc in scopes}}
    (out / 'holdout_summary.json').write_text(json.dumps(summary, indent=2, default=str), encoding='utf-8', newline='\n')
    print(json.dumps({'overall': overall, 'go': go['adaptive_sizing_for_1500_today'], 'baseline': summary['baseline_1_contract'], 'data': info}, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
