"""Launch: python -m week05.live_cpi.run live --until 2026-11-18T09:00:00Z.

This CLI has no switch that enables NH orders. Only public HTTP, market-data NH
endpoints and a local fake broker are reachable from the live workflow.
"""
import argparse
import asyncio
from dataclasses import asdict
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
from week05.models import Event, Instrument, instant
from week05.features import reaction
from week05.strategies import candidates, Parameters
from week05.execution.engine import TradingEngine
from week05.execution.journal import Journal
from week05.backtest.costs import Costs
from week05.live_cpi.sources import (ROOT, EVENT_ID, RELEASE, ONS, now, fetch, bulletin_link,
    parse_actual, load_snapshot, lock_sources, write_json, append, canonical)
from week05.live_cpi.market import ReadOnlyMarket, SYMBOLS
from week05.live_cpi.decision import LiveModel, CompletedDecision, FakeBroker
from week05.live_cpi.operations import PriceObservations, seal_build, verify_build


def manifest(root):
    value={'event_id':EVENT_ID,'event_name':'Consumer price inflation, UK: October 2026',
        'reference_month':'2026-10','source_release_url':ONS,'release_time_utc':RELEASE.isoformat(),
        'release_time_kst':'2026-11-18T16:00:00+09:00','primary_metric':'CPI_YOY_PERCENT',
        'secondary_metric':'CORE_CPI_YOY_PERCENT','primary_contract':'M6BZ26','liquidity_reference':'6BZ26',
        'order_mode':'READ_ONLY_AND_FAKE_BROKER_ONLY','allow_nh_demo_orders':False,'allow_nh_live_orders':False,
        'parameters':asdict(Parameters()),'strategy_evidence':'INSUFFICIENT',
        'code_freeze_at':'2026-11-18T15:30:00+09:00','capture_target_start':'2026-11-18T15:00:00+09:00',
        'simultaneous_information':['core CPI','CPIH','services inflation','producer price inflation'],
        'actual_value':None,'core_actual_value':None,'actual_location':'event_capture.jsonl / results/first_actual.json'}
    path=Path(root)/'event_manifest.json'
    if not path.exists():write_json(path,value)
    elif json.loads(path.read_text(encoding='utf-8'))!=value:raise ValueError('MANIFEST_CHANGED')
    return value


class ReleaseDetector:
    def __init__(self,root,snapshot):
        self.root=Path(root);self.snapshot=snapshot;self.actual=None
        path=self.root/'results'/'first_actual.json'
        if path.exists():self.actual=json.loads(path.read_text(encoding='utf-8'))
        self.revision_blocked=(self.root/'results'/'revision_detected.json').exists()
        self.status='REVISION_DETECTED_NEW_ENTRIES_BLOCKED' if self.revision_blocked else 'CAPTURED' if self.actual else 'WAITING_FOR_OFFICIAL_RELEASE'
    def poll(self):
        try:
            html,meta=fetch(ONS,self.root/'runtime'/'ons')
            record={'kind':'ONS_POLL','received_at':meta['received_at'],'http_status':meta['http_status'],'sha256':meta['sha256']}
            if now()<RELEASE:
                record['state']='PRE_RELEASE_ACTUAL_NULL';append(self.root/'event_capture.jsonl',record);return
            if meta['http_status']!=200:raise ValueError('ONS_HTTP_UNAVAILABLE')
            link=bulletin_link(html)
            if not link:record['state']='NOT_PUBLISHED_OR_NO_BULLETIN_LINK';append(self.root/'event_capture.jsonl',record);return
            html,bulletin=fetch(link,self.root/'runtime'/'ons')
            if bulletin['http_status']!=200:raise ValueError('BULLETIN_HTTP_UNAVAILABLE')
            actual=parse_actual(html,bulletin['received_at'],link)
            if actual['revision_flag']:raise ValueError('ONS_REVISION_REQUIRES_REVIEW')
            actual.update(sha256=bulletin['sha256'],release_page_sha256=meta['sha256'],
                raw_path='runtime/ons/'+bulletin['sha256']+'.html',
                first_observed_not_archival_proof=True,
                surprise_pp=round(actual['actual']-self.snapshot['headline'],10),
                core_surprise_pp=round(actual['core_actual']-self.snapshot['core'],10),
                consensus_snapshot_sha256=hashlib.sha256((self.root/'consensus_snapshot.json').read_bytes()).hexdigest())
            if self.actual is None:
                path=self.root/'results'/'first_actual.json';path.parent.mkdir(parents=True,exist_ok=True)
                with path.open('xb') as f:f.write(canonical(actual));f.flush();os.fsync(f.fileno())
                self.actual=actual;self.status='CAPTURED'
                append(self.root/'event_capture.jsonl',{'kind':'FIRST_OBSERVED_OFFICIAL_ACTUAL',**actual})
            elif any(actual[k]!=self.actual[k] for k in ('actual','core_actual')):
                self.status='REVISION_DETECTED_NEW_ENTRIES_BLOCKED';self.revision_blocked=True
                write_json(self.root/'results'/'revision_detected.json',actual)
                append(self.root/'event_capture.jsonl',{'kind':'REVISION_NOT_USED',**actual})
            else:append(self.root/'event_capture.jsonl',{'kind':'OFFICIAL_RECHECK_UNCHANGED',**record})
        except Exception as exc:
            self.status='REVISION_DETECTED_NEW_ENTRIES_BLOCKED' if self.revision_blocked else 'ONS_UNAVAILABLE_ACTUAL_NULL' if self.actual is None else 'CAPTURED_RECHECK_UNAVAILABLE'
            append(self.root/'event_capture.jsonl',{'kind':'ONS_POLL_FAILED','at':now().isoformat(),'error_type':type(exc).__name__})


def make_event(snapshot,actual):
    return Event(EVENT_ID,'CPI',RELEASE,instant(actual['published_at']) if actual else None,
        instant(actual['received_at']) if actual else None,instant(actual['available_at']) if actual else None,
        actual['source'] if actual else ONS,actual=actual['actual'] if actual else None,
        consensus=snapshot['headline'],consensus_available_at=instant(snapshot['locked_at']),previous=snapshot['previous'],
        first_release_verified=bool(actual and not actual.get('revision_flag')),period='2026-10',
        simultaneous=('core CPI','CPIH','services CPI','PPI'),schedule_available_at=instant(snapshot['locked_at']))


def packet_for(snapshot,actual,book,state,at,boe=None,quote_reactions=None):
    at=instant(at); event=make_event(snapshot,actual);market={}; choices=[];feature_errors={}
    for symbol in SYMBOLS:
        q=book.quotes.get(symbol) if book else None
        market[symbol]={'quote':asdict(q) if q else None,'quote_fresh':bool(q and q.valid(at)),
                        'features':None,'spread_ticks':round((q.ask-q.bid)/.0001,5) if q else None}
        if book and at>=RELEASE+timedelta(minutes=3):
            try:
                f=reaction(list(book.bars.values()),event,symbol,at)
                market[symbol]['features']=asdict(f)
                if symbol=='M6BZ26':choices,_=candidates(f,event,Instrument(expiry='2026-12-14'))
            except ValueError as exc:feature_errors[symbol]=str(exc)
    evidence={'consensus':{'available_at':snapshot['locked_at'],'headline':snapshot['headline'],'core':snapshot['core'],
                          'source_hashes':[s['sha256'] for s in snapshot['sources']]},
              'market':{'available_at':at.isoformat(),'source':'NH_DEMO_READ_ONLY','limitations':feature_errors},
              'policy':{'available_at':snapshot['locked_at'],'validated_oos_edge':False,'actual_fees_verified':False}}
    if actual and instant(actual['available_at'])<=at:evidence['official_actual']={'available_at':actual['available_at'],'sha256':actual['sha256']}
    else:actual=None
    if boe and instant(boe['available_at'])<=at:evidence['boe_policy']=boe
    reasons=['INSUFFICIENT_EDGE','UNCERTAIN']+[c.strategy.upper()+'_CONFIRMED' for c in choices]
    if state['position']:reasons+=['THESIS_INVALIDATED','POSITION_VALID']
    p={'as_of':at.isoformat(),'event_id':EVENT_ID,'event':{'release_time':RELEASE.isoformat(),'reference_month':'2026-10',
       'actual':actual['actual'] if actual else None,'core_actual':actual['core_actual'] if actual else None,
       'consensus':snapshot['headline'],'core_consensus':snapshot['core'],'previous':snapshot['previous'],
       'core_previous':snapshot['core_previous'],'surprise_pp':actual['surprise_pp'] if actual else None,
       'core_surprise_pp':actual['core_surprise_pp'] if actual else None,'actual_available_at':actual['available_at'] if actual else None,
       'simultaneous':['core CPI','CPIH','services CPI','PPI'],
       'bank_rate_percent':boe.get('bank_rate_percent') if boe and instant(boe['available_at'])<=at else None,
       'market_implied_forward_curve':None},
       'market':market,'descriptive_quote_reactions':quote_reactions,'portfolio':{'position':state['position'],'order_status':'PENDING' if state['pending'] else 'NONE',
       'remaining_risk_usd':max(0,75+state['day_pnl']),'entries_today':state['entries_today'],'entry_cutoff':'17:30 KST'},
       'candidates':[asdict(c) for c in choices],'validated_edge':False,'execution_scope':'FAKE_BROKER_ONLY',
       'evidence':evidence,'allowed_reasons':sorted(set(reasons))}
    # Datetime serialization is explicit and stable for packet hashes.
    return json.loads(json.dumps(p,default=lambda v:instant(v).isoformat())),choices,event


def readiness(root,market,detector,engine,model_calls,mode='RUNNING'):
    at=now();book=market.book if market else None
    last_quotes={s: {'present':s in book.quotes,'fresh':bool(s in book.quotes and book.quotes[s].valid(at))} for s in SYMBOLS} if book else {}
    counts=dict(book.counts) if book else {}
    stream_verified=bool(book and book.connected_since is not None and book.last_wire_at is not None and
                         (at-book.last_wire_at).total_seconds()<45 and all(counts.get(s+'_FB',0)>0 for s in SYMBOLS))
    capable=all(counts.get(s+'_FB',0)>0 for s in SYMBOLS) and model_calls>0
    report={'at':at.isoformat(),'pid':os.getpid(),'mode':mode,'TECH_GO':'GO' if capable else 'PENDING',
        'DATA_GO':'PARTIAL_PRE_RELEASE' if at<RELEASE else 'PARTIAL_DATA',
        'STRATEGY_EVIDENCE':'INSUFFICIENT','ORDER_GO':'NO_GO_NH_ORDERS_DISABLED',
        'ons_status':detector.status,'official_actual':detector.actual,'real_model_calls_valid':model_calls,
        'quotes':last_quotes,'stream_counts':counts,'stream_connected':bool(book and book.connected_since),'stream_healthy':stream_verified,
        'complete_observed_bars':len(book.bars) if book else 0,
        'fake_position':engine.state['position'],'fake_order_count':len(engine.broker.data['orders']),
        'nh_demo_orders':0,'nh_live_orders':0,'commission_per_side_usd_assumed':1.,'fees_verified':False,
        'blockers':['NO_VALIDATED_OUT_OF_SAMPLE_EDGE','ACTUAL_ACCOUNT_FEES_NOT_VERIFIED'],
        'parameters_sha256':hashlib.sha256(canonical(asdict(Parameters()))).hexdigest()}
    reaction_path=Path(root)/'runtime'/'quote_reaction_state.json'
    report['descriptive_quote_reactions']=json.loads(reaction_path.read_text(encoding='utf-8')) if reaction_path.exists() else None
    report['performance']={'status':'INSUFFICIENT_STRATEGY_EVIDENCE','event_captured':bool(detector.actual),
        'historical_oos_eligible_events':0,'nh_realized_pnl':None,'fake_realized_pnl_assumed_fees':engine.state['day_pnl'],
        'fake_entries':engine.state['entries_today'],'win_rate':None,'oos_return':None}
    if not detector.actual:report['blockers'].append('OFFICIAL_ACTUAL_PENDING')
    if not stream_verified and mode=='RUNNING':report['blockers'].append('STREAM_NOT_HEALTHY')
    if book:
        end=min(at.replace(second=0,microsecond=0),RELEASE+timedelta(minutes=30))
        start=RELEASE-timedelta(minutes=30)
        report['event_minute_quality']={s:dict(__import__('collections').Counter(book.minute_status(s,start+timedelta(minutes=i))
              for i in range(max(0,int((end-start).total_seconds()/60))))) for s in SYMBOLS}
        if detector.actual and all(sum(report['event_minute_quality'][s].get(k,0) for k in ('COMPLETE_OBSERVED_STREAM','COMPLETE_REST_VERIFIED'))>=60 for s in SYMBOLS):report['DATA_GO']='GO'
    write_json(Path(root)/'results'/'status.json',report)
    write_json(Path(root)/'results'/'event_report.json',report)
    return report


async def live(root,until,probe_seconds=None):
    root=Path(root);manifest(root);snapshot=load_snapshot(root/'consensus_snapshot.json')
    if probe_seconds is None:verify_build(root)
    # Process-wide lock is acquired before authentication/subscription; restart uses durable records.
    journal=Journal(root/'runtime'/'engine.sqlite')
    broker=FakeBroker(root/'runtime'/'fake_broker.json')
    engine=TradingEngine(broker,journal,Instrument(expiry='2026-12-14'),Costs(1,2,1),mode='LLM_DECISION')
    engine.reconcile(now());market=ReadOnlyMarket(root);detector=ReleaseDetector(root,snapshot);model=LiveModel(root)
    observations=PriceObservations(root)
    boe_path=root/'results'/'boe_context.json';boe=json.loads(boe_path.read_text(encoding='utf-8')) if boe_path.exists() else None
    tasks=[];model_task=None;ons_task=None;rest_task=None;valid_calls=0
    try:
        await asyncio.to_thread(market.preflight)
        if probe_seconds is not None:until=now()+timedelta(seconds=probe_seconds)
        tasks=[asyncio.create_task(market.stream(until))]
        next_poll=now();next_status=now();next_model=now();last_packet=None;last_choices=[];last_event=None
        known_actual=detector.actual.get('sha256') if detector.actual else None;freeze_checked=False
        next_rest=RELEASE-timedelta(minutes=60)
        while now()<until:
            at=now();market.book.close_minutes(at);broker.quote=market.book.quotes.get('M6BZ26')
            if tasks[0].done():
                await tasks[0];raise RuntimeError('STREAM_RETRIES_EXHAUSTED_RESTART_REQUIRED')
            if probe_seconds is None and not freeze_checked and at>=instant('2026-11-18T06:30:00Z'):
                verify_build(root);freeze_checked=True
                append(root/'event_capture.jsonl',{'kind':'CODE_FREEZE_VERIFIED','at':at.isoformat()})
            reactions=observations.update(market.book,at)
            if rest_task is not None and rest_task.done():
                try:market.book.accept_rest(await rest_task)
                except Exception as exc:append(root/'event_capture.jsonl',{'kind':'REST_BAR_CAPTURE_FAILED','at':at.isoformat(),'error_type':type(exc).__name__})
                rest_task=None
            if next_rest<=at<=RELEASE+timedelta(minutes=60) and rest_task is None and at.second>=1:
                rest_task=asyncio.create_task(asyncio.to_thread(market.completed_rest,at))
                next_rest=at.replace(second=1,microsecond=0)+timedelta(minutes=1)
            if broker.quote is not None:engine.manage(broker.quote,at)
            if ons_task is not None and ons_task.done():
                await ons_task;ons_task=None
                if detector.actual and detector.actual.get('sha256')!=known_actual:
                    known_actual=detector.actual['sha256'];next_model=at
            if at>=next_poll and ons_task is None:
                ons_task=asyncio.create_task(asyncio.to_thread(detector.poll))
                next_poll=at+timedelta(seconds=3 if RELEASE<=at<=RELEASE+timedelta(minutes=10) and not detector.actual else 60)
            if model_task is not None and model_task.done():
                result=await model_task;model_task=None
                valid_calls+=result['status']=='VALID';engine.llm=CompletedDecision(result)
                quote=market.book.quotes.get('M6BZ26');broker.quote=quote
                if result['status']!='VALID':outcome=engine.record('LLM_FAILED_WAIT_NO_ENTRY')
                elif quote is None:outcome=engine.record('WAIT_NO_FRESH_MARKET_QUOTE')
                elif detector.status.startswith('REVISION'):outcome=engine.record('WAIT_REVISION_REQUIRES_REVIEW')
                elif detector.actual is None and result['analysis']['action'] in ('LONG','SHORT'):outcome=engine.record('WAIT_OFFICIAL_ACTUAL_REQUIRED')
                else:outcome=engine.on_decision(last_event,last_choices,quote,None,now(),last_packet)
                append(root/'decision_log.jsonl',{'at':now().isoformat(),'mode':'LLM_DECISION_FAKE_ONLY','call_id':result['call_id'],
                    'llm_status':result['status'],'model_action':result.get('analysis',{}).get('action','WAIT'),
                    'quant_candidates':last_packet['candidates'],'risk_and_execution_result':outcome,
                    'fake_position':engine.state['position'],'nh_orders':0})
            # Preflight once, and at +0/+3/+5/+10/+15/+30; missing Actual never blocks raw collection.
            due=[RELEASE+timedelta(minutes=m,seconds=4) for m in (0,3,5,10,15,30)]
            if at>=next_model and model_task is None:
                last_packet,last_choices,last_event=packet_for(snapshot,detector.actual,market.book,engine.state,at,boe,reactions)
                model_task=asyncio.create_task(asyncio.to_thread(model.evaluate,last_packet))
                next_model=next((t for t in due if t>at),until+timedelta(seconds=1))
            if at>=next_status:
                readiness(root,market,detector,engine,valid_calls);next_status=at+timedelta(seconds=10)
            await asyncio.sleep(.2)
        if model_task is not None:await model_task
        if ons_task is not None:await ons_task
        if rest_task is not None:
            try:market.book.accept_rest(await rest_task)
            except Exception:engine.record('REST_CAPTURE_FAILED_AT_SHUTDOWN')
        quote=market.book.quotes.get('M6BZ26')
        if engine.state['position'] and quote:engine.exit(quote,now(),'shutdown-'+EVENT_ID,'SHUTDOWN_EXIT')
        else:engine.record('NO_POSITION_TO_EXIT')
        append(root/'decision_log.jsonl',{'at':now().isoformat(),'kind':'FAKE_SESSION_END','position':engine.state['position'],
                'pending':bool(engine.state['pending']),'nh_orders':0,'outcome':'FLAT' if not engine.state['position'] else 'FAKE_EXIT_REQUIRES_QUOTE'})
    finally:
        for task in tasks:task.cancel()
        if tasks:await asyncio.gather(*tasks,return_exceptions=True)
        readiness(root,market,detector,engine,valid_calls,mode='STOPPED');journal.close()


def report(root):
    root=Path(root);status=json.loads((root/'results'/'status.json').read_text(encoding='utf-8'))
    lines=['# CPI live readiness', '',f"Observed: {status['at']} / process {status['pid']} / {status['mode']}",'',
           '| Gate | Status |','|---|---|']+[f'| {k} | {status[k]} |' for k in ('TECH_GO','DATA_GO','STRATEGY_EVIDENCE','ORDER_GO')]
    lines+=['','Actual: '+('official capture saved' if status['official_actual'] else 'NULL — publication pending or unverified'),
            '',f"Valid actual model calls: {status['real_model_calls_valid']}; fake orders: {status['fake_order_count']}; NH orders: 0.",
            '', 'Blockers: '+', '.join(status['blockers']), '',
            'This is readiness evidence, not a profitability or actual account execution report.']
    (root/'READINESS.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    write_json(root/'results'/'event_report.json',status)
    return status


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['lock','preflight','live','report','seal-build'])
    p.add_argument('--root',type=Path,default=ROOT);p.add_argument('--until',default='2026-11-18T09:00:00Z')
    p.add_argument('--seconds',type=int,default=90);args=p.parse_args()
    if args.command=='lock':manifest(args.root);print(lock_sources(args.root)['status'])
    elif args.command=='seal-build':print(seal_build(args.root)['sealed_at'])
    elif args.command=='report':print(json.dumps(report(args.root),ensure_ascii=False))
    else:
        until=instant(args.until)
        if args.command=='live' and not now()<until<=RELEASE+timedelta(hours=3):raise ValueError('BOUNDED_EVENT_SESSION_REQUIRED')
        asyncio.run(live(args.root,until,args.seconds if args.command=='preflight' else None));report(args.root)


if __name__=='__main__':main()
