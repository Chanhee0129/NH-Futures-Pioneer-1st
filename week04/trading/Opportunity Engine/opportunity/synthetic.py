"""반복 가능한 가상 시세. 시장 실측치나 NAVER의 실제 베타가 아니다."""
from __future__ import annotations

from datetime import datetime, timedelta
import math

from .models import EngineConfig, Instrument, KST, MarketLeg, PairSnapshot


def demo_config() -> EngineConfig:
    return EngineConfig(
        naver=Instrument("SYN_NAVER", "가상 NAVER", 10.0, 100.0, 100.0, 30),
        index=Instrument("SYN_MINI_K200", "가상 지수", 50000.0, 0.02, 1000.0, 5),
    )


def _round_tick(value: float, tick: float) -> float:
    return round(round(value / tick) * tick, 8)


def demo_snapshots(count: int = 200) -> list[PairSnapshot]:
    """지수 요인과 잔차 진동, 두 방향의 일시적 괴리를 합성한다."""
    config = demo_config()
    start = datetime(2026, 11, 9, 9, 0, tzinfo=KST)
    result = []
    for i in range(count):
        market = 0.004 * math.sin(i * 0.73) + 0.003 * math.cos(i * 0.47) + 0.00002 * i
        residual = 0.0025 * math.sin(i * 0.21) + 0.0005 * math.cos(i * 0.41)
        for center, direction, amplitude in ((83, 1, 0.008), (143, -1, 0.005)):
            distance = abs(i - center)
            if distance <= 5:
                residual += direction * amplitude * (1 - distance / 6)
        end = start + timedelta(minutes=i)
        observed = end + timedelta(seconds=1)
        naver_price = _round_tick(250000 * (1 + 1.2 * market + residual), 100)
        index_price = _round_tick(300 * (1 + market), 0.02)
        def leg(instrument, price):
            return MarketLeg(
                symbol=instrument.symbol, bar_end=end, close=price, volume=100 + i % 17,
                bid=_round_tick(price - instrument.tick_size, instrument.tick_size),
                ask=_round_tick(price + instrument.tick_size, instrument.tick_size),
                bid_qty=50, ask_qty=50, quote_time=observed,
            )
        result.append(PairSnapshot(observed, "synthetic", "deterministic_fixture_v1",
                                   leg(config.naver, naver_price), leg(config.index, index_price)))
    return result
