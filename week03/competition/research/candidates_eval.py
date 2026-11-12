"""Compare the live H1 with the research candidates on identical days, costs and walk-forward rules.

    python -m week03.competition.research.candidates_eval --history <dir> --discovery <discovery.json> [--out <dir>]

Everything is shared with research/backtest.py: the same recorded bars, the same fill model
(next-bar open +/- half spread + slippage, fees on top), the same expanding walk-forward
(parameters for day k from days before k), the same exit grid and the same edge thresholds.
The baseline H1 is re-run through this code path so the comparison is like for like.

Caveat that the report repeats: the out-of-sample days were already looked at for the
baseline, and several candidates are compared on them. A candidate that merely looks better
on these 14/9 days is not thereby verified; the promotion rule below is deliberately strict.
"""
from datetime import datetime
from itertools import product
from pathlib import Path
import argparse
import json

from ..common import KST, RESULTS, UTC, load_config, parse_hm, stamp
from ..strategy.candidates import CandidateEngine, load_candidates
from ..strategy.hypotheses import LONG, SHORT, WAIT, HypothesisEngine
from . import backtest, frequency

EXIT_GRID = backtest.GRID['exit']


def expand(grid):
    keys = list(grid)
    return [dict(zip(keys, values)) for values in product(*(grid[k] for k in keys))]


def strategies(candidates):
    """name -> (engine factory(root, inst, config, h_params, exit_params), parameter grid)."""
    def live(root, inst, config, h, e):
        return HypothesisEngine(root, inst, config, overrides={'H1': h, 'exit': e}, enabled=('H1',))

    def candidate(name):
        def make(root, inst, config, h, e):
            return CandidateEngine(root, inst, config, overrides={name: h, 'exit': e}, enabled=(name,), candidates=candidates)
        return make

    out = {'H1': (live, expand(backtest.GRID['H1']))}
    for name in ('H1S', 'H1C', 'H1SC', 'H2R'):
        out[name] = (candidate(name), expand(candidates[name]['grid']))
    return out


def generate(root, inst, rows, days, config, factory, h_params, exit_config):
    """Like backtest.generate, plus the count of signals lost to the cost gate."""
    out, waits = {}, {LONG: 0, SHORT: 0}
    fired = {LONG: 0, SHORT: 0}
    start = parse_hm(config['window']['start'])
    cutoff = parse_hm(config['window']['entry_cutoff'])
    for day, span in days.items():
        engine = factory(root, inst, config, h_params, exit_config)
        found = []
        for i in range(span['first'], span['window'][-1] + 1):
            for s in engine.on_bar(rows[i]):
                moment = rows[i]['t'].astimezone(KST).time()
                if moment < start:
                    continue
                if moment < cutoff:
                    fired[s['direction']] += 1
                    waits[s['direction']] += s['decision'] == WAIT
                if s['decision'] != WAIT:
                    found.append((i, s))
        out[day] = found
    return out, fired, waits


def walk_forward(table, order, min_train):
    """(forced OOS trades, gated OOS trades, per-day choices). Forced always trades the best past set."""
    forced, gated, choices = [], [], []
    for k in range(min_train, len(order)):
        past = order[:k]
        ranked = [(backtest.score([t for day in past for t in row['per_day'][day]]), i) for i, row in enumerate(table)]
        ranked = [x for x in ranked if x[0] is not None]
        if ranked:
            best_score, index = max(ranked)
            row = table[index]
        else:
            best_score, row = None, table[0]
        day = order[k]
        forced += row['per_day'][day]
        trade = best_score is not None and best_score > 0
        if trade:
            gated += row['per_day'][day]
        choices.append({'day': day.isoformat(), 'params': {**row['h'], **row['e']}, 'past_score': None if best_score is None else round(best_score, 3),
                        'gate': 'TRADE' if trade else 'H0_NO_TRADE', 'oos_trades': len(row['per_day'][day])})
    return forced, gated, choices


def brief(trades):
    m = backtest.metrics(trades)
    return {k: m.get(k) for k in ('trades', 'win_rate', 'net_usd', 'mean_net_usd', 'ci95', 'profit_factor', 'max_drawdown_usd',
                                  'avg_hold_seconds', 'days_traded', 'exit_reasons')}


def evaluate(data, config, candidates, min_train):
    exit_base = config['strategy']['exit']
    result = {}
    for name, (factory, grid) in strategies(candidates).items():
        result[name] = {}
        for root, d in data.items():
            inst, rows, days = d['inst'], d['rows'], d['days']
            order = sorted(days)
            fill = backtest.Fill(config, root)
            table = []
            for h_params in grid:
                for e_params in expand(EXIT_GRID):
                    exit_config = {**exit_base, **e_params}
                    signals, fired, waits = generate(root, inst, rows, days, config, factory, h_params, exit_config)
                    per_day = {day: backtest.simulate_day(signals[day], rows, inst, config, fill, exit_config) for day in order}
                    table.append({'h': h_params, 'e': e_params, 'per_day': per_day, 'fired': fired, 'waits': waits,
                                  'actionable': {d_: sum(1 for day in order for _, s in signals[day] if s['direction'] == d_) for d_ in (LONG, SHORT)}})
            forced, gated, choices = walk_forward(table, order, min_train)
            m = backtest.metrics(forced)
            oos_days = len(order) - min_train
            # the default parameter set, for the signal funnel by side (first grid row is not necessarily the default)
            default_signals, fired, waits = generate(root, inst, rows, days, config, factory, {}, exit_base)
            default_trades = [t for day in order for t in backtest.simulate_day(default_signals[day], rows, inst, config, fill, exit_base)]
            sides = {}
            for direction in (LONG, SHORT):
                actionable = fired[direction] - waits[direction]          # inside the entry window only
                traded = [t for t in default_trades if t['direction'] == direction]
                lost = {}
                for day in order:
                    day_trades = [t for t in default_trades if t['entry_time'][:10] == day.isoformat()]
                    for reason, count in frequency.attrition(default_signals[day], day_trades, rows, config)[direction].items():
                        lost[reason] = lost.get(reason, 0) + count
                by_variant = {}
                for t in traded:
                    v = by_variant.setdefault(t['variant'], {'trades': 0, 'net_usd': 0.0, 'gross_usd': 0.0})
                    v['trades'] += 1
                    v['net_usd'] = round(v['net_usd'] + t['net_usd'], 2)
                    v['gross_usd'] = round(v['gross_usd'] + t['gross_usd'], 2)
                sides[direction] = {'fired': fired[direction], 'blocked_by_cost_gate': waits[direction], 'actionable': actionable,
                                    'traded': len(traded), 'actionable_not_traded_because': lost,
                                    'net_usd': round(sum(t['net_usd'] for t in traded), 2),
                                    'gross_usd_before_costs': round(sum(t['gross_usd'] for t in traded), 2), 'by_variant': by_variant}
            result[name][root] = {
                'status': backtest.classify(m, config), 'parameter_sets': len(table), 'oos_days': oos_days,
                'oos': brief(forced), 'oos_gross_usd_before_costs': m.get('gross_usd'),
                'oos_costs_usd': None if not m.get('trades') else round(m['fees_usd'] + m['spread_cost_usd'] + m['slippage_cost_usd'], 2),
                'oos_trades_per_day': round(len(forced) / oos_days, 2) if oos_days else None,
                'oos_long': brief([t for t in forced if t['direction'] == LONG]),
                'oos_short': brief([t for t in forced if t['direction'] == SHORT]),
                'oos_gated': brief(gated), 'gate_days_traded': sum(1 for c in choices if c['gate'] == 'TRADE'),
                'choices': choices,
                'default_params_all_days_funnel': sides, 'default_params_all_days': brief(default_trades),
                'oos_trades_detail': forced}
    return result


def compare(result):
    """Promotion rule: a candidate must beat the live H1 on OOS total net AND net per trade in the same
    instrument, must not be FAIL, and (being the honest bar for a DEMO candidate) must not lose money OOS."""
    out = {}
    for name, by_root in result.items():
        if name == 'H1':
            continue
        out[name] = {}
        for root, r in by_root.items():
            base = result['H1'][root]['oos']
            c = r['oos']
            better_total = c['net_usd'] > base['net_usd']
            better_mean = (c.get('mean_net_usd') is not None and base.get('mean_net_usd') is not None
                           and c['mean_net_usd'] > base['mean_net_usd'])
            verdict = {'oos_trades': c['trades'], 'baseline_trades': base['trades'], 'more_frequent': c['trades'] > base['trades'],
                       'better_total_net': better_total, 'better_net_per_trade': better_mean, 'status': r['status'],
                       'positive_oos_net': c['net_usd'] > 0}
            verdict['beats_baseline_oos'] = bool(better_total and better_mean and r['status'] != 'FAIL' and c['trades'] > 0)
            verdict['demo_candidate_before_execution_test'] = bool(verdict['beats_baseline_oos'] and verdict['positive_oos_net'])
            out[name][root] = verdict
    return out


def run(args):
    config = load_config(getattr(args, 'config', None))
    candidates = load_candidates(getattr(args, 'candidates', None))
    now = datetime.now(UTC)
    out = Path(args.out) if args.out else RESULTS / ('candidate_research_' + now.astimezone(KST).strftime('%Y%m%d'))
    out.mkdir(parents=True, exist_ok=True)
    data = backtest.load(args, config)
    freq = frequency.analyze(data, config)
    result = evaluate(data, config, candidates, args.min_train_days)
    comparison = compare(result)
    for name, by_root in result.items():
        for root, r in by_root.items():
            with (out / ('oos_trades_%s_%s.jsonl' % (root, name))).open('w', encoding='utf-8', newline='\n') as f:
                for t in r.pop('oos_trades_detail'):
                    f.write(json.dumps(t) + '\n')
    report = {'generated': stamp(now), 'method': 'same bars, fill model, exit grid and expanding walk-forward (min_train_days=%d) as research/backtest.py' % args.min_train_days,
              'caveat': 'OOS days are reused across the baseline and four candidates; a better number here is not a verified edge',
              'data': {r: {'days': len(d['days']), 'source_hash': d['report']['source_hash']} for r, d in data.items()},
              'h1_frequency_analysis': freq, 'strategies': result, 'comparison_vs_live_H1': comparison, 'candidates_config': candidates}
    (out / 'candidate_report.json').write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
    return report, out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--history', required=True)
    p.add_argument('--discovery', required=True)
    p.add_argument('--out')
    p.add_argument('--roots', default='MGC,MCL')
    p.add_argument('--min-train-days', type=int, default=8)
    p.add_argument('--candidates', help='candidate definitions (default config/candidates.json)')
    p.add_argument('--config')
    args = p.parse_args(argv)
    report, out = run(args)
    rows = []
    for name, by_root in report['strategies'].items():
        for root, r in by_root.items():
            o = r['oos']
            rows.append({'strategy': name, 'root': root, 'status': r['status'], 'oos_trades': o['trades'], 'per_day': r['oos_trades_per_day'],
                         'mean_net': o.get('mean_net_usd'), 'net': o['net_usd'], 'max_dd': o.get('max_drawdown_usd'), 'ci95': o.get('ci95'),
                         'long': (r['oos_long']['trades'], r['oos_long']['net_usd']), 'short': (r['oos_short']['trades'], r['oos_short']['net_usd']),
                         'gated': (r['oos_gated']['trades'], r['oos_gated']['net_usd'])})
    print(json.dumps({'out': str(out), 'table': rows, 'comparison': report['comparison_vs_live_H1']}, indent=1, default=str))


if __name__ == '__main__':
    main()
