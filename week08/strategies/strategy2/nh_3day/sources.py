"""Bounded public Kalshi reads, provenance, fixed November candidates."""
import shutil, time
import requests
from .common import *
from .strategy import rank_candidates,p1,relation_vote,decide

API='https://external-api.kalshi.com/trade-api/v2'

def public_get(path,params=None):
    r=requests.get(API+path,params=params,timeout=(8,15),allow_redirects=False)
    r.raise_for_status()
    if r.is_redirect:raise RuntimeError('REDIRECT_REFUSED')
    return r.json(),dict(source=r.url,received_at=iso(),http_status=r.status_code,server_date=r.headers.get('Date'))

def collect(tickers,start,end,label,cache=True):
    target=PRIVATE/'kalshi'/label;target.mkdir(parents=True,exist_ok=True);markets={};histories={};audit=[]
    for ticker in tickers:
        mp=target/(ticker+'_market.json');tp=target/(ticker+'_trades.json');complete=False;error=None;trades=[]
        try:
            if cache and mp.exists():m=read(mp)
            else:
                d,provenance=public_get('/markets/'+ticker);m=dict(market=d['market'],provenance=provenance);write(mp,m)
            markets[ticker]=m['market']
            if cache and tp.exists():d=read(tp);trades=d['trades'];complete=d['complete']
            else:
                seen=set();cursor='';pages=[]
                for page in range(40):
                    if now()>end+timedelta(minutes=4,seconds=30) and label.startswith('live_'):raise RuntimeError('DECISION_DEADLINE')
                    params=dict(ticker=ticker,limit=1000,min_ts=int(start.timestamp()),max_ts=int(end.timestamp()))
                    if cursor:params['cursor']=cursor
                    d,provenance=public_get('/markets/trades',params)
                    if not isinstance(d.get('trades'),list):raise RuntimeError('INVALID_TRADES_SCHEMA')
                    trades.extend(d['trades']);pages.append(provenance);cursor=d.get('cursor')
                    if not cursor:complete=True;break
                    if cursor in seen:raise RuntimeError('REPEATED_CURSOR')
                    seen.add(cursor);time.sleep(.15)
                write(tp,dict(trades=trades,complete=complete,pages=pages,cutoff=end.isoformat()))
        except Exception as e:error=type(e).__name__+(':'+str(e) if isinstance(e,RuntimeError) else '')
        histories[ticker]=dict(trades=trades,complete=complete)
        audit.append(dict(ticker=ticker,rows=len(trades),complete=complete,error=error,
                          metadata_sha256=sha(mp) if mp.exists() else None,trades_sha256=sha(tp) if tp.exists() else None))
    write(target/'audit.json',audit);return markets,histories,audit

def contract_text_hash(m):
    return digest({k:m.get(k) for k in ['ticker','event_ticker','title','yes_sub_title','custom_strike','rules_primary','rules_secondary']})

def verify_fed_buckets(markets,event,series):
    """Resolve the missing comparator in rendered prose with explicit official strikes."""
    checks={};nested={m['ticker']:m for m in event.get('markets',[])}
    for suffix,strike,subtitle in [('H25','25','Hike 25bps'),('H26','>25','Hike >25bps')]:
        ticker='KXFEDDECISION-26DEC-'+suffix;m=markets.get(ticker,{});n=nested.get(ticker,{})
        checks[suffix+'_custom_strike']=m.get('custom_strike')=={'Hike':strike}
        checks[suffix+'_subtitle']=m.get('yes_sub_title')==subtitle
        checks[suffix+'_title']=('Hike rates by '+strike+'bps') in m.get('title','')
        checks[suffix+'_event']=m.get('event_ticker')=='KXFEDDECISION-26DEC'
        checks[suffix+'_nested_agreement']=bool(n) and contract_text_hash(m)==contract_text_hash(n)
        checks[suffix+'_meeting_date']='December 09, 2026' in m.get('rules_primary','')
    h26=markets.get('KXFEDDECISION-26DEC-H26',{});rule=h26.get('rules_primary','')
    # Only the independently observed missing-operator wording is accepted. Explicit
    # contradictory bounds (e.g. "exactly 25") remain blockers.
    checks['primary_rendering']=bool(re.search(r'Hike of\s{2,}25bps',rule) or 'Hike of >25bps' in rule) and not re.search(r'exactly|at most|less than',rule,re.I)
    checks['secondary_50bp_exclusive_example']='50-basis-point hike' in h26.get('rules_secondary','') and 'to Yes' in h26.get('rules_secondary','') and 'to No' in h26.get('rules_secondary','')
    checks['event_mutually_exclusive']=event.get('mutually_exclusive') is True and event.get('event_ticker')=='KXFEDDECISION-26DEC'
    checks['series_identity']=event.get('series_ticker')==series.get('ticker')=='KXFEDDECISION'
    checks['official_fed_source']=any('federalreserve.gov' in x.get('url','') for x in event.get('settlement_sources',[]))
    checks['binding_terms_url']=series.get('contract_terms_url')=='https://assets.kalshi.com/contract_terms/FEDDECISION.pdf'
    return dict(verified=all(checks.values()),checks=checks,at=iso(),
        interpretation={'H25':'exactly +25bp','H26':'strictly greater than +25bp'},
        warning='H26 rules_primary comparator missing in display; structured strike, subtitle, nested event and 50bp example agree',
        market_hashes={k:contract_text_hash(v) for k,v in markets.items() if k.endswith(('-H25','-H26'))})

def refresh_contract_verification(markets=None):
    markets=dict(markets or {});sources=[]
    try:
        for suffix in ['H25','H26']:
            ticker='KXFEDDECISION-26DEC-'+suffix
            if ticker not in markets:
                x,p=public_get('/markets/'+ticker);markets[ticker]=x['market'];sources.append(p)
        x,p=public_get('/events/KXFEDDECISION-26DEC',{'with_nested_markets':'true'});sources.append(p);event=x['event']
        x,p=public_get('/series/KXFEDDECISION');sources.append(p);series=x['series']
        result=verify_fed_buckets(markets,event,series);result['sources']=sources
        write(PRIVATE/'fed_contract_evidence.json',dict(markets=markets,event=event,series=series,sources=sources))
    except Exception as e:result=dict(verified=False,at=iso(),reason=type(e).__name__,sources=sources)
    write(RUN/'fed_contract_verification.json',result);return result

def mapping_audit(m):
    title=m.get('title','');rule=m.get('rules_primary','');flags=[]
    resolved=False
    if '>25bps' in title and re.search(r'Hike of\s{2,}25bps',rule):
        proof=read(RUN/'fed_contract_verification.json',{})
        resolved=bool(proof.get('verified') and proof.get('market_hashes',{}).get(m.get('ticker'))==contract_text_hash(m)
            and proof.get('at') and 0<=(now()-dt(proof['at'])).total_seconds()<86400)
        if not resolved:flags.append('STRUCTURED_FED_BUCKET_UNVERIFIED')
    if not rule:flags.append('RULES_MISSING')
    return dict(verified=not flags,flags=flags,title=title,rules_primary=rule,close_time=m.get('close_time'),status=m.get('status'),
                custom_strike=m.get('custom_strike'),yes_sub_title=m.get('yes_sub_title'),rendering_ambiguity_resolved=resolved,
                historical_wording_verified=False,current_official_text=True)

def freeze():
    # Publishing never recreates candidates or silently reaches into another checkout.
    verify_freeze()
    return read(ROOT/'frozen/manifest.json')


def verify_freeze():
    m=read(ROOT/'frozen/manifest.json');assert m and sha(ROOT/'frozen/ranks.json')==m['ranks_sha256']
    for f in m['files']:assert sha(ROOT/'frozen'/f['destination'])==f['sha256']
    return read(ROOT/'frozen/ranks.json')

def observations(markets,histories,dates):
    result={}
    for ticker,m in markets.items():
        previous_id=None;h=histories[ticker]
        for day in dates:
            x=p1(h['trades'],at(day),m,h['complete'],previous_id)
            previous_id=x['trade_id'];result[(day,ticker)]=x
    return result

def calculate(day,ranks,obs,markets,enforce_mapping=True):
    prev=str((at(day)-timedelta(days=1)).date());votes={}
    for r in ranks:
        l,f=markets.get(r['leader']),markets.get(r['follower'])
        live=bool(l and f and dt(l['open_time'])<=at(day)<dt(l['close_time']) and dt(f['open_time'])<=at(day)<dt(f['close_time']))
        if enforce_mapping and l and f and (l.get('status')!='active' or f.get('status')!='active'):live=False
        missing=dict(status='MISSING',price=None)
        mapped=bool(f and mapping_audit(f)['verified']) if enforce_mapping else True
        votes[r['relation_id']]=relation_vote(r,obs.get((prev,r['leader']),missing),obs.get((day,r['leader']),missing),obs.get((day,r['follower']),missing),live=live if l and f else True,mapping_ok=mapped)
        if not l or not f:votes[r['relation_id']].update(vote=None,status='METADATA_UNAVAILABLE')
    decisions=[dict(date=day,contract=contract(asset,day),**decide(ranks,votes,asset,mode)) for asset in ASSETS for mode in ['per_product','global']]
    return dict(date=day,cutoff=at(day).isoformat(),frozen_at=iso(),decisions=decisions,relations=list(votes.values()),decision_hash=digest(decisions))

def prepare_history():
    freeze();ranks=verify_freeze();tickers=sorted({r[k] for r in ranks for k in ['leader','follower']})
    markets,hist,audit=collect(tickers,at('2026-11-27'),at('2026-12-06'),'preparation_20261206')
    write(OUT/'CURRENT_CONTRACT_AUDIT.json',{k:mapping_audit(v) for k,v in markets.items()})
    dates=[str((at('2026-11-28')+timedelta(days=n)).date()) for n in range(9)];obs=observations(markets,hist,dates)
    csvout(OUT/'P1_HISTORY.csv',[dict(date=d,ticker=t,**x) for (d,t),x in obs.items()])
    replay=[]
    for day in ['2026-11-30','2026-12-01','2026-12-02','2026-12-03','2026-12-04']:
        # Research reference does NOT certify conflicted mappings for new orders.
        x=calculate(day,ranks,obs,markets,False);x['mode']='HISTORICAL_RESEARCH_ONLY';write(OUT/'replay'/f'{day}.json',x);replay.extend(x['decisions'])
    csvout(OUT/'FIVE_DAY_REFERENCE_REPLAY.csv',replay)
    write(RUN/'baseline_20261206.json',dict(observations=[dict(date=d,ticker=t,**x) for (d,t),x in obs.items() if d=='2026-12-06'],audit=audit))
    write(RUN/'contract_audit.json',{k:mapping_audit(v) for k,v in markets.items()})
    return dict(contracts=len(markets),trade_rows=sum(x['rows'] for x in audit),complete_contracts=sum(x['complete'] for x in audit),replay_rows=len(replay))

def live_decision(day):
    ranks=verify_freeze();tickers=sorted({r[k] for r in ranks for k in ['leader','follower']});cut=at(day)
    markets,hist,audit=collect(tickers,cut-timedelta(days=3),cut,'live_'+day,False)
    refresh_contract_verification(markets)
    ds=[str((cut-timedelta(days=n)).date()) for n in (2,1,0)];obs=observations(markets,hist,ds)
    x=calculate(day,ranks,obs,markets);x['acquisition_audit']=audit;x['observations']=[dict(date=d,ticker=t,**o) for (d,t),o in obs.items()]
    x['late']=now()>cut+timedelta(minutes=4,seconds=30)
    if x['late']:
        for d in x['decisions']:d.update(action='UNDETERMINED',reason='DECISION_DEADLINE_EXCEEDED',net=None)
        x['decision_hash']=digest(x['decisions'])
    write(RUN/'signals'/f'{day}.json',x);write(RUN/'contract_audit.json',{k:mapping_audit(v) for k,v in markets.items()});return x

if __name__=='__main__':print(canonical(prepare_history()))
