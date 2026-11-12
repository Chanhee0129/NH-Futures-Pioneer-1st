"""Explicit close-only restart for durable STRATEGY journals; never new entry."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path

from .api import ReadClient
from .demo_run import locks_and_prior_state,STATE_ROOT,summary
from .demo_execution import DurableExecution,PairExecution,DemoOrderPort
from .strategy_execution import StrategyRecoveryRisk


def recover(discovery,enabled=False):
    if os.environ.get('NH_ENV','DEMO')!='DEMO' or not enabled:raise ValueError('EXPLICIT_DEMO_RECOVERY_REQUIRED')
    client=ReadClient();client.connect()
    with ExitStack() as stack:
        state=locks_and_prior_state(client,stack)
        prior=[p for p in state.glob('execution-*.json') if DurableExecution(p).data['state']!='RECONCILED']
        if len(prior)!=1:raise ValueError('RECOVERY_STATE_NOT_UNIQUE')
        journal=DurableExecution(prior[0],clock=client.clock)
        if journal.data['plan']['purpose']!='STRATEGY':raise ValueError('USE_EXISTING_SMOKE_RECOVERY')
        legs={l['symbol'] for l in journal.data['plan']['legs']}
        pair=[r for r,item in discovery['contracts'].items() if (item.get('master') or {}).get('code') in legs]
        risk=StrategyRecoveryRisk(client,discovery,{'pair':pair},{},STATE_ROOT/'KILL')
        risk.plan=journal.data['plan']
        if set(risk.contracts)!={l['symbol'] for l in risk.plan['legs']}:raise ValueError('RECOVERY_PAIR_MISMATCH')
        port=DemoOrderPort(client,risk.contracts,risk.authorize,enabled=True)
        executor=PairExecution(port,journal,clock=client.clock);risk.executor=executor;error=None
        try:executor.recover(risk.price_request)
        except Exception as exc:
            error=type(exc).__name__;journal.event('RECOVERY_REQUIRED',reason=error)
        result=summary(executor,port,error);result['mode']='NH_DEMO_STRATEGY_RECOVERY_CLOSE_ONLY'
        result['STRATEGY_E2E_SUCCESS']=False # Restart recovery is not a full monitored strategy run.
        return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--discovery',required=True)
    p.add_argument('--demo-close-only',action='store_true');a=p.parse_args()
    print(json.dumps(recover(json.loads(Path(a.discovery).read_text()),a.demo_close_only),indent=2))
