"""Research must neither fabricate historical execution nor authorize orders."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from week04.overseas.recalibration import (specifications,features,simulate,metrics,scenario_cost,
    walk_forward,choose,stationarity,completed_sessions,run,SCENARIOS)
from week04.overseas.market import KST
from week04.overseas.market_data import snapshot,download_history
from week04.overseas.readiness import readiness
from week04.overseas.provider import OverseasDecisionProvider
from week04.overseas.strategy_rehearsal import candidate_fixture
from week04.overseas.qualification import require_qualification
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot
from opportunity.engine import OpportunityEngine

AT=datetime(2026,11,10,16,tzinfo=KST)


def cfg():return candidate_fixture()[0].config


def spec():return next(s for s in specifications(cfg()) if s['id']=='b60-l60-e2-t0.5-s3.5')


def rows(sign=1):
    base={'day':'2026-11-10','session':'2026-11-10','ready':True,'signal_z':sign*2.4,
          'beta':.9,'ref_a':2800.,'ref_b':50000.,'mean_a':2800.,'mean_b':50000.,
          'var_a':4.,'var_b':100.,'cov':0.,'baseline_contiguous':True,'b':50000.}
    return [{**base,'at':AT.isoformat(),'a':2800+sign*5},
            {**base,'at':(AT+timedelta(minutes=1)).isoformat(),'a':2800+sign*.5}]


def test_grid_is_explicit_and_keeps_live_settings():
    c=cfg();before=c.to_dict();grid=specifications(c)
    assert len(grid)==216 and c.to_dict()==before
    assert all(s['config'].candidate_ttl_seconds==30 and s['config'].max_hedge_error==.05 for s in grid)
    low=[s for s in grid if s['entry']==1]
    assert low and all(s['rearm']==.75 and s['rearm_sensitivity_only'] for s in low)
    assert all(s['rearm']==1 for s in grid if s['entry']>1)


def test_fee_calculation_preserves_twelve_usd_only_for_two_plus_one():
    c=cfg();assert scenario_cost(2,1,c,0,0)==12
    assert scenario_cost(1,1,c,0,0)==8
    assert scenario_cost(2,1,c,1,1)==16.5
    assert scenario_cost(2,1,c,2,2)==21


@pytest.mark.parametrize('sign',[-1,1])
def test_price_replay_direction_and_cost_are_scenarios(sign):
    es,gates=simulate(rows(sign),spec());e=es[0]
    assert e['outcome']=='TARGET_CLOSE' and e['qa']==2 and e['qb']==1
    assert e['sign']==sign and e['net_scenarios']['base']==pytest.approx(28.5)
    assert e['net_scenarios']['stress']<e['net_scenarios']['base']
    assert e['executable_verified'] is False and metrics(es)['actual_cost_adjusted_pnl_usd'] is None


@pytest.mark.parametrize('sign',[-1,1])
def test_stop_close_uses_frozen_effective_beta(sign):
    data=rows(sign);data[1]['a']=2800+sign*10;es,_=simulate(data,spec())
    assert es[0]['outcome']=='STOP_CLOSE' and es[0]['gross_scenario_usd']==pytest.approx(-50)


def test_gap_never_becomes_forward_fill_or_pnl():
    data=rows();data[1]['at']=(AT+timedelta(minutes=2)).isoformat();es,_=simulate(data,spec())
    assert es[0]['outcome']=='CENSORED_GAP' and es[0]['net_scenarios'] is None
    assert metrics(es)['completed']==0


def test_no_future_exit_at_end():
    es,_=simulate(rows()[:1],spec());assert es[0]['outcome']=='CENSORED_END'


@pytest.mark.parametrize('bad',['cost','notional','baseline','hours','beta'])
def test_scenario_risk_conditions_not_waived(bad):
    s=spec();data=rows()
    if bad=='cost':s['config']=replace(s['config'],naver=replace(s['config'].stock,fee_per_contract=100))
    if bad=='notional':s['config']=replace(s['config'],max_gross_notional=1000)
    if bad=='baseline':
        for r in data:r['baseline_contiguous']=False
    if bad=='hours':
        for i,r in enumerate(data):r['at']=(AT+timedelta(hours=7,minutes=i)).isoformat()
    if bad=='beta':
        for r in data:r['beta']=0
    es,gates=simulate(data,s);assert not es


def test_native_feature_parity_and_prefix_invariance():
    engine,c,now=candidate_fixture();pairs=[]
    for row in engine.history:
        pairs.append(tuple({'symbol':l.symbol,'bar_end':l.bar_end.isoformat(),'close':l.close,'volume':l.volume,
                            'exchange_session':l.bar_end.date().isoformat()} for l in (row.stock,row.index)))
    full,_=features(pairs,engine.config);prefix,_=features(pairs[:72],engine.config)
    assert prefix==full[:72]
    native=OpportunityEngine(engine.config)
    for pair in pairs:
        at=datetime.fromisoformat(pair[0]['bar_end'])+timedelta(seconds=2)
        result=native.update(snapshot(pair,at))
    assert full[-1]['signal_z']==pytest.approx(result['metrics']['z_score'])
    assert full[-1]['beta']==pytest.approx(native.model['beta'])
    assert datetime.fromisoformat(full[-1]['baseline_last_bar'])<datetime.fromisoformat(full[-1]['at'])
    assert datetime.fromisoformat(full[-1]['model_last_return'])<datetime.fromisoformat(full[-1]['at'])


def test_summer_kst_morning_does_not_compare_utc_calendar_date():
    engine,_,_=candidate_fixture();pairs=[]
    start=datetime(2026,7,15,7,1,tzinfo=KST)
    for i,row in enumerate(engine.history):
        end=start+timedelta(minutes=i)
        pairs.append(tuple({'symbol':l.symbol,'bar_end':end.isoformat(),'close':l.close,'volume':l.volume,
            'exchange_session':'2026-07-15'} for l in (row.stock,row.index)))
    records,_=features(pairs,engine.config);first=next(r for r in records if r['ready'])
    assert datetime.fromisoformat(first['at']).astimezone(KST)==datetime(2026,7,15,8,15,tzinfo=KST)


def test_small_sample_is_unestimable():
    es,_=simulate(rows(),spec());m=metrics(es)
    assert m['target_close_rate'] is None and m['scenarios']['stress']['mean_lower_2se_usd'] is None


def test_closed_trade_drawdown_not_annualized_or_win_rate():
    es=[]
    for i,n in enumerate([10,-20,5,-10]):
        es.append({'outcome':'TIME','hold_seconds':60,'max_adverse_gross_usd':min(n,0),
                   'net_scenarios':{s:n for s in SCENARIOS}})
    assert metrics(es)['scenarios']['base']['closed_trade_drawdown_usd']==25


def make_episode(day,net):
    return {'session':day,'entry_at':day+'T16:00:00+09:00','exit_at':day+'T16:10:00+09:00',
        'outcome':'TARGET_CLOSE','hold_seconds':600,'max_adverse_gross_usd':-1,
        'net_scenarios':{k:net for k in SCENARIOS}}


def test_selection_never_reads_final_holdout():
    days=[(AT.date()+timedelta(days=i)).isoformat() for i in range(25)]
    results={s:[make_episode(d,n) for d in days for _ in range(3)] for s,n in [('base',1),('research',5)]}
    a=walk_forward(results,days,'base')
    for e in results['research']:
        if e['session'] in days[-5:]:e['net_scenarios']={s:-10000 for s in SCENARIOS}
    b=walk_forward(results,days,'base')
    assert a['selected_id']==b['selected_id']=='research' and a['folds']==b['folds']
    assert b['holdout']['scenarios']['base']['sum_usd']<0 and not b['live_promotion_allowed']
    assert all(f['train_end']<f['validation_start']<=f['validation_end']<days[-5] for f in b['folds'])


def test_no_selection_without_independent_sample():
    assert choose({'other':[make_episode('2026-11-10',100000)]},'base')=='base'
    assert walk_forward({},['2026-11-10'],'base')['status']=='INSUFFICIENT_CHRONOLOGICAL_SESSIONS'


@pytest.mark.parametrize('when,days,expected',[
    ('2026-11-10T23:00:00+09:00',['2026-11-09','2026-11-10'],['2026-11-09']),
    ('2026-07-15T05:59:00+09:00',['2026-07-14'],[]),
    ('2026-07-15T06:00:00+09:00',['2026-07-14'],['2026-07-14']),
    ('2026-11-11T06:59:00+09:00',['2026-11-10'],[]),
    ('2026-11-11T07:00:00+09:00',['2026-11-10'],['2026-11-10'])])
def test_forming_exchange_session_never_enters_final_holdout(when,days,expected):
    assert completed_sessions(days,datetime.fromisoformat(when))==expected


def test_research_rerun_next_year_does_not_promote_partial_capture(tmp_path):
    engine,_,_=candidate_fixture()
    pairs=[tuple({'symbol':l.symbol,'bar_end':l.bar_end.isoformat(),'close':l.close,'volume':l.volume,
                  'exchange_session':l.bar_end.date().isoformat()} for l in (r.stock,r.index)) for r in engine.history]
    class FutureClock(datetime):
        @classmethod
        def now(cls,tz=None):return cls(2030,1,1,tzinfo=tz)
    with patch('week04.overseas.recalibration.datetime',FutureClock):
        report=run(pairs,engine.config,{},tmp_path/'research')
    assert report['completed_sessions_for_selection']==[]
    assert report['excluded_ongoing_sessions']==['2026-11-10']
    assert datetime.fromisoformat(report['selection_cutoff'])==datetime.fromisoformat(pairs[-1][0]['bar_end'])
    assert report['live_settings_changed'] is False


@pytest.mark.parametrize('days,pages',[(0,1),(121,1),(14,0),(14,401),(True,10)])
def test_history_requests_are_bounded(tmp_path,days,pages):
    with pytest.raises(ValueError,match='HISTORY_BOUNDS'):download_history(None,{},tmp_path/'no-read',days,pages)


def test_statistical_diagnostic_does_not_fill_gaps():
    pair=lambda t:({'bar_end':t.isoformat(),'exchange_session':'2026-11-10','close':2800},
                   {'bar_end':t.isoformat(),'exchange_session':'2026-11-10','close':50000})
    r=stationarity([pair(AT+timedelta(minutes=i*2)) for i in range(400)])
    assert r['testable_sessions']==0 and r['records'][0]['longest_block']==1


@pytest.mark.parametrize('oos', [True,False])
def test_oos_and_current_runtime_gates_are_separate(oos):
    now=AT+timedelta(hours=7);s=EvidenceSnapshot(asset_id='US_RUSSELL_DOW_SPREAD',asof=now,knowledge_cutoff=now,
        evidence=[],events=[],coverage='COMPLETE',missing_sources=[])
    with patch('week04.overseas.readiness.require_qualification',side_effect=None if oos else ValueError('bad'),return_value=True):
        r=readiness(cfg(),{},now,snapshot=s,flat=True)
    assert r['components']['historical_execution_oos']==('PASS' if oos else 'NOT_QUALIFIED')
    assert r['components']['operating_entry_window']=='ENTRY_WINDOW_CLOSED' and not r['all_pass']


def test_missing_evidence_not_overridden_by_research_pass():
    with patch('week04.overseas.readiness.require_qualification',return_value=True):r=readiness(cfg(),{},AT,flat=True)
    assert r['components']['evidence']=='EVIDENCE_NOT_READY' and not r['all_pass']


def test_unprovided_quotes_are_unknown_not_pass():
    s=EvidenceSnapshot(asset_id='US_RUSSELL_DOW_SPREAD',asof=AT,knowledge_cutoff=AT,
        evidence=[],events=[],coverage='COMPLETE',missing_sources=[])
    with patch('week04.overseas.readiness.require_qualification',return_value=True):r=readiness(cfg(),{},AT,snapshot=s,flat=True)
    assert r['components']['quotes']=='QUOTES_NOT_VERIFIED' and not r['all_pass']


def test_model_override_uses_existing_key_without_changing_file(tmp_path):
    env=tmp_path/'local.env';original='ANTHROPIC_API_KEY=offline-placeholder\nANTHROPIC_MODEL=claude-sonnet-4-5\n'
    env.write_text(original)
    evidence=tmp_path/'evidence.json';s=EvidenceSnapshot(asset_id='US_RUSSELL_DOW_SPREAD',asof=AT,knowledge_cutoff=AT,
        evidence=[],events=[],coverage='COMPLETE',missing_sources=[]);evidence.write_text(s.model_dump_json())
    p=OverseasDecisionProvider(cfg(),evidence_path=evidence,audit_dir=tmp_path/'audit',env_file=env,model_override='claude-sonnet-5-5',clock=lambda:AT)
    try:
        assert 'claude-sonnet-5-5' in p.model_version and p.llm_calls==0
        assert p.transport.config['ANTHROPIC_MODEL']=='claude-sonnet-5-5'
        assert env.read_text()==original
    finally:p.close()
