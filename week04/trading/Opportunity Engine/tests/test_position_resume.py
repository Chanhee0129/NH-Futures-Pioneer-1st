"""복구 자료 읽기와 호가 공급을 검증한다. 모든 자료는 이 파일의 가상 기록이다."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.engine import OpportunityEngine
from opportunity.models import KST
from opportunity.position_resume import PositionQuoteMonitor, load_resume_context
from tests.helpers import config, snapshot


def write_records(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


@pytest.fixture
def saved_position(tmp_path, monkeypatch):
    def no_external_call(*args, **kwargs):
        raise AssertionError("외부 연결 금지")

    monkeypatch.setattr("socket.create_connection", no_external_call)
    monkeypatch.setattr("urllib.request.OpenerDirector.open", no_external_call)
    cfg = config()
    cfg = replace(cfg, naver=replace(cfg.stock, contract_month="2026-12", expiry_date="2026-12-10"),
                  index=replace(cfg.index, contract_month="2026-12", expiry_date="2026-12-10"))
    original = replace(snapshot(35, 1000, 100), data_kind="live_market", source="NH_DOMESTIC_DEMO_WS")
    created = original.observed_at
    reviewed, opened = created + timedelta(seconds=3), created + timedelta(seconds=7)
    expires = created + timedelta(seconds=30)
    cid = "test-existing-position"
    candidate = {
        "candidate_id": cid, "created_at": created.isoformat(), "reviewed_at": reviewed.isoformat(),
        "expires_at": expires.isoformat(), "model": {"session_day": created.date().isoformat()},
        "direction": "LONG_SPREAD", "data_kind": "live_market", "source": "NH_DOMESTIC_DEMO_WS",
        "snapshot": original.to_dict(),
        "llm_decision": {"candidate_id": cid, "decision_id": "test-decision", "decision": "ENTER",
                         "synthetic": False, "model_version": "test-only-model",
                         "valid_until": expires.isoformat()},
        "legs": [{"symbol": instrument.symbol, "side": side, "quantity": quantity,
                  "multiplier": instrument.multiplier, "contract_month": instrument.contract_month,
                  "expiry_date": instrument.expiry_date}
                 for instrument, side, quantity in [(cfg.stock, "BUY", 17), (cfg.index, "SELL", 1)]],
        "frozen_spread": {"beta": 1.2, "reference_naver": 1000, "reference_index": 100,
                          "mean": .001, "std": .002, "target_cash_spread": 1000,
                          "stop_cash_spread": 900},
        "risk_plan": {"max_holding_seconds": cfg.max_holding_seconds,
                      "flatten_at": created.replace(hour=15, minute=30, second=0, microsecond=0).isoformat()},
    }
    orders = [{"id": f"test-order-{i}", "symbol": leg["symbol"], "side": leg["side"],
               "quantity": leg["quantity"], "filled": leg["quantity"], "remaining": 0,
               "cancelled": 0, "scope": "entry", "observed": True, "cancel_sent": False,
               "verified_price": None} for i, leg in enumerate(candidate["legs"])]
    state = {"event": "state_changed", "at": opened.isoformat(), "phase": "OPEN",
             "reason": "both_legs_filled", "candidate_id": cid, "orders": orders,
             "orders_sent": 2, "order_attempts": 2, "cancel_attempts": 0}
    recovered = {**deepcopy(state), "at": (opened + timedelta(seconds=40)).isoformat(),
                 "phase": "RECOVERY_REQUIRED", "reason": "account_reconciliation_failed"}
    directory = tmp_path / "results" / "approved_pipeline_demo_20261109_093600_fixture"
    directory.mkdir(parents=True)
    (directory / "runtime_config.json").write_text(json.dumps(cfg.to_dict()), encoding="utf-8")
    reviewed_file = directory / "reviewed_candidates.jsonl"
    write_records(reviewed_file, [candidate])
    journal = tmp_path / "results" / "domestic_demo_execution_state.jsonl"
    blank = {"event": "executor_started", "at": (opened + timedelta(seconds=50)).isoformat(),
             "phase": "RECOVERY_REQUIRED", "reason": "unfinished_previous_execution",
             "candidate_id": None, "orders": []}
    rows = [state, recovered, blank, {**blank, "event": "executor_closed"}]
    write_records(journal, rows)
    return {"base": tmp_path, "directory": directory, "reviewed_file": reviewed_file,
            "journal": journal, "candidate": candidate, "state": recovered, "rows": rows,
            "config": cfg, "snapshot": original, "opened_at": opened,
            "now": created + timedelta(minutes=10)}


def test_reads_original_approval_orders_and_open_time_without_mutating_records(saved_position):
    fixture = saved_position
    before = {path: path.read_bytes() for path in fixture["base"].rglob("*") if path.is_file()}
    result = load_resume_context(fixture["base"], now=fixture["now"])
    assert result["opened_at"] == fixture["opened_at"]
    assert result["state"]["orders"] == fixture["state"]["orders"]
    assert all(order["verified_price"] is None for order in result["state"]["orders"])
    assert result["candidate"]["frozen_spread"] == fixture["candidate"]["frozen_spread"]
    assert result["candidate"]["risk_plan"] == fixture["candidate"]["risk_plan"]
    assert result["config"].to_dict() == fixture["config"].to_dict()
    assert result["source_directory"] == fixture["directory"]
    assert result["journal_path"] == fixture["journal"]
    assert {path: path.read_bytes() for path in fixture["base"].rglob("*") if path.is_file()} == before
    # 지금은 승인 TTL이 지났지만 원래 승인 당시는 유효했으므로 복구할 수 있다.
    assert fixture["now"] > datetime.fromisoformat(result["candidate"]["expires_at"])


def test_explicit_source_does_not_change_original_holding_deadline(saved_position):
    f = saved_position
    result = load_resume_context(f["base"], source_directory=f["directory"], now=f["now"])
    assert result["opened_at"] + timedelta(seconds=result["config"].max_holding_seconds) == (
        f["opened_at"] + timedelta(hours=1))


@pytest.mark.parametrize("problem,expected", [
    ("closed", "resume_open_position_not_found"),
    ("unknown_order_outcome", "resume_unknown_execution_outcome"),
    ("not_fully_filled", "resume_full_entry_required"),
    ("extra_order_attempt", "resume_open_position_only"),
    ("synthetic_approval", "resume_valid_approval_required"),
    ("expired_when_approved", "resume_session_or_time_mismatch"),
    ("different_quantity", "resume_full_entry_required"),
    ("other_session", "resume_session_or_time_mismatch"),
    ("missing_opened_at", "resume_original_open_time_missing"),
    ("wrong_exit_plan", "resume_invalid_exit_plan"),
])
def test_refuses_ambiguous_or_inconsistent_resume_records(saved_position, problem, expected):
    f = saved_position
    candidate, rows = deepcopy(f["candidate"]), deepcopy(f["rows"])
    now = f["now"]
    if problem == "closed":
        rows.append({**rows[1], "phase": "CLOSED", "reason": "flat_confirmed"})
    elif problem == "unknown_order_outcome":
        rows[1]["reason"] = "order_outcome_unknown"
    elif problem == "not_fully_filled":
        rows[1]["orders"][0].update(filled=16, remaining=1)
    elif problem == "extra_order_attempt":
        rows[1]["order_attempts"] = 3
    elif problem == "synthetic_approval":
        candidate["llm_decision"]["synthetic"] = True
    elif problem == "expired_when_approved":
        candidate["reviewed_at"] = candidate["expires_at"]
    elif problem == "different_quantity":
        candidate["legs"][0]["quantity"] = 18
    elif problem == "other_session":
        now += timedelta(days=1)
    elif problem == "missing_opened_at":
        rows[0]["reason"] = "test-unverified-open"
    elif problem == "wrong_exit_plan":
        candidate["frozen_spread"]["stop_cash_spread"] = 2000
    write_records(f["reviewed_file"], [candidate])
    write_records(f["journal"], rows)
    with pytest.raises(ValueError, match=expected):
        load_resume_context(f["base"], now=now)


def test_contract_must_match_source_runtime_configuration(saved_position):
    f = saved_position
    candidate = deepcopy(f["candidate"])
    candidate["legs"][0]["symbol"] = "TEST_OTHER_CONTRACT"
    write_records(f["reviewed_file"], [candidate])
    with pytest.raises(ValueError, match="resume_contract_or_quantity_mismatch"):
        load_resume_context(f["base"], now=f["now"])


def quote_message(symbol, now, bid, ask):
    return {"header": {"action_code": "KB", "action_sym": symbol},
            "body": {"sym": symbol, "exch_tm": now.strftime("%H%M%S"),
                     "bid_pric_1": str(bid), "ask_pric_1": str(ask),
                     "bid_qty_1": "100", "ask_qty_1": "100"}}


def test_two_quotes_immediately_supply_exit_prices_without_bar_collection(saved_position, monkeypatch):
    f = saved_position
    def no_bar_calculation(*args, **kwargs):
        raise AssertionError("기존 포지션 복구에서 분봉·진입 계산을 시작함")
    monkeypatch.setattr(OpportunityEngine, "update", no_bar_calculation)
    monkeypatch.setattr(OpportunityEngine, "seed_history", no_bar_calculation)
    monitor = PositionQuoteMonitor(f["config"], f["snapshot"].to_dict())
    now = f["now"].replace(microsecond=100000)
    stock = quote_message(f["config"].stock.symbol, now, 1050.001, 1050.003)
    index = quote_message(f["config"].index.symbol, now, 101.001, 101.003)
    assert monitor.feed(stock, now) is None
    result = monitor.feed(index, now + timedelta(milliseconds=100))
    assert result is not None
    assert result.stock.bar_end == f["snapshot"].stock.bar_end
    assert result.stock.close == f["snapshot"].stock.close
    assert result.stock.volume == f["snapshot"].stock.volume
    assert result.index.bar_end == f["snapshot"].index.bar_end
    assert result.stock.bid == 1050.001 and result.index.ask == 101.003
    assert result.observed_at == now + timedelta(milliseconds=100)
    assert result.stock.quote_time == now.replace(microsecond=0)


def test_one_second_reverse_quote_does_not_replace_current_quote(saved_position):
    f = saved_position
    monitor = PositionQuoteMonitor(f["config"], f["snapshot"])
    now = f["now"].replace(microsecond=100000)
    stock = f["config"].stock.symbol
    index = f["config"].index.symbol
    monitor.feed(quote_message(stock, now, 1050.001, 1050.003), now)
    monitor.feed(quote_message(index, now, 101.001, 101.003), now + timedelta(milliseconds=100))
    assert monitor.feed(quote_message(stock, now - timedelta(seconds=1), 1000.001, 1000.003),
                        now + timedelta(milliseconds=600)) is None
    result = monitor.feed(quote_message(index, now, 101.001, 101.003), now + timedelta(milliseconds=700))
    assert result.stock.bid == 1050.001


def test_stale_opposite_leg_waits_for_fresh_quotes(saved_position):
    f = saved_position
    monitor = PositionQuoteMonitor(f["config"], f["snapshot"])
    now = f["now"].replace(microsecond=100000)
    stock, index = f["config"].stock.symbol, f["config"].index.symbol
    monitor.feed(quote_message(stock, now, 1050.001, 1050.003), now)
    later = now + timedelta(seconds=6)
    assert monitor.feed(quote_message(index, later, 101.001, 101.003), later) is None
    assert monitor.last_problem == "stale_quote"
    assert monitor.feed(quote_message(stock, later, 1050.001, 1050.003), later + timedelta(milliseconds=100))


def test_invalid_message_uses_fixed_code_and_clears_quotes(saved_position):
    f = saved_position
    monitor = PositionQuoteMonitor(f["config"], f["snapshot"])
    now = f["now"]
    monitor.feed(quote_message(f["config"].stock.symbol, now, 1050.001, 1050.003), now)
    with pytest.raises(ValueError, match="invalid_message_header") as problem:
        monitor.feed({"header": "secret-account-value"}, now)
    assert "secret-account-value" not in str(problem.value)
    assert monitor.feed(quote_message(f["config"].index.symbol, now, 101.001, 101.003), now) is None


def test_trades_and_subscription_messages_do_not_generate_candidates(saved_position):
    f = saved_position
    monitor = PositionQuoteMonitor(f["config"], f["snapshot"])
    assert monitor.feed({"header": {"action_code": "KA"}}, f["now"]) is None
    assert monitor.feed({"header": {"action_code": "SUBSCRIBE"}}, f["now"]) is None
