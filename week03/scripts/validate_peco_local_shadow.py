"""Generate explicitly SYNTHETIC validation artifacts, optionally using real Qwen.

Does not call NH or fetch probabilities. Real model timing is wall-clock timing;
synthetic market timestamps never become actual execution evidence.
"""
import argparse
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from week03.src.common import iso
from week03.src.llm.peco_semantic import load_policy
from week03.src.research.peco_shadow_runner import Worker,jsonlines
from week03.llm_shadow import save,write_csv
from week03.tests.test_peco_llm_shadow import manifest,observation,raw_candidate,MockClient,documents,AT,quote


def fixture(path,side,now,*,profit=False,actual_definition=False):
    path.mkdir(parents=True,exist_ok=False)
    m=manifest();offset=now-AT
    m['session']['id']='synthetic-validation-'+path.name
    for key in ('start','end','entry_cutoff','flatten_at'):
        m['session'][key]=iso(datetime.fromisoformat(m['session'][key])+offset)
    c=raw_candidate(side);c['created_at']=iso(now);c['last_observed_at']=iso(now)
    o=observation(side,now)
    if actual_definition:
        context=json.loads((ROOT/'week03/results/llm_shadow_20261103/pretrade_context.json').read_text(encoding='utf-8'))
        o['market_definition']=context['market_definition']
    delta=.20 if profit else -.20;exit_price=100+side*delta
    events=[{'at':iso(now),'event':'probability_observation','observation':o},
        {'at':iso(now),'event':'political_signal_state','candidate':c,'reference_generation':1,'reference':.70,'last':c['p']},
        {'at':iso(now+timedelta(seconds=1)),'event':'order_intent','signal_id':'1','trade_id':'synthetic-trade',
         'purpose':'entry','submitted_at':iso(now+timedelta(seconds=1))},
        {'at':iso(now+timedelta(seconds=2)),'event':'fill_confirmed','signal_id':'1','trade_id':'synthetic-trade','purpose':'entry','order_id':'MOCK-1'},
        {'at':iso(now+timedelta(seconds=21)),'event':'trade_completed','trade':{'id':'synthetic-trade','signal':c,
         'completion':'CLOSED','fees_verified':True,'net_pnl_usd':delta*100-2,'estimated_net_pnl_usd':delta*100-2,
         'legs':{'entry':{'submitted_at':iso(now+timedelta(seconds=1)),
                          'fill':{'time':iso(now+timedelta(seconds=2)),'price':100}},
                 'exit':{'fill':{'time':iso(now+timedelta(seconds=21)),'price':exit_price}}}}}]
    for e in events:e['session_id']=m['session']['id']
    save(path/'manifest.json',m);jsonlines(path/'events.jsonl',events)
    quotes=[]
    for seconds,bid in ((5,100),(11,100),(16,99.75),(21,99.74)):
        q=quote(seconds,bid)
        q['received_at']=q['observed_at']=iso(now+timedelta(seconds=seconds));quotes.append(q)
    write_csv(path/'quotes.csv',list(quotes[0]),quotes)
    return path


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',required=True)
    p.add_argument('--real-local',action='store_true',help='Explicitly use already installed pinned model on localhost; no download')
    args=p.parse_args();out=Path(args.output).resolve();out.mkdir(parents=True,exist_ok=False)
    policy=load_policy(ROOT/'week03/config/peco_llm_shadow.yaml',enable=True)
    summaries=[]
    cases=(('LONG',1,False),('SHORT',-1,False)) if args.real_local else (
        ('ALLOW',1,False),('VETO',1,False),('ABSTAIN',-1,False),('MISSED_PROFIT',1,True))
    for name,side,profit in cases:
        now=datetime.now(timezone.utc) if args.real_local else AT
        source=fixture(out/(name+'_source'),side,now,profit=profit,actual_definition=args.real_local)
        local_policy=deepcopy(policy)
        if not args.real_local:
            local_policy['cache_path']=str(out/'mock_cache.sqlite')
            local_policy['evidence_path']=str(out/'synthetic_evidence.json')
            save(local_policy['evidence_path'],documents())
        client=None if args.real_local else MockClient('VETO' if name=='MISSED_PROFIT' else name)
        worker=Worker(source,out/name,local_policy,('E1','E2') if args.real_local else ('E2',),
            client=client,clock=(lambda:datetime.now(timezone.utc)) if args.real_local else (lambda:AT+timedelta(seconds=10)))
        worker.step()
        save(out/name/'worker_status.json',{'status':'COMPLETED','order_authority':False,
                                           'at':iso(datetime.now(timezone.utc))})
        summaries.append({'case':name,**json.loads((out/name/'validation_summary.json').read_text())})
    save(out/'summary.json',{'data_kind':'SYNTHETIC','inference_kind':'REAL_LLM' if args.real_local else 'MOCK',
        'nh_orders':0,'actual_market_candidates':0,'cases':summaries,
        'notice':'Synthetic market scenarios; never report these as actual NH trades or observed political candidates.'})
    print(json.dumps({'output':str(out),'synthetic_cases':len(cases),'actual_nh_orders':0,'real_local_model':args.real_local}))


if __name__=='__main__':main()
