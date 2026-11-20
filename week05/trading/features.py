"""학습 때 사용한 12개 특징의 계산식을 그대로 분리한 매매용 모듈.

원본: models/code/dataset.py
원본 SHA-256: 7cc635e5de85bf7703ce9f6ad08a6d67a753ee873e0b331958196ec9298a3385
학습·자료 수집 코드는 포함하지 않으며 검증과 특징 계산식만 보존한다.
"""
from __future__ import annotations

import math
import re
from typing import Iterable

import numpy as np
import pandas as pd

FEATURES = (
    "return_5m", "return_15m", "return_30m", "ema_gap",
    "ema20_distance", "ema20_slope_15m", "volatility_60m",
    "range_ratio", "body_ratio", "relative_volume", "time_sin", "time_cos",
)
KST = "Asia/Seoul"
STEP = pd.Timedelta(minutes=5)
VOLUME_HISTORY = 20
MIN_VOLUME_HISTORY = 5
PRICE_COLUMNS = ("open", "high", "low", "close")


class DatasetError(RuntimeError):
    """잘못된 원자료 또는 학습 자료 구성을 나타낸다."""


def _validate_bars(frame: pd.DataFrame, name: str) -> pd.DataFrame:
    required = {"start_utc", "ticker", "volume", *PRICE_COLUMNS}
    if not required.issubset(frame.columns) or frame.empty:
        raise DatasetError(f"봉의 필수 열이 없거나 비어 있습니다: {name}")
    out = frame.copy().reset_index(drop=True)
    try:
        out["start_utc"] = pd.to_datetime(out["start_utc"], utc=True, errors="raise")
        for column in (*PRICE_COLUMNS, "volume"):
            out[column] = pd.to_numeric(out[column], errors="raise")
    except (ValueError, TypeError, OverflowError) as exc:
        raise DatasetError(f"봉의 시각·가격·거래량을 해석하지 못했습니다: {name}") from exc
    if (out["start_utc"].isna().any() or out["start_utc"].duplicated().any()
            or not out["start_utc"].is_monotonic_increasing):
        raise DatasetError(f"봉 시각이 누락·중복되었거나 시간순이 아닙니다: {name}")
    times = out["start_utc"].astype("int64")
    if (times % int(STEP.value) != 0).any():
        raise DatasetError(f"5분 경계가 아닌 봉 시각이 있습니다: {name}")
    numbers = out[[*PRICE_COLUMNS, "volume"]].to_numpy(dtype=float)
    if not np.isfinite(numbers).all():
        raise DatasetError(f"유한하지 않은 가격·거래량이 있습니다: {name}")
    if (out[list(PRICE_COLUMNS)] <= 0).any().any():
        raise DatasetError(f"양수가 아닌 가격이 있습니다: {name}")
    if ((out["volume"] < 0) | (out["volume"] % 1 != 0)).any():
        raise DatasetError(f"거래량이 음수이거나 정수가 아닙니다: {name}")
    if ((out["low"] > out[["open", "close"]].min(axis=1))
            | (out["high"] < out[["open", "close"]].max(axis=1))
            | (out["high"] < out["low"])).any():
        raise DatasetError(f"OHLC 가격 관계가 올바르지 않습니다: {name}")
    if not out["ticker"].map(lambda value: isinstance(value, str) and bool(
            re.fullmatch(r"MGC[FGHJKMNQUVXZ]\d{1,2}", value))).all():
        raise DatasetError(f"허용하지 않는 월물 코드가 있습니다: {name}")
    out["volume"] = out["volume"].astype("int64")
    return out


def compute_features(bars: pd.DataFrame, reviewed_gaps: Iterable = ()) -> pd.DataFrame:
    """과거와 현재 완성봉만 사용한다. 미래 행을 추가·수정해도 과거 특징은 변하지 않는다."""
    frame = _validate_bars(bars, "특징 입력")
    local = frame["start_utc"].dt.tz_convert(KST)
    same_contract = frame["ticker"].eq(frame["ticker"].shift())
    contiguous = frame["start_utc"].diff().eq(STEP) & same_contract
    reset = pd.Series(False, index=frame.index)
    gaps = pd.DatetimeIndex(pd.to_datetime(list(reviewed_gaps), utc=True)).sort_values()
    if len(gaps):
        if gaps.has_duplicates or (gaps.asi8 % STEP.value != 0).any():
            raise DatasetError("검토 공백의 시각이 중복되거나 5분 경계가 아닙니다.")
        if frame["start_utc"].isin(gaps).any():
            raise DatasetError("검토 공백 시각의 관측 봉이 존재합니다.")
        # 검토된 연속 공백 뒤의 첫 실제 관측 봉에서만 EMA 준비를 다시 시작한다.
        # 정규 일일 점검·주말 등 다른 공백에서의 기존 EMA 계산은 유지한다.
        ends = [moment for index, moment in enumerate(gaps)
                if index == len(gaps) - 1 or gaps[index + 1] - moment != STEP]
        starts = pd.DatetimeIndex(frame["start_utc"])
        for gap_end in ends:
            index = int(starts.searchsorted(gap_end + STEP))
            if index < len(frame):
                reset.iloc[index] = True
    frame["_reviewed_gap_reset"] = reset
    frame["_segment_id"] = ((~same_contract) | reset).cumsum()
    frame["_continuous_run"] = (~contiguous).cumsum()
    frame["_observed_count"] = frame.groupby("_segment_id", sort=False).cumcount() + 1
    continuous_count = frame.groupby("_continuous_run", sort=False).cumcount() + 1
    close = frame["close"]
    for periods, name in ((1, "return_5m"), (3, "return_15m"), (6, "return_30m")):
        frame[name] = np.log(close / close.shift(periods)).where(continuous_count > periods)
    by_segment = frame.groupby("_segment_id", sort=False)["close"]
    ema5 = by_segment.transform(lambda x: x.ewm(span=5, adjust=False).mean())
    ema20 = by_segment.transform(lambda x: x.ewm(span=20, adjust=False).mean())
    frame["ema_gap"] = (ema5 - ema20) / close
    frame["ema20_distance"] = (close - ema20) / close
    frame["ema20_slope_15m"] = ((ema20 - ema20.shift(3)) / close).where(continuous_count > 3)
    frame["volatility_60m"] = frame.groupby("_continuous_run", sort=False)["return_5m"].transform(
        lambda x: x.rolling(12, min_periods=12).std(ddof=0))
    ranges = frame["high"] - frame["low"]
    frame["range_ratio"] = ranges / close
    frame["body_ratio"] = np.divide((frame["close"] - frame["open"]).to_numpy(dtype=float),
                                    ranges.to_numpy(dtype=float),
                                    out=np.zeros(len(frame)), where=ranges.to_numpy() != 0)
    frame["relative_volume"] = np.nan
    frame["_relative_volume_history_count"] = 0
    frame["_relative_volume_history_end"] = pd.Series(pd.NaT, index=frame.index, dtype="datetime64[ns, UTC]")
    weekdays = local.dt.dayofweek < 5
    weekdays_frame = frame.loc[weekdays, ["ticker", "start_utc", "volume"]].copy()
    weekdays_frame["_slot"] = local.loc[weekdays].dt.hour * 60 + local.loc[weekdays].dt.minute
    by_slot = weekdays_frame.groupby(["ticker", "_slot"], sort=False)
    # 같은 시각에는 하루에 한 행만 있으므로 shift(1)은 현재 날짜를 정확히 제외한다.
    history_mean = by_slot["volume"].transform(
        lambda x: x.shift(1).rolling(VOLUME_HISTORY, min_periods=MIN_VOLUME_HISTORY).mean())
    history_count = by_slot["volume"].transform(
        lambda x: x.shift(1).rolling(VOLUME_HISTORY, min_periods=1).count()).fillna(0)
    history_end = by_slot["start_utc"].shift(1)
    frame.loc[weekdays, "relative_volume"] = (weekdays_frame["volume"] / history_mean.where(history_mean > 0)).to_numpy()
    frame.loc[weekdays, "_relative_volume_history_count"] = history_count.astype("int64").to_numpy()
    frame.loc[weekdays, "_relative_volume_history_end"] = history_end.to_numpy()
    # 현재 날짜를 쓴 분모가 생기면 실행을 중단한다.
    current_day = local.dt.normalize().dt.tz_convert("UTC")
    present = frame["_relative_volume_history_end"].notna()
    if not (frame.loc[present, "_relative_volume_history_end"] < current_day.loc[present]).all():
        raise DatasetError("상대 거래량 분모에 현재 날짜 또는 미래 정보가 포함되었습니다.")
    decision = (frame["start_utc"] + STEP).dt.tz_convert(KST)
    minutes = decision.dt.hour * 60 + decision.dt.minute
    angle = 2 * math.pi * minutes / 1440
    frame["time_sin"] = np.sin(angle)
    frame["time_cos"] = np.cos(angle)
    return frame
