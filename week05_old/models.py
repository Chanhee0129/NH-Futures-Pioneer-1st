"""Immutable inputs. All timestamps must carry an explicit timezone."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from math import isfinite
from zoneinfo import ZoneInfo

UTC = timezone.utc
KST = ZoneInfo('Asia/Seoul')
LONDON = ZoneInfo('Europe/London')


def instant(value):
    t = datetime.fromisoformat(value.replace('Z','+00:00')) if isinstance(value,str) else value
    if not isinstance(t,datetime) or t.tzinfo is None:
        raise ValueError('NAIVE_TIME')
    return t.astimezone(UTC)


def london_release(day, hour=7):
    return datetime.fromisoformat(str(day)).replace(hour=hour,tzinfo=LONDON).astimezone(UTC)


def finite(*values):
    return all(isinstance(v,(int,float)) and not isinstance(v,bool) and isfinite(v) for v in values)


@dataclass(frozen=True)
class Bar:
    symbol: str
    start: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float | None
    received_at: datetime
    available_at: datetime
    source: str
    label_verified: bool = True
    synthetic: bool = False

    def __post_init__(self):
        for name in ('start','received_at','available_at'):
            object.__setattr__(self,name,instant(getattr(self,name)))
        if not finite(self.open,self.high,self.low,self.close) or not 0 < self.low <= min(self.open,self.close) <= max(self.open,self.close) <= self.high:
            raise ValueError('INVALID_OHLC')
        if self.volume is not None and (not finite(self.volume) or self.volume < 0):
            raise ValueError('INVALID_VOLUME')
        if self.available_at < max(self.end,self.received_at):
            raise ValueError('BAR_AVAILABLE_BEFORE_CLOSE_OR_RECEIPT')

    @property
    def end(self):
        return self.start + timedelta(minutes=1)


@dataclass(frozen=True)
class Event:
    event_id: str
    kind: str
    event_time: datetime
    published_at: datetime | None
    received_at: datetime | None
    available_at: datetime | None
    source: str
    actual: float | None = None
    consensus: float | None = None
    consensus_available_at: datetime | None = None
    previous: float | None = None
    first_release_verified: bool = False
    revised: bool = False
    simultaneous: tuple[str,...] = ()
    period: str = ''
    schedule_available_at: datetime | None = None

    def __post_init__(self):
        for key in ('event_time','published_at','received_at','available_at','consensus_available_at','schedule_available_at'):
            if getattr(self,key) is not None:
                object.__setattr__(self,key,instant(getattr(self,key)))
        if self.available_at is not None and (self.published_at is None or self.received_at is None or self.available_at < max(self.published_at,self.received_at)):
            raise ValueError('EVENT_INVALID_AVAILABILITY')
        if self.actual is not None and self.available_at is not None and self.available_at<self.event_time:
            raise ValueError('ACTUAL_BEFORE_RELEASE')

    @property
    def group(self):
        # Releases on the same London date stay in one train/test/bootstrap cluster.
        return self.event_time.astimezone(LONDON).date().isoformat()

    def surprise(self, as_of):
        if self.consensus is None or self.consensus_available_at is None:
            raise ValueError('CONSENSUS_UNAVAILABLE')
        if self.consensus_available_at >= self.event_time:
            raise ValueError('CONSENSUS_NOT_PRE_RELEASE')
        if not self.first_release_verified or self.revised:
            raise ValueError('FIRST_VINTAGE_NOT_VERIFIED')
        if self.available_at is None or self.available_at > instant(as_of):
            raise ValueError('ACTUAL_NOT_AVAILABLE')
        if not finite(self.actual,self.consensus):
            raise ValueError('INVALID_MACRO_VALUE')
        return self.actual-self.consensus


@dataclass(frozen=True)
class Quote:
    symbol: str
    bid: float
    ask: float
    observed_at: datetime
    received_at: datetime
    def valid(self,now,max_age=3):
        now=instant(now)
        return (finite(self.bid,self.ask) and 0 < self.bid <= self.ask and
                0 <= (now-instant(self.observed_at)).total_seconds() <= max_age and
                0 <= (now-instant(self.received_at)).total_seconds() <= max_age)


@dataclass(frozen=True)
class Instrument:
    symbol: str = 'M6BZ26'
    product: str = 'M6B'
    tick: float = .0001
    tick_value: float = .625
    multiplier: float = 6250
    expiry: str | None = None

    def __post_init__(self):
        import math
        if not finite(self.tick,self.tick_value,self.multiplier) or min(self.tick,self.tick_value,self.multiplier)<=0 or not math.isclose(self.tick*self.multiplier,self.tick_value):
            raise ValueError('INVALID_CONTRACT_SPECIFICATION')
        if not self.symbol.startswith(self.product):raise ValueError('CONTRACT_PRODUCT_MISMATCH')


def gbp_instrument(symbol,expiry=None):
    import re
    match=re.fullmatch(r'(M6B|6B)[HMUZ]\d{2}',symbol)
    if match is None:
        raise ValueError('GBP_FUTURES_SYMBOL_REQUIRED')
    if match.group(1)=='6B':
        return Instrument(symbol,'6B',.0001,6.25,62500,expiry)
    return Instrument(symbol,expiry=expiry)


@dataclass(frozen=True)
class Candidate:
    strategy: str
    side: str
    signal_time: datetime
    stop_ticks: int
    target_ticks: int
    holding_minutes: int
    structure_price: float

    def __post_init__(self):
        object.__setattr__(self,'signal_time',instant(self.signal_time))
        if self.side not in ('LONG','SHORT') or self.strategy not in ('continuation','reversal','momentum'):
            raise ValueError('INVALID_STRATEGY_DIRECTION')
        if any(type(x)!=int or x<1 for x in (self.stop_ticks,self.target_ticks)) or self.holding_minutes not in (5,15,30):
            raise ValueError('INVALID_EXIT_PLAN')
        if not finite(self.structure_price) or self.structure_price<=0:raise ValueError('INVALID_STRUCTURE_PRICE')


@dataclass(frozen=True)
class EdgeEvidence:
    gross_lower_bound_usd: float
    independent_events: int
    trained_until: datetime
    strategy: str
    side: str
    holding_minutes: int
    validation_passed: bool = False
    source: str = ''
    synthetic: bool = False

    def permits(self,candidate,cost,buffer,as_of,allow_synthetic=False):
        return (self.validation_passed and (not self.synthetic or allow_synthetic) and
                self.independent_events >= 12 and instant(self.trained_until) < instant(as_of) and
                self.strategy==candidate.strategy and self.side==candidate.side and
                self.holding_minutes==candidate.holding_minutes and bool(self.source) and
                finite(self.gross_lower_bound_usd,cost,buffer) and
                self.gross_lower_bound_usd > cost+buffer)
