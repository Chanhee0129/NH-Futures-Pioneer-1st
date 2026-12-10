"""Black-box account separation tests. Only target a dedicated test server."""
import copy,json,sys,ssl
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError

HERE=Path(__file__).resolve().parent
BASE=sys.argv[1] if len(sys.argv)>1 else 'http://127.0.0.1:8814'
assert BASE.startswith(('http://127.0.0.1:','https://127.0.0.1:')) or BASE=='https://semantic-alpha-personal-check.pages.dev'
# Self-signed loopback TLS only; remote certificate verification stays enabled.
CONTEXT=ssl._create_unverified_context() if BASE.startswith('https://127.0.0.1:') else None
checks=[]
def check(name,condition):
    checks.append(dict(name=name,passed=bool(condition)))
    if not condition:raise AssertionError(name)
def call(path,method='GET',value=None,token=None,cookie=None,origin=None):
    headers={'Content-Type':'application/json','User-Agent':'SemanticAlphaIsolationTest/1.0'}
    if token:headers['Authorization']='Bearer '+token
    if cookie:headers['Cookie']=cookie
    if origin:headers['Origin']=origin
    req=Request(BASE+'/api/personal/'+path,method=method,headers=headers,data=json.dumps(value,ensure_ascii=False).encode() if value is not None else None)
    try:
        with urlopen(req,timeout=30,context=CONTEXT) as r:return r.status,json.loads(r.read()),dict(r.headers)
    except HTTPError as e:return e.code,json.loads(e.read()),dict(e.headers)

def run():
    check('anonymous_cannot_read',call('data')[0]==401)
    check('cross_origin_rejected',call('enroll','POST',{},origin='https://untrusted.example')[0]==403)
    accounts=[]
    for _ in range(3):
        code,a,_=call('enroll','POST',{});check('test_account_created',code==201);accounts.append(a)
    a,b,c=accounts
    p=json.loads((HERE.parent/'dist/data/public.json').read_text(encoding='utf8'))
    # Older preserved public snapshots predate generated explanations.
    # Add an empty test-only field; never rewrite the original JSON.
    p.setdefault('explanations',[])
    pa=copy.deepcopy(p);pa['source_disclosure']='격리 검증 A · 실제 공개 기록 복제'
    pb=copy.deepcopy(p);pb['source_disclosure']='격리 검증 B · 실제 공개 기록 복제'
    for who,value in [(a,pa),(b,pb)]:check('own_write_accepted',call('data','PUT',{'payload':value,'revision':0},who['write_key'])[0]==200)
    check('read_key_cannot_write',call('data','PUT',{'payload':pa,'revision':1},a['read_key'])[0]==401)
    check('anonymous_cannot_write',call('data','PUT',{'payload':pa,'revision':1})[0]==401)
    check('write_key_not_browser_session',call('data',token=a['write_key'])[0]==401)
    cookies=[]
    for who in [a,b]:
        code,_,h=call('session','POST',{'read_key':who['read_key']});check('read_login',code==200)
        cookie=next(v for k,v in h.items() if k.lower()=='set-cookie');check('http_only_secure_strict',all(s in cookie for s in ['HttpOnly','Secure','SameSite=Strict']))
        cookies.append(cookie.split(';')[0])
    for cookie,expected in zip(cookies,[pa,pb]):
        code,x,h=call('data',cookie=cookie);check('own_read_isolated',code==200 and x['payload']==expected)
        check('private_no_store',any(k.lower()=='cache-control' and 'no-store' in v for k,v in h.items()))
    check('tenant_query_cannot_override_identity',call('data?account=B',cookie=cookies[0])[0]==400)
    check('forged_read_cookie_denied',call('data',cookie='__Host-sa_view=sa_r_'+'f'*64)[0]==401)
    changed=copy.deepcopy(pa);changed['history'][0]['decisions'][0]['action']='SELL'
    check('past_decision_cannot_be_overwritten',call('data','PUT',{'payload':changed,'revision':1},a['write_key'])[0]==409)
    changed=copy.deepcopy(pa);changed['history']=[]
    check('past_decision_cannot_be_deleted',call('data','PUT',{'payload':changed,'revision':1},a['write_key'])[0]==409)
    changed=copy.deepcopy(pa);changed['source_disclosure']='새 기록'
    check('stale_revision_rejected',call('data','PUT',{'payload':changed,'revision':0},a['write_key'])[0]==409)
    changed=copy.deepcopy(pa);changed['nh_app_key']='blocked'
    check('unallowlisted_credentials_rejected',call('data','PUT',{'payload':changed,'revision':1},a['write_key'])[0]==400)
    changed=copy.deepcopy(pa);changed['relations'][0]['account']='blocked'
    check('nested_unknown_fields_rejected',call('data','PUT',{'payload':changed,'revision':1},a['write_key'])[0]==400)
    changed=copy.deepcopy(pa);changed['source_disclosure']='<script>alert(1)</script>'
    check('script_payload_rejected',call('data','PUT',{'payload':changed,'revision':1},a['write_key'])[0]==400)
    from concurrent.futures import ThreadPoolExecutor
    pc=copy.deepcopy(pa);pc['source_disclosure']='동시 요청 A';pd=copy.deepcopy(pa);pd['source_disclosure']='동시 요청 B'
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda value:call('data','PUT',{'payload':value,'revision':0},c['write_key'])[0],[pc,pd]))
    check('concurrent_stale_write_rejected',sorted(results)==[200,409])
    check('other_account_unchanged_after_attacks',call('data',cookie=cookies[1])[1]['payload']==pb)
    check('logout_removes_cookie','Max-Age=0' in str(call('session','DELETE')[2]))
    private=HERE.parent/'private';private.mkdir(exist_ok=True)
    # Credentials are retained locally only for browser isolation checks.
    (private/'isolation_accounts.json').write_text(json.dumps(dict(server=BASE,accounts=accounts)),encoding='utf8')
    (HERE.parent/'artifacts').mkdir(exist_ok=True)
    report=dict(server=BASE,all_pass=all(x['passed'] for x in checks),checks=checks)
    (HERE.parent/'artifacts'/('personal_external.json' if BASE.startswith('https:') else 'personal_local.json')).write_text(json.dumps(report,indent=2),encoding='utf8')
    print(json.dumps(dict(all_pass=report['all_pass'],checks=len(checks))))

if __name__=='__main__':run()
