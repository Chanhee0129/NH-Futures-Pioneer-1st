"""Verified, date-bounded DEMO runner. Never enables a real NH endpoint."""
from __future__ import annotations
import argparse, hashlib, json, os, shutil, sqlite3, subprocess, sys, time
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / '.local/dec11'
CAPSULE = LOCAL / 'nh_3day'
KST = ZoneInfo('Asia/Seoul')
ENTRY = '2026-12-11'
EXIT = '2026-12-14'
SOURCE = ROOT / 'strategies/strategy1/nh_3day'
PUBLIC = ROOT / 'public_futures'

def read(p, default=None):
    return json.loads(Path(p).read_text(encoding='utf-8-sig')) if Path(p).exists() else default

def save(p, data):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + '.' + str(os.getpid()) + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding='utf8')
    os.replace(tmp, p)

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def timestamp(): return datetime.now(KST).isoformat(timespec='seconds')

def db_backup(src, dst):
    if not src.exists(): return
    with sqlite3.connect(src.as_uri() + '?mode=ro', uri=True) as a, sqlite3.connect(dst) as b:
        a.backup(b)

def prepare(original):
    """One-time local migration. Secret/raw artifacts never enter Git/public data."""
    original = Path(original).resolve()
    if CAPSULE.exists(): raise RuntimeError('CAPSULE_ALREADY_EXISTS')
    if not (original/'frozen/manifest.json').exists(): raise RuntimeError('FROZEN_INPUT_REQUIRED')
    CAPSULE.mkdir(parents=True)
    shutil.copytree(SOURCE, CAPSULE, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('runtime','private','frozen','artifacts','__pycache__'))
    shutil.copytree(original/'frozen', CAPSULE/'frozen')
    shutil.copytree(original/'runtime', CAPSULE/'runtime',
                    ignore=shutil.ignore_patterns('*.sqlite3*','vendor','logs','screenshots','__pycache__'))
    if (original/'runtime/vendor').exists():
        shutil.copytree(original/'runtime/vendor',CAPSULE/'runtime/vendor',ignore=shutil.ignore_patterns('__pycache__'))
    (CAPSULE/'private').mkdir(exist_ok=True)
    for p in (original/'private').glob('*'):
        if p.is_file() and p.suffix=='.json' and p.name!='web_session.json':
            shutil.copyfile(p,CAPSULE/'private'/p.name)
    db_backup(original/'runtime/ledger.sqlite3',CAPSULE/'runtime/ledger.sqlite3')
    db_backup(original/'private/transport_audit.sqlite3',CAPSULE/'private/transport_audit.sqlite3')
    # Only session dates and local display port differ from the submitted engine.
    common=CAPSULE/'common.py';text=common.read_text(encoding='utf8')
    old="ENTRY_DATES = ('2026-12-07','2026-12-08','2026-12-09')"
    assert text.count(old)==1
    text=text.replace(old,"ENTRY_DATES = ('2026-12-11',)").replace("EXIT_DATE = '2026-12-10'","EXIT_DATE = '2026-12-14'")
    common.write_text(text,encoding='utf8')
    protocol=read(CAPSULE/'protocol.json');protocol.update(entry_dates=[ENTRY],final_exit_date=EXIT,port=8821)
    save(CAPSULE/'protocol.json',protocol)
    # The old scheduler finalizer is not used for the new operation.
    (CAPSULE/'FinalizeSchedules.ps1').write_text("# Date-bounded worker has completed; task triggers remain available for audit.\nexit 0\n",encoding='utf8')
    source_hashes={str(p.relative_to(SOURCE)).replace('\\','/'):sha(p) for p in SOURCE.rglob('*')
                   if p.is_file() and p.suffix in {'.py','.json','.ps1','.html','.css','.js'}
                   and not any(x in p.parts for x in ('runtime','private','frozen','artifacts','__pycache__'))}
    capsule_hashes={k:sha(CAPSULE/k) for k in source_hashes if k!='POLICY_FREEZE.json'}
    freeze=read(CAPSULE/'POLICY_FREEZE.json',{})
    freeze.update(protocol_sha256=sha(CAPSULE/'protocol.json'),code_sha256={k:v for k,v in capsule_hashes.items() if k.endswith('.py')})
    save(CAPSULE/'POLICY_FREEZE.json',freeze)
    old_activation=read(CAPSULE/'private/transport_activation.json',{})
    save(LOCAL/'prior_transport_evidence.json',old_activation)
    # Invalid until fresh read-only and offline safety checks have succeeded.
    save(CAPSULE/'private/transport_activation.json',dict(verified=False,entry_dates=[ENTRY],scope='S',host='https://apidemo.futures.co.kr'))
    manifest=dict(created_at=timestamp(),strategy='Strategy 1 / per-product Top 2 / operational revision 3.5',
                  entry_dates=[ENTRY],final_exit_date=EXIT,source_hashes=source_hashes,capsule_hashes=capsule_hashes,
                  frozen_sha256={p.name:sha(p) for p in (CAPSULE/'frozen').glob('*') if p.is_file()},
                  source_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
                  allowed_changes=['common.py: session dates only','protocol.json: dates/local port only','FinalizeSchedules.ps1: isolated finalizer'],
                  prior_source=str(original))
    save(LOCAL/'manifest.json',manifest)
    save(CAPSULE/'runtime/operation_public.json',dict(at=manifest['created_at'],entry_dates=[ENTRY],exit_date=EXIT))
    print(json.dumps(dict(prepared=True,source_commit=manifest['source_commit'],entry=ENTRY,exit=EXIT)))

def environment():
    # Credentials remain in the existing private paper-only configuration or .env.
    config=os.environ.get('NH_CONFIG_FILE')
    if config: os.environ['NH_CONFIG_FILE']=str((ROOT/config).resolve())
    if not config and os.environ.get('NH_APP_KEY') and os.environ.get('NH_APP_SECRET'):
        import yaml
        target=LOCAL/'paper.yaml'
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(yaml.safe_dump({'paper':{'overseas':{'app_key':os.environ['NH_APP_KEY'],'app_secret':os.environ['NH_APP_SECRET']}}}),encoding='utf8')
        os.environ['NH_CONFIG_FILE']=str(target)
    if not os.environ.get('NH_CONFIG_FILE'): raise RuntimeError('PAPER_CONFIG_REQUIRED')
    if not os.environ.get('NH_SHARED_LOCK_DIR'): raise RuntimeError('EXISTING_ACCOUNT_LOCK_DIRECTORY_REQUIRED')
    sys.path.insert(0,str(CAPSULE.parent))
    sys.path.insert(0,str(CAPSULE/'runtime/vendor'))

def integrity():
    manifest=read(LOCAL/'manifest.json')
    if not manifest: raise RuntimeError('PREPARE_REQUIRED')
    for k,v in manifest['source_hashes'].items():
        if sha(SOURCE/k)!=v: raise RuntimeError('SUBMITTED_SOURCE_CHANGED:'+k)
    for k,v in manifest['capsule_hashes'].items():
        if sha(CAPSULE/k)!=v: raise RuntimeError('CAPSULE_CHANGED:'+k)
    for k,v in manifest['frozen_sha256'].items():
        if sha(CAPSULE/'frozen'/k)!=v: raise RuntimeError('FROZEN_INPUT_CHANGED')
    for k,v in read(LOCAL/'armed.json',{}).get('operation_hashes',{}).items():
        if sha(ROOT/k)!=v: raise RuntimeError('OPERATION_CODE_CHANGED:'+k)
    from nh_3day.service import validate_policy
    validate_policy()
    return manifest

def guard(armed_worker=False):
    """Second independent transport gate, evaluated immediately before every POST."""
    from nh_3day.nh import Broker,DEMO
    original=Broker._post
    def checked(self,path,*args,**kwargs):
        if path.endswith('/order'):
            permit=read(LOCAL/'armed.json',{})
            day=datetime.now(KST).date().isoformat()
            if not armed_worker or not permit.get('armed') or not ENTRY<=day<='2026-12-18':
                raise RuntimeError('DATED_DEMO_ORDER_TRANSPORT_DISABLED')
            if self.host!=DEMO or self.scope!='S': raise RuntimeError('DEMO_ONLY')
            if permit.get('manifest_hash')!=sha(LOCAL/'manifest.json'): raise RuntimeError('ARM_MANIFEST_CHANGED')
        return original(self,path,*args,**kwargs)
    Broker._post=checked

def precheck():
    from nh_3day.operations import ReadOnlyBroker
    from nh_3day.nh import preflight
    from nh_3day.common import Store,now,dt,read as engine_read
    from nh_3day.execution import Engine
    from nh_3day.sources import public_get,verify_freeze,refresh_contract_verification
    result=dict(at=timestamp(),date=datetime.now(KST).date().isoformat(),order_transport='DISABLED',checks={})
    try:
        integrity();result['checks']['integrity']=True
        b=ReadOnlyBroker(False);p=preflight(b)
        snap=engine_read(CAPSULE/'private/latest_account.json',{})
        result['checks'].update(nh=p.get('authentication')=='PASS' and p.get('scope')=='S' and p.get('binding',{}).get('account_identity_verified',False),
            clock=p.get('clock_skew_seconds') is not None and p['clock_skew_seconds']<=2,
            account_consistent=bool(snap and Engine(Store(),None).account_consistent(snap)),
            no_pending_orders=bool(snap and not any(float(o.get('occurs1_ord_rem_qty') or 0)>0 for o in snap['orders'])))
        result['positions_count']=p.get('positions_count');result['orders_count']=p.get('orders_count')
        result['products']={a:{k:v for k,v in x.items() if k in ('eligible','master_match','fresh_quote_verified','blockers','contract','symbol','reason','error')} for a,x in p.get('products',{}).items()}
        result['checks']['product_readiness']=len(p.get('products',{}))==2 and all(x.get('master_match') and x.get('fresh_quote_verified') and not x.get('blockers') for x in p['products'].values())
        public_get('/exchange/status');result['checks']['kalshi']=True
        ranks=verify_freeze();markets={}
        for ticker in sorted({r[k] for r in ranks if r.get('per_product_selected') for k in ('leader','follower')}):
            data,_=public_get('/markets/'+ticker);m=data['market']
            markets[ticker]={k:m.get(k) for k in ('status','open_time','close_time')}
        save(LOCAL/'selected_contract_status.json',dict(at=timestamp(),markets=markets))
        refresh_contract_verification()
        result['candidate_count']=len(ranks);result['selected_count']=sum(bool(r.get('per_product_selected')) for r in ranks)
    except Exception as e:
        result['error_type']=type(e).__name__
        # No arbitrary API bodies or credentials in the operator summary.
    result['pass']=all(result['checks'].get(k) is True for k in ('integrity','nh','clock','account_consistent','no_pending_orders','kalshi','product_readiness'))
    save(LOCAL/'precheck.json',result)
    Store().event('SYSTEM_PRECHECK',date=result['date'],status='READY' if result['pass'] else 'NOT_READY')
    print(json.dumps(result,ensure_ascii=False))
    return result['pass']

def arm():
    integrity();check=read(LOCAL/'precheck.json',{});tests=read(LOCAL/'safety_tests.json',{})
    if not check.get('pass') or not tests.get('pass'): raise RuntimeError('VERIFICATION_REQUIRED')
    if datetime.now(KST)-datetime.fromisoformat(check['at'])>timedelta(hours=2): raise RuntimeError('PRECHECK_EXPIRED')
    old=read(LOCAL/'prior_transport_evidence.json',{})
    if not all(old.get(k) for k in ('official_schema_verified','historical_demo_cancel_verified','offline_lifecycle_verified')):
        raise RuntimeError('PRIOR_TRANSPORT_PROOF_REQUIRED')
    proof=dict(old,entry_dates=[ENTRY],final_exit_date=EXIT,verified=True,
               extension_verified_at=timestamp(),extension_tests_sha256=sha(LOCAL/'safety_tests.json'),
               extension_precheck_sha256=sha(LOCAL/'precheck.json'),prior_evidence_sha256=sha(LOCAL/'prior_transport_evidence.json'))
    save(CAPSULE/'private/transport_activation.json',proof)
    files=[ROOT/'run.py',*sorted((ROOT/'operations').glob('*.py')),*sorted((ROOT/'operations').glob('*.ps1'))]
    hashes={str(p.relative_to(ROOT)).replace('\\','/'):sha(p) for p in files}
    commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    save(LOCAL/'armed.json',dict(armed=True,at=timestamp(),manifest_hash=sha(LOCAL/'manifest.json'),entry_dates=[ENTRY],scheduled_exit=EXIT,recovery_calendar_end='2026-12-18',operation_hashes=hashes,release_commit=commit))
    print('DEMO armed for 2026-12-11 entry / 2026-12-14 exit only; today transport remains blocked.')

def worker():
    integrity()
    if read(LOCAL/'completed.json',{}).get('complete'):return
    # The same run.py entrypoint also starts independent, lock-protected observers.
    for command in (() if read(LOCAL/'scheduled.json',{}).get('registered') else ('web','observe')):
        subprocess.Popen([sys.executable.replace('pythonw.exe','python.exe'),'-X','utf8','-B',str(ROOT/'operations/launch.py'),command],
            cwd=ROOT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),close_fds=True)
    from nh_3day import service
    original=service.child
    def child(module,*args):
        if module=='nh_3day.reviewer': return None  # Frozen LLM + rule-based publisher; no paid LLM calls.
        return original(module,*args)
    service.child=child
    # The legacy three-day report requires a retired SIGNAL_FROZEN event. Completion
    # now checks actual saved decisions and owned order state, without changing trades.
    from nh_3day import report
    from nh_3day.common import Store,write,now,at
    def final_report(final=False):
        s=Store();pending=[i for i in s.intents() if i['state'] in ('PREPARED','SENT_UNKNOWN','ACCEPTED','PARTIAL','CANCEL_UNKNOWN')]
        observed=(CAPSULE/'runtime/signals'/f'{ENTRY}.json').exists()
        failed=any(e['kind'] in ('DECISION_RETRY_FAILED','SIGNAL_FAILED') and e.get('date')==ENTRY for e in s.events())
        complete=bool(final and now()>=at(EXIT,'08:50:00') and not s.positions() and not pending and (observed or failed))
        result=dict(at=timestamp(),status='COMPLETE' if complete else 'UNRESOLVED',entry_date=ENTRY,exit_date=EXIT,
                    decision_record='SAVED' if observed else 'ACQUISITION_FAILED' if failed else 'MISSING',
                    open_owned_positions=len(s.positions()),unresolved_orders=len(pending))
        write(CAPSULE/'runtime/REPORT_SUMMARY.json',result)
        return result
    report.generate=final_report
    # Keep Windows awake while the independent owner runs (monitor display may sleep).
    if os.name=='nt':
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    service.loop()
    save(LOCAL/'completed.json',dict(at=timestamp(),complete=True))

def snapshot():
    """Public-only browser capture, wholly outside the order execution process."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        for width,height in [(1440,1100),(390,844)]:
            for theme in ('light','dark'):
                context=browser.new_context(viewport={'width':width,'height':height},device_scale_factor=1)
                page=context.new_page();page.add_init_script("localStorage.setItem('semantic-alpha-theme', '"+theme+"')")
                page.goto('https://semantic-alpha.pages.dev/',wait_until='networkidle',timeout=60000)
                page.wait_for_timeout(1000)
                dest=LOCAL/'screenshots'/datetime.now(KST).strftime('%Y%m%d_%H%M%S')
                dest.mkdir(parents=True,exist_ok=True)
                page.screenshot(path=str(dest/f'{width}_{theme}.png'),full_page=True)
                context.close()
        browser.close()

def observe(once=False):
    """No broker import; publication failure never blocks order processing."""
    sys.path.insert(0,str(PUBLIC))
    from sync import once as publish_once
    from publish import local_lock
    with local_lock(LOCAL/'observer.lock') as acquired:
        if not acquired:return
        while True:
            result=publish_once(CAPSULE)
            save(LOCAL/'observer.json',dict(at=timestamp(),result=result,interval_seconds=35))
            if result=='published':
                payload=read(PUBLIC/'dist/data/public.json',{})
                signature=hashlib.sha256(json.dumps([payload.get('history'),payload.get('trades'),payload.get('positions')],sort_keys=True).encode()).hexdigest()
                if read(LOCAL/'capture_state.json',{}).get('signature')!=signature:
                    # Capture changes after durable HTTPS publication; do not wait in trading worker.
                    log=(LOCAL/'capture.log').open('a',encoding='utf8')
                    subprocess.Popen([sys.executable,'-X','utf8','-B',str(ROOT/'run.py'),'--demo','snapshot'],
                        cwd=ROOT,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0));log.close()
                    save(LOCAL/'capture_state.json',dict(at=timestamp(),signature=signature))
            if once:return
            time.sleep(35)

def watchdog():
    """Task Scheduler launches pythonw directly; no interactive PowerShell host."""
    result=dict(at=timestamp(),tasks=[])
    for name in ('Web','Observer','Service'):
        if name=='Service' and read(LOCAL/'completed.json',{}).get('complete'):continue
        p=subprocess.run([str(Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/schtasks.exe'),'/Run','/TN','SemanticAlpha-Dec11-'+name],
            capture_output=True,timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        result['tasks'].append(dict(name='SemanticAlpha-Dec11-'+name,result=p.returncode))
    result['pass']=all(t['result']==0 for t in result['tasks'])
    save(LOCAL/'scheduler_health.json',result)
    if not result['pass']:raise RuntimeError('SCHEDULE_RESTART_FAILED')

def main(command, original=None):
    LOCAL.mkdir(parents=True,exist_ok=True)
    if command=='prepare':prepare(original);return 0
    if command=='observe':observe();return 0
    if command=='sync-once':observe(True);return 0
    if command=='snapshot':snapshot();return 0
    if command=='watchdog':watchdog();return 0
    environment();integrity();guard(armed_worker=command=='worker')
    if command=='precheck':return 0 if precheck() else 1
    if command=='arm':arm()
    elif command=='worker':
        from nh_3day.common import process_lock
        try:
            with process_lock('semantic-alpha-worker'):worker()
        except RuntimeError as e:
            if str(e)!='ALREADY_RUNNING':raise
    elif command=='web':
        import runpy
        from nh_3day.common import process_lock
        try:
            with process_lock('semantic-alpha-web'):runpy.run_module('nh_3day.web',run_name='__main__')
        except RuntimeError as e:
            if str(e)!='ALREADY_RUNNING':raise
    elif command=='status':
        from nh_3day.common import Store
        s=Store();print(json.dumps(dict(at=timestamp(),armed=bool(read(LOCAL/'armed.json',{}).get('armed')),
            heartbeat=s.get('heartbeat'),positions=len(s.positions()),pending=sum(i['state'] in ('PREPARED','SENT_UNKNOWN','ACCEPTED','PARTIAL','CANCEL_UNKNOWN') for i in s.intents()),
            observer=read(LOCAL/'observer.json')),ensure_ascii=False))
    return 0
