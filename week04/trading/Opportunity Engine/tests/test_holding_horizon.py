"""최대 보유 시간과 당일 청산 시각의 관계를 외부 호출 없이 검사한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from llm_bridge.market_context import MarketCardBuilder, MarketContextBuilder, review_context
from llm_bridge.risk import CashSpreadRiskPolicy, cash_spread_guard
from opportunity.engine import OpportunityEngine
from opportunity.execution import PairExecutor
from opportunity.execution_rehearsal import RehearsalBroker
from opportunity.llm_runtime_context import build_runtime_risk
from opportunity.models import KST
from tests.helpers import config, history, shock
from week04.trading.llm_decision.decision_schema import Instrument


def _pair_at(hour, minute):
    """검사용 가격은 유지하고 거래 시각·메타데이터만 일관되게 구성한다."""
    base = config(max_holding_seconds=3600)
    cfg = replace(base,
        naver=replace(base.stock, name='NAVER 주식선물', underlying_name='NAVER',
                      contract_month='2026-11', expiry_date='2026-11-12'),
        index=replace(base.index, name='미니코스피200 선물',
                      contract_month='2026-11', expiry_date='2026-11-12'))
    rows = history()
    current = shock(rows)
    at = datetime(2026, 11, 9, hour, minute, 1, tzinfo=KST)
    shift = at - current.observed_at

    def shifted(row):
        return replace(row, observed_at=row.observed_at + shift,
            data_kind='live_market', source='NH_DOMESTIC_DEMO_WS',
            naver=replace(row.stock, bar_end=row.stock.bar_end + shift,
                          quote_time=row.stock.quote_time + shift),
            index=replace(row.index, bar_end=row.index.bar_end + shift,
                          quote_time=row.index.quote_time + shift))

    engine = OpportunityEngine(cfg)
    for row in map(shifted, rows):
        engine.update(row)
    current = shifted(current)
    event = engine.update(current)
    return cfg, engine, current, event


@pytest.mark.parametrize('hour,minute,expected', [(14, 0, 3600), (14, 45, 2699), (14, 59, 1859)])
def test_native_candidate_uses_shorter_of_sixty_minutes_and_day_end(hour, minute, expected):
    cfg, engine, row, event = _pair_at(hour, minute)
    assert event['status'] == 'candidate', event
    candidate = event['candidate']
    policy = build_runtime_risk(cfg, candidate, row.observed_at)
    result = cash_spread_guard(candidate, cfg, row, row.observed_at, policy, 'SHADOW')
    assert result.allowed, result.reasons
    card = MarketCardBuilder().build(candidate, engine.history, cfg)
    assert card.holding_horizon_seconds == expected
    assert card.historical_reversion.horizon_seconds == expected
    assert MarketContextBuilder().build(candidate, engine.history)['holding_horizon_upper_bound_seconds'] == expected
    assert review_context(candidate).expected_holding_seconds == expected
    assert candidate['risk_plan']['max_holding_seconds'] == 3600


def test_entry_cutoff_still_blocks_new_candidate_at_fifteen():
    _, _, _, event = _pair_at(15, 0)
    assert event['status'] == 'blocked'
    assert event['reason'] == 'outside_entry_window'


def test_manual_verified_policy_keeps_its_full_horizon_session_checks():
    cfg, _, row, event = _pair_at(14, 45)
    at = row.observed_at
    instruments = [Instrument(role=role, contract_code=leg.symbol,
        product_name=leg.name, contract_month='202611', expiry_date='2026-11-12',
        multiplier=leg.multiplier, tick_size=leg.tick_size, verified_at=at,
        master_reference='fixture://master', session_reference='fixture://session',
        session_open=at.replace(hour=9, minute=0, second=0),
        entry_cutoff=at.replace(hour=15, minute=0, second=0),
        force_flat_at=at.replace(hour=15, minute=30, second=0),
        session_close=at.replace(hour=15, minute=45, second=0), synthetic=False)
        for role, leg in [('NAVER', cfg.stock), ('INDEX', cfg.index)]]
    policy = CashSpreadRiskPolicy(max_position_loss_krw=1_000_000, min_reward_risk=.1,
        instruments=instruments, cost_verified_at=at, cost_reference='fixture://fees')
    result = cash_spread_guard(event['candidate'], cfg, row, at, policy, 'SHADOW')
    assert not result.allowed
    assert {'HOLDING_EXCEEDS_DAY', 'HOLDING_EXCEEDS_VERIFIED_SESSION'} <= set(result.reasons)


def _open_executor(tmp_path, hour, minute):
    cfg, _, row, event = _pair_at(hour, minute)
    assert event['status'] == 'candidate', event
    clock = [row.observed_at]
    broker = RehearsalBroker()
    broker.set_snapshot(row)
    executor = PairExecutor(cfg, broker, tmp_path/'execution.jsonl',
                            lock_path=tmp_path/'execution.lock', now=lambda: clock[0])
    executor.enter(deepcopy(event['candidate']))
    executor.step(row)
    assert executor.phase == 'OPEN'
    return executor, broker, clock, row


def test_actual_executor_does_not_time_exit_at_thirty_minutes_but_does_at_sixty(tmp_path):
    executor, broker, clock, row = _open_executor(tmp_path, 10, 0)
    opened = executor.opened_at
    try:
        for elapsed in (1800, 3599):
            clock[0] = opened + timedelta(seconds=elapsed)
            executor.step()
            assert executor.phase == 'OPEN'
            assert broker.orders_sent == 2
        clock[0] = opened + timedelta(seconds=3600)
        executor.step()
        assert executor.phase == 'EXITING'
        assert executor.exit_reason == 'max_holding_time'
        executor.step()
        assert executor.phase == 'CLOSED' and executor.flat_verified
        assert broker.orders_sent == 4 and broker.positions() == []
    finally:
        executor.close()


def test_actual_executor_flattens_at_fifteen_thirty_before_sixty_minutes(tmp_path):
    executor, broker, clock, row = _open_executor(tmp_path, 14, 45)
    try:
        clock[0] = row.observed_at.replace(hour=15, minute=29, second=59)
        executor.step()
        assert executor.phase == 'OPEN'
        clock[0] = row.observed_at.replace(hour=15, minute=30, second=0)
        executor.step()
        assert executor.phase == 'EXITING' and executor.exit_reason == 'session_flatten'
        assert (clock[0] - executor.opened_at).total_seconds() < 3600
        executor.step()
        assert executor.phase == 'CLOSED' and executor.flat_verified
        assert broker.orders_sent == 4 and broker.positions() == []
    finally:
        executor.close()
