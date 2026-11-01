import copy
import csv
import io
import json
import urllib.error
from datetime import datetime, timezone, timedelta
from pathlib import Path
import pytest
from week03.src.common import stamp, digest, write_json
from week03.src.data.http import PublicHTTP,ReadError
from week03.src.data.polymarket import Polymarket,selection,freeze_selection,load_selection
from week03.src.data.align import MarketStore
from week03.src.research.backtest import read_events,run,evaluate
from week03.src.research.event_study import study
from week03.src.research.metrics import summary
from week03.src.main import main

def market():
    return {"id":"m","events":[{"id":"e"}],"question":"Will Democrats control Senate after 2026?",
        "outcomes":'["No","Yes"]',"clobTokenIds":'["no-token","yes-token"]',"conditionId":"c",
        "description":"Synthetic test resolution criteria, not a real market.",
        "active":True,"closed":False,"acceptingOrders":True}

def test_token_selected_by_outcome_not_position(tmp_path):
    s=selection(market(),"test")
    assert s["token_id"]=="yes-token"
    p=tmp_path/"selection.json"
    freeze_selection(p,s)
    assert load_selection(p)["token_id"]=="yes-token"
    with pytest.raises(FileExistsError):
        freeze_selection(p,s)
    raw=json.loads(p.read_text())
    raw["token_id"]="changed"
    write_json(p,raw)
    with pytest.raises(ReadError,match="hash"):
        load_selection(p)

@pytest.mark.parametrize("change",[{"closed":True},{"outcomes":'["Democrat","Republican"]'},
    {"description":""},{"version":"v2"},{"question":"Will a state race end in 2026?"}])
def test_invalid_selection(change):
    m=market();m.update(change)
    with pytest.raises(ReadError):
        selection(m,"test")

class Opener:
    def __init__(self,failures=1):
        self.calls=0;self.failures=failures
    def open(self,req,timeout):
        self.calls+=1
        if self.calls<=self.failures:
            raise urllib.error.HTTPError(req.full_url,429,"rate",{"Retry-After":"2"},None)
        return io.BytesIO(b'{"ok":true}')

def test_rate_limit_bounded_retry():
    o=Opener();waits=[]
    result=PublicHTTP(opener=o,sleep=waits.append).get("https://gamma-api.polymarket.com/markets")
    assert result["ok"] and o.calls==2 and 2 in waits
    o=Opener(99)
    with pytest.raises(ReadError,match="429"):
        PublicHTTP(opener=o,sleep=lambda _:None).get("https://gamma-api.polymarket.com/markets")
    assert o.calls==3

def test_http_451_not_retried():
    class Denied:
        calls=0
        def open(self,req,timeout):
            self.calls+=1
            raise urllib.error.HTTPError(req.full_url,451,"blocked",{},None)
    o=Denied()
    with pytest.raises(ReadError,match="451"):
        PublicHTTP(opener=o).get("https://clob.polymarket.com/book?token_id=public")
    assert o.calls==1

@pytest.mark.parametrize("url",["http://clob.polymarket.com/book","https://evil.test/book",
                              "https://user@clob.polymarket.com/book"])
def test_http_host_allowlist(url):
    with pytest.raises(ReadError,match="host"):
        PublicHTTP().get(url)

def test_book_best_levels_and_market_check():
    s=selection(market(),"test")
    now=datetime.now(timezone.utc)
    book={"asset_id":"yes-token","market":"c","timestamp":str(int(now.timestamp()*1000)),"hash":"h",
          "bids":[{"price":".4","size":"10"},{"price":".49","size":"12"}],
          "asks":[{"price":".7","size":"10"},{"price":".51","size":"12"}]}
    class Fake:
        def get(self,url):
            return [market()] if "/markets?" in url else book
    p=Polymarket(Fake())
    b=p.book(s)
    assert b["bid"]==.49 and b["ask"]==.51 and b["midpoint"]==.5
    assert b["data_kind"]=="REAL"
    book["asset_id"]="wrong"
    with pytest.raises(ReadError,match="token"):
        p.book(s)

def test_duplicate_provider_snapshot_does_not_refresh(ready):
    store,now=ready
    e=copy.deepcopy(store.latest[("probability","POLY")])
    e.update(id="snap1",update_id="same",received_at=(stamp(now)+timedelta(seconds=1)).isoformat())
    assert store.ingest(e) is None
    e.update(id="snap2",received_at=(stamp(now)+timedelta(seconds=2)).isoformat())
    assert store.ingest(e)=="duplicate_update"
    assert store.shock(e["received_at"])[1]=="duplicate_update"

def test_missing_real_market_lock(ready):
    s,t=ready
    s.latest[("probability","POLY")]["data_kind"]="REAL"
    assert s.shock(t)[1]=="real_market_not_frozen"

def test_mixed_provenance_rejected(tmp_path,records):
    rows=copy.deepcopy(records[:2]);rows[1]["data_kind"]="REAL"
    p=tmp_path/"mixed.jsonl"
    p.write_text("\n".join(json.dumps(e) for e in rows))
    with pytest.raises(ValueError,match="mixed"):
        read_events(p)

def test_no_trades_metrics_na():
    m=summary([])
    assert m["net_pnl"] is None and m["win_rate"] is None and m["broker_fill_rate"] is None

def test_future_changes_do_not_change_past_decisions(config,records):
    cutoff=stamp("2026-11-04T00:01:00Z")
    _,_,before,_=run([e for e in records if stamp(e["received_at"])<=cutoff],config)
    changed=copy.deepcopy(records)
    for e in changed:
        if stamp(e["received_at"])>cutoff and e["kind"]=="bar":
            e["close"]=99999
    _,_,after,_=run(changed,config)
    assert before==[s for s in after if stamp(s["decision_timestamp"])<=cutoff]

def test_event_study_needs_future_path(config,records):
    rows,aggregated=study(records,config)
    assert rows and aggregated
    assert any(r["label_status"]=="MISSING_OR_GAPPED_FUTURE" for r in rows)
    assert {r["horizon_minutes"] for r in rows}=={1,3,5,10}
    assert any(r["pre_event_5m_return"] is not None for r in rows)

def test_artifact_provenance_and_cost_matrix(config,records,tmp_path):
    dest=tmp_path/"run"
    manifest,comparison=evaluate(records,config,dest)
    assert manifest["data_kind"]=="SYNTHETIC"
    assert manifest["empirical_performance"]=="NOT VERIFIED"
    assert manifest["broker_orders_sent"]==0
    assert len(comparison)==36
    expected={"run_manifest.json","data_quality.json","signal_log.csv","orders.csv","fills.csv",
              "positions.csv","trade_summary.csv","strategy_comparison.csv","event_study.csv","validation_report.md"}
    assert all((dest/("synthetic_"+name)).exists() for name in expected)
    assert not (dest/"run_manifest.json").exists()
    with pytest.raises(FileExistsError):
        evaluate(records,config,dest)

def test_execution_modes_fail_closed():
    assert main(["--mode","BROKER_DEMO"])==2
    assert main(["--mode","BROKER_DEMO","--enable-demo-orders"])==2
    assert main(["--mode","SIMULATE"])==2

def test_gapped_bars_block(ready):
    s,t=ready
    del s.history[("bar","MES")][-5]
    assert not __import__("week03.src.strategy.signals",fromlist=["decision"]).decision(s,t,"B3")["valid"]

def test_train_partition_cannot_enter_test_ledger(config,records):
    from week03.src.common import date_split
    c=copy.deepcopy(config)
    c["research"]["train_end"]="2026-11-04"
    c["research"]["test_start"]="2026-11-05"
    _,bs,signals,_=run(records,c)
    assert all(s["date_partition"]=="train" for s in signals)
    assert all(not b.trades and not b.ledger.orders() for b in bs.values())

def test_public_master_parsing():
    from week03.src.data.nh_master import parse_master
    lines=[
      "MESZ26;MESZ26;FCME;Micro;Micro;01;F;30;3;0;0.250000000;1;1;1;MES;202612;;5000;1.250000;",
      "MNQZ26;MNQZ26;FCME;Micro;Micro;01;F;30;3;0;0.250000000;1;1;1;MNQ;202612;;20000;0.500000;"]
    assert {r["code"] for r in parse_master("\n".join(lines).encode())}=={"MESZ26","MNQZ26"}
    with pytest.raises(ReadError,match="schema"):
        parse_master(b"bad;schema")

def test_new_provider_time_same_update_cannot_refresh(ready):
    s,t=ready
    p=copy.deepcopy(s.latest[("probability","POLY")])
    p.update(id="a",update_id="static-book",received_at=(stamp(t)+timedelta(seconds=1)).isoformat())
    s.ingest(p)
    p.update(id="b",received_at=(stamp(t)+timedelta(seconds=2)).isoformat())
    assert s.ingest(p)=="duplicate_update"

def test_freeze_without_market_does_not_claim_oos(tmp_path,monkeypatch,config):
    import week03.src.main as cli
    monkeypatch.setattr(cli,"git_info",lambda:{"commit_sha":"a"*40,"working_tree_dirty":False})
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):
            return datetime(2026,11,1,tzinfo=timezone.utc)
    monkeypatch.setattr(cli,"datetime",Clock)
    p=tmp_path/"params.json"
    assert cli.main(["freeze",str(p),"--parameters-only"])==0
    assert json.loads(p.read_text())["oos_eligible"] is False
    assert cli.main(["freeze",str(tmp_path/"full.json")])==2

def test_observation_gap_does_not_create_future_label(config,records):
    missing=[e for e in records if not (
        e["kind"]=="quote" and e.get("symbol")=="MES" and
        stamp("2026-11-04T00:01:00Z")<stamp(e["received_at"])<stamp("2026-11-04T00:02:00Z"))]
    rows,_=study(missing,config)
    assert any(r["group"]=="shock" and r["forward_log_return"] is None for r in rows)
