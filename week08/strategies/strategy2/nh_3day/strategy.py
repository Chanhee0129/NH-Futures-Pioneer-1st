"""Pure functions. No broker, credentials, network, or LLM reviewer imports."""
from .common import D, dt, digest, sign
from datetime import timedelta

def rank_candidates(candidates, ratings):
    result=[]
    for row in candidates:
        r=dict(row);x=ratings[(r['leader'],r['follower'])]
        r.update(score=0 if not x['has_mechanism'] else {'none':0,'low':1,'medium':2,'high':3}[x['strength']],llm_response=x)
        for k in ('rank','lag','co_movement','mapping_sign'):r[k]=int(r[k])
        result.append(r)
    result.sort(key=lambda r:(-r['score'],r['rank'],r['leader'],r['follower'],r['lag']))
    counts={}
    for i,r in enumerate(result,1):
        counts[r['asset']]=counts.get(r['asset'],0)+1
        r.update(global_rank=i,product_rank=counts[r['asset']],per_product_selected=counts[r['asset']]<=2,global_selected=i<=2,
                 relation_id=digest([r['leader'],r['follower'],r['lag']])[:20])
    return result

def p1(trades, cutoff, market, complete=True, previous_trade_id=None):
    out=dict(cutoff=cutoff.isoformat(),price=None,trade_id=None,trade_time=None,age_hours=None,status='MISSING')
    if not complete:return dict(out,status='INCOMPLETE_PAGINATION')
    if not dt(market['open_time'])<=cutoff<dt(market['close_time']):return dict(out,status='ENDED_OR_NOT_OPEN')
    valid=[];ids={}
    for x in trades:
        t=dt(x['created_time']);p=D(str(x.get('yes_price_dollars',D(str(x.get('yes_price',0)))/100)));q=D(str(x.get('count_fp',x.get('count',0))))
        if t>cutoff or t<dt(market['open_time']) or t>=dt(market['close_time']) or not 0<=p<=1 or q<=0:continue
        tid=x['trade_id'];v=(t,p,q)
        if tid in ids and ids[tid]!=v:return dict(out,status='CONFLICTING_TRADE_ID')
        ids[tid]=v;valid.append((t,p,tid,q))
    if not valid:return out
    latest=max(x[0] for x in valid);same=[x for x in valid if x[0]==latest];x=sorted(same,key=lambda x:x[2])[-1]
    out.update(price=str(x[1]),trade_id=x[2],trade_time=latest.isoformat(),age_hours=(cutoff-latest).total_seconds()/3600,last_quantity=str(x[3]))
    if len({x[1] for x in same})>1:out['status']='CONFLICTING_TIMESTAMP'
    elif cutoff-latest>timedelta(hours=24):out['status']='STALE_OVER24H'
    elif x[2]==previous_trade_id:out['status']='REPEATED_TRADE'
    else:out['status']='VALID'
    if out['status']!='VALID':out['price']=None
    return out

def relation_vote(r,previous,current,follower,live=True,mapping_ok=True):
    out=dict(relation_id=r['relation_id'],leader=r['leader'],follower=r['follower'],asset=r['asset'],vote=None,
             stat_sign=int(r['co_movement']),mapping_sign=int(r['mapping_sign']),leader_delta_pp=None,previous=previous,current=current,follower_observation=follower)
    if not live:return dict(out,status='ENDED_EXCLUDED',vote=0)
    if not mapping_ok:return dict(out,status='MAPPING_UNVERIFIED')
    if any(x.get('status')!='VALID' or x.get('price') is None for x in (previous,current,follower)):return dict(out,status='INPUT_UNAVAILABLE')
    p,q=D(previous['price']),D(current['price'])
    if p==0:return dict(out,status='ZERO_PREVIOUS_UNDEFINED')
    delta=q-p;v=sign(delta)*out['stat_sign']*out['mapping_sign']
    return dict(out,leader_delta_pp=str(100*delta),vote=v,status='SIGNAL' if v else 'WAIT_NO_CHANGE')

def decide(ranks,votes,asset,mode):
    key='per_product_selected' if mode=='per_product' else 'global_selected'
    selected=[r for r in ranks if r['asset']==asset and r[key]]
    out=dict(asset=asset,strategy=mode,action='UNDETERMINED',net=None,selected=[r['relation_id'] for r in selected],reason='')
    if len(ranks)<10:return dict(out,reason='K_BELOW_10')
    if mode=='per_product' and len(selected)<2:return dict(out,reason='FEWER_THAN_TWO_PRODUCT_RELATIONS')
    if not selected:return dict(out,action='WAIT',net=0,reason='NO_SELECTED_RELATION')
    ss=[votes[r['relation_id']] for r in selected]
    if any(s['vote'] is None for s in ss):return dict(out,reason=';'.join(sorted({s['status'] for s in ss if s['vote'] is None})))
    if all(s['status']=='ENDED_EXCLUDED' for s in ss):return dict(out,action='INACTIVE',reason='ALL_SELECTED_RELATIONS_ENDED')
    net=sum(s['vote'] for s in ss)
    return dict(out,net=net,action='BUY' if net>0 else 'SELL' if net<0 else 'WAIT',reason='VOTE_SUM' if net else 'ZERO_OR_TIE')

def decision_hash(decisions):return digest(decisions)
