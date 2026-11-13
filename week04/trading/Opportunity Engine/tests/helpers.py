"""실제 시장과 무관한, 재현 가능한 테스트 자료."""
from dataclasses import replace
from datetime import datetime, timedelta
from math import cos, sin, floor, ceil
from opportunity.models import EngineConfig, Instrument, KST, MarketLeg, PairSnapshot


START = datetime(2026, 11, 9, 9, 1, tzinfo=KST)


def config(**changes):
    cfg = EngineConfig(
        naver=Instrument("TEST_NAVER", "가상 주식선물", 10.0, 0.001, 0.01, 30),
        index=Instrument("TEST_INDEX", "가상 지수선물", 100.0, 0.001, 0.01, 30),
        beta_window=20, baseline_window=20, entry_z=2.0, exit_z=0.5,
        rearm_z=1.0, stop_z=10.0, max_gross_notional=1000000.0,
        max_hedge_error=0.15, slippage_ticks=0.0,
    )
    return replace(cfg, **changes)


def snapshot(minute, naver_price, index_price, *, start=START, source="unit_test"):
    bar_end = start + timedelta(minutes=minute)
    now = bar_end + timedelta(seconds=1)

    def leg(symbol, price):
        return MarketLeg(
            symbol=symbol, bar_end=bar_end, close=price, volume=100,
            bid=(floor(price * 1000) - 1) / 1000,
            ask=(ceil(price * 1000) + 1) / 1000,
            bid_qty=100, ask_qty=100, quote_time=now,
        )

    return PairSnapshot(now, "synthetic", source,
                        leg("TEST_NAVER", naver_price), leg("TEST_INDEX", index_price))


def history(count=35, *, beta=1.2, noise=0.001):
    market = 100.0
    result = []
    for minute in range(count):
        market *= 1 + 0.002 * sin(minute * 1.7) + 0.001 * cos(minute * 0.3)
        stock = 1000 * (1 + beta * (market / 100 - 1) + noise * sin(minute * 0.7))
        result.append(snapshot(minute, stock, market))
    return result


def shock(rows, *, direction=1, amplitude=0.005):
    previous = rows[-1]
    minute = int((previous.naver.bar_end - START).total_seconds() / 60) + 1
    index_price = previous.index.close
    stock = 1000 * (1 + 1.2 * (index_price / 100 - 1) + direction * amplitude)
    return snapshot(minute, stock, index_price)


def warm_engine(engine, rows=None):
    rows = history() if rows is None else rows
    outputs = [engine.update(row) for row in rows]
    return rows, outputs
