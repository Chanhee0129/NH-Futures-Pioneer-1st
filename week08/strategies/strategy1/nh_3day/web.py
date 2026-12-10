"""Loopback, authenticated READ-ONLY web. No order module import or write routes."""
import sys,io,secrets,hmac
from .common import *
sys.path.insert(0,str(RUN/'vendor'))
from fastapi import FastAPI,Request
from fastapi.responses import FileResponse,JSONResponse,Response
from fastapi.staticfiles import StaticFiles

app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
WEB=ROOT/'web';tokenfile=PRIVATE/'web_session.json'
if not tokenfile.exists():write(tokenfile,dict(token=secrets.token_hex(32)))
TOKEN=read(tokenfile)['token'];PORT=read(ROOT/'protocol.json',{}).get('port',8807)

@app.middleware('http')
async def guard(request,call_next):
    host=request.headers.get('host','')
    if host not in {f'localhost:{PORT}',f'127.0.0.1:{PORT}'}:return Response(status_code=403)
    origin=request.headers.get('origin')
    if origin and origin not in {f'http://localhost:{PORT}',f'http://127.0.0.1:{PORT}'}:return Response(status_code=403)
    if request.method not in ('GET','HEAD'):return Response(status_code=405)
    if request.url.path.startswith('/api/') and not hmac.compare_digest(request.cookies.get('nh3day',''),TOKEN):return Response(status_code=401)
    resp=await call_next(request)
    if request.url.path=='/':resp.set_cookie('nh3day',TOKEN,httponly=True,samesite='strict')
    resp.headers['Cache-Control']='no-store';resp.headers['X-Content-Type-Options']='nosniff';resp.headers['X-Frame-Options']='DENY';resp.headers['Referrer-Policy']='no-referrer'
    resp.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
    return resp

app.mount('/static',StaticFiles(directory=WEB),name='static')
@app.get('/')
def index():return FileResponse(WEB/'index.html')
@app.get('/health')
def health():return dict(ok=True,read_only=True,server_time=iso())

def next_action():
    tasks=[]
    for day in ENTRY_DATES:
        for clock,label in [('08:20:00','시스템·계좌·시세·웹·캡처 사전 점검'),('08:30:00','Kalshi 판단 및 PNG 저장'),('08:35:00','청산 대조·신규 주문 기회')]:tasks.append((at(day,clock),label))
    tasks.append((at('2026-12-09','08:30:00'),'기존 MES·ZT 청산 우선 + 전략 판단 병행'))
    tasks.append((at(EXIT_DATE,'08:35:00'),'최종 청산 전용·PNG·결과 보고'))
    future=[x for x in tasks if x[0]>now()]
    return dict(at=iso(min(future)[0]),label=min(future)[1]) if future else dict(at=None,label='신규 진입 기간 종료 / 잔여 청산 대조')

def snapshot(day):
    store=Store();pre=read(RUN/'nh_preflight.json',{});heartbeat=store.get('heartbeat',{});signal=read(RUN/'latest_signals'/f'{day}.json') or read(RUN/'signals'/f'{day}.json')
    replay=read(OUT/'replay'/f'{day}.json') if day<'2026-12-07' else None
    x=signal or replay or dict(date=day,decisions=[],relations=[],decision_hash=None)
    mode='과거 재생 · 주문 없음' if replay else 'NH 모의 · 관찰 전용' if not pre.get('binding',{}).get('account_identity_verified') else 'NH 모의 · 상품별 조건부 주문' if pre.get('mode')=='DEMO_CONDITIONAL_READY' else 'NH 모의 · 장중 자동 재검증 대기'
    ranks=read(ROOT/'frozen/ranks.json',[]);hist=rows(OUT/'P1_HISTORY.csv') if (OUT/'P1_HISTORY.csv').exists() else []
    for p in (RUN/'signals').glob('*.json'):hist.extend(read(p).get('observations',[]))
    # Only derived fields. Never serialize raw account responses, JWT, order IDs or raw bars.
    account={k:(str(D(v)) if v is not None else None) for k,v in pre.get('account',{}).items() if k!='cur_cd'}
    events=[e for e in store.events() if not e.get('date') or e.get('date')==day]
    positions={k:{x:p.get(x) for x in ['contract','direction','quantity','price','entry_time','next_exit']} for k,p in store.positions().items()}
    age=(now()-dt(heartbeat['at'])).total_seconds() if heartbeat.get('at') else None
    attempts=[read(p) for p in sorted((RUN/'signal_attempts'/day).glob('*.json'))]
    broker_state=store.get('broker_account',{})
    broker_age=(now()-dt(broker_state['at'])).total_seconds() if broker_state.get('at') else None
    return dict(operational_precheck=store.get('operational_precheck'),broker_state=broker_state,broker_state_stale=broker_age is None or broker_age>30,entry_halt=read(RUN/'entry_halts'/(day+'.json')),order_intents=[{k:i.get(k) for k in ['date','asset','contract','kind','direction','quantity','price','state','submitted_at']} for i in store.intents() if i['date']==day],retry_history=[{k:x.get(k) for k in ['cutoff','completed_at','decisions','conflict_resolution','candle_audit']} for x in attempts],entry_policy=read(ROOT/'protocol.json').get('flexible_entry',{}),server_time=iso(),sequence=max([e['seq'] for e in events],default=0),mode=mode,day=day,signal=x,ranks=ranks,
        history=hist,positions=positions,account=account,account_at=pre.get('at'),blockers=pre.get('blockers',[]),products=pre.get('products',{}),
        next=next_action(),heartbeat=heartbeat,worker_stale=age is None or age>60,worker_age_seconds=age,events=events[-150:],
        reviews={a:read(RUN/'reviews'/f'{day}_{a}.json',{}) for a in ASSETS},
        ledger=read(OUT/'HISTORICAL_THEORY_LEDGERS.json',[]) if replay else read(RUN/'virtual_ledgers.json',[]),
        schedules=read(OUT/'SCHEDULE_VERIFICATION.json',{}),contract_audit=read(RUN/'contract_audit.json',{}))

@app.get('/api/state')
def state(date:str='2026-12-07',capture:str|None=None):
    if not re.fullmatch(r'2026-\d\d-\d\d',date):return JSONResponse({'error':'date'},400)
    if capture:
        if not re.fullmatch(r'[0-9a-f]{24}',capture):return JSONResponse({'error':'capture'},400)
        x=read(RUN/'snapshots'/(capture+'.json'))
        return x if x else JSONResponse({'error':'missing snapshot'},404)
    return snapshot(date)

@app.get('/api/backtest')
def backtest(date:str|None=None):
    candidates=[ROOT.parent/'week07',HOST/'.claude/worktrees/week07-event-to-alpha/week07'];w=next((p for p in candidates if (p/'results/performance.csv').exists()),None)
    if not w:return dict(status='SOURCE_UNAVAILABLE',performance=[],daily=[])
    return dict(status='PRESERVED',performance=rows(w/'results/performance.csv'),daily=[r for r in rows(w/'results/signal_ledger.csv') if not date or r.get('date')==date],source_sha256=sha(w/'results/signal_ledger.csv'))

@app.get('/api/export/{name}')
def download(name:str):
    allow={'decisions':OUT/'FIVE_DAY_REFERENCE_REPLAY.csv','ranks':OUT/'FROZEN_RANKS.csv','virtual':RUN/'virtual_ledgers.csv','p1':OUT/'P1_HISTORY.csv'}
    if name=='events':
        records=Store().events();fields=['seq','at','date','asset','kind','status','reason'];f=io.StringIO();w=csv.DictWriter(f,fields,extrasaction='ignore');w.writeheader()
        for r in records:w.writerow({k:(' '+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v) for k,v in r.items()})
        return Response('\ufeff'+f.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename=events.csv'})
    if name not in allow or not allow[name].exists():return Response(status_code=404)
    return FileResponse(allow[name],media_type='text/csv',filename=name+'.csv')

if __name__=='__main__':
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=PORT,access_log=False,log_level='warning')
