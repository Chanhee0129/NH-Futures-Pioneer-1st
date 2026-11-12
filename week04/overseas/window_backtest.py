"""Walk-forward comparison on the KST 15:00-18:00 window of archived NH one-minute bars.

Variants (all on the same aligned bars, same costs, same next-bar fills):
  MR_quant_only      native mean reversion (|Z|>=entry, target/stop/time/flatten) + cost filter
  MR_quant_llm_veto  MR_quant_only, each candidate reviewed once by the QuantHarness provider;
                     ALLOW trades, VETO/DEFER skip and record the trade that would have happened
  MR_no_cost_filter  MR signal without the cost gate (shows what the gate removes)
  MOM_relative       relative momentum: enter with a >=1 sigma 10-bar spread move confirmed by Z,
                     exit on momentum sign flip, 1 sigma adverse move, holding limit or flatten

Fills: signal on bar t close, fill at bar t+1 close with one tick slippage per fill and one
tick half-spread per fill per contract; public fees 2 USD per side per contract. No bar's
high/low is ever used, so intrabar target/stop touches are not assumed. Each day starts a
fresh engine (beta and baseline from that day's own prior bars), so nothing is fitted across
days or on the evaluation results. Parameters are the production defaults, fixed a priori.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, time, timezone
import json
from pathlib import Path
from statistics import mean, pstdev

from .market import KST, SOURCE
from .market_data import snapshot
from .qualification import config_for, load_history
from opportunity.engine import OpportunityEngine
from opportunity.sizing import choose_quantities
from opportunity.statistics import spread_value
from week03.archive.src.common import digest, stamp

TICK_VALUE = {'M2K': .5, 'MYM': .5}
FEE_PER_SIDE = 2.0
SLIPPAGE_TICKS = 1
HALF_SPREAD_TICKS = 1
MOM_LOOKBACK = 10
MOM_ENTRY_SIGMA = 1.0
MOM_CONFIRM_Z = .5
MOM_STOP_SIGMA = 1.0
MOM_REARM_SIGMA = .5


def hhmm(t):
    return time.fromisoformat(t)


def friction_usd(legs, ticks=SLIPPAGE_TICKS+HALF_SPREAD_TICKS):
    """Adverse price per fill (one side) for both legs, in USD."""
    return sum(q*ticks*tv for q, tv in legs)


def leg_pnl(direction, qa, qb, entry, exit_, mult_a, mult_b):
    """direction SHORT_SPREAD: sell A buy B at entry; reverse at exit. Prices are closes."""
    sa = -1 if direction == 'SHORT_SPREAD' else 1   # +1 = long primary
    return sa*qa*mult_a*(exit_[0]-entry[0]) - sa*qb*mult_b*(exit_[1]-entry[1])


class Variant:
    def __init__(self, name, *, strategy, cost_filter=True, reviewer=None):
        self.name, self.strategy, self.cost_filter, self.reviewer = name, strategy, cost_filter, reviewer
        self.trades, self.skipped, self.censored, self.llm = [], [], 0, Counter()
        self.gates = Counter()


def simulate_day(day, pairs, config, variants, tv, *, llm_clock_offset=1):
    """pairs: chronological aligned rows for one KST day incl. warm-up before 15:00."""
    engine = OpportunityEngine(config)
    open_pos = {v.name: None for v in variants}
    armed = {v.name: True for v in variants}
    cooldown = {v.name: None for v in variants}
    mult_a, mult_b = config.stock.multiplier, config.index.multiplier
    zs = []; spreads = []
    window_start, cutoff, flatten = hhmm(config.entry_start), hhmm(config.entry_cutoff), hhmm(config.flatten_time)
    pending = {v.name: None for v in variants}   # signal waiting for next-bar fill
    exits = {v.name: None for v in variants}

    def fill_prices(pair, side_a, side_b, qa, qb):
        """next-bar close plus friction; side +1 buy / -1 sell."""
        pa, pb = pair[0]['close'], pair[1]['close']
        fa = pa + side_a*(SLIPPAGE_TICKS+HALF_SPREAD_TICKS)*config.stock.tick_size
        fb = pb + side_b*(SLIPPAGE_TICKS+HALF_SPREAD_TICKS)*config.index.tick_size
        return fa, fb

    for i, pair in enumerate(pairs):
        end = stamp(pair[0]['bar_end']); observed = end+timedelta(seconds=2); local = end.astimezone(KST).time()
        row = snapshot(pair, observed)
        # 1) fills scheduled on the previous bar's signal happen at this bar's close
        for v in variants:
            sig = pending[v.name]
            if sig is not None:
                pending[v.name] = None
                if (end-stamp(sig['signal_bar_end'])).total_seconds() > 180:
                    v.censored += 1; continue
                sa = -1 if sig['direction'] == 'SHORT_SPREAD' else 1
                fa, fb = fill_prices(pair, sa, -sa, sig['qa'], sig['qb'])
                open_pos[v.name] = {**sig, 'entry_time': end.isoformat(), 'entry_fill': (fa, fb), 'entry_bar': i}
            ex = exits[v.name]
            if ex is not None:
                exits[v.name] = None; pos = open_pos[v.name]
                if pos is None:
                    continue
                if (end-stamp(ex['signal_bar_end'])).total_seconds() > 180:
                    v.censored += 1; open_pos[v.name] = None; continue
                sa = -1 if pos['direction'] == 'SHORT_SPREAD' else 1
                fa, fb = fill_prices(pair, -sa, sa, pos['qa'], pos['qb'])
                gross = leg_pnl(pos['direction'], pos['qa'], pos['qb'], pos['entry_fill'], (fa, fb), mult_a, mult_b)
                fees = 2*FEE_PER_SIDE*(pos['qa']+pos['qb'])
                trade = {**{k: pos[k] for k in ('direction', 'qa', 'qb', 'signal_z', 'entry_time', 'beta', 'strategy')},
                         'day': day, 'exit_time': end.isoformat(), 'exit_reason': ex['reason'],
                         'hold_seconds': (end-stamp(pos['entry_time'])).total_seconds(),
                         'gross_usd': round(gross, 2), 'fees_usd': fees, 'net_usd': round(gross-fees, 2),
                         'entry_fill': pos['entry_fill'], 'exit_fill': (fa, fb), 'llm': pos.get('llm')}
                (v.trades if pos.get('taken', True) else v.skipped).append(trade)
                open_pos[v.name] = None; cooldown[v.name] = end+timedelta(seconds=config.cooldown_seconds)
        # 2) engine update on this bar (no quotes: only metrics are produced)
        result = engine.update(row)
        metrics = result.get('metrics')
        if not metrics:
            continue
        z = metrics['z_score']; base = metrics['baseline']; model = engine.model
        spread = metrics['spread']; zs.append(z); spreads.append(spread)
        assert stamp(base['last_bar_end']) < end and stamp(model['last_return_end']) < end, 'OOS_LOOKAHEAD'
        mom = None
        if len(spreads) > MOM_LOOKBACK and base['std'] > 0:
            mom = (spread-spreads[-1-MOM_LOOKBACK])/base['std']
        # 3) exits / entries decided on this close, executed at the next bar
        for v in variants:
            pos = open_pos[v.name]
            if pos is not None and exits[v.name] is None:
                f = pos['frozen']; sign = 1 if pos['direction'] == 'SHORT_SPREAD' else -1
                fz = (spread_value(row.stock.close, row.index.close, f['beta'], f['ref_a'], f['ref_b'])-f['mean'])/f['std']
                signed = sign*fz
                reason = None
                if local >= flatten: reason = 'session_flatten'
                elif (end-stamp(pos['entry_time'])).total_seconds() >= config.max_holding_seconds: reason = 'max_holding_time'
                elif v.strategy == 'MR':
                    if signed <= config.exit_z: reason = 'spread_target'
                    elif signed >= config.stop_z: reason = 'spread_stop'
                else:  # momentum: ride the move; exit when it stalls or reverses against us
                    move = -sign*(fz-pos['entry_fz'])   # positive = spread moved further in the entry direction
                    if mom is not None and -sign*mom <= 0: reason = 'momentum_flip'
                    elif move <= -MOM_STOP_SIGMA: reason = 'momentum_stop'
                if reason:
                    exits[v.name] = {'reason': reason, 'signal_bar_end': end.isoformat()}
                continue
            if pos is not None or pending[v.name] is not None:
                continue
            # entry logic
            if v.strategy == 'MR':
                if abs(z) <= config.rearm_z: armed[v.name] = True
                if not (config.entry_z <= abs(z) < config.stop_z): continue
                if not armed[v.name]: v.gates['not_rearmed'] += 1; continue
            else:
                if mom is None: continue
                if abs(mom) < MOM_REARM_SIGMA: armed[v.name] = True
                if not (abs(mom) >= MOM_ENTRY_SIGMA and abs(z) >= MOM_CONFIRM_Z and (z > 0) == (mom > 0)): continue
                if not armed[v.name]: v.gates['not_rearmed'] += 1; continue
            v.gates['signal'] += 1
            if not (window_start <= local < cutoff): v.gates['outside_entry_window'] += 1; continue
            if cooldown[v.name] and end < cooldown[v.name]: v.gates['cooldown'] += 1; continue
            sizing = choose_quantities(config, model['beta'], model['reference_naver'], model['reference_index'],
                                       row.stock.close, row.index.close)
            if not sizing['ready']: v.gates['sizing_'+sizing['reason']] += 1; continue
            qa, qb = sizing['naver_quantity'], sizing['index_quantity']
            cash_scale = qa*mult_a*model['reference_naver']
            cost = 2*FEE_PER_SIDE*(qa+qb) + 2*friction_usd([(qa, tv[0]), (qb, tv[1])])
            if v.strategy == 'MR':
                direction = 'SHORT_SPREAD' if z > 0 else 'LONG_SPREAD'
                expected = cash_scale*(abs(z)-config.exit_z)*base['std']
            else:
                direction = 'LONG_SPREAD' if mom > 0 else 'SHORT_SPREAD'   # with the move
                expected = cash_scale*MOM_ENTRY_SIGMA*base['std']
            cost_ok = expected > cost*config.cost_buffer
            if v.cost_filter and not cost_ok: v.gates['cost_exceeds_opportunity'] += 1; continue
            v.gates['entered'] += 1
            armed[v.name] = False
            sig = {'strategy': v.strategy, 'direction': direction, 'qa': qa, 'qb': qb, 'signal_z': z, 'beta': model['beta'],
                   'signal_bar_end': end.isoformat(), 'entry_fz': z,
                   'frozen': {'beta': model['beta'], 'ref_a': model['reference_naver'], 'ref_b': model['reference_index'],
                              'mean': base['mean'], 'std': base['std']},
                   'expected_gross_usd': expected, 'estimated_cost_usd': cost, 'cost_filter_passed': cost_ok, 'taken': True}
            if v.reviewer is not None:
                verdict = v.reviewer(engine, row, sig, metrics, observed+timedelta(seconds=llm_clock_offset))
                v.llm[verdict['decision']] += 1
                sig['llm'] = verdict
                if verdict['decision'] != 'ENTER':
                    sig['taken'] = False
            pending[v.name] = sig
    # positions still open at the end of the day's bars are censored (no close available)
    for v in variants:
        if open_pos[v.name] is not None or pending[v.name] is not None:
            v.censored += 1
    return {'bars': len(pairs), 'z_observations': len(zs),
            'z_min': min(zs) if zs else None, 'z_max': max(zs) if zs else None,
            'entry_band_bars': sum(config.entry_z <= abs(x) < config.stop_z for x in zs)}


def summarize(trades):
    if not trades:
        return {'trades': 0}
    nets = [t['net_usd'] for t in trades]
    cum = peak = 0.0; mdd = 0.0
    for n in nets:
        cum += n; peak = max(peak, cum); mdd = min(mdd, cum-peak)
    forced = [t['net_usd'] for t in trades if t['exit_reason'] == 'session_flatten']
    return {'trades': len(trades), 'win_rate': sum(n > 0 for n in nets)/len(nets),
            'net_pnl_usd': round(sum(nets), 2), 'gross_pnl_usd': round(sum(t['gross_usd'] for t in trades), 2),
            'fees_usd': round(sum(t['fees_usd'] for t in trades), 2),
            'max_drawdown_usd': round(mdd, 2), 'expectancy_per_trade_usd': round(mean(nets), 2),
            'net_std_usd': round(pstdev(nets), 2) if len(nets) > 1 else None,
            'avg_hold_seconds': round(mean(t['hold_seconds'] for t in trades), 1),
            'forced_flatten_trades': len(forced), 'forced_flatten_pnl_usd': round(sum(forced), 2),
            'exit_reasons': dict(Counter(t['exit_reason'] for t in trades))}


def llm_reviewer(provider):
    from opportunity.decision_contract import build_decision_request, validate_decision_response

    def review(engine, row, sig, metrics, now):
        created = now; expires = now+timedelta(seconds=engine.config.candidate_ttl_seconds)
        cfg = engine.config
        candidate = {'schema_version': '1.0', 'candidate_id': digest({'bar': sig['signal_bar_end'], 'dir': sig['direction']})[:20],
                     'created_at': created.isoformat(), 'expires_at': expires.isoformat(), 'data_kind': 'recorded_market',
                     'source': SOURCE, 'direction': sig['direction'], 'model': dict(engine.model), 'signal': metrics,
                     'legs': [{'symbol': cfg.stock.symbol, 'name': cfg.stock.name, 'side': 'SELL' if sig['direction'] == 'SHORT_SPREAD' else 'BUY',
                               'quantity': sig['qa'], 'multiplier': cfg.stock.multiplier},
                              {'symbol': cfg.index.symbol, 'name': cfg.index.name, 'side': 'BUY' if sig['direction'] == 'SHORT_SPREAD' else 'SELL',
                               'quantity': sig['qb'], 'multiplier': cfg.index.multiplier}],
                     'risk_plan': {'max_holding_seconds': cfg.max_holding_seconds,
                                   'flatten_at': datetime.combine(now.astimezone(KST).date(), hhmm(cfg.flatten_time), KST).isoformat()},
                     'trade_estimate': {'z_score': sig['signal_z'], 'round_trip_cost': sig['estimated_cost_usd'],
                                        'gross_profit_if_target_reached': sig['expected_gross_usd'],
                                        'net_profit_if_target_reached': sig['expected_gross_usd']-sig['estimated_cost_usd'],
                                        'cost_filter_passed': sig['cost_filter_passed']}}
        provider.clock = lambda: now+timedelta(seconds=1)
        request = build_decision_request(candidate, engine.history, now+timedelta(seconds=1))
        try:
            response = provider.review(request)
            decision = validate_decision_response(response, request, now+timedelta(seconds=2), provider.model_version)
            return {'decision': decision['decision'], 'reason': decision['reason'][:600], 'decision_id': decision['decision_id']}
        except Exception as exc:   # provider failures never create or block trades silently: recorded as FAILED
            return {'decision': 'FAILED', 'reason': type(exc).__name__}
    return review


def run(args):
    discovery = json.loads(Path(args.discovery).read_text(encoding='utf-8'))
    clock = json.loads(Path(args.clock).read_text(encoding='utf-8'))
    roots = tuple(args.pair.split('/'))
    contracts = {r: discovery['contracts'][r]['master'] for r in roots}
    pairs, quality = load_history(args.history, contracts, clock)
    config = config_for(discovery, {r: FEE_PER_SIDE for r in roots}, roots, entry_start=args.entry_start,
                        entry_cutoff=args.entry_cutoff, flatten_time=args.flatten_time,
                        max_holding_seconds=args.max_holding, candidate_ttl_seconds=args.candidate_ttl)
    tv = tuple(TICK_VALUE[r] for r in roots)
    out = Path(args.out); out.mkdir(parents=True, exist_ok=False)
    provider = None
    variants = [Variant('MR_quant_only', strategy='MR'), Variant('MR_no_cost_filter', strategy='MR', cost_filter=False),
                Variant('MOM_relative', strategy='MOM')]
    if args.llm_env or args.llm_fixture:
        from .quantharness import QuantHarnessDecisionProvider, FixtureTransport
        if args.llm_env:
            provider = QuantHarnessDecisionProvider(config, audit_dir=out/'llm_audit', env_file=args.llm_env)
        else:
            provider = QuantHarnessDecisionProvider(config, audit_dir=out/'llm_audit', transport=FixtureTransport(args.llm_fixture))
        variants.insert(1, Variant('MR_quant_llm_veto', strategy='MR', reviewer=llm_reviewer(provider)))
    by_day = {}
    warm = hhmm(args.warmup_start)
    for pair in pairs:
        end = stamp(pair[0]['bar_end']).astimezone(KST)
        if not (warm <= end.time() <= hhmm(args.flatten_time) or end.time() <= time(18, 0)):
            continue
        if end.time() < warm or end.time() > time(18, 0):
            continue
        by_day.setdefault(end.date().isoformat(), []).append(pair)
    days = sorted(by_day)[-args.days:]
    if len(days) < args.min_days:
        raise SystemExit(f'INSUFFICIENT_DAYS:{len(days)}')
    day_stats = {}
    for day in days:
        day_stats[day] = simulate_day(day, by_day[day], config, variants, tv)
    half = len(days)//2
    result = {'created_at': datetime.now(timezone.utc).isoformat(), 'pair': list(roots),
              'symbols': [config.stock.symbol, config.index.symbol], 'days': days, 'day_count': len(days),
              'window_kst': {'warmup_start': args.warmup_start, 'entry_start': config.entry_start, 'entry_cutoff': config.entry_cutoff,
                             'flatten_time': config.flatten_time, 'max_holding_seconds': config.max_holding_seconds},
              'parameters': {'entry_z': config.entry_z, 'exit_z': config.exit_z, 'stop_z': config.stop_z, 'rearm_z': config.rearm_z,
                             'beta_window': config.beta_window, 'baseline_window': config.baseline_window, 'cost_buffer': config.cost_buffer,
                             'momentum': {'lookback': MOM_LOOKBACK, 'entry_sigma': MOM_ENTRY_SIGMA, 'confirm_z': MOM_CONFIRM_Z,
                                          'stop_sigma': MOM_STOP_SIGMA, 'rearm_sigma': MOM_REARM_SIGMA}},
              'fill_model': {'signal_bar': 't close', 'fill_bar': 't+1 close', 'slippage_ticks': SLIPPAGE_TICKS,
                             'half_spread_ticks': HALF_SPREAD_TICKS, 'fee_per_side_usd': FEE_PER_SIDE,
                             'uses_high_low': False, 'intrabar_touch_assumed': False},
              'walk_forward': {'per_day_fresh_engine': True, 'parameters_fixed_a_priori': True, 'lookahead_assert': 'baseline and beta end before signal bar',
                               'split': {'first_half_days': days[:half], 'second_half_days': days[half:]}},
              'history_quality': {k: v for k, v in quality.items() if k != 'gaps'}, 'history_gaps': len(quality.get('gaps', [])),
              'config_hash': digest(config.to_dict()), 'day_stats': day_stats, 'variants': {}}
    for v in variants:
        first = [t for t in v.trades if t['day'] in days[:half]]; second = [t for t in v.trades if t['day'] in days[half:]]
        item = {'strategy': v.strategy, 'cost_filter': v.cost_filter, 'gates': dict(v.gates), 'all': summarize(v.trades),
                'first_half': summarize(first), 'second_half': summarize(second), 'censored_episodes': v.censored}
        if v.reviewer is not None:
            vetoed = [t for t in v.skipped if (t.get('llm') or {}).get('decision') == 'REJECT']
            deferred = [t for t in v.skipped if (t.get('llm') or {}).get('decision') == 'WAIT']
            failed = [t for t in v.skipped if (t.get('llm') or {}).get('decision') == 'FAILED']
            item['llm'] = {'decisions': dict(v.llm), 'provider_calls': provider.llm_calls if provider else 0,
                           'usage': provider.usage_summary() if provider else None,
                           'vetoed': {'count': len(vetoed), 'avoided_loss_usd': round(-sum(t['net_usd'] for t in vetoed if t['net_usd'] < 0), 2),
                                      'forgone_profit_usd': round(sum(t['net_usd'] for t in vetoed if t['net_usd'] > 0), 2),
                                      'net_effect_usd': round(-sum(t['net_usd'] for t in vetoed), 2)},
                           'deferred': {'count': len(deferred), 'avoided_loss_usd': round(-sum(t['net_usd'] for t in deferred if t['net_usd'] < 0), 2),
                                        'forgone_profit_usd': round(sum(t['net_usd'] for t in deferred if t['net_usd'] > 0), 2)},
                           'failed_reviews_skipped': len(failed),
                           'note': 'would-be outcomes of skipped candidates are simulated with the same fill model; not realised trades'}
        result['variants'][v.name] = item
        with (out/(v.name+'_trades.jsonl')).open('w', encoding='utf-8') as f:
            for t in v.trades+v.skipped:
                f.write(json.dumps({**t, 'taken': t in v.trades}, ensure_ascii=False, default=str)+'\n')
    if provider:
        provider.close()
    (out/'result.json').write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str), encoding='utf-8')
    return result


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--history', required=True); p.add_argument('--discovery', required=True); p.add_argument('--clock', required=True)
    p.add_argument('--out', required=True); p.add_argument('--pair', default='M2K/MYM')
    p.add_argument('--days', type=int, default=20); p.add_argument('--min-days', type=int, default=10)
    p.add_argument('--warmup-start', default='13:30'); p.add_argument('--entry-start', default='15:00')
    p.add_argument('--entry-cutoff', default='17:25'); p.add_argument('--flatten-time', default='17:55')
    p.add_argument('--max-holding', type=int, default=1800); p.add_argument('--candidate-ttl', type=int, default=90)
    p.add_argument('--llm-env', help='actual Claude review of every MR candidate (one call each)')
    p.add_argument('--llm-fixture', choices=['ALLOW', 'DEFER', 'VETO'], help='offline fixture reviewer instead of Claude')
    a = p.parse_args()
    r = run(a)
    print(json.dumps({'days': r['day_count'], 'variants': {k: v['all'] | {'gates': v['gates'], 'llm': v.get('llm', {}).get('decisions')} for k, v in r['variants'].items()}},
                     indent=2, ensure_ascii=False, default=str))
