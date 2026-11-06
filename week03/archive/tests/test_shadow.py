from copy import deepcopy
from datetime import timedelta
import pytest
from week03.src.common import stamp, iso, KST, digest
from week03.src.data.nh_stream import verify_bar_clock, normalize_bars, normalize_quote, NHReadFeed
from week03.src.research.shadow import B3ShadowEngine
from week03.src.execution.ledger import ExecutionError

BASE=stamp('2026-11-02T01:00:00Z')


def body(at,code='MESZ26'):
    latest=at.replace(second=0,microsecond=0)
    rows=[]
    for n in range(5):
        start=latest-timedelta(minutes=n)
        part=min(5,int((at-start).total_seconds()//10))
        local=start.astimezone(KST)
        rows.append({'occurs1_ref_dt':local.strftime('%Y%m%d'),'occurs1_exch_tm':local.strftime('%H%M%S'),
            'occurs1_open_pric':'5000','occurs1_high_pric':'5002','occurs1_low_pric':'4999',
            'occurs1_close_pric':str(5000+part*.25),'occurs1_cum_trd_qty':str(10+part)})
    return {'sym':'','exch_cd':'FCME','nrec':str(len(rows)),'Occurs1':rows}


def calibration():
    rows=[]
    for sec in range(5,196,10):
        at=BASE+timedelta(seconds=sec)
        for code in ('MESZ26','MNQZ26'):
            rows.append({'api':'chart-minute','symbol':code,'received_at':iso(at),'raw':body(at,code)})
    return rows


@pytest.fixture
def evidence():
    return verify_bar_clock(calibration(),capture_sha256='synthetic-test-only',verified_at=BASE+timedelta(minutes=4))


def test_bar_calibration_requires_mutation_rollovers_and_stability(evidence):
    assert evidence['status']=='OBSERVED_START_KST'
    assert evidence['instruments']['MES']['minute_transitions']==3
    assert len(evidence['instruments']['MES']['stabilized_after_close'])>=2


def test_moving_end_labels_cannot_pass_start_label_calibration():
    rows=calibration()
    for snapshot in rows:
        for row in snapshot['raw']['Occurs1']:
            t=stamp(snapshot['received_at']).astimezone(KST)
            # Force provider's latest candle one minute beyond the observed current minute.
            from week03.src.data.nh_stream import bar_start
            new=(bar_start(row)+timedelta(minutes=1)).astimezone(KST)
            row['occurs1_ref_dt']=new.strftime('%Y%m%d');row['occurs1_exch_tm']=new.strftime('%H%M%S')
    e=verify_bar_clock(rows,capture_sha256='synthetic',verified_at=BASE+timedelta(minutes=4))
    assert e['status']=='NOT_VERIFIED'


def test_closed_bar_revision_prevents_clock_verification():
    rows=calibration()
    rows[-1]['raw']['Occurs1'][2]['occurs1_close_pric']='5001.75'
    e=verify_bar_clock(rows,capture_sha256='synthetic',verified_at=BASE+timedelta(minutes=4))
    assert e['status']=='NOT_VERIFIED'


def test_clock_evidence_not_available_before_created(evidence):
    at=BASE+timedelta(minutes=3)
    with pytest.raises(ExecutionError,match='future_calibration'):
        normalize_bars(body(at),'MES',at,evidence)


def test_clock_evidence_hash_cannot_be_modified(evidence):
    evidence['status']='NOT_VERIFIED'
    with pytest.raises(ExecutionError,match='not_verified'):
        normalize_bars(body(BASE),'MES',BASE+timedelta(minutes=5),evidence)


def test_forming_bar_and_two_second_finalization_guard(evidence):
    at=BASE+timedelta(minutes=5,seconds=1)
    bars,excluded=normalize_bars(body(at),'MES',at,evidence)
    assert excluded==2
    assert all(stamp(b['end'])+timedelta(seconds=2)<=at for b in bars)
    assert all(b['received_at']==iso(at) for b in bars)
    assert all(b['symbol_identity_basis']=='single-symbol request' for b in bars)


def test_explicit_wrong_symbol_never_accepted(evidence):
    at=BASE+timedelta(minutes=5,seconds=10)
    b=body(at);b['sym']='MNQZ26'
    with pytest.raises(ExecutionError,match='symbol_mismatch'): normalize_bars(b,'MES',at,evidence)


def test_quote_requires_broker_session_evidence(config):
    at=BASE
    b={'sym':'MESZ26','biz_dt':'20261102','qt_rcv_tm':'100000','bid_pric_1':'5000','ask_pric_1':'5000.25'}
    assert normalize_quote(b,'MES',at,config)['session_open'] is False
    assert normalize_quote(b,'MES',at,config,broker_session_verified=True)['session_open'] is True
    b['biz_dt']='20261101'
    with pytest.raises(ExecutionError,match='business_date'):normalize_quote(b,'MES',at,config)


def test_shadow_cannot_receive_enabled_order_adapter(config,evidence):
    class Enabled:
        enabled=True
    with pytest.raises(ExecutionError,match='orders_disabled'): NHReadFeed(Enabled(),config,evidence)


def test_failed_frame_does_not_consume_completed_bars(config,evidence):
    class Broken:
        enabled=False
        last_received=BASE+timedelta(minutes=5,seconds=10)
        def read(self,name,request):
            if name=='bid-price': raise ExecutionError('outage')
            return body(self.last_received)
    feed=NHReadFeed(Broken(),config,evidence)
    with pytest.raises(ExecutionError,match='outage'):feed.sample()
    assert feed.seen_bars=={}


def test_b3_live_assessment_blocks_clob_error_no_baseline_fallback(config,ready):
    store,at=ready
    engine=B3ShadowEngine(config);engine.store=store
    r=engine.assess(at,account={'status':'VERIFIED'},probability_error='public_http_451:clob.polymarket.com/book')
    assert not r['valid'] and not r['broker_orders_allowed'] and r['strategy']=='B3'
    assert engine.paper.pending_signal is None
    assert any('451' in x for x in r['blocking_reasons'])


def test_no_breakout_is_not_described_as_mnq_disagreement(config,ready):
    store,at=ready
    store.latest[('bar','MES')]['close']=5000.5
    store.latest[('bar','MES')]['low']=5000
    engine=B3ShadowEngine(config);engine.store=store
    row=engine.assess(at,account={'status':'VERIFIED'})
    assert not row['mnq_direction_evaluated']
    assert 'no_breakout' in row['blocking_reasons']
    assert 'mnq_direction_mismatch' not in row['blocking_reasons']


def test_b3_local_execution_uses_next_quote_and_same_risk_rules(config,ready):
    store,at=ready
    engine=B3ShadowEngine(config);engine.store=store
    row=engine.assess(at,account={'status':'VERIFIED'})
    assert row['valid'] and not row['broker_orders_allowed']
    assert engine.paper.ledger.orders()==[]
    q=deepcopy(store.latest[('quote','MES')])
    q.update(id='next-quote-shadow',received_at=iso(stamp(at)+timedelta(seconds=1)),observed_at=iso(stamp(at)+timedelta(seconds=1)))
    engine.ingest([q])
    assert len(engine.paper.ledger.orders())==1
    assert engine.paper.ledger.position()==1
    assert engine.paper.ledger.orders()[0]['broker_id'].startswith('LOCAL-')
    engine.assess(q['received_at'],account={'status':'VERIFIED'})
    assert len(engine.paper.ledger.orders())==1


def test_account_loss_blocks_valid_b3(config,ready):
    store,at=ready;engine=B3ShadowEngine(config);engine.store=store
    row=engine.assess(at,account={'status':'VERIFIED','daily_pnl':-50})
    assert not row['valid'] and 'daily_loss_limit' in row['blocking_reasons']


def test_failed_account_sync_blocks_valid_b3(config,ready):
    store,at=ready;engine=B3ShadowEngine(config);engine.store=store
    row=engine.assess(at,account={'status':'BLOCKED'})
    assert not row['valid'] and 'emergency_stop' in row['blocking_reasons']


def test_shadow_rejects_synthetic_probability_mixed_with_real_data(config,records):
    engine=B3ShadowEngine(config)
    q=deepcopy(next(e for e in records if e['kind']=='quote'));q['data_kind']='REAL'
    p=next(e for e in records if e['kind']=='probability')
    with pytest.raises(ExecutionError,match='provenance'):engine.ingest([q,p])


def test_shadow_command_rejects_order_enable_flag(tmp_path):
    from week03.src.main import main
    assert main(['--enable-demo-orders','shadow-validate','--semantics','missing.json','--output',str(tmp_path/'out')])==2
