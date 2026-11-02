"""Submission phase-reference S1 and strictly non-controlling S2 shadow tests."""
from copy import deepcopy
from datetime import datetime,timedelta
import json
from zoneinfo import ZoneInfo
import pytest
from week03.src.common import stamp,iso,digest,session_reason
from week03.src.peco_config import load_peco
from week03.src.strategy.political_features import PoliticalStore
from week03.src.strategy.phase_signals import (PhaseSignalEngine,make_reference,reference_reason,
    phase_at,phase_entry_reason,flatten_reason,liquidation_deadline_breached)
from week03.src.research.event_replay import fixture,replay,EventPaper
from week03.src.execution.political_demo import PoliticalDemoEngine
from week03.src.execution.demo_executor import DemoExecutor
from week03.src.execution.ledger import ExecutionError
from week03.src.data.manual_snapshot import import_snapshot
from week03.tests.test_peco import PoliticalMock
from week03.tests.test_commodity import mcl_quote
from week03.tests.test_nh_demo import Clock


@pytest.fixture
def event_config():
    c=load_peco()
    selections,refs,events,docs=fixture(c)
    c["_political_selections"]=selections
    return c,refs,events,docs


def current(c,refs,phase_index=0,delta=.06,at=None):
    phase=c["phases"][phase_index]
    ref=refs[phase["id"]]
    t=stamp(at or phase["start"])
    e=deepcopy(ref["observation"])
    e.update(bid=ref["probability"]+delta-.001,ask=ref["probability"]+delta+.001,
             received_at=iso(t),observed_at=iso(t),update_id="current-"+iso(t))
    return e


@pytest.mark.parametrize("delta,side",[(.05,1),(.06,1),(-.05,-1),(-.06,-1),(.049,0),(-.049,0),(0,0)])
def test_five_point_probability_direction(event_config,delta,side):
    c,refs,_,_=event_config;s=PoliticalStore(c);e=current(c,refs,delta=delta);s.ingest(e)
    r=PhaseSignalEngine(s,refs).decision(e["received_at"])
    assert r["direction"]==side and r["valid"]==bool(side)
    assert r["delta_p"]==pytest.approx(delta)
    assert not s.latest # no oil feature or price in direction calculation


@pytest.mark.parametrize("hypothesis,side",[("H+",1),("H-",-1),("H0",0)])
def test_competing_hypotheses_offline(event_config,hypothesis,side):
    c,refs,_,_=event_config;c["political"]["hypothesis"]=hypothesis
    s=PoliticalStore(c);e=current(c,refs);s.ingest(e)
    assert PhaseSignalEngine(s,refs).decision(e["received_at"])["direction"]==side


def test_missing_reference_phase_separation_and_no_backfill(event_config):
    c,refs,_,_=event_config;s=PoliticalStore(c);e=current(c,refs);s.ingest(e)
    assert "reference_missing" in PhaseSignalEngine(s,{}).decision(e["received_at"])["reason"]
    phase=c["phases"][0];ref=refs[phase["id"]]
    with pytest.raises(ValueError,match="no_backfill"):
        make_reference(c,phase,ref["observation"],collection_started_at=ref["collection_started_at"],
                       captured_at=stamp(phase["reference_at"])+timedelta(seconds=31))
    wrong=deepcopy(refs);wrong["pre_election"]=refs["election"]
    assert not PhaseSignalEngine(s,wrong).decision(e["received_at"])["valid"]
    assert len({r["reference_hash"] for r in refs.values()})==3


def test_capture_after_collection_only_and_reference_immutable(event_config):
    c,refs,_,_=event_config;phase=c["phases"][0];r=refs[phase["id"]]
    with pytest.raises(ValueError,match="precedes_collection"):
        make_reference(c,phase,r["observation"],collection_started_at=stamp(r["captured_at"])+timedelta(seconds=1),captured_at=r["captured_at"])
    s=PoliticalStore(c);e=current(c,refs);s.ingest(e);engine=PhaseSignalEngine(s,deepcopy(refs))
    a=engine.decision(e["received_at"])
    engine.references["pre_election"]["probability"]+=.01
    assert not engine.decision(e["received_at"])["valid"]


@pytest.mark.parametrize("field,value",[("market_id","wrong"),("token_id","wrong"),("outcome","No"),("closed",True)])
def test_market_integrity_blocks_phase_signal(event_config,field,value):
    c,refs,_,_=event_config;s=PoliticalStore(c);e=current(c,refs);e[field]=value;s.ingest(e)
    assert not PhaseSignalEngine(s,refs).decision(e["received_at"])["valid"]


def test_stale_future_and_duplicate_update(event_config):
    c,refs,_,_=event_config;s=PoliticalStore(c);e=current(c,refs);s.ingest(e);engine=PhaseSignalEngine(s,refs)
    at=stamp(e["received_at"]);a=engine.decision(at)
    s.ingest(e);b=engine.decision(at+timedelta(seconds=1))
    assert a["signal_id"]==b["signal_id"]
    assert not engine.decision(at+timedelta(seconds=31))["valid"]
    assert not engine.decision(at-timedelta(seconds=1))["valid"]


def test_crossing_rearm_and_phase_boundary(event_config):
    c,refs,_,_=event_config;s=PoliticalStore(c);engine=PhaseSignalEngine(s,refs);phase=c["phases"][0]
    ids=[]
    for n,d in enumerate((.06,.07,.04,.06,.02,.06)):
        e=current(c,refs,delta=d,at=stamp(phase["start"])+timedelta(seconds=n))
        s.ingest(e);r=engine.decision(e["received_at"]);ids.append(r["signal_id"])
    assert ids[0]==ids[1]==ids[3] and ids[5]!=ids[0]
    assert phase_at(c,phase["end"]) is None
    e=current(c,refs,phase_index=1);s.ingest(e);r=engine.decision(e["received_at"])
    assert r["event_phase"]=="election" and r["reference_hash"]==refs["election"]["reference_hash"]


def test_dst_kst_exchange_and_liquidation_clock(event_config):
    c,_,_,_=event_config
    a=datetime(2026,11,1,1,30,tzinfo=ZoneInfo("America/New_York"),fold=0)
    b=a.replace(fold=1)
    assert (stamp(b)-stamp(a)).total_seconds()==3600
    assert session_reason("2026-11-04T07:30:00+09:00",c,event_required=False)=="exchange_maintenance"
    assert session_reason("2026-11-04T08:10:00+09:00",c,event_required=False)=="reopen_blackout"
    assert phase_at(c,"2026-11-04T08:14:59+09:00") is None
    assert phase_at(c,"2026-11-04T08:15:00+09:00")["id"]=="election"
    assert phase_entry_reason(c,"2026-11-04T19:25:00+09:00")=="phase_entry_cutoff"
    assert flatten_reason(c,"2026-11-04T23:25:00+09:00")
    assert not liquidation_deadline_breached(c,"2026-11-04T23:29:59+09:00")
    assert liquidation_deadline_breached(c,"2026-11-04T23:30:00+09:00")


def setup_demo(event_config,tmp_path):
    c,refs,_,_=event_config;clock=Clock();clock.value=stamp(c["phases"][0]["start"])
    b=PoliticalMock(clock);x=DemoExecutor(b,c,tmp_path/"run",clock=clock);e=PoliticalDemoEngine(x)
    e.political.references=refs
    e.step([current(c,refs),mcl_quote(clock)])
    return c,e,x,b,clock


@pytest.mark.parametrize("shadow",["ALLOW","VETO","ABSTAIN","BAD_JSON"])
def test_llm_never_changes_actual_S1_entry(event_config,tmp_path,shadow):
    c,e,x,b,clock=setup_demo(event_config,tmp_path)
    sid=e.signals[-1]["signal_id"]
    e.semantic_records[sid]={"response":{"decision":shadow,"quantity":100,"direction":"SHORT"}}
    e.step([mcl_quote(clock)]);e.step([mcl_quote(clock)])
    assert b.sent==[1] and x.state["active"]["legs"]["entry"]["quantity"]==1
    e.stop();e.step();assert x.state["safe_to_stop"]
    e.stopping=False
    assert "post_exit_cooldown" in e.step([mcl_quote(clock)])["blocking_reasons"]


def test_four_hour_time_exit_and_daily_loss(event_config,tmp_path):
    c,e,x,b,clock=setup_demo(event_config,tmp_path)
    assert c["risk"]["holding_seconds"]==14400
    e.step([mcl_quote(clock)]);e.step([mcl_quote(clock)])
    clock.sleep(14401)
    e.step([current(c,e.political.references,at=clock()),mcl_quote(clock)])
    e.step([mcl_quote(clock)])
    assert x.state["trades"][0]["exit_reason"]=="holding_timeout" and x.state["safe_to_stop"]


def test_unclosed_2330_remains_manual_risk(event_config,tmp_path):
    c,e,x,b,clock=setup_demo(event_config,tmp_path)
    e.step([mcl_quote(clock)]);e.step([mcl_quote(clock)])
    b.reject_exit=True;clock.value=stamp(c["phases"][0]["end"])
    e.step([mcl_quote(clock)]);e.step([mcl_quote(clock)])
    report=e.report()
    assert not report["safe_to_stop"] and report["manual_action_required"]
    assert report["liquidation_deadline_breaches"]==["2026-11-03"]


def test_shadow_latency_veto_and_no_data_not_estimable(event_config):
    c,refs,events,docs=event_config
    allow=replay(c,events,refs,documents=docs,mock_llm=True,llm_delay_seconds=2)
    veto=replay(c,events,refs,documents=docs,mock_llm=True,mock_decision="VETO")
    assert allow["s1"].trades==veto["s1"].trades
    assert veto["s2"].trades==[]
    assert veto["comparison"]["blocked_loss_usd"]>0
    byid={r["signal_id"]:r for r in allow["llm"]}
    assert all(stamp(t["entry_time"])>stamp(byid[t["signal_id"]]["completed_at"]) for t in allow["s2"].trades)
    assert allow["comparison"]["s2_net_pnl_usd"] is not None
    delayed=replay(c,events,refs,documents=docs,mock_llm=True,llm_delay_seconds=10*86400)
    assert delayed["comparison"]["s2_net_pnl_usd"] is None


def test_zero_reference_is_normal_no_trade_result(event_config):
    c,refs,events,docs=event_config
    result=replay(c,events,{},documents=docs,mock_llm=False)
    assert not result["s1"].trades and not result["s1"].ledger.orders()
    assert any("reference_missing" in r for r in result["blocking_reasons"])


def test_manual_snapshot_research_only_and_required_proof(tmp_path):
    proof=tmp_path/"proof.txt";proof.write_text("Actual operator-supplied evidence fixture.",encoding="utf-8")
    source=tmp_path/"snapshot.json"
    source.write_text(json.dumps({"collector":"test-operator","collected_at":"2026-11-02T00:00:00Z",
        "source_url":"https://polymarket.com/event/example","market_id":"s","token_id":"yes",
        "probability":.5,"evidence_path":"proof.txt"}),encoding="utf-8")
    r=import_snapshot(source,tmp_path/"out",now=stamp("2026-11-02T00:01:00Z"))
    assert not r["automatic_orders_allowed"] and r["data_kind"]=="HISTORICAL_RESEARCH"
    assert r["execution_mode"]=="MANUAL_SNAPSHOT"
    with pytest.raises(ValueError,match="future"):
        import_snapshot(source,tmp_path/"no",now=stamp("2026-11-01T00:00:00Z"))


def test_shadow_worker_preserves_verifiable_record_and_asof_cutoff(event_config,tmp_path):
    from week03.src.research.shadow_comparison import ShadowReviewer
    from week03.src.llm.mock import MockLLMProvider
    from week03.src.llm.semantic_validator import judgment_reason
    c,refs,_,docs=event_config;c["llm"].update(enabled=True,provider="mock")
    store=PoliticalStore(c);store.ingest(current(c,refs))
    candidate=PhaseSignalEngine(store,refs).decision(c["phases"][0]["start"])
    reviewer=ShadowReviewer(c,docs,tmp_path/"shadow.jsonl",provider=MockLLMProvider())
    completed=stamp(candidate["decision_timestamp"])+timedelta(seconds=2)
    reviewer.validator.clock=lambda:completed
    reviewer.submit(candidate)
    list(reviewer.pending.values())[0].result(timeout=5)
    reviewer.poll();reviewer.close()
    record=json.loads((tmp_path/"shadow.jsonl").read_text(encoding="utf-8").strip())
    assert record["execution_authority"]=="NONE_SHADOW_ONLY"
    assert record["response"]["evidence_cutoff_at"]==candidate["decision_timestamp"]
    assert judgment_reason(record,candidate,c,completed) is None


def test_public_export_omits_account_values_and_links_fills(event_config,tmp_path):
    from week03.src.research.event_results import export_run
    c,e,x,b,clock=setup_demo(event_config,tmp_path)
    e.step([mcl_quote(clock)]);e.step([mcl_quote(clock)])
    e.stop();e.step()
    out=tmp_path/"public"
    export_run(c,out,[],signals=e.signals,trades=x.state["trades"],mode="BROKER_DEMO")
    content="".join(p.read_text(encoding="utf-8") for p in out.glob("*.json"))
    assert "deposit_before" not in content and "dps_aset_amt" not in content
    assert "baseline_order_ids" not in content and "credential_fingerprint" not in content
    rows=list(__import__("csv").DictReader((out/"fills.csv").open(encoding="utf-8")))
    assert len(rows)==2 and rows[0]["signal_id"]==rows[1]["signal_id"]
    assert set(r["purpose"] for r in rows)=={"entry","exit"}


def test_actual_ledger_shadow_report_links_same_candidate_without_orders(event_config,tmp_path,monkeypatch):
    from week03.src.research.event_results import analyze_run
    from week03.src.research import event_replay
    from week03.src.common import write_json
    c,refs,events,docs=event_config
    result=replay(c,events,refs,documents=docs,mock_llm=True,mock_decision="VETO")
    run=tmp_path/"source";run.mkdir()
    # In-memory broker-report fixture, never a claimed real observation.
    write_json(run/"run_manifest.json",{"execution_mode":"BROKER_DEMO","test_fixture":True})
    write_json(run/"config_snapshot.json",result["config"])
    write_json(run/"references.json",{"references":refs})
    write_json(run/"llm_records.json",result["llm"])
    write_json(run/"public_trades.json",[{"signal_id":t["signal_id"],"position_closed_verified":True,
        "net_pnl_usd":t["net_pnl"]} for t in result["s1"].trades])
    (run/"events.jsonl").write_text("\n".join(json.dumps(e) for e in events),encoding="utf-8")
    monkeypatch.setattr(event_replay,"charts",lambda *args:None)
    report=analyze_run(run,tmp_path/"export")
    assert report["actual_S1_completed_trades"]==6
    assert report["blocked_baseline_loss_usd"]>0 and report["missed_baseline_profit_usd"]>0
    assert report["S2_executable_net_pnl_usd"]==0
    assert report["S2_source"]=="COUNTERFACTUAL_NEXT_QUOTES_NOT_NH_FILLS"
