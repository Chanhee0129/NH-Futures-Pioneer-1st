"""승인 대기 중 가격이 바뀌어도 메인 연결기가 두 레그를 주문하는지 검증한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from math import ceil, floor
from pathlib import Path
import sys
import threading
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.decision_providers import MockDecisionProvider
from opportunity.engine import OpportunityEngine
from opportunity.execution_rehearsal import RehearsalBroker
from opportunity.pipeline_commands import PipelineSession
from tests.helpers import config, shock, warm_engine


class Recorder:
    def __init__(self, directory):
        self.directory = directory
        self.rows = []

    def emit(self, name, value):
        self.rows.append((name, deepcopy(value)))


class DelayedApproval(MockDecisionProvider):
    def __init__(self, clock):
        super().__init__(clock=clock)
        self.entered = threading.Event()
        self.release = threading.Event()
        self.risk_checks = 0

    def review(self, request):
        self.entered.set()
        if not self.release.wait(3):
            raise AssertionError("시험 승인 응답 대기 초과")
        return super().review(request)

    def recheck_risk(self, *_):
        self.risk_checks += 1
        raise AssertionError("최종 승인 뒤 전략을 다시 검사함")


@pytest.mark.parametrize("price_move", ["beyond_stop", "below_entry"])
def test_main_pipeline_orders_after_final_approval_without_repeating_strategy_checks(
        tmp_path, monkeypatch, price_move):
    def external_call_forbidden(*args, **kwargs):
        raise AssertionError("외부 접속 금지")

    monkeypatch.setattr("urllib.request.OpenerDirector.open", external_call_forbidden)
    monkeypatch.setattr("socket.create_connection", external_call_forbidden)
    cfg = config(cost_filter_enabled=False, slippage_ticks=100000)
    engine = OpportunityEngine(cfg)
    history, _ = warm_engine(engine)
    row = shock(history)
    current = [row.observed_at]
    provider = DelayedApproval(lambda: current[0])
    recorder = Recorder(tmp_path)
    broker = RehearsalBroker()
    session = PipelineSession(cfg, engine, broker, provider, recorder, base=tmp_path,
                              mode="rehearsal", clock=lambda: current[0])
    session.start()
    try:
        session.capture({"type": "snapshot", "snapshot": row.to_dict()})
        event = engine.update(row)
        assert event["status"] == "candidate", event
        candidate = event["candidate"]
        assert candidate["trade_estimate"]["net_profit_if_target_reached"] < 0
        session.capture({"type": "engine", "result": event})
        assert provider.entered.wait(1)

        # LLM 대기 19초를 시계와 호가로 재현한다. 분봉 종가는 바꾸지 않는다.
        current[0] += timedelta(seconds=19)
        frozen = candidate["frozen_spread"]
        target_z = cfg.stop_z + 1 if price_move == "beyond_stop" else cfg.entry_z / 2
        index_mid = (row.index.bid + row.index.ask) / 2
        stock_mid = frozen["reference_naver"] * (
            1 + frozen["mean"] + target_z * frozen["std"]
            + frozen["beta"] * (index_mid / frozen["reference_index"] - 1)
        )
        latest = replace(row, observed_at=current[0],
                         naver=replace(row.stock, bid=(floor(stock_mid * 1000) - 1) / 1000,
                                       ask=(ceil(stock_mid * 1000) + 1) / 1000,
                                       quote_time=current[0]),
                         index=replace(row.index, quote_time=current[0]))
        assert engine.refresh_quotes(latest)["status"] == "quote_refreshed"
        session.capture({"type": "snapshot", "snapshot": latest.to_dict()})
        estimate = engine._trade_evaluation(candidate, latest, current[0])
        assert estimate["ready"] is True
        assert estimate["z_score"] == pytest.approx(target_z, abs=0.003)

        # 계좌 조회가 후보 TTL을 넘겨도 이미 승인된 두 레그를 중간에 막지 않는다.
        positions = broker.positions
        account_checked = []

        def account_query():
            if not account_checked:
                account_checked.append(True)
                current[0] += timedelta(seconds=20)
            return positions()

        broker.positions = account_query
        monkeypatch.setattr(OpportunityEngine, "_trade_evaluation", external_call_forbidden)
        provider.release.set()
        deadline = time.monotonic() + 2
        while broker.orders_sent < 2 and time.monotonic() < deadline:
            session.poll()
            time.sleep(0.001)
        session.poll()

        assert broker.orders_sent == 2, session.summary()
        assert provider.risk_checks == 0
        assert session.summary()["approval_is_final"] is True
        assert session.summary()["decision_flow"]["approvals_submitted"] == 1
        intents = [v for _, v in recorder.rows if v.get("event") == "order_intent"]
        assert len(intents) == 2
        assert all(v["intent"]["scope"] == "entry" for v in intents)
        assert [(v["intent"]["symbol"], v["intent"]["side"], v["intent"]["quantity"])
                for v in intents] == [(leg["symbol"], leg["side"], leg["quantity"])
                                      for leg in candidate["legs"]]
    finally:
        provider.release.set()
        session.close()
