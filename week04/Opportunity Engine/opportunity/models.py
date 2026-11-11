"""수집기와 엔진 사이의 공통 입력 형식. 가격은 통화 단위, 수량은 계약 수."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from datetime import date, datetime, timezone, timedelta, time
import math
from typing import Any

KST = timezone(timedelta(hours=9))


def parse_time(value: str | datetime) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if not isinstance(result, datetime) or result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("시각에는 시간대가 필요합니다. 예: 2026-11-09T09:01:00+09:00")
    return result.astimezone(KST)


def finite(value: Any, name: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name}: 숫자가 필요합니다.")
    value = float(value)
    if not math.isfinite(value) or (positive and value <= 0):
        raise ValueError(f"{name}: 유효한 {'양수' if positive else '유한수'}가 필요합니다.")
    return value


def strict_keys(data: dict, cls: type) -> dict:
    if not isinstance(data, dict):
        raise ValueError(f"{cls.__name__}: 객체가 필요합니다.")
    extra = set(data) - {f.name for f in fields(cls)}
    if extra:
        raise ValueError(f"{cls.__name__}: 알 수 없는 항목 {sorted(extra)}")
    return data


@dataclass(frozen=True)
class Instrument:
    symbol: str
    name: str
    multiplier: float | None = None
    tick_size: float | None = None
    fee_per_contract: float | None = None
    max_contracts: int = 30
    contract_month: str | None = None
    expiry_date: str | None = None
    underlying_name: str | None = None
    tick_rule: str | None = None
    fee_rate: float | None = None
    fee_source: str | None = None

    def __post_init__(self):
        if not isinstance(self.symbol, str) or not self.symbol.strip() or not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("종목코드와 이름이 필요합니다.")
        for key in ("multiplier", "tick_size", "fee_per_contract"):
            value = getattr(self, key)
            if value is not None:
                finite(value, key, positive=key != "fee_per_contract")
                if value < 0:
                    raise ValueError(f"{key}: 음수 불가")
        if self.fee_rate is not None:
            if not 0 <= finite(self.fee_rate, "fee_rate") < 1:
                raise ValueError("fee_rate: 0 이상 1 미만의 소수 요율이 필요합니다.")
            if self.fee_per_contract is not None:
                raise ValueError("정액 수수료와 정률 수수료를 동시에 지정할 수 없습니다.")
        if self.fee_source is not None and (not isinstance(self.fee_source, str) or not self.fee_source.strip()):
            raise ValueError("fee_source: 수수료 근거가 필요합니다.")
        if type(self.max_contracts) is not int or not 1 <= self.max_contracts <= 10000:
            raise ValueError("max_contracts: 1~10000의 정수 필요")
        if self.contract_month is not None:
            if not isinstance(self.contract_month, str) or len(self.contract_month) != 7:
                raise ValueError("contract_month: YYYY-MM 형식 필요")
            date.fromisoformat(self.contract_month + "-01")
        if self.expiry_date is not None:
            if not isinstance(self.expiry_date, str):
                raise ValueError("expiry_date: YYYY-MM-DD 형식 필요")
            object.__setattr__(self, "expiry_date", date.fromisoformat(self.expiry_date).isoformat())
        if self.underlying_name is not None and (not isinstance(self.underlying_name, str) or not self.underlying_name.strip()):
            raise ValueError("underlying_name: 비어 있지 않은 회사명이 필요합니다.")
        if self.tick_rule not in {None, "krx_stock_futures"}:
            raise ValueError("알 수 없는 호가 단위 규칙입니다.")

    def tick_at(self, price: float) -> float | None:
        """주식선물의 가격대별 호가 단위. 지수선물은 설정의 고정 단위 사용."""
        finite(price, "price", positive=True)
        if self.tick_rule != "krx_stock_futures":
            return self.tick_size
        for ceiling, tick in ((2000, 1), (5000, 5), (20000, 10), (50000, 50),
                              (200000, 100), (500000, 500)):
            if price < ceiling:
                return float(tick)
        return 1000.0

    def fee_at(self, price: float) -> float | None:
        """편도 1계약 예상 수수료. 계좌의 실제 부과액과는 구분한다."""
        finite(price, "price", positive=True)
        if self.fee_rate is not None:
            if self.multiplier is None:
                return None
            return finite(price * self.multiplier * self.fee_rate, "estimated_fee")
        return self.fee_per_contract

    @classmethod
    def from_dict(cls, data):
        return cls(**strict_keys(data, cls))


@dataclass(frozen=True)
class EngineConfig:
    naver: Instrument
    index: Instrument
    beta_window: int = 60
    baseline_window: int = 60
    bar_seconds: int = 60
    min_r_squared: float = 0.05
    entry_z: float = 2.0
    exit_z: float = 0.5
    stop_z: float = 3.5
    rearm_z: float = 1.0
    max_gross_notional: float = 100000000.0
    max_hedge_error: float = 0.05
    slippage_ticks: float = 1.0
    cost_buffer: float = 1.5
    cost_filter_enabled: bool = True
    candidate_ttl_seconds: int = 30
    cooldown_seconds: int = 60
    max_holding_seconds: int = 3600
    max_quote_age_seconds: float = 5.0
    max_quote_skew_seconds: float = 2.0
    max_bar_age_seconds: float = 90.0
    # 웹소켓 체결·호가의 거래소 시각 대비 허용 수신 지연. 2026-11-11 DEMO 피드는 정상
    # 체결이 2~3초 늦게 도착해 기본 2초에서는 분봉이 매번 초기화됐다. 기본값은 유지한다.
    max_stream_delay_seconds: float = 2.0
    entry_start: str = "09:00"
    entry_cutoff: str = "15:00"
    flatten_time: str = "15:30"
    beta_calibration: dict | None = None
    daily_beta_window: int | None = None

    @property
    def stock(self) -> Instrument:
        """naver는 이전 기록·LLM과의 호환을 위한 내부 주식 레그 이름이다."""
        return self.naver

    def __post_init__(self):
        if self.beta_calibration is not None and not isinstance(self.beta_calibration, dict):
            raise ValueError("beta_calibration은 일봉 보정 객체 또는 null이어야 합니다.")
        if self.daily_beta_window is not None and (type(self.daily_beta_window) is not int or
                                                   not 3 <= self.daily_beta_window <= 250):
            raise ValueError("daily_beta_window: 3~250개 일별 수익률 또는 null 필요")
        if not isinstance(self.naver, Instrument) or not isinstance(self.index, Instrument):
            raise ValueError("두 종목 설정이 필요합니다.")
        if self.naver.symbol == self.index.symbol:
            raise ValueError("두 종목코드는 달라야 합니다.")
        for key in ("beta_window", "baseline_window", "bar_seconds", "candidate_ttl_seconds", "max_holding_seconds"):
            if type(getattr(self, key)) is not int or getattr(self, key) <= 0:
                raise ValueError(f"{key}: 양의 정수 필요")
        if min(self.beta_window, self.baseline_window) < 3:
            raise ValueError("통계 구간은 최소 3개 표본이 필요합니다.")
        if type(self.cooldown_seconds) is not int or self.cooldown_seconds < 0:
            raise ValueError("cooldown_seconds: 0 이상의 정수 필요")
        if type(self.cost_filter_enabled) is not bool:
            raise ValueError("cost_filter_enabled: true 또는 false 필요")
        for key in ("min_r_squared", "entry_z", "exit_z", "stop_z", "rearm_z", "max_gross_notional", "max_hedge_error", "slippage_ticks", "cost_buffer", "max_quote_age_seconds", "max_quote_skew_seconds", "max_bar_age_seconds"):
            finite(getattr(self, key), key)
        if not 0 <= self.exit_z < self.rearm_z < self.entry_z < self.stop_z:
            raise ValueError("0 ≤ 목표 < 재준비 < 진입 < 손절 z 순서가 필요합니다.")
        if not 0 <= self.min_r_squared <= 1 or not 0 <= self.max_hedge_error < 1:
            raise ValueError("설명력 또는 헤지 오차 범위 오류")
        if self.max_gross_notional <= 0 or self.slippage_ticks < 0 or self.cost_buffer < 1:
            raise ValueError("명목금액·비용 설정 오류")
        if min(self.max_quote_age_seconds, self.max_bar_age_seconds) <= 0 or self.max_quote_skew_seconds < 0:
            raise ValueError("시세 유효시간 설정 오류")
        if not 0 < finite(self.max_stream_delay_seconds, "max_stream_delay_seconds") <= 10:
            raise ValueError("max_stream_delay_seconds: 0초 초과 10초 이하")
        try:
            times = [time.fromisoformat(getattr(self, k)) for k in ("entry_start", "entry_cutoff", "flatten_time")]
        except (ValueError, TypeError) as exc:
            raise ValueError("거래 시각은 HH:MM 형식입니다.") from exc
        if any(t.tzinfo is not None for t in times) or not times[0] < times[1] < times[2]:
            raise ValueError("진입 시작 < 진입 마감 < 당일 청산 시각이어야 합니다.")

    @classmethod
    def from_dict(cls, data):
        data = _stock_alias(data)
        data = dict(strict_keys(data, cls))
        for key in ("naver", "index"):
            data[key] = Instrument.from_dict(data[key])
        return cls(**data)

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class MarketLeg:
    symbol: str
    bar_end: datetime
    close: float
    volume: float
    bid: float | None = None
    ask: float | None = None
    bid_qty: int | None = None
    ask_qty: int | None = None
    quote_time: datetime | None = None

    def __post_init__(self):
        object.__setattr__(self, "bar_end", parse_time(self.bar_end))
        if self.quote_time is not None:
            object.__setattr__(self, "quote_time", parse_time(self.quote_time))
        finite(self.close, "close", positive=True)
        if finite(self.volume, "volume") < 0:
            raise ValueError("volume: 음수 불가")
        for key in ("bid", "ask"):
            if getattr(self, key) is not None:
                finite(getattr(self, key), key, positive=True)
        for key in ("bid_qty", "ask_qty"):
            value = getattr(self, key)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(f"{key}: 0 이상의 정수 필요")

    @classmethod
    def from_dict(cls, data):
        return cls(**strict_keys(data, cls))

    def to_dict(self):
        data = asdict(self)
        data["bar_end"] = self.bar_end.isoformat()
        data["quote_time"] = self.quote_time.isoformat() if self.quote_time else None
        return data


@dataclass(frozen=True)
class PairSnapshot:
    observed_at: datetime
    data_kind: str
    source: str
    naver: MarketLeg
    index: MarketLeg

    @property
    def stock(self) -> MarketLeg:
        return self.naver

    def __post_init__(self):
        object.__setattr__(self, "observed_at", parse_time(self.observed_at))
        if self.data_kind not in {"synthetic", "recorded_market", "live_market"}:
            raise ValueError("data_kind: synthetic / recorded_market / live_market 중 하나")
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("데이터 출처가 필요합니다.")
        if not isinstance(self.naver, MarketLeg) or not isinstance(self.index, MarketLeg):
            raise ValueError("두 종목 자료가 필요합니다.")

    @classmethod
    def from_dict(cls, data):
        data = _stock_alias(data)
        data = dict(strict_keys(data, cls))
        for key in ("naver", "index"):
            data[key] = MarketLeg.from_dict(data[key])
        return cls(**data)

    def to_dict(self):
        return {"observed_at": self.observed_at.isoformat(), "data_kind": self.data_kind,
                "source": self.source, "naver": self.naver.to_dict(), "index": self.index.to_dict()}


def _stock_alias(data):
    """새 설정의 stock과 과거 naver를 허용하되 중복 지정은 거부한다."""
    if not isinstance(data, dict):
        raise ValueError("객체가 필요합니다.")
    result = dict(data)
    if "stock" in result:
        if "naver" in result:
            raise ValueError("stock과 naver를 동시에 지정할 수 없습니다.")
        result["naver"] = result.pop("stock")
    return result
