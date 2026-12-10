"""Production acceptance using isolated accounts and copies of saved NH records.

Never imports the trading engine, calls NH, or modifies the public Team account.
Connection keys and the runner's local .env stay under private/.
"""
import hashlib,json,shutil,subprocess,sys,time
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from playwright.sync_api import sync_playwright

HERE=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(HERE))
from personal_sync import configure,once,read
BASE='https://semantic-alpha.pages.dev'
ROOT=HERE/'private/production_runner_final'
checks=[]
def check(name,ok):
    checks.append(dict(name=name,passed=bool(ok)))
    if not ok:raise AssertionError(name)
def call(path,method='GET',value=None,key=None,cookie=None,origin=None):
    h={'Content-Type':'application/json','Cache-Control':'no-store','User-Agent':'SemanticAlphaLocalSync/1.0'}
    if key:h['Authorization']='Bearer '+key
    if cookie:h['Cookie']=cookie
    if origin:h['Origin']=origin
    r=Request(BASE+'/api/personal/'+path,headers=h,method=method,data=json.dumps(value).encode() if value is not None else None)
    try:
        with urlopen(r,timeout=30) as x:return x.status,json.loads(x.read()),dict(x.headers)
    except HTTPError as e:return e.code,json.loads(e.read()),dict(e.headers)
def login(a):
    code,_,h=call('session','POST',dict(read_key=a['read_key']))
    check('production_read_key_login',code==200)
    cookie=next(v for k,v in h.items() if k.lower()=='set-cookie')
    check('secure_http_only_strict',all(x in cookie for x in ['Secure','HttpOnly','SameSite=Strict']))
    return cookie.split(';')[0]
def wait(page,expression):
    for _ in range(300):
        if page.evaluate(expression):return
        time.sleep(.1)
    raise AssertionError('Browser condition timed out')
def digest(p):return hashlib.sha256(json.dumps(p,sort_keys=True).encode()).hexdigest()
def run():
    original=HERE/'private/incremental_source'
    assert original.is_dir(),'First run the saved-record incremental staging test'
    _,team,_=call('team');team_hash=digest(team['payload'])
    ROOT.mkdir(parents=True,exist_ok=True)
    source=ROOT/'source'
    if not source.exists():shutil.copytree(original,source,ignore=shutil.ignore_patterns('admin_signals','signal_attempts'))
    public=ROOT/'public_futures';public.mkdir(exist_ok=True)
    for p in HERE.glob('*.py'):shutil.copy2(p,public/p.name)
    for n in ['reviewed_notes.json','site.json','incident_reports.json']:shutil.copy2(HERE/n,public/n)
    shutil.copytree(HERE/'web',public/'web',dirs_exist_ok=True)
    shutil.copy2(HERE/'private/week08_run.py',ROOT/'run.py')
    marker='LOCAL_ONLY_NH_CREDENTIAL_TEST_SENTINEL'
    (ROOT/'.env').write_text('SEMANTIC_ALPHA_MODE=personal\nFAG_SOURCE_DIR='+source.as_posix()+'\nNH_APP_KEY='+marker+'\nNH_APP_SECRET='+marker+'\n',encoding='utf8')
    result=subprocess.run([sys.executable,'-X','utf8','-B','run.py','--sync-once'],cwd=ROOT,capture_output=True,timeout=90)
    check('env_and_run_py_actual_upload',result.returncode==0)
    a=read(public/'private/personal/connection.json');cookie=login(a)
    _,first,_=call('data',cookie=cookie)
    check('first_three_actual_decisions',len(first['payload']['history'])==3)
    check('actual_fills_and_pnl_present',len(first['payload']['trades'])==4 and first['payload']['performance'][-1]['gross_usd']==442.5)
    check('thesis_graph_errors_present',all(first['payload'].get(x) for x in ['explanations','networks','incidents']))
    b_state=ROOT/'second_account';b=configure(source,BASE,b_state);check('second_real_data_upload',once(b_state) in ['synced','unchanged'])
    b_cookie=login(b);_,b_first,_=call('data',cookie=b_cookie)
    check('anonymous_private_read_denied',call('data')[0]==401)
    check('read_key_cannot_upload',call('data','PUT',dict(payload=first['payload'],revision=first['revision']),a['read_key'])[0]==401)
    check('tenant_override_rejected',call('data?account=another',cookie=cookie)[0]==400)
    check('cross_origin_rejected',call('session','POST',dict(read_key=a['read_key']),origin='https://untrusted.example')[0]==403)
    check('team_write_endpoint_absent',call('team','PUT',{})[0]==404)
    changed=json.loads(json.dumps(first['payload']));changed['history']=[]
    check('past_history_deletion_rejected',call('data','PUT',dict(payload=changed,revision=first['revision']),a['write_key'])[0]==409)
    changed=json.loads(json.dumps(first['payload']));changed['nh_app_key']=marker
    check('credential_field_rejected',call('data','PUT',dict(payload=changed,revision=first['revision']),a['write_key'])[0]==400)
    check('credential_not_in_uploaded_payload',marker not in json.dumps(first))
    start=subprocess.run([sys.executable,'-X','utf8','-B','run.py'],cwd=ROOT,capture_output=True,timeout=30)
    check('run_py_detached_auto_publisher',start.returncode==0)
    # Add only existing actual recovery records to the isolated source copy.
    for n in ['admin_signals','signal_attempts']:shutil.copytree(original/'runtime'/n,source/'runtime'/n,dirs_exist_ok=True)
    deadline=time.monotonic()+200
    latest=first
    while time.monotonic()<deadline:
        _,latest,_=call('data',cookie=cookie)
        if len(latest['payload']['history'])==17:break
        time.sleep(3)
    check('automatic_new_records_without_redeploy',len(latest['payload']['history'])==17 and latest['revision']>first['revision'])
    check('past_decisions_preserved',all(h in latest['payload']['history'] for h in first['payload']['history']))
    check('fills_unchanged',latest['payload']['trades']==first['payload']['trades'])
    check('explanations_automatically_added',len(latest['payload']['explanations'])>len(first['payload']['explanations']))
    _,b_after,_=call('data',cookie=b_cookie)
    check('second_account_not_overwritten',b_after==b_first and len(b_after['payload']['history'])==3)
    check('team_portfolio_not_modified',digest(call('team')[1]['payload'])==team_hash)
    (HERE/'artifacts/production_sync.json').write_text(json.dumps(dict(all_pass=True,checks=checks),indent=2),encoding='utf8')
    with sync_playwright() as pw:
        for engine in ['chromium','webkit']:
            browser=getattr(pw,engine).launch(headless=True,**({'channel':'msedge'} if engine=='chromium' else {}))
            for width in [390,1440]:
                ctx=browser.new_context(viewport={'width':width,'height':900},is_mobile=width<600,has_touch=width<600)
                page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(BASE);page.wait_for_selector('[data-ready="true"]')
                check(f'{engine}_{width}_qr_default_public',page.evaluate("accountScope==='team'&&data.trades.length===4"))
                page.goto(BASE+'/?account=personal#connect='+a['read_key']);page.wait_for_selector('#perf-total-net')
                check(f'{engine}_{width}_private_real_records',page.evaluate("accountScope==='personal'&&data.history.length===17&&data.trades.length===4"))
                check(f'{engine}_{width}_fragment_removed',page.evaluate("location.hash===''"))
                requests=[];page.on('request',lambda r:requests.append(r.url) if '/api/personal/data?' in r.url else None)
                for _ in range(2):page.click('#refresh');wait(page,"!document.querySelector('#refresh').disabled")
                check(f'{engine}_{width}_refresh_uncached',len(requests)>=2 and requests[-1]!=requests[-2])
                page.click('#performance');page.wait_for_selector('#perf-total-net')
                check(f'{engine}_{width}_actual_gross',page.locator('#perf-total-net').inner_text()=='+$442.50')
                check(f'{engine}_{width}_no_overflow',page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                page.screenshot(path=str(HERE/f'artifacts/production_personal_{engine}_{width}.png'),full_page=False)
                page.click('#personal-logout');wait(page,"accountScope==='team'&&data!==null")
                page.click('#scope-personal');page.wait_for_selector('#nh-login');page.click('#connect-key');page.wait_for_selector('#personal-key')
                check(f'{engine}_{width}_logout_clears_private',page.evaluate('data===null'))
                check(f'{engine}_{width}_no_script_errors',not errors)
                ctx.close()
            browser.close()
    report=dict(all_pass=True,server=BASE,checks=checks,initial_snapshots=3,final_snapshots=17,
        actual_saved_NH_records=True,new_NH_orders_executed=False,other_person_NH_credentials_tested=False,
        source='isolated copies of actual saved NH simulation records',paid_plan_enabled=False)
    (HERE/'artifacts/production_personal.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(dict(all_pass=True,checks=len(checks),actual_record_sync=True,new_orders=False)))
if __name__=='__main__':run()
