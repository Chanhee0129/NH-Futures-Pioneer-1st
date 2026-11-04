"""Read-only Gamma metadata + one bounded official public market stream probe.

No orders, credentials, redirects, route changes, proxies or automatic retries.
Existing legal-blocked CLOB REST/Data API resources are not retried.
This audit never changes run.py's source_price_freshness_verified gate.
"""
import argparse
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from urllib import request

GAMMA='https://gamma-api.polymarket.com/markets/562793'
WS='wss://ws-subscriptions-clob.polymarket.com/ws/market'
ASSET='113287701564209339913693347405685749986285999146352375265161592243948562084773'
CONDITION='0x307a1ed89d60b61002dd5bbf00e1408c5ed2ab3fcdb056191ca7ef9bc34d38f3'
UTC=timezone.utc

def now():return datetime.now(UTC)
def array(v):return json.loads(v) if isinstance(v,str) else v
def save(path,value):
    with Path(path).open('x',encoding='utf-8',newline='\n') as f:
        json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')

class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError('redirect_forbidden')

def metadata(m):
    labels=array(m['outcomes']);tokens=array(m['clobTokenIds']);prices=array(m['outcomePrices'])
    if (str(m['id'])!='562793' or set(labels)!={'Yes','No'} or len(labels)!=2
            or len(tokens)!=2 or len(prices)!=2 or tokens[labels.index('Yes')]!=ASSET
            or not all(x in m['question'].lower() for x in ('democratic','senate','2026'))
            or m.get('conditionId')!=CONDITION or not m.get('description')):
        raise ValueError('market_identity_mismatch')
    p=Decimal(str(prices[labels.index('Yes')]))
    if not p.is_finite() or not 0<=p<=1:raise ValueError('invalid_probability')
    return {'market_id':'562793','asset_id':ASSET,'condition_id':m['conditionId'],
        'question':m['question'],'resolution_criteria':m['description'],
        'active':m.get('active'),'closed':m.get('closed'),'accepting_orders':m.get('acceptingOrders'),
        'display_probability':float(p),'best_bid':m.get('bestBid'),'best_ask':m.get('bestAsk'),
        'metadata_updated_at':m.get('updatedAt'),'source_price_freshness_verified':False,
        'timestamp_fields':{k:v for k,v in m.items() if 'time' in k.lower() or 'updated' in k.lower()},
        'reason':'Gamma metadata updatedAt / HTTP Date / receipt time do not establish source quote time.'}

def book_quality(event,selection,received):
    if event.get('event_type')!='book':raise ValueError('not_book_snapshot')
    if event.get('asset_id')!=ASSET or event.get('market')!=selection['condition_id']:
        raise ValueError('book_market_or_outcome_mismatch')
    ts=str(event.get('timestamp',''))
    if len(ts)!=13 or not ts.isdigit():raise ValueError('missing_or_unknown_source_timestamp_units')
    observed=datetime.fromtimestamp(int(ts)/1000,UTC)
    age=(received-observed).total_seconds()
    if not 0<=age<=15:raise ValueError('stale_or_future_book_timestamp')
    if selection['active'] is not True or selection['closed'] is not False or selection['accepting_orders'] is not True:
        raise ValueError('market_not_active')
    def levels(name):
        values=[]
        for x in event.get(name,[]):
            p,q=Decimal(x['price']),Decimal(x['size'])
            if not p.is_finite() or not q.is_finite() or not 0<=p<=1 or q<0:
                raise ValueError('invalid_book_level')
            if q>0:values.append(p)
        return values
    bids,asks=levels('bids'),levels('asks')
    if not bids or not asks:raise ValueError('empty_book_side')
    bid,ask=max(bids),min(asks)
    if ask<bid or ask-bid>Decimal('.10'):raise ValueError('crossed_or_excessive_spread')
    return {'provider_timestamp':ts,'provider_snapshot_at':observed.isoformat(),
        'received_at':received.isoformat(),'source_age_seconds':age,
        'bid':float(bid),'ask':float(ask),'midpoint':float((bid+ask)/2),
        'source_timestamp_sample_verified':True,
        'interpretation':'Venue book snapshot time, not last price-change or political event time.',
        'order_authority':False}

async def probe(selection,seconds):
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidStatus
    result={'endpoint':WS,'started_at':now().isoformat(),'status':'NOT_CONNECTED',
            'events':[],'valid_books':[],'invalid_books':[],'pongs':0,'attempts':1,
            'redirects_allowed':False,'automatic_retry':False,'proxy':False,'order_authority':False}
    # websockets normally follows redirects. Override that hook for this probe.
    class DirectConnect(connect):
        def process_redirect(self,exc):return exc
    try:
        async with DirectConnect(WS,proxy=None,open_timeout=12,close_timeout=3,ping_interval=None,
                                 max_size=1_000_000) as ws:
            result['status']='CONNECTED'
            await ws.send(json.dumps({'assets_ids':[ASSET],'type':'market'}))
            loop=asyncio.get_running_loop();deadline=loop.time()+seconds;next_ping=loop.time()+10
            while loop.time()<deadline:
                if loop.time()>=next_ping:
                    await ws.send('PING');next_ping=loop.time()+10
                try:raw=await asyncio.wait_for(ws.recv(),timeout=min(1,deadline-loop.time()))
                except asyncio.TimeoutError:continue
                received=now()
                if raw=='PONG':result['pongs']+=1;continue
                values=json.loads(raw);values=values if isinstance(values,list) else [values]
                for event in values:
                    if len(result['events'])<30:
                        result['events'].append({'event_type':event.get('event_type'),
                            'provider_timestamp':event.get('timestamp'),'received_at':received.isoformat(),
                            'event_sha256':hashlib.sha256(json.dumps(event,sort_keys=True).encode()).hexdigest()})
                    if event.get('event_type')=='book':
                        try:result['valid_books'].append(book_quality(event,selection,received))
                        except (ValueError,KeyError,TypeError) as exc:
                            result['invalid_books'].append({'reason':str(exc),'received_at':received.isoformat()})
                if len(result['valid_books'])>=3:break
    except InvalidStatus as exc:
        result.update(status='HTTP_'+str(exc.response.status_code),http_status=exc.response.status_code)
        try:
            body=json.loads(exc.response.body)
            result['provider_error']={k:body.get(k) for k in ('status','error_code','error_name','error_category','retryable')}
        except (ValueError,TypeError):pass
    except Exception as exc:result.update(status='CONNECTION_OR_PROTOCOL_FAILED',error_type=type(exc).__name__)
    result['completed_at']=now().isoformat();return result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True)
    parser.add_argument('--seconds',type=int,default=30)
    a=parser.parse_args()
    if not 1<=a.seconds<=60:parser.error('seconds must be 1..60')
    out=Path(a.output);out.mkdir(parents=True,exist_ok=False)
    result={'started_at':now().isoformat(),'mode':'READ_ONLY_AUDIT','orders_sent':0,
        'source_price_gate_changed':False,'clob_rest':'KNOWN_HTTP_451_NOT_RETRIED',
        'data_api':'KNOWN_LEGAL_BLOCK_RETRYABLE_FALSE_NOT_RETRIED',
        'freshness_status_endpoint':'Data API chain-ingestion status is not Gamma per-outcome quote freshness.'}
    try:
        sent=now();opener=request.build_opener(request.ProxyHandler({}),NoRedirect())
        with opener.open(request.Request(GAMMA,headers={'User-Agent':'PECO-readiness-audit/1'}),timeout=12) as response:
            raw=response.read(2_000_001)
            if len(raw)>2_000_000:raise ValueError('metadata_response_too_large')
            received=now();m=json.loads(raw)
            selected=metadata(m)
            result['gamma']={'http_status':response.status,'sent_at':sent.isoformat(),'received_at':received.isoformat(),
                             'response_sha256':hashlib.sha256(raw).hexdigest(),**selected}
        save(out/'gamma_metadata.json',result['gamma'])
        result['public_market_stream']=asyncio.run(probe(selected,a.seconds))
    except Exception as exc:result['metadata_status']={'status':'BLOCKED','error_type':type(exc).__name__}
    result['completed_at']=now().isoformat()
    result['auto_demo_ready']='BLOCKED'
    result['note']='A successful sample alone cannot enable the standalone runner; continuous validated feed integration and regression remain required.'
    save(out/'freshness_audit.json',result)
    print(json.dumps({'gamma':result.get('gamma',{}).get('http_status'),
        'stream_status':result.get('public_market_stream',{}).get('status'),
        'valid_book_samples':len(result.get('public_market_stream',{}).get('valid_books',[])),
        'orders_sent':0}))

if __name__=='__main__':main()
