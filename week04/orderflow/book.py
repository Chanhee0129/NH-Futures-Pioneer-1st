"""KB 5단계 호가 → 주문 불균형, 1분 구간 집계, 지속 불균형 신호.

imbalance = (bid_qty_1to5 - ask_qty_1to5) / (bid_qty_1to5 + ask_qty_1to5)
과거 분봉으로 호가를 재구성하지 않는다. 실제 수신 KB만 입력으로 받는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

LEVELS = 5


class BookError(ValueError):
    pass


def _f(body, key):
    try:
        value = float(str(body[key]).strip())
    except (KeyError, TypeError, ValueError):
        raise BookError("missing_or_invalid:" + key) from None
    if value != value or value in (float("inf"), float("-inf")):
        raise BookError("nonfinite:" + key)
    return value


@dataclass(frozen=True)
class Book:
    symbol: str
    bids: tuple  # ((price, qty), ...) level 1..5
    asks: tuple
    exch_tm: str
    received_at: datetime

    @property
    def bid_qty(self):
        return sum(q for _, q in self.bids)

    @property
    def ask_qty(self):
        return sum(q for _, q in self.asks)

    @property
    def imbalance(self):
        return (self.bid_qty - self.ask_qty) / (self.bid_qty + self.ask_qty)

    @property
    def best_bid(self):
        return self.bids[0][0]

    @property
    def best_ask(self):
        return self.asks[0][0]

    @property
    def mid(self):
        return (self.best_bid + self.best_ask) / 2

    @property
    def spread(self):
        return self.best_ask - self.best_bid

    def to_dict(self):
        return {"symbol": self.symbol, "bids": self.bids, "asks": self.asks, "exch_tm": self.exch_tm,
                "received_at": self.received_at.isoformat(), "bid_qty_1to5": self.bid_qty,
                "ask_qty_1to5": self.ask_qty, "imbalance": round(self.imbalance, 4),
                "spread": round(self.spread, 6)}


def parse_kb(body: dict, received_at: datetime, symbol: Optional[str] = None) -> Book:
    if symbol is not None and body.get("sym") != symbol:
        raise BookError("symbol_mismatch")
    bids = tuple((_f(body, f"bid_pric_{i}"), _f(body, f"bid_qty_{i}")) for i in range(1, LEVELS + 1))
    asks = tuple((_f(body, f"ask_pric_{i}"), _f(body, f"ask_qty_{i}")) for i in range(1, LEVELS + 1))
    if any(p <= 0 or q < 0 for p, q in bids + asks):
        raise BookError("non_positive_level")
    if bids[0][0] >= asks[0][0]:
        raise BookError("crossed_book")
    if any(bids[i][0] <= bids[i + 1][0] for i in range(LEVELS - 1)) or \
       any(asks[i][0] >= asks[i + 1][0] for i in range(LEVELS - 1)):
        raise BookError("levels_not_monotonic")
    if sum(q for _, q in bids + asks) <= 0:
        raise BookError("empty_book")
    return Book(str(body.get("sym")), bids, asks, str(body.get("exch_tm") or ""), received_at)


@dataclass
class Bar:
    start: datetime
    snapshots: int = 0
    imbalance_sum: float = 0.0
    first_mid: Optional[float] = None
    last_mid: Optional[float] = None
    complete: bool = False

    @property
    def mean_imbalance(self):
        return self.imbalance_sum / self.snapshots if self.snapshots else None

    def to_dict(self):
        return {"start": self.start.isoformat(), "snapshots": self.snapshots,
                "mean_imbalance": None if self.mean_imbalance is None else round(self.mean_imbalance, 4),
                "first_mid": self.first_mid, "last_mid": self.last_mid, "complete": self.complete}


class MinuteBars:
    """수신 시각 기준 1분 구간. 스냅샷이 min_snapshots 미만이거나 빈 분은 불완전으로 처리."""

    def __init__(self, min_snapshots=5, grace_seconds=1.0, keep=240):
        self.min_snapshots = min_snapshots
        self.grace = timedelta(seconds=grace_seconds)
        self.keep = keep
        self.current: Optional[Bar] = None
        self.closed: list[Bar] = []

    @staticmethod
    def _floor(ts):
        return ts.replace(second=0, microsecond=0)

    def _close(self, bar):
        bar.complete = bar.snapshots >= self.min_snapshots
        self.closed.append(bar)
        del self.closed[:-self.keep]
        return bar

    def advance(self, now: datetime) -> list:
        """now 기준으로 끝난 분을 닫는다. 비어 있던 분은 불완전 Bar로 채워 연속성을 끊는다."""
        done = []
        if self.current is None:
            return done
        while now >= self.current.start + timedelta(minutes=1) + self.grace:
            done.append(self._close(self.current))
            self.current = Bar(self.current.start + timedelta(minutes=1))
        return done

    def add(self, book: Book) -> list:
        start = self._floor(book.received_at)
        done = []
        if self.current is None:
            self.current = Bar(start)
        while start > self.current.start:
            done.append(self._close(self.current))
            self.current = Bar(self.current.start + timedelta(minutes=1))
        if start < self.current.start:
            return done  # 늦게 도착한 이전 분 스냅샷은 무시
        bar = self.current
        bar.snapshots += 1
        bar.imbalance_sum += book.imbalance
        if bar.first_mid is None:
            bar.first_mid = book.mid
        bar.last_mid = book.mid
        return done


@dataclass
class Candidate:
    side: str  # LONG / SHORT
    mean_imbalance: float
    bars: list = field(default_factory=list)

    def to_dict(self):
        return {"side": self.side, "mean_imbalance": round(self.mean_imbalance, 4),
                "bars": [b.to_dict() for b in self.bars]}


def persistent_signal(closed: list, lookback=3, threshold=0.3) -> Optional[Candidate]:
    """최근 lookback개 완료 1분 구간: 모두 완전·연속·같은 부호이고 평균 |불균형| ≥ threshold."""
    if len(closed) < lookback:
        return None
    bars = closed[-lookback:]
    if not all(b.complete for b in bars):
        return None
    if any(bars[i + 1].start - bars[i].start != timedelta(minutes=1) for i in range(lookback - 1)):
        return None
    values = [b.mean_imbalance for b in bars]
    mean = sum(values) / lookback
    if all(v > 0 for v in values) and mean >= threshold:
        return Candidate("LONG", mean, bars)
    if all(v < 0 for v in values) and mean <= -threshold:
        return Candidate("SHORT", mean, bars)
    return None
