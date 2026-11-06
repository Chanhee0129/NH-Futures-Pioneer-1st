"""Safety entry gate regression. Only fake brokers and injected local failures."""
from copy import deepcopy
from datetime import timedelta
import io
import json
from pathlib import Path
from unittest.mock import Mock,patch
import pytest
from week03.test import test_single_run as support
from week03.scripts.validate_peco_gate import validate
from week03.scripts.audit_nh_readonly import ReadOnlyNH

run=support.run
BLOCK='POLITICAL_SOURCE_PRICE_FRESHNESS_UNVERIFIED'


@pytest.fixture
def rig():
    case=support.ExecutionTests();case.setUp()
    case.config['execution_gate_policy']='source_price_verified_v1'
    try: yield case
    finally: case.doCleanups()


@pytest.mark.parametrize('flag',[False,None,0,1,'true',{},[]])
@pytest.mark.parametrize('side',[-1,1])
def test_unverified_recent_probability_cannot_enter(rig,flag,side):
    s=run.PoliticalSignal(rig.config)
    s.observe(support.observation(.70,15))
    row=support.observation(.70+.03*side,20)
    row.update(source_price_freshness_verified=flag,metadata_updated_at=rig.clock.isoformat())
    s.observe(row);candidate=s.decision(rig.clock)
    assert candidate and candidate['side']==side  # Political signal itself is preserved.
    assert BLOCK in rig.executor.entry_blockers(rig.clock,s,rig.quote(100,100.02))
    assert not rig.executor.enter(candidate,s)
    assert not rig.client.mock_calls  # Gate before orderability/quote/auth path too.
    assert s.decision(rig.clock)['id']==candidate['id'] and rig.store.data['entries_by_day']=={}
    assert rig.journal.event.call_args.kwargs['blockers']==[BLOCK]


def test_legacy_state_and_candidate_fail_closed(rig):
    s=rig.ready_signal();s.state.pop('source_price_freshness_verified')
    s.state['candidate'].pop('source_price_freshness_verified')
    restored=run.PoliticalSignal(rig.config,json.loads(json.dumps(s.state)))
    assert not rig.executor.enter(restored.decision(rig.clock),restored)
    rig.client.send_order.assert_not_called()


def test_later_verified_observation_cannot_upgrade_unverified_candidate(rig):
    s=run.PoliticalSignal(rig.config);s.observe(support.observation(.70,10))
    row=support.observation(.73,15);row['source_price_freshness_verified']=False;s.observe(row)
    s.observe(support.observation(.74,20))
    assert s.state['source_price_freshness_verified'] is True
    assert run.political_entry_blockers(s)==[BLOCK]


def test_unverified_or_failed_latest_sample_revokes_entry_eligibility(rig):
    s=rig.ready_signal();row=support.observation(.74,21);row['source_price_freshness_verified']=False
    s.observe(row);assert run.political_entry_blockers(s)==[BLOCK]
    s.failure('timeout');assert s.state['source_price_freshness_verified'] is False


def test_explicit_limits_block_second_boundary_and_fifty_dollar_loss(rig):
    rig.config.update(max_entries=2,daily_loss_usd=50)
    s=rig.ready_signal();day=rig.clock.astimezone(run.KST).date().isoformat()
    assert rig.config['max_entries']==2 and rig.config['daily_loss_usd']==50
    rig.store.data['entries_by_day'][day]=2
    assert '일일 진입 한도' in rig.executor.entry_blockers(rig.clock,s,rig.quote(100,100.02))
    rig.store.data['entries_by_day'][day]=0
    rig.store.data['trades']=[{'completion':'CLOSED','entry_day':day,'fees_verified':True,'net_pnl_usd':-50}]
    assert '일일 손실 한도' in rig.executor.entry_blockers(rig.clock,s,rig.quote(100,100.02))


@pytest.mark.parametrize('reason',['stop','take','timeout','session'])
def test_freshness_gate_never_suppresses_existing_position_exit(rig,reason):
    rig.trade();s=rig.signal(.73);s.state['source_price_freshness_verified']=False
    rig.executor.exit=Mock();bid=99.80 if reason=='stop' else 100.20 if reason=='take' else 100.
    if reason=='timeout': rig.clock=support.AT+timedelta(minutes=60)
    rig.executor.manage(rig.clock,s,rig.quote(bid,bid+.02),stopping=reason=='session')
    rig.executor.exit.assert_called_once_with({'stop':'stop_loss','take':'take_profit','timeout':'maximum_holding','session':'session_end_or_stop'}[reason])


def test_exit_rejection_keeps_exposure_and_no_automatic_resend(rig):
    trade=rig.trade()
    rig.client.snapshot.return_value={'at':rig.clock.isoformat(),'orders':[support.order_row()], 'pending':[],
        'position':{'net':1,'gross':1,'closable':1},'deposit':trade['deposit_before']}
    rig.client.send_order.side_effect=run.BrokerRejected('fixture rejection')
    with patch('sys.stdout',new=io.StringIO()): rig.executor.exit('stop_loss')
    rig.executor.refresh();rig.executor.manage(rig.clock,rig.signal(.73));rig.executor.exit('retry')
    assert rig.store.data['active'] and rig.store.data['halt_reason']=='exit_failed_manual_action_required'
    rig.client.send_order.assert_called_once_with(-1)


def test_partial_or_fractional_fill_never_becomes_fully_filled(rig):
    pending=support.order_row();pending.update(occurs1_exec_qty='0',occurs1_ord_rem_qty='1',occurs1_ord_sts='4')
    assert run.parse_fill(pending,1,support.AT,rig.clock) is None
    fractional=deepcopy(pending);fractional['occurs1_exec_qty']='0.5'
    with pytest.raises(run.BrokerError,match='quantity'): run.parse_fill(fractional,1,support.AT,rig.clock)
    # One integer contract has no legitimate fractional fill; multi-contract handling is out of scope.


@pytest.mark.parametrize('side',[-1,1])
def test_collect_to_blocker_to_shadow_report_without_auth_or_orders(tmp_path,side):
    result=validate(tmp_path/'integration',side)
    assert result['orders']==result['fills']==result['nh_auth_calls']==0
    assert result['candidates']==result['execution_blockers']==result['llm_judgments']==1


def test_nh_audit_transport_cannot_submit_or_cancel():
    client=ReadOnlyNH('OFFLINE_KEY','OFFLINE_SECRET')
    for action in [lambda:client.send_order(1),lambda:client.send_order(-1,cancel_id='1'),lambda:client._call('order',{})]:
        with pytest.raises(RuntimeError,match='AUDIT_WRITE_FORBIDDEN'): action()


def test_llm_connection_refused_does_not_change_s1_entry_exit_or_recovery(tmp_path):
    # The worker calls the actual LocalClient with an unavailable transport.
    validate(tmp_path/'worker_offline')
    from week03.test.test_single_shadow import synthetic_roundtrip
    with patch('socket.create_connection',side_effect=AssertionError('no network')) as network:
        _,orders,state=synthetic_roundtrip(tmp_path/'fake_s1',unknown=True)
    assert len(orders)==2 and state['active'] is None and state['trades'][0]['completion']=='CLOSED'
    network.assert_not_called()


def test_official_order_and_reconciliation_fields_exist():
    path=Path(__file__).parents[1]/'results/peco_gate_20261103/nh_readonly/official_specs.json'
    docs={r['apiUrl']:r for r in json.loads(path.read_text(encoding='utf-8'))}
    expected={'order':{'qt_div_cd','sym','trd_div_cd','glb_ord_tp_cd','ord_qty','ord_pric','stop_pric','org_ord_no'},
              'order-history':{'occurs1_exec_qty','occurs1_ord_rem_qty','occurs1_exec_tm','occurs1_ord_rcv_tm','occurs1_exec_pric'},
              'open-interest':{'occurs1_opint_qty','occurs1_cls_psb_qty','occurs1_sym','occurs1_trd_tp'}}
    for name,fields in expected.items():
        row=docs['overseas/'+name];assert row['requestMethod']=='P'
        assert fields <= {f['parmKey'] for f in row['apiParameterDtoList'] if f['parmType']==('B' if name=='order' else 'Y')}
