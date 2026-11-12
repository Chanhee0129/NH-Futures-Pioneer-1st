"""주문 경로 스모크 시험의 안전 검사·격리·청산 동작. 외부 연결 없음."""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opportunity.execution import ExecutionError, PairExecutor
from opportunity.models import EngineConfig
from opportunity.sizing import choose_quantities
from opportunity.smoke_demo import (SKIPPED_STRATEGY_GATES, SMOKE_MODEL_ID, SmokePairExecutor,
                                    _mask_order, build_smoke_candidate, smoke_demo,
                                    smoke_preconditions, smoke_trade_check)
from opportunity.streaming import StreamOpportunity
from tests.helpers import config, snapshot
from tests.test_execution import Broker
from tests.test_streaming import SYMBOLS, at, trade

BETA = 1.2


def live_row(minute=5, stock=1000.0, index=100.0, **changes):
    row = snapshot(minute, stock, index)
    row = replace(row, data_kind="live_market", source="NH_DOMESTIC_DEMO_WS")
    if changes:
        row = replace(row, **changes)
    return row


def test_smoke_candidate_uses_strategy_sizing_and_declares_skipped_gates():
    cfg, row = config(), live_row()
    now = row.observed_at
    candidate = build_smoke_candidate(cfg, BETA, row, now, calibration={"session_date": "2026-11-09", "window": 20})
    ref_a, ref_b = (row.stock.bid + row.stock.ask) / 2, (row.index.bid + row.index.ask) / 2
    sizing = choose_quantities(cfg, BETA, ref_a, ref_b, row.stock.ask, row.index.ask)
    assert sizing["ready"]
    assert [leg["quantity"] for leg in candidate["legs"]] == [sizing["naver_quantity"], sizing["index_quantity"]]
    assert candidate["smoke_test"] is True and candidate["candidate_id"].startswith("smoke-")
    assert candidate["model"]["model_id"] == SMOKE_MODEL_ID and candidate["model"]["session_day"] == now.date().isoformat()
    assert candidate["direction"] == "SHORT_SPREAD"
    assert [leg["side"] for leg in candidate["legs"]] == ["SELL", "BUY"]
    estimate = candidate["trade_estimate"]
    assert estimate["ready"] and estimate["strategy_signal_gates_skipped"] == list(SKIPPED_STRATEGY_GATES)
    assert estimate["hedge_error"] <= cfg.max_hedge_error and estimate["gross_notional"] <= cfg.max_gross_notional
    assert estimate["round_trip_cost"] > 0 and estimate["z_score"] is None
    frozen = candidate["frozen_spread"]
    assert frozen["target_cash_spread"] < frozen["stop_cash_spread"]
    # 전략 실행기의 신호 재평가는 스모크 후보를 통과시키지 않는다.
    from opportunity.engine import OpportunityEngine
    assert OpportunityEngine(cfg)._trade_evaluation(candidate, row, now)["reason"] == "executable_signal_not_valid"


def test_smoke_candidate_prefers_direction_with_available_depth_and_fails_closed():
    cfg = config()
    row = live_row()
    thin = replace(row, naver=replace(row.stock, bid_qty=1))
    candidate = build_smoke_candidate(cfg, BETA, thin, thin.observed_at)
    assert candidate["direction"] == "LONG_SPREAD"
    assert [leg["side"] for leg in candidate["legs"]] == ["BUY", "SELL"]
    none = replace(row, naver=replace(row.stock, bid_qty=1, ask_qty=1))
    with pytest.raises(ExecutionError, match="insufficient_quote_depth"):
        build_smoke_candidate(cfg, BETA, none, none.observed_at)
    stale = replace(row, observed_at=row.observed_at + timedelta(seconds=30))
    with pytest.raises(ExecutionError, match="stale_quote"):
        build_smoke_candidate(cfg, BETA, stale, stale.observed_at)
    with pytest.raises(ExecutionError, match="live_market_snapshot_required"):
        build_smoke_candidate(cfg, BETA, snapshot(5, 1000.0, 100.0), row.observed_at)
    with pytest.raises(ExecutionError, match="nonpositive_beta"):
        build_smoke_candidate(cfg, 0.0, row, row.observed_at)


def test_smoke_trade_check_keeps_notional_and_hedge_limits():
    cfg, row = config(), live_row()
    candidate = build_smoke_candidate(cfg, BETA, row, row.observed_at)
    tight = replace(cfg, max_gross_notional=1000.0)
    assert smoke_trade_check(tight, candidate, row, row.observed_at)["reason"] == "gross_notional_limit"
    skewed = dict(candidate, model=dict(candidate["model"], beta=BETA * 2))
    assert smoke_trade_check(cfg, skewed, row, row.observed_at)["reason"] == "hedge_error_limit"
    nofee = replace(cfg, naver=replace(cfg.naver, fee_per_contract=None))
    assert smoke_trade_check(nofee, candidate, row, row.observed_at)["reason"] == "unverified_instrument_metadata"


def test_smoke_executor_only_accepts_smoke_candidates(tmp_path):
    cfg, row = config(), live_row()
    broker = Broker(row)
    executor = SmokePairExecutor(cfg, broker, tmp_path / "journal.jsonl", lock_path=tmp_path / "lock",
                                 now=lambda: row.observed_at)
    try:
        candidate = build_smoke_candidate(cfg, BETA, row, row.observed_at)
        strategy_like = dict(candidate, smoke_test=False)
        with pytest.raises(ExecutionError, match="smoke_candidate_required"):
            executor._validate_candidate(strategy_like, row.observed_at)
        assert broker.send_calls == []
    finally:
        executor.close()


def test_smoke_executor_enters_then_flattens_immediately_after_both_fills(tmp_path):
    cfg, row = config(), live_row()
    clock = [row.observed_at]
    broker = Broker(row)
    executor = SmokePairExecutor(cfg, broker, tmp_path / "journal.jsonl", lock_path=tmp_path / "lock",
                                 now=lambda: clock[0])
    try:
        candidate = build_smoke_candidate(cfg, BETA, row, clock[0])
        executor.enter(candidate)
        assert executor.phase == "ENTERING" and len(broker.send_calls) == 2
        clock[0] += timedelta(seconds=2)
        executor.step(row)
        assert executor.phase == "EXITING" and executor.reason == "smoke_flatten_after_fill"
        assert len(broker.send_calls) == 4
        assert {call[1] for call in broker.send_calls[2:]} == {"BUY", "SELL"}
        clock[0] += timedelta(seconds=2)
        executor.step(row)
        summary = executor.summary()
        assert summary["phase"] == "CLOSED" and summary["flat_verified"] and summary["orders_sent"] == 4
        assert summary["reason"] == "smoke_flatten_after_fill"
        assert summary["pnl_price_verified"] and summary["net_pnl_krw"] is not None
    finally:
        executor.close()


def test_smoke_executor_holds_for_the_requested_seconds_then_flattens(tmp_path):
    cfg, row = config(), live_row()
    clock = [row.observed_at]
    broker = Broker(row)
    executor = SmokePairExecutor(cfg, broker, tmp_path / "journal.jsonl", lock_path=tmp_path / "lock",
                                 now=lambda: clock[0])
    executor.hold_seconds = 20.0
    try:
        executor.enter(build_smoke_candidate(cfg, BETA, row, clock[0]))
        for _ in range(5):  # 보유 시간 안에는 청산 주문을 내지 않는다.
            clock[0] += timedelta(seconds=2)
            executor.step(row)
            assert executor.phase == "OPEN" and len(broker.send_calls) == 2
        clock[0] += timedelta(seconds=20)
        executor.step(row)
        assert executor.phase == "EXITING" and executor.reason == "smoke_flatten_after_fill"
        assert len(broker.send_calls) == 4
        clock[0] += timedelta(seconds=2)
        executor.step(row)
        summary = executor.summary()
        assert summary["phase"] == "CLOSED" and summary["flat_verified"] and summary["orders_sent"] == 4
    finally:
        executor.close()


def test_account_view_masks_order_numbers_and_swallows_read_failures():
    from opportunity.smoke_demo import account_view

    class Account:
        def orders(self):
            return [{"id": "0000123456", "original_id": None, "symbol": "A116C000", "side": "SELL",
                     "quantity": 16, "filled": 16, "remaining": 0, "broker_row": {"ac_no": "secret"}}]

        def positions(self):
            return [{"symbol": "A116C000", "side": "SELL", "quantity": 16}]

        def deposit(self):
            return {"business_date": "20261112", "ord_psb_tot_amt": "1.0", "fee": "0.0", "ac_no": "secret"}

    stamp = live_row().observed_at
    view = account_view(Account(), stamp)
    text = str(view)
    assert "0000123456" not in text and "secret" not in text
    assert view["order_history"][0]["order_id_masked"].startswith("ord_")
    assert view["open_position_count"] == 1 and view["pending_order_count"] == 0

    class Broken(Account):
        def positions(self):
            raise RuntimeError("0000123456 must not leak")

    failed = account_view(Broken(), stamp)
    assert failed == {"taken_at": stamp.isoformat(), "error": "RuntimeError"}


def test_smoke_hold_never_outlasts_the_session_flatten_time(tmp_path):
    cfg, row = config(), live_row()
    clock = [row.observed_at]
    broker = Broker(row)
    executor = SmokePairExecutor(cfg, broker, tmp_path / "journal.jsonl", lock_path=tmp_path / "lock",
                                 now=lambda: clock[0])
    executor.hold_seconds = 60.0
    try:
        executor.enter(build_smoke_candidate(cfg, BETA, row, clock[0]))
        clock[0] += timedelta(seconds=2)
        executor.step(row)
        assert executor.phase == "OPEN"
        late = clock[0].replace(hour=15, minute=30, second=1)
        assert executor._exit_signal(late) == "session_flatten"
    finally:
        executor.close()


def test_smoke_executor_blocks_without_order_when_depth_or_account_not_clear(tmp_path):
    cfg, row = config(), live_row()
    broker = Broker(row)
    executor = SmokePairExecutor(cfg, broker, tmp_path / "journal.jsonl", lock_path=tmp_path / "lock",
                                 now=lambda: row.observed_at)
    try:
        candidate = build_smoke_candidate(cfg, BETA, row, row.observed_at)
        broker.extra_positions = [{"symbol": "OTHER", "side": "BUY", "quantity": 1, "closable": 1, "avg_price": None}]
        executor.enter(candidate)
        assert executor.phase == "IDLE" and executor.reason == "existing_account_position"
        broker.extra_positions = []
        thin = replace(row, naver=replace(row.stock, bid_qty=1))
        executor.snapshot_provider = lambda: thin
        executor.enter(dict(candidate, candidate_id="smoke-second"))
        assert executor.phase == "IDLE" and executor.reason == "insufficient_quote_depth"
        assert broker.send_calls == []
    finally:
        executor.close()


def test_smoke_preconditions_require_today_calibration_and_safe_start_time():
    cfg = config()
    now = live_row().observed_at
    with pytest.raises(ValueError, match="beta_calibration"):
        smoke_preconditions(cfg, now)
    dated = {"contract_month": "2026-12", "expiry_date": "2026-12-10"}
    stub = replace(cfg, beta_calibration={"schema_version": "daily-beta-1"},
                   naver=replace(cfg.naver, **dated), index=replace(cfg.index, **dated))
    with patch("opportunity.calibration.validate_daily_calibration",
               return_value={"beta": BETA, "session_date": now.date().isoformat()}):
        assert smoke_preconditions(stub, now)["beta"] == BETA
        with pytest.raises(ValueError, match="14:45"):
            smoke_preconditions(stub, now.replace(hour=14, minute=50))
        with pytest.raises(ValueError, match="09:00~15:00"):
            smoke_preconditions(stub, now.replace(hour=8, minute=59))
        synthetic = replace(stub, naver=replace(stub.naver, symbol="SYN_STOCK"))
        with pytest.raises(ValueError, match="실제 종목"):
            smoke_preconditions(synthetic, now)


def test_smoke_demo_requires_explicit_order_flag_before_any_connection(tmp_path):
    args = SimpleNamespace(config=str(tmp_path / "missing.json"), env_file=None, demo_orders=False,
                           wait_seconds=60, max_seconds=60, output=None)
    with patch("opportunity.demo_broker.DemoPairBroker") as broker, \
            patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("network forbidden")):
        with pytest.raises(ValueError, match="--demo-orders"):
            smoke_demo(args, tmp_path)
        broker.assert_not_called()


def test_masked_orders_keep_quantities_but_hide_order_numbers():
    masked = _mask_order({"id": "20261111000123", "symbol": "A116B000", "side": "SELL", "quantity": 17,
                          "filled": 17, "remaining": 0, "cancelled": 0, "scope": "entry", "broker_row": {"secret": 1}})
    assert "id" not in masked and "broker_row" not in masked
    assert masked["quantity"] == 17 and len(masked["id_sha256_12"]) == 12


def test_stream_delay_tolerance_comes_from_config_with_unchanged_default():
    strict, events = config(), []
    stream = StreamOpportunity(strict, events.append)
    assert stream.max_delay_seconds == 2.0
    stream.feed(trade(SYMBOLS[0], at()), at(second=13))
    assert any(e.get("status") == "invalid_stream_record" and e.get("reason") == "delayed_stream_message" for e in events)
    tolerant, events = config(max_stream_delay_seconds=5.0), []
    stream = StreamOpportunity(tolerant, events.append)
    assert stream.max_delay_seconds == 5.0
    stream.feed(trade(SYMBOLS[0], at()), at(second=13))
    assert not any(e.get("status") == "invalid_stream_record" for e in events)
    stream.feed(trade(SYMBOLS[0], at(), cumulative=2), at(second=16))
    assert any(e.get("reason") == "delayed_stream_message" for e in events)
    explicit = StreamOpportunity(tolerant, [].append, max_delay_seconds=1.0)
    assert explicit.max_delay_seconds == 1.0


def test_stream_delay_setting_is_validated_and_round_trips():
    data = config().to_dict()
    assert data["max_stream_delay_seconds"] == 2.0
    data.pop("max_stream_delay_seconds")
    assert EngineConfig.from_dict(data).max_stream_delay_seconds == 2.0
    for bad in (0, 11, -1):
        with pytest.raises(ValueError):
            config(max_stream_delay_seconds=bad)
    assert PairExecutor._trade_check is not SmokePairExecutor._trade_check
