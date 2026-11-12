"""외부 연결 없이 기존 포지션만 복구하고 청산하는 전체 연결을 확인한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from math import floor, ceil
from types import SimpleNamespace
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity import execution_runtime
from opportunity.execution_rehearsal import RehearsalBroker
from opportunity.resume_commands import ResumeSession
from tests.helpers import config, shock, warm_engine
from opportunity.engine import OpportunityEngine


class Recorder:
    def __init__(self, path):
        self.directory, self.events = path, []

    def emit(self, name, row):
        self.events.append((name, deepcopy(row)))


def wait_for(predicate):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.001)
    assert predicate()


def context_and_broker(tmp_path):
    cfg = config()
    cfg = replace(cfg, naver=replace(cfg.stock, contract_month="2026-12", expiry_date="2026-12-10"),
                  index=replace(cfg.index, contract_month="2026-12", expiry_date="2026-12-10"))
    engine = OpportunityEngine(cfg)
    from tests.helpers import history
    rows = [replace(r, data_kind="live_market", source="NH_DOMESTIC_DEMO_WS") for r in history()]
    warm_engine(engine, rows)
    row = replace(shock(rows), data_kind="live_market", source="NH_DOMESTIC_DEMO_WS")
    candidate = engine.update(row)["candidate"]
    candidate["reviewed_at"] = row.observed_at.isoformat()
    candidate["llm_decision"] = {
        "decision": "ENTER", "candidate_id": candidate["candidate_id"], "decision_id": "test-approval",
        "model_version": "mock:resume", "synthetic": True, "valid_until": candidate["expires_at"],
    }
    broker = RehearsalBroker()
    broker.set_snapshot(row)
    orders = []
    for leg in candidate["legs"]:
        ack = broker.send_order(leg["symbol"], leg["side"], leg["quantity"])
        orders.append({"id": ack["id"], "symbol": leg["symbol"], "side": leg["side"],
                       "quantity": leg["quantity"], "scope": "entry", "filled": leg["quantity"],
                       "remaining": 0, "cancelled": 0, "observed": True,
                       "cancel_sent": False, "verified_price": None})
    state = {"phase": "RECOVERY_REQUIRED", "reason": "account_reconciliation_failed",
             "candidate_id": candidate["candidate_id"], "orders_sent": 2,
             "order_attempts": 2, "cancel_attempts": 0, "orders": orders}
    broker.orders_sent = 0  # 기존 주문은 계좌에 남고, 복구 실행의 전송 횟수는 0부터 시작한다.
    return {"config": cfg, "candidate": candidate, "state": state,
            "opened_at": row.observed_at, "source_directory": tmp_path / "original",
            "journal_path": tmp_path / "state.jsonl"}, broker, row


@pytest.mark.parametrize("holding_expired", [False, True])
def test_resume_session_never_reenters_and_preserves_original_exit_deadline(
        tmp_path, monkeypatch, holding_expired):
    monkeypatch.setattr("urllib.request.OpenerDirector.open",
                        lambda *a, **kw: pytest.fail("외부 요청 금지"))
    context, broker, row = context_and_broker(tmp_path)
    elapsed = context["config"].max_holding_seconds + 1 if holding_expired else 120
    current = [row.observed_at + timedelta(seconds=elapsed)]
    ticks = [0.0]
    monkeypatch.setattr(execution_runtime, "time", SimpleNamespace(monotonic=lambda: ticks[0]))
    recorder = Recorder(tmp_path)
    session = ResumeSession(context, broker, recorder, clock=lambda: current[0],
                            lock_path=tmp_path / "account.lock")
    try:
        assert broker.orders_sent == 0
        assert session.executor.opened_at == row.observed_at
        assert session.executor.latest is None
        session.start()
        wait_for(lambda: session.executor.resume_verified)
        if holding_expired:
            wait_for(lambda: broker.orders_sent == 2)
            assert session.executor.exit_reason == "max_holding_time"
        else:
            assert broker.orders_sent == 0
            frozen = context["candidate"]["frozen_spread"]
            legs = context["candidate"]["legs"]
            # SHORT_SPREAD의 목표 청산 현금 스프레드 아래로 현재 호가만 이동시킨다.
            index_mid = row.index.close
            stock_mid = (frozen["target_cash_spread"] - 10 +
                         legs[1]["quantity"] * context["config"].index.multiplier * index_mid) / (
                             legs[0]["quantity"] * context["config"].stock.multiplier)
            ticks[0] = 6
            for quote, mid in [(row.stock, stock_mid), (row.index, index_mid)]:
                message = {"header": {"action_code": "KB", "action_sym": quote.symbol},
                           "body": {"sym": quote.symbol, "exch_tm": current[0].strftime("%H%M%S"),
                                    "bid_pric_1": str((floor(mid * 1000) - 1) / 1000),
                                    "ask_pric_1": str((ceil(mid * 1000) + 1) / 1000),
                                    "bid_qty_1": "100", "ask_qty_1": "100"}}
                session.on_message(message, current[0])
            wait_for(lambda: broker.orders_sent == 2)
        def finish_after_account_polls():
            # 작업자가 다음 조회 시각을 예약한 뒤에도 가상 시간이 진행되게 한다.
            # 한 번만 시간을 옮기면 스레드 실행 순서에 따라 조회 대기가 남는다.
            ticks[0] += 6
            session.execution._wake.set()
            return session.execution.summary().get("worker_finished")

        wait_for(finish_after_account_polls)
        session.poll(finish=False)
        state = session.execution.summary()
        assert state["phase"] == "CLOSED" and state["flat_verified"] is True
        assert session.execution.summary()["candidate_attempts"] == 0
        assert broker.positions() == []
        assert broker.orders_sent == 2  # 기존 진입 두 건을 다시 보내지 않고 청산 두 건만 전송한다.
        assert all(order["scope"] == "exit" for order in state["orders"][2:])
    finally:
        session.execution.request_stop("test_cleanup")
        deadline = time.monotonic() + 2
        while not session.execution.summary().get("worker_finished") and time.monotonic() < deadline:
            ticks[0] += 6
            session.execution._wake.set()
            session.poll(finish=False)
            time.sleep(.001)
        session.close()
