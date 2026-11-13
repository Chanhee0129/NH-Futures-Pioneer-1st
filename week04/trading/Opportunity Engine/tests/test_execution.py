"""체결 확인·부분 체결 복구·불명 응답 중복방지를 검사한다. 외부 연결 없음."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opportunity.engine import OpportunityEngine
from opportunity.execution import ExecutionError, PairExecutor
from tests.helpers import config, shock, warm_engine


class Rejected(Exception):
    outcome = "rejected"


class Broker:
    environment = "DEMO"
    simulation = True

    def __init__(self, snapshot, behaviors=None):
        self.snapshot = snapshot
        self.rows = []
        self.behaviors = list(behaviors or [])
        self.send_calls = []
        self.cancel_calls = []
        self.cancel_race = False
        self.orderable_value = 100
        self.extra_positions = []
        self.verified_price = True
        self.position_override = None

    def positions(self):
        if self.position_override is not None:
            return deepcopy(self.position_override)
        counts = {}
        for row in self.rows:
            counts[row["symbol"]] = counts.get(row["symbol"], 0) + row["filled"] * (1 if row["side"] == "BUY" else -1)
        return [{"symbol": symbol, "side": "BUY" if qty > 0 else "SELL", "quantity": abs(qty), "closable": abs(qty), "avg_price": None}
                for symbol, qty in counts.items() if qty] + deepcopy(self.extra_positions)

    def orders(self):
        return deepcopy(self.rows)

    def orderable(self, symbol, side, price):
        return self.orderable_value

    def send_order(self, symbol, side, quantity):
        self.send_calls.append((symbol, side, quantity))
        action = self.behaviors.pop(0) if self.behaviors else "fill"
        if action == "reject":
            raise Rejected()
        if action == "unknown":
            raise TimeoutError()
        quote = self.snapshot.stock if symbol == self.snapshot.stock.symbol else self.snapshot.index
        filled = quantity if action == "fill" else 0
        if action == "partial":
            filled = max(1, quantity - 1)
        price = quote.ask if side == "BUY" else quote.bid
        row = {"id": str(len(self.rows) + 1), "symbol": symbol, "side": side,
               "quantity": quantity, "filled": filled, "remaining": quantity - filled,
               "cancelled": 0, "status": "6" if filled == quantity else "1", "kind": "1",
               "date": self.snapshot.observed_at.strftime("%Y%m%d"),
               "avg_price": price if self.verified_price else None,
               "fill_price": price, "avg_price_verified": self.verified_price,
               "price_source": "verified_average" if self.verified_price else "reported_execution"}
        self.rows.append(row)
        return {"id": row["id"]}

    def cancel_order(self, order):
        self.cancel_calls.append(order["id"])
        row = next(row for row in self.rows if row["id"] == order["id"])
        if self.cancel_race:
            row["filled"] += row["remaining"]
        else:
            row["cancelled"] += row["remaining"]
        row["remaining"] = 0
        return {"id": "C" + row["id"], "original_id": row["id"]}


@pytest.fixture
def setup(tmp_path):
    instances = []

    def make(*, cfg=None, behaviors=None, journal=None, direction=1):
        cfg = cfg or config()
        engine = OpportunityEngine(cfg)
        rows, _ = warm_engine(engine)
        snapshot = shock(rows, direction=direction)
        event = engine.update(snapshot)
        assert event["status"] == "candidate", event
        clock = [snapshot.observed_at]
        broker = Broker(snapshot, behaviors)
        executor = PairExecutor(cfg, broker, journal or tmp_path / f"journal_{len(instances)}.jsonl",
            lock_path=tmp_path / f"lock_{len(instances)}", now=lambda: clock[0], settlement_timeout_seconds=10)
        instances.append(executor)
        return executor, broker, deepcopy(event["candidate"]), clock, snapshot

    yield make
    for instance in instances:
        instance.close()


def test_acknowledgement_does_not_mean_fill(setup):
    executor, broker, candidate, clock, row = setup(behaviors=["pending", "pending"])
    executor.enter(candidate)
    assert executor.phase == "ENTERING"
    executor.step(row)
    assert executor.phase == "ENTERING"
    assert not executor.summary()["flat_verified"]
    assert len(broker.send_calls) == 2


def test_filled_pair_force_exit_and_verified_pnl(setup):
    executor, broker, candidate, clock, row = setup()
    executor.enter(candidate)
    executor.step(row)
    assert executor.phase == "OPEN"
    executor.force_exit("test_exit")
    assert executor.phase == "EXITING"
    assert not executor.flat_verified
    executor.step(row)
    result = executor.summary()
    assert result["phase"] == "CLOSED" and result["flat_verified"]
    assert result["gross_pnl_krw"] < 0
    assert result["net_pnl_krw"] < result["gross_pnl_krw"]
    assert result["orders_sent"] == 4
    assert broker.positions() == []


def test_second_leg_rejected_flattens_first_filled_leg(setup):
    executor, broker, candidate, clock, row = setup(behaviors=["fill", "reject", "fill"])
    executor.enter(candidate)
    assert executor.phase == "CANCELLING"
    executor.step(row)
    assert executor.phase == "EXITING"
    assert broker.send_calls[-1] == (candidate["legs"][0]["symbol"], "BUY", candidate["legs"][0]["quantity"])
    executor.step(row)
    assert executor.phase == "CLOSED" and executor.flat_verified


def test_rejected_first_leg_has_no_second_entry(setup):
    executor, broker, candidate, clock, row = setup(behaviors=["reject"])
    executor.enter(candidate)
    executor.step(row)
    assert len(broker.send_calls) == 1
    assert executor.phase == "CLOSED" and executor.flat_verified


def test_unknown_send_is_never_retried(setup):
    executor, broker, candidate, clock, row = setup(behaviors=["unknown"])
    executor.enter(candidate)
    assert executor.phase == "RECOVERY_REQUIRED"
    for _ in range(3):
        executor.step(row)
        executor.force_exit()
    assert len(broker.send_calls) == 1
    assert not executor.flat_verified


def test_partial_entry_is_cancelled_then_actual_fills_closed(setup):
    executor, broker, candidate, clock, row = setup(behaviors=["partial", "pending", "fill"])
    assert candidate["legs"][0]["quantity"] > 1
    executor.enter(candidate)
    clock[0] += timedelta(seconds=11)
    executor.step()
    assert executor.phase == "CANCELLING"
    assert len(broker.send_calls) == 2  # 취소 접수만으로 반대주문하지 않음
    executor.step()
    assert executor.phase == "EXITING"
    assert broker.send_calls[-1][2] == candidate["legs"][0]["quantity"] - 1
    executor.step()
    assert executor.phase == "CLOSED"


def test_fill_during_cancel_uses_final_filled_quantity(setup):
    executor, broker, candidate, clock, row = setup(behaviors=["partial", "pending"])
    broker.cancel_race = True
    executor.enter(candidate)
    clock[0] += timedelta(seconds=11)
    executor.step()
    assert executor.phase == "CANCELLING"
    executor.step()
    assert executor.phase == "EXITING"
    assert [call[2] for call in broker.send_calls[2:]] == [leg["quantity"] for leg in candidate["legs"]]
    executor.step()
    assert executor.phase == "CLOSED" and not broker.positions()


def test_existing_position_and_margin_shortfall_block_without_order(setup):
    executor, broker, candidate, clock, row = setup()
    broker.extra_positions = [{"symbol": "OTHER", "side": "BUY", "quantity": 1, "closable": 1}]
    assert executor.enter(candidate)["reason"] == "existing_account_position"
    broker.extra_positions = []
    broker.orderable_value = 0
    assert executor.enter(candidate)["reason"] == "insufficient_orderable_quantity"
    assert not broker.send_calls


def test_account_interference_never_liquidates_unowned_position(setup):
    executor, broker, candidate, clock, row = setup()
    executor.enter(candidate)
    executor.step(row)
    broker.extra_positions = [{"symbol": row.stock.symbol, "side": "BUY", "quantity": 1, "closable": 1}]
    executor.force_exit()
    assert executor.phase == "RECOVERY_REQUIRED"
    assert len(broker.send_calls) == 2


def test_unverified_average_makes_pnl_unknown(setup):
    executor, broker, candidate, clock, row = setup()
    broker.verified_price = False
    executor.enter(candidate)
    executor.step(row)
    executor.force_exit()
    executor.step(row)
    assert executor.phase == "CLOSED"
    assert executor.summary()["gross_pnl_krw"] is None
    assert executor.summary()["net_pnl_krw"] is None


def test_max_holding_closes_without_latest_quote(setup):
    executor, broker, candidate, clock, row = setup(cfg=config(max_holding_seconds=15))
    executor.enter(candidate)
    executor.step(row)
    clock[0] += timedelta(seconds=16)
    executor.step()
    assert executor.phase == "EXITING" and executor.exit_reason == "max_holding_time"


def test_target_and_stop_use_executable_close_prices(setup):
    for target in (True, False):
        executor, broker, candidate, clock, row = setup()
        executor.enter(candidate)
        executor.step(row)
        qa, qb = [leg["quantity"] for leg in candidate["legs"]]
        frozen = candidate["frozen_spread"]
        threshold = frozen["target_cash_spread"] if target else frozen["stop_cash_spread"]
        price = (threshold + qb * executor.config.index.multiplier * row.index.bid) / (qa * executor.config.stock.multiplier)
        price = round(price + (-0.01 if target else 0.01), 3)
        quote = replace(row.stock, ask=price, bid=round(price - .002, 3))
        executor.step(replace(row, naver=quote))
        assert executor.phase == "EXITING"
        assert executor.exit_reason == ("spread_target" if target else "spread_stop")


def test_stale_quote_does_not_trigger_price_exit(setup):
    executor, broker, candidate, clock, row = setup()
    executor.enter(candidate)
    executor.step(row)
    clock[0] += timedelta(seconds=6)
    executor.step(replace(row, naver=replace(row.stock, bid=1, ask=2)))
    assert executor.phase == "OPEN"


def test_expired_candidate_and_nonmonotonic_clock(setup):
    executor, broker, candidate, clock, row = setup()
    clock[0] += timedelta(seconds=31)
    assert executor.enter(candidate)["reason"] == "candidate_expired_or_future"
    with pytest.raises(ExecutionError, match="nonmonotonic"):
        executor.step(now=row.observed_at)
    assert not broker.send_calls


def test_missing_fee_fails_closed(setup):
    executor, broker, candidate, clock, row = setup()
    executor.config = replace(executor.config, naver=replace(executor.config.stock, fee_per_contract=None))
    assert executor.enter(candidate)["reason"] == "unverified_fees"
    assert not broker.send_calls


def test_restart_incomplete_journal_requires_recovery(setup, tmp_path):
    executor, broker, candidate, clock, row = setup(journal=tmp_path / "restart.jsonl")
    executor.enter(candidate)
    executor.close()
    with PairExecutor(executor.config, broker, executor.path, now=lambda: clock[0], lock_path=tmp_path / "restart.lock") as reopened:
        assert reopened.phase == "RECOVERY_REQUIRED"
        reopened.enter(candidate)
        assert len(broker.send_calls) == 2


def test_account_lock_blocks_second_executor(setup, tmp_path):
    executor, broker, candidate, clock, row = setup()
    with pytest.raises(ExecutionError, match="another_pair_executor"):
        PairExecutor(executor.config, broker, tmp_path / "second.jsonl", lock_path=executor.lock.path)


def test_entry_guard_blocks_after_precheck_and_before_send(setup):
    executor, broker, candidate, clock, row = setup()
    executor.entry_guard = lambda: False
    executor.enter(candidate)
    executor.step(row)
    assert not broker.send_calls
    assert executor.phase == "CLOSED"


def test_snapshot_provider_rejects_stale_entry(setup):
    executor, broker, candidate, clock, row = setup()
    old = row.observed_at - timedelta(seconds=20)
    executor.snapshot_provider = lambda: replace(row, naver=replace(row.stock, quote_time=old))
    executor.enter(candidate)
    executor.step(row)
    assert not broker.send_calls


def test_partial_exit_recovery_is_bounded(setup):
    executor, broker, candidate, clock, row = setup()
    executor.enter(candidate)
    executor.step(row)
    broker.behaviors = ["pending", "pending", "pending", "pending"]
    executor.force_exit()
    for _ in range(8):
        clock[0] += timedelta(seconds=11)
        executor.step()
    assert executor.phase == "RECOVERY_REQUIRED"
    assert len(broker.send_calls) <= 6


def test_demo_environment_required(setup, tmp_path):
    executor, broker, candidate, clock, row = setup()
    broker.environment = "REAL"
    with pytest.raises(ExecutionError, match="domestic_demo_only"):
        PairExecutor(executor.config, broker, tmp_path / "real.jsonl", lock_path=tmp_path / "real.lock")


def test_single_contract_confirmed_price_is_accepted(setup):
    executor, broker, candidate, clock, row = setup()
    executor.enter(candidate)
    for order in broker.rows:
        if order["filled"] == 1:
            order["avg_price"] = None
            order["avg_price_verified"] = False
            order["price_source"] = "single_execution"
    executor.step(row)
    assert executor.phase == "OPEN"
    assert all(order["verified_price"] is not None for order in executor.orders.values())


def test_long_spread_target_closes_in_opposite_direction(setup):
    executor, broker, candidate, clock, row = setup(direction=-1)
    executor.enter(candidate)
    executor.step(row)
    qa, qb = [leg["quantity"] for leg in candidate["legs"]]
    target = candidate["frozen_spread"]["target_cash_spread"]
    bid = round((target + qb * executor.config.index.multiplier * row.index.ask) / (qa * executor.config.stock.multiplier) + .01, 3)
    executor.step(replace(row, naver=replace(row.stock, bid=bid, ask=round(bid + .002, 3))))
    assert executor.phase == "EXITING" and executor.exit_reason == "spread_target"
    assert [call[1] for call in broker.send_calls] == ["BUY", "SELL", "SELL", "BUY"]


def test_percentage_fees_use_each_verified_fill_price(setup):
    cfg = config()
    cfg = replace(cfg, naver=replace(cfg.stock, fee_per_contract=None, fee_rate=.000001),
                  index=replace(cfg.index, fee_per_contract=None, fee_rate=.000001))
    executor, broker, candidate, clock, row = setup(cfg=cfg)
    executor.enter(candidate)
    executor.step(row)
    executor.force_exit()
    executor.step(row)
    expected = sum(order["filled"] * order["avg_price"] * (.000001) *
                   (cfg.stock.multiplier if order["symbol"] == cfg.stock.symbol else cfg.index.multiplier)
                   for order in broker.rows)
    assert executor.summary()["fees_krw"] == pytest.approx(expected)
    assert executor.summary()["fees_estimated"] is True


def test_stop_request_during_last_orderable_check_prevents_first_send(setup):
    executor, broker, candidate, clock, row = setup()
    running = [True]
    checks = [0]
    def orderable(*_):
        checks[0] += 1
        if checks[0] == 3:  # 최초 양 레그 조회 후, 첫 송신 직전 조회
            running[0] = False
        return 100
    broker.orderable = orderable
    executor.entry_guard = lambda: running[0]
    executor.enter(candidate)
    assert not broker.send_calls


def test_cancel_ack_without_original_terminal_status_does_not_close(setup):
    executor, broker, candidate, clock, row = setup(behaviors=["pending", "pending"])
    broker.cancel_order = lambda order: {"id": "C" + order["id"], "original_id": order["id"]}
    executor.enter(candidate)
    clock[0] += timedelta(seconds=11)
    executor.step()
    assert executor.phase == "CANCELLING"
    clock[0] += timedelta(seconds=11)
    executor.step()
    assert executor.phase == "RECOVERY_REQUIRED"
    assert len(broker.send_calls) == 2 and not executor.flat_verified


def test_ack_without_order_id_blocks_all_further_sends(setup):
    executor, broker, candidate, clock, row = setup()
    original = broker.send_order
    def invalid_ack(*args):
        original(*args)
        return {}
    broker.send_order = invalid_ack
    executor.enter(candidate)
    executor.step(row)
    assert executor.phase == "RECOVERY_REQUIRED"
    assert len(broker.send_calls) == 1


def test_new_cycle_resets_cancel_scope_after_partial_exit(setup):
    executor, broker, candidate, clock, row = setup()
    executor.enter(candidate)
    executor.step(row)
    broker.behaviors = ["pending", "pending"]
    executor.force_exit()
    clock[0] += timedelta(seconds=11)
    executor.step()  # 청산 시간초과
    executor.step()  # 취소 요청
    executor.step()  # 취소 확정 후 남은 잔고 재청산
    executor.step()  # 평탄 확인
    assert executor.phase == "CLOSED" and executor._cancel_scope == "exit"
    candidate["candidate_id"] += "_next"
    fresh = replace(row, observed_at=clock[0], naver=replace(row.stock, quote_time=clock[0]),
                    index=replace(row.index, quote_time=clock[0]))
    candidate["snapshot"] = fresh.to_dict()
    broker.snapshot = fresh
    broker.behaviors = ["pending"]
    calls = [0]
    def orderable(*_):
        calls[0] += 1
        return 0 if calls[0] == 4 else 100
    broker.orderable = orderable
    executor.enter(candidate)
    assert executor.phase == "CANCELLING"
    first_entry = broker.rows[-1]["id"]
    executor.step()
    assert first_entry in broker.cancel_calls
    assert executor.phase == "CANCELLING"
    executor.step()
    assert executor.phase == "CLOSED"


def test_flat_cannot_be_claimed_with_unsettled_order(setup):
    executor, broker, candidate, clock, row = setup(behaviors=["pending", "pending"])
    executor.enter(candidate)
    executor._finish_flat(clock[0])
    assert executor.phase == "RECOVERY_REQUIRED" and not executor.flat_verified


def test_transport_final_guard_rechecks_deadline_after_auth_delay(setup):
    executor, broker, candidate, clock, row = setup()
    class NotSent(Exception):
        outcome = "not_sent"
    original = broker.send_order
    def delayed_transport(*args):
        clock[0] += timedelta(seconds=31)
        try:
            broker.before_order_send()
        except Exception:
            raise NotSent()
        return original(*args)
    broker.send_order = delayed_transport
    executor.enter(candidate)
    assert executor.phase == "CANCELLING" and not broker.send_calls
    assert broker.before_order_send is None


def test_non_live_quote_cannot_close_real_demo_position(setup):
    executor, broker, candidate, clock, row = setup()
    executor.enter(candidate)
    executor.step(row)
    broker.simulation = False
    changed = replace(row, naver=replace(row.stock, bid=1, ask=1.002))
    executor.step(changed)
    assert executor.phase == "OPEN" and len(broker.send_calls) == 2


def _additional_limit(executor, candidate, row, widened, kind, calls):
    """퀀트 진입은 계속 유효하지만 명시적 추가 한도만 넘는 호가를 구성한다."""
    def figures(current, at):
        value = OpportunityEngine(executor.config)._trade_evaluation(candidate, current, at)
        assert value["ready"], value
        sign = 1 if candidate["direction"] == "SHORT_SPREAD" else -1
        loss = sign * (candidate["frozen_spread"]["stop_cash_spread"] - value["cash_spread"]) + value["round_trip_cost"]
        return loss, value["net_profit_if_target_reached"] / loss
    initial, changed = figures(row, row.observed_at), figures(widened, row.observed_at)
    index = 0 if kind == "max_loss" else 1
    limit = (initial[index] + changed[index]) / 2
    assert changed[0] > initial[0] and changed[1] < initial[1]

    def check(reviewed, current, at):
        assert reviewed["candidate_id"] == candidate["candidate_id"]
        assert reviewed["snapshot"] == current.to_dict()
        calls.append(current)
        loss, ratio = figures(current, at)
        return loss <= limit if kind == "max_loss" else ratio >= limit
    return check


@pytest.mark.parametrize("kind", ["max_loss", "min_reward_risk"])
def test_latest_optional_limit_after_orderable_prevents_first_order(setup, kind):
    executor, broker, candidate, clock, row = setup()
    widened = replace(row, naver=replace(row.stock, bid=round(row.stock.bid-.01, 3),
                                         ask=round(row.stock.ask+.01, 3)))
    latest, checks, calls = [row], [0], []
    executor.snapshot_provider = lambda: latest[0]
    executor.entry_risk_check = _additional_limit(executor, candidate, row, widened, kind, calls)
    def orderable(*_):
        checks[0] += 1
        if checks[0] == 3:
            latest[0] = widened
        return 100
    broker.orderable = orderable

    executor.enter(candidate)

    assert calls[0] == row and calls[-1] == widened
    assert not broker.send_calls
    executor.step(widened)
    assert executor.phase == "CLOSED" and executor.flat_verified


@pytest.mark.parametrize("kind", ["max_loss", "min_reward_risk"])
def test_optional_limit_after_first_fill_recovers_without_second_entry(setup, kind):
    executor, broker, candidate, clock, row = setup()
    widened = replace(row, naver=replace(row.stock, bid=round(row.stock.bid-.01, 3),
                                         ask=round(row.stock.ask+.01, 3)))
    latest, calls = [row], []
    executor.snapshot_provider = lambda: latest[0]
    executor.entry_risk_check = _additional_limit(executor, candidate, row, widened, kind, calls)
    original = broker.send_order
    def changed_after_fill(*args):
        ack = original(*args)
        latest[0] = broker.snapshot = widened
        return ack
    broker.send_order = changed_after_fill

    executor.enter(candidate)

    assert executor.phase == "CANCELLING"
    assert len(broker.send_calls) == 1 and calls[-1] == widened
    checks_at_entry = len(calls)
    executor.step(widened)
    assert executor.phase == "EXITING"
    assert broker.send_calls[-1] == (candidate["legs"][0]["symbol"], "BUY", candidate["legs"][0]["quantity"])
    executor.step(widened)
    assert executor.phase == "CLOSED" and broker.positions() == []
    assert len(broker.send_calls) == 2 and len(calls) == checks_at_entry


def test_optional_limit_rechecked_at_transport_after_authentication_delay(setup):
    executor, broker, candidate, clock, row = setup()
    widened = replace(row, naver=replace(row.stock, bid=round(row.stock.bid-.01, 3),
                                         ask=round(row.stock.ask+.01, 3)))
    latest, calls = [row], []
    executor.snapshot_provider = lambda: latest[0]
    executor.entry_risk_check = _additional_limit(executor, candidate, row, widened, "max_loss", calls)
    class NotSent(Exception):
        outcome = "not_sent"
    original = broker.send_order
    def delayed_transport(*args):
        latest[0] = widened
        try:
            broker.before_order_send()
        except Exception:
            raise NotSent() from None
        return original(*args)
    broker.send_order = delayed_transport

    executor.enter(candidate)

    assert executor.phase == "CANCELLING" and not broker.send_calls
    assert calls[0] == row and calls[-1] == widened
    assert broker.before_order_send is None


@pytest.mark.parametrize("result", [False, None, 1, {"allowed": True}, "error"])
def test_optional_risk_requires_explicit_true_and_errors_fail_closed(setup, result):
    executor, broker, candidate, clock, row = setup()
    def check(*_):
        if result == "error":
            raise RuntimeError("private provider exception")
        return result
    executor.entry_risk_check = check
    executor.enter(candidate)
    assert not broker.send_calls
    executor.step(row)
    assert executor.phase == "CLOSED" and executor.flat_verified


def test_optional_risk_cannot_mutate_execution_inputs_or_block_normal_exit(setup):
    executor, broker, candidate, clock, row = setup()
    calls = []
    def check(value, quote, at):
        calls.append(value["candidate_id"])
        value["legs"][0]["quantity"] = 0
        return True
    executor.entry_risk_check = check
    executor.enter(candidate)
    executor.step(row)
    assert executor.phase == "OPEN"
    assert broker.send_calls[0][2] == candidate["legs"][0]["quantity"]
    entry_checks = len(calls)
    executor.entry_risk_check = lambda *_: pytest.fail("진입 한도로 청산을 차단하면 안 됩니다.")
    executor.force_exit()
    executor.step(row)
    assert executor.phase == "CLOSED" and len(broker.send_calls) == 4
    assert len(calls) == entry_checks
