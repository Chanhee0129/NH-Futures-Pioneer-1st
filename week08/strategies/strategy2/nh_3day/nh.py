"""Dedicated DEMO transport. Does not import or read any real-account configuration."""
import base64, gzip, re, time
import requests, yaml
from email.utils import parsedate_to_datetime
from .common import *

DEMO='https://apidemo.futures.co.kr'
READS={'deposit','open-interest','order-history','orderable-quantity','price','bid-price','chart-minute','product-detail','market-operations','product-expiry'}

def account_digest(value):
    value=str(value or '').strip()
    if not re.fullmatch(r'\d{12}',value) or set(value)=={'0'}:raise ValueError('INVALID_BROKER_ACCOUNT_IDENTIFIER')
    return hashlib.sha256(value.encode()).hexdigest()

def transport_verified():
    proof=read(PRIVATE/'transport_activation.json',{})
    return bool(proof.get('verified') and proof.get('scope')=='S' and proof.get('host')==DEMO
        and proof.get('entry_dates')==list(ENTRY_DATES) and proof.get('official_schema_verified')
        and proof.get('historical_demo_cancel_verified') and proof.get('offline_lifecycle_verified'))

def paper_credentials():
    p=Path(os.environ.get('NH_CONFIG_FILE', str(HOST/'.local/nh-config.yaml')))
    # Extract only the root paper block before YAML deserialization. No real keys loaded.
    lines=p.read_text(encoding='utf-8').splitlines();i=next(i for i,s in enumerate(lines) if s.startswith('paper:'))
    j=next((j for j in range(i+1,len(lines)) if lines[j] and not lines[j][0].isspace() and not lines[j].startswith('#')),len(lines))
    x=yaml.safe_load('\n'.join(lines[i:j]))['paper']['overseas']
    return x['app_key'],x['app_secret']

class Broker:
    def __init__(self,allow_orders=False,host=DEMO):
        if host!=DEMO:raise ValueError('NON_DEMO_HOST_BLOCKED')
        self.host=host;self.allow_orders=allow_orders;self.session=requests.Session();self.session.trust_env=False
        self.token=None;self.last=0.;self.calls=[];self.scope=None;self.binding=None;self.clock_skew=None;self.key_hash=None
    def _post(self,path,body,form=False):
        if not path.startswith('/trade/v1/overseas/') and path!='/auth-service/v1/token':raise ValueError('PATH_BLOCKED')
        time.sleep(max(0,.3-(time.monotonic()-self.last)));self.last=time.monotonic();sent=now()
        r=self.session.post(self.host+path,data=body if form else None,json=None if form else body,
            headers={'Authorization':'Bearer '+self.token} if self.token else {},timeout=(5,12),allow_redirects=False)
        received=now()
        self.calls.append(dict(path=path,sent_at=iso(sent),received_at=iso(received),http_status=r.status_code))
        if r.headers.get('Date'):
            self.calls[-1]['server_date']=r.headers['Date']
            self.clock_skew=abs(((sent+(received-sent)/2)-parsedate_to_datetime(r.headers['Date'])).total_seconds())
        if r.status_code!=200:
            if r.status_code in (401,403):self.token=None;self.allow_orders=False
            raise RuntimeError('NH_HTTP_'+str(r.status_code))
        d=r.json()
        if d.get('errorCode'):raise RuntimeError('NH_'+str(d['errorCode']))
        return d
    def authenticate(self):
        key,secret=paper_credentials();self.key_hash=hashlib.sha256(key.encode()).hexdigest()
        d=self._post('/auth-service/v1/token',dict(grant_type='client_credentials',appkey=key,appsecret=secret),True)
        self.token=d.get('access_token');self.scope=d.get('scopes')
        if not self.token or self.scope not in ('S',['S']):raise RuntimeError('DEMO_SCOPE_NOT_CONFIRMED')
        claimkeys=[]
        try:
            payload=self.token.split('.')[1];claims=json.loads(base64.urlsafe_b64decode(payload+'='*((4-len(payload)%4)%4)));claimkeys=list(claims)
        except (ValueError,IndexError,UnicodeError):pass
        self.binding=dict(scope='S',credential_hash=self.key_hash,account_hash=None,account_identity_verified=False,
            reason='ACCOUNT_BINDING_NOT_PROVISIONED',token_claim_keys=claimkeys)
        self.last_deposit=self.read('deposit',dict(cur_cd='USD',cvs_div='1'))
        self.verify_account(self.last_deposit)
        return self.binding

    def verify_account(self,deposit):
        self.binding['account_identity_verified']=False
        h=account_digest(deposit.get('ac_no'));self.binding['account_hash']=h
        pin=read(PRIVATE/'account_binding.json',{})
        ok=bool(pin.get('source_verified') and pin.get('host')==DEMO and pin.get('scope')=='S'
            and pin.get('configuration_scope')=='paper.overseas' and pin.get('credential_hash')==self.key_hash
            and pin.get('account_hash')==h and self.scope in ('S',['S']))
        self.binding.update(account_identity_verified=ok,reason='PINNED_DEPOSIT_ACCOUNT_MATCH' if ok else 'ACCOUNT_PIN_MISSING_OR_MISMATCH')
        self.account_verified_at=now() if ok else None
        return ok
    def read(self,endpoint,body):
        if endpoint not in READS:raise ValueError('READ_ALLOWLIST_BLOCKED')
        return self._post('/trade/v1/overseas/'+endpoint,body)
    def pages(self,endpoint,body):
        out=[];cursor='';seen=set()
        for _ in range(20):
            x=self.read(endpoint,dict(body,nxt_key=cursor));out.extend(x.get('Occurs1',[]));cursor=x.get('nxt_key','').strip()
            if not cursor or not x.get('Occurs1'):return out
            if cursor in seen:raise RuntimeError('NH_PAGINATION_LOOP')
            seen.add(cursor)
        raise RuntimeError('NH_PAGINATION_INCOMPLETE')
    def reconcile(self):
        dep=self.read('deposit',dict(cur_cd='USD',cvs_div='1'))
        if not self.verify_account(dep):raise RuntimeError('ACCOUNT_PIN_MISSING_OR_MISMATCH')
        positions=self.pages('open-interest',{})
        orders=self.pages('order-history',dict(inq_div='0',trd_div_cd='0'))
        for row in positions+orders:
            if not row.get('occurs1_ac_no') or account_digest(row['occurs1_ac_no'])!=self.binding['account_hash']:
                self.binding['account_identity_verified']=False;raise RuntimeError('BROKER_ROW_ACCOUNT_MISMATCH')
        return dict(deposit=dep,positions=positions,orders=orders,received_at=iso())
    def quote(self,symbol):
        q=self.read('bid-price',dict(exch_cd='FCME',sym=symbol))
        q['_received_at']=iso();q['_server_date']=self.calls[-1].get('server_date')
        try:observe_quote_clock(symbol,q,dt(q['_received_at']))
        except (ValueError,TypeError,KeyError):pass
        return q
    def orderable(self,symbol,price):return self.read('orderable-quantity',dict(sym=symbol,glb_ord_tp_cd='2',ord_pric=str(price),stop_pric=''))
    def send(self,intent,now_):
        if not self.allow_orders or self.scope not in ('S',['S']) or not (self.binding or {}).get('account_identity_verified'):raise RuntimeError('ORDER_ACTIVATION_BLOCKED')
        if not transport_verified():raise RuntimeError('TRANSPORT_POLICY_UNVERIFIED')
        if not now_-timedelta(seconds=2)<=now()<=now_+timedelta(seconds=2):raise RuntimeError('MOCK_TIME_CANNOT_AUTHORIZE_REAL_TRANSPORT')
        action=intent['kind']
        if action=='ENTRY' and intent.get('strategy')!=EXECUTION_STRATEGY:raise RuntimeError('NON_GLOBAL_STRATEGY_BLOCKED')
        day=str(now_.astimezone(KST).date());clock=now_.astimezone(KST).time().isoformat()
        if action=='ENTRY' and (day not in ENTRY_DATES or not '08:35:00'<=clock<'08:36:00' or (RUN/'STOP_NEW_ENTRIES').exists()):raise RuntimeError('ENTRY_DATE_OR_DEADLINE_BLOCKED')
        if action not in ('ENTRY','EXIT','CANCEL') or intent['asset'] not in ASSETS or intent['quantity']!=1:raise RuntimeError('ORDER_SCOPE_BLOCKED')
        if not re.fullmatch(intent['asset']+r'[HMUZ]\d{2}',str(intent.get('contract',''))):raise RuntimeError('ORDER_CONTRACT_PRODUCT_MISMATCH')
        if action=='ENTRY' and intent['contract']!=contract(intent['asset'],day):raise RuntimeError('ENTRY_CONTRACT_MISMATCH')
        if action in ('EXIT','CANCEL') and not intent.get('owned_order_confirmed'):raise RuntimeError('OWNERSHIP_REQUIRED')
        if action=='EXIT' and day<'2026-12-08':raise RuntimeError('EXIT_BEFORE_ALLOWED_DATE')
        # Identity is checked against the exact pinned broker account immediately
        # before every order/cancellation; never inferred from balance or JWT user IDs.
        dep=self.read('deposit',dict(cur_cd='USD',cvs_div='1'))
        if not self.verify_account(dep):raise RuntimeError('ACCOUNT_CHANGED_BEFORE_TRANSMIT')
        if action=='ENTRY' and not '08:35:00'<=now().astimezone(KST).strftime('%H:%M:%S')<'08:36:00':raise RuntimeError('ENTRY_DEADLINE_DURING_RECHECK')
        if action!='CANCEL' and not session_open(now()):raise RuntimeError('SESSION_CLOSED')
        if action!='CANCEL':
            q=self.quote(intent['contract']);received=now();p=quote_price(q,intent['contract'],intent['direction'],received,received)
            if p!=D(intent['price']):raise RuntimeError('QUOTE_CHANGED_BEFORE_TRANSMIT_NO_CHASE')
        b=dict(qt_div_cd='3' if action=='CANCEL' else '1',sym=intent['contract'],trd_div_cd='1' if intent['direction']==1 else '2',
            glb_ord_tp_cd='2',ord_qty='1',ord_pric=intent['price'],stop_pric='',org_ord_no=intent.get('broker_id','0'))
        return self._post('/trade/v1/overseas/order',b)

def quote_timestamp(raw,t):
    rawtime=str(raw.get('qt_rcv_tm','')).zfill(6)
    if len(rawtime)!=6 or not rawtime.isdigit():raise ValueError('QUOTE_CLOCK_MISSING')
    qt=at(str(t.astimezone(KST).date()),rawtime[:2]+':'+rawtime[2:4]+':'+rawtime[4:])
    if not 0<=(t-qt).total_seconds()<=5:raise ValueError('STALE_EXCHANGE_QUOTE')
    return qt

def observe_quote_clock(symbol,raw,received):
    """Two advancing in-session samples, checked against KST and HTTP UTC Date."""
    if not session_open(received):raise ValueError('SESSION_CLOSED')
    if raw.get('sym')!=symbol:raise ValueError('QUOTE_SYMBOL_MISMATCH')
    qt=quote_timestamp(raw,received)
    server=parsedate_to_datetime(raw.get('_server_date',''))
    if abs((received-server).total_seconds())>2:raise ValueError('HTTP_CLOCK_SKEW')
    if str(raw.get('biz_dt','')).strip()!=received.astimezone(KST).strftime('%Y%m%d'):raise ValueError('QUOTE_TRADE_DATE_UNVERIFIED')
    path=PRIVATE/'quote_clock_verification.json';proof=read(path,{});products=proof.get('products',{});old=products.get(symbol,{})
    advancing=bool(old.get('first_quote_at') and old.get('date')==str(received.astimezone(KST).date())
        and qt>dt(old['first_quote_at']) and 1<=(received-dt(old['first_received_at'])).total_seconds()<=180)
    if not old or old.get('date')!=str(received.astimezone(KST).date()) or (received-dt(old.get('first_received_at',iso(received)))).total_seconds()>180:
        old=dict(date=str(received.astimezone(KST).date()),first_quote_at=iso(qt),first_received_at=iso(received))
    old.update(KST_verified=advancing or bool(old.get('KST_verified')),last_verified_at=iso(received),last_quote_at=iso(qt),method='advancing_HHMMSS_plus_trade_date_plus_HTTP_UTC')
    products[symbol]=old;write(path,dict(products=products))
    return old

def quote_price(raw,symbol,direction,t,received_at):
    if raw.get('sym')!=symbol:raise ValueError('QUOTE_SYMBOL_MISMATCH')
    if (t-received_at).total_seconds()>5 or received_at>t:raise ValueError('STALE_RECEIVED_QUOTE')
    verified=read(PRIVATE/'quote_clock_verification.json',{})
    checked=verified.get('products',{}).get(symbol,{})
    if not (checked.get('KST_verified') and checked.get('date')==str(t.astimezone(KST).date())
            and 0<=(t-dt(checked.get('last_verified_at'))).total_seconds()<=180):raise ValueError('QUOTE_CLOCK_TIMEZONE_UNVERIFIED')
    quote_timestamp(raw,t)
    ask,bid=D(str(raw['ask_pric_1'])),D(str(raw['bid_pric_1']))
    if not 0<bid<=ask:raise ValueError('INVALID_QUOTE')
    p=ask if direction==1 else bid;q=D(str(raw['ask_qty_1'] if direction==1 else raw['bid_qty_1']))
    if q<1:raise ValueError('DEPTH_BELOW_ONE')
    asset='MES' if symbol.startswith('MES') else 'ZT';tick=D(ASSETS[asset]['tick'])
    if p%tick:raise ValueError('OFF_TICK')
    if ask-bid>tick*4:raise ValueError('SPREAD_OVER_FOUR_TICKS')
    return p

def master():
    r=requests.get('https://apidev.futures.co.kr/guide/master/cme_fut.mst.gz',timeout=(8,20),allow_redirects=False);r.raise_for_status()
    p=PRIVATE/'cme_fut.mst.gz';p.write_bytes(r.content);raw=gzip.decompress(r.content)
    try:text=raw.decode('utf-8-sig')
    except UnicodeDecodeError:text=raw.decode('cp949')
    out=[]
    for line in text.splitlines():
        v=line.split(';')
        if len(v)>18 and v[14].strip() in ASSETS:
            out.append(dict(symbol=v[0].strip(),vendor_symbol=v[1].strip(),exchange=v[2].strip(),asset=v[14].strip(),month=v[15].strip(),tick=v[10].strip(),tick_value=v[18].strip(),fields=v))
    write(PRIVATE/'master.json',dict(at=iso(),sha256=sha(p),contracts=out));return out

def preflight(broker=None):
    b=broker or Broker();audit=dict(at=iso(),mode='OBSERVE_ONLY',orders_sent=0,host=DEMO,blockers=[],products={})
    try:
        binding=b.authenticate() if not b.token else b.binding
        audit['authentication']='PASS';audit['scope']='S';audit['binding']=binding
        if not binding['account_identity_verified']:raise RuntimeError(binding['reason'])
        state=b.reconcile();write(PRIVATE/'latest_account.json',state)
        dep=state['deposit'];audit['account']={k:dep.get(k) for k in ['cur_cd','dps_tot_amt','ord_psb_amt','init_mrgn','mtn_mrgn','pl_amt','cls_pl_amt']}
        audit['positions_count']=len(state['positions']);audit['orders_count']=len(state['orders'])
        audit['transport_verified']=transport_verified()
        if not audit['transport_verified']:audit['blockers'].append('TRANSPORT_SPEC_AND_LIFECYCLE_UNVERIFIED')
        contracts=master()
        from .sources import mapping_audit
        metadata=read(PRIVATE/'fed_contract_evidence.json',{}).get('markets',{})
        for asset in ASSETS:
            symbol=contract(asset,str(now().astimezone(KST).date()))
            if str(now().astimezone(KST).date())>=EXIT_DATE:
                symbol=Store().positions().get(asset,{}).get('contract',symbol)
            prod=dict(symbol=symbol,eligible=False,blockers=[],session_open=session_open(now()),fresh_quote_verified=False,master_match=False,specs=[])
            audit['products'][asset]=prod
            try:
                m=next((x for x in contracts if x['symbol']==symbol and x['asset']==asset and x['exchange']=='FCME'),None)
                prod['master_match']=bool(m and D(m['tick'])==D(ASSETS[asset]['tick']) and D(m['tick_value'])==D(ASSETS[asset]['tick'])*D(ASSETS[asset]['multiplier']))
                if not prod['master_match']:raise ValueError('MASTER_SPEC_MISMATCH')
                prod.update(tick=m['tick'],tick_value=m['tick_value'])
                q=b.quote(symbol);received=now();prod.update(quote_response=q.get('sym')==symbol,quote_time=q.get('qt_rcv_tm'))
                write(PRIVATE/(symbol+'_quote.json'),dict(received_at=iso(received),response=q))
                if prod['session_open']:
                    observe_quote_clock(symbol,q,received);time.sleep(1.1)
                    q=b.quote(symbol);received=now();observe_quote_clock(symbol,q,received)
                    quote_price(q,symbol,1,received,received);quote_price(q,symbol,-1,received,received)
                    prod['fresh_quote_verified']=True
                else:prod['blockers'].append('SESSION_CLOSED_AUTO_RECHECK_0815')
                price=q.get('ask_pric_1') or q.get('last_pric');capacity=b.orderable(symbol,price) if price else {}
                prod['capacity']={k:capacity.get(k) for k in ['cur_cd','new_buy_ord_psb_qty','new_sel_ord_psb_qty','ord_psb_amt']}
                if capacity.get('cur_cd')!='USD' or max(D(capacity.get('new_buy_ord_psb_qty','0')),D(capacity.get('new_sel_ord_psb_qty','0')))<1:prod['blockers'].append('CAPACITY_BELOW_ONE')
                product=b.read('product-detail',dict(nxt_key='',fut_opt_div_cd='F',prd_grp_cd='',exch_cd='',cur_cd='USD',sett_cd='',prd_cd='1',prd_nm=''))
                specs=[x for x in product.get('Occurs1',[]) if x.get('occurs1_prd_cd')==asset and x.get('occurs1_cur_cd')=='USD']
                prod['specs']=specs
                if len(specs)!=1 or D(specs[0].get('occurs1_ctr_mrgn_amt','0'))<=0:prod['blockers'].append('LIVE_MARGIN_UNVERIFIED')
                elif D(specs[0]['occurs1_ctr_mrgn_amt'])>D(dep['ord_psb_amt']):prod['blockers'].append('INSUFFICIENT_MARGIN')
                if asset=='ZT' and not mapping_audit(metadata.get('KXFEDDECISION-26DEC-H26',{}))['verified']:prod['blockers'].append('FED_BUCKET_UNVERIFIED')
                if b.clock_skew is None or b.clock_skew>2:prod['blockers'].append('CLOCK_SKEW')
            except Exception as e:
                prod['blockers'].append(str(e) if isinstance(e,ValueError) else type(e).__name__)
            prod['eligible']=not prod['blockers'] and prod['master_match'] and prod['fresh_quote_verified'] and audit['transport_verified']
            prod['status']='PASS' if prod['eligible'] else 'AUTO_RECHECK_PENDING'
            audit['blockers'].extend(asset+':'+x for x in prod['blockers'])
        audit['clock_skew_seconds']=b.clock_skew
        b.allow_orders=bool(binding['account_identity_verified'] and audit['transport_verified'])
        audit['mode']='DEMO_CONDITIONAL_READY' if any(x['eligible'] for x in audit['products'].values()) else 'AUTO_RECHECK_PENDING'
    except Exception as e:
        b.allow_orders=False;audit['error']=type(e).__name__+(':'+str(e) if isinstance(e,RuntimeError) else '')
        audit['blockers'].append('ACCOUNT_OR_COMMON_PREFLIGHT_FAILED')
    audit['at']=iso();audit['calls']=b.calls[-30:]
    write(RUN/'nh_preflight.json',audit);write(OUT/'ACTIVATION_READONLY_AUDIT.json',audit)
    Store().event('PREFLIGHT',status=audit['mode'],blockers=audit['blockers'],products={a:x['eligible'] for a,x in audit['products'].items()})
    return audit

if __name__=='__main__':
    x=preflight();print(canonical({k:x.get(k) for k in ['authentication','scope','mode','orders_sent','positions_count','orders_count','blockers','error']}))
