"""Chronological native-engine replay; price excursions are not executable OOS.

Predeclared sufficiency: >=5 exchange sessions, >=1,000 OOS bars and >=30
nonoverlapping completed executable episodes. No tuning after seeing results.
Historical REST closes alone cannot establish quote/PIT/cost-adjusted expectancy.
"""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from statistics import mean
import json
from pathlib import Path

from .market import SOURCE, KST
from .market_data import normalize, align, snapshot
from week03.archive.src.common import digest, stamp
from opportunity.engine import OpportunityEngine
from opportunity.models import EngineConfig, Instrument
from opportunity.sizing import choose_quantities
from opportunity.statistics import spread_value

MIN_SESSIONS=5
MIN_OOS_BARS=1000
MIN_EPISODES=30


def config_for(discovery,fees=None,roots=('M2K','MYM'),*,entry_start='08:15',entry_cutoff='22:20',
               flatten_time='23:20',max_holding_seconds=3600,entry_z=2.0,exit_z=0.5,stop_z=3.5,candidate_ttl_seconds=30):
    instruments=[]
    if len(roots)!=2 or roots[0]==roots[1]:raise ValueError('PAIR_ROOTS_REQUIRED')
    for root in roots:
        item=discovery['contracts'][root]
        if item.get('status')!='READ_VERIFIED':raise ValueError('PRODUCT_UNVERIFIED_'+root)
        c=item['master']
        exp=next(r['occurs1_exp_dt'] for r in item['expiry'] if r['occurs1_sym']==c['code'])
        expiry=datetime.strptime(exp,'%Y%m%d').date().isoformat()
        fee=(fees or {}).get(root)
        instruments.append(Instrument(symbol=c['code'],name=c['enam'],multiplier=c['multiplier'],
            tick_size=c['tick'],fee_per_contract=fee,fee_source='NH current tariff; estimate, not account fee certification' if fee else None,
            max_contracts=30,contract_month=expiry[:7],expiry_date=expiry))
    # Default keeps the original 3,600-second holding policy, thresholds, sizing and costs.
    # Window/holding/threshold overrides are explicit CLI choices recorded in the config hash.
    return EngineConfig(naver=instruments[0],index=instruments[1],max_gross_notional=100000000/discovery['usdkrw'],
                        entry_start=entry_start,entry_cutoff=entry_cutoff,flatten_time=flatten_time,
                        max_holding_seconds=max_holding_seconds,entry_z=entry_z,exit_z=exit_z,stop_z=stop_z,
                        candidate_ttl_seconds=candidate_ttl_seconds)


def load_history(path,contracts,evidence):
    maps={};counts={}
    for root,c in contracts.items():
        observed={};totals=Counter()
        for line in (Path(path)/(root+'.jsonl')).read_text(encoding='utf-8').splitlines():
            record=json.loads(line)
            _,stats=normalize(record['raw'],c,stamp(record['received_at']),evidence,
                first_seen=observed,historical_research=True)
            totals.update(stats)
        maps[root]=observed;counts[root]=dict(totals)
    first,second=list(contracts)[:2]
    paired,quality=align(maps[first],maps[second])
    return paired,{**quality,'excluded':counts,'source':'NH_DEMO_historical_REST',
                   'historical_first_availability_verified':False,'historical_bid_ask_available':False}


def qualify(episodes,observations,sessions,quality):
    completed=[e for e in episodes if not e['outcome'].startswith('CENSORED')]
    executable=[e for e in completed if e.get('executable') is True and e.get('net_usd') is not None]
    blockers=[]
    if len(sessions)<MIN_SESSIONS:blockers.append('INSUFFICIENT_OOS_SESSIONS')
    if observations<MIN_OOS_BARS:blockers.append('INSUFFICIENT_OOS_BARS')
    if len(executable)<MIN_EPISODES:blockers.append('INSUFFICIENT_EXECUTABLE_INDEPENDENT_EPISODES')
    if not quality.get('historical_first_availability_verified'):blockers.append('HISTORICAL_PIT_UNVERIFIED')
    if not quality.get('historical_bid_ask_available'):blockers.append('HISTORICAL_QUOTES_UNAVAILABLE')
    if not quality.get('historical_costs_verified'):blockers.append('HISTORICAL_COSTS_UNVERIFIED')
    if not quality.get('historical_fx_verified'):blockers.append('HISTORICAL_FX_UNVERIFIED')
    # A positive arithmetic average alone is insufficient: require a positive
    # conservative two-standard-error lower bound (no invented probability).
    lower=None
    if len(executable)>=MIN_EPISODES:
        from statistics import stdev
        values=[e['net_usd'] for e in executable]
        lower=mean(values)-2*stdev(values)/(len(values)**.5)
        if lower<=0:blockers.append('NET_EDGE_NOT_ESTABLISHED')
    enough=len(completed)>=MIN_EPISODES
    return {'status':'PASS' if not blockers else 'DATA_INSUFFICIENT','blockers':blockers,
        'independent_price_episodes':len(completed),'independent_executable_episodes':len(executable),
        'target_first_rate':sum(e['outcome']=='TARGET' for e in completed)/len(completed) if enough else None,
        'stop_first_rate':sum(e['outcome']=='STOP' for e in completed)/len(completed) if enough else None,
        'rates_basis':'historical simulation only; NOT observed fill/strategy success rate',
        'net_expectancy_usd':mean(e['net_usd'] for e in executable) if len(executable)>=MIN_EPISODES else None,
        'net_edge_lower_bound_usd':lower,'max_executable_loss_usd':min((e['net_usd'] for e in executable),default=None)}


def replay(pairs,config,quality,now):
    engine=OpportunityEngine(config);gates=Counter();observations=[];episodes=[];active=None
    previous=None;cooldown=None;armed=True;sessions=set()
    for pair in pairs:
        end=stamp(pair[0]['bar_end']);session=pair[0]['exchange_session'];sessions.add(session)
        # Offline replay uses theoretical bar availability explicitly. Never publish
        # these rows as live candidates or claim the historical receipt was observed.
        observed=end+timedelta(seconds=2)
        row=snapshot(pair,observed)
        gap=previous is not None and (end-previous).total_seconds()!=60
        if gap and active:
            active.update(outcome='CENSORED_GAP',exit_time=previous.isoformat(),net_usd=None,executable=False)
            episodes.append(active);active=None;armed=False
        result=engine.update(row);gates[result['reason']]+=1
        metrics=result.get('metrics')
        if metrics:
            z=metrics['z_score'];model=engine.model;baseline=metrics['baseline']
            observations.append({'bar_end':end.isoformat(),'signal_z':z,'beta':model['beta'],
                'r_squared':model['r_squared'],'baseline_last_bar':baseline['last_bar_end'],
                'beta_last_return':model['last_return_end'],'reason':result['reason']})
            if stamp(baseline['last_bar_end'])>=end or stamp(model['last_return_end'])>=end:
                raise ValueError('OOS_LOOKAHEAD')
            closed=False
            if active:
                frozen=active['frozen'];spread=spread_value(row.stock.close,row.index.close,
                    frozen['beta'],frozen['reference_naver'],frozen['reference_index'])
                signed=active['sign']*(spread-frozen['mean'])/frozen['std']
                outcome=('STOP' if signed>=config.stop_z else 'TARGET' if signed<=config.exit_z else
                    'TIME' if (end-stamp(active['entry_time'])).total_seconds()>=config.max_holding_seconds else
                    'SESSION' if end.astimezone(KST).strftime('%H:%M')>=config.flatten_time else None)
                if outcome:
                    active.update(outcome=outcome,exit_time=end.isoformat(),
                        hold_seconds=(end-stamp(active['entry_time'])).total_seconds(),net_usd=None,executable=False)
                    episodes.append(active);active=None;closed=True;cooldown=end+timedelta(seconds=config.cooldown_seconds)
            if abs(z)<=config.rearm_z and active is None:armed=True
            if (not active and not closed and armed and (cooldown is None or end>=cooldown) and
                engine._entry_problem(row.observed_at) is None and config.entry_z<=abs(z)<config.stop_z):
                sizing=choose_quantities(config,model['beta'],model['reference_naver'],model['reference_index'],
                                         row.stock.close,row.index.close)
                if sizing['ready']:
                    frozen={**baseline,'beta':model['beta'],'reference_naver':model['reference_naver'],
                            'reference_index':model['reference_index']}
                    active={'entry_time':end.isoformat(),'entry_z':z,'sign':1 if z>0 else -1,
                        'direction':'SHORT_SPREAD' if z>0 else 'LONG_SPREAD','frozen':frozen,
                        'sizing_diagnostic':sizing,'execution_z':None,'net_usd':None,'executable':False}
                    armed=False
        previous=end
    if active:
        active.update(outcome='CENSORED_END',exit_time=previous.isoformat());episodes.append(active)
    qualification=qualify(episodes,len(observations),sessions,quality)
    report={'schema_version':1,'pair':[config.stock.symbol,config.index.symbol],
        'created_at':now.isoformat(),'config_hash':digest(config.to_dict()),'data_cutoff':previous.isoformat() if previous else None,
        'clock_semantics_verified':True,'mode':'HISTORICAL_PRICE_RESEARCH_NO_ORDERS',
        'method':'native OpportunityEngine; past-only 60 one-minute return OLS; rolling past 60 spread baseline',
        'daily_exposure_beta_used_for_signal':False,'training_bars':config.beta_window+1,
        'oos_bars':len(observations),'exchange_sessions':len(sessions),
        'entry_band_observations':sum(config.entry_z<=abs(r['signal_z'])<config.stop_z for r in observations),
        'z_min':min((r['signal_z'] for r in observations),default=None),
        'z_max':max((r['signal_z'] for r in observations),default=None),
        'gate_counts':dict(gates),'quality':quality,'qualification':qualification,
        'observations':observations,'episodes':episodes,'natural_live_candidates':0,'nh_orders':0}
    report['report_hash']=digest(report)
    return report


def require_qualification(report,config,now):
    check=deepcopy(report);expected=check.pop('report_hash',None)
    if expected!=digest(check):raise ValueError('OOS_REPORT_TAMPERED')
    if report['config_hash']!=digest(config.to_dict()):raise ValueError('OOS_CONFIG_MISMATCH')
    if not 0<=(now-stamp(report['created_at'])).total_seconds()<=86400:raise ValueError('OOS_FUTURE_OR_STALE')
    if stamp(report['data_cutoff'])>stamp(report['created_at']):raise ValueError('OOS_FUTURE_DATA')
    if not 0<=(now-stamp(report['data_cutoff'])).total_seconds()<=86400:raise ValueError('OOS_DATA_STALE')
    if report.get('mode')!='ARCHIVED_LIVE_QUOTE_REPLAY_NO_ORDERS':raise ValueError('EXECUTABLE_REPLAY_REQUIRED')
    if report['qualification']['status']!='PASS':raise ValueError('INTRADAY_OOS_NOT_QUALIFIED')
    q=qualify(report['episodes'],report['oos_bars'],range(report['exchange_sessions']),report['quality'])
    if q!=report['qualification'] or q['status']!='PASS':raise ValueError('OOS_QUALIFICATION_MISMATCH')
    return True


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--history',required=True);p.add_argument('--discovery',required=True)
    p.add_argument('--clock',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    discovery=json.loads(Path(a.discovery).read_text());clock=json.loads(Path(a.clock).read_text())
    config=config_for(discovery,{'M2K':2,'MYM':2})
    contracts={r:discovery['contracts'][r]['master'] for r in ('M2K','MYM')}
    pairs,quality=load_history(a.history,contracts,clock)
    report=replay(pairs,config,quality,datetime.now(timezone.utc))
    Path(a.out).write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('observations','episodes','quality')},indent=2))
