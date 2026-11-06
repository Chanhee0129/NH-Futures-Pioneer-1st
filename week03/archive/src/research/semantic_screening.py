"""Prepare -> screen once -> frozen S1/S2 comparison. No news or order calls."""
import argparse
from collections import Counter
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import time

from ..common import digest, iso, stamp, git_info
from ..llm.relationship_screening import (load_policy, prepare, evaluate_repeats, freeze,
                                          validate_frozen, apply_frozen, now)
from ..llm.local_cache import LocalAnnotationStore
from ..llm.peco_semantic import signal_id
from ..data.collection_store import process_lock
from .peco_shadow_runner import extract_candidates, public_manifest, scrub_environment
from .peco_shadow_report import simulate
from ...llm_shadow import read_events, save, write_csv


def load(path): return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def exclusive_json(path,value):
    import os
    with Path(path).open('x',encoding='utf-8') as f:
        json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.flush();os.fsync(f.fileno())


def prepare_file(market_path,out,s1_manifest=None,*,trade_directions=False):
    if s1_manifest:
        horizon=public_manifest(load(s1_manifest))['config']['hold_min'];source='S1_MANIFEST'
    else:
        # Parser construction/import does not authenticate or execute S1.
        from ...run import make_parser
        horizon=make_parser().parse_args([]).hold_min;source='CURRENT_S1_PARSER_DEFAULT'
    candidates=prepare(load(market_path),horizon,trade_directions=trade_directions)
    document={'relationships':candidates,'horizon_source':source,'created_at':iso(now()),
              'input_scope':'MARKET_DEFINITION_AND_GENERAL_ECONOMIC_HYPOTHESES_ONLY'}
    Path(out).parent.mkdir(parents=True,exist_ok=True);exclusive_json(out,document)
    return document


def screen(candidates_path,output,policy,*,client=None,clock=now):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    document=load(candidates_path);items=document['relationships']
    directional={x['payload'].get('candidate_direction') for x in items}=={'LONG','SHORT'}
    if len(items)!=2 or (not directional and {x['payload']['proposed_hypothesis'] for x in items}!={'H_PLUS','H_MINUS'}):
        raise ValueError('screening_two_predeclared_variants_required')
    operational={k:v for k,v in policy.items() if k!='cache_path'}
    identity=digest([document,operational])
    if (output/'screening_summary.json').exists():
        summary=load(output/'screening_summary.json')
        if summary['run_identity']!=identity: raise ValueError('screening_frozen_run_changed_use_new_version')
        for f in summary['frozen_relationships']: validate_frozen(f)
        return {'status':'FROZEN_REUSED','new_inference_calls':0,'summary':summary}
    manifest={'run_identity':identity,'mode':'SHADOW_ONLY','order_authority':False,
              'created_at':iso(clock()),'horizon_source':document['horizon_source'],
              'input_document_hash':digest(document),'policy_hash':digest(operational),
              'prompt_version':policy['prompt_version'],'model_digest':policy['model_digest'],
              'model_knowledge_cutoff':'NOT_VERIFIED','news_retrieval':False,
              'code_sha256':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in
                  [Path(__file__),Path(__file__).parents[1]/'llm/relationship_screening.py']},**git_info()}
    path=output/'run_manifest.json'
    if path.exists():
        if load(path)['run_identity']!=identity: raise ValueError('screening_interrupted_run_changed')
    else: exclusive_json(path,manifest)
    if not (output/'relationship_candidates.json').exists():
        exclusive_json(output/'relationship_candidates.json',document)
    store=LocalAnnotationStore(policy['cache_path'])
    evaluated=[]
    for item in items:
        rows=evaluate_repeats(item,policy,store,client=client,clock=clock)
        evaluated.append((item,rows))
    # Publish before a conservative future activation boundary; never backdate.
    activation=stamp(clock())+timedelta(seconds=60)
    frozen=[freeze(item,rows,policy,clock=lambda:activation) for item,rows in evaluated]
    judgments=[{'hypothesis':item['payload']['proposed_hypothesis'],
                'relationship_id':item['payload']['relationship_id'],**r} for item,rows in evaluated for r in rows]
    from .peco_shadow_runner import jsonlines
    jsonlines(output/'semantic_judgments.jsonl',judgments)
    summary={'run_identity':identity,'unique_economic_pairs':1,'hypothesis_variants':1 if directional else 2,
             'trade_direction_variants':2 if directional else 0,
             'independent_request_slots_per_variant':policy['repeat_count'],
             'new_inference_attempts':sum(r['inference_attempted'] for r in judgments),
             'cache_hits':sum(r['cache_hit'] for r in judgments),
             'valid_model_outputs':sum(r['record']['status']=='OK' for r in judgments),
             'decisions':dict(Counter(f['semantic_decision'] for f in frozen)),
             'frozen_relationships':frozen,'applicable_from':iso(activation),
             'activation_delay_seconds':60,'order_authority':False,
             'consistency_scope':('Single evaluation per direction; repeat consistency NOT_MEASURED.' if policy['repeat_count']==1 else
                'Three separate HTTP requests with identical payload/prompt/seed; not independent random samples. Cache reuse is not new inference.'),
             'performance':'NOT_ESTIMABLE_WITHOUT_ELIGIBLE_S1_TRADES'}
    if stamp(clock())>=activation: raise ValueError('screening_publication_missed_activation_boundary')
    exclusive_json(output/'screening_summary.json',summary)
    return {'status':'FROZEN','new_inference_calls':summary['new_inference_attempts'],'summary':summary}


def select_frozen(bundle):
    """Legacy bundles remain readable; new direction bundles require both sides."""
    values=bundle['frozen_relationships']
    for value in values:validate_frozen(value)
    directional=any('candidate_direction' in f['input'] for f in values)
    if directional:
        if len(values)!=2 or {f['input'].get('candidate_direction') for f in values}!={'LONG','SHORT'}:
            raise ValueError('screening_two_direction_freezes_required')
        from ..llm.relationship_screening import validate_input
        for f in values:validate_input(f['input'])
        return {f['input']['candidate_direction']:f for f in values}
    matches=[f for f in values if f['proposed_hypothesis']=='H_PLUS']
    if len(matches)!=1:raise ValueError('screening_unique_legacy_hplus_required')
    return {'LONG':matches[0],'SHORT':matches[0]}


def compare(source,frozen_path,output):
    """No LLM calls. Join frozen H+ to existing Journal and reuse quote simulation."""
    source,output=Path(source),Path(output)
    if source.resolve()==output.resolve() or source.resolve() in output.resolve().parents:
        raise ValueError('screening_output_must_be_separate')
    output.mkdir(parents=True,exist_ok=True)
    bundle=load(frozen_path)
    by_direction=select_frozen(bundle)
    manifest=public_manifest(load(source/'manifest.json'))
    # Retain the identity of historical legacy comparison folders.
    selection=(by_direction['LONG']['freeze_hash'] if by_direction['LONG'] is by_direction['SHORT']
               else {k:f['freeze_hash'] for k,f in by_direction.items()})
    identity=digest([manifest,selection])
    run_path=output/'run_manifest.json'
    if run_path.exists() and load(run_path)['comparison_identity']!=identity:
        raise ValueError('screening_comparison_frozen_selection_changed')
    if not run_path.exists():
        exclusive_json(run_path,{'comparison_identity':identity,'s1':manifest,
            'freezes_by_direction':{k:{'freeze_id':f['freeze_id'],'freeze_hash':f['freeze_hash']} for k,f in by_direction.items()},
            'order_authority':False,'news_retrieval':False,
            'mode':'SHADOW_ONLY','source_manifest_hash':digest(load(source/'manifest.json')),**git_info()})
    events=[e for e in read_events(source/'events.jsonl') if e.get('session_id')==manifest['session']['id']]
    candidates,rejected=extract_candidates(events,manifest)
    trades={};orders=[];fills=[]
    for e in events:
        if e.get('event')=='trade_completed' and e.get('trade',{}).get('completion')=='CLOSED':
            t=e['trade']
            try:trades[signal_id(manifest['session']['id'],t['signal'])]=t
            except (KeyError,TypeError,ValueError):pass
        if e.get('event')=='order_intent':orders.append(e)
        if e.get('event')=='fill_confirmed':fills.append(e)
    import csv
    quotes=[]
    if (source/'quotes.csv').exists():
        with (source/'quotes.csv').open(encoding='utf-8-sig') as f:quotes=sorted(csv.DictReader(f),key=lambda x:stamp(x['received_at']))
    rows=[];state={'entries':{},'pnl':{}}
    for c in sorted(candidates,key=lambda x:stamp(x['signal_created_at'])):
        frozen=by_direction[c['direction']]
        trade=trades.get(c['signal_id'],{});entry=trade.get('legs',{}).get('entry',{})
        submitted=entry.get('submitted_at')
        if not submitted:
            matches=[o for o in orders if str(o.get('signal_id'))==c['candidate_id'] and o.get('purpose')=='entry'
                     and stamp(c['signal_created_at'])<=stamp(o.get('submitted_at',o['at']))<=stamp(c['signal_expires_at'])]
            if len(matches)==1:submitted=matches[0].get('submitted_at',matches[0]['at'])
        applied=apply_frozen(frozen,c,order_submitted_at=submitted)
        pnl=trade.get('net_pnl_usd') if trade.get('fees_verified') else trade.get('estimated_net_pnl_usd')
        valid=applied['pretrade']
        blocked=valid and applied['decision'] in ('VETO','ABSTAIN')
        synthetic=c['data_kind']=='SYNTHETIC'
        sim={'s2_status':'NOT_ESTIMABLE','s2_net_pnl_usd':None}
        if valid and trade:
            if blocked:sim={'s2_status':'FROZEN_FILTERED','s2_net_pnl_usd':0.0}
            elif c['source_price_freshness_verified'] is not True and not synthetic:
                sim={'s2_status':'BLOCKED_SOURCE_FRESHNESS_UNVERIFIED','s2_net_pnl_usd':None}
            else:
                # Existing simulation receives signal time as earliest eligibility;
                # using a pre-created assessment doesn't permit entry before signal.
                adapted={'record':{'completed_at':frozen['completed_at'],'status':'OK','response':{'decision':'ALLOW'}},
                         'used_at':c['signal_created_at']}
                sim=simulate(c,adapted,quotes,events,manifest['config'],manifest['session'],state)
        row={'signal_id':c['signal_id'],'data_kind':c['data_kind'],'mode':c['mode'],
             'direction':c['direction'],'relationship_id':frozen['relationship_id'],
             'proposed_hypothesis':frozen['proposed_hypothesis'],'freeze_id':frozen['freeze_id'],
             'screening_started_at':frozen['started_at'],'screening_completed_at':frozen['completed_at'],
             'screening_applicable_from':frozen['applicable_from'],'signal_created_at':c['signal_created_at'],
             's1_order_submitted_at':submitted,'s1_fill_timestamp':entry.get('fill',{}).get('time'),
             'mapping_status':applied['status'],'pretrade':valid,'decision':applied['decision'],
             'original_screening_decision':frozen['semantic_decision'],
             's1_trade_id':trade.get('id'),'s1_net_pnl_usd':pnl,
             's1_pnl_basis':'VERIFIED_FEES' if trade.get('fees_verified') else 'ESTIMATED_FEES' if trade else 'NO_TRADE',
             's1_gross_pnl_usd':trade.get('gross_pnl_usd'),
             's1_verified_net_pnl_usd':trade.get('net_pnl_usd') if trade.get('fees_verified') else None,
             's1_fill_kind':('SYNTHETIC_FIXTURE' if synthetic else 'NH_DEMO_RECORDED' if c['mode']=='demo' else 'REPLAY_OR_UNVERIFIED_LOG') if trade else 'NONE',
             'loss_avoided_usd':max(0,-pnl) if blocked and pnl is not None else None,
             'profit_missed_usd':max(0,pnl) if blocked and pnl is not None else None,
             's2_fill_kind':'COUNTERFACTUAL_LOCAL_SIMULATION','order_authority':False,**sim}
        rows.append(row)
    write_csv(output/'shadow_comparison.csv',list(dict.fromkeys(k for r in rows for k in r)) or ['signal_id','mapping_status','s2_status'],rows)
    eligible=[r for r in rows if r['pretrade'] and r['s1_trade_id']]
    complete=bool(eligible) and all(r['s2_net_pnl_usd'] is not None and r['s1_net_pnl_usd'] is not None for r in eligible)
    summary={'E0':'Original S1','E1':'Frozen relationship H+ screening; H- never reverses S1 orders',
        'candidate_count':len(candidates),'rejected_candidates':rejected,'s1_order_intents':len(orders),
        's1_fill_confirmations':len(fills),'s1_completed_trades':len(trades),
        'mapping_states':dict(Counter(r['mapping_status'] for r in rows)),
        'pretrade_allow':sum(r['pretrade'] and r['decision']=='ALLOW' for r in rows),
        'pretrade_veto':sum(r['pretrade'] and r['decision']=='VETO' for r in rows),
        'pretrade_abstain':sum(r['pretrade'] and r['decision']=='ABSTAIN' for r in rows),
        'comparable_trades':len(eligible),'performance_status':'COUNTERFACTUAL_ESTIMATE' if complete else 'NOT_ESTIMABLE',
        's1_comparable_net_usd':sum(r['s1_net_pnl_usd'] for r in eligible) if complete else None,
        's2_counterfactual_net_usd':sum(r['s2_net_pnl_usd'] for r in eligible) if complete else None,
        'loss_avoided_usd':sum(r['loss_avoided_usd'] or 0 for r in eligible) if complete else None,
        'profit_missed_usd':sum(r['profit_missed_usd'] or 0 for r in eligible) if complete else None,
        'data_kind':manifest['data_kind'],'new_llm_calls':0,'order_authority':False,
        'limitations':['One relationship can allow or exclude all candidates; no trade-selection superiority claim.',
                      'S2 conditions on S1 candidate/reference path; no independent reference reset claim.',
                      'Next valid bid/ask, one contract, same risk/cost settings, zero extra slippage assumption.',
                      'Historical candidates predating freeze remain POSTHOC_ONLY. No retrospective activation.']}
    save(output/'validation_summary.json',summary)
    return summary


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    prep=sub.add_parser('prepare');prep.add_argument('--market',default='week03/config/peco_screening_market.json')
    prep.add_argument('--s1-manifest',help='Optional existing S1 manifest; otherwise use current parser holding default')
    prep.add_argument('--output',required=True)
    prep.add_argument('--trade-directions',action='store_true',help='Screen H+ probability increase/LONG and decrease/SHORT separately')
    run=sub.add_parser('screen');run.add_argument('--relationships',required=True);run.add_argument('--output',required=True)
    run.add_argument('--config',default='week03/config/peco_semantic_screening.yaml')
    run.add_argument('--enable-local',action='store_true')
    comp=sub.add_parser('compare');comp.add_argument('--source',required=True);comp.add_argument('--frozen',required=True)
    comp.add_argument('--output',required=True);comp.add_argument('--follow',action='store_true')
    comp.add_argument('--max-seconds',type=int,default=3600)
    a=p.parse_args(argv);scrub_environment()
    if a.command=='prepare':
        result=prepare_file(a.market,a.output,a.s1_manifest,trade_directions=a.trade_directions)
        print(json.dumps({'relationships':len(result['relationships']),'horizon_source':result['horizon_source']}));return
    with process_lock(a.output):
        if a.command=='screen':
            result=screen(a.relationships,a.output,load_policy(a.config,enable=a.enable_local))
            print(json.dumps({'status':result['status'],'new_inference_calls':result['new_inference_calls'],
                              'valid_model_outputs':result['summary']['valid_model_outputs'],
                              'technical_errors':sum(r['status']!='OK' for f in result['summary']['frozen_relationships']
                                                     for r in f['replicate_records']),
                              'decisions':result['summary']['decisions']}))
        else:
            if not 1<=a.max_seconds<=86400:p.error('max-seconds must be 1..86400')
            deadline=time.monotonic()+a.max_seconds
            while True:
                result=compare(a.source,a.frozen,a.output)
                if not a.follow or time.monotonic()>=deadline:break
                time.sleep(min(1,max(0,deadline-time.monotonic())))
            print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':main()
