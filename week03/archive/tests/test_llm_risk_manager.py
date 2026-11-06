"""Direction-specific H+ screening, isolated Journal joins and no S1 changes."""
from copy import deepcopy
from datetime import timedelta
import csv
import hashlib
import json
from pathlib import Path

import pytest

from week03.src.common import digest, iso
from week03.src.llm import relationship_screening as s
from week03.src.llm.local_cache import LocalAnnotationStore
from week03.src.research import semantic_screening as runner
from week03.src.research.peco_shadow_runner import jsonlines
from week03.llm_shadow import save
from week03.tests.test_semantic_screening import Client, ROOT
from week03.tests.test_peco_llm_shadow import AT, candidate, observation, make_source, manifest


def policy(tmp_path):
    p=s.load_policy(ROOT/'config/peco_risk_manager.yaml',enable=True)
    p['cache_path']=str(tmp_path/'directions.sqlite')
    return p


def items(horizon=60):
    m={**observation()['market_definition'],'retrieved_at':iso(AT-timedelta(hours=3)),
       'source_url':'synthetic://market-definition','active':True,'closed':False}
    return s.prepare(m,horizon,authored_at=AT-timedelta(hours=2),trade_directions=True)


def screened(tmp_path,client=None,at=None):
    path=tmp_path/'relationships.json';save(path,{'relationships':items(),'horizon_source':'SYNTHETIC'})
    output=tmp_path/'screened';p=policy(tmp_path);c=client or Client()
    result=runner.screen(path,output,p,client=c,clock=lambda:at or AT-timedelta(minutes=10))
    return result,output/'screening_summary.json',c,path,p


def test_two_hplus_directions_do_not_confuse_short_with_hminus():
    up,down=[x['payload'] for x in items()]
    assert up['proposed_hypothesis']==down['proposed_hypothesis']=='H_PLUS'
    assert (up['candidate_direction'],up['leader_change'],up['proposed_direction'])==('LONG','INCREASE','POSITIVE')
    assert (down['candidate_direction'],down['leader_change'],down['proposed_direction'])==('SHORT','DECREASE','NEGATIVE')
    assert up['relationship_id']!=down['relationship_id']
    for x in (up,down):
        s.validate_input(x)
        assert set(x['hypotheses'])=={'H_PLUS','H_MINUS','H_ZERO'}


@pytest.mark.parametrize('field,value',[('leader_change','INCREASE'),('candidate_direction','LONG'),
    ('proposed_direction','POSITIVE'),('proposed_hypothesis','H_MINUS'),('future_pnl',123)])
def test_direction_contract_or_forbidden_input_rejected(field,value):
    payload=items()[1]['payload'];payload[field]=value
    with pytest.raises(ValueError):s.validate_input(payload)


@pytest.mark.parametrize('decision',['ALLOW','VETO','ABSTAIN'])
def test_one_request_per_direction_and_no_calls_on_later_rerun(tmp_path,decision):
    a,path,c,inputs,p=screened(tmp_path,Client(decision))
    b=runner.screen(inputs,path.parent,p,client=c,clock=lambda:AT+timedelta(days=3))
    assert len(c.calls)==2 and a['new_inference_calls']==2 and b['new_inference_calls']==0
    assert a['summary']==b['summary']
    assert a['summary']['hypothesis_variants']==1 and a['summary']['trade_direction_variants']==2
    for f in a['summary']['frozen_relationships']:
        assert f['semantic_decision']==decision and f['consistency_status']=='SINGLE_EVALUATION'
        assert f['decision_pairwise_agreement'] is None  # no invented repeat consistency


def test_direction_slots_have_distinct_cache_and_keep_original_time(tmp_path):
    p=policy(tmp_path);store=LocalAnnotationStore(p['cache_path']);c=Client()
    first=[s.evaluate_repeats(x,p,store,client=c,clock=lambda:AT-timedelta(minutes=10)) for x in items()]
    again=[s.evaluate_repeats(x,p,store,client=c,clock=lambda:AT-timedelta(minutes=5)) for x in items()]
    assert len(c.calls)==2 and all(x[0]['cache_hit'] for x in again)
    assert [x[0]['record']['completed_at'] for x in first]==[x[0]['record']['completed_at'] for x in again]


@pytest.mark.parametrize('side',[1,-1])
def test_map_exact_direction_and_reject_other_freeze(tmp_path,side):
    a,_,_,_,_=screened(tmp_path,Client('ALLOW'));by=runner.select_frozen(a['summary'])
    c=candidate(side);before=deepcopy(c)
    assert s.apply_frozen(by[c['direction']],c)['decision']=='ALLOW'
    other='SHORT' if side==1 else 'LONG'
    assert s.apply_frozen(by[other],c)['status']=='DIRECTION_MISMATCH'
    assert c==before


def test_direction_bundle_must_be_complete_and_unambiguous(tmp_path):
    a,_,_,_,_=screened(tmp_path)
    for values in ([a['summary']['frozen_relationships'][0]],a['summary']['frozen_relationships'][:1]*2):
        with pytest.raises(ValueError,match='two_direction'):
            runner.select_frozen({'frozen_relationships':values})


@pytest.mark.parametrize('side,decision',[(1,'ALLOW'),(-1,'VETO')])
def test_journal_read_only_deduplicated_direction_mapping(tmp_path,monkeypatch,side,decision):
    source=tmp_path/'source';_,events=make_source(source,side=side)
    events.insert(2,deepcopy(events[1]));jsonlines(source/'events.jsonl',events)
    before=(source/'events.jsonl').read_bytes()
    _,bundle,_,_,_=screened(tmp_path,Client(decisions=['ALLOW','VETO']))
    def forbidden(*args,**kwargs):raise AssertionError('No model or NH calls in comparison')
    monkeypatch.setattr('week03.src.llm.local_client.LocalClient.infer',forbidden)
    monkeypatch.setattr('week03.run.NHClient.__init__',forbidden)
    output=tmp_path/'report';result=runner.compare(source,bundle,output)
    rows=list(csv.DictReader((output/'shadow_comparison.csv').open(encoding='utf-8')))
    assert len(rows)==result['candidate_count']==1 and rows[0]['decision']==decision
    assert rows[0]['s1_fill_kind']=='SYNTHETIC_FIXTURE'
    assert rows[0]['s2_fill_kind']=='COUNTERFACTUAL_LOCAL_SIMULATION'
    assert result['new_llm_calls']==0 and result['order_authority'] is False
    assert (source/'events.jsonl').read_bytes()==before
    assert runner.compare(source,bundle,output)==result


def test_posthoc_cannot_create_comparable_pnl(tmp_path):
    source=tmp_path/'source';make_source(source)
    _,bundle,_,_,_=screened(tmp_path,Client('VETO'),at=AT+timedelta(minutes=2))
    result=runner.compare(source,bundle,tmp_path/'report')
    assert result['mapping_states']=={'POSTHOC_ONLY':1}
    assert result['performance_status']=='NOT_ESTIMABLE' and result['loss_avoided_usd'] is None


def test_verified_fees_take_precedence_over_estimated_net(tmp_path):
    source=tmp_path/'source';_,events=make_source(source)
    events[-1]['trade'].update(net_pnl_usd=16,estimated_net_pnl_usd=18)
    jsonlines(source/'events.jsonl',events)
    _,bundle,_,_,_=screened(tmp_path,Client('ABSTAIN'))
    result=runner.compare(source,bundle,tmp_path/'report')
    assert result['s1_comparable_net_usd']==result['profit_missed_usd']==16
    assert result['s2_counterfactual_net_usd']==0


def test_real_empty_collect_has_no_invented_pnl(tmp_path):
    source=tmp_path/'source';source.mkdir();m=manifest();m.update(mode='collect',data_kind='REAL_OBSERVED_UNVERIFIED')
    save(source/'manifest.json',m);jsonlines(source/'events.jsonl',[])
    _,bundle,_,_,_=screened(tmp_path)
    result=runner.compare(source,bundle,tmp_path/'report')
    assert result['candidate_count']==result['s1_fill_confirmations']==0
    assert result['performance_status']=='NOT_ESTIMABLE' and result['s2_counterfactual_net_usd'] is None


def test_prepare_reads_actual_hold_from_s1_manifest(tmp_path):
    m=manifest();m['config']['hold_min']=120;save(tmp_path/'manifest.json',m)
    market={**observation()['market_definition'],'retrieved_at':iso(AT-timedelta(hours=3)),
            'source_url':'synthetic://definition','active':True,'closed':False}
    save(tmp_path/'market.json',market)
    doc=runner.prepare_file(tmp_path/'market.json',tmp_path/'relations.json',tmp_path/'manifest.json',trade_directions=True)
    assert all(x['payload']['horizon_minutes']==120 for x in doc['relationships'])


def test_current_run_py_byte_hash_and_context_budget(tmp_path):
    # Git CRLF/LF checkout conversion is not a code change. Raw before/after
    # Windows hashes are recorded separately in the actual-run manifest.
    content=(ROOT/'run.py').read_bytes().replace(b'\r\n',b'\n')
    assert hashlib.sha256(content).hexdigest()=='ac413ae7342f832f82ada03820550d1a430fae38fd54911b7a208cbf0541f973'
    p=policy(tmp_path);market=json.loads((ROOT/'config/peco_screening_market.json').read_text(encoding='utf-8'))
    for item in s.prepare(market,60,trade_directions=True):
        size=len((p['_prompt_file']+'INPUT:\n'+json.dumps(item['payload'],ensure_ascii=False)
                  +json.dumps(p['_schema'],ensure_ascii=False)).encode())+512+p['num_predict']
        assert size<=p['num_ctx']
