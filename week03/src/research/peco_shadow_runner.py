"""One-way Journal observer. No NH imports, authentication, client or order calls."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time
from ..common import digest, iso, git_info, code_hash
from ..data.collection_store import process_lock
from ..llm.local_cache import LocalAnnotationStore
from ..llm.peco_semantic import load_policy, candidate_snapshot, signal_id, evaluate, abstain
from ...llm_shadow import read_events, save, write_csv


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def jsonlines(path, rows):
    temporary=path.with_suffix('.pending')
    with temporary.open('w',encoding='utf-8',newline='\n') as f:
        for row in rows:
            f.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n')
        f.flush(); os.fsync(f.fileno())
    os.replace(temporary,path)


def public_manifest(manifest):
    # The actual hold period and cost/risk settings come from S1, never from LLM.
    keys=('threshold_pp','rearm_pp','pm_interval','signal_ttl_min','cooldown_min',
          'stop_ticks','take_ticks','hold_min','max_entries','daily_loss_usd',
          'commission_per_side','max_spread_ticks','risk_interval','market_id','symbol','quantity')
    config={k:manifest['config'][k] for k in keys}
    if 'execution_gate_policy' in manifest['config']:
        config['execution_gate_policy']=manifest['config']['execution_gate_policy']
    if config['market_id']!='562793' or config['symbol']!='MCLZ26' or config['quantity']!=1:
        raise ValueError('unexpected_s1_contract')
    session={k:manifest['session'][k] for k in ('id','start','end','entry_cutoff','flatten_at')}
    if manifest['mode'] not in ('collect','demo','REPLAY'):
        raise ValueError('unknown_execution_mode')
    if manifest.get('data_kind')=='SYNTHETIC' and manifest['mode']!='REPLAY':
        raise ValueError('synthetic_mode_must_be_replay')
    return {'config':config,'session':session,'mode':manifest['mode'],
            'data_kind':manifest.get('data_kind','REAL_OBSERVED_UNVERIFIED')}


def extract_candidates(events, manifest):
    observation=None; seen=set(); candidates=[]; rejected=[]
    for row in events:
        if row.get('session_id')!=manifest['session']['id']:
            continue
        if row.get('event')=='probability_observation':
            observation=row.get('observation')
        if row.get('event')!='political_signal_state' or not row.get('candidate'):
            continue
        c=row['candidate']
        try:
            sid=signal_id(manifest['session']['id'],c)
            if sid in seen:
                continue
            seen.add(sid)
            snapshot=candidate_snapshot(c,observation or {},manifest,row['at'])
            candidates.append(snapshot)
        except (KeyError,ValueError,TypeError) as exc:
            # Never expose the arbitrary source event or broker response here.
            rejected.append({'at':row.get('at'),'reason':str(exc) if isinstance(exc,ValueError) else type(exc).__name__})
    return candidates,rejected


class Worker:
    def __init__(self, source, output, policy, experiments=('E2',), *, client=None,
                 clock=lambda:datetime.now(timezone.utc)):
        self.source,self.output=Path(source).resolve(),Path(output).resolve()
        if self.source==self.output or self.source in self.output.parents:
            raise ValueError('shadow_output_must_be_outside_s1_run_directory')
        self.output.mkdir(parents=True,exist_ok=True)
        self.policy,self.experiments,self.client,self.clock=policy,list(experiments),client,clock
        self.manifest=public_manifest(load(self.source/'manifest.json'))
        identity=digest([self.manifest,policy,self.experiments,str(self.source)])
        path=self.output/'worker_state.json'
        if path.exists():
            self.state=load(path)
            expected=self.state.pop('state_hash')
            if digest(self.state)!=expected or self.state['identity']!=identity:
                raise ValueError('shadow_state_integrity_or_frozen_policy_changed')
        else:
            if any(p.name!='collector.lock' for p in self.output.iterdir()):
                raise ValueError('shadow_output_not_empty_refuse_overwrite')
            self.state={'identity':identity,'candidates':{},'judgments':{},'claims':{},'rejected':[]}
        self.cache=LocalAnnotationStore(policy['cache_path'])
        save(self.output/'run_manifest.json',{'mode':'SHADOW_ONLY','order_authority':False,
            'source_directory':str(self.source),'s1':self.manifest,'policy':policy,
            'experiments':self.experiments,'worker_identity':identity,
            's1_hold_minutes':self.manifest['config']['hold_min'],
            'policy_fallback_hold_minutes':policy['evaluation_horizon_minutes'],
            'comparison_scope':'CONDITIONAL_ON_FROZEN_S1_CANDIDATE_PATH',
            'candidate_source':'EXISTING_JOURNAL_NO_S1_CODE_CHANGE',
            **git_info(),'shadow_code_sha256':code_hash(),
            'source_manifest_sha256':hashlib.sha256((self.source/'manifest.json').read_bytes()).hexdigest()})

    def persist(self):
        save(self.output/'worker_state.json',{**self.state,'state_hash':digest(self.state)})

    def interrupted_result(self, candidate, experiment):
        now=iso(self.clock())
        record={'signal_id':candidate['signal_id'],'status':'ERROR','error_code':'llm_prior_attempt_interrupted_no_retry',
            'started_at':self.state['claims'][candidate['signal_id']+':'+experiment]['at'],
            'completed_at':now,'provider':'ollama_local','model':self.policy['model'],
            'model_digest':self.policy['model_digest'],'inference_kind':'NO_INFERENCE',
            'prompt_hash':self.policy['_prompt_hash'],'prompt_version':self.policy['prompt_version'],
            'policy_hash':digest(self.policy),'response':abstain(candidate['signal_id'],'llm_prior_attempt_interrupted_no_retry'),
            'raw_response':None,'latency_ms':None,'tool_calls':0,'order_authority':False}
        record['record_hash']=digest(record)
        return {'record':record,'experiment':experiment,'cache_hit':False,'inference_attempted':False,
                'evidence_audit':[],'used_at':now,'data_kind':candidate['data_kind'],'order_authority':False}

    def step(self):
        if public_manifest(load(self.source/'manifest.json'))!=self.manifest:
            raise ValueError('s1_manifest_changed_start_new_shadow_run')
        events=read_events(self.source/'events.jsonl')
        candidates,rejected=extract_candidates(events,self.manifest)
        self.state['rejected']=rejected
        for c in candidates:
            sid=c['signal_id']
            if sid in self.state['candidates'] and digest(c)!=digest(self.state['candidates'][sid]):
                raise ValueError('immutable_candidate_changed')
            self.state['candidates'][sid]=c
            for experiment in self.experiments:
                key=sid+':'+experiment
                if key in self.state['judgments']:
                    continue
                if key in self.state['claims']:
                    result=self.interrupted_result(c,experiment)
                else:
                    self.state['claims'][key]={'at':iso(self.clock())}
                    self.persist()  # Intent before model call; crash cannot cause duplicate inference.
                    save(self.output/'worker_status.json',{'status':'EVALUATING','signal_id':sid,
                         'experiment':experiment,'at':iso(self.clock()),'order_authority':False})
                    try:
                        documents=load(self.policy['evidence_path'])
                        result=evaluate(c,documents,experiment,self.policy,self.cache,client=self.client,clock=self.clock)
                    except Exception as exc:
                        result=self.interrupted_result(c,experiment)
                        r=result['record'];r['error_code']='llm_input_or_worker_error_'+type(exc).__name__
                        r['response']=abstain(sid,r['error_code'])
                        r['record_hash']=digest({k:v for k,v in r.items() if k!='record_hash'})
                self.state['judgments'][key]=result
                self.persist()
        self.persist(); self.export()
        ended=False
        for row in events:
            if row.get('session_id')!=self.manifest['session']['id']: continue
            if row.get('event')=='process_start': ended=False
            if row.get('event')=='process_end': ended=True
        save(self.output/'worker_status.json',{'status':'STEP_COMPLETED','at':iso(self.clock()),
                                              'source_ended':ended,'order_authority':False})
        return ended

    def export(self):
        jsonlines(self.output/'political_candidates.jsonl',self.state['candidates'].values())
        jsonlines(self.output/'llm_judgments.jsonl',self.state['judgments'].values())
        save(self.output/'evidence_audit.json',{k:v['evidence_audit'] for k,v in self.state['judgments'].items()})
        save(self.output/'rejected_candidates.json',self.state['rejected'])
        reviews=[]
        for key,result in self.state['judgments'].items():
            payload=result['record'].get('input',{})
            reviews.append({'review_id':digest(key)[:16],'signal_id':result['record']['signal_id'],
                'input_json':json.dumps(payload,ensure_ascii=False),'reviewer_decision':'','reviewer_rationale':'',
                'horizon_supported':'','reviewer_id':'','reviewed_at':''})
        write_csv(self.output/'human_review.csv',list(reviews[0]) if reviews else
                  ['review_id','signal_id','input_json','reviewer_decision'],reviews)
        from .peco_shadow_report import report
        report(self.source,self.output)


def scrub_environment():
    # No .env loading. Even manually launched workers drop inherited credential vars.
    for name in list(os.environ):
        if name.upper().startswith(('NH_','OPENAI_','ANTHROPIC_','LLM_API_')):
            del os.environ[name]


def main(argv=None):
    parser=argparse.ArgumentParser(description='PECO local Qwen candidate observer; never submits orders.')
    parser.add_argument('--source',required=True,help='Existing run.py results folder containing manifest.json and events.jsonl')
    parser.add_argument('--output',required=True,help='Separate durable Shadow output folder; use the same folder to resume')
    parser.add_argument('--config',default='week03/config/peco_llm_shadow.yaml')
    parser.add_argument('--enable-local',action='store_true',help='Explicitly enable pinned local model; default disabled')
    parser.add_argument('--experiment',choices=('E1','E2','both'),default='E2')
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--once',action='store_true',help='Evaluate saved candidates once; late judgments remain late')
    group.add_argument('--follow',action='store_true',help='Observe append-only Journal until process_end or time limit')
    parser.add_argument('--max-seconds',type=float,default=3600,help='Bounded follow lifetime, up to 86400 seconds')
    args=parser.parse_args(argv)
    if not 1<=args.max_seconds<=86400: parser.error('max-seconds must be 1..86400')
    scrub_environment()
    policy=load_policy(args.config,enable=args.enable_local)
    experiments=('E1','E2') if args.experiment=='both' else (args.experiment,)
    output=Path(args.output)
    with process_lock(output):
        worker=Worker(args.source,output,policy,experiments)
        deadline=time.monotonic()+args.max_seconds
        try:
            while True:
                ended=worker.step()
                if args.once or ended or time.monotonic()>=deadline: break
                save(output/'worker_status.json',{'status':'FOLLOWING','at':iso(worker.clock()),'order_authority':False})
                time.sleep(min(1,max(0,deadline-time.monotonic())))
            status='COMPLETED' if args.once or ended else 'FOLLOW_DEADLINE_REACHED'
        except KeyboardInterrupt:
            status='INTERRUPTED'
        except Exception:
            save(output/'worker_status.json',{'status':'FAILED','at':iso(worker.clock()),'order_authority':False})
            raise
        save(output/'worker_status.json',{'status':status,'at':iso(worker.clock()),'order_authority':False})
    print(json.dumps({'status':status,'output':str(output.resolve()),'order_authority':False}))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
