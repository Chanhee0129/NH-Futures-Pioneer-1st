"""시험 설정. 임계값은 검증되지 않은 개발용 값이며 수익성 근거가 아니다(EXPLORATORY_UNVALIDATED)."""
from __future__ import annotations

from dataclasses import dataclass, asdict

MAX_NOTIONAL_KRW = 100_000_000

# 12월물 후보. 코드·승수·틱은 사전점검(product-detail/price)에서 실제 값으로 다시 확인한다.
CANDIDATES = {
    "mini_kospi200": {"symbol": "A056C000", "name": "미니코스피200 F 202612", "multiplier": 50_000.0,
                      "tick_size": 0.02, "fee_rate": 1.45e-05},
    "kosdaq150": {"symbol": "A066C000", "name": "코스닥150 F 202612", "multiplier": 10_000.0,
                  "tick_size": 0.1, "fee_rate": 1.45e-05},
    "samsung": {"symbol": "A116C000", "name": "삼성전자 주식선물 202612", "multiplier": 10.0,
                "tick_size": 100.0, "fee_rate": 8.5e-05},
}


@dataclass
class StrategyConfig:
    symbol: str = "A056C000"
    name: str = "미니코스피200 F 202612"
    multiplier: float = 50_000.0
    tick_size: float = 0.02
    fee_rate: float = 1.45e-05          # 계좌 실제 요율 미검증(공개 HTS 요율)
    # 신호(검증되지 않은 시험 설정)
    lookback_bars: int = 3
    entry_threshold: float = 0.30
    min_snapshots_per_bar: int = 5
    # 위험
    max_contracts: int = 1
    max_notional_krw: float = MAX_NOTIONAL_KRW
    max_hold_seconds: int = 600
    stop_loss_ticks: int = 8            # 진입가 대비 불리한 방향 8틱(미니 1틱=1,000원)
    max_spread_ticks: int = 2
    max_quote_age_seconds: float = 3.0
    max_entries_per_day: int = 6
    max_daily_loss_krw: float = 150_000
    cooldown_seconds: int = 120
    stream_down_flatten_seconds: float = 30.0
    fill_confirm_seconds: float = 15.0
    # 시간(KST). 기본값은 2026-11-19 수능일 지수선물 09:45~16:45(종가단일가 16:35~) 기준
    order_window_start: str = "09:46"
    order_window_end: str = "16:33"
    entry_start: str = "10:00"
    entry_cutoff: str = "16:00"
    flatten_time: str = "16:20"
    # LLM
    llm_model: str = "claude-sonnet-5-5"
    llm_timeout_seconds: float = 45.0
    llm_effort: str = "low"
    validation_status: str = "EXPLORATORY_UNVALIDATED"

    def to_dict(self):
        return asdict(self)

    @property
    def tick_value(self):
        return self.tick_size * self.multiplier
