"""Chronological train/validation/test experiment. No fees are inferred from an account."""
import argparse
from dataclasses import asdict
from datetime import timedelta
import hashlib
import json
from pathlib import Path
from week05_old.models import Instrument,EdgeEvidence
from week05_old.strategies import Parameters
from week05_old.data.dataset import load,write
from week05_old.data.quality import grouped_split
from week05_old.backtest.costs import scenarios
from week05_old.backtest.engine import replay,bootstrap


def evaluate(data,bars,events,instrument,commission):
    cutoff=max((b.received_at for b in bars),default=None)
    events=[e for e in events if cutoff is not None and e.event_time<=cutoff]
    split=grouped_split(events)
    costs=scenarios(commission)
    report={'synthetic':data['synthetic'],'fee_basis':'EXPLICIT_RESEARCH_ASSUMPTION_NOT_ACTUAL_FEE',
            'split':{k:sorted({e.group for e in es}) for k,es in split.items()},
            'parameter_trials':[],'strategies':{},'B3':{'status':'NOT_VERIFIED','reason':'NO_REAL_MODEL_DECISION_LOG'}}
    trials=[]
    for z in (1.5,2.):
        for hold in (5,15,30):
            params=Parameters(z_threshold=z,holding_minutes=hold)
            result=replay(split['train'],bars,instrument,costs['slip_1'],params,'B2',research=True)
            trial={'parameters':asdict(params),'training':result['metrics'],'excluded':result['excluded']}
            trials.append((result['metrics']['net_usd'],params,result));report['parameter_trials'].append(trial)
    # Fixed tie-break: first predeclared trial. Test/validation never select parameters.
    _,chosen,train=max(trials,key=lambda x:x[0])
    report['frozen_parameters']=asdict(chosen);report['trial_count']=len(trials)
    report['multiple_testing_warning']='Six exploratory choices; no correction or profitability proof from a small sample.'
    report['test_policy']='Parameters frozen using train only; validation is a go/no-go gate, never a retuning set.'
    validation=replay(split['validation'],bars,instrument,costs['slip_1'],chosen,'B2',research=True)
    report['validation_unvalidated_research']=validation
    lower=bootstrap([t['gross_usd'] for t in train['trades']])
    validci=validation['metrics']['event_bootstrap_mean_95ci']
    passed=bool(lower and lower[0]>costs['slip_1'].round_trip(instrument)+1 and validci and validci[0]>0 and
                len(train['eligible_groups'])>=12 and len(validation['eligible_groups'])>=12 and
                data.get('historical_active_contract_verified') and not data['synthetic'])
    report['deployment_gate']='PASS' if passed else 'BLOCKED'
    # Per-side/strategy conditional edge must be validated independently; aggregate positivity alone is not enough.
    report['edge_artifact']='NOT_ISSUED: per-direction validation and source receipts required'
    for baseline in ('B0','B1','B2'):
        report['strategies'][baseline]={}
        for label,cost in costs.items():
            result=replay(split['test'],bars,instrument,cost,chosen,baseline,research=baseline!='B0')
            report['strategies'][baseline][label]=result
    eligible=report['strategies']['B2']['slip_1']['eligible_groups']
    report['comparison_eligible_groups']=sorted(set(eligible)&set(report['strategies']['B1']['slip_1']['eligible_groups']))
    report['B0_interpretation']='Theoretical zero cash P&L. Only comparison_eligible_groups may be used for paired performance comparisons.'
    report['status']='EXPLORATORY_RESEARCH_ONLY' if eligible else 'BLOCKED_NO_PIT_ELIGIBLE_TEST_EVENTS'
    report['D']={'status':'COMPUTED_UNVALIDATED' if eligible else 'BLOCKED','cost_scenarios':list(costs)}
    report['E']={'status':'COMPUTED_UNVALIDATED' if eligible else 'BLOCKED','untouched_test_events':len(eligible)}
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data',type=Path,default=Path('week05_old/results/market_sample.json'))
    p.add_argument('--symbol',choices=['M6BZ26','6BZ26'],default='M6BZ26')
    p.add_argument('--commission-per-side',type=float,required=True)
    p.add_argument('--out',type=Path,default=Path('week05_old/results/backtest.json'))
    args=p.parse_args();data,bars,events=load(args.data)
    instrument=Instrument() if args.symbol=='M6BZ26' else Instrument('6BZ26','6B',.0001,6.25,62500)
    report=evaluate(data,bars,events,instrument,args.commission_per_side)
    report['dataset_sha256']=hashlib.sha256(args.data.read_bytes()).hexdigest()
    write(args.out,report);print(report['status'])


if __name__=='__main__':main()
