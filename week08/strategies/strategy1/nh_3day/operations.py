"""Independent read-only jobs. No job in this module can transmit an order."""
from concurrent.futures import ThreadPoolExecutor
from .common import *
from .nh import Broker,preflight

class ReadOnlyBroker(Broker):
    def send(self,*a,**k):raise RuntimeError('READ_ONLY_JOB_ORDER_FORBIDDEN')
    def _post(self,path,*a,**k):
        if path.endswith('/order'):raise RuntimeError('READ_ONLY_JOB_ORDER_FORBIDDEN')
        return super()._post(path,*a,**k)

class Jobs:
    def __init__(self,store):
        self.store=store;self.pool=ThreadPoolExecutor(max_workers=4,thread_name_prefix='nh-readonly');self.jobs={};self.started={}
    def start(self,key,fn,interval=60):
        previous=self.jobs.get(key)
        if previous and not previous.done():return False
        if time.monotonic()-self.started.get(key,-1e20)<interval:return False
        if previous:
            try:previous.result()
            except Exception as e:self.store.event('BACKGROUND_FAILED',job=key,reason=type(e).__name__)
        self.started[key]=time.monotonic();self.jobs[key]=self.pool.submit(fn);return True
    def status(self):return {k:dict(running=not f.done(),age_seconds=round(time.monotonic()-self.started[k],1)) for k,f in self.jobs.items()}

def refresh_preflight():
    from .sources import refresh_contract_verification
    # Economic metadata retrieval runs off the account owner path too.
    refresh_contract_verification()
    return preflight(ReadOnlyBroker(False))

def refresh_bars(day):
    from .virtual import acquire
    b=ReadOnlyBroker(False);b.authenticate();acquire(b,day)

def precheck(day=None):
    import urllib.request
    day=day or str(now().astimezone(KST).date());s=Store();result=dict(at=iso(),date=day,order_transport='DISABLED',checks={})
    try:
        p=refresh_preflight();result['checks']['nh']=p.get('authentication')=='PASS' and p.get('scope')=='S' and p.get('binding',{}).get('account_identity_verified',False)
        result['checks']['products']={a:bool(p.get('products',{}).get(a,{}).get('eligible')) for a in ASSETS}
        result['checks']['clock']=p.get('clock_skew_seconds') is not None and p['clock_skew_seconds']<=2
        result['positions_count']=p.get('positions_count');result['orders_count']=p.get('orders_count')
        from .execution import Engine
        snap=read(PRIVATE/'latest_account.json',{})
        result['checks']['account_consistent']=bool(snap and Engine(s,None).account_consistent(snap))
        result['checks']['no_pending_orders']=bool(snap and not any(D(str(o.get('occurs1_ord_rem_qty','0')))>0 for o in snap['orders']))
        from .sources import public_get
        public_get('/exchange/status');result['checks']['kalshi']=True
    except Exception as e:result['failure']=type(e).__name__
    try:
        with urllib.request.urlopen('http://127.0.0.1:8807/health',timeout=5) as response:result['checks']['web']=json.load(response).get('ok') is True
    except Exception as e:result['checks']['web']=False
    h=s.get('heartbeat',{});result['checks']['worker']=bool(h.get('at') and 0<=(now()-dt(h['at'])).total_seconds()<=30)
    tasks=read(OUT/'SCHEDULE_VERIFICATION.json',{});result['scheduler_evidence']=tasks
    # Actual scheduler status is collected by the explicit scheduled PowerShell precheck.
    scheduler=read(RUN/'scheduler_health.json',{})
    result['checks']['scheduler']=bool(scheduler.get('at') and 0<=(now()-dt(scheduler['at'])).total_seconds()<=120 and scheduler.get('ready'))
    result['status']='CHECKS_PASS_CAPTURE_PENDING' if all(result['checks'].get(k) is True for k in ('nh','clock','kalshi','web','worker','scheduler','account_consistent','no_pending_orders')) and all(result['checks'].get('products',{}).values()) else 'NOT_READY'
    write(RUN/'prechecks'/(day+'.json'),result);s.set('operational_precheck',result);s.event('SYSTEM_PRECHECK',date=day,status=result['status'])
    from .capture import capture
    c=capture('0820_precheck',day)
    result['checks']['capture']=c.get('status')=='SAVED'
    result['status']='READY' if result['status']=='CHECKS_PASS_CAPTURE_PENDING' and result['checks']['capture'] else 'NOT_READY'
    write(RUN/'prechecks'/(day+'.json'),result);s.set('operational_precheck',result)
    return result
