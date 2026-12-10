"""Independent scheduled service. Browser requests never enter this module."""
import argparse,subprocess,sys
from .common import *
from .sources import live_decision,verify_freeze
from .nh import Broker,preflight,transport_verified
from .execution import Engine
from .flexible import settings
from .retry import tick as retry_tick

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
        for asset in ASSETS:child('nh_3day.reviewer',day,asset)
    except Exception as e:
        store.event('SIGNAL_FAILED',date=day,reason=type(e).__name__);screenshot('0830_input_missing',day)

def snapshot(stage,store):
    store.set('heartbeat',dict(at=iso(),pid=os.getpid(),stage=stage,observer=True));store.event('SERVICE_STAGE',stage=stage)

def loop(once=False):
    from .operations import Jobs,refresh_preflight,refresh_bars
    from .flexible import eligible_decisions,entry_window
    validate_policy();store=Store();broker=None;last_monitor=0;last_auth=-1e20
    with process_lock('account'):
        jobs=Jobs(store);snapshot('STARTED',store)
        def capture_async(label,day=None):
            jobs.start('capture',lambda:screenshot(label,day),interval=2)
        while True:
            t=now().astimezone(KST);day=str(t.date());clock=t.strftime('%H:%M:%S')
            active=day in (*ENTRY_DATES,EXIT_DATE) and '08:14:00'<=clock<=settings()['deadline_kst']
            store.set('heartbeat',dict(at=iso(),pid=os.getpid(),parent_pid=os.getppid(),stage='MONITORING',observer=not bool(broker and broker.allow_orders),jobs=jobs.status()))
            # Dispatch read-only work before potentially blocking broker I/O.
            if active:
                jobs.start('preflight',refresh_preflight,60)
                if day in ENTRY_DATES:
                    jobs.start('signals',lambda:retry_tick(store,None,None,capture_async),1)
            recovery=bool(store.positions() or any(i['state'] in ('PREPARED','SENT_UNKNOWN','ACCEPTED','PARTIAL','CANCEL_UNKNOWN') for i in store.intents()))
            if broker and not broker.token:broker=None
            if (active or recovery) and broker is None and time.monotonic()-last_auth>=60:
                last_auth=time.monotonic()
                try:
                    broker=Broker(False);broker.authenticate();broker.allow_orders=bool(broker.binding['account_identity_verified'] and transport_verified())
                except Exception as e:store.event('RECOVERY_AUTH_FAILED',reason=type(e).__name__);broker=None
            # Account owner always processes due exits BEFORE considering signals.
            if broker and (active or recovery) and time.monotonic()-last_monitor>=(1 if active else 10):
                try:
                    eng=Engine(store,broker,event_callback=lambda k:capture_async(k.lower(),day))
                    eng.reconcile();eng.cancel_due()
                    if any(now()>=dt(p['next_exit']) for p in store.positions().values()):eng.exit_owned()
                except Exception as e:
                    store.event('RECOVERY_ERROR',date=day,reason=str(e) if re.fullmatch(r'[A-Z0-9_:.-]+',str(e)) else type(e).__name__)
                    if not broker.token:broker=None
                last_monitor=time.monotonic()
            if broker and day in ENTRY_DATES and entry_window(now()):
                sig=read(RUN/'latest_signals'/f'{day}.json') or read(RUN/'signals'/f'{day}.json')
                if sig:
                    ds=eligible_decisions(sig,now(),settings()['max_signal_age_seconds'])
                    key='consume:'+day+':'+digest([sig.get('cutoff'),sig.get('completed_at'),sig.get('decision_hash')])
                    if ds and store.claim(key,dict(at=iso())):
                        try:Engine(store,broker,event_callback=lambda k:capture_async(k.lower(),day)).execute_entries(ds,read(RUN/'nh_preflight.json',{}))
                        except Exception as e:store.event('ENTRY_CYCLE_FAILED',date=day,reason=type(e).__name__)
            if day in ENTRY_DATES and clock>=settings()['deadline_kst'] and store.claim('entry-window-closed:'+day,dict(at=iso())):
                store.event('ENTRY_WINDOW_CLOSED',date=day,deadline=settings()['deadline_kst'],positions=list(store.positions()),states=[dict(asset=i['asset'],kind=i['kind'],state=i['state']) for i in store.intents() if i['date']==day],exit_monitoring_continues=True)
                capture_async('0910_entry_closed',day)
            if day in (*ENTRY_DATES,EXIT_DATE) and clock>='09:11:00':jobs.start('bars',lambda:refresh_bars(day),300)
            if day>=EXIT_DATE and clock>='08:50:00':
                from .report import generate
                result=generate(final=True)
                if result['status']=='COMPLETE':
                    store.event('EXPERIMENT_FINISHED',date=day,new_entries_disabled=True);screenshot('final_report',day)
                    proc=subprocess.run(['C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(ROOT/'FinalizeSchedules.ps1')],capture_output=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    store.event('SCHEDULE_FINALIZATION',date=day,success=proc.returncode==0);return
            if once:return
            time.sleep(.5 if active else 10)

def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['worker','status','stop-new','report','preflight','capture','test-heartbeat','system-precheck']);p.add_argument('--once',action='store_true');a=p.parse_args()
    if a.command=='worker':
        try:loop(a.once)
        except RuntimeError as e:
            Store().event('DUPLICATE_START_IGNORED' if str(e)=='ALREADY_RUNNING' else 'SERVICE_BLOCKED',reason=str(e))
            if str(e)!='ALREADY_RUNNING':raise
    elif a.command=='stop-new':
        (RUN/'STOP_NEW_ENTRIES').write_text(iso(),encoding='utf-8');Store().event('EMERGENCY_STOP',new_entries=False,scheduled_exits_preserved=True);screenshot('emergency_stop')
    elif a.command=='system-precheck':
        from .operations import precheck
        precheck()
    elif a.command=='preflight':preflight()
    elif a.command=='capture':screenshot('manual_status')
    elif a.command=='test-heartbeat':
        Store().event('SCHEDULER_INDEPENDENCE_PROOF',pid=os.getpid(),parent_pid=os.getppid(),no_order_transport=True);screenshot('scheduler_independence_verified')
    elif a.command=='report':
        from .report import generate
        generate()
    else:print(canonical(dict(heartbeat=Store().get('heartbeat'),positions=len(Store().positions()),intents=len(Store().intents()),stop_new=(RUN/'STOP_NEW_ENTRIES').exists())))

if __name__=='__main__':main()
