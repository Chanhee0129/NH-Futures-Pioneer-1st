"""Commodity migration assertions; every broker response here is synthetic."""
from copy import deepcopy
from datetime import timedelta
import json
import pytest
import yaml
from week03.src.common import ROOT, load_config, stamp, iso, session_reason
from week03.src.instruments import trade_symbol, trade_spec, feed_symbols
from week03.src.synthetic import commodity_fixture
from week03.src.data.align import MarketStore
from week03.src.data.nh_master import parse_master
from week03.src.data.nh_stream import normalize_bars, verify_bar_clock
from week03.src.strategy.signals import decision
from week03.src.strategy.risk import stop_distance
from week03.src.research.backtest import run
from week03.src.execution.nh_demo import NHBrokerDemo
from week03.src.execution.demo_executor import DemoExecutor
from week03.src.execution.demo_roundtrip import confirmed_fill, position_snapshot
from week03.src.execution.b3_demo import B3DemoEngine
from week03.src.execution.ledger import ExecutionError
from week03.tests.test_b3_demo import B3FakeBroker, Clock
from week03.tests.test_shadow import calibration, BASE, body


class MCLMock(B3FakeBroker):
    """Fake accounting uses MCL tick .01 and multiplier 100. Never opens a socket."""
    symbol='MCLZ26'

    def __init__(self,clock):
        super().__init__(clock)
        self.price=80.05
        self.exit_price=80.17

    def positions(self):
        return [{**r,'occurs1_sym':self.symbol} for r in super().positions()]

    def order(self,side,cancel_id=None):
        before=self.realized
        result=super().order(side,cancel_id=cancel_id)
        self.realized=round(before+20*(self.realized-before),2) # MCL 100 vs legacy fixture multiplier 5
        for r in self.history+self.pending:
            r['occurs1_sym']=self.symbol
        return result


@pytest.fixture
def commodity_config():
    return load_config()


def ready_mcl(config):
    store=MarketStore(config)
    for e in commodity_fixture():
        store.ingest(e)
        if e['kind']=='bar' and e.get('symbol')=='MCL' and e['close']==80.04:
            return store,stamp(e['received_at'])
    raise AssertionError('missing synthetic MCL breakout')


def mcl_quote(clock,bid=80.04,ask=80.05):
    clock.sleep(1)
    return {'kind':'quote','symbol':'MCL','bid':bid,'ask':ask,'session_open':True,
        'data_kind':'SYNTHETIC','source':'commodity_test','id':'mcl-'+iso(clock()),
        'received_at':iso(clock()),'observed_at':iso(clock())}


def test_default_assignment_is_MCL_commodity_only(commodity_config):
    c=commodity_config
    assert trade_symbol(c)=='MCL' and feed_symbols(c)==['MCL']
    assert 'MES' not in c['instruments'] and 'MNQ' not in c['instruments']
    assert c['universe']['confirmation'] is None
    assert c['instruments']['MGC']['exchange']=='COMEX'
    assert c['instruments']['MCL']['exchange']=='NYMEX'


def test_contract_ticks_and_dollar_risk(commodity_config):
    s=trade_spec(commodity_config)
    assert s['tick']==.01 and s['multiplier']==100 and s['tick_value']==1
    assert stop_distance(.1,commodity_config)==(8,None)
    assert stop_distance(.4,commodity_config)==(20,None)
    assert stop_distance(.16,commodity_config)==(12,None)
    assert 20*s['tick_value']<=commodity_config['risk']['max_planned_loss_usd']


def test_range_filter_does_not_require_equity_or_gold_confirmation(commodity_config):
    store,at=ready_mcl(commodity_config)
    row=decision(store,at,'B3')
    assert row['valid'] and row['direction']==1
    assert row['signal_bar_tr_atr']<=2 and 'mnq_return_3m' not in row
    assert all(key[1] not in ('MES','MNQ','MGC') for key in store.latest)


def test_gold_direction_does_not_determine_oil_trade(commodity_config):
    store,at=ready_mcl(commodity_config)
    store.latest[('bar','MGC')]={'close':1}
    assert decision(store,at,'B3')['valid']


def test_large_signal_range_blocks_B3_but_not_B2(commodity_config):
    store,at=ready_mcl(commodity_config)
    store.latest[('bar','MCL')].update(high=80.3,low=79.8)
    assert decision(store,at,'B2')['valid']
    assert decision(store,at,'B3')['reason']=='signal_bar_range_expansion'


def test_default_fixture_contains_no_equity_prices():
    events=commodity_fixture()
    assert {e['symbol'] for e in events if 'symbol' in e}=={'MCL'}
    assert {e['data_kind'] for e in events}=={'SYNTHETIC'}
    for e in events:
        for key in ('bid','ask','open','high','low','close'):
            if key in e and e.get('symbol')=='MCL':
                assert e[key]/.01==pytest.approx(round(e[key]/.01))


def test_pnl_and_slippage_use_oil_contract_not_MES(commodity_config):
    _,brokers,_,_=run(commodity_fixture(),commodity_config,slippage=1,commission=2)
    for broker in brokers.values():
        assert broker.trades
        for t in broker.trades:
            assert t['symbol']=='MCL'
            assert t['gross_pnl']==pytest.approx((t['exit_price']-t['entry_price'])*t['side']*100)
            assert t['slippage_cost']==pytest.approx(2)
            assert t['net_pnl']==pytest.approx(t['gross_pnl']-4)


def test_equity_dataset_cannot_be_silently_replayed_as_oil(commodity_config,records):
    with pytest.raises(ValueError,match='dataset_instrument_mismatch'):
        run(records,commodity_config)


def test_mcl_fill_on_point_one_tick_is_accepted():
    at=stamp('2026-11-04T00:00:01Z')
    leg={'side':1,'submitted_at':iso(at-timedelta(seconds=1))}
    row={'occurs1_sym':'MCLZ26','occurs1_trd_tp':'1','occurs1_ord_qty':'1','occurs1_exec_qty':'1',
        'occurs1_ord_rem_qty':'0','occurs1_ord_no':'10','occurs1_ord_avg_pric':'0',
        'occurs1_exec_pric':'80.01','occurs1_exec_tm':'20261104090001'}
    assert confirmed_fill(row,leg,at,symbol='MCLZ26',tick=.01)['price']==80.01


def test_MES_position_is_not_owned_by_MCL_executor():
    row={'occurs1_sym':'MESZ26','occurs1_opint_qty':'1','occurs1_trd_tp':'1','occurs1_cls_psb_qty':'1'}
    with pytest.raises(ExecutionError,match='unrelated'):
        position_snapshot([row],symbol='MCLZ26')


def test_MCL_mock_full_entry_exit_pnl(commodity_config,tmp_path):
    store,at=ready_mcl(commodity_config)
    c=Clock();c.value=at;b=MCLMock(c)
    x=DemoExecutor(b,commodity_config,tmp_path/'run',clock=c)
    e=B3DemoEngine(x);e.store=store
    assert e.step()['valid'] and not b.sent
    e.step([mcl_quote(c)]);e.step([mcl_quote(c)])
    assert x.state['state']=='OPEN' and b.sent==[1]
    e.step([mcl_quote(c,80.18,80.19)]);e.step([mcl_quote(c,80.18,80.19)])
    assert b.sent==[1,-1] and x.state['safe_to_stop']
    assert x.state['trades'][0]['gross_pnl_usd']==pytest.approx(12)
    assert x.state['trades'][0]['net_pnl_usd']==pytest.approx(8)


def test_MCL_profile_cannot_resume_equity_state(commodity_config,tmp_path):
    c=Clock();b=MCLMock(c)
    x=DemoExecutor(b,commodity_config,tmp_path/'run',clock=c)
    x.state['symbol']='MESZ26';x.save()
    with pytest.raises(ExecutionError,match='instrument_mismatch'):
        DemoExecutor(b,commodity_config,tmp_path/'run',clock=c)


def fake_credentials(tmp_path):
    p=tmp_path/'creds.yaml';p.write_text('paper:\n  overseas:\n    app_key: fixture\n    app_secret: fixture\n')
    return p


def test_default_transport_sends_only_MCL_in_mock_wire(tmp_path):
    calls=[]
    def wire(path,payload,token):
        calls.append(payload)
        return 200,{'err_cd':'00000','ord_no':'10'}
    api=NHBrokerDemo(credentials_path=fake_credentials(tmp_path),wire=wire,enable_demo_orders=True)
    api._token='synthetic-token'
    api.order(1)
    assert len(calls)==1 and calls[0]['sym']=='MCLZ26' and calls[0]['ord_qty']=='1'


def test_real_wire_equity_orders_are_disabled_even_if_explicit(tmp_path):
    api=NHBrokerDemo(credentials_path=fake_credentials(tmp_path),enable_demo_orders=True,
        contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5})
    api._token='fixture'
    api._wire=lambda *a:pytest.fail('must not reach network')
    with pytest.raises(ExecutionError,match='legacy_index_orders_disabled'): api.order(1)


@pytest.mark.parametrize('symbol',['MGCZ26','MNQZ26','MCLX26','UNKNOWN'])
def test_wrong_or_nontrade_contract_cannot_enable_orders(tmp_path,symbol):
    with pytest.raises(ExecutionError,match='unsupported'):
        NHBrokerDemo(credentials_path=fake_credentials(tmp_path),contract={'nh_symbol':symbol,'tick':.01,'tick_value':1,'multiplier':100})


def test_old_equity_calibration_cannot_verify_oil():
    e=verify_bar_clock(calibration(),capture_sha256='synthetic',verified_at=BASE+timedelta(minutes=4))
    with pytest.raises(ExecutionError,match='wrong_instrument'):
        normalize_bars(body(BASE),'MCL',BASE+timedelta(minutes=5),e)


def test_failed_oil_clock_calibration_cannot_be_used():
    rows=[]
    for r in calibration():
        if r['symbol']=='MESZ26':
            row=deepcopy(r);row['symbol']='MCLZ26';rows.append(row)
    # Capture a complete minute behind the local clock: quality evidence must fail.
    for r in rows:
        r['received_at']=iso(stamp(r['received_at'])+timedelta(minutes=1))
    e=verify_bar_clock(rows,capture_sha256='synthetic',symbols={'MCL':'MCLZ26'},verified_at=BASE+timedelta(minutes=5))
    assert e['status']=='NOT_VERIFIED'
    with pytest.raises(ExecutionError,match='bar_clock_not_verified'):
        normalize_bars(body(BASE),'MCL',BASE+timedelta(minutes=6),e)


def test_commodity_has_daily_halt_but_no_inherited_equity_intraday_halt(commodity_config):
    assert session_reason('2026-11-03T21:20:00Z',commodity_config,event_required=False)=='outside_assignment_demo_hours'
    assert session_reason('2026-11-03T22:30:00Z',commodity_config,event_required=False)=='exchange_maintenance'


def test_old_roundtrip_cli_stops_before_connect(monkeypatch):
    from week03.src.main import main
    from week03.src.execution import demo_roundtrip
    monkeypatch.setattr(demo_roundtrip,'execute_roundtrip',lambda **kw:pytest.fail('must not invoke old execution'))
    assert main(['demo-roundtrip','--enable-demo-orders'])==2
