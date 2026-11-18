"""Synthetic scenarios; no test contacts NH or a model service."""
from dataclasses import replace
from datetime import timedelta
import hashlib
import json
from pathlib import Path
from unittest.mock import Mock
import pytest
from week05.tests.fixtures import T,NOW,I,bars,candidate,edge,quote,Provider
from week05.models import Quote, KST
from week05.execution.engine import TradingEngine
from week05.execution.journal import Journal
from week05.backtest.costs import Costs
from week05.features import reaction
from week05.live_cpi.sources import *
from week05.live_cpi.decision import FakeBroker, CompletedDecision, validate_analysis, LiveModel
from week05.live_cpi.market import TickBook, ReadOnlyMarket, source_time
from week05.live_cpi.run import ReleaseDetector, packet_for, make_event

BULLETIN='https://www.ons.gov.uk/economy/inflationandpriceindices/bulletins/consumerpriceinflation/october2026'


def page(actual=3.9,core=2.9):
    return f'''<h1>Consumer price inflation, UK: October 2026</h1><p>Release date: 18 November 2026</p>
    <p>The Consumer Prices Index (CPI) rose by {actual}% in the 12 months to October 2026.</p>
    <p>Core CPI (excluding energy, food, alcohol and tobacco) rose by {core}% in the 12 months to October 2026.</p>'''


def snap(tmp_path):
    return seal_snapshot(tmp_path/'consensus_snapshot.json',
        [{'received_at':(T-timedelta(hours=2)).isoformat(),'http_status':200,'sha256':'fixture'}],
        {'headline':3.7,'core':2.8,'previous':3.5,'core_previous':2.8},T-timedelta(hours=1))


def actual(value=3.9,core=2.9):
    result=parse_actual(page(value,core),T+timedelta(seconds=5),BULLETIN)
    return {**result,'surprise_pp':round(value-3.7,10),'core_surprise_pp':round(core-2.8,10),'sha256':'fixture'}


def result(packet,action='WAIT',clock=NOW):
    value={'action':action,'strategy_type':'continuation' if action in ('LONG','SHORT') else 'none',
        'confidence':.6,'reason_code':'CONTINUATION_CONFIRMED' if action in ('LONG','SHORT') else 'INSUFFICIENT_EDGE',
        'economic_channel':'POLICY_REPRICING','counterevidence':['NO_VALIDATED_OOS_EDGE'],'evidence_refs':['market']}
    return {'status':'VALID','analysis':validate_analysis(value,packet),'call_id':action+'-'+clock.isoformat(),
            'received_at':clock.isoformat(),'input_sha256':hashlib.sha256(canonical(packet)).hexdigest()}


@pytest.mark.parametrize('value,core,expected',[(3.9,2.9,.2),(3.5,2.7,-.2),(3.7,2.8,0.)])
def test_high_low_inline_cpi_enters_same_fake_pipeline(tmp_path,value,core,expected):
    snapshot=snap(tmp_path);a=actual(value,core);assert a['surprise_pp']==expected
    clock=[NOW];broker=FakeBroker(tmp_path/'fake.json',lambda:clock[0]);broker.synthetic=True
    journal=Journal(tmp_path/'engine.sqlite');engine=TradingEngine(broker,journal,I,Costs(.5,1,0),mode='LLM_DECISION')
    try:
        engine.reconcile(NOW);book=TickBook(tmp_path)
        fixture_bars=[replace(b,**{k:1.3+2*(getattr(b,k)-1.3) for k in ('open','high','low','close')}) if b.start<T else b for b in bars()]
        book.bars={(b.symbol,b.start):b for b in fixture_bars if b.available_at<=NOW}
        book.quotes[I.symbol]=quote();broker.quote=quote()
        p,choices,event=packet_for(snapshot,a,book,engine.state,NOW)
        assert choices and p['event']['actual']==value
        engine.llm=CompletedDecision(result(p,'LONG'),lambda:clock[0])
        assert engine.on_decision(event,choices,quote(),edge(choices[0]),NOW,p)=='ORDER_ACKNOWLEDGED_NOT_FILLED'
        assert broker.data['position']==0
        clock[0]+=timedelta(seconds=1);broker.quote=quote(clock[0])
        assert engine.poll(clock[0])=='ORDER_TERMINAL_RECONCILED';assert engine.state['position']==1
        assert engine.exit(broker.quote,clock[0],'fixture-exit','TEST_EXIT')=='ORDER_ACKNOWLEDGED_NOT_FILLED'
        clock[0]+=timedelta(seconds=1);broker.quote=quote(clock[0]);engine.poll(clock[0])
        assert engine.state['position']==0 and len(broker.data['orders'])==2
    finally:journal.close()


def test_pre_release_actual_contamination():
    with pytest.raises(ValueError,match='PRE_RELEASE'):parse_actual(page(),T-timedelta(seconds=1),BULLETIN)


def test_immutable_consensus_and_tamper_detection(tmp_path):
    snap(tmp_path)
    with pytest.raises(FileExistsError):snap(tmp_path)
    p=tmp_path/'consensus_snapshot.json';p.write_text(p.read_text().replace('3.7','3.6'))
    with pytest.raises(ValueError,match='TAMPERED'):load_snapshot(p)


def test_late_consensus_lock_and_conflict(tmp_path):
    for stamp,values in [(T,{'headline':3.7,'core':2.8,'previous':3.5,'core_previous':2.8}),
                         (T-timedelta(seconds=1),{'headline':3.6})]:
        with pytest.raises(ValueError):seal_snapshot(tmp_path/'s.json',[],values,stamp)


def test_consensus_vs_teforecast():
    html='<table><th>Consensus</th><th>TEForecast</th><tr>'+''.join('<td>'+x+'</td>' for x in ['2026-11-18','07:00 AM','','Oct','','3.5%','3.7%','3.6%'])+'</tr></table>'
    assert te_consensus(html)['headline']==3.7
    assert te_consensus(html)['te_forecast_NOT_consensus']==3.6
    with pytest.raises(ValueError):te_consensus(html.replace('<td></td><td>3.5%','<td>3.9%</td><td>3.5%'))


def test_ons_delay_keeps_actual_null_and_does_not_raise(tmp_path,monkeypatch):
    detector=ReleaseDetector(tmp_path,snap(tmp_path))
    monkeypatch.setattr('week05.live_cpi.run.fetch',Mock(side_effect=TimeoutError))
    detector.poll();assert detector.actual is None and detector.status=='ONS_UNAVAILABLE_ACTUAL_NULL'
    assert 'ONS_POLL_FAILED' in (tmp_path/'event_capture.jsonl').read_text()


@pytest.mark.parametrize('replacement',['CPIH','CPI monthly','Core Consumer Prices Index'])
def test_metric_confusion_rejected(replacement):
    with pytest.raises(ValueError):parse_actual(page().replace('Consumer Prices Index (CPI)',replacement),T+timedelta(seconds=1),BULLETIN)


def test_wrong_reference_and_unofficial_source():
    with pytest.raises(ValueError):parse_actual(page().replace('October 2026','September 2026'),NOW,BULLETIN)
    with pytest.raises(ValueError):parse_actual(page(),NOW,'https://example.com/bulletins/consumerpriceinflation/october2026')


def test_ons_actual_core_wording_matches_dated_official_template():
    html=page().replace('(excluding energy, food, alcohol and tobacco)','(CPI excluding energy, food, alcohol, and tobacco)')
    assert parse_actual(html,NOW,BULLETIN)['core_actual']==2.9


def test_missing_minute_prevents_signal(tmp_path):
    snapshot=snap(tmp_path);e=make_event(snapshot,actual())
    with pytest.raises(ValueError,match='MISSING_BARS'):reaction(bars()[1:],e,I.symbol,NOW)


def test_llm_failure_wait_without_quant_fallback(tmp_path):
    j=Journal(tmp_path/'engine.sqlite');b=FakeBroker(tmp_path/'broker.json',lambda:NOW);b.quote=quote()
    e=TradingEngine(b,j,I,Costs(.5,1,0),mode='LLM_DECISION');e.reconcile(NOW)
    p,_,event=packet_for(snap(tmp_path),actual(),None,e.state,NOW)
    e.llm=CompletedDecision({'status':'LLM_FAILED_NO_ENTRY'},lambda:NOW)
    try:
        assert e.on_decision(event,[candidate()],quote(),edge(),NOW,p)=='LLM_FAILED_NO_ENTRY'
        assert not b.data['orders']
    finally:j.close()


def test_model_wait_vetoes_quant_and_zero_position_exit(tmp_path):
    j=Journal(tmp_path/'engine.sqlite');b=FakeBroker(tmp_path/'broker.json',lambda:NOW);b.quote=quote()
    e=TradingEngine(b,j,I,Costs(.5,1,0),mode='LLM_DECISION');e.reconcile(NOW)
    p,_,event=packet_for(snap(tmp_path),actual(),None,e.state,NOW)
    e.llm=CompletedDecision(result(p),lambda:NOW)
    try:
        assert e.on_decision(event,[candidate()],quote(),edge(),NOW,p)=='NO_TRADE'
        assert e.exit(quote(),NOW,'zero','TEST')=='NO_POSITION_TO_EXIT'
        assert not b.data['orders']
    finally:j.close()


def test_unknown_evidence_and_model_packet_tampering(tmp_path):
    p,_,_=packet_for(snap(tmp_path),None,None,{'position':0,'pending':None,'day_pnl':0,'entries_today':0},NOW)
    r=result(p);r['analysis']['evidence_refs']=['invented-news']
    with pytest.raises(ValueError):validate_analysis(r['analysis'],p)
    r=result(p);p['event']['actual']=99
    assert CompletedDecision(r,lambda:NOW).decide(p)[1]=='MODEL_PACKET_MISMATCH'


def test_fake_duplicate_restart_and_next_quote_fill(tmp_path):
    stamp=[NOW];b=FakeBroker(tmp_path/'b.json',lambda:stamp[0]);b.quote=quote()
    b.submit(I.symbol,'LONG',1,1.3042,'same');assert b.order('same')['filled']==0
    with pytest.raises(ValueError):b.submit(I.symbol,'LONG',1,1.3042,'same')
    restored=FakeBroker(tmp_path/'b.json',lambda:stamp[0]);stamp[0]+=timedelta(seconds=1);restored.quote=quote(stamp[0])
    assert restored.order('same')['filled']==1 and restored.snapshot(I.symbol)['position']==1


def test_read_only_transport_has_no_order_endpoint(tmp_path):
    market=ReadOnlyMarket(tmp_path)
    market.client=Mock()
    with pytest.raises(ValueError):market.query('new-order',{})
    market.client.call.assert_not_called()
    assert not hasattr(FakeBroker(tmp_path/'b.json'),'client')


def tick(stamp,cumulative=1,price='1.3'):
    return {'header':{'action_code':'FA'},'body':{'sym':I.symbol,'ko_exec_tm':stamp.astimezone(KST).strftime('%H%M%S'),
        'ko_trd_dt':stamp.astimezone(KST).strftime('%Y%m%d'),'last_pric':price,'exec_qty':'1','cum_trd_qty':str(cumulative)}}


def test_ticks_complete_missing_and_restart(tmp_path):
    b=TickBook(tmp_path);b.connection(True,T-timedelta(minutes=2))
    b.ingest(tick(T-timedelta(minutes=1),1),T-timedelta(minutes=1))
    b.ingest(tick(T,2),T);b.ingest(tick(T+timedelta(seconds=20),3,'1.3001'),T+timedelta(seconds=20))
    b.close_minutes(T+timedelta(minutes=1,seconds=3));assert len(b.bars)==1
    restored=TickBook(tmp_path);assert len(restored.bars)==1 and not restored.quotes
    assert restored.minute_status(I.symbol,T+timedelta(minutes=1))=='COLLECTION_GAP'


def test_stream_disconnect_never_fabricates_bar(tmp_path):
    b=TickBook(tmp_path);b.connection(True,T-timedelta(minutes=2));b.ingest(tick(T),T)
    b.connection(False,T+timedelta(seconds=10));b.close_minutes(T+timedelta(minutes=2))
    assert not b.bars and not b.quotes


def test_volume_gap_duplicate_and_late_tick(tmp_path):
    b=TickBook(tmp_path);b.connection(True,T-timedelta(minutes=2))
    b.ingest(tick(T-timedelta(minutes=1),1),T-timedelta(minutes=1))
    b.ingest(tick(T,2),T);b.ingest(tick(T,2),T)
    b.ingest(tick(T+timedelta(seconds=2),5),T+timedelta(seconds=2))
    b.close_minutes(T+timedelta(minutes=1,seconds=3))
    assert not b.bars and b.counts['duplicates']==1 and b.counts['volume_or_late_gap']==1


def test_timezone_and_zero_price(tmp_path):
    b=TickBook(tmp_path);b.connection(True,T);b.ingest(tick(T,1,'0'),T)
    assert b.counts['invalid_messages']==1 and not b.bars
    assert source_time(tick(T)['body'],T)[0]==T


def test_model_long_still_blocked_by_spread_and_no_edge(tmp_path):
    from week05.risk import check_entry
    state={'position':0,'pending':None,'blocked':False,'reconciled':True,'ownership_ok':True,'day_pnl':0,'unrealized':0,'entries_today':0}
    e=make_event(snap(tmp_path),actual())
    q=replace(quote(),ask=quote().bid+.001)
    assert check_entry(candidate(),e,I,q,state,edge(),2,NOW)=='WIDE_SPREAD'
    assert check_entry(candidate(),e,I,quote(),state,None,2,NOW)=='UNVERIFIED_OR_INSUFFICIENT_EDGE'


def test_model_opposite_direction_is_blocked_not_replaced(tmp_path):
    j=Journal(tmp_path/'j.sqlite');b=FakeBroker(tmp_path/'b.json',lambda:NOW);b.quote=quote()
    e=TradingEngine(b,j,I,Costs(.5,1,0),mode='LLM_DECISION');e.reconcile(NOW)
    p,_,event=packet_for(snap(tmp_path),actual(),None,e.state,NOW);p['allowed_reasons'].append('CONTINUATION_CONFIRMED')
    e.llm=CompletedDecision(result(p,'SHORT'),lambda:NOW)
    try:
        assert e.on_decision(event,[candidate()],quote(),edge(),NOW,p)=='MODEL_DIRECTION_POLICY_BLOCKED'
        assert not b.data['orders']
    finally:j.close()


def test_actual_capture_first_value_survives_revision(tmp_path,monkeypatch):
    detector=ReleaseDetector(tmp_path,snap(tmp_path));stamp=T+timedelta(seconds=4)
    meta={'received_at':stamp.isoformat(),'http_status':200,'sha256':'first'}
    release=f'<a href="{BULLETIN}">Statistical bulletin</a>'
    monkeypatch.setattr('week05.live_cpi.run.now',lambda:stamp)
    mock=Mock(side_effect=[(release,meta),(page(),meta),(release,meta),(page(4.0),{**meta,'sha256':'changed'})])
    monkeypatch.setattr('week05.live_cpi.run.fetch',mock)
    detector.poll();assert detector.actual['actual']==3.9 and detector.actual['surprise_pp']==.2
    detector.poll();assert detector.actual['actual']==3.9 and detector.status.startswith('REVISION_DETECTED')
    restored=ReleaseDetector(tmp_path,load_snapshot(tmp_path/'consensus_snapshot.json'))
    assert restored.actual['actual']==3.9 and restored.revision_blocked


def test_quote_reactions_are_not_synthetic_bars(tmp_path):
    from week05.live_cpi.operations import PriceObservations
    p=PriceObservations(tmp_path);b=TickBook(tmp_path);b.quotes[I.symbol]=quote(T-timedelta(seconds=1))
    p.update(b,T-timedelta(seconds=1));b.quotes[I.symbol]=quote(T)
    state=p.update(b,T);assert state['horizons']['0'][I.symbol]['log_mid_return']==0
    assert not b.bars
    b.quotes[I.symbol]=quote(T+timedelta(minutes=3,seconds=10))
    state=p.update(b,T+timedelta(minutes=3,seconds=10))
    assert state['horizons']['3'][I.symbol]['log_mid_return'] is None


def test_frozen_source_hash_changes_block_startup(tmp_path,monkeypatch):
    from week05.live_cpi.operations import verify_build
    (tmp_path/'results').mkdir();write_json(tmp_path/'results'/'release_build.json',{'files':{'one.py':'abc'}})
    monkeypatch.setattr('week05.live_cpi.operations.build_hashes',lambda root:{'one.py':'changed'})
    with pytest.raises(ValueError,match='RELEASE_BUILD_CHANGED'):verify_build(tmp_path)


def test_rest_recovery_does_not_impute_and_conflicts_survive_restart(tmp_path):
    b=TickBook(tmp_path);bar=replace(bars()[30],symbol='6BZ26',synthetic=False,source='NH_LIVE_REST')
    b.invalidate((bar.symbol,bar.start));b.accept_rest([bar]);assert (bar.symbol,bar.start) in b.bars
    b.accept_rest([bar]);assert len((tmp_path/'runtime'/'rest_completed_bars.jsonl').read_text().splitlines())==1
    restored=TickBook(tmp_path);assert (bar.symbol,bar.start) in restored.bars
    changed=replace(bar,volume=bar.volume+1);restored.accept_rest([changed]);assert not restored.bars
    assert not TickBook(tmp_path).bars


def test_unverified_m6b_rest_label_is_retained_but_never_used(tmp_path):
    b=TickBook(tmp_path);bar=replace(bars()[30],label_verified=False,synthetic=False,source='NH_LIVE_REST')
    b.accept_rest([bar]);assert not b.bars and len(b.rest_seen)==1
    assert not TickBook(tmp_path).bars
