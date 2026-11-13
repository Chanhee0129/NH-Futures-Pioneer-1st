"""Backtest of the ATR risk-budget sizing (execution/sizing.risk_size) on the existing H1 signals (exploratory).

    python -m week03.competition.research.atr_sizing_eval --history <research dir> --history <evening dir> --history <holdout dir>

Every experiment uses the SAME H1 signals (live parameters), the SAME 1-contract fills from research/backtest.simulate_day
(next-bar open +/- half spread + slippage, fees on top), the SAME exits, and the SAME daily loss limit, consecutive-loss
stop and trades-per-day cap, applied to the sized P&L in entry order across both roots. Only the contract count differs:

    A  1 contract       B  ATR risk 0-5      C  ATR risk 0-3      D  ATR risk 0-2

Variants: OPERATIONAL (notional cap 100M KRW as configured; top-of-book proxy min(3, 20% of the signal-bar volume))
and RISK_ONLY (no notional or liquidity cap; margin still applies). Historical order books are not recorded, so the
liquidity cap is a stated assumption. The days were analysed many times before: this is exploratory, not evidence.
"""
from datetime import datetime, timedelta
from pathlib import Path
import argparse
import copy
import csv
import json

from ..common import KST, load_config
from ..execution.sizing import SizingInputs, risk_size
from ..market import bars as bars_mod
from ..market.features import build
from . import backtest as bt


class sb:
    """The few shared helpers (same as research/backtest.py usage; kept here so this file stands alone)."""
    INSTRUMENTS = {   # identical to contracts.instruments() on 2026-11-12 (run.json / readiness)
        'MGC': {'root': 'MGC', 'symbol': 'MGCZ26', 'exchange_code': 'FCME', 'tick': 0.1, 'tick_value': 1.0, 'multiplier': 10.0, 'role': 'primary'},
        'MCL': {'root': 'MCL', 'symbol': 'MCLF27', 'exchange_code': 'FCME', 'tick': 0.01, 'tick_value': 1.0, 'multiplier': 100.0, 'role': 'secondary'}}

    @staticmethod
    def load_rows(root, dirs):
        inst, index = sb.INSTRUMENTS[root], {}
        for d in dirs:
            p = Path(d) / (root + '.jsonl')
            if p.is_file():
                for b in bars_mod.load_history(p, inst['symbol'], inst['exchange_code'])[0]:
                    index[b['start']] = b                      # later folders win on overlap
        return build([index[k] for k in sorted(index)]), None

    @staticmethod
    def exit_config(config, live_params, root):
        return {**config['strategy']['exit'], **live_params[root + ':H1']['exit']}

    @staticmethod
    def baseline_signals(root, rows, days, config, live_params):
        return bt.generate(root, sb.INSTRUMENTS[root], rows, days, config, 'H1', live_params[root + ':H1']['h'],
                           sb.exit_config(config, live_params, root))

    @staticmethod
    def simulate(root, rows, days, signals, config, live_params):
        fill, ex, out = bt.Fill(config, root), sb.exit_config(config, live_params, root), []
        for d in sorted(days):
            for t in bt.simulate_day(signals.get(d, []), rows, sb.INSTRUMENTS[root], config, fill, ex):
                t['day'] = d.isoformat()
                out.append(t)
        return out

OUT = Path(__file__).resolve().parent / 'atr_sizing_results'
MARGINS = {'MGC': 2131.0, 'MCL': 921.0}            # NH published margins, preflight 2026-11-13 11:55 KST
USDKRW = 1332.4                                   # same preflight
DEMO_TOP_OF_BOOK = 3                              # NH DEMO best-level size observed 11/12-11/13 (QUOTE_SIZE study)
POLICIES = {'A_fixed_1': None, 'B_atr_0_5': 5, 'C_atr_0_3': 3, 'D_atr_0_2': 2}
PARAMS = {'risk_fraction': 0.002, 'trade_risk_cap_usd': 150, 'extra_slippage_ticks': 0, 'top_of_book_fraction': 1.0,
          'margin_buffer_usd': 100, 'max_contracts_by_hypothesis': {'H1': 5, 'H3': 1}}


def unlimited(config):
    c = copy.deepcopy(config)
    c['risk'].update(strategy_loss_limit_usd=1e9, max_consecutive_losses=10 ** 6, max_trades_per_day=10 ** 6)
    return c


def one_contract_trades(rows_by_root, config, live_params):
    """Per root, per day: the 1-contract trade sequence with the daily limits switched off (limits are re-applied on sized P&L)."""
    out = []
    cfg = unlimited(config)
    for root, rows in rows_by_root.items():
        days = {d: v for d, v in bt.day_windows(rows, config).items() if d <= datetime(2026, 11, 12).date()}
        sig = sb.baseline_signals(root, rows, days, config, live_params)
        index = {f['t'].isoformat(): i for i, f in enumerate(rows)}
        for t in sb.simulate(root, rows, days, sig, cfg, live_params):
            t['signal_volume'] = rows[index[t['signal_bar_end']]]['volume']
            t['entry_price_mid'] = t['entry']
            out.append(t)
    return sorted(out, key=lambda t: t['entry_time'])


def size_trade(t, policy_cap, variant, equity, realized_day, open_risk, config):
    if policy_cap is None:
        return 1, 'fixed', {}
    inst = sb.INSTRUMENTS[t['root']]
    c = config['costs']
    liquidity = min(DEMO_TOP_OF_BOOK, int(0.2 * t['signal_volume'])) if variant == 'OPERATIONAL' else 99
    inp = SizingInputs(hypothesis='H1', stop_ticks=t['risk_ticks'], tick_value_usd=inst['tick_value'], fee_per_side_usd=c['fee_per_side_usd'],
                       spread_ticks=c['spread_ticks'][t['root']], slippage_ticks=c['slippage_ticks'], equity_usd=equity,
                       realized_net_usd=realized_day, daily_loss_limit_usd=config['risk']['strategy_loss_limit_usd'],
                       margin_per_contract_usd=MARGINS[t['root']], orderable_cash_usd=equity, top_of_book_qty=liquidity,
                       price=t['entry'], multiplier=inst['multiplier'], usdkrw=USDKRW,
                       max_gross_krw=config['risk']['max_gross_krw'] if variant == 'OPERATIONAL' else 1e15,
                       max_contracts_config=policy_cap, open_risk_usd=open_risk)
    d = risk_size(inp, {**PARAMS, 'hard_cap': policy_cap})
    return d.contracts, d.binding, d.components


def run_policy(trades, policy_cap, variant, config, *, impact_ticks_per_extra_contract=0.0):
    """Apply sizing and the strategy limits in entry order (both roots share the daily budget, as in the live machine)."""
    r = config['risk']
    equity, ledger = 100000.0, []
    day_state = {}
    open_trades = []
    for t in trades:
        day = t['day']
        st = day_state.setdefault(day, {'net': 0.0, 'losses': 0, 'count': 0, 'stopped': False})
        entry = datetime.fromisoformat(t['entry_time'])
        open_trades = [o for o in open_trades if datetime.fromisoformat(o['exit_time']) > entry]
        realized = sum(x['net_usd_sized'] for x in ledger if x['day'] == day and datetime.fromisoformat(x['exit_time']) <= entry)
        st['net'] = realized
        if st['net'] <= -r['strategy_loss_limit_usd'] or st['losses'] >= r['max_consecutive_losses'] or st['count'] >= r['max_trades_per_day']:
            continue
        open_risk = sum(o['n'] * o['unit_risk'] for o in open_trades)
        n, binding, comp = size_trade(t, policy_cap, variant, equity, realized, open_risk, config)
        unit_risk = comp.get('unit_risk_usd', 0.0)
        rec = {**{k: t[k] for k in ('root', 'day', 'direction', 'entry_time', 'exit_time', 'reason', 'net_usd', 'risk_ticks')},
               'n': n, 'binding': binding, 'unit_risk': unit_risk, 'risk_budget_usd': comp.get('risk_budget_usd'), 'caps': comp.get('caps')}
        if n == 0:
            rec['net_usd_sized'] = 0.0
            ledger.append({**rec, 'skipped': True})
            continue
        tv = sb.INSTRUMENTS[t['root']]['tick_value']
        impact = impact_ticks_per_extra_contract * max(n - 1, 0) * n * tv * 2      # every contract pays it on entry and exit
        rec['net_usd_sized'] = round(n * t['net_usd'] - impact, 2)
        rec['risk_budget_exceeded'] = bool(policy_cap is not None and rec['net_usd_sized'] < -(rec['risk_budget_usd'] or 0) - 1e-9)
        ledger.append(rec)
        open_trades.append(rec)
        st['count'] += 1
        st['losses'] = st['losses'] + 1 if rec['net_usd_sized'] < 0 else 0
        equity += rec['net_usd_sized']
    return ledger


def summarise(ledger):
    taken = [x for x in ledger if not x.get('skipped')]
    nets = [x['net_usd_sized'] for x in sorted(taken, key=lambda x: x['exit_time'])]
    eq = peak = dd = 0.0
    for v in nets:
        eq += v
        peak, dd = max(peak, eq), max(dd, peak - eq)
    by_day = {}
    for x in taken:
        by_day[x['day']] = by_day.get(x['day'], 0.0) + x['net_usd_sized']
    dist = {str(k): 0 for k in range(6)}
    for x in ledger:
        dist[str(x['n'])] += 1
    caps = {}
    for x in ledger:
        if x.get('caps'):
            caps[x['binding']] = caps.get(x['binding'], 0) + 1
    contracts = sum(x['n'] for x in taken)
    return {'trades': len(taken), 'contracts_traded': contracts, 'net_usd': round(sum(nets), 2),
            'mean_net_per_trade': round(sum(nets) / len(nets), 2) if nets else None,
            'mean_net_per_contract': round(sum(nets) / contracts, 2) if contracts else None,
            'max_drawdown_usd': round(dd, 2), 'worst_trade_usd': round(min(nets), 2) if nets else None,
            'worst_day_usd': round(min(by_day.values()), 2) if by_day else None, 'days': len(by_day),
            'contract_distribution': dist, 'zero_size_blocked': dist['0'], 'binding_cap_counts': caps,
            'risk_budget_exceeded': sum(1 for x in taken if x.get('risk_budget_exceeded')),
            'days_below_daily_limit': sum(1 for v in by_day.values() if v < -0.0 and v <= -150)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--history', action='append', required=True)
    ap.add_argument('--out', default=str(OUT))
    ap.add_argument('--loss-limit', type=float, action='append', help='daily loss limit(s) to run (default: config value and 300)')
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    base_config = load_config()
    live_params = json.loads((Path(__file__).resolve().parents[1] / 'results' / 'research_20261112' / 'edge.json').read_text(encoding='utf-8'))['live_params']
    rows = {root: sb.load_rows(root, a.history)[0] for root in ('MGC', 'MCL')}
    limits = a.loss_limit or [float(base_config['risk']['strategy_loss_limit_usd']), 300.0]
    report, table, ledgers = {'generated_kst': datetime.now(KST).isoformat(timespec='seconds'), 'params': PARAMS, 'margins': MARGINS,
                              'usdkrw': USDKRW, 'demo_top_of_book_assumption': DEMO_TOP_OF_BOOK, 'results': {}}, [], []
    for limit in limits:
        config = copy.deepcopy(base_config)
        config['risk']['strategy_loss_limit_usd'] = limit
        trades = one_contract_trades(rows, config, live_params)
        for variant in ('OPERATIONAL', 'RISK_ONLY'):
            for impact in (0.0, 1.0):
                base = None
                for name, cap in POLICIES.items():
                    led = run_policy(trades, cap, variant, config, impact_ticks_per_extra_contract=impact)
                    s = summarise(led)
                    base = base or s
                    s['extra_net_vs_1_contract'] = round(s['net_usd'] - base['net_usd'], 2)
                    s['mdd_change_vs_1_contract'] = round(s['max_drawdown_usd'] - base['max_drawdown_usd'], 2)
                    key = 'limit%d|%s|impact%d|%s' % (limit, variant, impact, name)
                    report['results'][key] = s
                    table.append({'daily_loss_limit': limit, 'variant': variant, 'impact_ticks_per_extra_contract': impact, 'policy': name,
                                  **{k: v for k, v in s.items() if not isinstance(v, dict)}, **{'n%s' % k: v for k, v in s['contract_distribution'].items()}})
                    if impact == 0.0:
                        ledgers += [{'daily_loss_limit': limit, 'variant': variant, 'policy': name, **{k: v for k, v in x.items() if k != 'caps'}} for x in led]
    with (out / 'sizing_comparison.csv').open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(table[0]))
        w.writeheader()
        w.writerows(table)
    keys = sorted({k for x in ledgers for k in x})
    with (out / 'sizing_ledger.csv').open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(ledgers)
    (out / 'report.json').write_text(json.dumps(report, indent=1, default=str), encoding='utf-8')
    for row in table:
        if row['impact_ticks_per_extra_contract'] == 0.0:
            print(row['daily_loss_limit'], row['variant'], row['policy'], 'tr', row['trades'], 'ctr', row['contracts_traded'], 'net', row['net_usd'],
                  'pt', row['mean_net_per_trade'], 'pc', row['mean_net_per_contract'], 'mdd', row['max_drawdown_usd'], 'worst', row['worst_trade_usd'],
                  'wday', row['worst_day_usd'], 'dist', [row['n%d' % k] for k in range(6)], 'extra', row['extra_net_vs_1_contract'],
                  'exceed', row['risk_budget_exceeded'])
    return report


if __name__ == '__main__':
    main()
