"""Deterministic offline paired experiment. Test is sealed; synthetic tests are separate."""
from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta
import hashlib
import json
import math
import statistics

from week05.backtest.costs import Costs
from week05.data.quality import canonical, window
from week05.features import Reaction
from week05.models import Bar, Candidate, Event, Instrument, Quote
from week05.strategies import Parameters, candidates
from .contracts import CANONICAL, WINDOWS, instant
from .audit import OUT, read_csv, read_json, write_json

STRATEGIES = ('no_trade', 'price_trend', 'price_reversal', 'week05_continuation', 'week05_reversal', 'week05_combined')
PARAMETERS = Parameters()  # Frozen shared Week05 defaults; no fitted trials.
COSTS = {label: Costs(multiplier, 2*multiplier, multiplier)
         for label, multiplier in (('zero', 0), ('base', 1), ('2x', 2), ('4x', 4))}


def freeze_experiment(master):
    plan = {'contract_id': CANONICAL, 'strategies': STRATEGIES, 'parameters': asdict(PARAMETERS),
            'simple_price_rule': {'signal': 'sign of initial three-minute close/pre-event close; reversal negates sign',
                                  'stop_ticks': 10, 'target_ticks': 20, 'holding_minutes': 15},
            'costs': {k: asdict(v) for k,v in COSTS.items()}, 'fee_status': 'ASSUMPTION_NOT_NH_ACCOUNT_FEE',
            'split': {r['event_id']: r['partition'] for r in master}, 'test_state': 'SEALED_NO_PERFORMANCE_READ',
            'parameter_trials': 0, 'oos_minimum': {'train_events': 12, 'validation_events': 12},
            'test_release_policy': 'Requires a separate recorded validation decision; this runner never evaluates sealed_test',
            'same_day_grouping': 'Europe/London calendar date', 'mode': 'post_announcement_price_only'}
    # Normalize tuples before equality checks on repeat runs.
    plan = json.loads(json.dumps(plan))
    path = OUT/'experiment_lock.json'
    if path.exists() and read_json(path) != plan:
        raise ValueError('FROZEN_EXPERIMENT_CHANGED')
    write_json('experiment_lock.json', plan)
    return plan


def validate_case(event, bars, instrument, evidence):
    if not all(evidence.get(k) is True for k in ('contract_verified', 'pre_event_liquidity_verified', 'expiry_verified')):
        raise ValueError('BLOCKED_CONTRACT')
    if evidence.get('symbol') != instrument.symbol or not evidence.get('source_sha256'):
        raise ValueError('CONTRACT_EVIDENCE_MISMATCH')
    if evidence.get('selected_at') is None or instant(evidence['selected_at']) >= event.event_time:
        raise ValueError('CONTRACT_SELECTION_NOT_PRE_EVENT')
    canonical_rows, _ = canonical(bars)
    rows = window(canonical_rows, instrument.symbol, event.event_time-timedelta(minutes=30),
                  event.event_time+timedelta(minutes=65), max((b.available_at for b in canonical_rows), default=event.event_time))
    if any(b.volume is None or b.volume <= 0 for b in rows):
        raise ValueError('UNPROVEN_ZERO_VOLUME_OR_MISSING_VOLUME')
    initial = [b for b in rows if b.start < event.event_time+timedelta(minutes=3)]
    first_decision = event.event_time+timedelta(minutes=3, milliseconds=1)
    if event.schedule_available_at is None or event.schedule_available_at > first_decision:
        raise ValueError('BLOCKED_PIT_SCHEDULE')
    if any(b.available_at > first_decision for b in initial):
        raise ValueError('BLOCKED_PIT_INITIAL_FEATURES')
    return rows


def feature_at_end(event, rows, minute):
    """Same shared Week05 feature formulas; delay decision until required bars arrive.

    A later downloaded bar is never relabelled as an earlier market receipt.
    The feature's end remains explicit even when receipt crosses a minute boundary.
    """
    t = event.event_time
    pre = [b for b in rows if t-timedelta(minutes=30) <= b.start < t]
    post = [b for b in rows if t <= b.start < t+timedelta(minutes=minute)]
    if len(pre) != 30 or len(post) != minute or minute < 3:
        raise ValueError('FEATURE_WINDOW_GAP')
    if event.schedule_available_at is None:
        raise ValueError('BLOCKED_PIT_SCHEDULE')
    decision = max(t+timedelta(minutes=minute), event.schedule_available_at,
                   *(b.available_at for b in pre+post))+timedelta(milliseconds=1)
    if decision > t+timedelta(minutes=30, milliseconds=1):
        raise ValueError('FEATURE_RECEIPT_AFTER_DECISION_HORIZON')
    returns = [math.log(b.close/a.close) for a,b in zip(pre,pre[1:])]
    sigma = statistics.stdev(returns)
    if sigma <= 0:
        return None
    base, p3 = pre[-1].close, post[2].close
    impulse = math.log(p3/base)
    hi, lo = max(b.high for b in post[:3]), min(b.low for b in post[:3])
    sign = 1 if impulse > 0 else -1
    extreme = hi if sign > 0 else lo
    retrace = sign*(extreme-post[-1].close)/abs(extreme-base) if extreme != base else 0
    prevol, postvol = statistics.mean(b.volume for b in pre), statistics.mean(b.volume for b in post[:3])
    postret = [math.log(post[0].close/base)]+[math.log(b.close/a.close) for a,b in zip(post[:2],post[1:3])]
    return Reaction(base, max(b.high for b in pre), min(b.low for b in pre), sigma,
                    math.sqrt(sum(x*x for x in returns[-5:])), prevol, math.log(base/pre[0].close),
                    impulse, impulse/(sigma*math.sqrt(3)), hi, lo, retrace, statistics.stdev(postret)/sigma,
                    postvol/prevol, post[-1].close, post[-2].close,
                    math.log(post[-1].close/post[-6].close) if minute >= 6 else None,
                    math.log(post[-1].close/post[-16].close) if minute >= 16 else None, decision)


def choose_signal(strategy, event, rows, instrument):
    if strategy == 'no_trade':
        return None
    if strategy in ('price_trend', 'price_reversal'):
        base = next(b.close for b in rows if b.start == event.event_time-timedelta(minutes=1))
        initial = next(b for b in rows if b.start == event.event_time+timedelta(minutes=2))
        if initial.close == base:
            return None
        long = initial.close > base
        if strategy == 'price_reversal':
            long = not long
        decision = max(event.event_time+timedelta(minutes=3), initial.available_at)+timedelta(milliseconds=1)
        return Candidate('momentum', 'LONG' if long else 'SHORT', decision, 10, 20, 15, base)
    for minute in range(3, 31):
        f = feature_at_end(event, rows, minute)
        if f is None:
            continue
        cs, _ = candidates(f, event, instrument, PARAMETERS, 'B2')
        if strategy != 'week05_combined':
            cs = [c for c in cs if c.strategy == strategy.removeprefix('week05_')]
        if cs:
            return cs[0]
    return None


def simulate(signal, rows, instrument, cost, *, entry_quote=None):
    """Conservative next-minute open; stop-first ambiguity; no same-close fill."""
    rows, _ = canonical(b for b in rows if b.symbol == instrument.symbol)
    after = [b for b in rows if b.start > signal.signal_time]
    if not after or after[0].start-signal.signal_time > timedelta(minutes=1):
        raise ValueError('NO_NEXT_EXECUTABLE_BAR')
    first = after[0]
    if entry_quote is not None and (entry_quote.symbol != instrument.symbol or not entry_quote.valid(first.start)):
        raise ValueError('STALE_OR_INVALID_QUOTE')
    sign = 1 if signal.side == 'LONG' else -1
    entry = cost.fill(first.open, signal.side, instrument, entry_quote)
    stop = entry-sign*signal.stop_ticks*instrument.tick
    take = entry+sign*signal.target_ticks*instrument.tick
    deadline = first.start+timedelta(minutes=signal.holding_minutes)
    path = [b for b in rows if first.start <= b.start < deadline]
    if len(path) != signal.holding_minutes or any(b.start != first.start+timedelta(minutes=i) for i,b in enumerate(path)):
        raise ValueError('OUTCOME_WINDOW_GAP')
    raw_exit, exit_time, reason = None, None, None
    for bar in path:
        stop_hit = bar.low <= stop if sign > 0 else bar.high >= stop
        take_hit = bar.high >= take if sign > 0 else bar.low <= take
        if stop_hit:
            raw_exit = min(stop, bar.open) if sign > 0 else max(stop, bar.open)
            reason = 'STOP_FIRST_AMBIGUOUS' if take_hit else 'STOP'
            exit_time = bar.end
            break
        if take_hit:
            raw_exit, reason, exit_time = take, 'TARGET', bar.end
            break
        if signal.strategy == 'continuation' and sign*(bar.close-signal.structure_price) <= 0:
            known = max(bar.end, bar.available_at)
            later = [b for b in rows if known < b.start <= deadline]
            if not later:
                raise ValueError('STRUCTURE_EXIT_UNAVAILABLE_AFTER_RECEIPT')
            raw_exit, exit_time, reason = later[0].open, later[0].start, 'STRUCTURE_BREAK_NEXT_OPEN_AFTER_RECEIPT'
            break
    if raw_exit is None:
        endpoint = next((b for b in rows if b.start == deadline), None)
        if endpoint is None:
            raise ValueError('TIME_EXIT_DATA_GAP')
        raw_exit, exit_time, reason = endpoint.open, deadline, 'PRECOMMITTED_TIME_EXIT'
    exit_price = cost.fill(raw_exit, 'SHORT' if sign > 0 else 'LONG', instrument)
    gross = sign*(raw_exit-first.open)*instrument.multiplier
    net_before_fee = sign*(exit_price-entry)*instrument.multiplier
    return {'signal_time': signal.signal_time.isoformat(), 'entry_time': first.start.isoformat(),
            'exit_time': exit_time.isoformat(), 'side': signal.side, 'entry_price': entry, 'exit_price': exit_price,
            'gross_usd': gross, 'net_usd': net_before_fee-2*cost.commission_per_side,
            'commission_usd': 2*cost.commission_per_side, 'spread_slippage_usd': gross-net_before_fee,
            'exit_reason': reason, 'execution_model': 'CONSERVATIVE_NEXT_OPEN_ASSUMPTION_NOT_ACTUAL_FILL',
            'entry_time_basis': 'NEXT_BAR_START_LOWER_BOUND; actual first trade timestamp unknown without ticks',
            'intrabar_exit_time': 'UNKNOWN_BAR_END_BOUND' if reason in ('STOP', 'TARGET', 'STOP_FIRST_AMBIGUOUS') else 'EXACT_BAR_OPEN',
            'bid_ask_bounce_control': 'UNMEASURED; assumed spread/slippage stress does not prove executability'}


def paired_experiment(cases):
    results = {strategy: {cost: [] for cost in COSTS} for strategy in STRATEGIES}
    accepted, excluded, sealed = [], [], []
    for case in cases:
        event, instrument = case['event'], case['instrument']
        if case['partition'] == 'sealed_test':
            sealed.append(event.event_id)
            continue
        try:
            rows = validate_case(event, case['bars'], instrument, case['contract_evidence'])
            signals = {strategy: choose_signal(strategy, event, rows, instrument) for strategy in STRATEGIES}
            pending = []
            for strategy, signal in signals.items():
                for label, cost in COSTS.items():
                    trade = simulate(signal, rows, instrument, cost) if signal else None
                    pending.append((strategy, label, {'event_id': event.event_id, 'event_group': event.group,
                        'event_type': event.kind, 'symbol': instrument.symbol, 'partition': case['partition'],
                        'synthetic': any(b.synthetic for b in rows), 'trade': trade, 'net_usd': trade['net_usd'] if trade else 0.0}))
            # Atomic paired admission: never compare different cohorts after a strategy/cost failure.
            for strategy, label, value in pending:
                results[strategy][label].append(value)
            accepted.append({'event_id': event.event_id, 'symbol': instrument.symbol,
                             'partition': case['partition'], 'synthetic': any(b.synthetic for b in rows)})
        except ValueError as error:
            excluded.append({'event_id': event.event_id, 'symbol': instrument.symbol, 'reason': str(error)})
    cohort_sizes = {len(rows) for strategy in results.values() for rows in strategy.values()}
    if len(cohort_sizes) != 1:
        raise AssertionError('PAIRED_COHORT_DIVERGENCE')
    return {'results': results, 'accepted': accepted, 'excluded': excluded, 'sealed_test_event_ids': sealed,
            'test_evaluated': False, 'real_event_count': len({r['event_id'] for r in accepted if not r['synthetic']})}


def main():
    state = read_json(OUT/'audit_run_state.json')
    if state['status'] != 'COMPLETE':
        raise ValueError('AUDIT_NOT_COMPLETE')
    for name, digest in state['output_hashes'].items():
        if hashlib.sha256((OUT/name).read_bytes()).hexdigest() != digest:
            raise ValueError('AUDIT_OUTPUT_HASH_CHANGED')
    master = read_csv(OUT/'event_master.csv')
    plan = freeze_experiment(master)
    coverage = read_csv(OUT/'event_window_coverage.csv')
    audit = read_json(OUT/'data_source_audit.json')
    # No boolean claims can silently become admission: actual records are constructed only from verified rows.
    eligible = [r for r in coverage if r['window_contract_id'] == CANONICAL and r['eligible_price'] == 'True']
    if eligible:
        raise ValueError('NEW_ELIGIBLE_DATA_REQUIRES_HASHED_CONTRACT_RECEIPT_IMPORT_AND_REVIEW')
    result = paired_experiment([])
    write_json('backtest_report.json', {'status': 'NOT_RUN_INSUFFICIENT_DATA', 'verdict': 'NO_GO',
        'research_mode': 'post_announcement_price_only', 'macro_surprise_reported': False,
        'target_event_count': 48, 'eligible_price_events': 0, 'eligible_surprise_events': 0,
        'backtest_real_event_count': result['real_event_count'], 'actual_trades': 0,
        'strategy_performance': {s: {c: {'events': 0, 'trades': 0, 'gross_usd': None, 'net_usd': None,
                                             'win_rate': None, 'mdd_usd': None} for c in COSTS} for s in STRATEGIES},
        'theoretical_no_trade_pnl_usd': 0, 'zero_baseline_interpretation': 'Definition only; no measured zero-event return',
        'cost_scenarios': {name: {**asdict(c), '6B_round_trip_usd': c.round_trip(Instrument('6BZ24','6B',.0001,6.25,62500)),
                                 'M6B_round_trip_usd': c.round_trip(Instrument())} for name,c in COSTS.items()},
        'cost_status': 'UNVERIFIED_NH_FEE_ASSUMPTIONS', 'experiment_lock_sha256': hashlib.sha256((OUT/'experiment_lock.json').read_bytes()).hexdigest(),
        'split_counts': {s: sum(v == s for v in plan['split'].values()) for s in ('train','validation','sealed_test')},
        'test_status': 'SEALED_NOT_RUN', 'oos_status': 'NOT_ESTABLISHED; validation partition has only 10 target events vs 12 predeclared minimum',
        'summary': audit['summary'], 'execution_status': 'SIMULATOR_TESTED_SEPARATELY_NO_HISTORICAL_FILLS',
        'orders_sent': 0, 'real_model_calls': 0})
    print('NOT_RUN_INSUFFICIENT_DATA: real events=0; test sealed; orders=0; model calls=0')


if __name__ == '__main__':
    main()
