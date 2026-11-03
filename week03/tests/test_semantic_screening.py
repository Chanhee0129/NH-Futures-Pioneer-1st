"""No-network relationship screening, immutable decisions and shadow integration."""
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
import pytest
from week03.src.common import digest, iso
from week03.src.llm import relationship_screening as s
from week03.src.llm.local_cache import LocalAnnotationStore
from week03.src.research import semantic_screening as runner
from week03.src.research.peco_shadow_runner import jsonlines
from week03.llm_shadow import save, write_csv
from week03.tests.test_peco_llm_shadow import (AT, candidate, observation, manifest, make_source, quote)

ROOT=Path(__file__).resolve().parents[1]


def policy(tmp_path, enabled=True):
    p=s.load_policy(ROOT/'config/peco_semantic_screening.yaml',enable=enabled)
    p['cache_path']=str(tmp_path/'screening.sqlite')
    return p


def items(horizon=60):
    m={**observation()['market_definition'],'retrieved_at':iso(AT-timedelta(hours=3)),
       'source_url':'synthetic://market-definition','active':True,'closed':False}
    return s.prepare(m,horizon,authored_at=AT-timedelta(hours=2))


def response(payload,p,decision):
    v=s.abstain(payload,p['model'],'No proven directional transmission within this horizon.')
    if decision=='ALLOW':
        v.update(semantic_decision='ALLOW',economic_plausibility='POSSIBLE',
                 transmission_direction=payload['proposed_direction'],horizon_assessment='COMPATIBLE')
        v['hypotheses'][payload['proposed_hypothesis']]['assessment']='POSSIBLE'
    elif decision=='VETO':
        v.update(semantic_decision='VETO',economic_plausibility='IMPLAUSIBLE',
                 transmission_direction='NEGATIVE' if payload['proposed_direction']=='POSITIVE' else 'POSITIVE')
    return v


class Client:
    provider='ollama_local';inference_kind='MOCK'
    def __init__(self,decision='ABSTAIN',mutate=None,error=None,decisions=None):
        self.decision=decision;self.mutate=mutate;self.error=error;self.calls=[];self.decisions=decisions
    def infer(self,payload,p):
        self.calls.append(deepcopy(payload))
        if self.error:raise self.error
        d=self.decisions[len(self.calls)-1] if self.decisions else self.decision
        value=response(payload,p,d)
        if self.mutate:self.mutate(value)
        return {'text':json.dumps(value),'tool_calls':0,'model_digest':p['model_digest'],
                'runtime_version':'MOCK','usage':{'input_tokens':200,'output_tokens':100},
                'cost_usd':0,'cost_status':'SYNTHETIC_TEST'}


def evaluate(tmp_path,client=None,p=None,item=None,at=None):
    p=p or policy(tmp_path);item=item or items()[0]
    rows=s.evaluate_repeats(item,p,LocalAnnotationStore(p['cache_path']),client=client or Client(),
                            clock=lambda:at or AT-timedelta(minutes=10))
    return s.freeze(item,rows,p,clock=lambda:at or AT-timedelta(minutes=9)),rows


@pytest.mark.parametrize('i,expected',[(0,'POSITIVE'),(1,'NEGATIVE')])
def test_both_hypotheses_h0_and_direction(tmp_path,i,expected):
    f,rows=evaluate(tmp_path,Client('ALLOW'),item=items()[i])
    assert f['proposed_direction']==expected and f['semantic_decision']=='ALLOW'
    assert rows[0]['record']['response']['hypotheses']['H_ZERO']['assessment']=='NOT_REJECTED'


@pytest.mark.parametrize('decision',['ALLOW','VETO','ABSTAIN'])
def test_valid_decisions(tmp_path,decision):
    f,rows=evaluate(tmp_path,Client(decision));assert f['semantic_decision']==decision
    assert f['consistency_status']=='UNANIMOUS' and all(r['record']['status']=='OK' for r in rows)


@pytest.mark.parametrize('mutate',[
    lambda v:v.update(semantic_decision='BUY'),lambda v:v.update(quantity=1),
    lambda v:v.update(horizon_minutes=10),lambda v:v.update(model='different'),
    lambda v:v.update(horizon_assessment='NOT_ESTABLISHED'),
    lambda v:v['hypotheses']['H_MINUS'].update(assessment='POSSIBLE'),
    lambda v:v['hypotheses']['H_ZERO'].update(assessment='REJECTED'),
    lambda v:v.update(transmission_direction='NEGATIVE')])
def test_inconsistent_or_invalid_allow_fails_closed(tmp_path,mutate):
    f,rows=evaluate(tmp_path,Client('ALLOW',mutate=mutate))
    assert f['semantic_decision']=='ABSTAIN' and f['consistency_status']=='INCOMPLETE'
    assert all(r['record']['status']=='ERROR' for r in rows)


def test_invalid_json(tmp_path):
    class Invalid(Client):
        def infer(self,payload,p):return {**super().infer(payload,p),'text':'not json'}
    f,rows=evaluate(tmp_path,Invalid());assert f['semantic_decision']=='ABSTAIN'
    assert rows[0]['record']['error_code']=='JSONDecodeError'


@pytest.mark.parametrize('error',[TimeoutError(),ValueError('llm_local_transport_failed_no_retry'),
                                ValueError('llm_model_digest_mismatch')])
def test_model_timeout_offline_digest_error(tmp_path,error):
    f,rows=evaluate(tmp_path,Client(error=error));assert f['semantic_decision']=='ABSTAIN'
    assert f['consistency_status']=='INCOMPLETE' and len(rows)==3


def test_disabled_has_no_calls(tmp_path):
    client=Client();f,rows=evaluate(tmp_path,client,p=policy(tmp_path,False))
    assert not client.calls and f['inference_kind']=='NO_INFERENCE'


def test_three_independent_requests_then_cache_keeps_timestamps(tmp_path):
    c=Client();f,rows=evaluate(tmp_path,c);f2,second=evaluate(tmp_path,c,at=AT-timedelta(minutes=5))
    assert len(c.calls)==3 and c.calls[0]==c.calls[1]==c.calls[2]
    assert f['new_attempts_this_run']==3 and f2['new_attempts_this_run']==0
    assert all(r['cache_hit'] for r in second)
    assert [r['record']['completed_at'] for r in rows]==[r['record']['completed_at'] for r in second]
    assert f2['applicable_from']!=f['applicable_from'] # New artifact cannot backdate a cached judgment.


def test_daily_cap(tmp_path):
    p=policy(tmp_path);p['daily_max_calls']=1;c=Client();f,rows=evaluate(tmp_path,c,p=p)
    assert len(c.calls)==1 and f['semantic_decision']=='ABSTAIN'
    assert rows[1]['record']['error_code']=='llm_daily_call_budget_exhausted'


@pytest.mark.parametrize('change',['prompt','digest','horizon'])
def test_changed_definition_separates_cache(tmp_path,change):
    c=Client();p=policy(tmp_path);evaluate(tmp_path,c,p=p)
    item=items()[0]
    if change=='prompt':p['prompt_version']='new-version';p['_prompt_hash']='different'
    elif change=='digest':p['model_digest']='a'*64
    else:item=items(120)[0]
    evaluate(tmp_path,c,p=p,item=item);assert len(c.calls)==6


def test_disagreement_does_not_choose_favorable_output(tmp_path):
    f,_=evaluate(tmp_path,Client(decisions=['ALLOW','ABSTAIN','ALLOW']))
    assert f['semantic_decision']=='ABSTAIN' and f['consistency_status']=='DISAGREEMENT'
    assert f['decision_pairwise_agreement']==pytest.approx(1/3)


@pytest.mark.parametrize('side',[1,-1])
def test_pretrade_maps_both_trade_directions_without_changing_s1(tmp_path,side):
    c=candidate(side);before=deepcopy(c);f,_=evaluate(tmp_path,Client('ALLOW'))
    applied=s.apply_frozen(f,c,order_submitted_at=iso(AT+timedelta(seconds=1)))
    assert applied['decision']=='ALLOW' and applied['pretrade'] and c==before


def test_post_trade_screening_cannot_be_retroactive(tmp_path):
    f,_=evaluate(tmp_path,at=AT+timedelta(minutes=5))
    a=s.apply_frozen(f,candidate());assert a['status']=='POSTHOC_ONLY' and not a['pretrade']


def test_order_before_activation_rejected(tmp_path):
    f,_=evaluate(tmp_path)
    assert s.apply_frozen(f,candidate(),order_submitted_at=iso(AT-timedelta(hours=1)))['status']=='POSTHOC_ONLY'


@pytest.mark.parametrize('change',['horizon','definition','hypothesis','real_data'])
def test_incompatible_mapping(tmp_path,change):
    f,_=evaluate(tmp_path,item=items()[1] if change=='hypothesis' else items()[0]);c=candidate()
    if change=='horizon':c['evaluation_horizon_minutes']=120
    if change=='definition':c['definition_hash']='changed'
    if change=='real_data':c['data_kind']='REAL_OBSERVED_UNVERIFIED'
    assert not s.apply_frozen(f,c)['pretrade']


def test_freeze_tamper_and_backdate_blocked(tmp_path):
    p=policy(tmp_path);f,rows=evaluate(tmp_path,p=p)
    f['semantic_decision']='ALLOW'
    with pytest.raises(ValueError,match='hash'):s.validate_frozen(f)
    with pytest.raises(ValueError,match='backdate'):s.freeze(items()[0],rows,p,clock=lambda:AT-timedelta(hours=1))


def test_no_future_trade_news_fields_in_input(tmp_path):
    i=items()[0];i['payload']['future_return']=1
    with pytest.raises(ValueError,match='input_fields'):evaluate(tmp_path,item=i)


def test_changed_market_identity_blocked(tmp_path):
    i=items()[0];i['payload']['market_definition']['outcome_asset_id']='wrong'
    with pytest.raises(ValueError,match='market_identity'):evaluate(tmp_path,item=i)


def test_screen_freezes_then_rerun_makes_zero_calls(tmp_path):
    p=policy(tmp_path);doc={'relationships':items(),'horizon_source':'SYNTHETIC_TEST'}
    path=tmp_path/'relationships.json';save(path,doc);c=Client();out=tmp_path/'out'
    a=runner.screen(path,out,p,client=c,clock=lambda:AT-timedelta(minutes=10))
    b=runner.screen(path,out,p,client=c,clock=lambda:AT+timedelta(hours=3))
    assert len(c.calls)==6 and b['new_inference_calls']==0 and a['summary']==b['summary']
    p['prompt_version']='changed'
    with pytest.raises(ValueError,match='frozen_run_changed'):runner.screen(path,out,p,client=c)


def bundle(tmp_path,decision,at=None):
    f,_=evaluate(tmp_path,Client(decision),at=at)
    path=tmp_path/'frozen.json';save(path,{'frozen_relationships':[f]});return path


@pytest.mark.parametrize('decision,pnl,loss,profit',[('VETO',-22,22,0),('ABSTAIN',18,0,18)])
def test_shadow_loss_avoided_profit_missed(tmp_path,decision,pnl,loss,profit):
    source=tmp_path/'source';_,events=make_source(source)
    events[-1]['trade'].update(estimated_net_pnl_usd=pnl,net_pnl_usd=pnl);jsonlines(source/'events.jsonl',events)
    before=(source/'events.jsonl').read_bytes()
    result=runner.compare(source,bundle(tmp_path,decision),tmp_path/'report')
    assert result['performance_status']=='COUNTERFACTUAL_ESTIMATE'
    assert result['loss_avoided_usd']==loss and result['profit_missed_usd']==profit
    assert result['s2_counterfactual_net_usd']==0 and result['new_llm_calls']==0
    assert (source/'events.jsonl').read_bytes()==before and result['data_kind']=='SYNTHETIC'


def test_allow_requires_quotes_no_copied_s1_fill(tmp_path):
    source=tmp_path/'source';make_source(source)
    result=runner.compare(source,bundle(tmp_path,'ALLOW'),tmp_path/'report')
    assert result['s2_counterfactual_net_usd'] is None and result['performance_status']=='NOT_ESTIMABLE'


def test_allow_uses_next_quote_and_same_costs(tmp_path):
    source=tmp_path/'source';make_source(source)
    q=[quote(0,90),quote(3,100,100.01),quote(8,99.80,99.81),quote(9,99.80,99.81)]
    write_csv(source/'quotes.csv',list(q[0]),q)
    out=tmp_path/'report';result=runner.compare(source,bundle(tmp_path,'ALLOW'),out)
    assert result['performance_status']=='COUNTERFACTUAL_ESTIMATE'
    assert result['s2_counterfactual_net_usd']==pytest.approx(-23)
    assert 'COUNTERFACTUAL_LOCAL_SIMULATION' in (out/'shadow_comparison.csv').read_text()


def test_posthoc_no_comparable_profit(tmp_path):
    source=tmp_path/'source';make_source(source)
    result=runner.compare(source,bundle(tmp_path,'VETO',AT+timedelta(minutes=10)),tmp_path/'report')
    assert result['mapping_states']=={'POSTHOC_ONLY':1} and result['comparable_trades']==0
    assert result['loss_avoided_usd'] is None


def test_no_trade_is_not_actual_performance(tmp_path):
    source=tmp_path/'source';make_source(source,closed=False)
    result=runner.compare(source,bundle(tmp_path,'ABSTAIN'),tmp_path/'report')
    assert result['s1_fill_confirmations']==0 and result['performance_status']=='NOT_ESTIMABLE'


def test_s1_defaults_and_no_trading_imports():
    from week03.run import make_parser
    p=make_parser().parse_args([])
    assert (p.threshold_pp,p.hold_min,p.max_entries,p.daily_loss_usd)==(2,60,2,50)
    text=(ROOT/'src/research/semantic_screening.py').read_text()
    assert 'LocalClient' not in text and 'nh_demo' not in text and 'Executor' not in text


def test_context_budget_actual_full_official_definition(tmp_path):
    p=policy(tmp_path);m=json.loads((ROOT/'config/peco_screening_market.json').read_text(encoding='utf-8'))
    for i in s.prepare(m,60):
        used=len((p['_prompt_file']+'INPUT:\n'+json.dumps(i['payload'],ensure_ascii=False)
                  +json.dumps(p['_schema'],ensure_ascii=False)).encode())+512+p['num_predict']
        assert used<=p['num_ctx']
