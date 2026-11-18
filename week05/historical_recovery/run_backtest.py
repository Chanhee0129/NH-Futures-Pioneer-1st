"""Execute the existing Week05 strategy only after the evidence gates pass.

No historical receipts are backdated. Empty eligibility is NULL performance,
not a zero-return trading strategy. No parameter search and no broker imports.
"""
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, timezone
import json

from week05.backtest.engine import replay
from week05.backtest.costs import Costs
from week05.models import Bar, Event, Instrument
from week05.strategies import Parameters
from week05.historical_recovery.integrate import ROOT, read_csv, write_csv

BASELINES = {'B0': 'NO_TRADE', 'B1': 'INITIAL_MOMENTUM', 'B2': 'CONTINUATION_REVERSAL'}


def evaluate_one(status, event, bars, cost, baseline):
    """Deliberately reject C/D before invoking a strategy or computing P&L."""
    if status['grade'] not in ('A', 'B'):
        return {'status': 'EXCLUDED_GRADE_' + status['grade'], 'reason': status['missing_reasons'], 'result': None}
    if status['grade'] == 'A':
        # The inherited simulator does not consume a full historical quote tape at
        # both entry and exit. Do not disguise that simulator as execution proof.
        return {'status': 'BLOCKED_FORMAL_QUOTE_EXECUTION_REPLAY',
                'reason': 'A grade requires a separately validated historical bid/ask execution replay', 'result': None}
    if event is None:
        return {'status': 'BLOCKED_EVENT_AVAILABILITY', 'reason': 'NO_TIMESTAMPED_EVENT_RECEIPT', 'result': None}
    product = status['selected_product']
    instrument = Instrument(status['selected_contract'], product, .0001,
                            .625 if product == 'M6B' else 6.25, 6250 if product == 'M6B' else 62500)
    # B0 must be gated by the same actual-window/availability checks as B1/B2.
    audit = replay([event], bars, instrument, cost, Parameters(), 'B1', research=True)
    if not audit['eligible_groups']:
        return {'status': 'BLOCKED_REPLAY_AVAILABILITY', 'reason': ';'.join(e['reason'] for e in audit['excluded']), 'result': None}
    result = audit if baseline == 'B1' else replay([event], bars, instrument, cost, Parameters(), baseline, research=True)
    if not result['eligible_groups']:
        return {'status': 'BLOCKED_REPLAY_AVAILABILITY', 'reason': ';'.join(e['reason'] for e in result['excluded']), 'result': None}
    return {'status': 'B_PRICE_REACTION_EXPLORATORY_ONLY', 'reason': 'ASSUMED_COSTS_NOT_EXECUTION_PROOF', 'result': result}


def main():
    statuses = read_csv('recovery_status.csv')
    frozen = sorted(read_csv('events_48.csv'), key=lambda e: e['release_time_utc'])
    # Fixed date split of the original universe, not the surviving profitable rows.
    dates = sorted({e['release_date'] for e in frozen})
    a, b = int(len(dates)*.6), int(len(dates)*.8)
    split = {d: 'train' if i < a else 'validation' if i < b else 'test' for i, d in enumerate(dates)}
    event_dates = {e['event_id']: e['release_date'] for e in frozen}
    bars = []
    events = {}
    qualified = [s for s in statuses if s['grade'] in ('A', 'B')]
    source = ROOT/'_private/event_bars.json'
    if qualified and source.exists():
        raw = json.loads(source.read_text(encoding='utf-8'))
        bars = [Bar(**r) for r in raw.get('bars', [])]
        events = {e['event_id']: Event(**e) for e in raw.get('events', [])}
    rows = []
    trades = []
    # Fees/spread are explicit assumptions. No account fee or observed spread is
    # inferred. Three slippage cases, fixed strategy parameters, zero tuning trials.
    for s in statuses:
        for slip in (1, 2, 3):
            cost = Costs(commission_per_side=1.0, spread_ticks=2, slippage_ticks_per_side=slip)
            for baseline in BASELINES:
                evaluation = evaluate_one(s, events.get(s['event_id']), bars, cost, baseline)
                result = evaluation['result']
                m = result['metrics'] if result else {}
                rows.append(dict(event_id=s['event_id'], event_type=s['event_type'], grade=s['grade'],
                    split=split[event_dates[s['event_id']]], product=s['selected_product'], contract=s['selected_contract'],
                    baseline=baseline, strategy=BASELINES[baseline], slippage_ticks_per_side=slip,
                    commission_usd_per_side=1.0, spread_ticks_assumption=2,
                    cost_basis='UNVERIFIED_RESEARCH_ASSUMPTIONS', status=evaluation['status'],
                    trade_count=m.get('trades'), win_rate=m.get('win_rate'), mean_net_usd=m.get('mean_usd'),
                    gross_usd=m.get('gross_usd'), net_usd=m.get('net_usd'), mdd_usd=m.get('mdd_usd'),
                    reason=evaluation['reason']))
                if result:
                    trades.extend(dict(t, baseline=baseline, slippage_ticks_per_side=slip) for t in result['trades'])
    write_csv('backtest_results.csv', rows, list(rows[0]))
    (ROOT/'backtest_trades.json').write_text(json.dumps(trades, indent=2), encoding='utf-8')
    comparisons = []
    for kind in ('CPI', 'RETAIL_SALES'):
        for partition in ('train', 'validation', 'test'):
            for slip in (1, 2, 3):
                subset = [r for r in rows if r['event_type'] == kind and r['split'] == partition and r['slippage_ticks_per_side'] == slip]
                sets = [{r['event_id'] for r in subset if r['baseline'] == base and r['net_usd'] is not None} for base in BASELINES]
                common = set.intersection(*sets)
                nets = {base: sum(r['net_usd'] for r in subset if r['baseline'] == base and r['event_id'] in common) if common else None for base in BASELINES}
                comparisons.append(dict(event_type=kind, split=partition, slippage_ticks_per_side=slip,
                    paired_independent_events=len(common), status='EXPLORATORY_PAIRED_ONLY' if common else 'NOT_COMPUTABLE_NO_MATCHED_ELIGIBLE_EVENTS',
                    no_trade_net_usd=nets['B0'], momentum_net_usd=nets['B1'], continuation_reversal_net_usd=nets['B2'],
                    incremental_vs_momentum_usd=nets['B2']-nets['B1'] if common else None))
    write_csv('baseline_comparison.csv', comparisons, list(comparisons[0]))
    summary = dict(executed_at=datetime.now(timezone.utc).isoformat(), frozen_events=48,
        formal_events=sum(s['grade'] == 'A' for s in statuses), exploratory_events=sum(s['grade'] == 'B' for s in statuses),
        performance_rows=len(rows), actual_simulated_trades=len(trades),
        status='BLOCKED_NO_A_OR_B_EVENTS' if not qualified else 'SEE_EVENT_RESULTS',
        parameters=asdict(Parameters()), parameter_search_trials=0,
        reused_modules=['week05.features', 'week05.strategies', 'week05.backtest.engine', 'week05.backtest.costs'],
        original_strategy_files_changed=False, receipts_backdated=False,
        formal_quote_replay='NOT_IMPLEMENTED_IN_INHERITED_BAR_SIMULATOR; no A performance may be reported through it',
        per_event_performance_missing_is_null=True,
        chronological_split={k: [d for d in dates if split[d] == k] for k in ('train', 'validation', 'test')},
        uncertainty='No A/B sample means profitability, win rate, net P&L and MDD are not estimable, not zero.',
        fees='USD1 per side and 2-tick spread are hypothetical only; no actual account fee or historical spread has been verified.')
    (ROOT/'backtest_summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    print(json.dumps({k: summary[k] for k in ('status', 'formal_events', 'exploratory_events', 'actual_simulated_trades')}))


if __name__ == '__main__':
    main()
