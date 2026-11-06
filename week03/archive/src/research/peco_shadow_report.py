"""As-of shadow attribution and conservative next-quote local simulation.

Never sends orders. S2 is conditional on S1's candidate/reference path, not an
independent re-optimization or a claimed NH fill. Missing coverage stays unknown.
"""
from collections import Counter
from datetime import timedelta
from decimal import Decimal
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import mean
from ..common import stamp, iso, KST, digest
from ..llm.peco_semantic import signal_id
from ...llm_shadow import read_events, save, write_csv


def quote_ok(q):
    try:
        bid,ask=float(q['bid']),float(q['ask'])
        age=(stamp(q['received_at'])-stamp(q['observed_at'])).total_seconds()
        return all(math.isfinite(x) for x in (bid,ask)) and 0<bid<=ask and 0<=age<=10
    except (ValueError,KeyError,TypeError): return False


def market_open(at):
    kst=stamp(at).astimezone(KST)
    return kst.weekday()<5 and 8<=kst.hour<24


def movement(price,entry,side):
    return float((Decimal(str(price))-Decimal(str(entry)))*Decimal(100)*side)


def simulate(c, result, quotes, events, config, session, state):
    """One contract, same fixed risk/cost limits; quotes imply estimates only."""
    response=result['record']['response']; r=result['record']
    available=max(stamp(r['completed_at']),stamp(result['used_at']))
    expires=stamp(c['signal_expires_at'])
    if available>=expires: return {'s2_status':'NOT_EXECUTABLE_SIGNAL_EXPIRED','s2_net_pnl_usd':None}
    if r.get('status')!='OK': return {'s2_status':'ABSTAIN_TECHNICAL','s2_net_pnl_usd':0.0}
    if response['decision']!='ALLOW': return {'s2_status':'FILTERED','s2_net_pnl_usd':0.0}
    side=1 if c['direction']=='LONG' else -1
    observations=[x for x in events if x.get('event')=='probability_observation' and
                  x.get('session_id')==c['session_id']]
    states=[x for x in events if x.get('event')=='political_signal_state' and x.get('session_id')==c['session_id']]
    entry=None; pending_exit=None; last_quote=None
    for q in quotes:
        now=stamp(q['received_at'])
        if now<=available: continue
        day=now.astimezone(KST).date().isoformat()
        prior=[x['observation'] for x in observations if stamp(x['observation']['received_at'])<=now]
        obs=prior[-1] if prior else None
        usable=(obs and obs.get('ok') and 0<=(now-stamp(obs['received_at'])).total_seconds()<=config['pm_interval']*1.5+15)
        if entry is None:
            if now>expires: break
            if (not quote_ok(q) or stamp(q['observed_at'])<available or not market_open(now)
                    or not stamp(session['start'])<=now<stamp(session['entry_cutoff'])): continue
            if not usable or (float(obs['p'])-c['reference_probability'])*side<config['threshold_pp']/100-1e-10: continue
            latest=[x for x in states if stamp(x['at'])<=now]
            if latest and latest[-1].get('reference_generation',c['reference_generation'])!=c['reference_generation']:
                return {'s2_status':'NOT_EXECUTABLE_REFERENCE_CHANGED','s2_net_pnl_usd':None}
            if state.get('occupied_until') and now<=stamp(state['occupied_until']):
                return {'s2_status':'RISK_EXISTING_POSITION','s2_net_pnl_usd':0.0}
            if state.get('last_exit') and now<stamp(state['last_exit'])+timedelta(minutes=config['cooldown_min']):
                return {'s2_status':'RISK_COOLDOWN','s2_net_pnl_usd':0.0}
            if config['max_entries']>0 and state['entries'].get(day,0)>=config['max_entries']:
                return {'s2_status':'RISK_DAILY_ENTRY_LIMIT','s2_net_pnl_usd':0.0}
            if config['daily_loss_usd']>0 and state['pnl'].get(day,0)<=-config['daily_loss_usd']:
                return {'s2_status':'RISK_DAILY_LOSS_LIMIT','s2_net_pnl_usd':0.0}
            if (float(q.get('bid_qty',0))<1 or float(q.get('ask_qty',0))<1
                    or (float(q['ask'])-float(q['bid']))*100>config['max_spread_ticks']+1e-8): continue
            entry={'price':float(q['ask'] if side==1 else q['bid']),'at':now,'day':day}
            state['entries'][day]=state['entries'].get(day,0)+1
            last_quote=now
            continue
        if last_quote and (now-last_quote).total_seconds()>max(15,config['risk_interval']*3):
            state['occupied_until']=session['end']
            return {'s2_status':'NOT_ESTIMABLE_QUOTE_GAP_WITH_POSITION','s2_net_pnl_usd':None}
        last_quote=now
        if pending_exit and quote_ok(q) and now>pending_exit[0] and stamp(q['observed_at'])>=pending_exit[0] and market_open(now):
            price=float(q['bid'] if side==1 else q['ask'])
            gross=movement(price,entry['price'],side); net=round(gross-2*config['commission_per_side'],8)
            state['pnl'][entry['day']]=state['pnl'].get(entry['day'],0)+net
            state['last_exit']=iso(now);state['occupied_until']=iso(now)
            return {'s2_status':'ESTIMATED_NEXT_QUOTE','s2_entry_at':iso(entry['at']),
                    's2_entry_price':entry['price'],'s2_exit_at':iso(now),'s2_exit_price':price,
                    's2_exit_reason':pending_exit[1],'s2_gross_pnl_usd':gross,'s2_net_pnl_usd':net,
                    's2_fill_source':'COUNTERFACTUAL_LOCAL_SIMULATION', 's2_quantity':1}
        reason=None
        if now>=stamp(session['flatten_at']): reason='session_end_or_stop'
        elif now-entry['at']>=timedelta(minutes=config['hold_min']): reason='maximum_holding'
        elif not usable: reason='political_data_unavailable'
        elif not quote_ok(q): reason='oil_quote_unavailable'
        elif (float(obs['p'])-c['reference_probability'])*side<=1e-10: reason='political_probability_returned_to_reference'
        else:
            pnl=movement(float(q['bid'] if side==1 else q['ask']),entry['price'],side)
            if pnl<=-config['stop_ticks']: reason='stop_loss'
            elif pnl>=config['take_ticks']: reason='take_profit'
            elif config['daily_loss_usd']>0 and state['pnl'].get(entry['day'],0)+pnl-2*config['commission_per_side']<=-config['daily_loss_usd']:
                reason='daily_loss_limit'
        if reason and not pending_exit: pending_exit=(now,reason)
    if entry:
        state['occupied_until']=session['end']
        return {'s2_status':'NOT_ESTIMABLE_EXIT_NOT_OBSERVED','s2_net_pnl_usd':None}
    return {'s2_status':'NOT_EXECUTABLE_NO_ELIGIBLE_QUOTE','s2_net_pnl_usd':None}


def report(source, output):
    source,output=Path(source),Path(output)
    manifest=json.loads((output/'run_manifest.json').read_text(encoding='utf-8'))
    if Path(manifest['source_directory']).resolve()!=source.resolve():
        raise ValueError('report_source_directory_mismatch')
    s1=manifest['s1']; session=s1['session']; cfg=s1['config']
    candidates=read_events(output/'political_candidates.jsonl')
    judgments=read_events(output/'llm_judgments.jsonl')
    by_id={c['signal_id']:c for c in candidates}
    events=read_events(source/'events.jsonl')
    events=[e for e in events if e.get('session_id')==session['id']]
    trades={}; orders=[]; fills=[]; entry_blocks={}
    for e in events:
        if e.get('event')=='trade_completed' and e.get('trade',{}).get('completion')=='CLOSED':
            t=e['trade']
            try: trades[signal_id(session['id'],t['signal'])]=t
            except (KeyError,TypeError): pass
        if e.get('event')=='order_intent': orders.append(e)
        if e.get('event')=='fill_confirmed': fills.append(e)
        if e.get('event')=='entry_assessment' and e.get('candidate'):
            try:
                sid=signal_id(session['id'],e['candidate'])
                if sid in by_id:
                    entry_blocks.setdefault(sid,set()).update(e.get('blockers',[]))
            except (KeyError,TypeError,ValueError): pass
    quotes=[]
    if (source/'quotes.csv').exists():
        with (source/'quotes.csv').open(encoding='utf-8-sig',newline='') as f:
            quotes=sorted(csv.DictReader(f),key=lambda q:stamp(q['received_at']))
    rows=[]; sim_states={}; grouped={}
    for result in sorted(judgments,key=lambda v:(v['experiment'],stamp(by_id[v['record']['signal_id']]['signal_created_at']))):
        r=result['record']; c=by_id[r['signal_id']]; exp=result['experiment']; t=trades.get(c['signal_id'],{})
        if digest({k:v for k,v in r.items() if k!='record_hash'})!=r.get('record_hash'):
            raise ValueError('judgment_hash_mismatch')
        entry=t.get('legs',{}).get('entry',{}); exit_leg=t.get('legs',{}).get('exit',{})
        # Full trade candidate identity is used, not legacy integer candidate ID alone.
        submission=entry.get('submitted_at')
        if not submission:
            matches=[o for o in orders if str(o.get('signal_id'))==c['candidate_id'] and
                     o.get('purpose')=='entry' and stamp(c['signal_created_at'])<=stamp(o.get('submitted_at',o['at']))<=stamp(c['signal_expires_at'])]
            submission=matches[0].get('submitted_at',matches[0]['at']) if len(matches)==1 else None
        available=max(stamp(r['completed_at']),stamp(result['used_at']))
        timely=bool(submission and available<=stamp(submission))
        comparable=t.get('estimated_net_pnl_usd')  # identical fixed commission model for S1 and S2
        actual=t.get('net_pnl_usd') if t.get('fees_verified') else None
        valid=r.get('status')=='OK'; blocked=r['response']['decision'] in ('VETO','ABSTAIN')
        attributable=valid and comparable is not None
        state=sim_states.setdefault(exp,{'entries':{},'pnl':{}})
        if t:
            simulated=simulate(c,result,quotes,events,cfg,session,state)
        else:
            simulated={'s2_status':'NOT_ESTIMABLE_NO_COMPLETED_S1_MATCH','s2_net_pnl_usd':None}
        row={'experiment':exp,'signal_id':c['signal_id'],'data_kind':c['data_kind'],'mode':c['mode'],
            'direction':c['direction'],'signal_created_at':c['signal_created_at'],
            's1_observed_entry_blockers':json.dumps(sorted(entry_blocks.get(c['signal_id'],set())),ensure_ascii=False),
            'signal_decision_at':c['signal_decision_at'],'llm_started_at':r['started_at'],
            'llm_completed_at':r['completed_at'],'llm_used_at':result['used_at'],
            's1_order_submitted_at':submission,'available_before_s1_order':timely,
            'llm_decision':r['response']['decision'],'llm_status':r['status'],'llm_error':r.get('error_code'),
            'latency_ms':r.get('latency_ms'),'cache_hit':result['cache_hit'],'inference_kind':r['inference_kind'],
            'evidence_citation_valid':valid,'s1_trade_id':t.get('id'),
            's1_entry_price':entry.get('fill',{}).get('price'),'s1_exit_price':exit_leg.get('fill',{}).get('price'),
            's1_actual_net_pnl_usd':actual,'s1_comparison_net_pnl_usd':comparable,
            's1_fill_kind':('SYNTHETIC_BROKER_FIXTURE' if c['data_kind']=='SYNTHETIC' else
                            'NH_DEMO_CONFIRMED' if c['mode']=='demo' else 'REPLAY_OR_UNVERIFIED_LOG') if t else 'NONE',
            'matched_loss_avoided_usd':max(0,-comparable) if attributable and blocked else None,
            'matched_profit_missed_usd':max(0,comparable) if attributable and blocked else None,
            'timely_loss_avoided_usd':max(0,-comparable) if attributable and blocked and timely else None,
            'timely_profit_missed_usd':max(0,comparable) if attributable and blocked and timely else None,
            'matched_attribution_is_executable':timely,'order_authority':False,**simulated}
        rows.append(row)
    fields=list(dict.fromkeys(k for r in rows for k in r)) or ['experiment','signal_id','s2_status']
    write_csv(output/'shadow_comparison.csv',fields,rows)
    for exp in manifest['experiments']:
        group=[r for r in rows if r['experiment']==exp]
        known=[r for r in group if r['s1_order_submitted_at']]
        eligible=[r for r in group if r['s1_trade_id']]
        estimate_ok=bool(eligible) and all(r['s2_net_pnl_usd'] is not None for r in eligible)
        grouped[exp]={'candidates':len(group),'decisions':dict(Counter(r['llm_decision'] for r in group)),
            'valid_judgments':sum(r['llm_status']=='OK' for r in group),
            'available_before_order_rate':sum(r['available_before_s1_order'] for r in known)/len(known) if known else None,
            'mean_latency_ms':mean([r['latency_ms'] for r in group if r['latency_ms'] is not None]) if any(r['latency_ms'] is not None for r in group) else None,
            'cache_hits':sum(r['cache_hit'] for r in group),
            'json_or_schema_errors':sum(r['llm_error'] in ('JSONDecodeError','llm_schema_fields','llm_schema_enum','llm_schema_text','llm_schema_array') for r in group),
            'completed_s1_matches':len(eligible),'s1_comparison_net_usd':sum(r['s1_comparison_net_pnl_usd'] for r in eligible if r['s1_comparison_net_pnl_usd'] is not None) if eligible else None,
            's2_executable_estimate_status':'ESTIMATED_CONDITIONAL_ON_S1_CANDIDATES' if estimate_ok else 'NOT_ESTIMABLE',
            's2_net_usd':sum(r['s2_net_pnl_usd'] for r in eligible) if estimate_ok else None,
            'matched_loss_avoided_usd':sum(r['matched_loss_avoided_usd'] or 0 for r in group),
            'matched_profit_missed_usd':sum(r['matched_profit_missed_usd'] or 0 for r in group),
            'timely_loss_avoided_usd':sum(r['timely_loss_avoided_usd'] or 0 for r in group),
            'timely_profit_missed_usd':sum(r['timely_profit_missed_usd'] or 0 for r in group),
            'repeated_independent_inference_consistency':'NOT_MEASURED_CACHE_REUSE_IS_NOT_NEW_INFERENCE'}
        grouped[exp]['json_or_schema_error_rate']=grouped[exp]['json_or_schema_errors']/len(group) if group else None
        grouped[exp]['schema_and_citation_valid_rate']=grouped[exp]['valid_judgments']/len(group) if group else None
    summary={'mode':'SHADOW_ONLY','order_authority':False,'candidate_count':len(candidates),
        'source_data_kind':s1['data_kind'],'s1_order_intents':len(orders),'s1_fill_confirmations':len(fills),
        's1_completed_trades':len(trades),'experiments':grouped,
        'observed_execution_blockers_by_candidate':{k:sorted(v) for k,v in entry_blocks.items()},
        'execution_blocker_candidate_counts':dict(Counter(reason for reasons in entry_blocks.values() for reason in reasons)),
        'E0':'Original S1; no model calls or changes to original orders',
        'cost_model':{'commission_per_side_usd':cfg['commission_per_side'],'spread':'bid/ask included','extra_slippage_ticks':0,
                      'assumption':'Immediate one-contract next-quote liquidity; not verified NH fills'},
        'scope':'Same S1 candidate/reference path, independent S2 exposure/entry/loss/cooldown limits. No independent reference-reset strategy claim.',
        'execution_gate_policy':cfg.get('execution_gate_policy','LEGACY_UNVERIFIED'),
        'critical_findings':(
            ['Source-price freshness entry gate not declared in this legacy run.']
            if cfg.get('execution_gate_policy')!='source_price_verified_v1' else []) + (
            ['This run explicitly disables a daily entry or loss limit.']
            if cfg['max_entries']==0 or cfg['daily_loss_usd']==0 else []),
        'limitations':['Gamma source quote time remains unverified.',
                       'Late matched loss/profit attribution is descriptive, not an actionable pretrade filter.',
                       'No quote path or no completed S1 match => NOT_ESTIMABLE; real and synthetic are separate.',
                       'Zero extra slippage is an explicit research assumption, not an observed execution guarantee.']}
    save(output/'validation_summary.json',summary)
    (output/'report.md').write_text('# PECO Local LLM Shadow 실행 결과\n\n'
        f"- 후보 {len(candidates)}건; S1 주문 intent {len(orders)}건; 체결 확인 {len(fills)}건.\n"
        '- S2는 실제 NH 체결이 아니며 LLM 완료·사용 시각 이후 호가로만 추정한다.\n'
        '- 사후 평가와 실행 가능 추정을 구분한다. 원천 확률 시각 미검증·자료 부족은 LLM으로 해소되지 않는다.\n\n'
        '```json\n'+json.dumps(grouped,ensure_ascii=False,indent=2)+'\n```\n',encoding='utf-8')
    return summary


def main(argv=None):
    p=argparse.ArgumentParser(description='Offline PECO S1/S2 comparison; no model or broker calls')
    p.add_argument('--source',required=True);p.add_argument('--output',required=True)
    args=p.parse_args(argv)
    from ..data.collection_store import process_lock
    with process_lock(args.output):
        print(json.dumps(report(args.source,args.output),ensure_ascii=False,indent=2))


if __name__=='__main__': main()
