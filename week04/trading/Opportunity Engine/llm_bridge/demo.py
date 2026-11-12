"""Offline end-to-end rehearsal using the real Opportunity Engine's synthetic bars."""
from datetime import datetime, timezone
from pathlib import Path
import argparse
import json

from . import CashSpreadRiskPolicy, SpreadReversionValidator, AsyncBridge
from .validator import rank_suitability
from week04.trading.llm_decision.decision_logger import DecisionLogger
from week04.trading.llm_decision.mock_candidate import MockProvider
from week04.trading.llm_decision.providers import ConfiguredProvider


def run(*, provider_name='mock', output=None, limit=2):
    from opportunity.engine import OpportunityEngine
    from opportunity.synthetic import demo_config, demo_snapshots
    config = demo_config()
    engine = OpportunityEngine(config)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    folder = Path(output) if output else Path(__file__).resolve().parents[3]/'data/week04_decision/opportunity'/stamp
    folder.mkdir(parents=True, exist_ok=False)
    current = [demo_snapshots(1)[0].observed_at]
    anchor = [datetime.now(timezone.utc)]
    clock = lambda: (current[0]+(datetime.now(timezone.utc)-anchor[0])).isoformat()
    log = DecisionLogger(folder/'audit', clock=clock)
    provider = MockProvider() if provider_name == 'mock' else ConfiguredProvider(log)
    # Fixture limits only. Real SHADOW requires an explicit verified risk policy.
    reviewer = SpreadReversionValidator(provider, log, mode='MOCK', risk_policy=CashSpreadRiskPolicy(
        max_position_loss_krw=1_000_000, min_reward_risk=0.1))
    events, reviews, candidates = [], [], []
    bridge = AsyncBridge(engine, reviewer, events.append)
    try:
        for row in demo_snapshots():
            current[0], anchor[0] = row.observed_at, datetime.now(timezone.utc)
            event = engine.update(row)
            if event['status'] != 'candidate':
                continue
            c = event['candidate']
            candidates.append(c)
            result = reviewer.review(c, config, tuple(engine.history))
            reviews.append(result)
            # Do not fabricate fresh prices after a slow real model response. Native
            # acceptance must reject the actual old books in this offline scenario.
            try:
                bridge.apply(result, reviewer.now())
            except ValueError:
                events.append({'status': 'llm_not_applied', 'reason': 'expired_review', 'orders_sent': 0})
            if len(reviews) >= limit:
                break
        summary = {'mode': 'MOCK', 'data_kind': 'synthetic', 'provider': provider.model_version,
            'candidates': len(candidates), 'actions': [r['decision']['action'] if r['decision'] else r['status'] for r in reviews],
            'suitability': [r['suitability'] for r in reviews],
            'native_reviewed': sum(e['status'] == 'reviewed_candidate' for e in events),
            'valid_ranked_candidate_ids': rank_suitability(reviews, reviewer.now()),
            'orders_sent': 0, 'execution_allowed': False}
        for name, rows in [('reviews', reviews), ('events', events), ('candidates', candidates)]:
            (folder/(name+'.jsonl')).write_text(''.join(json.dumps(r, ensure_ascii=False, allow_nan=False)+'\n'
                                                    for r in rows), encoding='utf-8')
        (folder/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        return folder, summary
    finally:
        bridge.close()
        log.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--provider', choices=['mock', 'configured'], default='mock')
    parser.add_argument('--output')
    parser.add_argument('--limit', type=int, default=2)
    args = parser.parse_args()
    if not 1 <= args.limit <= 2:
        parser.error('--limit must be 1 or 2')
    folder, summary = run(provider_name=args.provider, output=args.output, limit=args.limit)
    print(json.dumps({'output': str(folder), **summary}, ensure_ascii=False, indent=2))
    return int(any(x in {'ERROR', 'EXPIRED'} for x in summary['actions']))


if __name__ == '__main__':
    if hasattr(__import__('sys').stdout, 'reconfigure'):
        __import__('sys').stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
