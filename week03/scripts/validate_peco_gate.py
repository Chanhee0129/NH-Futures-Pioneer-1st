"""Offline collect -> candidate -> blocker -> local-model outage -> report.

Uses the explicit verified-source policy with the real standalone collect loop,
synthetic observations and a fake clock. Authentication, NH construction and every
network socket are forbidden.
"""
import argparse
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import socket
import sys
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from week03 import run
from week03.llm_shadow import save, read_events
from week03.src.llm.peco_semantic import load_policy, ASSET
from week03.src.llm.local_client import LocalClient
from week03.src.research.peco_shadow_runner import Worker


def validate(output, side=1):
    output = Path(output).resolve()
    if output.exists(): raise ValueError('refuse_overwrite_validation')
    output.mkdir(parents=True)
    at = datetime(2026, 11, 3, 7, tzinfo=timezone.utc)
    moment = [at+timedelta(minutes=5)]
    args = run.make_parser().parse_args(['--mode','collect','--date','2026-11-03','--start','16:00','--end','18:00',
                                       '--require-verified-political-price'])
    with patch.object(run,'now_utc',return_value=at): config,session=run.configuration(args)

    def observations(inbox, stopped, interval):
        for p, stamp in ((.70,at),(.70+.03*side,at+timedelta(minutes=5))):
            inbox.put({'ok':True,'status':'GAMMA_DISPLAY_ONLY','p':p,
                'sent_at':(stamp-timedelta(seconds=1)).isoformat(),'received_at':stamp.isoformat(),
                'source_price_freshness_verified':False,
                'market_definition':{'market_id':'562793','outcome_label':'Yes','outcome_asset_id':ASSET,
                    'question':'Will the Democratic Party control the Senate after the 2026 election?',
                    'resolution_criteria':'SYNTHETIC validation definition, not actual election evidence.'}})

    class ImmediateThread:
        def __init__(self, target, args, **kwargs): self.target,self.args=target,args
        def start(self): self.target(*self.args)
        def join(self, **kwargs): pass

    def advance(_): moment[0]=run.as_time(session['end'])
    forbidden=Mock(side_effect=AssertionError('NO_AUTH_BROKER_OR_NETWORK_IN_OFFLINE_AUDIT'))
    with patch.object(run,'ROOT',output/'collector'), patch.object(run,'now_utc',side_effect=lambda:moment[0]), \
         patch.object(run,'probability_worker',side_effect=observations), patch.object(run.threading,'Thread',ImmediateThread), \
         patch.object(run.time,'sleep',side_effect=advance), patch.object(run,'credentials',forbidden), \
         patch.object(run,'NHClient',forbidden), patch.object(socket,'create_connection',forbidden), \
         patch('sys.stdout',new=io.StringIO()):
        assert run.run_session(args,config,session)==0
    forbidden.assert_not_called()
    source=next((output/'collector/results').iterdir())
    # The actual collect loop above used fake data; label its artifacts before export.
    manifest=json.loads((source/'manifest.json').read_text(encoding='utf-8'))
    manifest.update(mode='REPLAY',data_kind='SYNTHETIC',tested_execution_mode='collect')
    save(source/'manifest.json',manifest)
    summary=json.loads((source/'summary.json').read_text(encoding='utf-8'))
    summary.update(mode='REPLAY',data_kind='SYNTHETIC',tested_execution_mode='collect')
    save(source/'summary.json',summary)
    events=read_events(source/'events.jsonl')
    blockers=[r for r in events if r['event']=='entry_assessment']
    assert len(blockers)==1 and blockers[0]['blockers']==['POLITICAL_SOURCE_PRICE_FRESHNESS_UNVERIFIED']
    assert blockers[0]['candidate']['side']==side
    assert not any(r['event'] in ('order_intent','order_result','fill_confirmed') for r in events)
    policy=load_policy(ROOT/'week03/config/peco_llm_shadow.yaml',enable=True)
    policy['cache_path']=str(output/'cache.sqlite');policy['evidence_path']=str(output/'evidence.json')
    save(output/'evidence.json',[])
    def server_off(*args): raise ConnectionRefusedError('synthetic local server outage')
    worker=Worker(source,output/'shadow',policy,client=LocalClient(transport=server_off),
                  clock=lambda:at+timedelta(minutes=5,seconds=3))
    worker.step();worker.step()
    assert len(worker.state['judgments'])==1
    judgment=next(iter(worker.state['judgments'].values()))
    assert judgment['record']['response']['decision']=='ABSTAIN'
    comparison=json.loads((output/'shadow/validation_summary.json').read_text(encoding='utf-8'))
    assert comparison['execution_blocker_candidate_counts']=={'POLITICAL_SOURCE_PRICE_FRESHNESS_UNVERIFIED':1}
    save(output/'shadow/worker_status.json',{'status':'COMPLETED','data_kind':'SYNTHETIC','order_authority':False})
    result={'status':'PASS','data_kind':'SYNTHETIC','execution':'REAL_COLLECT_LOOP_OFFLINE_FIXTURE',
            'source':str(source),'candidates':1,'execution_blockers':1,'orders':0,'fills':0,
            'nh_auth_calls':0,'network_calls':0,'llm_decision':'ABSTAIN',
            'llm_outage':'INJECTED_CONNECTION_REFUSED_USING_EXISTING_LOCAL_CLIENT',
            'llm_judgments':1,'comparison':'NOT_ESTIMABLE_NO_COMPLETED_S1_MATCH'}
    save(output/'integration_summary.json',result)
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True)
    p.add_argument('--side',choices=['LONG','SHORT'],default='LONG')
    a=p.parse_args();print(json.dumps(validate(a.output,1 if a.side=='LONG' else -1)))
