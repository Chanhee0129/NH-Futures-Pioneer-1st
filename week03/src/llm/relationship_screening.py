"""Frozen economic-relationship screening. No news retrieval or broker calls.

Reuses LocalClient and LocalAnnotationStore; replicate slots vary only cache keys,
not the prompt, payload, seed or decoding options sent to the model.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from jsonschema import Draft202012Validator
import yaml
from ..common import digest, iso, stamp
from .local_client import LocalClient, validate_local_policy
from .local_cache import LocalAnnotationStore
from .peco_semantic import ASSET, safe_text
from ...llm_shadow import clean

HYPOTHESES = {
    'H_PLUS': 'Political pressure may increase Iran hard-line policy expectations and oil supply risk premium.',
    'H_MINUS': 'Congressional constraints may reduce military action expectations and oil supply risk premium.',
    'H_ZERO': 'No incremental tradable predictive information; not statistically tested here.'}
DEFINITION_KEYS = ('market_id','question','resolution_criteria','outcome_label','outcome_asset_id')
DIRECTIONAL_RELATIONSHIPS = {
    'LONG': ('SENATE_DEM_UP_TO_MCL_LONG', 'INCREASE', 'POSITIVE'),
    'SHORT': ('SENATE_DEM_DOWN_TO_MCL_SHORT', 'DECREASE', 'NEGATIVE'),
}
DECISION_POLICIES = {
    'UNANIMOUS_VALID_ELSE_ABSTAIN',
    'RELATIVE_PLAUSIBILITY_VALID_ELSE_ABSTAIN',
}


def now(): return datetime.now(timezone.utc)


def load_policy(path, *, enable=False):
    path=Path(path).resolve();p=yaml.safe_load(path.read_text(encoding='utf-8'))
    required={'schema_version','enabled','mode','provider','model','model_digest','quantization','base_url',
              'think','temperature','seed','timeout_seconds','num_ctx','num_predict','daily_max_calls',
              'judgment_ttl_seconds','max_description_chars','repeat_count','evaluation_horizon',
              'prompt_version','prompt_file','schema_file','cache_path','decision_policy','cache_policy'}
    if set(p)!=required or p['mode']!='SHADOW_ONLY' or p['provider']!='ollama_local':
        raise ValueError('screening_policy_fields')
    validate_local_policy(p)
    cache_policies={1:'ONE_FIXED_SLOT_NO_AUTOMATIC_RERUN',3:'THREE_FIXED_REPLICATE_SLOTS_NO_AUTOMATIC_RERUN'}
    if (type(p['repeat_count']) is not int or p['repeat_count'] not in cache_policies
            or p['decision_policy'] not in DECISION_POLICIES
            or p['cache_policy']!=cache_policies[p['repeat_count']]
            or not 1<=p['timeout_seconds']<=120 or not 1<=p['judgment_ttl_seconds']<=86400):
        raise ValueError('screening_policy_limits')
    p['enabled']=p['enabled'] or enable
    p['_prompt_file']=(path.parent/p['prompt_file']).read_text(encoding='utf-8')
    p['_schema']=json.loads((path.parent/p['schema_file']).read_text(encoding='utf-8'))
    p['_prompt_hash']=digest(p['_prompt_file']);p['_schema_hash']=digest(p['_schema'])
    p['cache_path']=str((path.parent/p['cache_path']).resolve())
    return p


def prepare(market, horizon_minutes, *, authored_at=None, trade_directions=False):
    if type(horizon_minutes) is not int or not 1<=horizon_minutes<=1440:
        raise ValueError('screening_invalid_horizon')
    definition={k:safe_text(market[k]) for k in DEFINITION_KEYS}
    if (definition['market_id']!='562793' or definition['outcome_asset_id']!=ASSET
            or definition['outcome_label']!='Yes' or not definition['resolution_criteria']
            or not all(w in definition['question'].lower() for w in ('democratic','senate','2026'))):
        raise ValueError('screening_market_identity')
    at=iso(authored_at or now())
    if stamp(market['retrieved_at'])>stamp(at): raise ValueError('screening_future_definition')
    items=[]
    for hypothesis,direction in (('H_PLUS','POSITIVE'),('H_MINUS','NEGATIVE')):
        payload={'relationship_id':'SENATE_DEM_TO_MCL','proposed_hypothesis':hypothesis,
                 'proposed_direction':direction,'horizon_minutes':horizon_minutes,
                 'market_definition':definition,
                 'asset_definition':'NYMEX MCLZ26: Dec2026 Micro WTI futures, 100 barrels, USD0.01 tick/USD1 tick value. Supply-risk premiums can affect futures; no price forecast.',
                 'hypotheses':HYPOTHESES,
                 'general_mechanism':'Supply disruptions or shipping constraints can raise risk premiums; demand, inventories and prior pricing can dominate. Political motives and timing are hypotheses, not current facts.'}
        items.append({'payload':payload,'input_hash':digest(payload),'definition_hash':digest(definition),
            'authored_at':at,'definition_received_at':iso(market['retrieved_at']),
            'source_url':market['source_url'],'definition_status':{'active':market['active'],'closed':market['closed']},
            'asset_source':'https://www.cmegroup.com/markets/energy/crude-oil/micro-wti-crude-oil.html',
            'mechanism_source':'PREDECLARED_RESEARCH_HYPOTHESES_NOT_CURRENT_NEWS',
            'model_knowledge_cutoff':'NOT_VERIFIED','data_kind':'REAL_MARKET_DEFINITION_GENERAL_HYPOTHESIS'})
    if trade_directions:
        # Each H+ shock direction is screened independently; never infer symmetry
        # or reinterpret a competing H- assessment as the S1 SHORT assessment.
        template=items[0];items=[]
        for side,(relationship,change,sign) in DIRECTIONAL_RELATIONSHIPS.items():
            item=deepcopy(template)
            item['payload'].update(relationship_id=relationship,leader_change=change,
                                   candidate_direction=side,proposed_direction=sign)
            item['input_hash']=digest(item['payload']);items.append(item)
    return items


def validate_input(payload):
    expected={'relationship_id','proposed_hypothesis','proposed_direction','horizon_minutes',
              'market_definition','asset_definition','hypotheses','general_mechanism'}
    directional=payload.get('relationship_id') in {v[0] for v in DIRECTIONAL_RELATIONSHIPS.values()}
    if directional:expected|={'leader_change','candidate_direction'}
    if set(payload)!=expected or (not directional and payload['relationship_id']!='SENATE_DEM_TO_MCL'):
        raise ValueError('screening_input_fields')
    if payload['proposed_hypothesis'] not in ('H_PLUS','H_MINUS'):
        raise ValueError('screening_input_hypothesis')
    sign='POSITIVE' if payload['proposed_hypothesis']=='H_PLUS' else 'NEGATIVE'
    if directional:
        expected_relation=DIRECTIONAL_RELATIONSHIPS.get(payload['candidate_direction'])
        if (not expected_relation or payload['proposed_hypothesis']!='H_PLUS'
                or (payload['relationship_id'],payload['leader_change'],payload['proposed_direction'])!=expected_relation):
            raise ValueError('screening_directional_relationship_mismatch')
        sign=expected_relation[2]
    if payload['proposed_direction']!=sign or payload['hypotheses']!=HYPOTHESES:
        raise ValueError('screening_hypothesis_changed')
    if type(payload['horizon_minutes']) is not int or not 1<=payload['horizon_minutes']<=1440:
        raise ValueError('screening_invalid_horizon')
    if set(payload['market_definition'])!=set(DEFINITION_KEYS): raise ValueError('screening_definition_fields')
    m=payload['market_definition']
    if (m['market_id']!='562793' or m['outcome_asset_id']!=ASSET or m['outcome_label']!='Yes'
            or not m['resolution_criteria']
            or not all(w in m['question'].lower() for w in ('democratic','senate','2026'))):
        raise ValueError('screening_market_identity')
    safe_text(json.dumps(payload,ensure_ascii=False))


def validate_response(value, payload, schema, model, *, decision_policy='UNANIMOUS_VALID_ELSE_ABSTAIN'):
    if list(Draft202012Validator(schema).iter_errors(value)):
        raise ValueError('screening_response_schema')
    if (value['relationship_id']!=payload['relationship_id'] or value['horizon_minutes']!=payload['horizon_minutes']
            or value['model']!=model): raise ValueError('screening_response_identity')
    d=value['semantic_decision']; direction=value['transmission_direction']; h=value['hypotheses']
    opposite='NEGATIVE' if payload['proposed_direction']=='POSITIVE' else 'POSITIVE'
    if decision_policy=='UNANIMOUS_VALID_ELSE_ABSTAIN':
        both=h['H_PLUS']['assessment']=='POSSIBLE' and h['H_MINUS']['assessment']=='POSSIBLE'
        if both and d!='ABSTAIN': raise ValueError('screening_competing_paths_require_abstain')
        if d=='ALLOW' and (value['economic_plausibility']!='POSSIBLE' or direction!=payload['proposed_direction']
                          or value['horizon_assessment']!='COMPATIBLE'
                          or h[payload['proposed_hypothesis']]['assessment']!='POSSIBLE'):
            raise ValueError('screening_unsupported_allow')
        if d=='VETO' and not (value['economic_plausibility']=='IMPLAUSIBLE' or
                              (direction==opposite and value['horizon_assessment']=='COMPATIBLE')):
            raise ValueError('screening_unsupported_veto')
    elif decision_policy=='RELATIVE_PLAUSIBILITY_VALID_ELSE_ABSTAIN':
        # A relative judgment may acknowledge both paths and an unproven horizon.
        # A stated incompatibility or a contradictory direction still cannot ALLOW.
        if d=='ALLOW' and (value['economic_plausibility']=='IMPLAUSIBLE'
                          or direction!=payload['proposed_direction']
                          or value['horizon_assessment']=='INCOMPATIBLE'
                          or h[payload['proposed_hypothesis']]['assessment']!='POSSIBLE'):
            raise ValueError('screening_unsupported_allow')
        other='H_MINUS' if payload['proposed_hypothesis']=='H_PLUS' else 'H_PLUS'
        if d=='VETO' and not (value['economic_plausibility']=='IMPLAUSIBLE'
                             or value['horizon_assessment']=='INCOMPATIBLE'
                             or (direction==opposite and h[other]['assessment']=='POSSIBLE')):
            raise ValueError('screening_unsupported_veto')
    else:
        raise ValueError('screening_unknown_decision_policy')
    safe_text(json.dumps(value,ensure_ascii=False))
    return value


def abstain(payload,model,reason):
    return {'relationship_id':payload['relationship_id'],'model':model,'horizon_minutes':payload['horizon_minutes'],
            'economic_plausibility':'UNCERTAIN','transmission_direction':'AMBIGUOUS',
            'hypotheses':{k:{'assessment':'NOT_REJECTED' if k=='H_ZERO' else 'UNSUPPORTED',
                             'reason':'No validated model conclusion: '+reason} for k in HYPOTHESES},
            'horizon_assessment':'NOT_ESTABLISHED','main_uncertainties':[
                'Already priced information','Unverified congressional-policy link','Unverified policy-supply link',
                'Transmission horizon not established','Other oil drivers may dominate'],
            'semantic_decision':'ABSTAIN','reason':reason}


def annotate(payload,policy,client,*,clock):
    started=clock();mono=time.monotonic()
    record={'input':payload,'input_hash':digest(payload),'policy_hash':digest(policy),'started_at':iso(started),
            'model':policy['model'],'model_digest':policy['model_digest'],'provider':client.provider,
            'inference_kind':client.inference_kind,'prompt_hash':policy['_prompt_hash'],'prompt_version':policy['prompt_version'],
            'schema_hash':policy['_schema_hash'],'replicate_index':policy['_replicate_index'],
            'status':'ERROR','tool_calls':0,'order_authority':False,'raw_response':None,
            'response':abstain(payload,policy['model'],'not_evaluated'),'error_code':None}
    try:
        validate_input(payload)
        result=client.infer(payload,policy)
        if result.get('tool_calls')!=0 or result.get('model_digest')!=policy['model_digest']:
            raise ValueError('screening_model_or_tools_mismatch')
        record['raw_response']=clean(result['text'])
        for k in ('runtime_version','usage','timings_ns','cost_usd','cost_status','quantization'):
            record[k]=result.get(k)
        record['response']=validate_response(json.loads(result['text']),payload,policy['_schema'],policy['model'],
                                             decision_policy=policy['decision_policy'])
        record['status']='OK'
    except Exception as exc:
        reason=str(exc) if isinstance(exc,ValueError) and str(exc).startswith(('screening_','llm_')) else type(exc).__name__
        record.update(error_code=reason,response=abstain(payload,policy['model'],reason))
    record['completed_at']=iso(clock());record['latency_ms']=round((time.monotonic()-mono)*1000,3)
    if stamp(record['completed_at'])<stamp(started):
        record.update(status='ERROR',error_code='screening_clock_reversal',response=abstain(payload,policy['model'],'screening_clock_reversal'))
    record['record_hash']=digest(record)
    return record


def evaluate_repeats(item,policy,store,*,client=None,clock=now):
    payload=item['payload'];validate_input(payload)
    if digest(payload)!=item['input_hash'] or stamp(item['authored_at'])>stamp(clock()):
        raise ValueError('screening_input_hash_or_time')
    client=client or LocalClient()
    rows=[]
    for index in range(policy['repeat_count']):
        # Fixed, durable slots: repeat requests differ ONLY in the store key.
        p={k:deepcopy(v) for k,v in policy.items() if k!='cache_path'}
        p['_replicate_index']=index
        if not p['enabled']:
            class Disabled:
                provider='ollama_local';inference_kind='NO_INFERENCE'
                def infer(self,*args): raise ValueError('screening_disabled')
            result={'record':annotate(payload,p,Disabled(),clock=clock),'cache_hit':False,'inference_attempted':False}
        else:
            result=store.evaluate(payload,p,client,clock=clock,input_builder=lambda x,**kw:x,
                annotator=annotate,response_validator=lambda value,pol:validate_response(
                    value,payload,pol['_schema'],pol['model'],decision_policy=pol['decision_policy']))
        rows.append(result)
    return rows


def freeze(item,rows,policy,*,clock=now):
    records=[r['record'] for r in rows]
    count=policy['repeat_count']
    if len(records)!=count or {r['replicate_index'] for r in records}!=set(range(count)):
        raise ValueError('screening_distinct_slots_required')
    if any(r['input_hash']!=item['input_hash'] or digest({k:v for k,v in r.items() if k!='record_hash'})!=r['record_hash'] for r in records):
        raise ValueError('screening_record_integrity')
    completed=max(stamp(r['completed_at']) for r in records);applicable=stamp(clock())
    if applicable<completed: raise ValueError('screening_cannot_backdate_freeze')
    valid=all(r['status']=='OK' for r in records)
    signatures=[(r['response']['semantic_decision'],r['response']['transmission_direction'],r['response']['horizon_assessment']) for r in records]
    pairs=[(i,j) for i in range(count) for j in range(i+1,count)]
    agreement=sum(signatures[i]==signatures[j] for i,j in pairs)/len(pairs) if pairs else None
    decision=signatures[0][0] if valid and len(set(signatures))==1 else 'ABSTAIN'
    result={'relationship_id':item['payload']['relationship_id'],'proposed_hypothesis':item['payload']['proposed_hypothesis'],
            'proposed_direction':item['payload']['proposed_direction'],'horizon_minutes':item['payload']['horizon_minutes'],
            'definition_hash':item['definition_hash'],'input_hash':item['input_hash'],'input':item['payload'],
            'source_provenance':{k:v for k,v in item.items() if k!='payload'},
            'model':policy['model'],'model_digest':policy['model_digest'],'prompt_version':policy['prompt_version'],
            'prompt_hash':policy['_prompt_hash'],'schema_hash':policy['_schema_hash'],
            'started_at':min(r['started_at'] for r in records),'completed_at':iso(completed),'applicable_from':iso(applicable),
            'semantic_decision':decision,'consistency_status':('SINGLE_EVALUATION' if count==1 else 'UNANIMOUS' if agreement==1 else 'DISAGREEMENT') if valid else 'INCOMPLETE',
            'decision_pairwise_agreement':sum(signatures[i][0]==signatures[j][0] for i,j in pairs)/len(pairs) if valid and pairs else None,
            'direction_horizon_decision_agreement':agreement if valid else None,
            'replicate_records':records,'cache_hits_this_run':sum(r['cache_hit'] for r in rows),
            'new_attempts_this_run':sum(r['inference_attempted'] for r in rows),
            'inference_kind':records[0]['inference_kind'] if len({r['inference_kind'] for r in records})==1 else 'MIXED',
            'order_authority':False,'policy':policy['decision_policy'],
            'scope':'SEMANTIC_PLAUSIBILITY_NOT_PREDICTIVE_VALIDATION'}
    result['freeze_id']='PECO-FROZEN-'+digest(result)[:24]
    result['freeze_hash']=digest(result)
    return result


def validate_frozen(frozen):
    if digest({k:v for k,v in frozen.items() if k!='freeze_hash'})!=frozen.get('freeze_hash'):
        raise ValueError('screening_frozen_hash_mismatch')
    if not stamp(frozen['started_at'])<=stamp(frozen['completed_at'])<=stamp(frozen['applicable_from']):
        raise ValueError('screening_frozen_time_reversal')
    if digest(frozen['input'])!=frozen['input_hash'] or frozen['order_authority'] is not False:
        raise ValueError('screening_frozen_input_or_authority')
    return frozen


def apply_frozen(frozen,candidate,*,order_submitted_at=None):
    validate_frozen(frozen)
    direction=frozen['input'].get('candidate_direction')
    if direction and direction!=candidate['direction']:
        return {'status':'DIRECTION_MISMATCH','decision':'ABSTAIN','pretrade':False}
    if (candidate['market_id']!='562793' or candidate['symbol']!='MCLZ26' or candidate['hypothesis']!='H+'
            or frozen['proposed_hypothesis']!='H_PLUS'):
        return {'status':'RELATIONSHIP_MISMATCH','decision':'ABSTAIN','pretrade':False}
    if candidate['evaluation_horizon_minutes']!=frozen['horizon_minutes'] or candidate['definition_hash']!=frozen['definition_hash']:
        return {'status':'HORIZON_OR_DEFINITION_MISMATCH','decision':'ABSTAIN','pretrade':False}
    created=stamp(candidate['signal_created_at']);available=stamp(frozen['applicable_from'])
    if available>created or (order_submitted_at and available>stamp(order_submitted_at)):
        return {'status':'POSTHOC_ONLY','decision':'ABSTAIN','screening_decision':frozen['semantic_decision'],'pretrade':False}
    if frozen['inference_kind']!='REAL_LLM' and candidate['data_kind']!='SYNTHETIC':
        return {'status':'MOCK_NOT_APPLICABLE_TO_REAL_DATA','decision':'ABSTAIN','pretrade':False}
    return {'status':'PRECOMMITTED_SHADOW','decision':frozen['semantic_decision'],'pretrade':True,
            'freeze_id':frozen['freeze_id'],'available_at':frozen['applicable_from'],
            'order_authority':False}
