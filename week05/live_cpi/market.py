"""One read-only multiplexed FA/FB socket; timestamps and incomplete minutes stay explicit."""
import asyncio
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timedelta
import json
import logging
from pathlib import Path
import threading
import time
from urllib.parse import urlencode
import websockets
from week05.collect_data import DemoClient, chart_body, response_rows
from week05.models import Bar, Quote, KST, instant, finite
from week05.live_cpi.sources import RELEASE, now, append, write_json, canonical

SYMBOLS=('M6BZ26','6BZ26')


def source_time(body, received):
    received=instant(received); tm=str(body['ko_exec_tm']).zfill(6)
    if body.get('ko_trd_dt'):
        value=datetime.strptime(str(body['ko_trd_dt'])+tm,'%Y%m%d%H%M%S').replace(tzinfo=KST)
        return instant(value),'NH_ko_trd_dt_ko_exec_tm'
    value=datetime.strptime(received.astimezone(KST).strftime('%Y%m%d')+tm,'%Y%m%d%H%M%S').replace(tzinfo=KST)
    return instant(min((value+timedelta(days=i) for i in (-1,0,1)),key=lambda x:abs((received-x).total_seconds()))),'NH_time_only_nearest_KST_day'


class TickBook:
    def __init__(self, root):
        self.root=Path(root); self.connected_since=None; self.quotes={}; self.last={}; self.cumulative={}
        self.counts=Counter(); self.minutes={}; self.bars={}; self.invalid=set(); self.closed=set()
        self.latest_source={}; self.last_message=None;self.last_wire_at=None;self.rest_seen={};self.rest_invalid=set()
        # Restore only finalized records; quotes are never carried across a disconnect.
        path=self.root/'runtime'/'completed_bars.jsonl'
        if path.exists():
            for line in path.read_text(encoding='utf-8').splitlines():
                row=json.loads(line);bar=Bar(**row);key=(bar.symbol,bar.start)
                if key in self.bars and self.bars[key]!=bar:raise ValueError('CONFLICTING_PERSISTED_BARS')
                self.bars[key]=bar;self.closed.add(key)
        path=self.root/'runtime'/'rest_completed_bars.jsonl'
        if path.exists():
            for line in path.read_text(encoding='utf-8').splitlines():
                bar=Bar(**json.loads(line));key=(bar.symbol,bar.start);self.rest_seen[key]=bar
                if bar.label_verified:self.bars[key]=bar
        path=self.root/'runtime'/'invalidated_bars.jsonl'
        if path.exists():
            for line in path.read_text(encoding='utf-8').splitlines():
                row=json.loads(line);key=(row['symbol'],instant(row['start']));self.invalid.add(key)
                if key not in self.rest_seen or not self.rest_seen[key].label_verified:self.bars.pop(key,None)
        path=self.root/'runtime'/'invalidated_rest_bars.jsonl'
        if path.exists():
            for line in path.read_text(encoding='utf-8').splitlines():
                row=json.loads(line);key=(row['symbol'],instant(row['start']));self.rest_invalid.add(key);self.bars.pop(key,None)

    def accept_rest(self, rows):
        """REST can independently recover a trade-feed gap, but conflicting REST versions fail."""
        for bar in rows:
            key=(bar.symbol,bar.start);old=self.rest_seen.get(key)
            if old:
                if any(getattr(old,k)!=getattr(bar,k) for k in ('open','high','low','close','volume')):
                    self.rest_invalid.add(key);self.bars.pop(key,None);self.counts['conflicting_rest_bars']+=1
                    append(self.root/'runtime'/'invalidated_rest_bars.jsonl',{'symbol':bar.symbol,'start':bar.start.isoformat()})
                    append(self.root/'runtime'/'minute_quality.jsonl',{'symbol':bar.symbol,'start':bar.start.isoformat(),'status':'CONFLICTING_REST_VERSIONS'})
                continue
            self.rest_seen[key]=bar;append(self.root/'runtime'/'rest_completed_bars.jsonl',asdict(bar))
            if bar.label_verified and key not in self.rest_invalid:
                # These are a separate provider aggregate, not fabricated missing FA trades.
                self.bars[key]=bar;self.counts['rest_verified_bars']+=1

    def invalidate(self,key):
        if key not in self.invalid:
            append(self.root/'runtime'/'invalidated_bars.jsonl',{'symbol':key[0],'start':key[1].isoformat()})
        self.invalid.add(key)
        if key not in self.rest_seen or not self.rest_seen[key].label_verified:self.bars.pop(key,None)

    def connection(self, connected, stamp):
        self.connected_since=instant(stamp) if connected else None
        if not connected:
            self.quotes.clear()
            for key in self.minutes:
                if key not in self.closed:self.invalidate(key)
        append(self.root/'runtime'/'connections.jsonl',{'at':instant(stamp).isoformat(),'connected':connected})

    def ingest(self, message, received):
        received=instant(received); channel=message.get('header',{}).get('action_code'); body=message.get('body',{})
        symbol=body.get('sym')
        if channel not in ('FA','FB') or symbol not in SYMBOLS: return
        self.last_message=received; self.counts[symbol+'_'+channel]+=1
        record={'received_at':received.isoformat(),'channel':channel,'symbol':symbol,'body':body}
        try:
            observed,basis=source_time(body,received); latency=(received-observed).total_seconds()*1000
            key=(symbol,observed.replace(second=0,microsecond=0)); clock_key=(symbol,channel)
            reverse=clock_key in self.latest_source and observed<self.latest_source[clock_key]
            self.latest_source[clock_key]=max(observed,self.latest_source.get(clock_key,observed))
            fingerprint=canonical(body); duplicate=self.last.get(clock_key)==fingerprint
            self.last[clock_key]=fingerprint
            record.update(source_at=observed.isoformat(),clock_basis=basis,latency_ms=round(latency,3),
                          duplicate=duplicate,out_of_order=reverse)
            if reverse:self.counts['out_of_order']+=1;self.invalidate(key)
            if duplicate:self.counts['duplicates']+=1
            if latency<0 or latency>3000:
                self.counts['stale_or_future']+=1
                if channel=='FA':self.invalidate(key)
                record['accepted']=False
            elif channel=='FB' and not reverse:
                q=Quote(symbol,float(body['bid_pric_1']),float(body['ask_pric_1']),observed,received)
                if not q.valid(received): raise ValueError('INVALID_QUOTE')
                self.quotes[symbol]=q;record['accepted']=True
            elif channel=='FA' and not duplicate:
                price=float(body['last_pric']); qty=float(body['exec_qty']); cumulative=float(body['cum_trd_qty'])
                if not finite(price,qty,cumulative) or price<=0 or qty<=0: raise ValueError('INVALID_TRADE')
                previous=self.cumulative.get(symbol); current=(body.get('ko_trd_dt'),cumulative)
                # Cumulative volume disambiguates identical trades and detects loss after reconnect.
                volume_gap=previous is not None and previous[0]==current[0] and abs(cumulative-previous[1]-qty)>1e-8
                if previous==current:
                    self.counts['duplicate_trade_volume']+=1; record['accepted']=False
                else:
                    self.cumulative[symbol]=current
                    if volume_gap or reverse or key in self.closed:
                        self.invalidate(key);self.counts['volume_or_late_gap']+=1
                    if previous is None:self.invalidate(key)
                    self.minutes.setdefault(key,[]).append((observed,received,price,qty))
                    record.update(accepted=True,volume_gap=volume_gap)
        except (ValueError,KeyError,TypeError) as exc:
            record.update(accepted=False,error_type=type(exc).__name__);self.counts['invalid_messages']+=1
            if channel=='FA' and 'key' in locals():self.invalidate(key)
        append(self.root/'runtime'/'market_ticks.jsonl',record)

    def close_minutes(self, stamp):
        stamp=instant(stamp)
        for key,trades in list(self.minutes.items()):
            symbol,start=key;end=start+timedelta(minutes=1)
            if key in self.closed or stamp<end+timedelta(seconds=3): continue
            self.closed.add(key)
            complete=self.connected_since is not None and self.connected_since<=start and key not in self.invalid
            if complete and key not in self.rest_seen and key not in self.rest_invalid:
                ordered=sorted(trades,key=lambda t:(t[0],t[1])); prices=[t[2] for t in ordered]
                bar=Bar(symbol,start,prices[0],max(prices),min(prices),prices[-1],sum(t[3] for t in ordered),
                        max(t[1] for t in ordered),stamp,'NH_FA_TIMESTAMP_AGGREGATION',label_verified=True)
                self.bars[key]=bar;append(self.root/'runtime'/'completed_bars.jsonl',asdict(bar))
            else: self.counts['incomplete_minutes']+=1
            append(self.root/'runtime'/'minute_quality.jsonl',{'symbol':symbol,'start':start.isoformat(),
                    'available_at':stamp.isoformat(),'status':'COMPLETE_OBSERVED_STREAM' if complete else 'INCOMPLETE_STREAM_OR_VOLUME_GAP'})

    def minute_status(self,symbol,start):
        key=(symbol,instant(start))
        if key in self.bars:return 'COMPLETE_REST_VERIFIED' if key in self.rest_seen else 'COMPLETE_OBSERVED_STREAM'
        if self.connected_since is None or self.connected_since>instant(start):return 'COLLECTION_GAP'
        if key in self.invalid:return 'INCOMPLETE_STREAM_OR_VOLUME_GAP'
        return 'NO_TRADE_OBSERVED_NOT_IMPUTED' if key not in self.minutes else 'NOT_YET_FINAL'


class ReadOnlyMarket:
    def __init__(self,root):
        self.root=Path(root);self.client=DemoClient(self.root/'runtime'/'nh',budget=360,gap=1.)
        self.io_lock=threading.RLock()
        self.book=TickBook(root);self.failures=0

    def auth(self):
        with self.io_lock:return self.client.authenticate()

    def socket_key(self):
        with self.io_lock:return self.client.call('/permission/v1/web-socket-key',method='GET',label='cpi:ws-key')

    def query(self,name,body):
        if name not in ('product-detail','product-expiry','price','bid-price','chart-minute'):raise ValueError('READ_ONLY_ENDPOINT_REQUIRED')
        with self.io_lock:
            data,rec=self.client.call('/trade/v1/overseas/'+name,body,label='cpi:'+name)
            if rec['http_status']==401:
                if self.client.authenticate()!='PASS':raise RuntimeError('TOKEN_REFRESH_FAILED')
                data,rec=self.client.call('/trade/v1/overseas/'+name,body,label='cpi:refresh:'+name)
            return data,rec

    def completed_rest(self, stamp):
        from week05.execution.feed import MarketFeed
        rows=[]
        for symbol in SYMBOLS:
            # 6B's label was empirically checked against WS in Week05's original audit.
            # M6B remains explicitly unverified; raw closed rows are still retained for review.
            bars=MarketFeed(self,symbol).bars(stamp,label_verified=symbol=='6BZ26')
            rows.extend(b for b in bars if RELEASE-timedelta(minutes=60)<=b.start<RELEASE+timedelta(minutes=60))
        return rows

    def preflight(self):
        if self.auth()!='PASS': raise RuntimeError('NH_READ_AUTH_FAILED')
        result={'at':now().isoformat(),'orders_enabled':False,'symbols':{}}
        for symbol in SYMBOLS:
            body={'Iccurs1':[{'iccurs1_exch_cd':'FCME','iccurs1_sym':symbol}]}
            checks={}
            for name in ('product-detail','product-expiry','price','bid-price'):
                request=body
                if name=='bid-price':request={'exch_cd':'FCME','sym':symbol}
                if name=='product-expiry':request={'nxt_key':'','rem_dy':'2000','sym':symbol,'fut_opt_div_cd':'F'}
                if name=='product-detail':request={'nxt_key':'','fut_opt_div_cd':'F','prd_grp_cd':'FG2','exch_cd':'CME',
                    'cur_cd':'','prd_cd':'','prd_nm':'','sett_cd':''}
                data,rec=self.query(name,request);rows=response_rows(data)
                if name=='product-detail':rows=[r for r in rows if r.get('occurs1_prd_cd')==('M6B' if symbol.startswith('M6B') else '6B')]
                checks[name]={'http_status':rec['http_status'],'rows':len(rows),'api_error':bool(data.get('errorCode'))}
                if name=='product-detail' and rows:checks[name]['contract_spec']={k:rows[0].get(k) for k in ('occurs1_prd_cd','occurs1_tick_val','occurs1_tick_unt','occurs1_ctr_unt')}
                if name=='product-expiry' and rows:checks['expiry']=rows[0].get('occurs1_exp_dt')
                if name=='bid-price':checks[name].update(bid=data.get('bid_pric_1'),ask=data.get('ask_pric_1'))
            data,rec=self.query('chart-minute',chart_body(symbol,'FCME',now().astimezone(KST).date(),qty=60,start='000000',end='235959'))
            checks['rest_bar_reference']={'rows':len(response_rows(data)),'label_verified':False,
                                         'used_by_strategy':False,'received_at':rec['received_at']}
            result['symbols'][symbol]=checks
        write_json(self.root/'results'/'nh_preflight.json',result);return result

    async def stream(self,until):
        quiet=logging.Logger('cpi.private',level=logging.CRITICAL+1);quiet.addHandler(logging.NullHandler());quiet.propagate=False
        while now()<until and self.failures<8:
            try:
                data,rec=await asyncio.to_thread(self.socket_key)
                if not data.get('access_key'): raise RuntimeError('WS_KEY_FAILED')
                uri='wss://apidemo.futures.co.kr/trade/ws-stream?'+urlencode({'access_key':data['access_key']})
                async with websockets.connect(uri,logger=quiet,ping_interval=None,open_timeout=10,close_timeout=3) as ws:
                    await ws.send(json.dumps({'header':{'api_ver':'1','action':'0'},'body':{'action_code':'session_init','session_token':self.client.token}}))
                    init=json.loads(await asyncio.wait_for(ws.recv(),10))
                    if init.get('code')!='INIT' or init.get('msg')!='INIT_SUCCESS':raise RuntimeError('WS_INIT_FAILED')
                    for symbol in SYMBOLS:
                        for channel in ('FA','FB'):
                            await ws.send(json.dumps({'header':{'api_ver':'1','action':'A'},'body':{'action_code':channel,'action_sym':symbol}}))
                            await asyncio.sleep(.2)
                    self.book.connection(True,now()); last_wire=time.monotonic()
                    while now()<until:
                        try: raw=await asyncio.wait_for(ws.recv(),1)
                        except asyncio.TimeoutError:
                            if time.monotonic()-last_wire>45:raise RuntimeError('WS_HEARTBEAT_TIMEOUT')
                            continue
                        last_wire=time.monotonic();message=json.loads(raw);received=now();self.book.last_wire_at=received
                        if message.get('code')=='pingpong':await ws.send(json.dumps(message));continue
                        self.book.ingest(message,received)
            except asyncio.CancelledError:raise
            except Exception as exc:
                self.failures+=1;append(self.root/'event_capture.jsonl',{'kind':'WS_DISCONNECT','at':now().isoformat(),'error_type':type(exc).__name__,'retry':self.failures})
            finally:self.book.connection(False,now())
            if now()<until and self.failures<8:
                await asyncio.sleep(min(2**self.failures,30))
                if await asyncio.to_thread(self.auth)!='PASS':break
