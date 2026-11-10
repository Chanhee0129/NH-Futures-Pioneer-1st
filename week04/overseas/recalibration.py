"""Price-only, chronological parameter research. Never an execution permit.

Native beta/spread calculations are reused. Missing historic quotes, account FX,
fees and receipt times stay UNKNOWN. Dollar results are explicit cost scenarios.
The final holdout is not used to select parameters; no live settings are written.
"""
from collections import Counter,deque
from dataclasses import replace
from datetime import timedelta,datetime,timezone,time
from itertools import product
from pathlib import Path
import json
import math
import warnings

import numpy as np
from .qualification import config_for,load_history
from .market import KST,CT,seed
from .market_data import snapshot
from opportunity.engine import OpportunityEngine
from opportunity.sizing import choose_quantities
from week03.archive.src.common import digest,stamp

BETA_WINDOWS=(60,120,240)
LOOKBACKS=(30,60,120)
ENTRIES=(1.0,1.25,1.5,2.0,2.5,3.0)
TARGETS=(.25,.5)
STOPS=(3.5,4.0)
MIN_TRAIN_DAYS=10
VALIDATION_DAYS=5
HOLDOUT_DAYS=5
MIN_TRAIN_EPISODES=30
SCENARIOS={'fee_only':(0,0),'base':(1,1),'stress':(2,2),'wide':(4,2)}


def specifications(base):
    out=[]
    for beta,lookback,entry,target,stop in product(BETA_WINDOWS,LOOKBACKS,ENTRIES,TARGETS,STOPS):
        # Z=1 violates the original strict rearm < entry contract. It is a
        # separately labelled sensitivity, not a silent change of that contract.
        rearm=.75 if entry==1 else base.rearm_z
        cfg=replace(base,beta_window=beta,baseline_window=lookback,entry_z=entry,exit_z=target,stop_z=stop,rearm_z=rearm)
        out.append({'id':f'b{beta}-l{lookback}-e{entry:g}-t{target:g}-s{stop:g}',
            'beta_window':beta,'lookback':lookback,'entry':entry,'target':target,'stop':stop,'rearm':rearm,
            'rearm_sensitivity_only':entry==1,'config':cfg})
    return out


def features(pairs,config):
    """Seed at the first observed operating minute of each day, using only past bars.

    This predeclared research startup is not equivalent to an arbitrary live
    process restart. All native model and baseline timestamps are retained.
    """
    engine=None;history=deque(maxlen=10000);day=None;out=[];gates=Counter()
    for index,pair in enumerate(pairs):
        end=stamp(pair[0]['bar_end']);now=end+timedelta(seconds=2);current_day=end.astimezone(KST).date()
        row=snapshot(pair,now)
        if current_day!=day:engine=None;day=current_day
        if end.astimezone(KST).strftime('%H:%M')>=config.entry_start and engine is None:
            previous=[r for r,s in history if r.stock.bar_end.date()==current_day and s==pair[0]['exchange_session']]
            limit=max(config.beta_window*8+1,config.baseline_window+1)
            if len(previous)>=max(config.beta_window+1,config.baseline_window,61):
                engine=OpportunityEngine(config)
                try:seed(engine,previous[-limit:],now,pair[0]['exchange_session'])
                except ValueError as exc:
                    if str(exc)!='insufficient_independent_minute_returns':raise
                    engine=None;gates['INSUFFICIENT_CONTIGUOUS_RETURN_PAIRS']+=1
        record={'i':index,'at':end.isoformat(),'day':current_day.isoformat(),'session':pair[0]['exchange_session'],
                'a':pair[0]['close'],'b':pair[1]['close'],'ready':False}
        if engine is not None:
            prior=engine.history[-config.baseline_window:]
            result=engine.update(row);gates[result['reason']]+=1
            if result.get('metrics'):
                m=result['metrics'];model=engine.model
                if stamp(m['baseline']['last_bar_end'])>=end or stamp(model['last_return_end'])>=end:raise ValueError('RESEARCH_LOOKAHEAD')
                av=np.array([r.stock.close for r in prior]);bv=np.array([r.index.close for r in prior])
                contiguous=(len(prior)==config.baseline_window and (end-prior[0].stock.bar_end).total_seconds()==60*len(prior))
                record.update(ready=True,signal_z=m['z_score'],beta=m['beta'],r_squared=m['r_squared'],
                    ref_a=model['reference_naver'],ref_b=model['reference_index'],
                    model_last_return=model['last_return_end'],model_reference=model['reference_time'],
                    baseline_last_bar=m['baseline']['last_bar_end'],baseline_contiguous=contiguous,
                    mean_a=float(av.mean()),mean_b=float(bv.mean()),var_a=float(av.var(ddof=1)),
                    var_b=float(bv.var(ddof=1)),cov=float(np.cov(av,bv,ddof=1)[0,1]))
        out.append(record);history.append((row,pair[0]['exchange_session']))
    return out,dict(gates)


def scenario_cost(qa,qb,config,spread_ticks,slippage_ticks):
    fees=2*(qa*config.stock.fee_per_contract+qb*config.index.fee_per_contract)
    tick_value=qa*config.stock.multiplier*config.stock.tick_size+qb*config.index.multiplier*config.index.tick_size
    return fees+(spread_ticks+2*slippage_ticks)*tick_value


def simulate(rows,spec):
    """Frozen effective-beta cash barriers observed at minute CLOSES only.

    OHLC closes are not fabricated bid/ask prices. No broker or LLM is reachable.
    Scenario entry uses the native integer allocator, conditional cost buffer,
    signed executable-Z, and $150 projected loss limit. No historical margin or
    liquidity certification is claimed. Gaps censor outcomes instead of filling.
    """
    cfg=spec['config'];episodes=[];active=None;armed=True;cooldown=None;previous=None;day=None;gates=Counter()
    for r in rows:
        at=stamp(r['at']);local=at.astimezone(KST);closed=False
        if r['day']!=day:armed=True;day=r['day']
        if active and previous is not None and (at-previous).total_seconds()!=60:
            active.update(outcome='CENSORED_GAP',exit_at=previous.isoformat(),net_scenarios=None)
            episodes.append(active);active=None;closed=True;armed=False
        if active:
            cash=active['qa']*cfg.stock.multiplier*r['a']-active['qb']*cfg.index.multiplier*r['b']
            signed=active['sign']*(cash-active['mean_cash'])/active['std_cash']
            reason=('TARGET_CLOSE' if signed<=spec['target'] else 'STOP_CLOSE' if signed>=spec['stop'] else
                'TIME' if (at-stamp(active['entry_at'])).total_seconds()>=cfg.max_holding_seconds else
                'SESSION' if local.strftime('%H:%M')>=cfg.flatten_time else None)
            gross=active['sign']*(active['entry_cash']-cash)
            active['max_adverse_gross_usd']=min(active['max_adverse_gross_usd'],gross)
            if reason:
                active.update(outcome=reason,exit_at=at.isoformat(),hold_seconds=(at-stamp(active['entry_at'])).total_seconds(),
                    gross_scenario_usd=gross,net_scenarios={name:gross-v for name,v in active['cost_scenarios'].items()})
                episodes.append(active);active=None;closed=True;armed=False;cooldown=at+timedelta(seconds=cfg.cooldown_seconds)
        if not r['ready']:gates['MODEL_NOT_READY']+=1;previous=at;continue
        z=r['signal_z']
        if abs(z)<=spec['rearm'] and active is None:armed=True
        operating=cfg.entry_start<=local.strftime('%H:%M')<cfg.entry_cutoff
        if operating and spec['entry']<=abs(z)<spec['stop']:gates['ENTRY_BAND_BARS']+=1
        if active or closed or not operating or not armed or cooldown and at<cooldown:
            previous=at;continue
        if not spec['entry']<=abs(z)<spec['stop']:previous=at;continue
        if not r['baseline_contiguous']:gates['GAPPED_BASELINE']+=1;previous=at;continue
        sizing=choose_quantities(cfg,r['beta'],r['ref_a'],r['ref_b'],r['a'],r['b'])
        if not sizing['ready']:gates[sizing['reason']]+=1;previous=at;continue
        qa,qb=sizing['naver_quantity'],sizing['index_quantity'];a,b=qa*cfg.stock.multiplier,qb*cfg.index.multiplier
        mu=a*r['mean_a']-b*r['mean_b'];variance=a*a*r['var_a']+b*b*r['var_b']-2*a*b*r['cov']
        if variance<=1e-12:gates['ZERO_EXECUTABLE_VARIANCE']+=1;previous=at;continue
        std=math.sqrt(variance);cash=a*r['a']-b*r['b'];sign=1 if z>0 else -1;execution_z=(cash-mu)/std
        if not spec['entry']<=sign*execution_z<spec['stop']:
            gates['EXECUTION_Z_MISMATCH']+=1;previous=at;continue
        costs={k:scenario_cost(qa,qb,cfg,*v) for k,v in SCENARIOS.items()}
        target=mu+sign*spec['target']*std;stop=mu+sign*spec['stop']*std
        if sign*(cash-target)<=costs['base']*cfg.cost_buffer:gates['SCENARIO_COST_BUFFER']+=1;previous=at;continue
        if not 0<sign*(stop-cash)+costs['base']<=150:gates['SCENARIO_MAX_LOSS']+=1;previous=at;continue
        active={'entry_at':at.isoformat(),'day':r['day'],'session':r['session'],'entry_z':z,'execution_z':execution_z,
            'qa':qa,'qb':qb,'sign':sign,'entry_cash':cash,'mean_cash':mu,'std_cash':std,'beta':r['beta'],
            'hedge_error':sizing['hedge_error'],'gross_notional_usd':sizing['gross_notional'],
            'cost_scenarios':costs,'max_adverse_gross_usd':0.,'net_scenarios':None,'executable_verified':False}
        armed=False;gates['SCENARIO_ENTRIES']+=1;previous=at
    if active:active.update(outcome='CENSORED_END',exit_at=previous.isoformat());episodes.append(active)
    return episodes,dict(gates)


def metrics(episodes):
    completed=[e for e in episodes if not e['outcome'].startswith('CENSORED')]
    count=len(completed);enough=count>=MIN_TRAIN_EPISODES
    scenarios={}
    for s in SCENARIOS:
        vals=[e['net_scenarios'][s] for e in completed];equity=np.r_[0,np.cumsum(vals)]
        scenarios[s]={'sum_usd':float(sum(vals)),'mean_usd':float(np.mean(vals)) if vals else None,
            'worst_trade_usd':min(vals,default=None),
            'closed_trade_drawdown_usd':float(np.max(np.maximum.accumulate(equity)-equity)),
            'mean_lower_2se_usd':float(np.mean(vals)-2*np.std(vals,ddof=1)/math.sqrt(count)) if enough else None}
    return {'entries':len(episodes),'completed':count,'censored':len(episodes)-count,
        'outcomes':dict(Counter(e['outcome'] for e in episodes)),
        'target_close_rate':sum(e['outcome']=='TARGET_CLOSE' for e in completed)/count if enough else None,
        'stop_close_rate':sum(e['outcome']=='STOP_CLOSE' for e in completed)/count if enough else None,
        'mean_hold_seconds':float(np.mean([e['hold_seconds'] for e in completed])) if count else None,
        'max_adverse_gross_usd':min((e['max_adverse_gross_usd'] for e in completed),default=None),
        'scenarios':scenarios,'actual_cost_adjusted_pnl_usd':None,'historically_executable_trades':0}


def choose(training,baseline_id):
    """Past-only choice; no eligibility reward for more signals or Z reduction."""
    ranked=[]
    for sid,es in training.items():
        m=metrics(es);lower=m['scenarios']['stress']['mean_lower_2se_usd']
        if m['completed']>=MIN_TRAIN_EPISODES and len({e['session'] for e in es if not e['outcome'].startswith('CENSORED')})>=5 and lower is not None and lower>0:
            ranked.append((lower,sid))
    return max(ranked)[1] if ranked else baseline_id


def walk_forward(results,days,baseline_id):
    if len(days)<MIN_TRAIN_DAYS+VALIDATION_DAYS+HOLDOUT_DAYS:
        return {'status':'INSUFFICIENT_CHRONOLOGICAL_SESSIONS','folds':[],'holdout_days':[]}
    development=days[:-HOLDOUT_DAYS];holdout=days[-HOLDOUT_DAYS:];folds=[];chosen_episodes=[]
    for start in range(MIN_TRAIN_DAYS,len(development),VALIDATION_DAYS):
        train=set(development[:start]);test=set(development[start:start+VALIDATION_DAYS])
        training={sid:[e for e in es if e['session'] in train and stamp(e['exit_at']).date().isoformat()<=max(train)] for sid,es in results.items()}
        # Signals/positions cannot cross the train/validation boundary: all daily
        # positions were flattened or censored before selection.
        selected=choose(training,baseline_id);oos=[e for e in results[selected] if e['session'] in test]
        folds.append({'train_end':max(train),'validation_start':min(test),'validation_end':max(test),
            'selected_id':selected,'selection_train_metrics':metrics(training[selected]),'validation':metrics(oos)})
        chosen_episodes.extend(oos)
    final_training={sid:[e for e in es if e['session'] in development] for sid,es in results.items()}
    selected=choose(final_training,baseline_id)
    final=[e for e in results[selected] if e['session'] in holdout]
    return {'status':'PRICE_SCENARIO_RESEARCH_ONLY','folds':folds,'validation':metrics(chosen_episodes),
        'selection_frozen_before':holdout[0],'holdout_days':holdout,'selected_id':selected,
        'holdout':metrics(final),'baseline_holdout':metrics([e for e in results[baseline_id] if e['session'] in holdout]),
        'live_promotion_allowed':False}


def completed_sessions(days,asof):
    # Exchange sessions end at 16:00 Chicago, including DST. A currently forming
    # session is diagnostics only and cannot be the last holdout day.
    return [d for d in days if datetime.combine(datetime.fromisoformat(d).date(),time(16),CT)<=asof]


def stationarity(pairs):
    from statsmodels.tsa.stattools import adfuller,kpss
    from statsmodels.stats.multitest import multipletests
    groups={}
    for p in pairs:groups.setdefault(p[0]['exchange_session'],[]).append(p)
    records=[]
    for day,rows in groups.items():
        blocks=[];block=[];prev=None
        for p in rows:
            end=stamp(p[0]['bar_end'])
            if prev and (end-prev).total_seconds()!=60:blocks.append(block);block=[]
            block.append(p);prev=end
        blocks.append(block);block=max(blocks,key=len)
        if len(block)<361:records.append({'session':day,'status':'INSUFFICIENT_CONTIGUOUS_BARS','longest_block':len(block)});continue
        prices=np.array([[p[0]['close'],p[1]['close']] for p in block]);ret=prices[1:]/prices[:-1]-1
        def beta(x):return float(np.cov(x[:,0],x[:,1],ddof=1)[0,1]/np.var(x[:,1],ddof=1))
        fitted=beta(ret[:120]);later=beta(ret[-120:]);ref=prices[0]
        values=prices[121:,0]/ref[0]-1-fitted*(prices[121:,1]/ref[1]-1)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always');adf=adfuller(values,maxlag=5,autolag=None);kp=kpss(values,regression='c',nlags='auto')
        design=np.column_stack((np.ones(len(values)-1),values[:-1]));phi=float(np.linalg.lstsq(design,values[1:],rcond=None)[0][1])
        records.append({'session':day,'status':'DESCRIPTIVE_HOLDOUT_DIAGNOSTIC','longest_block':len(block),
            'beta_train_120':fitted,'beta_last_120':later,'relative_beta_shift':abs(later/fitted-1) if fitted else None,
            'adf_p':float(adf[1]),'kpss_p':float(kp[1]),'kpss_table_bound':bool(caught),'ar1_phi':phi,
            'half_life_minutes_descriptive':math.log(.5)/math.log(phi) if 0<phi<1 and adf[1]<.05 and kp[1]>.05 else None})
    valid=[r for r in records if 'adf_p' in r]
    if valid:
        for r,p in zip(valid,multipletests([r['adf_p'] for r in valid],method='fdr_bh')[1]):r['adf_fdr_p']=float(p)
    return {'records':records,'testable_sessions':len(valid),
        'joint_stationarity_sessions':sum(r['adf_fdr_p']<.05 and r['kpss_p']>.05 for r in valid),
        'beta_shift_over_50pct_sessions':sum(r['relative_beta_shift'] is not None and r['relative_beta_shift']>.5 for r in valid),
        'caution':'Fixed prior 120-return beta residual, not level cointegration; descriptive tests do not prove future reversion. KPSS probabilities may be table bounds.'}


def run(pairs,config,quality,out):
    out=Path(out);out.mkdir(parents=True,exist_ok=False);specs=specifications(config);all_results={};summary=[]
    for bw,lb in product(BETA_WINDOWS,LOOKBACKS):
        rows,gates=features(pairs,replace(config,beta_window=bw,baseline_window=lb))
        print(json.dumps({'features':[bw,lb],'bars':len(rows),'ready':sum(r['ready'] for r in rows)}),flush=True)
        for spec in (s for s in specs if s['beta_window']==bw and s['lookback']==lb):
            es,counts=simulate(rows,spec);all_results[spec['id']]=es
            summary.append({k:v for k,v in spec.items() if k!='config'}|{'metrics':metrics(es),'gates':counts})
        (out/f'features-{bw}-{lb}.jsonl').write_text('\n'.join(json.dumps(r) for r in rows),encoding='utf-8')
    days=sorted({p[0]['exchange_session'] for p in pairs});baseline='b60-l60-e2-t0.5-s3.5'
    # Re-running an archived dataset tomorrow must not promote its partial last
    # session to a completed holdout. Freeze selection at the captured bar cutoff.
    asof=stamp(pairs[-1][0]['bar_end']);closed_days=completed_sessions(days,asof)
    closed_results={sid:[e for e in es if e['session'] in closed_days] for sid,es in all_results.items()}
    wfo=walk_forward(closed_results,closed_days,baseline);holdout=set(wfo.get('holdout_days',[]))
    for s in summary:
        s['closed_session_metrics']=metrics(closed_results[s['id']])
        s['holdout']=metrics([e for e in closed_results[s['id']] if e['session'] in holdout])
    report={'mode':'RECALIBRATION_PRICE_RESEARCH_NO_ORDERS','created_at':datetime.now(timezone.utc).isoformat(),
        'pair':[config.stock.symbol,config.index.symbol],'data_first':pairs[0][0]['bar_end'],'data_last':pairs[-1][0]['bar_end'],
        'aligned_bars':len(pairs),'exchange_sessions':len(days),'grid_size':len(specs),'baseline_id':baseline,
        'selection_cutoff':asof.isoformat(),
        'completed_sessions_for_selection':closed_days,'excluded_ongoing_sessions':sorted(set(days)-set(closed_days)),
        'initialization':'native per KST operating day; first available >=08:15 seeded only with earlier same-day bars; late live restart differs',
        'quality':quality,'assumptions':{'fees':'2 USD per contract per side, sensitivity only for history; 2 M2K + 1 MYM => 12 USD',
            'spreads_and_slippage_ticks':SCENARIOS,'fx_krw_per_usd_scenario':100000000/config.max_gross_notional,
            'historical_execution_quotes':False,'historical_pit':False,'barrier_basis':'minute closes; intraminute first-touch and fills UNKNOWN',
            'drawdown_basis':'closed trade equity and observed-minute adverse excursion; censored gaps excluded from dollar estimates'},
        'parameter_results':summary,'walk_forward':wfo,'stationarity':stationarity(pairs),
        'decision':'KEEP_EXISTING_UNQUALIFIED','live_settings_changed':False,
        'reason':'No verified executable OOS; parameter search does not authorize live deployment. Profitability UNESTIMABLE.',
        'STRATEGY_E2E_SUCCESS':False,'nh_orders':0}
    # Explicitly report which training intervals never reached a selection sample.
    report['grid_sample_diagnostics']={'max_completed_closed_session_episodes':max(s['closed_session_metrics']['completed'] for s in summary),
        'settings_with_30_completed':sum(s['closed_session_metrics']['completed']>=30 for s in summary)}
    report['report_hash']=digest(report)
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    (out/'episodes.json').write_text(json.dumps(all_results),encoding='utf-8')
    return report


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--history',required=True);p.add_argument('--discovery',required=True)
    p.add_argument('--clock',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    d=json.loads(Path(a.discovery).read_text());clock=json.loads(Path(a.clock).read_text());cfg=config_for(d,{'M2K':2,'MYM':2})
    pairs,quality=load_history(a.history,{r:d['contracts'][r]['master'] for r in ('M2K','MYM')},clock)
    r=run(pairs,cfg,quality,a.out)
    print(json.dumps({k:r[k] for k in ('aligned_bars','exchange_sessions','grid_size','decision')},indent=2))
