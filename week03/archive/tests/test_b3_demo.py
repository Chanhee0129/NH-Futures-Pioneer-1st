"""No network/credentials. B3 decisions run through the same production executor."""
from copy import deepcopy
from datetime import timedelta
import json
import pytest
from week03.src.common import stamp, iso, KST
from week03.src.execution.nh_demo import NHBrokerDemo, SYMBOL, UnknownOrder, Rejected
from week03.src.execution.ledger import ExecutionError
from week03.src.execution.demo_executor import DemoExecutor
from week03.src.execution.b3_demo import B3DemoEngine
from week03.src.execution.b3_runner import freeze_reason
from week03.tests.test_nh_demo import FakeBroker, Clock


class B3FakeBroker(FakeBroker):
    def __init__(self, clock):
        super().__init__(clock)
        self.price = 5003.25
        self.exit_price = 5007.0
        self.realized = 0
        self.fees = 0
        self.reject_exit = False
        self.unfilled = False
        self.cancel_confirmed = True
        self.entry_side = 0
        self.entry_price = 0
        self.read_delay = 0

    def read(self, name, body):
        self.clock.sleep(self.read_delay)
        if name == 'deposit':
            return {'cur_cd':'USD','fee':str(self.fees),'etc_fee':'0','cls_pl_amt':str(self.realized),
                    'dps_aset_amt':str(100000+self.realized-self.fees)}
        if name == 'orderable-quantity':
            return {'cur_cd':'USD','new_buy_ord_psb_qty':'10','new_sel_ord_psb_qty':'10'}
        return super().read(name, body)

    def order(self, side, cancel_id=None):
        if cancel_id:
            self.sent.append(('cancel', cancel_id))
            if self.cancel_confirmed:
                self.pending=[]
                self.history[-1].update(occurs1_cxl_qty='1',occurs1_ord_rem_qty='0')
            return '9000'
        self.sent.append(side)
        if self.send_without_effect:
            raise UnknownOrder('response_lost_without_proven_history')
        if self.net and self.reject_exit:
            raise Rejected('synthetic_exit_rejected')
        price = self.exit_price if self.net else self.price
        old = self.net
        oid = str(1000+len(self.sent))
        raw = self.clock().astimezone(KST).strftime('%Y%m%d%H%M%S')
        row = {'occurs1_ord_no':oid,'occurs1_sym':SYMBOL,'occurs1_trd_tp':'1' if side==1 else '2',
            'occurs1_ord_qty':'1','occurs1_exec_qty':'0' if self.unfilled else '1',
            'occurs1_ord_rem_qty':'1' if self.unfilled else '0','occurs1_cxl_qty':'0',
            'occurs1_ord_avg_pric':'0','occurs1_exec_pric':'0' if self.bad_fill_price else str(price),
            'occurs1_exec_tm':raw,'occurs1_ord_rcv_tm':raw,'occurs1_med_div':'R','occurs1_ord_sts':'6'}
        self.history.append(row)
        if self.unfilled:
            self.pending.append(deepcopy(row))
        else:
            self.net+=side
            self.fees+=2
            if old:
                self.realized+=(price-self.entry_price)*5*self.entry_side
            else:
                self.entry_side,self.entry_price=side,price
        if self.crash_after_side==side:
            raise KeyboardInterrupt()
        if self.fail_after_side==side:
            raise UnknownOrder('response_lost_after_fill')
        return oid


def setup_engine(config, ready, tmp_path):
    store, at = ready
    clock=Clock(); clock.value=stamp(at)
    broker=B3FakeBroker(clock)
    executor=DemoExecutor(broker,config,tmp_path/'run',clock=clock)
    engine=B3DemoEngine(executor); engine.store=deepcopy(store)
    return engine,executor,broker,clock


def quote(clock, bid=5003, ask=5003.25, *, seconds=1, kind='SYNTHETIC'):
    clock.sleep(seconds)
    return {'kind':'quote','symbol':'MES','bid':bid,'ask':ask,'session_open':True,
        'id':'q-'+iso(clock()),'observed_at':iso(clock()),'received_at':iso(clock()),'data_kind':kind}


def open_trade(engine, executor, broker, clock):
    row=engine.step()
    assert row['valid'] and broker.sent==[]
    engine.step([quote(clock)])
    assert broker.sent==[1]
    engine.step([quote(clock)])
    assert executor.state['state']=='OPEN'


def test_b3_to_ack_fill_takeprofit_and_verified_flat(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    open_trade(e,x,b,c)
    e.step([quote(c,5007,5007.25)])
    assert b.sent==[1,-1] and x.state['state']=='EXIT_PENDING'
    assert not x.state['safe_to_stop']
    e.step([quote(c,5007,5007.25)])
    assert x.state['safe_to_stop'] and b.net==0
    assert x.state['trades'][0]['exit_reason']=='take_profit'
    assert x.state['trades'][0]['net_pnl_usd']==14.75
    for leg in x.state['trades'][0]['legs'].values():
        assert leg['data_kind']=='SYNTHETIC'
        assert leg['fill']['source']=='MOCK_OVERSEAS_ORDER_HISTORY'
        assert leg['fill']['execution_mode']=='MOCK_BROKER_INTEGRATION'


def test_short_b3_direction_comes_from_price_not_probability(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    mes=e.store.latest[('bar','MES')]
    mes.update(close=4997,low=4996.5,high=4997.5,open=4997)
    e.store.latest[('quote','MES')].update(bid=4997,ask=4997.25)
    e.store.latest[('quote','MNQ')].update(bid=19980,ask=19980.25)
    e.store.latest[('bar','MNQ')].update(close=19980,low=19979.5,high=19980.5,open=19980)
    b.price=4997; b.exit_price=4993
    assert e.step()['direction']==-1
    e.step([quote(c,4997,4997.25)])
    e.step([quote(c,4997,4997.25)])
    e.step([quote(c,4992.75,4993)])
    e.step([quote(c,4992.75,4993)])
    assert b.sent==[-1,1] and x.state['safe_to_stop']


def test_breakout_close_is_never_assumed_filled(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    e.step(); e.step()
    assert b.sent==[] and e.candidate


@pytest.mark.parametrize('reason',['public_http_451:clob.polymarket.com/book','stale_probability','market_identity_changed'])
def test_probability_failure_never_falls_back(config,ready,tmp_path,reason):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    row=e.step(probability_error=reason)
    assert not row['valid'] and not b.sent and not e.candidate


def test_snapshot_delay_revalidates_signal_before_send(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    e.step()
    b.read_delay=6
    row=e.step([quote(c)])
    assert not b.sent and not row['valid']


def test_orderable_query_delay_blocks_at_final_send_boundary(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    e.step()
    original=b.read
    def delayed(name, body):
        if name=='orderable-quantity': c.sleep(6)
        return original(name,body)
    b.read=delayed
    row=e.step([quote(c)])
    assert row['candidate_action']=='BLOCKED_BEFORE_SEND'
    assert not b.sent and x.state['active'] is None


def test_duplicate_signal_and_same_bar_cannot_reenter(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    open_trade(e,x,b,c)
    e.stop(); e.step()
    e.stopping=False
    e.step([quote(c)])
    assert len(b.sent)==2 and e.candidate is None


def test_unknown_ack_recovers_unique_history_without_resend(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    b.fail_after_side=1
    open_trade(e,x,b,c)
    assert len(b.sent)==1 and x.state['active']['legs']['entry']['fill']
    e.stop(); e.step()
    assert b.net==0 and len(b.sent)==2


def test_unknown_send_without_history_stays_unsafe_and_never_retries(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    b.send_without_effect=True
    e.step(); e.step([quote(c)])
    for _ in range(3): e.step([quote(c,seconds=6)])
    assert len(b.sent)==1 and not x.state['safe_to_stop']
    assert x.state['state']=='ENTRY_PENDING'


def test_restart_with_fill_recovers_and_closes_without_new_entry(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    b.crash_after_side=1
    e.step()
    with pytest.raises(KeyboardInterrupt): e.step([quote(c)])
    b.crash_after_side=None
    restored=DemoExecutor(b,config,tmp_path/'run',clock=c)
    restarted=B3DemoEngine(restored)
    restarted.stop(); restarted.step()
    assert b.sent==[1,-1] and restored.state['safe_to_stop']


def test_query_failure_blocks_entries_then_recovers_existing_position(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    open_trade(e,x,b,c)
    b.read_failures=1
    e.step([quote(c)])
    assert not x.state['safe_to_stop'] and len(b.sent)==1
    e.stop(); e.step()
    assert x.state['safe_to_stop'] and b.net==0


def test_exit_failure_does_not_mark_safe_or_resubmit(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    open_trade(e,x,b,c); b.reject_exit=True
    e.stop(); e.step(); e.step()
    assert b.sent==[1,-1] and b.net==1 and not x.state['safe_to_stop']
    assert x.state['state']=='EXIT_PENDING'


def test_daily_loss_blocks_entry(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    b.realized=-50
    assert 'daily_loss_limit' in e.step()['blocking_reasons']
    assert not b.sent


def test_daily_entry_limit_persists_across_restart(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    x.state['entries_by_day'][x.day()]=2; x.save()
    restored=DemoExecutor(b,config,tmp_path/'run',clock=c)
    e.executor=restored
    assert 'daily_entry_limit' in e.step()['blocking_reasons']


def test_stop_gap_uses_actual_broker_fill_not_stop_price(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    open_trade(e,x,b,c); b.exit_price=4995
    e.step([quote(c,4995,4995.25)]); e.step([quote(c,4995,4995.25)])
    trade=x.state['trades'][0]
    assert trade['exit_reason']=='stop_loss' and trade['gross_pnl_usd']==-41.25


def test_time_exit_is_independent_of_valid_new_signal(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    open_trade(e,x,b,c)
    c.sleep(600)
    e.step([quote(c)]); e.step([quote(c)])
    assert x.state['safe_to_stop'] and x.state['trades'][0]['exit_reason']=='holding_timeout'


def test_data_outage_causes_risk_exit_before_signal(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    open_trade(e,x,b,c)
    e.step(probability_error='public_http_451'); e.step()
    assert x.state['safe_to_stop'] and x.state['trades'][0]['exit_reason']=='data_outage'


@pytest.mark.parametrize('confirmed',[True,False])
def test_unfilled_entry_cancel_ack_requires_actual_cancel_confirmation(config,ready,tmp_path,confirmed):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    b.unfilled=True; b.cancel_confirmed=confirmed
    e.step(); e.step([quote(c)])
    e.stop(); e.step()
    assert x.state['safe_to_stop'] is confirmed
    assert len(b.sent)==2


def test_zero_fill_price_still_reduces_verified_position(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    b.bad_fill_price=True
    e.step(); e.step([quote(c)]); e.step([quote(c)]); e.step([quote(c)])
    assert b.net==0 and x.state['safe_to_stop']
    assert x.state['trades'][0]['gross_pnl_usd'] is None


def test_unowned_position_never_liquidated(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path); b.net=1
    row=e.step(); e.stop()
    assert not row['valid'] and not b.sent and not x.state['safe_to_stop']


def test_more_than_one_contract_is_blocked(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path); b.net=2
    assert not e.step()['valid'] and not b.sent


def test_synthetic_events_rejected_by_actual_nh_transport(config,ready,tmp_path):
    path=tmp_path/'creds.yaml'; path.write_text('paper:\n  overseas:\n    app_key: fake\n    app_secret: fake\n')
    api=NHBrokerDemo(contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5},credentials_path=path,enable_demo_orders=True,wire=lambda *a:pytest.fail('network must not be called'))
    x=DemoExecutor(api,config,tmp_path/'run')
    e=B3DemoEngine(x)
    with pytest.raises(ExecutionError,match='provenance'): e.step([ready[0].latest[('quote','MES')]])


def test_future_observation_cannot_trigger_order(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    q=quote(c); c.sleep(-5)
    with pytest.raises(ExecutionError,match='future'): e.step([q])
    assert not b.sent


def test_freeze_requires_locked_actual_market(config):
    assert freeze_reason(config,None)=='real_market_not_frozen'


def test_read_port_has_no_order_method_and_cannot_read_order(tmp_path):
    path=tmp_path/'creds.yaml'; path.write_text('paper:\n  overseas:\n    app_key: fake\n    app_secret: fake\n')
    api=NHBrokerDemo(contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5},credentials_path=path,enable_demo_orders=True)
    assert not hasattr(api.reader(),'order') and not api.reader().enabled
    with pytest.raises(ExecutionError,match='read_endpoint'): api.reader().read('order',{})


def test_ambiguous_unknown_order_is_never_adopted(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    b.fail_after_side=1
    e.step(); e.step([quote(c)])
    second=deepcopy(b.history[-1]); second['occurs1_ord_no']='9999'; b.history.append(second)
    e.stop()
    assert not x.state['safe_to_stop'] and b.sent==[1]
    assert 'ambiguous' in x.state['query_error']


def test_exit_response_loss_recovers_fill_without_second_exit(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    open_trade(e,x,b,c); b.fail_after_side=-1
    e.stop(); e.step()
    assert b.sent==[1,-1] and x.state['safe_to_stop']


def test_duplicate_fill_snapshots_do_not_double_count_pnl(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    open_trade(e,x,b,c); e.stop()
    for _ in range(4): e.step()
    assert len(x.state['trades'])==1 and b.sent==[1,-1]


def test_changed_config_blocks_entries_but_allows_existing_risk_exit(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    open_trade(e,x,b,c)
    changed=deepcopy(config); changed['research']['shock_threshold']=.04
    restored=DemoExecutor(b,changed,tmp_path/'run',clock=c)
    restarted=B3DemoEngine(restored); restarted.stop(); restarted.step()
    assert restored.config_changed and b.net==0 and b.sent==[1,-1]


def test_wrong_account_cannot_resume(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    b.identity='different-demo-account'
    with pytest.raises(ExecutionError,match='account_mismatch'):
        DemoExecutor(b,config,tmp_path/'run',clock=c)


def test_outside_event_window_blocks_with_complete_data(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    e.config['event']['start']='2026-11-04T10:00:00+09:00'
    assert not e.step()['valid'] and not b.sent


def test_durable_intent_exists_before_order_transport(config,ready,tmp_path):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    original=b.order
    def inspect(side,**kwargs):
        persisted=json.loads(x.state_file.read_text(encoding='utf-8'))
        assert persisted['state']=='ENTRY_PENDING'
        assert persisted['active']['legs']['entry']['status']=='INTENT'
        return original(side,**kwargs)
    b.order=inspect
    e.step(); e.step([quote(c)])
    assert b.sent==[1]


@pytest.mark.parametrize('value',['0.5','2'])
def test_fractional_or_multi_unit_fill_cannot_be_treated_as_mes_one(config,ready,tmp_path,value):
    e,x,b,c=setup_engine(config,ready,tmp_path)
    e.step(); e.step([quote(c)])
    b.history[-1]['occurs1_exec_qty']=value
    e.step()
    assert not x.state['safe_to_stop'] and b.sent==[1]


def test_runner_refuses_missing_explicit_flag_without_connecting(config,tmp_path,monkeypatch):
    from week03.src.execution import b3_runner
    monkeypatch.setattr(b3_runner,'NHBrokerDemo',lambda **kw:pytest.fail('must not connect'))
    with pytest.raises(ExecutionError,match='explicit_demo'):
        b3_runner.run(config,{},tmp_path/'out')
