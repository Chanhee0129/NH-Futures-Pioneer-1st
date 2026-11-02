"""One-month read-only collection. No signal, LLM or execution engine is invoked.

Gamma indexed snapshots are explicitly NOT CLOB observations. A 403/451 circuit
survives restart and has no automatic reset. Raw NH charts never imply completed
bars when timestamp calibration has failed.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import shutil
import threading
import time
import yaml
from ..common import KST, CT, stamp, iso, digest, git_info, code_hash
from ..execution.nh_demo import NHBrokerDemo, ExecutionError, safe_data
from .http import PublicHTTP, ReadError
from .collection_store import Store, process_lock

MARKET_READS = frozenset({'token','bid-price','chart-minute','market-operations',
                          'product-detail','product-expiry'})
GAMMA_FIELDS = ('id','question','description','resolutionSource','conditionId','clobTokenIds',
                'outcomes','outcomePrices','active','closed','acceptingOrders','endDate',
                'updatedAt','bestBid','bestAsk','lastTradePrice','liquidity','volume','version')


def utcnow():
    return datetime.now(timezone.utc)


class MarketOnlyNH(NHBrokerDemo):
    def __init__(self, **kwargs):
        if kwargs.get('enable_demo_orders') or kwargs.get('environment', 'DEMO') != 'DEMO':
            raise ExecutionError('collection_is_read_only_demo')
        super().__init__(**kwargs)

    def _call(self, name, payload):
        if self.enabled or name not in MARKET_READS:
            raise ExecutionError('collection_endpoint_forbidden')
        return super()._call(name, payload)


def chart_request(symbol, at):
    day = stamp(at).astimezone(KST).strftime('%Y%m%d')
    previous = (stamp(at).astimezone(KST)-timedelta(days=1)).strftime('%Y%m%d')
    return {'exch_cd':'FCME','sym':symbol,'inq_strt_dt':previous,'inq_ed_dt':day,
            'strt_tm':'000000','ed_tm':'235959','req_qty':'25','dcnt':'1',
            'cidx_yn':'0','nxt_key':'99999999'}


def nh_window(at):
    kst, ct = stamp(at).astimezone(KST), stamp(at).astimezone(CT)
    # Announced DEMO 07:00-24:00 KST intersected with CME's regular session.
    # Holiday exceptions are not inferred; actual freshness is checked separately.
    if kst.hour < 7:
        return False
    if ct.weekday() == 5 or (ct.weekday() == 6 and ct.hour < 17):
        return False
    if ct.weekday() == 4 and ct.hour >= 16:
        return False
    return ct.hour != 16


def quote_quality(raw, symbol, at, stale_seconds=10):
    try:
        if raw.get('sym') != symbol or raw.get('exch_cd') not in ('CME','FCME'):
            return 'WRONG_INSTRUMENT', None
        observed = datetime.strptime(str(raw['biz_dt'])+str(raw['qt_rcv_tm']),
                                     '%Y%m%d%H%M%S').replace(tzinfo=KST)
        lag = (stamp(at)-stamp(observed)).total_seconds()
        bid, ask = float(raw['bid_pric_1']), float(raw['ask_pric_1'])
        if not all(math.isfinite(x) for x in (bid, ask)) or not 0 < bid <= ask:
            return 'INVALID_BOOK', iso(observed)
        if lag < -2:
            return 'FUTURE_PROVIDER_CLOCK', iso(observed)
        if lag > stale_seconds:
            return 'STALE_OR_DATE_SEMANTICS_UNVERIFIED', iso(observed)
        return 'FRESH_OBSERVED_KST_QUOTE', iso(observed)
    except (KeyError, ValueError, TypeError):
        return 'INVALID_QUOTE_SCHEMA', None


def identity(raw):
    return {k: raw.get(k) for k in ('id','question','description','resolutionSource',
                                   'conditionId','clobTokenIds','outcomes','version')}


def gamma_quality(raw, member):
    if digest(identity(raw)) != member['definition_hash']:
        return 'DEFINITION_CHANGED_QUARANTINED'
    if raw.get('active') is not True or raw.get('closed') is not False or raw.get('acceptingOrders') is not True:
        return 'CLOSED_OR_PAUSED'
    return 'INDEXED_METADATA_NOT_EXECUTABLE'


def load_settings(path):
    path = Path(path)
    settings = yaml.safe_load(path.read_text(encoding='utf-8-sig'))
    if settings['mode'] != 'READ_ONLY' or settings['clob_enabled'] is not False:
        raise ValueError('this_release_collects_NH_and_Gamma_only_CLOB_451_blocked')
    if settings['llm_enabled'] or settings['orders_enabled']:
        raise ValueError('orders_and_LLM_must_be_disabled')
    if settings['quote_interval_seconds'] < 5 or settings['gamma_interval_seconds'] < 60:
        raise ValueError('poll_interval_too_short')
    if settings['chart_interval_seconds'] < 10 or settings['min_free_bytes'] < 1024**3:
        raise ValueError('unsafe_collection_limits')
    if set(settings['contracts']) != {'MCLZ26','MCLF27'}:
        raise ValueError('unverified_contract')
    for symbol, metadata in settings['contracts'].items():
        if (metadata['nh_symbol']!=symbol or metadata['currency']!='USD' or
                (metadata['multiplier'],metadata['tick'],metadata['tick_value'])!=(100,.01,1)):
            raise ValueError('contract_spec_mismatch')
        stamp(metadata['stop_collect_at'])
    panel_path = path.parent/settings['panel_file']
    panel = json.loads(panel_path.read_text(encoding='utf-8'))
    if digest(panel) != settings['panel_hash'] or len({m['market_id'] for m in panel}) != len(panel):
        raise ValueError('panel_hash_or_identity_mismatch')
    stamp(settings['end_at'])
    return settings, panel


class Collector:
    def __init__(self, settings, panel, store, *, nh_factory=MarketOnlyNH, http=None, clock=utcnow):
        self.cfg, self.panel, self.store = settings, panel, store
        self.nh_factory, self.http, self.clock = nh_factory, http or PublicHTTP(), clock
        self.halt = threading.Event()
        self.threads = []
        self.last_quote = {}

    def health(self, stream, status, **extra):
        self.store.put(stream, {'status':status,'updated_at':iso(self.clock()), **extra})

    def error(self, stream, exc):
        # Transport strings may contain secrets. Persist class plus fixed reason only.
        self.health(stream, 'RETRY_BACKOFF', error_type=type(exc).__name__)

    def nh_sample(self, api, *, charts=False):
        at = self.clock()
        if not nh_window(at):
            self.health('NH', 'OUTSIDE_ANNOUNCED_DEMO_OR_REGULAR_CME_SESSION')
            return
        succeeded, failed, deferred = 0, 0, 0
        for symbol, metadata in self.cfg['contracts'].items():
            if stamp(at) >= stamp(metadata['stop_collect_at']):
                self.health(symbol, 'CONTRACT_COLLECTION_ENDED'); continue
            requests = [('bid-price', {'exch_cd':'FCME','sym':symbol})]
            if charts:
                requests.append(('chart-minute', chart_request(symbol, at)))
            for name, request in requests:
                retry_key='retry:'+symbol+':'+name
                retry=self.store.get(retry_key) or {}
                if retry and stamp(at)<stamp(retry['next_attempt_at']):
                    deferred+=1; continue
                try:
                    raw = api.read(name, request)
                except (ExecutionError, ValueError, KeyError, TypeError, OSError) as exc:
                    failed+=1
                    failures=retry.get('failures',0)+1
                    self.store.put(retry_key,{'failures':failures,
                        'next_attempt_at':iso(self.clock()+timedelta(seconds=min(300,5*2**min(failures,6))))})
                    self.error(symbol+':'+name,exc)
                    self.health(symbol,'READ_FAILED',api=name)
                    # A failed contract/chart must not starve the other contract or quotes.
                    continue
                succeeded+=1
                if retry:self.store.put(retry_key,None)
                received = stamp(api.last_received)
                if name == 'bid-price':
                    quality, observed = quote_quality(raw, symbol, received)
                else:
                    quality, observed = 'RAW_BAR_TIME_NOT_VERIFIED', None
                payload = {'request':request,'raw':safe_data(raw, api._secrets),
                           'provider_timestamp_interpretation':observed,
                           'data_kind':'REAL','source':'NH_DEMO_MARKET_READ',
                           'timestamp_scope':'OBSERVED_KST_QUOTES_ONLY; charts unverified',
                           'session_calendar':'REGULAR_ONLY_HOLIDAY_NOT_VERIFIED'}
                self.store.append(name, symbol, api.last_sent, received, payload, quality)
                if name == 'bid-price':
                    previous = self.last_quote.get(symbol) or self.store.get('last_quote:'+symbol)
                    if previous and (received-stamp(previous)).total_seconds() > 15:
                        self.store.append('collection_gap',symbol,received,received,
                            {'previous_receive':previous,'current_receive':iso(received),
                             'reason':'OBSERVATION_GAP_NO_BACKFILL_AS_REALTIME'})
                    self.last_quote[symbol] = iso(received)
                    self.store.put('last_quote:'+symbol,iso(received))
                    self.health(symbol, quality, received_at=iso(received))
        self.health('NH','READ_CYCLE_PARTIAL' if failed or deferred else 'READ_CYCLE_COMPLETED',
                    successful_requests=succeeded, failed_requests=failed, deferred_requests=deferred)

    def gamma_sample(self):
        for member in self.panel:
            if self.halt.is_set():
                return
            mid = member['market_id']
            # Once identity/status is invalid, preserve the frozen panel and quarantine it.
            blocked = self.store.get('quarantine:'+mid)
            if blocked:
                continue
            sent = self.clock()
            raw = self.http.get('https://gamma-api.polymarket.com/markets?id='+mid)
            received = self.clock()
            if not isinstance(raw,list) or len(raw)!=1 or str(raw[0].get('id'))!=mid:
                raise ReadError('gamma_market_identity_missing')
            raw = {k:raw[0].get(k) for k in GAMMA_FIELDS}
            quality = gamma_quality(raw, member)
            self.store.append('gamma_metadata',mid,sent,received,
                {'raw':raw,'data_kind':'REAL','source':'GAMMA_INDEXED_SNAPSHOT',
                 'provider_updated_at_is_quote_time':False,'clob_book':False,
                 'lead_lag_eligible':False},quality)
            if quality != 'INDEXED_METADATA_NOT_EXECUTABLE':
                self.store.put('quarantine:'+mid, {'reason':quality,'at':iso(received)})
        self.health('Gamma','METADATA_ONLY_CLOB_BLOCKED')

    def nh_loop(self):
        api, next_chart, failures = None, 0, 0
        while not self.halt.is_set():
            start = time.monotonic()
            try:
                if nh_window(self.clock()):
                    if api is None:
                        api=self.nh_factory(enable_demo_orders=False); api.connect()
                    charts = start >= next_chart
                    self.nh_sample(api, charts=charts)
                    if charts: next_chart=time.monotonic()+self.cfg['chart_interval_seconds']
                else:
                    self.health('NH','OUTSIDE_ANNOUNCED_DEMO_OR_REGULAR_CME_SESSION')
                failures=0
                delay=max(0,self.cfg['quote_interval_seconds']-(time.monotonic()-start))
            except (ExecutionError, ValueError, KeyError, TypeError, OSError) as exc:
                failures+=1; api=None; self.error('NH',exc)
                delay=min(300,5*2**min(failures,6))
            self.halt.wait(delay)

    def gamma_loop(self):
        failures=0
        while not self.halt.is_set():
            start=time.monotonic()
            try:
                if self.store.get('Gamma_circuit'):
                    self.health('Gamma','ACCESS_BLOCKED_MANUAL_REVIEW_REQUIRED'); return
                self.gamma_sample(); failures=0
                delay=max(1,self.cfg['gamma_interval_seconds']-(time.monotonic()-start))
            except (ReadError, ValueError, KeyError, TypeError, OSError) as exc:
                if isinstance(exc,ReadError) and any('public_http_'+str(c)+':' in str(exc) for c in (403,451)):
                    self.store.put('Gamma_circuit',{'status':'ACCESS_BLOCKED','at':iso(self.clock())})
                    self.health('Gamma','ACCESS_BLOCKED_MANUAL_REVIEW_REQUIRED'); return
                failures+=1; self.error('Gamma',exc); delay=min(900,60*2**min(failures,4))
            self.halt.wait(delay)

    def run(self, seconds=None):
        for fn in (self.nh_loop,self.gamma_loop):
            thread=threading.Thread(target=fn,name=fn.__name__,daemon=False)
            thread.start(); self.threads.append(thread)
        deadline=time.monotonic()+seconds if seconds is not None else float('inf')
        reason='END_AT_REACHED'
        try:
            while stamp(self.clock()) < stamp(self.cfg['end_at']) and time.monotonic()<deadline:
                if (self.store.root/'STOP').exists(): reason='STOP_REQUESTED';break
                if shutil.disk_usage(self.store.root).free < self.cfg['min_free_bytes']:
                    reason='LOW_DISK_STOPPED';break
                if not all(t.is_alive() for t in self.threads):
                    # A Gamma access circuit is expected; any other dead worker is a fault.
                    dead=[t.name for t in self.threads if not t.is_alive()]
                    if dead != ['gamma_loop'] or not self.store.get('Gamma_circuit'):
                        reason='WORKER_FAILED';break
                self.health('collector','RUNNING_PARTIAL',clob='BLOCKED_HTTP_451',
                            common_pair_data_eligible=False,orders=0,llm_calls=0)
                self.halt.wait(5)
            else:
                if time.monotonic()>=deadline: reason='BOUNDED_RUN_COMPLETE'
        finally:
            self.halt.set()
            for thread in self.threads: thread.join()
            self.health('collector',reason,orders=0,llm_calls=0)
        return reason


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('run','status','stop'))
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--config',type=Path)
    parser.add_argument('--seconds',type=float)
    args=parser.parse_args()
    args.root.mkdir(parents=True,exist_ok=True)
    if args.command=='stop':
        (args.root/'STOP').write_text('user requested collection stop',encoding='utf-8');return
    if args.command=='status':
        if not (args.root/'observations.sqlite').exists(): raise SystemExit('NOT_STARTED')
        store=Store(args.root)
        try:
            result=store.summary()
            heartbeat=result['state'].get('collector',{}).get('updated_at')
            result['heartbeat_age_seconds']=(utcnow()-stamp(heartbeat)).total_seconds() if heartbeat else None
            result['liveness_verified']=bool(heartbeat and result['heartbeat_age_seconds']<30 and
                result['state']['collector']['status']=='RUNNING_PARTIAL')
            print(json.dumps(result,ensure_ascii=False,indent=2))
        finally:store.close()
        return
    if not args.config: parser.error('--config is required for run')
    cfg,panel=load_settings(args.config)
    if stamp(utcnow())>=stamp(cfg['end_at']):raise SystemExit('COLLECTION_PERIOD_ENDED')
    if (args.root/'STOP').exists():raise SystemExit('STOP_FILE_PRESENT')
    with process_lock(args.root):
        store=Store(args.root)
        try:
            fixed=store.get('config_hash')
            if fixed and fixed!=digest(cfg):raise ValueError('existing_dataset_config_mismatch')
            store.put('config_hash',digest(cfg))
            store.put('CLOB',{'status':'BLOCKED_HTTP_451_CLOUDFLARE_1026',
                             'auto_retry':False,'route_changed':False})
            manifest={'started_at':iso(utcnow()),'mode':'READ_ONLY','data_kind':'REAL',
                      'git':git_info(),'code_hash':code_hash(),'config':cfg,'config_hash':digest(cfg),
                      'panel_hash':digest(panel),'orders_enabled':False,'llm_enabled':False,
                      'empirical_alpha':'NOT_VERIFIED','common_pair_dataset':'BLOCKED_CLOB_451'}
            store.start_run(manifest)
            reason=Collector(cfg,panel,store).run(args.seconds)
            print(json.dumps({'status':reason,'orders':0,'llm_calls':0}))
        finally:store.close()


if __name__=='__main__':
    main()
