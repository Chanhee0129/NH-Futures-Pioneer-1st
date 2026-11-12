"""Explicit isolated DEMO smoke runner. Default precheck sends zero orders.

This command does not fabricate a Quant signal. Existing paper/run.py stays
separate; strategy execution remains blocked without an intraday qualification.
"""
from contextlib import ExitStack
from datetime import datetime,timezone
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import uuid

from week03.run import atomic_json,process_lock
from .api import ReadClient
from .catalog import account_snapshot
from .demo_execution import DemoOrderPort,DurableExecution,PairExecution,positions
from .demo_risk import SmokeRisk,public_costs

REPO=Path(__file__).resolve().parents[2]


def _main_repository():
    # Worktrees share one account: anchor the shared state next to the main checkout,
    # not next to whichever worktree folder happens to run the command.
    try:
        common=subprocess.run(['git','rev-parse','--path-format=absolute','--git-common-dir'],cwd=REPO,
                              text=True,capture_output=True,check=True).stdout.strip()
        return Path(common).resolve().parent
    except Exception:
        return REPO


STATE_ROOT=_main_repository().parent/'nh-overseas-demo-state'
# DEMO fills of marketable one-tick limits arrived 5-15 s after the ack on 2026-11-12.
DEMO_FILL_WAIT_SECONDS=20


def worktrees():
    result=subprocess.run(['git','worktree','list','--porcelain'],cwd=REPO,text=True,
                          capture_output=True,check=True)
    return [Path(line.removeprefix('worktree ')) for line in result.stdout.splitlines() if line.startswith('worktree ')]


def locks_and_prior_state(client,stack):
    # One common lock across these worktrees, plus the legacy Week03 account locks.
    identity=client.identity[:24]
    STATE_ROOT.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(STATE_ROOT).free<100_000_000:raise ValueError('JOURNAL_DISK_CAPACITY')
    directory=STATE_ROOT/identity
    stack.enter_context(process_lock(directory/'account.lock'))
    for root in worktrees():
        legacy=root/'week03/runtime'
        stack.enter_context(process_lock(legacy/'single_run'/('demo_'+identity+'.lock')))
        for folder in ('run_new','single_run'):
            p=legacy/folder/('demo_'+identity+'.json')
            if p.exists():
                d=json.loads(p.read_text(encoding='utf-8'))
                if d.get('active') or d.get('session',{}).get('status')!='COMPLETED':
                    raise ValueError('LEGACY_UNFINISHED_EXECUTION')
    return directory


def summary(executor,port,error=None):
    d=executor.data if executor and executor.data else {}
    orders=d.get('orders',[])
    return {'execution_id':d.get('execution_id'),'candidate_id':d.get('candidate_id'),
        'purpose':d.get('plan',{}).get('purpose'),'state':d.get('state'),'error':error,
        'nh_order_request_count':port.wire_requests if port else 0,
        'nh_ack_count':port.wire_acks if port else 0,
        'entry_filled_quantity':sum(o.get('filled',0) for o in orders if not o['closing']),
        'close_filled_quantity':sum(o.get('filled',0) for o in orders if o['closing']),
        'entry_filled_orders':sum(o.get('filled',0)>0 for o in orders if not o['closing']),
        'close_filled_orders':sum(o.get('filled',0)>0 for o in orders if o['closing']),
        'partial_fill_count':sum(t['state']=='PARTIALLY_FILLED' for t in d.get('transitions',[])),
        'rejections':[o.get('reject_reason') for o in orders if o.get('reject_reason')],
        'reconciliation':d.get('reconciliation'),'llm_calls':0,'natural_candidates':0,
        'DEMO_API_E2E_SUCCESS':d.get('demo_api_e2e_success',False),
        'STRATEGY_E2E_SUCCESS':False}


def run(args):
    if os.environ.get('NH_ENV','DEMO')!='DEMO':raise ValueError('REAL_FORBIDDEN')
    discovery_path=Path(args.discovery)
    discovery=json.loads((discovery_path/'discovery.json').read_text())
    screen=json.loads((discovery_path/'pair_selection.json').read_text())
    pair=args.pair.split('/')
    matches=[p for p in screen['pairs'] if p['pair']==pair]
    if len(matches)!=1:raise ValueError('PAIR_NOT_SCREENED')
    selection=matches[0]
    run_id='smoke-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+uuid.uuid4().hex[:6]
    output=REPO/'week04/data/overseas_validation'/run_id
    output.mkdir(parents=True,exist_ok=False)
    client=ReadClient();client.connect()
    port=executor=None
    with ExitStack() as stack:
        state_dir=locks_and_prior_state(client,stack)
        prior=[p for p in state_dir.glob('execution-*.json') if DurableExecution(p).data['state']!='RECONCILED']
        if prior and not args.recover:raise ValueError('UNFINISHED_EXECUTION_RECOVER_FIRST')
        costs={} if args.recover else public_costs(client.clock)
        risk=SmokeRisk(client,discovery,selection,costs,STATE_ROOT/'KILL')
        ttl=int(getattr(args,'entry_ttl',30) or 30)
        if not 30<=ttl<=120:raise ValueError('ENTRY_TTL_30_TO_120')
        risk.entry_ttl_seconds=ttl
        if args.recover:
            if len(prior)!=1:raise ValueError('RECOVERY_STATE_NOT_UNIQUE')
            store=DurableExecution(prior[0],clock=client.clock)
            risk.plan=store.data['plan']
            if set(risk.contracts)!={l['symbol'] for l in risk.plan['legs']}:
                raise ValueError('RECOVERY_PAIR_MISMATCH')
        else:
            # Bounded read-only retry for sparse FX quote timestamps; no gate relaxation.
            deadline=time.monotonic()+30
            while True:
                try:plan=risk.prepare(run_id);break
                except ValueError as exc:
                    if str(exc) not in ('QUOTE_TTL','QUOTE_SKEW','QUOTE_SIZE') or time.monotonic()>=deadline:raise
                    time.sleep(.5)
            atomic_json(output/'plan.json',plan)
            atomic_json(output/'public_costs.json',costs)
            if not args.execute and not args.paper:
                r={'status':'PRECHECK_PASSED','orders_sent':0,'run_id':run_id,
                   'pair':pair,'legs':[{k:l[k] for k in ('symbol','side','quantity')} for l in plan['legs']],
                   'allocation':plan['allocation'],'margin_usd':plan['margin_requirement_usd'],
                   'fee_estimate_usd':plan['public_tariff_round_trip_usd'],
                   'max_order_envelope_loss_usd':plan['max_order_envelope_loss_usd']}
                atomic_json(output/'summary.json',r);print(json.dumps(r,indent=2));return r
            store=DurableExecution((output/'paper-state.json') if args.paper else state_dir/('execution-'+run_id+'.json'),clock=client.clock)
        if args.paper:
            from .paper_smoke import PaperSmokeBroker
            port=PaperSmokeBroker(risk)
        else:port=DemoOrderPort(client,risk.contracts,risk.authorize,enabled=args.execute)
        executor=PairExecution(port,store,clock=client.clock,wait_seconds=DEMO_FILL_WAIT_SECONDS);risk.executor=executor
        error=None
        try:
            if args.recover:
                executor.recover(risk.price_request)
            else:
                executor.start(plan)
                executor.enter(risk.price_request)
                executor.close(risk.price_request)
        except Exception as exc:
            error=str(exc) if isinstance(exc,ValueError) else type(exc).__name__
            if executor.data:
                executor.store.event('RECOVERY_REQUIRED',reason=error)
                # One recovery pass. Unknown/cancel ambiguity never triggers blind resend.
                try:executor.recover(risk.price_request)
                except Exception as recovery_error:
                    executor.store.event('RECOVERY_REQUIRED',reason=type(recovery_error).__name__)
        r=summary(executor,port,error)
        r['mode']='PAPER' if args.paper else 'NH_DEMO_SMOKE'
        r['paper_e2e_complete']=bool(args.paper and executor.data and executor.data.get('execution_e2e_complete'))
        try:
            snap=account_snapshot(client)
            r['account_after']={'open_quantity':sum(abs(q) for q in positions(snap['positions']).values()),
                               'pending_orders':len(snap['pending']),'read_success':True}
        except Exception:r['account_after']={'read_success':False}
        r['run_id']=run_id
        atomic_json(output/'summary.json',r)
        print(json.dumps(r,indent=2))
        return r


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--discovery',required=True)
    p.add_argument('--pair',required=True,help='Screened roots, e.g. M6E/MCD (not guessed order codes)')
    p.add_argument('--execute',action='store_true',help='Explicit NH DEMO smoke orders, no strategy signal')
    p.add_argument('--paper',action='store_true',help='Real quotes, isolated simulated orders only')
    p.add_argument('--recover',action='store_true',help='Resolve saved execution and flatten; never re-enter')
    p.add_argument('--entry-ttl',type=int,default=30,help='Seconds from plan creation to the last entry leg (30..120); price envelope unchanged')
    a=p.parse_args()
    if a.paper and (a.execute or a.recover):p.error('--paper is isolated from --execute/--recover')
    if a.recover and not a.execute:p.error('--recover requires --execute to permit safe closing orders')
    try:
        r=run(a)
        return 0 if r.get('status')=='PRECHECK_PASSED' or r.get('DEMO_API_E2E_SUCCESS') or r.get('paper_e2e_complete') else 2
    except Exception as exc:
        # No YAML/token/HTTP response messages. Local gate codes are safe.
        reason=str(exc) if type(exc) is ValueError and str(exc).replace('_','').isalnum() else type(exc).__name__
        print(json.dumps({'status':'BLOCKED','reason':reason,'DEMO_API_E2E_SUCCESS':False}));return 2


if __name__=='__main__':raise SystemExit(main())
