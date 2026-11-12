"""Synthetic candidate -> ONE QuantHarness review -> native re-validation. No NH orders.

Default uses the explicit fixture transport (no network). --llm-env sends exactly
one request to the configured Claude model so the prompt/schema/latency path is
measured on a real response. The candidate is synthetic and the result is never
an execution permit.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from .quantharness import FixtureTransport, QuantHarnessDecisionProvider, price_features
from .strategy_rehearsal import candidate_fixture
from opportunity.decision_contract import build_decision_request, validate_decision_response


def run(out, llm_env=None, verdict='FOLLOW_QUANT'):
    out = Path(out); out.mkdir(parents=True, exist_ok=False)
    engine, candidate, now = candidate_fixture()
    clock = lambda: now+timedelta(seconds=1)
    if llm_env:
        provider = QuantHarnessDecisionProvider(engine.config, audit_dir=out/'audit', env_file=llm_env, clock=clock)
    else:
        provider = QuantHarnessDecisionProvider(engine.config, audit_dir=out/'audit', transport=FixtureTransport(verdict), clock=clock)
    request = build_decision_request(candidate, engine.history, clock())
    features = price_features(engine.history, candidate, engine.config)
    started = datetime.now(timezone.utc)
    response = provider.review(request)
    latency = (datetime.now(timezone.utc)-started).total_seconds()
    decision = validate_decision_response(response, request, clock()+timedelta(seconds=1), provider.model_version)
    native = engine.accept_decision(decision, clock()+timedelta(seconds=1))
    result = {'mode': 'ACTUAL_CLAUDE_SYNTHETIC_CANDIDATE' if llm_env else 'FIXTURE_ONLY',
              'candidate_id': candidate['candidate_id'], 'direction': candidate['direction'],
              'signal_z': candidate['signal']['z_score'], 'model_version': provider.model_version,
              'decision': decision['decision'], 'reason': decision['reason'],
              'llm_calls': provider.llm_calls, 'wall_latency_seconds': round(latency, 3),
              'usage': provider.usage_summary(), 'native_recheck': native['status'],
              'nh_order_requests': 0, 'STRATEGY_E2E_SUCCESS': False}
    for name, value in (('candidate', candidate), ('features', features), ('response', response), ('summary', result)):
        (out/(name+'.json')).write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    provider.close()
    return result


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', required=True); p.add_argument('--llm-env', help='approved local .env with the Claude key; one real call')
    p.add_argument('--verdict', default='FOLLOW_QUANT', choices=['FOLLOW_QUANT', 'WAIT', 'VETO'], help='fixture verdict when --llm-env is absent')
    a = p.parse_args()
    print(json.dumps(run(a.out, a.llm_env, a.verdict), indent=2, ensure_ascii=False))
