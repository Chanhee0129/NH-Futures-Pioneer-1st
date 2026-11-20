"""Falsifiable tests A-F. Descriptive ex-post responses are not trading performance."""
from datetime import timedelta
import math
import statistics
from week05_old.data.quality import window,grouped_split
from week05_old.backtest.engine import bootstrap


def price_response(event,bars,symbol,as_of):
    t=event.event_time
    rows=window(bars,symbol,t-timedelta(minutes=30),t+timedelta(minutes=34),as_of)
    at={b.start:b for b in rows}; b=lambda i:at[t+timedelta(minutes=i)]
    base,p3=b(-1).close,b(2).close; impulse=math.log(p3/base)
    r={h:math.log(b(2+h).close/p3) for h in (5,15,30)}
    post=[math.log(b(i).close/b(i-1).close) for i in range(0,30)]
    pre=[math.log(b(-30).close/b(-30).open)]+[math.log(b(i).close/b(i-1).close) for i in range(-29,0)]
    return {'event_group':event.group,'event_type':event.kind,'impulse':impulse,
            'realized_volatility':math.sqrt(sum(x*x for x in post)),
            'pre_volatility':math.sqrt(sum(x*x for x in pre)),
            'forward_returns':r,'continuation':{h:r[h]*impulse>0 for h in r},
            'reversal':{h:r[h]*impulse<0 for h in r},'zero_initial_impulse':impulse==0}


def study(events,bars,symbol,controls=(),controls_screened=False):
    as_of=max((b.available_at for b in bars),default=None)
    observed=[];excluded=[];seen=set(); surprise=[]
    for event in events:
        if event.group in seen:continue
        seen.add(event.group)
        try:
            if as_of is None:raise ValueError('NO_PRICE_DATA')
            row=price_response(event,bars,symbol,as_of);observed.append(row)
            try:
                value=event.surprise(event.event_time+timedelta(minutes=3))
                surprise.append({'surprise_abs':abs(value),'forward_15m':row['forward_returns'][15]})
            except ValueError:pass
        except ValueError as exc:excluded.append({'event_id':event.event_id,'reason':str(exc)})
    summaries={}
    for kind in sorted({r['event_type'] for r in observed}):
        sample=[r for r in observed if r['event_type']==kind and not r['zero_initial_impulse']]
        summaries[kind]={h:{'n':len(sample),'continuation_rate':statistics.mean(r['continuation'][h] for r in sample) if sample else None,
                            'reversal_rate':statistics.mean(r['reversal'][h] for r in sample) if sample else None,
                            'mean_forward_return':statistics.mean(r['forward_returns'][h] for r in sample) if sample else None,
                            'event_bootstrap_ci':bootstrap([r['forward_returns'][h] for r in sample])} for h in (5,15,30)}
    test_a={'status':'BLOCKED','reason':'SCREENED_MATCHED_CONTROLS_UNAVAILABLE'}
    if controls_screened and controls and observed:
        controls_data=[price_response(e,bars,symbol,as_of) for e in controls]
        # Each supplied control must match a treated London weekday/time; no pooled unmatched comparison.
        pairs=[]
        for event in events:
            row=next((r for r in observed if r['event_group']==event.group),None)
            if row is None:continue
            match=[(e,r) for e,r in zip(controls,controls_data) if e.event_time.weekday()==event.event_time.weekday() and e.event_time.time()==event.event_time.time()]
            if not match:continue
            control=min(match,key=lambda v:abs((v[0].event_time-event.event_time).total_seconds()))[1]
            pairs.append(row['realized_volatility']-control['realized_volatility'])
        if pairs:test_a={'status':'DESCRIPTIVE_ONLY','matched_pairs':len(pairs),'mean_volatility_difference':statistics.mean(pairs),'bootstrap_ci':bootstrap(pairs)}
    test_c={'status':'BLOCKED','reason':'CONSENSUS_OR_FIRST_VINTAGE_UNAVAILABLE','n':len(surprise)}
    if len(surprise)>=4:
        median=statistics.median(r['surprise_abs'] for r in surprise)
        low=[r['forward_15m'] for r in surprise if r['surprise_abs']<=median]
        high=[r['forward_15m'] for r in surprise if r['surprise_abs']>median]
        test_c={'status':'DESCRIPTIVE_ONLY','split':'sample median, exploratory; not a fitted trading threshold','low_n':len(low),'high_n':len(high),
                'mean_difference':statistics.mean(high)-statistics.mean(low) if high and low else None}
    return {'symbol':symbol,'interpretation':'EX_POST_PRICE_DESCRIPTION_NOT_PIT_TRADING_RESULT','observed':observed,'excluded':excluded,
            'A':test_a,'B':{'status':'DESCRIPTIVE_ONLY' if observed else 'BLOCKED','by_type':summaries},'C':test_c,
            'D':{'status':'SEE_BACKTEST_COST_MATRIX'},'E':{'status':'SEE_BACKTEST_CHRONOLOGICAL_SPLIT'},
            'F':{'status':'NOT_VERIFIED','reason':'NO_TIMESTAMPED_REAL_MODEL_DECISIONS'}}


def llm_incremental(quant,llm,groups,*,verified_decisions):
    if not verified_decisions:raise ValueError('B3_UNVERIFIED')
    if set(quant)!=set(groups) or set(llm)!=set(groups):raise ValueError('MISSING_EVENTS_IN_PAIRED_COMPARISON')
    differences=[llm[g]-quant[g] for g in groups]
    return {'n':len(groups),'mean_incremental_usd':statistics.mean(differences) if differences else None,
            'event_bootstrap_ci':bootstrap(differences),'includes_model_no_trade':True}
