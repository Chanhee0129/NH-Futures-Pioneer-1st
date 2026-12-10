"""Independent scheduled service. Browser requests never enter this module."""
import argparse,subprocess,sys
from .common import *
from .sources import live_decision,verify_freeze
from .nh import Broker,preflight,transport_verified
from .execution import Engine

def child(module,*args):
    log=(RUN/'logs'/(module.rsplit('.',1)[-1]+'.log')).open('a',encoding='utf-8')
    return subprocess.Popen([sys.executable,'-X','utf8','-B','-m',module,*map(str,args)],cwd=ROOT.parent,stdout=log,stderr=log,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),close_fds=True)

def screenshot(label,day=None):
    from .web import snapshot as view_snapshot
    day=day or str(now().astimezone(KST).date())
    snapshot_id=digest([label,day,iso(),os.getpid()])[:24]
    write(RUN/'snapshots'/(snapshot_id+'.json'),view_snapshot(day))
    args=[label,'--snapshot',snapshot_id]
    if day:args+=['--date',day]
    return child('nh_3day.capture',*args)

def validate_policy():
    p=read(ROOT/'POLICY_FREEZE.json')
    if not p or sha(ROOT/'protocol.json')!=p['protocol_sha256']:raise RuntimeError('PROTOCOL_HASH_MISMATCH')
    for name,h in p['code_sha256'].items():
        if sha(ROOT/name)!=h:raise RuntimeError('CODE_HASH_MISMATCH:'+name)
    verify_freeze()

def signal(day,store):
    if not store.claim('signal:'+day,dict(started_at=iso())):return
    try:
        x=live_decision(day);store.event('SIGNAL_FROZEN',date=day,decision_hash=x['decision_hash'],status='LATE_BLOCKED' if x['late'] else 'RECORDED')
        screenshot('0830_decision',day)
        if read(ROOT/'protocol.json')['secondary_llm'].get('enabled',False):
            for asset in ASSETS:child('nh_3day.reviewer',day,asset)
    except Exception as e:
        store.event('SIGNAL_FAILED',date=day,reason=type(e).__name__);screenshot('0830_input_missing',day)

def snapshot(stage,store):
    store.set('heartbeat',dict(at=iso(),pid=os.getpid(),stage=stage,observer=True));store.event('SERVICE_STAGE',stage=stage)

def loop(once=False):
    validate_policy();store=Store();broker=None;last_monitor=0;last_bars=0;last_reauth=0;last_preflight=0
    with process_lock('account'):
        snapshot('STARTED',store)
        for d in ENTRY_DATES:
            if d<str(now().astimezone(KST).date()) and not (RUN/'signals'/f'{d}.json').exists() and store.claim('missed:'+d,{}):
                store.event('DAY_MISSED',date=d,reason='NO_CATCHUP')
        while True:
            t=now().astimezone(KST);day=str(t.date());clock=t.strftime('%H:%M:%S')
            store.set('heartbeat',dict(at=iso(),pid=os.getpid(),parent_pid=os.getppid(),stage='MONITORING',observer=not bool(broker and broker.allow_orders)))
            needs_recovery=bool(store.positions() or any(x['state'] in ['PREPARED','SENT_UNKNOWN','ACCEPTED','PARTIAL','CANCEL_UNKNOWN'] for x in store.intents()))
            if needs_recovery and broker is None and time.monotonic()-last_reauth>60:
                last_reauth=time.monotonic()
                try:
                    broker=Broker(allow_orders=False);broker.authenticate();broker.allow_orders=bool(broker.binding['account_identity_verified'] and transport_verified())
                except Exception as e:store.event('RECOVERY_AUTH_FAILED',reason=type(e).__name__);broker=None
            if day in (*ENTRY_DATES,EXIT_DATE) and '08:15:00'<=clock<'08:35:00' and time.monotonic()-last_preflight>=60:
                first=store.claim('preflight:'+day,dict(at=iso()))
                try:
                    if first:
                        from .sources import refresh_contract_verification
                        refresh_contract_verification()
                    broker=Broker(allow_orders=False) if first or broker is None else broker
                    a=preflight(broker);store.set('preflight_day',day)
                except Exception as e:store.event('BROKER_UNAVAILABLE',date=day,reason=type(e).__name__);broker=None
                last_preflight=time.monotonic()
                if first:screenshot('0815_preflight',day)
            if day in ENTRY_DATES:
                if '08:30:00'<=clock<'08:34:30':signal(day,store)
                elif clock>='08:34:30' and store.claim('signal:'+day,dict(at=iso(),status='SKIPPED_LATE_START')):
                    store.event('SIGNAL_SKIPPED',date=day,reason='NO_CATCHUP');screenshot('0830_missed',day)
            if day in (*ENTRY_DATES,EXIT_DATE) and clock>='08:35:00' and store.claim('execution:'+day,dict(at=iso())):
                def event_capture(kind):
                    if kind in ['FILLED','EXIT_FILLED','REJECTED','WAIT','ENTRY_BLOCKED','ORDER_UNKNOWN','EXIT_BLOCKED','CANCEL_UNKNOWN','CANCELLED']:
                        screenshot(kind.lower(),day)
                if broker:
                    engine=Engine(store,broker,event_callback=event_capture);engine.exit_owned()
                    if not store.positions():store.event('NO_POSITION_TO_EXIT',date=day,status='NO_OWNED_POSITION')
                    screenshot('exit_reconciled_or_unresolved',day)
                    sig=read(RUN/'signals'/f'{day}.json')
                    if day in ENTRY_DATES and clock<'08:36:00' and sig:
                        engine.execute_entries([x for x in sig['decisions'] if x['strategy']==EXECUTION_STRATEGY],read(RUN/'nh_preflight.json',{}))
                    elif day in ENTRY_DATES:store.event('ENTRY_BLOCKED',date=day,reason='LATE_OR_NO_FROZEN_SIGNAL')
                else:store.event('ENTRY_BLOCKED' if day in ENTRY_DATES else 'EXIT_UNVERIFIED',date=day,reason='BROKER_UNAVAILABLE')
                screenshot('execution_result_including_wait_rejection',day)
            if broker and time.monotonic()-last_monitor>5 and (store.positions() or any(x['state'] in ['PREPARED','SENT_UNKNOWN','ACCEPTED','PARTIAL','CANCEL_UNKNOWN'] for x in store.intents())):
                try:
                    eng=Engine(store,broker,event_callback=lambda k:screenshot(k.lower(),day));eng.reconcile();eng.cancel_due();eng.exit_owned()
                except Exception as e:store.event('RECOVERY_ERROR',date=day,reason=type(e).__name__);broker=None
                last_monitor=time.monotonic()
            if broker and day in (*ENTRY_DATES,EXIT_DATE) and clock>='08:40:00' and time.monotonic()-last_bars>300:
                try:
                    from .virtual import acquire
                    acquire(broker,day);store.event('VIRTUAL_LEDGER_UPDATED',date=day)
                except Exception as e:store.event('BARS_UNAVAILABLE',date=day,reason=type(e).__name__)
                last_bars=time.monotonic()
            if day>=EXIT_DATE and clock>='08:50:00':
                from .report import generate
                result=generate(final=True)
                if result['status']=='COMPLETE':
                    store.event('EXPERIMENT_FINISHED',date=day,new_entries_disabled=True);screenshot('final_report',day)
                    proc=subprocess.run(['C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(ROOT/'FinalizeSchedules.ps1')],capture_output=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    store.event('SCHEDULE_FINALIZATION',date=day,success=proc.returncode==0)
                    return
            if once:return
            time.sleep(3 if day in (*ENTRY_DATES,EXIT_DATE) and '08:14:00'<=clock<'09:00:00' else 20)

def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['worker','status','stop-new','report','preflight','capture','test-heartbeat']);p.add_argument('--once',action='store_true');a=p.parse_args()
    if a.command=='worker':
        try:loop(a.once)
        except RuntimeError as e:
            Store().event('DUPLICATE_START_IGNORED' if str(e)=='ALREADY_RUNNING' else 'SERVICE_BLOCKED',reason=str(e))
            if str(e)!='ALREADY_RUNNING':raise
    elif a.command=='stop-new':
        (RUN/'STOP_NEW_ENTRIES').write_text(iso(),encoding='utf-8');Store().event('EMERGENCY_STOP',new_entries=False,scheduled_exits_preserved=True);screenshot('emergency_stop')
    elif a.command=='preflight':preflight()
    elif a.command=='capture':screenshot('manual_status')
    elif a.command=='test-heartbeat':
        Store().event('SCHEDULER_INDEPENDENCE_PROOF',pid=os.getpid(),parent_pid=os.getppid(),no_order_transport=True);screenshot('scheduler_independence_verified')
    elif a.command=='report':
        from .report import generate
        generate()
    else:print(canonical(dict(heartbeat=Store().get('heartbeat'),positions=len(Store().positions()),intents=len(Store().intents()),stop_new=(RUN/'STOP_NEW_ENTRIES').exists())))

if __name__=='__main__':main()
