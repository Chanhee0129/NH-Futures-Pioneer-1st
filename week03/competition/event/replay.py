"""Stage 1: replay the REAL Gamma recording against recorded NH minute bars. Sends no orders.

    python -m week03.competition.event.replay --history DIR --discovery FILE [--gamma-dir DIR]
                                              [--llm-env FILE | --views FILE] [--out DIR]

For every completed futures bar inside the Gamma recording the H3 engine is evaluated exactly as the
live executor does (bar read at :05, recorder observation at :02, nothing after `now` visible), and every
decision with its WAIT reason is written. Claude's transmission views are produced once (real calls,
saved to views.json) or loaded from a previous views.json.

Caveats written into the report: the views are produced after the fact (they describe the economic
channel, not the price path, but they were not available at the replayed time); the recording is
short; outcomes of candidates are illustrative (signed futures move after 10/20/30 minutes minus the
round-trip cost) and are not evidence of edge.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import argparse
import json

from ..common import KST, RESULTS, UTC, load_config, stamp
from ..research import backtest
from ..strategy.hypotheses import LONG, WAIT
from .gamma import GammaReader
from .h3 import H3Engine, load_h3_config
from .transmission import TransmissionAnalyst


class StoredViews:
    """Read-only analyst built from a views.json (same view() contract)."""

    def __init__(self, views, *, expires):
        import threading
        self.views, self.expires = views, expires
        self.stop = threading.Event()                 # the executor stops its analyst on exit
        self.calls, self.max_calls = 0, 0

    def usage(self):
        return {'calls': 0, 'source': 'stored views (no model calls)'}

    def view(self, market_id, asset, now, question=None):
        v = self.views.get(market_id, {}).get(asset)
        if v is None:
            return None, 'LLM_VIEW_MISSING'
        if v.get('issues'):
            return None, 'LLM_' + v['issues'][0]
        return v, None

    def request(self, *a, **k):
        return 'CACHED'


def produce_views(reader, llm_env, out, roots):
    from ..review import llm as review
    transport = review.build_transport(out / 'llm_audit', llm_env)
    analyst = TransmissionAnalyst(transport, start=False)
    rows, views = [], {}
    now = datetime.now(UTC)
    for market_id, info in sorted(reader.markets.items()):
        assets = [r for r in (info.get('roots') or []) if r in roots]
        if not assets:
            continue
        row = analyst.run_one(market_id, info, reader.latest(market_id, now), assets)
        rows.append(row)
        if row['status'] == 'OK':
            views[market_id] = {v['asset']: v for v in row['analysis']['views']}
    (out / 'views.json').write_text(json.dumps({'generated': stamp(now), 'model_version': analyst.model_version, 'views': views,
                                                'calls': rows}, indent=1, default=str, ensure_ascii=False), encoding='utf-8')
    return views, analyst.usage(), rows


def outcome(rows_by_end, f, direction, minutes, cost, multiplier):
    later = rows_by_end.get(f['t'] + timedelta(minutes=minutes))
    if later is None:
        return None
    sign = 1 if direction == LONG else -1
    return round(sign * (later['close'] - f['close']) * multiplier - cost, 2)


def replay(args):
    config = load_config(getattr(args, 'config', None))
    h3_config = load_h3_config(getattr(args, 'h3_config', None))
    out = Path(args.out) if args.out else RESULTS / ('h3_replay_' + datetime.now(UTC).astimezone(KST).strftime('%Y%m%d_%H%M'))
    out.mkdir(parents=True, exist_ok=True)
    reader = GammaReader(args.gamma_dir or h3_config['gamma_dir'], tolerance_seconds=h3_config['past_tolerance_seconds'])
    reader.refresh()
    data = backtest.load(SimpleNamespace(history=args.history, discovery=args.discovery, roots=args.roots), config)
    if args.views:
        stored = json.loads(Path(args.views).read_text(encoding='utf-8'))
        views, usage, calls = stored['views'], None, stored.get('calls', [])
        (out / 'views.json').write_text(json.dumps(stored, indent=1, ensure_ascii=False), encoding='utf-8')
    else:
        views, usage, calls = produce_views(reader, args.llm_env, out, set(data))
    analyst = StoredViews(views, expires=None)
    first = min(t[0] for t in reader.times.values() if t)
    last = max(t[-1] for t in reader.times.values() if t)
    report = {'generated': stamp(datetime.now(UTC)), 'gamma_span': [first.isoformat(), last.isoformat()],
              'gamma_polls': len(next(iter(reader.times.values()))), 'markets': len(reader.markets),
              'views': {m: {a: {k: v.get(k) for k in ('relevance', 'direction', 'transmission_clear', 'uncertainty', 'thesis', 'counter_thesis')}
                            for a, v in by_asset.items()} for m, by_asset in views.items()},
              'llm_usage': usage, 'llm_failed_calls': sum(1 for c in calls if c.get('status') != 'OK'),
              'roots': {}, 'edge_status': 'UNVERIFIED',
              'caveats': ['Claude views were produced after the replayed period; they describe the economic channel only.',
                          'The Gamma recording started 2026-11-12 17:05 KST; 60-minute changes exist only from 18:05.',
                          'Candidate outcomes are illustrative (signed futures move minus round-trip cost) and are not evidence of edge.',
                          'Gamma itself refreshes prices about every 1-2 minutes, so consecutive observations are often identical.']}
    movement = {}
    for market_id, series in reader.obs.items():
        changes = sum(1 for a, b in zip(series, series[1:]) if a['p'] != b['p'])
        movement[market_id] = {'question': reader.markets.get(market_id, {}).get('question'), 'observations': len(series),
                               'probability_changes': changes, 'first_p': series[0]['p'], 'last_p': series[-1]['p'],
                               'max_abs_change_pp_any_10min': max((round(100 * abs((reader.change(market_id, o['t'], 10) or {'delta': 0})['delta']), 2)
                                                                   for o in series), default=None)}
    report['market_movement'] = movement
    with (out / 'decisions.jsonl').open('w', encoding='utf-8', newline='\n') as fh:
        for root, d in data.items():
            inst, rows = d['inst'], d['rows']
            by_end = {f['t']: f for f in rows}
            engine = H3Engine(root, inst, config, h3_config, reader, analyst)
            cost = (backtest.Fill(config, root).spread + 2 * backtest.Fill(config, root).slip) * inst['tick_value'] + 2 * config['costs']['fee_per_side_usd']
            reasons, candidates = {}, []
            bars_seen = 0
            for f in rows:
                if not first + timedelta(minutes=1) <= f['t'] <= last:
                    continue
                bars_seen += 1
                now = f['t'] + timedelta(seconds=5)
                decisions, signals = engine.evaluate(f, by_end, now)
                for dec in decisions:
                    key = dec['reason'].split(':')[0]
                    reasons[key] = reasons.get(key, 0) + 1
                    row = {k: v for k, v in dec.items() if k != 'signal'}
                    fh.write(json.dumps(row, default=str, ensure_ascii=False) + '\n')
                for s in signals:
                    candidates.append({'bar_end': f['t'].isoformat(), 'direction': s['direction'], 'event': s['event'],
                                       'plan': s['plan'], 'outcome_net_usd_after': {str(m): outcome(by_end, f, s['direction'], m, cost, inst['multiplier'])
                                                                                    for m in (10, 20, 30)}})
            report['roots'][root] = {'bars_evaluated': bars_seen, 'evaluations': sum(reasons.values()), 'wait_reasons': reasons,
                                     'candidates': candidates, 'long': sum(c['direction'] == LONG for c in candidates),
                                     'short': sum(c['direction'] != LONG for c in candidates), 'round_trip_cost_usd': cost}
    (out / 'replay_report.json').write_text(json.dumps(report, indent=1, default=str, ensure_ascii=False), encoding='utf-8')
    return report, out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--history', required=True)
    p.add_argument('--discovery', required=True)
    p.add_argument('--gamma-dir')
    p.add_argument('--llm-env')
    p.add_argument('--views', help='reuse a views.json instead of calling Claude')
    p.add_argument('--roots', default='MGC,MCL')
    p.add_argument('--out')
    p.add_argument('--config')
    p.add_argument('--h3-config')
    args = p.parse_args(argv)
    if not (args.llm_env or args.views):
        p.error('give --llm-env (real Claude calls) or --views')
    report, out = replay(args)
    print(json.dumps({'out': str(out), 'gamma_span': report['gamma_span'], 'llm_failed_calls': report['llm_failed_calls'],
                      'views': report['views'], 'market_movement': report['market_movement'],
                      'roots': {r: {k: v[k] for k in ('bars_evaluated', 'evaluations', 'wait_reasons', 'long', 'short')} for r, v in report['roots'].items()},
                      'candidates': {r: v['candidates'] for r, v in report['roots'].items()}}, indent=1, default=str, ensure_ascii=False))


if __name__ == '__main__':
    main()
