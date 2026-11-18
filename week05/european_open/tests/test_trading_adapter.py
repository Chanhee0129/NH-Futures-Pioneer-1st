"""Integration: European-open LLM decision node -> existing TradingEngine with a FAKE broker.
Synthetic bars and a synthetic edge only; the NH broker is never constructed."""
from dataclasses import replace
from datetime import timedelta

import pytest

from week05.execution.journal import Journal
from week05.models import Quote
from week05.backtest.costs import Costs as _C


def W5Costs():
    return _C(1.0, 2.0, 1.0)
from week05.tests.fixtures import Broker, Provider

from week05.european_open.core import BASELINE, Costs, group_bars, read_bars, read_sessions, trade_for_session
from week05.european_open.research_agent import preregistered
from week05.european_open.sample_data import make_synthetic
from week05.european_open.trading import adapter as A


@pytest.fixture(scope="module")
def synth(tmp_path_factory):
    b, s = make_synthetic(tmp_path_factory.mktemp("s"), days=12)
    return read_bars(b), read_sessions(s)


def rows_for(bars, s):
    idx = group_bars(bars)
    start = s.open_time - timedelta(minutes=30)
    return [idx[(s.symbol, start + timedelta(minutes=i))] for i in range(91)]


def first_signal(bars, s, prop=BASELINE):
    rows = rows_for(bars, s)
    for b in rows[35:60]:
        c, st = A.signal_as_of(s, rows, prop, b.market_available_at)
        if c:
            return c, rows
    return None, rows


def test_signal_parity_with_backtest(synth):
    bars, sessions = synth
    for prop in (BASELINE, preregistered()[2]):
        for s in sessions:
            c, rows = first_signal(bars, s, prop)
            t = trade_for_session(s, rows, prop, Costs())
            assert (c is None) == (t is None)
            if c:
                assert c.side == t.side and c.signal_time.isoformat() == t.signal_time


def test_no_lookahead_before_bar_available(synth):
    bars, sessions = synth
    c, rows = first_signal(bars, sessions[0])
    early, status = A.signal_as_of(sessions[0], rows, BASELINE, c.signal_time - timedelta(seconds=1))
    assert early is None


def edge_for(c, synthetic=True):
    return A.EOEdge(c.proposal_id, c.strategy, c.holding_minutes, True, True, True, 30, 10.0, "2026-01-01",
                    "TEST_ONLY", synthetic=synthetic)


def decision(packet, action="ENTER_LONG", side="LONG", strategy="opening_breakout", hold=15, now=None):
    value = {"event_id": packet["event_id"], "decision_id": "d-" + action, "decision_time": packet["as_of"],
             "action": action, "side": side, "quantity": 1, "strategy_type": strategy,
             "expected_holding_minutes": hold, "confidence": 0.5,
             "reason": "OPENING_BREAKOUT_CONFIRMED", "evidence_refs": ["quant_signal"],
             "invalidation_conditions": ["STOP", "TIME_LIMIT"]}
    if action in ("NO_TRADE", "HOLD"):
        value.update(quantity=0, side="FLAT", strategy_type="none", expected_holding_minutes=0, reason="UNCERTAIN")
    if action == "EXIT":
        value.update(reason="THESIS_INVALIDATED")
    return value


def setup(tmp_path, synth, broker=None, activation=None):
    bars, sessions = synth
    s = sessions[0]  # synthetic day 0 = upward breakout
    c, rows = first_signal(bars, s)
    # synthetic ATR is ~1 tick; widen exits so the cost gate is not what is under test
    c = replace(c, stop_ticks=10, target_ticks=20)
    now = c.signal_time + timedelta(seconds=1)
    quote = Quote(A.MGC.symbol, rows[40].close, rows[40].close + 0.1, now, now)
    packet = A.eo_packet(s.london_date.isoformat(), [c], quote, {"position": 0},
                         {"quant_signal": {"available_at": c.signal_time.isoformat()}}, {"atr_ticks": 1}, now,
                         {"status": "TEST_ONLY"})
    broker = broker or Broker()
    journal = Journal(tmp_path / "j.sqlite")
    return s, c, now, quote, packet, broker, journal


def engine(broker, journal, provider, now, activation=None):
    llm = A.EODecisionEngine(provider, timeout=2, clock=lambda: now)
    e = A.EuropeanOpenTradingEngine(broker, journal, W5Costs(), llm, activation=activation)
    e.state.update(reconciled=True, ownership_ok=True, day=now.date().isoformat(), entries_today=0)
    return e


def test_llm_enter_long_sends_one_order(tmp_path, synth):
    s, c, now, q, pkt, broker, j = setup(tmp_path, synth)
    e = engine(broker, j, Provider(decision(pkt, side=c.side, action="ENTER_" + c.side, hold=c.holding_minutes)), now)
    assert e.on_session_decision([c], q, edge_for(c), now, pkt) == "ORDER_ACKNOWLEDGED_NOT_FILLED"
    assert broker.sent and broker.sent[0]["side"] == c.side


def test_llm_no_trade_suppresses_quant_signal(tmp_path, synth):
    s, c, now, q, pkt, broker, j = setup(tmp_path, synth)
    e = engine(broker, j, Provider(decision(pkt, action="NO_TRADE")), now)
    assert e.on_session_decision([c], q, edge_for(c), now, pkt) == "LLM_NO_TRADE" and not broker.sent


def test_llm_failure_is_fail_closed(tmp_path, synth):
    s, c, now, q, pkt, broker, j = setup(tmp_path, synth)
    e = engine(broker, j, Provider(failure=RuntimeError("down")), now)
    assert e.on_session_decision([c], q, edge_for(c), now, pkt) == "LLM_PROVIDER_FAILURE" and not broker.sent


def test_llm_cannot_choose_direction_without_candidate(tmp_path, synth):
    s, c, now, q, pkt, broker, j = setup(tmp_path, synth)
    opp = "SHORT" if c.side == "LONG" else "LONG"
    e = engine(broker, j, Provider(decision(pkt, action="ENTER_" + opp, side=opp, hold=c.holding_minutes)), now)
    assert e.on_session_decision([c], q, edge_for(c), now, pkt) == "MODEL_DIRECTION_POLICY_BLOCKED" and not broker.sent


def test_missing_edge_blocks_even_when_llm_enters(tmp_path, synth):
    s, c, now, q, pkt, broker, j = setup(tmp_path, synth)
    e = engine(broker, j, Provider(decision(pkt, side=c.side, action="ENTER_" + c.side, hold=c.holding_minutes)), now)
    assert e.on_session_decision([c], q, None, now, pkt) == "UNVERIFIED_OR_INSUFFICIENT_EDGE" and not broker.sent


def test_real_broker_requires_order_activation(tmp_path, synth):
    class RealLike(Broker):
        synthetic = False
    s, c, now, q, pkt, broker, j = setup(tmp_path, synth, broker=RealLike())
    act = A.order_activation(None, ["NO_CANDIDATE_PASSED_VALIDATION_AND_TEST"], {})
    e = engine(broker, j, Provider(decision(pkt, side=c.side, action="ENTER_" + c.side, hold=c.holding_minutes)), now, act)
    assert e.on_session_decision([c], q, edge_for(c, synthetic=False), now, pkt) == "ORDER_ACTIVATION_BLOCKED"
    assert not broker.sent and act["status"] == "ORDER_BLOCKED"


def test_fill_then_llm_exit_and_duplicate_decision(tmp_path, synth):
    s, c, now, q, pkt, broker, j = setup(tmp_path, synth)
    e = engine(broker, j, Provider(decision(pkt, side=c.side, action="ENTER_" + c.side, hold=c.holding_minutes)), now)
    e.on_session_decision([c], q, edge_for(c), now, pkt)
    broker.fill(1, q.ask)
    assert e.poll(now + timedelta(seconds=1)) == "ORDER_TERMINAL_RECONCILED" and e.state["position"] != 0
    later = now + timedelta(seconds=2)
    q2 = Quote(q.symbol, q.bid, q.ask, later, later)
    pkt2 = A.eo_packet(pkt["event_id"], [], q2, {"position": e.state["position"]},
                       {"quant_signal": {"available_at": c.signal_time.isoformat()}}, {}, later, {})
    e.llm = A.EODecisionEngine(Provider(decision(pkt2, action="EXIT", side=c.side)), timeout=2, clock=lambda: later)
    assert e.on_session_decision([], q2, edge_for(c), later, pkt2) == "ORDER_ACKNOWLEDGED_NOT_FILLED"
    assert broker.sent[-1]["side"] != c.side
    assert e.submit(c.side, 1, q2, later, "d-ENTER_" + c.side, False, c) == "DUPLICATE_DECISION"


def test_unfilled_order_cancelled_after_timeout(tmp_path, synth):
    s, c, now, q, pkt, broker, j = setup(tmp_path, synth)
    e = engine(broker, j, Provider(decision(pkt, side=c.side, action="ENTER_" + c.side, hold=c.holding_minutes)), now)
    e.on_session_decision([c], q, edge_for(c), now, pkt)
    assert e.poll(now + timedelta(seconds=11)) == "CANCEL_PENDING_CONFIRMATION" and broker.cancelled


def test_engine_requires_llm_node(tmp_path):
    with pytest.raises(ValueError):
        A.EuropeanOpenTradingEngine(Broker(), Journal(tmp_path / "x.sqlite"), W5Costs(), None)


def test_edge_from_current_research_is_blocked():
    edge, why = A.edge_from_research({"holdout": "SEALED", "cohorts": {}, "split_counts": {"train": 45, "validation": 15, "test": 16}})
    assert edge is None and "TEST_HOLDOUT_NOT_EVALUATED" in why and "SAMPLE_BELOW_60_30_30" in why
