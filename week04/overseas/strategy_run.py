"""Native Quant -> bounded Claude worker -> existing overseas DEMO executor.

Default PAPER. --demo-strategy-orders is the sole new-entry write capability.
Observation continues when OOS or evidence blocks entry. No smoke fallback.
"""
import argparse
import asyncio
from collections import Counter
from contextlib import ExitStack
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import time
import uuid

from week03.run import atomic_json
from week03.archive.src.common import stamp
from .api import ReadClient
from .catalog import account_snapshot
from .demo_execution import DurableExecution,positions
from .demo_run import locks_and_prior_state,STATE_ROOT
from .demo_risk import public_costs,book
from .market import KST,SOURCE,seed,session_date
from .market_data import normalize,align,snapshot
from .qualification import config_for,require_qualification
from .provider import OverseasDecisionProvider
from .quantharness import QuantHarnessDecisionProvider
from .strategy_events import StrategyEvents
from .strategy_execution import StrategyExecutionController
from .stream import DemoStream
from .readiness import readiness
from opportunity.engine import OpportunityEngine
from opportunity.decision_runtime import DecisionCoordinator
from week04.llm_decision.decision_logger import DecisionLogger


class Recorder:
    def __init__(self,path,run_id):self.directory=Path(path);self.run_id=run_id;self.counts=Counter()
    def emit(self,name,event):
        self.counts[name]+=1
        with (self.directory/(name+'.jsonl')).open('a',encoding='utf-8') as f:
            f.write(json.dumps({'run_id':self.run_id,**event},default=str,ensure_ascii=False)+'\n')


async def run(args):
    if os.environ.get('NH_ENV','DEMO')!='DEMO':raise ValueError('REAL_FORBIDDEN')
    if not 60<=args.duration<=7200:raise ValueError('DURATION_60_TO_7200')
    run_id='strategy-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+uuid.uuid4().hex[:6]
    out=Path(args.out)/run_id;out.mkdir(parents=True,exist_ok=False);rec=Recorder(out,run_id)
    discovery=json.loads(Path(args.discovery).read_text());clock_evidence=json.loads(Path(args.bar_clock).read_text())
    competition=bool(getattr(args,'competition_mode',False))
    report=None if competition else json.loads(Path(args.qualification).read_text())
    clock=lambda:datetime.now(timezone.utc)
    client=ReadClient();execution_client=ReadClient()
    await asyncio.to_thread(client.connect);await asyncio.to_thread(execution_client.connect)
    roots=tuple(getattr(args,'pair','M2K/MYM').split('/'))
    contracts={r:discovery['contracts'][r]['master'] for r in roots}
    costs=await asyncio.to_thread(public_costs,clock)
    from .catalog import fee_per_side_usd
    config=config_for(discovery,{r:fee_per_side_usd(r,costs) for r in contracts},roots,
        entry_start=getattr(args,'entry_start','08:15'),entry_cutoff=getattr(args,'entry_cutoff','22:20'),
        flatten_time=getattr(args,'flatten_time','23:20'),max_holding_seconds=getattr(args,'max_holding',3600),
        entry_z=getattr(args,'entry_z',2.0),exit_z=getattr(args,'exit_z',0.5),stop_z=getattr(args,'stop_z',3.5),
        candidate_ttl_seconds=getattr(args,'candidate_ttl',30))
    llm_mode=getattr(args,'llm_mode','two-stage');loss_limit=float(getattr(args,'daily_loss_limit',150.0))
    engine=OpportunityEngine(config);counts=Counter();zs=[];cids=[];beta=None;result={}
    coordinator=provider=execution=collector=None;tasks=[];stop=asyncio.Event();error=None
    qualification_status='COMPETITION_MODE_SKIPPED' if competition else 'NOT_VERIFIED';observations=asyncio.Queue(maxsize=2)
    log=DecisionLogger(out/'evidence_store')
    with ExitStack() as stack:
        state_dir=locks_and_prior_state(execution_client,stack)
        unfinished=[p for p in state_dir.glob('execution-*.json') if DurableExecution(p).data['state']!='RECONCILED']
        if unfinished:raise ValueError('UNFINISHED_EXECUTION_RECOVERY_REQUIRED')
        # Paper state never pollutes the actual account recovery directory.
        if not args.demo_strategy_orders:state_dir=out/'paper_execution'
        state_dir.mkdir(parents=True,exist_ok=True)
        try:
            pre=await asyncio.to_thread(account_snapshot,execution_client)
            pre_at=clock()
            if positions(pre['positions']) or pre['pending']:raise ValueError('ACCOUNT_NOT_FLAT')
            if not competition:
                try:require_qualification(report,config,clock());qualification_status='PASS'
                except ValueError as exc:counts[str(exc)]+=1
            if not competition or llm_mode=='two-stage':
                collector=StrategyEvents(log,out/'evidence.latest.json',clock=clock)
                await asyncio.to_thread(collector.poll_once);collector.start()
            if args.llm_env and llm_mode=='quantharness':
                provider=QuantHarnessDecisionProvider(config,audit_dir=out/'llm_audit',env_file=args.llm_env,clock=clock,
                    model_override=getattr(args,'llm_model',None),min_confidence=getattr(args,'min_confidence',0.0))
            elif args.llm_env:
                provider=OverseasDecisionProvider(config,evidence_path=out/'evidence.latest.json',collector=collector,
                    audit_dir=out/'llm_audit',env_file=args.llm_env,clock=clock,model_override=getattr(args,'llm_model',None))
            stream=DemoStream(client,[c['code'] for c in contracts.values()],lambda e:rec.emit('stream',e))
            if provider:
                execution=StrategyExecutionController(config,engine,provider,collector,report,discovery,execution_client,
                    state_dir,STATE_ROOT/'KILL',rec,demo=args.demo_strategy_orders,stream=stream,run_id=run_id)
                stream.on_order=execution.o1.receive
                coordinator=DecisionCoordinator(config,engine,execution,provider,rec,clock)
            async def poll_market():
                first_seen={r:{} for r in contracts}
                while not stop.is_set():
                    try:
                        bars={};books={}
                        for r,c in contracts.items():
                            at=clock().astimezone(KST)
                            raw=await asyncio.to_thread(client.chart,c['code'],at-timedelta(days=1),at,300)
                            bars[r],quality=normalize(raw,c,client.last_received,clock_evidence,first_seen=first_seen[r])
                            bars[r]={k:v for k,v in bars[r].items() if v['exchange_session']==session_date(clock()).isoformat()}
                            rec.emit('market_quality',{'root':r,'at':clock().isoformat(),'counts':quality})
                        for r,c in contracts.items():
                            raw=await asyncio.to_thread(client.read,'bid-price',{'exch_cd':c['ExchName'],'sym':c['code']})
                            b=book(raw,c,client.last_received)
                            books[c['code']]={'bid':float(b['bid']),'ask':float(b['ask']),'bid_qty':b['bid_qty'],
                                'ask_qty':b['ask_qty'],'quote_time':b['at']}
                        pairs,quality=align(bars[roots[0]],bars[roots[1]])
                        await observations.put({'pairs':pairs,'books':books,'quality':quality})
                    except Exception as exc:
                        await observations.put({'error':str(exc) if type(exc) is ValueError else type(exc).__name__})
                    await asyncio.sleep(.4)
            async def refresh_costs():
                nonlocal costs
                while not stop.is_set():
                    await asyncio.sleep(60)
                    try:costs=await asyncio.to_thread(public_costs,clock)
                    except Exception as exc:
                        rec.emit('blocked_reasons',{'reason':'COST_REFRESH_FAILED','error_type':type(exc).__name__,'at':clock().isoformat()})
            tasks=[asyncio.create_task(stream.run(stop)),asyncio.create_task(poll_market()),asyncio.create_task(refresh_costs())]
            end=time.monotonic()+args.duration
            while time.monotonic()<end:
                now=clock()
                if engine.history:
                    expired=engine.advance_time(now)
                    if expired:rec.emit('events',expired);counts[expired['reason']]+=1
                try:item=observations.get_nowait()
                except asyncio.QueueEmpty:item=None
                if item:
                    if 'error' in item:
                        counts[item['error']]+=1;rec.emit('blocked_reasons',{'reason':item['error'],'at':now.isoformat()})
                        engine.invalidate_feed(now,item['error'])
                    else:
                        pairs=item['pairs'];books=item['books']
                        rec.emit('alignment',item['quality'])
                        if len(pairs)<62:
                            counts['INSUFFICIENT_ALIGNED_MINUTES']+=1
                        else:
                            try:
                                if not engine.history:
                                    rows=[snapshot(p,now) for p in pairs[:-1]]
                                    rec.emit('events',seed(engine,rows,now,session_date(now).isoformat()))
                                row=snapshot(pairs[-1],now,books,kind='live_market')
                                if execution:execution.update(row)
                                result=engine.refresh_quotes(row) if row.stock.bar_end==engine.history[-1].stock.bar_end else engine.update(row)
                                rec.emit('observations',{**row.to_dict(),
                                    'account_fx':{'source':'NH_DEMO_ACCOUNT_REFERENCE_FX','usdkrw':discovery['usdkrw'],'verified_at':discovery['at']},
                                    'market_provenance':{'clock_evidence_hash':clock_evidence['evidence_hash'],
                                        'bars':{b['symbol']:{k:b[k] for k in ('bar_end','first_seen_at','received_at','completed')} for b in pairs[-1]}},
                                    'cost_metadata':{'source':costs['fee_source'],'verified_at':costs['verified_at'],
                                        'fees':{i.symbol:i.fee_per_contract for i in (config.stock,config.index)},
                                        'basis':'public tariff estimate; account fees reconciled only after fills'}})
                                rec.emit('events',result);counts[result['reason']]+=1
                                if 'metrics' in result:
                                    zs.append(result['metrics']['z_score']);beta=result['metrics']['beta']
                                    rec.emit('readiness',{'at':now.isoformat(),'signal_z':result['metrics']['z_score'],
                                        'signal_in_band':config.entry_z<=abs(result['metrics']['z_score'])<config.stop_z,
                                        **readiness(config,report,now,snapshot=collector.select_snapshot(now) if collector else None,evidence_required=collector is not None,
                                            flat=True if (now-pre_at).total_seconds()<=120 and not (execution and execution.busy) else None,
                                            quote_problem=engine._quote_problem(row,now))})
                                if result['status']=='candidate':
                                    c=result['candidate'];cids.append(c['candidate_id']);rec.emit('candidates',c)
                                    snap=collector.select_snapshot(stamp(c['created_at'])) if collector else None
                                    blockers=[]
                                    if qualification_status not in ('PASS','COMPETITION_MODE_SKIPPED'):blockers.append('INTRADAY_OOS_NOT_QUALIFIED')
                                    if collector is not None and (snap is None or snap.coverage!='COMPLETE'):blockers.append('EVENT_EVIDENCE_INCOMPLETE')
                                    if provider is None:blockers.append('LLM_NOT_CONFIGURED')
                                    if args.demo_strategy_orders and (not stream.connected or ('O1','') not in stream.acknowledged):blockers.append('O1_NOT_CONNECTED')
                                    rec.emit('candidate_audit',{'candidate_id':c['candidate_id'],'market_data_cutoff':row.stock.bar_end.isoformat(),
                                        'signal_z':c['signal']['z_score'],'execution_z':c['trade_estimate']['z_score'],
                                        'beta':c['model']['beta'],'evidence_ready_at':snap.asof.isoformat() if snap else None,
                                        'expires_at':c['expires_at'],'blocked_reasons':blockers})
                                    if blockers:
                                        counts.update(blockers);rec.emit('blocked_reasons',{'candidate_id':c['candidate_id'],'reasons':blockers})
                                    else:coordinator.capture(result)
                            except ValueError as exc:
                                counts[str(exc)]+=1;rec.emit('blocked_reasons',{'reason':str(exc),'at':now.isoformat()})
                                engine.invalidate_feed(now,str(exc))
                if coordinator:coordinator.poll()
                if execution:
                    execution.poll(clock())
                    # Daily loss limit (brief section 8): realised net of RECONCILED executions.
                    realised=sum(float(r['reconciliation']['net_usd']) for r in execution.results
                                 if r.get('reconciliation') and r['reconciliation'].get('net_usd') is not None)
                    if provider is not None:provider.realized_net_usd=realised
                    if realised<=-abs(loss_limit) and not execution.stop.is_set():
                        execution.stop.set();coordinator.request_stop('daily_loss_limit')
                        counts['DAILY_LOSS_LIMIT_REACHED']+=1
                        rec.emit('blocked_reasons',{'reason':'DAILY_LOSS_LIMIT_REACHED','realised_net_usd':realised,'limit_usd':loss_limit,'at':clock().isoformat()})
                await asyncio.sleep(.05)
        except Exception as exc:
            error=str(exc) if type(exc) is ValueError else type(exc).__name__
            rec.emit('blocked_reasons',{'reason':error,'at':clock().isoformat()})
            import traceback
            # Local-only diagnostic (run folder is git-ignored); exception text is not sent anywhere.
            (out/'error_traceback.txt').write_text(traceback.format_exc(),encoding='utf-8')
        finally:
            # Stop new decisions first. Keep feed and O1 alive until execution has
            # flattened or durably recorded RECOVERY_REQUIRED. No duration kill.
            if coordinator:coordinator.request_stop('observation_end')
            if execution:
                execution.shutdown()
                while execution.worker and execution.worker.is_alive():
                    await asyncio.sleep(.1)
                execution.poll(clock())
            stop.set()
            for task in tasks:task.cancel()
            if tasks:await asyncio.gather(*tasks,return_exceptions=True)
            joined=coordinator.close(0) if coordinator else True
            join_deadline=time.monotonic()+30
            while not joined and time.monotonic()<join_deadline:
                await asyncio.sleep(.1);joined=coordinator.close(0)
            if collector:
                collection_joined=await asyncio.to_thread(collector.close)
                result_evidence=collector.summary()
            else:collection_joined=True;result_evidence={}
            if provider and joined:provider.close()
            if collection_joined:log.close()
            try:
                snap=await asyncio.to_thread(account_snapshot,execution_client)
                account={'positions':sum(abs(v) for v in positions(snap['positions']).values()),'pending':len(snap['pending']),
                         'orders_today':len(snap['orders']),'verified_at':clock().isoformat(),'status':'PASS'}
            except Exception as exc:account={'status':'NOT_VERIFIED','error_type':type(exc).__name__}
            executions=execution.results if execution else []
            summary={'run_id':run_id,'mode':'NH_DEMO_STRATEGY' if args.demo_strategy_orders else 'PAPER_STRATEGY',
                'pair':list(roots),'symbols':[config.stock.symbol,config.index.symbol],'llm_mode':llm_mode,
                'competition_mode':competition,
                'gates_disabled':(['intraday_oos_qualification']+(['macro_event_evidence'] if collector is None else [])) if competition else [],
                'window':{'entry_start':config.entry_start,'entry_cutoff':config.entry_cutoff,'flatten_time':config.flatten_time,
                          'max_holding_seconds':config.max_holding_seconds,'entry_z':config.entry_z,'exit_z':config.exit_z,'stop_z':config.stop_z,
                          'candidate_ttl_seconds':config.candidate_ttl_seconds,'daily_loss_limit_usd':loss_limit},
                'clock_status':clock_evidence['status'],'qualification':qualification_status,'error':error,
                'beta':beta,'z_min':min(zs) if zs else None,'z_max':max(zs) if zs else None,'z_last':zs[-1] if zs else None,
                'z_observations':len(zs),'entry_band_observations':sum(config.entry_z<=abs(z)<config.stop_z for z in zs),
                'natural_candidates':len(cids),'candidate_ids':cids,'gates':dict(counts),
                'evidence':result_evidence,'decisions':coordinator.summary() if coordinator else {'llm_calls':0},
                'llm_usage':provider.usage_summary() if provider else None,'executions':executions,
                'nh_order_requests':sum(r['nh_order_request_count'] for r in executions),
                'stream_counts':dict(stream.counts) if 'stream' in locals() else {},
                'account_after':account,'STRATEGY_E2E_SUCCESS':any(r['STRATEGY_E2E_SUCCESS'] for r in executions)}
            atomic_json(out/'summary.json',summary)
            print(json.dumps({k:v for k,v in summary.items() if k not in ('evidence','llm_usage')},indent=2))
            return summary


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--discovery',required=True);p.add_argument('--bar-clock',required=True);p.add_argument('--qualification')
    p.add_argument('--llm-env');p.add_argument('--out',default='week04/data/overseas_validation');p.add_argument('--duration',type=int,default=300)
    p.add_argument('--llm-model',choices=['claude-sonnet-5-5'],help='Explicit in-memory override; credential file is unchanged')
    p.add_argument('--demo-strategy-orders',action='store_true')
    p.add_argument('--pair',default='M2K/MYM',help='Primary/hedge roots present in the discovery, e.g. M2K/MYM')
    p.add_argument('--llm-mode',choices=['two-stage','quantharness'],default='two-stage',
                   help='two-stage: legacy event-evidence validator; quantharness: single price-feature Claude call')
    p.add_argument('--competition-mode',action='store_true',
                   help='Explicitly disable the intraday OOS qualification gate (and, with quantharness, macro-event evidence). Recorded in plan and summary.')
    p.add_argument('--entry-start',default='08:15');p.add_argument('--entry-cutoff',default='22:20');p.add_argument('--flatten-time',default='23:20')
    p.add_argument('--max-holding',type=int,default=3600);p.add_argument('--entry-z',type=float,default=2.0)
    p.add_argument('--exit-z',type=float,default=0.5);p.add_argument('--stop-z',type=float,default=3.5)
    p.add_argument('--min-confidence',type=float,default=0.0,help='quantharness: FOLLOW_QUANT below this confidence becomes WAIT')
    p.add_argument('--candidate-ttl',type=int,default=30,help='seconds a native candidate stays valid across Claude review, account checks and both legs (1..300)')
    p.add_argument('--daily-loss-limit',type=float,default=150.0,help='stop new entries once realised net PnL of this run reaches -limit USD; open positions still exit by the strategy rules')
    args=p.parse_args()
    if args.demo_strategy_orders and not args.llm_env:p.error('DEMO strategy requires the approved actual Claude configuration')
    if not args.competition_mode and not args.qualification:p.error('--qualification is required unless --competition-mode is set')
    if len(args.pair.split('/'))!=2:p.error('--pair must be ROOT/ROOT')
    result=asyncio.run(run(args))
    return 0 if result.get('error') is None else 2


if __name__=='__main__':raise SystemExit(main())
