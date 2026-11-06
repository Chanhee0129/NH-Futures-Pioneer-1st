"""PECO candidate semantics. Reuses the pinned local client and B4 cache engine."""
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import time
from urllib.parse import urlsplit
import yaml
from ..common import digest, iso, stamp
from .local_client import LocalClient, validate_local_policy
from .local_cache import LocalAnnotationStore
from ...llm_shadow import SECRET, INJECTION, clean

ASSET = '113287701564209339913693347405685749986285999146352375265161592243948562084773'
SECRET_FIELD = re.compile(r'api[_ -]?key|app[_ -]?secret|account[_ -]?(number|no)|계좌번호|authorization', re.I)


def load_policy(path, *, enable=False):
    path = Path(path).resolve()
    p = yaml.safe_load(path.read_text(encoding='utf-8'))
    expected={'schema_version','enabled','mode','provider','model','model_digest','quantization','base_url',
              'think','temperature','seed','timeout_seconds','num_ctx','num_predict','daily_max_calls',
              'judgment_ttl_seconds','max_description_chars','prompt_version','prompt_file','schema_file',
              'evidence_path','evaluation_horizon_minutes','cache_path'}
    if not isinstance(p,dict) or set(p)!=expected:
        raise ValueError('llm_unexpected_policy_fields')
    if p['mode'] != 'SHADOW_ONLY' or p['provider'] != 'ollama_local' or type(p['enabled']) is not bool:
        raise ValueError('llm_shadow_only_policy_required')
    validate_local_policy(p)
    if not 1 <= p['timeout_seconds'] <= 120 or not 1 <= p['evaluation_horizon_minutes'] <= 1440:
        raise ValueError('llm_invalid_timeout_or_horizon')
    if not 1 <= p['judgment_ttl_seconds'] <= 86400:
        raise ValueError('llm_invalid_cache_ttl')
    p['enabled'] = p['enabled'] or enable
    p['_prompt_file'] = (path.parent / p['prompt_file']).read_text(encoding='utf-8')
    p['_schema'] = json.loads((path.parent / p['schema_file']).read_text(encoding='utf-8'))
    p['_prompt_hash'], p['_schema_hash'] = digest(p['_prompt_file']), digest(p['_schema'])
    p['evidence_path'] = str((path.parent / p['evidence_path']).resolve())
    p['cache_path'] = str((path.parent / p['cache_path']).resolve())
    return p


def signal_id(session_id, c):
    return 'PECO-' + digest([str(session_id), str(c['id']), c['reference_generation'],
                             iso(c['created_at']), c['side']])[:32]


def safe_text(value):
    value = str(value)
    if SECRET.search(value) or SECRET_FIELD.search(value):
        raise ValueError('llm_sensitive_text_excluded')
    if INJECTION.search(value):
        raise ValueError('llm_untrusted_instruction_excluded')
    return value


def candidate_snapshot(c, observation, manifest, decision_at):
    """Allowlist only. No broker state, PnL, account details or future prices."""
    definition = observation.get('market_definition', {})
    if (definition.get('market_id') != '562793' or definition.get('outcome_label') != 'Yes'
            or definition.get('outcome_asset_id') != ASSET
            or not all(s in definition.get('question', '').lower() for s in ('democratic','senate','2026'))
            or not definition.get('resolution_criteria')):
        raise ValueError('llm_market_identity_unverified')
    if observation.get('status') != 'GAMMA_DISPLAY_ONLY' or observation.get('ok') is not True:
        raise ValueError('llm_probability_observation_invalid')
    created, received, sent, decided = map(stamp, (c['created_at'], observation['received_at'],
                                                   observation['sent_at'], decision_at))
    if not sent <= received <= created <= decided:
        raise ValueError('llm_candidate_time_reversal')
    if c['side'] not in (-1,1) or isinstance(c['side'],bool):
        raise ValueError('llm_invalid_candidate_direction')
    if any(isinstance(c[k],bool) or not math.isfinite(float(c[k])) or not 0 <= c[k] <= 1 for k in ('p','reference')):
        raise ValueError('llm_invalid_candidate_probability')
    if abs(float(c['p'])-float(observation['p'])) > 1e-10:
        raise ValueError('llm_candidate_probability_mismatch')
    cfg = manifest['config']
    if (c['p']-c['reference'])*c['side'] < cfg['threshold_pp']/100-1e-10:
        raise ValueError('llm_candidate_below_existing_threshold')
    if decided-created > timedelta(minutes=cfg['signal_ttl_min']):
        raise ValueError('llm_candidate_first_seen_after_ttl')
    full_definition = {k: safe_text(definition[k]) for k in
                       ('market_id','question','resolution_criteria','outcome_label','outcome_asset_id')}
    return {'signal_id': signal_id(manifest['session']['id'],c), 'candidate_id': str(c['id']),
        'session_id': manifest['session']['id'], 'reference_generation': c['reference_generation'],
        'market_id': '562793', 'symbol': 'MCLZ26', 'hypothesis': 'H+',
        'signal_created_at': iso(created), 'signal_decision_at': iso(decided),
        'probability_received_at': iso(received), 'probability_requested_at': iso(sent),
        'signal_expires_at': iso(created+timedelta(minutes=cfg['signal_ttl_min'])),
        'reference_probability': c['reference'], 'current_probability': c['p'],
        'political_change_pp': round((c['p']-c['reference'])*100,10),
        'direction': 'LONG' if c['side']==1 else 'SHORT',
        'market_definition': full_definition, 'definition_hash': digest(full_definition),
        'probability_source': 'GAMMA_DISPLAY_ONLY', 'source_price_freshness_verified': False,
        'provider_price_timestamp': None, 'metadata_updated_at': observation.get('metadata_updated_at'),
        'evaluation_horizon_minutes': cfg['hold_min'], 'mode': manifest['mode'],
        'data_kind': 'SYNTHETIC' if manifest.get('data_kind')=='SYNTHETIC' else 'REAL_OBSERVED_UNVERIFIED',
        'order_authority': False}


def evidence_asof(documents, cutoff, *, synthetic=False):
    selected, audit, ids = [], [], set()
    if not isinstance(documents,list) or len(documents)>10:
        raise ValueError('llm_evidence_list_limit_10')
    for raw in documents:
        eid = clean(raw.get('evidence_id', raw.get('id','')))
        reason = None
        try:
            if not eid or eid in ids:
                raise ValueError('duplicate_or_missing_id')
            ids.add(eid)
            source = str(raw.get('source_url',raw.get('source','')))
            source_type = raw.get('source_type','news')
            if source_type not in ('news','official','analysis','synthetic'):
                raise ValueError('unknown_source_type')
            url = urlsplit(source)
            if not ((url.scheme=='https' and url.hostname and not url.username and not url.password)
                    or (synthetic and source_type=='synthetic' and url.scheme=='synthetic')):
                raise ValueError('unverified_source_url')
            published, received = stamp(raw['published_at']),stamp(raw['received_at'])
            if not published <= received <= stamp(cutoff):
                raise ValueError('future_or_reversed_evidence_time')
            if source_type=='news' and stamp(cutoff)-published>timedelta(days=7):
                raise ValueError('stale_news')
            text = safe_text(raw['text'])
            if not 10<=len(text)<=3000:
                raise ValueError('evidence_text_size')
            selected.append({'evidence_id':eid, 'source_url':safe_text(source), 'source_type':source_type,
                             'published_at':iso(published),'received_at':iso(received),'text':text})
        except (ValueError,KeyError,TypeError) as exc:
            reason = str(exc) if isinstance(exc,ValueError) else type(exc).__name__
        audit.append({'evidence_id':eid,'included':reason is None,'reason':reason})
    return selected,audit


def input_for(candidate, documents, experiment):
    if experiment not in ('E1','E2'):
        raise ValueError('llm_unknown_experiment')
    docs,audit = evidence_asof(documents,candidate['signal_decision_at'],
                              synthetic=candidate['data_kind']=='SYNTHETIC')
    if experiment=='E1':
        docs=[]
    for row in audit:
        row['provided_to_model']=experiment=='E2' and row['included']
    # Operational identity/provenance remains in candidate, not a source of answers.
    keys = ('signal_id','direction','reference_probability','current_probability','political_change_pp',
            'hypothesis','market_definition','probability_source','source_price_freshness_verified',
            'signal_decision_at','evaluation_horizon_minutes')
    payload={k:candidate[k] for k in keys}
    payload.update(experiment=experiment, evidence=docs)
    return payload,audit


def validate_response(value, payload, schema):
    # Strict local enforcement, including no extra order/quantity/price fields.
    if not isinstance(value,dict) or set(value)!=set(schema['required']):
        raise ValueError('llm_schema_fields')
    for key,spec in schema['properties'].items():
        v=value[key]
        if 'enum' in spec and v not in spec['enum']:
            raise ValueError('llm_schema_enum')
        if spec.get('type')=='string' and (not isinstance(v,str) or not spec.get('minLength',1)<=len(v)<=spec.get('maxLength',200)):
            raise ValueError('llm_schema_text')
        if spec.get('type')=='array' and (not isinstance(v,list) or len(v)>10 or any(not isinstance(x,str) or len(x)>500 for x in v)):
            raise ValueError('llm_schema_array')
    if value['signal_id']!=payload['signal_id']:
        raise ValueError('llm_signal_id_mismatch')
    allowed={d['evidence_id'] for d in payload['evidence']}
    for key in ('supporting_evidence_ids','contradicting_evidence_ids'):
        if len(set(value[key]))!=len(value[key]) or not set(value[key])<=allowed:
            raise ValueError('llm_unknown_or_duplicate_evidence_id')
    if set(value['supporting_evidence_ids']) & set(value['contradicting_evidence_ids']):
        raise ValueError('llm_evidence_direction_conflict')
    if not allowed and value['decision']!='ABSTAIN':
        raise ValueError('llm_no_evidence_requires_abstain')
    if value['decision']=='ALLOW' and (value['hypothesis_assessment']!='SUPPORTS' or
            not value['supporting_evidence_ids'] or value['horizon_assessment']!='SUPPORTED'):
        raise ValueError('llm_unsupported_allow')
    if value['decision']=='VETO' and (value['hypothesis_assessment']!='CONTRADICTS' or not value['contradicting_evidence_ids']):
        raise ValueError('llm_unsupported_veto')
    safe_text(json.dumps(value,ensure_ascii=False))
    return value


def abstain(sid,reason):
    return {'signal_id':sid,'decision':'ABSTAIN','hypothesis_assessment':'INSUFFICIENT',
            'mechanism':'No verified semantic conclusion: '+reason,
            'supporting_evidence_ids':[],'contradicting_evidence_ids':[],
            'counter_hypothesis':'H- and H0 remain competing explanations.',
            'unverified_assumptions':[reason],'horizon_assessment':'UNVERIFIED'}


def annotate(payload, policy, client, *, clock):
    started=clock(); begin=time.monotonic()
    record={'signal_id':payload['signal_id'],'input':payload,'input_hash':digest(payload),
        'started_at':iso(started),'provider':'ollama_local','model':policy['model'],
        'model_digest':policy['model_digest'],'inference_kind':getattr(client,'inference_kind','MOCK'),
        'policy_hash':digest(policy),'prompt_hash':policy['_prompt_hash'],'prompt_version':policy['prompt_version'],
        'schema_hash':policy['_schema_hash'],'status':'ERROR','tool_calls':0,'order_authority':False,
        'raw_response':None,'response':abstain(payload['signal_id'],'not_evaluated'),'error_code':None}
    try:
        if stamp(payload['signal_decision_at'])>stamp(started):
            raise ValueError('llm_signal_from_future')
        result=client.infer(payload,policy)
        if result.get('tool_calls')!=0 or result.get('model_digest')!=policy['model_digest']:
            raise ValueError('llm_tools_or_model_mismatch')
        for k in ('runtime_version','usage','timings_ns','cost_usd','cost_status','quantization'):
            record[k]=result.get(k)
        record['raw_response']=clean(result['text'])
        record['response']=validate_response(json.loads(result['text']),payload,policy['_schema'])
        record['status']='OK'
    except Exception as exc:
        reason=str(exc) if isinstance(exc,ValueError) and str(exc).startswith('llm_') else type(exc).__name__
        record.update(error_code=reason[:100],response=abstain(payload['signal_id'],reason[:100]))
    record['completed_at']=iso(clock())
    record['latency_ms']=round((time.monotonic()-begin)*1000,3)
    if stamp(record['completed_at'])<stamp(started):
        record.update(status='ERROR',error_code='llm_clock_reversal',response=abstain(payload['signal_id'],'llm_clock_reversal'))
    record['record_hash']=digest(record)
    return record


def evaluate(candidate, documents, experiment, policy, store, *, client=None,
             clock=lambda:datetime.now(timezone.utc)):
    payload,audit=input_for(candidate,documents,experiment)
    class Disabled:
        provider='ollama_local'; inference_kind='NO_INFERENCE'
        def infer(self,*args): raise ValueError('llm_disabled')
    if not policy['enabled']:
        result={'record':annotate(payload,policy,Disabled(),clock=clock),'cache_hit':False,'inference_attempted':False}
    else:
        result=store.evaluate(payload,policy,client or LocalClient(),clock=clock,
            input_builder=lambda value,**kw:value,annotator=annotate,
            response_validator=lambda value,p:validate_response(value,payload,p['_schema']))
    return {**result,'evidence_audit':audit,'experiment':experiment,
            'used_at':iso(clock()),'data_kind':candidate['data_kind'],'order_authority':False}
