import copy
from datetime import timedelta
import pytest
from week03.src.common import stamp, CT, ET, KST, session_reason, load_config
from week03.src.strategy.signals import decision
from week03.src.strategy.features import features, confirmation
from week03.src.strategy.risk import stop_distance,entry_guard
from week03.src.data.align import MarketStore
from week03.src.data.nh_overseas import NHOverseas, verify_instrument
from week03.src.data.http import ReadError

def test_normal_long(ready):
    s,t=ready
    r=decision(s,t,"B3")
    assert r["valid"],r
    assert r["direction"]==1 and r["shock_5m"]==pytest.approx(.04)
    assert r["upper"]==5000.75

def test_normal_short(config,records):
    s=MarketStore(config)
    for e in records:
        s.ingest(e)
        if e["kind"]=="bar" and e.get("symbol")=="MES" and e["close"]==4995:
            r=decision(s,e["received_at"],"B3")
            assert r["valid"],r
            assert r["direction"]==-1 and r["shock_5m"]<0
            return
    assert False

def test_shock_sign_does_not_set_trade_side(ready):
    s,t=ready
    s.latest[("probability","POLY")]["bid"]=.455
    s.latest[("probability","POLY")]["ask"]=.465
    r=decision(s,t,"B3")
    assert r["valid"] and r["direction"]==1 and r["shock_5m"]<0

def test_small_shock(ready):
    s,t=ready
    s.latest[("probability","POLY")].update(bid=.505,ask=.515)
    assert decision(s,t,"B3")["reason"]=="shock_below_threshold"

def test_stale_probability(ready):
    s,t=ready
    e=s.latest[("probability","POLY")]
    e["observed_at"]=(stamp(t)-timedelta(seconds=31)).isoformat()
    assert decision(s,t,"B3")["reason"]=="stale_probability"

def test_mnq_mismatch(ready):
    s,t=ready
    s.latest[("bar","MNQ")]["close"]=19000
    assert decision(s,t,"B3")["reason"]=="mnq_direction_mismatch"

def test_mnq_missing(ready):
    s,t=ready
    s.history[("bar","MNQ")]=[]
    assert decision(s,t,"B3")["reason"]=="mnq_missing"
    assert decision(s,t,"B2")["valid"]

def test_incomplete_bar(ready):
    s,t=ready
    s.latest[("bar","MES")]["complete"]=False
    assert not decision(s,t,"B3")["valid"]

def test_future_bar_excluded(ready):
    s,t=ready
    s.latest[("bar","MES")]["end"]=(stamp(t)+timedelta(minutes=1)).isoformat()
    assert not decision(s,t,"B3")["valid"]

def test_future_receive_not_in_features(ready):
    s,t=ready
    before=features(s,t)
    future=copy.deepcopy(s.latest[("bar","MES")])
    future.update(id="future",end=(stamp(t)+timedelta(minutes=2)).isoformat(),
                  received_at=(stamp(t)+timedelta(minutes=2)).isoformat(),close=9000)
    s.history[("bar","MES")].append(future)
    assert features(s,t)==before

def test_asof_never_uses_nearest_future(ready):
    s,t=ready
    target=stamp(t)-timedelta(minutes=5)
    found=s.asof(("probability","POLY"),target,decision=t,tolerance=30)
    assert stamp(found["received_at"])<=target
    s.history[("probability","POLY")]=[e for e in s.history[("probability","POLY")] if stamp(e["received_at"])>target]
    assert s.shock(t)[1]=="probability_history_missing"

@pytest.mark.parametrize("clock,reason",[("2026-11-04T07:30:00+09:00","exchange_maintenance"),
    ("2026-11-04T08:00:00+09:00","reopen_blackout"),("2026-11-04T08:14:59+09:00","reopen_blackout"),
    ("2026-11-04T08:15:00+09:00","outside_event_window"),("2026-11-04T09:00:00+09:00",None)])
def test_reopen_and_event(config,clock,reason):
    assert session_reason(clock,config)==reason

def test_dst_conversion():
    assert stamp("2026-11-03T18:00:00-05:00").astimezone(KST).hour==8
    assert stamp("2026-11-04T08:00:00+09:00").astimezone(CT).hour==17
    assert stamp("2026-10-30T08:00:00+09:00").astimezone(CT).hour==18
    assert stamp("2026-11-01T05:30:00Z").astimezone(ET).fold==0
    assert stamp("2026-11-01T06:30:00Z").astimezone(ET).fold==1

def test_naive_timestamp_rejected():
    with pytest.raises(ValueError,match="naive"):
        stamp("2026-11-04T09:00:00")

@pytest.mark.parametrize("changes,reason",[
    ({"bid":.8,"ask":.7},"invalid_probability_book"),
    ({"bid":.1,"ask":.9},"probability_spread"),
    ({"bid":-1},"invalid_probability_book"),
    ({"closed":True},"probability_market_inactive"),
    ({"active":False},"probability_market_inactive"),
    ({"accepting_orders":False},"probability_market_inactive")])
def test_bad_probability_book(ready,changes,reason):
    s,t=ready
    s.latest[("probability","POLY")].update(changes)
    assert s.shock(t)[1]==reason

@pytest.mark.parametrize("field",["market_id","token_id","outcome"])
def test_identity_change(ready,field):
    s,t=ready
    e=copy.deepcopy(s.latest[("probability","POLY")])
    e.update(id="changed",received_at=(stamp(t)+timedelta(seconds=1)).isoformat())
    e[field]="CHANGED"
    assert s.ingest(e) in ("market_identity_changed","invalid_market_identity")
    assert s.shock(e["received_at"])[1] is not None

def test_duplicate_and_timestamp_reversal(ready):
    s,t=ready
    e=s.latest[("probability","POLY")]
    assert s.ingest(e)=="duplicate_update"
    e={**e,"id":"reversed","received_at":t,"observed_at":"2026-11-03T00:00:00Z"}
    assert s.ingest(e)=="provider_timestamp_reversal"

def test_cross_market_skew(ready):
    s,t=ready
    s.latest[("bar","MNQ")]["end"]=(stamp(t)-timedelta(seconds=20)).isoformat()
    assert decision(s,t,"B3")["reason"]=="cross_market_skew"

def test_atr_and_daily_limits(config):
    assert stop_distance(1,config)==(8,None)
    assert stop_distance(8,config)==(20,None)
    assert stop_distance(11,config)[1]=="atr_missing_or_extreme"
    assert stop_distance(float("nan"),config)[1]=="atr_missing_or_extreme"
    assert entry_guard("2026-11-04T00:00:00Z",config,variant="B3",daily_pnl=-50)=="daily_loss_limit"
    assert entry_guard("2026-11-04T00:00:00Z",config,variant="B3",entries=2)=="daily_entry_limit"

def test_nh_code_unverified(config):
    with pytest.raises(ReadError,match="not_verified"):
        verify_instrument("MES",config["instruments"]["MES"])

def test_nh_live_and_ambiguous_fill_blocked():
    with pytest.raises(ReadError,match="NH_LIVE_BLOCKED"):
        NHOverseas().read("price",{})
    with pytest.raises(ReadError,match="NH_EXECUTION"):
        NHOverseas().execution_records({"Occurs1":[{"occurs1_exec_pric":5000,"occurs1_ord_avg_pric":0}]})

def test_quote_after_provider_future_blocked(ready):
    s,t=ready
    e={**s.latest[("quote","MES")],"id":"clock-ahead","received_at":t,
       "observed_at":(stamp(t)+timedelta(seconds=10)).isoformat()}
    assert s.ingest(e)=="provider_clock_ahead"
    assert not decision(s,t,"B3")["valid"]
