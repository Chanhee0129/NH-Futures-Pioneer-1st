"""고정 모델로 최근 마이크로 금 진입 신호를 오프라인 재생한다."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Protocol

import pandas as pd

from ..trading.model import BAR_DELAY, DATA_SYMBOL, DataNotReady, FrozenModel


WEEK_ROOT = Path(__file__).resolve().parents[1]


class Bar(Protocol):
    open: int
    high: int
    low: int
    close: int
    volume: int


def predict_recent(
    bars: dict[tuple[str, datetime], Bar],
    after: date,
    through: date,
) -> list[tuple[str, datetime, str]]:
    """한국시간으로 after 다음 날부터 through까지 실제 봉의 진입 후보를 반환한다."""
    warmup = timedelta(days=7)
    ordered = sorted(
        (start, bar)
        for (ticker, start), bar in bars.items()
        if ticker == DATA_SYMBOL and after - warmup <= start.date() <= through
    )
    starts = [start for start, _ in ordered]
    windows = ((time(9), time(11, 30)), (time(21), time(23, 30)))
    candidates = []
    for index, start in enumerate(starts):
        within_window = any(first <= start.time() <= last for first, last in windows)
        on_boundary = not (start.minute % 5 or start.second or start.microsecond)
        if after < start.date() <= through and start.weekday() < 5 and within_window and on_boundary:
            candidates.append((index, start))
    if not candidates:
        return []

    frame = pd.DataFrame.from_records(
        [
            (start, DATA_SYMBOL, bar.open / 10, bar.high / 10, bar.low / 10, bar.close / 10, bar.volume)
            for start, bar in ordered
        ],
        columns=["start_utc", "ticker", "open", "high", "low", "close", "volume"],
    )
    frame["start_utc"] = pd.to_datetime(frame["start_utc"], utc=True)
    model = FrozenModel(WEEK_ROOT)
    signals = []
    left = 0
    for index, start in candidates:
        while starts[left] < start - warmup:
            left += 1
        # 진입 봉 이후 가격은 입력에 포함하지 않고 완성봉 처리 지연을 재현한다.
        try:
            signal = model.predict(frame.iloc[left:index], start + BAR_DELAY.to_pytimedelta())
        except DataNotReady:
            continue
        if pd.Timestamp(signal["decision_at"]).to_pydatetime() != start:
            raise RuntimeError("고정 모델의 판단 시각과 재생 진입 시각이 다릅니다.")
        signals.append((DATA_SYMBOL, start, signal["side"]))
    return signals
