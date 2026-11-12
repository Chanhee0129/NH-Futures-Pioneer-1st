"""B3 replay: would the advisory LLM review have helped on out-of-sample trades?

Each sampled out-of-sample trade is shown to the same reviewer the live loop uses,
with only the feature row of its signal bar (nothing after the bar close). A trade
is "filtered" when the Decision Reviewer says OPPOSE. The result compares the net
P&L of the sample with and without the filtered trades. This is evidence about the
filter, not a tradable result: the sample is small and the calls are real.
"""
from datetime import datetime
import json

from ..common import append_jsonl
from ..market.features import public
from ..review import llm as review


def replay(trades, data, config, args, out):
    limit = getattr(args, 'llm_max_calls', 12)
    if not trades:
        return {'status': 'NO_OOS_TRADES'}
    step = max(1, len(trades) // limit)
    sample = trades[::step][:limit]
    try:
        transport = review.build_transport(out / 'llm_audit', args.llm_env)
    except Exception as exc:
        return {'status': 'LLM_UNAVAILABLE', 'error': type(exc).__name__ + ':' + str(exc)[:80]}
    reviewer = review.Reviewer(config, transport, start=False)
    index = {root: {f['t'].isoformat(): f for f in d['rows']} for root, d in data.items()}
    rows = []
    run_at = datetime.now().astimezone().isoformat(timespec='seconds')
    for n, t in enumerate(sample):
        f = index[t['root']].get(t['signal_bar_end'])
        if f is None:
            continue
        payload = {'review_id': 'replay-%03d' % n, 'as_of': t['signal_bar_end'], 'kind': 'SIGNAL_REVIEW_REPLAY',
                   'engine_decision': {k: t[k] for k in ('root', 'hypothesis', 'variant', 'direction', 'risk_ticks')},
                   'evidence': review.evidence_rows(t['root'], public(f)),
                   'event': {'status': 'EVENT_UNVERIFIED'},
                   'costs_usd': {'fee_per_side': config['costs']['fee_per_side_usd'], 'spread_ticks': config['costs']['spread_ticks'][t['root']],
                                 'slippage_ticks': config['costs']['slippage_ticks']},
                   'position_and_risk': {'state': 'READY', 'max_contracts': config['risk']['max_contracts'],
                                         'loss_limit_usd': config['risk']['strategy_loss_limit_usd']},
                   'edge_status': 'UNKNOWN_AT_REPLAY_TIME', 'strategy_mode': 'REPLAY'}
        row = reviewer.run_one('replay:%d' % n, payload, reviewer.monotonic())
        advice = (row.get('review') or {}).get('decision_reviewer', {}).get('advice') if row['status'] == 'OK' else None
        rows.append({'trade': {k: t[k] for k in ('root', 'hypothesis', 'direction', 'entry_time', 'net_usd', 'reason')},
                     'status': row['status'], 'advice': advice, 'latency_seconds': row['latency_seconds'],
                     'problems': row.get('problems'), 'confidence': (row.get('review') or {}).get('decision_reviewer', {}).get('confidence')})
        append_jsonl(out / 'llm_replay.jsonl', {'run_at': run_at, **rows[-1], 'review': row.get('review')})
    ok = [r for r in rows if r['advice']]
    opposed = [r for r in ok if r['advice'] == 'OPPOSE']
    kept = [r for r in ok if r['advice'] != 'OPPOSE']
    net = lambda xs: round(sum(r['trade']['net_usd'] for r in xs), 2)
    by_advice = {}
    for r in ok:
        a = by_advice.setdefault(r['advice'], {'n': 0, 'net_usd': 0.0})
        a['n'] += 1
        a['net_usd'] = round(a['net_usd'] + r['trade']['net_usd'], 2)
    latencies = sorted(r['latency_seconds'] for r in rows)
    return {'status': 'REPLAYED_SMALL_SAMPLE', 'model': reviewer.model_version, 'sampled_trades': len(sample), 'valid_reviews': len(ok),
            'failed_or_invalid': len(rows) - len(ok), 'B1_net_usd_on_sample': net(ok), 'B3_net_usd_without_opposed': net(kept),
            'opposed': len(opposed), 'avoided_loss_usd': round(-sum(min(r['trade']['net_usd'], 0) for r in opposed), 2),
            'forgone_profit_usd': round(sum(max(r['trade']['net_usd'], 0) for r in opposed), 2), 'by_advice': by_advice,
            'median_latency_seconds': latencies[len(latencies) // 2] if latencies else None, 'usage': reviewer.usage(),
            'interpretation': 'small real-call sample; the reviewer stays ADVISORY/SHADOW unless a larger replay shows a significant benefit'}
