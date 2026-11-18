"""CLI: data audit -> fixed baseline -> train search -> validation -> sealed test.

No live order support by design. Model makes ONLY research proposals; actual
proposal changes are compared on matched historical sessions and audited.
"""
from __future__ import annotations
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import random
import statistics
from .core import BASELINE, Costs, group_bars, read_bars, read_sessions, run_proposal, validate_window
from .research_agent import call_model, preregistered


def paired_bootstrap(diffs,seed=91,reps=2500):
    if len(diffs)<2:return None
    rng=random.Random(seed)
    values=sorted(sum(rng.choices(diffs,k=len(diffs)))/len(diffs) for _ in range(reps))
    return [round(values[int(reps*.025)],4),round(values[int(reps*.975)],4)]


def summary(result,baseline):
    days=sorted(set(result['daily_net_usd']) & set(baseline['daily_net_usd']))
    diffs=[result['daily_net_usd'][d]-baseline['daily_net_usd'][d] for d in days]
    vals=[result['daily_net_usd'][d] for d in days]
    trades=result['trades'];n=len(trades)
    equity=peak=mdd=0
    for v in vals:
        equity+=v;peak=max(peak,equity);mdd=max(mdd,peak-equity)
    return {'eligible_sessions':len(days),'trade_count':n,'traded_sessions':len({t['london_date'] for t in trades}),
            'net_usd':round(sum(vals),4),'mean_session_usd':round(statistics.mean(vals),4) if vals else None,
            'win_rate':round(sum(t['net_usd']>0 for t in trades)/n,4) if n else None,
            'mdd_usd':round(mdd,4),'paired_baseline_delta_usd':round(sum(diffs),4),
            'paired_delta_mean_95ci':paired_bootstrap(diffs),
            'total_assumed_cost_usd':round(sum(t['cost_usd'] for t in trades),4),
            'excluded':result['excluded']}


def split(sessions):
    s=sorted(sessions,key=lambda x:x.london_date)
    if len(s)<5:raise ValueError('INSUFFICIENT_ELIGIBLE_SESSIONS')
    a=max(1,int(len(s)*.6));b=max(a+1,int(len(s)*.8))
    if b>=len(s):b=len(s)-1
    return {'train':s[:a],'validation':s[a:b],'test':s[b:]}


def sha_file(path):
    data=Path(path).read_bytes()
    return hashlib.sha256(data).hexdigest()


def screened_sessions(bars, sessions):
    """Shared, outcome-independent eligibility screen for research and evaluation.

    The same exact eligible dates determine the train/validation/test split and
    the LLM's training context. Test bars may be checked for data *availability*,
    but test outcomes are never computed here.
    """
    idx=group_bars(bars)
    eligible=[];rejected={}
    for s in sessions:
        try:
            start=s.open_time-timedelta(minutes=30)
            rows=[idx[(s.symbol,start+timedelta(minutes=i))] for i in range(91)]
            validate_window(s,rows)
            eligible.append(s)
        except (KeyError,ValueError) as exc:
            rejected[s.london_date.isoformat()]=str(exc) if isinstance(exc,ValueError) else 'INCOMPLETE_91_MINUTE_WINDOW'
    if len({s.london_date for s in eligible})!=len(eligible):
        raise ValueError('DUPLICATE_ELIGIBLE_DATE')
    return idx,eligible,rejected


def build_train_context(idx, train_sessions, base_cost):
    """Model-visible empirical features, computed ONLY from frozen training dates."""
    if not train_sessions:raise ValueError('EMPTY_TRAIN_CONTEXT')
    ranges=[];atr_ticks=[];volume_ratios=[];post_open_10m=[]
    for s in train_sessions:
        start=s.open_time-timedelta(minutes=30)
        rows=[idx[(s.symbol,start+timedelta(minutes=i))] for i in range(91)]
        validate_window(s,rows)
        pre=rows[:30];opening=rows[30:35]
        ranges.append((max(b.high for b in opening)-min(b.low for b in opening))/.10)
        atr_ticks.append(sum(b.high-b.low for b in pre)/30/.10)
        v0=sum(b.volume for b in pre)/30
        v1=sum(b.volume for b in opening)/5
        if v0>0:volume_ratios.append(v1/v0)
        post_open_10m.append((rows[45].close-rows[35].close)/.10)

    def stats(values):
        if not values:return None
        return {'n':len(values),'mean':round(statistics.mean(values),3),
                'median':round(statistics.median(values),3),
                'min':round(min(values),3),'max':round(max(values),3)}

    btrain=run_proposal(train_sessions,idx,BASELINE,base_cost)
    trades=btrain['trades']
    return {
        'train_period':[train_sessions[0].london_date.isoformat(),train_sessions[-1].london_date.isoformat()],
        'verified_train_sessions':len(train_sessions),
        'macro_event_sessions':sum(s.macro_event for s in train_sessions),
        'open_first_five_minutes_range_ticks':stats(ranges),
        'pre_open_mean_one_minute_range_ticks':stats(atr_ticks),
        'opening_vs_preopen_volume_ratio':stats(volume_ratios),
        '08_05_to_08_15_price_change_ticks_descriptive_not_a_signal':stats(post_open_10m),
        'baseline_train_only':{'proposal_id':BASELINE.id(),'trades':len(trades),
               'net_usd':round(sum(btrain['daily_net_usd'].values()),3),
               'mean_daily_net_usd':round(statistics.mean(btrain['daily_net_usd'].values()),3),
               'win_rate':round(sum(t['net_usd']>0 for t in trades)/len(trades),4) if trades else None},
        'strategy_templates':['opening_breakout','failed_breakout_fade'],
        'execution_assumption':'verified 1-minute bars; next executable minute; 1 contract; adverse costs',
        'warning':'Training sample descriptions, not independent evidence of trade profitability'
    }


def evaluate(bars,sessions,proposals,base_cost=Costs(),minimums=(60,30,30),consume_test=False):
    """No testing of variants against the test split before selection."""
    idx,eligible,rejected=screened_sessions(bars,sessions)
    if len(eligible)<5:
        return {'status':'NO_GO_INSUFFICIENT_MARKET_DATA','eligible_sessions':len(eligible),
                'ineligible_sessions':rejected,'proposals_evaluated':0,'orders_sent':0}
    sets=split(eligible)
    costs_stress=Costs(base_cost.fee_per_side*2,base_cost.spread_ticks*2,base_cost.slippage_ticks_per_side+3)
    report={'status':'RESEARCH_ONLY_NO_ORDERS','eligible_sessions':len(eligible),
            'ineligible_sessions':rejected,'split_dates':{name:{'first':rows[0].london_date.isoformat(),'last':rows[-1].london_date.isoformat(),'sessions':len(rows)} for name,rows in sets.items()},
            'baseline_id':BASELINE.id(),'results':{},'orders_sent':0,
            'interpretation':'HISTORICAL_NEXT_MINUTE_OPEN_SIMULATION_NOT_REAL_FILLS',
            'unit':'USD_PER_1_MGC_CONTRACT'}
    btrain=run_proposal(sets['train'],idx,BASELINE,base_cost)
    bval=run_proposal(sets['validation'],idx,BASELINE,base_cost)
    report['baseline']={'train':summary(btrain,btrain),'validation':summary(bval,bval)}
    unique={p.id():p for p in proposals if p.id()!=BASELINE.id()}
    # Training score only. Model generator is not passed validation/test outputs.
    ranks=[]
    for key,p in unique.items():
        tr=run_proposal(sets['train'],idx,p,base_cost)
        va=run_proposal(sets['validation'],idx,p,base_cost)
        stress=run_proposal(sets['validation'],idx,p,costs_stress)
        stres_base=run_proposal(sets['validation'],idx,BASELINE,costs_stress)
        trstat=summary(tr,btrain);vastat=summary(va,bval);stressstat=summary(stress,stres_base)
        ranks.append((trstat['paired_baseline_delta_usd'],key))
        report['results'][key]={'proposal':asdict(p),'train':trstat,'validation':vastat,
           'validation_stress':stressstat,'selection':'TRAIN_ONLY_CANDIDATE'}
    if not ranks:report['status']='NO_GO_NO_RESEARCH_PROPOSALS';return report
    ranks.sort(key=lambda x:(-x[0],x[1]))
    selected=ranks[0][1]
    va=report['results'][selected]['validation'];stress=report['results'][selected]['validation_stress']
    vals_ok=(len(sets['train'])>=minimums[0] and len(sets['validation'])>=minimums[1] and
             len(sets['test'])>=minimums[2])
    # Selection is TRAIN ONLY; validation may veto it but cannot choose runner-up.
    val_pass=(va['paired_baseline_delta_usd']>0 and va['trade_count']>=10 and
              va['paired_delta_mean_95ci'] is not None and va['paired_delta_mean_95ci'][0]>0 and
              stress['net_usd']>0)
    report['selected_using']='TRAIN_ONLY_TOP_DELTA_THEN_VALIDATION_VETO; NO_TUNING_ON_TEST'
    report['selected_id']=selected
    report['min_sessions_for_promotion']=dict(zip(('train','validation','test'),minimums))
    report['multiple_testing_candidates']=len(unique)
    report['validation_pass']=val_pass
    report['test_pass']=None
    report['holdout_consumed']=False
    report['holdout_access']='SEALED'
    report['order_go']='NO_GO_REQUIRES_SEPARATE_APPROVAL_AND_FILL_TEST'
    report['status']='RESEARCH_ONLY_TEST_SEALED' if vals_ok and val_pass else 'NO_GO_INSUFFICIENT_EVIDENCE'
    if consume_test and vals_ok and val_pass:
        # Test is evaluated once ONLY for the preselected strategy, without any reselection.
        bt=run_proposal(sets['test'],idx,BASELINE,base_cost)
        st=run_proposal(sets['test'],idx,unique[selected],base_cost)
        teststat=summary(st,bt)
        report['baseline']['test']=summary(bt,bt)
        report['results'][selected]['test_once']=teststat
        report['test_pass']=(teststat['paired_delta_mean_95ci'] is not None and
                             teststat['paired_delta_mean_95ci'][0]>0 and teststat['trade_count']>=10 and
                             teststat['net_usd']>0)
        report['holdout_consumed']=True
        report['holdout_access']='CONSUMED_AFTER_VALIDATION_PASS'
        report['status']='RESEARCH_CANDIDATE_ONLY' if vals_ok and val_pass and report['test_pass'] else 'NO_GO_INSUFFICIENT_EVIDENCE'
    elif consume_test:
        report['holdout_access']='DENIED_MINIMUM_SESSIONS_OR_VALIDATION_FAILURE'
        report['status']='NO_GO_TEST_REMAINED_SEALED'
    return report


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--bars',type=Path,required=True)
    p.add_argument('--sessions',type=Path,required=True)
    p.add_argument('--out',type=Path,default=Path('week05/european_open/results'))
    p.add_argument('--provider',choices=('none','openai','anthropic'),default='none')
    p.add_argument('--model')
    p.add_argument('--model-calls',type=int,default=2)
    p.add_argument('--consume-test-once',action='store_true',help='Irreversible local audit ledger; default seals test')
    p.add_argument('--fee-per-side',type=float,default=1.0)
    p.add_argument('--spread-ticks',type=float,default=2.0)
    p.add_argument('--slippage-ticks',type=float,default=1.0)
    args=p.parse_args(argv)
    if not 1<=args.model_calls<=3:raise ValueError('MODEL_CALLS_LIMIT_1_TO_3')
    if args.consume_test_once and (args.out/'HOLDOUT_CONSUMPTION_LEDGER.json').exists():
        raise ValueError('TEST_ALREADY_CONSUMED_IN_THIS_OUTPUT_DIR; DO_NOT_REPEATEDLY_TUNE_ON_TEST')
    args.out.mkdir(parents=True,exist_ok=True)
    bars=read_bars(args.bars);sessions=read_sessions(args.sessions)
    snapshot={'timestamp':datetime.now(timezone.utc).isoformat(),
              'market_data_sha256':sha_file(args.bars),'session_metadata_sha256':sha_file(args.sessions),
              'record_count':len(bars),'session_count':len(sessions),'provider':args.provider,
              'model':args.model,'orders_sent':0,'research_only':True}
    fixed_proposals=preregistered();model_proposals=[];model_audits=[]
    if args.provider!='none':
        # Fail before billable API calls if even a modest verified research pool is absent.
        idx,eligible,_=screened_sessions(bars,sessions)
        if len(eligible)<5:
            raise ValueError('LLM_RESEARCH_DATA_GATE: insufficient complete verified sessions; no paid model calls')
        train=split(eligible)['train']
        if len(train)<30:
            raise ValueError('LLM_RESEARCH_DATA_GATE: fewer than 30 verified TRAIN sessions; no paid model calls')
        # No validation/test outcomes or returns are visible to the model.
        context=build_train_context(idx,train,Costs(args.fee_per_side,args.spread_ticks,args.slippage_ticks))
        seen={p.id() for p in fixed_proposals}
        for j in range(args.model_calls):
            proposed,audit=call_model(args.provider,context,j,args.model)
            model_audits.append(audit)
            for candidate in proposed:
                if candidate.id() in seen:continue
                seen.add(candidate.id());model_proposals.append(candidate)
                if len(model_proposals)>=len(fixed_proposals):break
            if len(model_proposals)>=len(fixed_proposals):break
        if not model_proposals:
            raise ValueError('NO_DISTINCT_LLM_PROPOSALS; DO_NOT_MISLABEL_FIXED_PROPOSALS_AS_LLM')
    # Match research search budget when both cohorts exist. The fixed set was
    # preregistered BEFORE inspecting any candidate return or validation result.
    budget=min(len(fixed_proposals),len(model_proposals)) if model_proposals else len(fixed_proposals)
    proposals=fixed_proposals[:budget]+model_proposals[:budget]
    snapshot['candidate_cohorts']={'preregistered_fixed':budget,'real_llm':len(model_proposals[:budget]),
         'matched_candidate_budget':bool(model_proposals),
         'caveat':'Budget parity alone does not prove a causal LLM alpha advantage.'}
    snapshot['llm_calls_completed']=len(model_audits)
    snapshot['proposal_sources']='PREREGISTERED_BASELINES_AND_REAL_LLM' if model_audits else 'PREREGISTERED_ONLY_NO_LLM'
    snapshot['model_audit']=model_audits
    costs=Costs(args.fee_per_side,args.spread_ticks,args.slippage_ticks)
    # IMPORTANT: never create a consumption record or compute holdout returns
    # when minimum sample or the validation veto fails. Preview is test-sealed.
    preview=evaluate(bars,sessions,proposals,costs,consume_test=False)
    should_consume=(args.consume_test_once and preview['status']=='RESEARCH_ONLY_TEST_SEALED'
                    and preview['validation_pass'])
    if should_consume:
        ledger={'timestamp':datetime.now(timezone.utc).isoformat(),'market_data_sha256':snapshot['market_data_sha256'],
                'session_metadata_sha256':snapshot['session_metadata_sha256'],
                'proposal_ids':[p.id() for p in proposals],
                'selected_id':preview['selected_id'],
                'baseline_id':preview['baseline_id'],
                'validated_split_dates':preview['split_dates'],
                'costs':asdict(costs),
                'validation_pass':True,
                'warning':'TEST_SET_IS_NOW_BURNED_FOR_THIS_RESEARCH_LINE; NEW TEST REQUIRES NEW FUTURE DATA'}
        # Atomic exclusive create: no accidental replacement, including races.
        with (args.out/'HOLDOUT_CONSUMPTION_LEDGER.json').open('x',encoding='utf8') as handle:
            handle.write(json.dumps(ledger,indent=2))
    report=evaluate(bars,sessions,proposals,costs,consume_test=should_consume)
    if args.consume_test_once and not should_consume:
        report['holdout_access']='DENIED_MINIMUM_SESSIONS_OR_VALIDATION_FAILURE'
        report['status']='NO_GO_TEST_REMAINED_SEALED'
    report['candidate_sources']={p.id():'PREREGISTERED_FIXED' for p in fixed_proposals[:budget]}
    report['candidate_sources'].update({p.id():'ACTUAL_LLM_PROPOSED' for p in model_proposals[:budget]})
    report['candidate_budget_audit']=snapshot['candidate_cohorts']
    report['provenance']=snapshot
    report['hypothesis_warning']='London open is a market participation hypothesis, NOT forced net buying/selling'
    report['data_license_note']='Output cannot authenticate third-party historical vendor rights; verify separately'
    (args.out/'research_report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf8')
    (args.out/'proposals.json').write_text(json.dumps([asdict(p) for p in proposals],indent=2,ensure_ascii=False),encoding='utf8')
    print(json.dumps({'status':report['status'],'eligible_sessions':report['eligible_sessions'],
      'selected_id':report.get('selected_id'),'llm_calls_completed':len(model_audits),
      'report':str(args.out/'research_report.json'),'orders_sent':0},ensure_ascii=False))
    return report

if __name__=='__main__':main()
