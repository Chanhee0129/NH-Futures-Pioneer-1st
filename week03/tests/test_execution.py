from datetime import timedelta
import pytest
from week03.src.common import stamp
from week03.src.execution.ledger import Ledger,ExecutionError
from week03.src.execution.broker import MockSender,BrokerDemo,SingleWriter
from week03.src.execution.paper_broker import PaperBroker
from week03.src.strategy.signals import decision
from week03.src.research.backtest import run

T="2026-11-04T00:00:00Z"

def ready_ledger(path=":memory:",max_position=1):
    l=Ledger(path,max_position)
    l.reconcile(0,[])
    return l

def test_ack_is_not_fill():
    l=ready_ledger()
    l.intent("a","s","entry",1,1,T)
    l.acknowledge("a","broker-a")
    assert l.position()==0 and l.state=="ENTRY_PENDING"
    assert l.vwap("a") is None

def test_duplicate_request_not_resent():
    l=ready_ledger()
    calls=[]
    b=MockSender(l,lambda *x:calls.append(x) or "broker-a")
    b.submit("a","s","entry",1,1,T,lambda:True)
    with pytest.raises(ExecutionError,match="duplicate"):
        b.submit("a","s","entry",1,1,T,lambda:True)
    assert len(calls)==1

def test_unknown_submission_not_retried(tmp_path):
    l=ready_ledger(tmp_path/"state.sqlite")
    def lost(*args): raise TimeoutError()
    b=MockSender(l,lost)
    with pytest.raises(ExecutionError,match="unknown"):
        b.submit("a","s","entry",1,1,T,lambda:True)
    assert not l.safe_to_stop()
    with pytest.raises(ExecutionError):
        b.submit("a","s","entry",1,1,T,lambda:True)

def test_partial_fill_cancel_and_vwap():
    l=ready_ledger(max_position=3)
    l.intent("a","s","entry",1,3,T)
    l.acknowledge("a","broker-a")
    l.fill("f1","a",1,5000,T,T)
    assert l.state=="PARTIALLY_FILLED"
    l.fill("f2","a",1,5001,T,T)
    assert l.vwap("a")==5000.5
    assert not l.fill("f2","a",1,5001,T,T)
    l.request_cancel("a")
    with pytest.raises(ExecutionError,match="not_confirmed"):
        l.confirm_cancel("a",1)
    l.confirm_cancel("a",0)
    assert l.state=="OPEN" and l.position()==2
    l.intent("exit","s","exit",-1,2,T)
    l.acknowledge("exit","broker-e")
    l.fill("f3","exit",2,5002,T,T)
    assert l.safe_to_stop()

def test_fill_payload_conflict():
    l=ready_ledger()
    l.intent("a","s","entry",1,1,T)
    l.acknowledge("a","broker-a")
    l.fill("f","a",1,5000,T,T)
    with pytest.raises(ExecutionError,match="conflicting"):
        l.fill("f","a",1,5001,T,T)

def test_restart_requires_reconciliation(tmp_path):
    path=tmp_path/"state.sqlite"
    l=ready_ledger(path)
    l.intent("a","s","entry",1,1,T)
    l.acknowledge("a","broker-a")
    l.fill("f","a",1,5000,T,T)
    l.db.close()
    l=Ledger(path)
    assert l.state=="SYNC_REQUIRED" and l.position()==1
    with pytest.raises(ExecutionError):
        l.intent("e","s","exit",-1,1,T)
    l.reconcile(1,[])
    assert l.state=="OPEN"
    l.read_failure()
    assert l.state=="SYNC_REQUIRED"
    l.reconcile(1,[])
    assert l.state=="OPEN"

def test_mismatch_blocks_entries():
    l=ready_ledger()
    with pytest.raises(ExecutionError,match="mismatch"):
        l.reconcile(1,[])
    assert not l.safe_to_stop()

def test_exit_failure_never_flat():
    l=ready_ledger()
    l.intent("a","s","entry",1,1,T)
    l.acknowledge("a","ba")
    l.fill("fa","a",1,5000,T,T)
    l.intent("e","s","exit",-1,1,T)
    l.failure("e","exit_transport_timeout")
    assert l.position()==1 and not l.safe_to_stop() and l.state=="UNRESOLVED"

def test_fill_clock_mismatch():
    l=ready_ledger()
    l.intent("a","s","entry",1,1,T)
    l.acknowledge("a","ba")
    with pytest.raises(ExecutionError,match="clock"):
        l.fill("fa","a",1,5000,"2026-11-03T23:59:59Z",T)

def test_demo_explicit_and_real_forbidden():
    with pytest.raises(ExecutionError,match="real_account"):
        BrokerDemo(environment="REAL",enable_demo_orders=True)
    with pytest.raises(ExecutionError,match="explicit"):
        BrokerDemo()
    with pytest.raises(ExecutionError,match="BLOCKED"):
        BrokerDemo(enable_demo_orders=True,evidence={"verified":True})

def test_single_writer(tmp_path):
    with SingleWriter(tmp_path/"lock"):
        with pytest.raises(ExecutionError,match="lock"):
            with SingleWriter(tmp_path/"lock"): pass

def test_preflight_rejects_without_intent():
    l=ready_ledger()
    b=MockSender(l,lambda *x:pytest.fail("must not send"))
    with pytest.raises(ExecutionError,match="preflight"):
        b.submit("a","s","entry",1,1,T,lambda:False)
    assert not l.orders()

def test_next_quote_no_close_fill(config,records):
    _,bs,signals,_=run(records,config)
    trades=bs["B3"].trades
    assert len(trades)==2
    for t in trades:
        assert stamp(t["entry_time"])>stamp(t["decision_timestamp"])
        assert t["fill_source"]=="LOCAL_SIMULATION"
        assert t["gross_pnl"]==pytest.approx((t["exit_price"]-t["entry_price"])*t["side"]*5)

def test_slippage_not_double_counted(config,records):
    _,bs,_,_=run(records,config,slippage=2,commission=1)
    for t in bs["B3"].trades:
        assert t["slippage_cost"]==pytest.approx(5)
        assert t["net_pnl"]==pytest.approx(t["reference_gross_pnl"]-5-2)
        assert t["net_pnl"]==pytest.approx(t["gross_pnl"]-2)

def test_large_gap_can_exceed_planned_stop(config,records):
    _,bs,_,_=run(records,config)
    assert any(t["gross_pnl"] < -25 for t in bs["B3"].trades)

def test_missing_exit_quote_leaves_open(config,records):
    subset=[e for e in records if stamp(e["received_at"])<=stamp("2026-11-04T00:01:00Z")]
    _,bs,_,_=run(subset,config)
    status=bs["B3"].finish(subset[-1]["received_at"])
    assert status["unclosed_risk"] and not status["safe_to_stop"]

def test_emergency_stops_entries_but_exits(config,records):
    _,bs,_,_=run([e for e in records if stamp(e["received_at"])<=stamp("2026-11-04T00:01:00Z")],config)
    broker=bs["B3"]
    broker.ledger.emergency_stop()
    broker.clock("2026-11-04T00:01:01Z")
    assert broker.exit_signal[1]=="emergency_stop"
    assert broker.guard("2026-11-04T00:01:01Z")=="emergency_stop"

def test_repeated_ack_cannot_resurrect_filled_order():
    l=ready_ledger()
    l.intent("a","s","entry",1,1,T)
    l.acknowledge("a","broker-a")
    l.fill("f","a",1,5000,T,T)
    l.acknowledge("a","broker-a")
    assert l.order("a")["status"]=="FILLED" and l.state=="OPEN"

def test_invalid_fill_price_is_not_a_vwap():
    l=ready_ledger()
    l.intent("a","s","entry",1,1,T)
    l.acknowledge("a","broker-a")
    for price in (0,None,float("nan"),float("inf")):
        with pytest.raises(ExecutionError,match="invalid_fill"):
            l.fill("f","a",1,price,T,T)
    assert l.position()==0 and l.vwap("a") is None
