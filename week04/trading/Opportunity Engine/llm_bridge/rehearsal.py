"""Synthetic end-to-end or recorded-market SHADOW replay. Never submits orders."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
from time import monotonic

from opportunity.engine import OpportunityEngine
from opportunity.models import EngineConfig, PairSnapshot
from opportunity.synthetic import demo_config, demo_snapshots
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot
from week04.trading.llm_decision.providers import ConfiguredProvider
from week04.trading.llm_decision.decision_logger import DATA_ROOT
from .logging import AuditLogger
from .fixtures import FixtureProvider
from .reversion_validator import MarketGroundedValidator
from .async_bridge import AsyncDecisionBridge
from .risk import CashSpreadRiskPolicy


def run(*, mode='MOCK', provider_name='mock', output=None, input_path=None, config_path=None,
        risk_path=None, evidence_path=None):
    if mode == 'NH_DEMO_ORDER':
        raise ValueError('NH_DEMO_ORDER is disabled: order/fill/exit management is not implemented.')
    if mode == 'SHADOW' and (provider_name != 'configured' or not input_path or not config_path or not risk_path):
        raise ValueError('SHADOW requires configured model, recorded market input, native config and verified risk policy.')
    config = EngineConfig.from_dict(json.loads(Path(config_path).read_text(encoding='utf-8-sig'))) if config_path else demo_config()
    rows = [PairSnapshot.from_dict(json.loads(line)) for line in Path(input_path).read_text(encoding='utf-8-sig').splitlines() if line.strip()] if input_path else demo_snapshots()
    if mode == 'SHADOW' and any(row.data_kind == 'synthetic' for row in rows):
        raise ValueError('Synthetic snapshots cannot be relabeled as SHADOW market data.')
    folder = Path(output) if output else DATA_ROOT/'final_rehearsal'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    folder.mkdir(parents=True, exist_ok=False)
    current, started = [rows[0].observed_at], [monotonic()]
    def clock():
        from datetime import timedelta
        return (current[0]+timedelta(seconds=monotonic()-started[0])).isoformat()
    log = AuditLogger(folder/'audit', clock=clock)
    provider = FixtureProvider() if provider_name == 'mock' else ConfiguredProvider(log)
    policy = CashSpreadRiskPolicy.model_validate_json(Path(risk_path).read_text(encoding='utf-8-sig')) if risk_path else CashSpreadRiskPolicy(
        max_position_loss_krw=1_000_000, min_reward_risk=0.1)  # Explicit synthetic fixture limits only.
    reviewer = MarketGroundedValidator(provider, log, mode=mode, risk_policy=policy)
    engine, events, candidates = OpportunityEngine(config), [], []
    def load_evidence():
        return EvidenceSnapshot.model_validate_json(Path(evidence_path).read_text(encoding='utf-8-sig')) if evidence_path else None
    bridge = AsyncDecisionBridge(engine, reviewer, events.append, evidence_loader=load_evidence)
    async def receive():
        for row in rows:
            current[0], started[0] = row.observed_at, monotonic()
            event = engine.update(row)
            if event['status'] == 'candidate':
                candidates.append(event['candidate'])
                bridge.submit(event['candidate'])
                # Replay intentionally stops advancing historical prices here. Real
                # model latency elapses; no fabricated quote refresh can rescue it.
                await bridge.queue.join()
                bridge.poll(reviewer.now())
                break
    try:
        asyncio.run(bridge.run(receive()))
        reviews = [e['review'] for e in events if e['status'] == 'llm_shadow_review']
        summary = {'mode': mode, 'input_kind': 'synthetic' if mode == 'MOCK' and not input_path else 'recorded_replay',
            'provider': provider.model_version, 'candidates': len(candidates),
            'actions': [(r.get('decision') or {}).get('action', r['status']) for r in reviews],
            'native_statuses': [e['status'] for e in events if e['status'] != 'llm_shadow_review'],
            'native_reviewed': sum(e['status'] == 'reviewed_candidate' for e in events),
            'execution_allowed': False, 'orders_sent': 0, 'orders_and_exits': 'NOT_VERIFIED'}
        for name, records in [('candidates', candidates), ('reviews', reviews), ('events', events)]:
            (folder/(name+'.jsonl')).write_text(''.join(json.dumps(r, ensure_ascii=False, allow_nan=False)+'\n' for r in records), encoding='utf-8')
        (folder/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        return folder, summary
    finally:
        bridge.close()
        log.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode', choices=['MOCK', 'SHADOW', 'NH_DEMO_ORDER'], default='MOCK')
    p.add_argument('--provider', choices=['mock', 'configured'], default='mock')
    p.add_argument('--output')
    p.add_argument('--input', dest='input_path')
    p.add_argument('--config', dest='config_path')
    p.add_argument('--risk', dest='risk_path')
    p.add_argument('--evidence', dest='evidence_path')
    args = vars(p.parse_args())
    args['provider_name'] = args.pop('provider')
    try:
        folder, summary = run(**args)
    except (ValueError, OSError) as exc:
        print(json.dumps({'status': 'SYSTEM_UNAVAILABLE', 'error_type': type(exc).__name__, 'orders_sent': 0}))
        return 2
    print(json.dumps({'output': str(folder), **summary}, ensure_ascii=False, indent=2))
    return int(any(x in {'SYSTEM_UNAVAILABLE', 'EXPIRED'} for x in summary['actions']))


if __name__ == '__main__':
    raise SystemExit(main())
