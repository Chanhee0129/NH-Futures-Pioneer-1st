"""비용 필터 설정이 LLM 전후 검사까지 전달되는지 외부 호출 없이 확인한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from math import ceil, floor
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from llm_bridge.risk import CashSpreadRiskPolicy, cash_spread_guard
from opportunity.engine import OpportunityEngine
from opportunity.llm_runtime_context import build_runtime_risk
from tests.helpers import config, shock, warm_engine


def pair(*, enabled=False, expensive=True, direction=1):
    cfg = config(cost_filter_enabled=enabled)
    cfg = replace(cfg, naver=replace(cfg.stock, name='NAVER 주식선물', underlying_name='NAVER'))
    if expensive:
        cfg = replace(cfg, naver=replace(cfg.stock, fee_per_contract=10_000))
    engine = OpportunityEngine(cfg)
    rows, _ = warm_engine(engine)
    row = shock(rows, direction=direction)
    event = engine.update(row)
    assert event['status'] == 'candidate', event
    return cfg, event['candidate'], row


@pytest.mark.parametrize('direction', [1, -1])
@pytest.mark.parametrize('approval_delay', [0, 1], ids=['before_review', 'after_approval'])
@pytest.mark.parametrize('minimum_ratio', [None, 1_000_000])
def test_disabled_native_filter_allows_negative_net_and_keeps_estimates(
        direction, approval_delay, minimum_ratio):
    cfg, candidate, row = pair(direction=direction)
    settings = {} if minimum_ratio is None else {'WEEK04_MIN_REWARD_RISK': minimum_ratio}
    policy = build_runtime_risk(cfg, candidate, row.observed_at, settings)
    before = deepcopy(candidate)
    result = cash_spread_guard(candidate, cfg, row,
                              row.observed_at + timedelta(seconds=approval_delay), policy, 'MOCK')
    assert result.allowed, result.reasons
    assert result.target_net_pnl_krw < 0
    assert result.target_net_pnl_krw == pytest.approx(candidate['trade_estimate']['net_profit_if_target_reached'])
    assert result.round_trip_cost_krw == pytest.approx(candidate['trade_estimate']['round_trip_cost'])
    assert result.stop_loss_krw > 0
    assert result.reward_risk < 0
    assert candidate == before


@pytest.mark.parametrize('enabled', [True, False])
def test_native_minimum_ratio_obeys_cost_switch_even_with_positive_net(enabled):
    cfg, candidate, row = pair(enabled=enabled, expensive=False)
    policy = build_runtime_risk(cfg, candidate, row.observed_at,
                                {'WEEK04_MIN_REWARD_RISK': 1_000_000})
    result = cash_spread_guard(candidate, cfg, row, row.observed_at, policy, 'MOCK')
    assert result.target_net_pnl_krw > 0
    assert result.allowed is (not enabled)
    assert ('INVALID_NET_REWARD_RISK' in result.reasons) is enabled


def test_disabled_native_filter_preserves_explicit_maximum_loss():
    cfg, candidate, row = pair()
    policy = build_runtime_risk(cfg, candidate, row.observed_at,
                                {'WEEK04_MAX_POSITION_LOSS_KRW': 1})
    result = cash_spread_guard(candidate, cfg, row, row.observed_at, policy, 'MOCK')
    assert not result.allowed
    assert result.reasons == ['POSITION_LOSS_LIMIT']


@pytest.mark.parametrize('direction', [1, -1])
def test_disabled_native_filter_keeps_stop_estimate_without_using_it_as_an_entry_gate(direction):
    cfg, candidate, row = pair(direction=direction, expensive=False)
    policy = build_runtime_risk(cfg, candidate, row.observed_at)
    original_plan = deepcopy(candidate['frozen_spread'])
    now = row.observed_at + timedelta(seconds=1)
    frozen = candidate['frozen_spread']
    index_mid = (row.index.bid + row.index.ask) / 2
    residual = frozen['mean'] + direction * (cfg.stop_z + 2) * frozen['std']
    stock_mid = frozen['reference_naver'] * (
        1 + residual + frozen['beta'] * (index_mid / frozen['reference_index'] - 1))
    moved = replace(row, observed_at=now,
                    naver=replace(row.stock, bid=(floor(stock_mid * 1000) - 1) / 1000,
                                  ask=(ceil(stock_mid * 1000) + 1) / 1000, quote_time=now),
                    index=replace(row.index, quote_time=now))
    result = cash_spread_guard(candidate, cfg, moved, now, policy, 'MOCK')
    assert result.allowed, result.reasons
    assert result.stop_loss_krw < 0
    assert 'INVALID_NET_REWARD_RISK' not in result.reasons
    assert candidate['frozen_spread'] == original_plan


@pytest.mark.parametrize('problem', ['stale_quote', 'insufficient_depth', 'expired_candidate'])
def test_disabled_native_filter_preserves_market_and_time_checks(problem):
    cfg, candidate, row = pair()
    policy = build_runtime_risk(cfg, candidate, row.observed_at)
    now = row.observed_at
    if problem == 'stale_quote':
        now += timedelta(seconds=6)
        expected = 'STALE_OR_FUTURE_QUOTE'
    elif problem == 'insufficient_depth':
        row = replace(row, naver=replace(row.stock, bid_qty=0, ask_qty=0))
        expected = 'INSUFFICIENT_DEPTH'
    else:
        now += timedelta(seconds=cfg.candidate_ttl_seconds)
        expected = 'CANDIDATE_EXPIRED_OR_FUTURE'
    result = cash_spread_guard(candidate, cfg, row, now, policy, 'MOCK')
    assert not result.allowed
    assert expected in result.reasons
    assert 'INVALID_NET_REWARD_RISK' not in result.reasons


def test_manual_verified_policy_keeps_explicit_economics_when_native_filter_is_disabled():
    cfg, candidate, row = pair()
    policy = CashSpreadRiskPolicy(max_position_loss_krw=1_000_000_000, min_reward_risk=.1)
    result = cash_spread_guard(candidate, cfg, row, row.observed_at, policy, 'MOCK')
    assert not result.allowed
    assert result.target_net_pnl_krw < 0
    assert result.reasons == ['INVALID_NET_REWARD_RISK']
