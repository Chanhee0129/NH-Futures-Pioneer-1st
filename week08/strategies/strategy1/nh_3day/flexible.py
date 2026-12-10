"""Point-in-time conflict resolution and retry policy shared by live and replay."""
import itertools
from .common import *
from .strategy import p1, decide


def settings():
    x=read(ROOT/'protocol.json')
    return x['flexible_entry']


def entry_window(t,entry_dates=None):
    local=t.astimezone(KST);day=str(local.date());cfg=settings()
    return day in (ENTRY_DATES if entry_dates is None else entry_dates) and at(day,'08:35:00')<=t<=at(day,cfg['deadline_kst'])


def data_window(t):
    local=t.astimezone(KST);day=str(local.date())
    return day in ENTRY_DATES and at(day,'08:30:00')<=t<=at(day,settings()['deadline_kst'])


def signal_fresh(decision,t):
    cut=decision.get('signal_cutoff')
    if not cut:return True # Original offline execution tests without a data source.
    cutoff=dt(cut);day=str(t.astimezone(KST).date())
    if decision.get('initial_frozen') and cutoff==at(day) and at(day,'08:35:00')<=t<at(day,'08:36:00'):
        return True
    return 0<=(t-cutoff).total_seconds()<=settings()['max_signal_age_seconds']


def resolve_observation(raw,cutoff,market,complete,previous_id=None,candle=None):
    """Never infer a price from array ordering, quote midpoint or future candle."""
    o=p1(raw,cutoff,market,complete,previous_id)
    if o['status']!='CONFLICTING_TIMESTAMP':return o
    stamp=dt(o['trade_time'])
    same=[r for r in raw if dt(r['created_time'])==stamp and D(str(r.get('count_fp',r.get('count',0))))>0
          and 0<=D(str(r.get('yes_price_dollars',D(str(r.get('yes_price',0)))/100)))<=1]
    prices=sorted({str(D(str(r.get('yes_price_dollars',D(str(r.get('yes_price',0)))/100)))) for r in same},key=D)
    o.update(possible_prices=prices,resolution='UNRESOLVED_PRICE_OPTIONS',raw_status=o['status'])
    if cutoff-stamp>timedelta(hours=24):return dict(o,status='STALE_OVER24H')
    if previous_id in {r['trade_id'] for r in same}:return dict(o,status='REPEATED_TRADE')
    end=int(stamp.timestamp()//60)*60+60
    if candle and candle.get('end_period_ts')==end and end<=cutoff.timestamp():
        price=candle.get('price',{}).get('close_dollars')
        try:
            valid=D(str(candle.get('volume_fp',candle.get('volume',0))))>0 and price is not None and D(str(price)) in {D(p) for p in prices}
        except Exception:valid=False
        if valid:return dict(o,status='VALID',price=str(D(str(price))),resolution='OFFICIAL_CLOSED_1MIN_TRADE_CLOSE',candle_end_ts=end)
    return o


def evaluate_snapshot(day,ranks,markets,histories,cutoff,candles=None):
    """Pure given supplied data. Historical replay uses this exact signal function."""
    from .sources import calculate
    candles=candles or {};obs={};audit=[]
    for ticker,m in markets.items():
        h=histories[ticker];prev_id=None
        for date,t in [(str((at(day)-timedelta(days=n)).date()),at(str((at(day)-timedelta(days=n)).date()))) for n in (2,1)]+[(day,cutoff)]:
            original=p1(h['trades'],t,m,h['complete'],prev_id)
            candle=candles.get((ticker,int(dt(original['trade_time']).timestamp()//60)*60+60)) if original.get('trade_time') else None
            value=resolve_observation(h['trades'],t,m,h['complete'],prev_id,candle)
            obs[date,ticker]=value;prev_id=value['trade_id']
            if value.get('raw_status'):audit.append(dict(date=date,ticker=ticker,**value))
    out=calculate(day,ranks,obs,markets,cutoff=cutoff)
    for d in out['decisions']:
        selected=[r for r in ranks if r['relation_id'] in d['selected']]
        keys=set()
        for r in selected:keys.update([(str((at(day)-timedelta(days=1)).date()),r['leader']),(day,r['leader']),(day,r['follower'])])
        keys=sorted(k for k in keys if obs.get(k,{}).get('status')=='CONFLICTING_TIMESTAMP')
        if not keys:continue
        options=[obs[k]['possible_prices'] for k in keys]
        count=1
        for v in options:count*=len(v)
        if count>4096:d.update(action='UNDETERMINED',reason='PRICE_SCENARIO_LIMIT',net=None);continue
        scenarios=[];rv={r['relation_id']:set() for r in selected}
        for values in itertools.product(*options):
            adjusted=dict(obs)
            for k,v in zip(keys,values):adjusted[k]=dict(obs[k],price=v,status='VALID')
            x=calculate(day,ranks,adjusted,markets,cutoff=cutoff)
            dec=next(v for v in x['decisions'] if (v['asset'],v['strategy'])==(d['asset'],d['strategy']))
            scenarios.append(dict(prices=[dict(date=k[0],ticker=k[1],price=v) for k,v in zip(keys,values)],action=dec['action'],net=dec['net'],reason=dec['reason']))
            for v in x['relations']:
                if v['relation_id'] in rv:rv[v['relation_id']].add(v['vote'])
        actions={s['action'] for s in scenarios}
        d['price_scenarios']=scenarios
        if len(actions)==1 and next(iter(actions)) in ('BUY','SELL','WAIT'):
            nets={s['net'] for s in scenarios}
            d.update(action=next(iter(actions)),net=next(iter(nets)) if len(nets)==1 else None,reason='ALL_PRICE_SCENARIOS_AGREE',net_options=sorted(nets))
        else:d.update(action='UNDETERMINED',net=None,reason='PRICE_SCENARIOS_DISAGREE_OR_INVALID')
        for v in out['relations']:
            if v['relation_id'] in rv:
                vv=rv[v['relation_id']];v['possible_votes']=sorted(vv,key=lambda a:-99 if a is None else a)
                if len(vv)==1 and None not in vv:v.update(vote=next(iter(vv)),status='PRICE_INVARIANT_VOTE')
    out.update(cutoff=iso(cutoff),observations=[dict(date=d,ticker=t,**o) for (d,t),o in obs.items()],conflict_resolution=audit,
               decision_hash=digest(out['decisions']),late=False,policy_version=3)
    for d in out['decisions']:
        d.update(signal_cutoff=iso(cutoff),initial_frozen=cutoff==at(day))
    out['decision_hash']=digest(out['decisions'])
    return out


def preserve_waits(decisions,prior):
    """A valid wait is terminal for that strategy/asset/day, including restart."""
    waits={(d['asset'],d['strategy']):d for d in prior if d['action'] in ('WAIT','INACTIVE')}
    return [dict(waits[(d['asset'],d['strategy'])],wait_preserved=True) if (d['asset'],d['strategy']) in waits else d for d in decisions]


def preserve_initial_valid(decisions,prior,t):
    day=str(t.astimezone(KST).date())
    frozen={(d['asset'],d['strategy']):d for d in prior if d.get('initial_frozen') and d['action'] in ('BUY','SELL')}
    if t>=at(day,'08:36:00'):return decisions
    return [dict(frozen[(d['asset'],d['strategy'])]) if (d['asset'],d['strategy']) in frozen else d for d in decisions]


def acquire_decision(day,cutoff):
    from .sources import collect,verify_freeze,public_get,refresh_contract_verification
    ranks=verify_freeze();tickers=sorted({r[k] for r in ranks for k in ('leader','follower')})
    label='retry_'+day+'_'+cutoff.astimezone(KST).strftime('%H%M%S_%f')
    markets,hist,audit=collect(tickers,at(day)-timedelta(days=3),cutoff,label,False)
    refresh_contract_verification(markets)
    candles={};ca=[]
    for ticker,m in markets.items():
        h=hist[ticker];prev_id=None
        for t in [at(str((at(day)-timedelta(days=n)).date())) for n in (2,1)]+[cutoff]:
            o=p1(h['trades'],t,m,h['complete'],prev_id);prev_id=o['trade_id']
            if o['status']!='CONFLICTING_TIMESTAMP':continue
            end=int(dt(o['trade_time']).timestamp()//60)*60+60
            if end>t.timestamp() or (ticker,end) in candles:continue
            try:
                # Resolve series through official event metadata, not guessed prefixes.
                event,ep=public_get('/events/'+m['event_ticker'])
                series=event['event']['series_ticker']
                c,cp=public_get('/series/'+series+'/markets/'+ticker+'/candlesticks',dict(start_ts=end,end_ts=end,period_interval=1))
                rows=[x for x in c.get('candlesticks',[]) if x.get('end_period_ts')==end]
                if c.get('ticker')!=ticker:raise ValueError('CANDLE_TICKER_MISMATCH')
                if len(rows)==1:candles[ticker,end]=rows[0]
                record=dict(ticker=ticker,end_period_ts=end,response=c,provenance=cp,event_provenance=ep)
                write(PRIVATE/'kalshi'/label/(ticker+'_candle_'+str(end)+'.json'),record)
                ca.append(dict(ticker=ticker,end_period_ts=end,status='RECEIVED',received_at=cp['received_at']))
            except Exception as e:ca.append(dict(ticker=ticker,end_period_ts=end,status='UNAVAILABLE',reason=type(e).__name__))
    x=evaluate_snapshot(day,ranks,markets,hist,cutoff,candles)
    x.update(acquisition_audit=audit,candle_audit=ca,data_label=label,completed_at=iso())
    return x


def eligible_decisions(signal,now_,max_age=60,entry_dates=None):
    """No backdated execution and no reuse after a slow/failed collection."""
    if not signal or not entry_window(now_,entry_dates):return []
    if dt(signal.get('completed_at',signal['frozen_at']))>now_:return []
    result=[]
    for d in signal['decisions']:
        d=dict(d,signal_cutoff=d.get('signal_cutoff',signal['cutoff']),signal_completed_at=signal.get('completed_at',signal['frozen_at']))
        if d['strategy']=='per_product' and signal_fresh(d,now_):result.append(d)
    return result
