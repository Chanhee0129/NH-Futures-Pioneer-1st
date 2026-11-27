"""고정 XGBoost 모델과 NH 완성 5분봉을 연결한다. 학습과 주문은 수행하지 않는다."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .features import FEATURES, compute_features


FROZEN_RUN_ID = "mgc_240d_train230_test10_train24h_cd35483a5aa3"
FROZEN_MODEL_SHA256 = "46d748cc310d493312c7df5e54371c117b7cbf54e4faf81b761fc5a4a21a8cf4"
SYMBOL = "MGCZ26"
DATA_SYMBOL = "MGCZ6"
KST = "Asia/Seoul"
STEP = pd.Timedelta(minutes=5)
BAR_DELAY = pd.Timedelta(seconds=2)
PRICE_FIELDS = ("open", "high", "low", "close")
CHICAGO = ZoneInfo("America/Chicago")


class ModelError(RuntimeError):
    """고정 모델 또는 출처 검사가 실패했다."""


class DataNotReady(ValueError):
    """최신 완성봉 또는 지표 준비 이력이 부족하다."""


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _path(root: Path, value, suffix: str) -> Path:
    if not isinstance(value, (str, Path)) or not str(value):
        raise ModelError("고정 모델의 파일 경로가 없습니다.")
    path = Path(str(value).replace("\\", "/"))
    path = (root / path).resolve() if not path.is_absolute() else path.resolve()
    if not path.is_relative_to(root) or path.suffix.lower() != suffix or not path.is_file():
        raise ModelError("모델 또는 출처 파일 경로가 허용 범위를 벗어났습니다.")
    return path


def _json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise ModelError(f"모델 설정 파일을 읽지 못했습니다: {path.name}") from exc
    if not isinstance(value, dict):
        raise ModelError("모델 설정 파일의 최상위 형식이 올바르지 않습니다.")
    return value


def _instant(value) -> pd.Timestamp:
    try:
        moment = pd.Timestamp(value)
        if moment.tzinfo is None or pd.isna(moment):
            raise ValueError("timezone")
        return moment.tz_convert("UTC")
    except (ValueError, TypeError, OverflowError) as exc:
        raise DataNotReady("봉과 현재 시각에는 명확한 시간대가 필요합니다.") from exc


def completed_bars(nh_bars: pd.DataFrame, now: datetime) -> pd.DataFrame:
    """미완성봉을 제외하고 동일 월물의 최신 완성 5분봉인지 확인한다."""
    required = {"start_utc", "ticker", *PRICE_FIELDS, "volume"}
    if not isinstance(nh_bars, pd.DataFrame) or not required.issubset(nh_bars.columns):
        raise DataNotReady("NH 5분봉의 시각·월물·OHLC·거래량 열이 필요합니다.")
    moment = _instant(now)
    frame = nh_bars.copy()
    try:
        frame["start_utc"] = pd.to_datetime([_instant(x) for x in frame["start_utc"]], utc=True)
    except (ValueError, TypeError, OverflowError) as exc:
        raise DataNotReady("NH 봉의 시작 시각을 해석하지 못했습니다.") from exc
    frame = frame.loc[frame["start_utc"] + STEP <= moment - BAR_DELAY].copy()
    if frame.empty:
        raise DataNotReady("2초의 완료 지연을 지난 NH 5분봉이 아직 없습니다.")
    if (frame["start_utc"].astype("int64") % STEP.value != 0).any():
        raise DataNotReady("NH 봉 시작 시각이 5분 경계와 다릅니다.")
    if not frame["ticker"].isin([SYMBOL, DATA_SYMBOL]).all():
        raise DataNotReady("NH 가격 이력에는 12월물 MGCZ26만 사용할 수 있습니다.")
    frame["ticker"] = DATA_SYMBOL
    try:
        for field in (*PRICE_FIELDS, "volume"):
            frame[field] = pd.to_numeric(frame[field], errors="raise").astype("float64")
        if "end_utc" in frame:
            end = pd.to_datetime([_instant(x) for x in frame["end_utc"]], utc=True)
            if not ((end - frame["start_utc"].reset_index(drop=True)) == STEP).all():
                raise DataNotReady("NH 봉의 길이가 정확히 5분이 아닙니다.")
    except (ValueError, TypeError, OverflowError) as exc:
        raise DataNotReady("NH 봉의 가격·거래량·종료 시각을 해석하지 못했습니다.") from exc
    if "interval_minutes" in frame and not frame["interval_minutes"].eq(5).all():
        raise DataNotReady("NH 봉의 조회 주기는 5분이어야 합니다.")
    if "interval" in frame and not frame["interval"].isin(["5min", "5m"]).all():
        raise DataNotReady("NH 봉의 조회 주기는 5분이어야 합니다.")
    numbers = frame[[*PRICE_FIELDS, "volume"]].to_numpy(dtype=float)
    if (not np.isfinite(numbers).all() or (frame[list(PRICE_FIELDS)] <= 0).any().any()
            or ((frame["volume"] < 0) | (frame["volume"] % 1 != 0)).any()):
        raise DataNotReady("NH 가격은 양수, 거래량은 음수가 아닌 유한한 계약 수여야 합니다.")
    if ((frame["low"] > frame[["open", "close"]].min(axis=1))
            | (frame["high"] < frame[["open", "close"]].max(axis=1))
            | (frame["high"] < frame["low"])).any():
        raise DataNotReady("NH 봉의 OHLC 가격 관계가 올바르지 않습니다.")
    duplicate = frame.loc[frame["start_utc"].duplicated(keep=False)]
    if not duplicate.empty:
        fields = ["ticker", *PRICE_FIELDS, "volume"]
        if duplicate.groupby("start_utc")[fields].nunique(dropna=False).gt(1).any().any():
            raise DataNotReady("같은 시각의 NH 봉에 서로 다른 가격 또는 거래량이 있습니다.")
    frame = frame.drop_duplicates("start_utc").sort_values("start_utc").reset_index(drop=True)
    expected_latest = (moment - BAR_DELAY).floor("5min") - STEP
    if frame["start_utc"].iloc[-1] != expected_latest:
        raise DataNotReady("가장 최근에 완료된 5분봉이 없어 과거 봉의 신호를 만들지 않습니다.")
    frame["volume"] = frame["volume"].astype("int64")
    return frame


def _scheduled_closed(moment: pd.Timestamp) -> bool:
    local = moment.to_pydatetime().astimezone(CHICAGO)
    weekday = local.weekday()
    if weekday == 5 or (weekday == 6 and local.hour < 17):
        return True
    if weekday == 4 and local.hour >= 16:
        return True
    return weekday < 4 and local.hour == 16


def price_context(bars: pd.DataFrame) -> pd.DataFrame:
    """예상하지 못한 누락 뒤의 NH 가격 이력으로 EMA 준비를 다시 시작한다."""
    first = 0
    starts = pd.DatetimeIndex(bars["start_utc"])
    for index in range(1, len(starts)):
        gap = starts[index] - starts[index - 1]
        if gap == STEP:
            continue
        if gap <= pd.Timedelta(0):
            raise DataNotReady("NH 가격 이력의 시각이 증가하지 않습니다.")
        if gap > pd.Timedelta(days=4):
            first = index
            continue
        missing = pd.date_range(starts[index - 1] + STEP, starts[index] - STEP, freq="5min")
        if not all(_scheduled_closed(moment) for moment in missing):
            first = index
    return bars.iloc[first:].reset_index(drop=True).copy()


def volume_baseline(history: pd.DataFrame, nh_bars: pd.DataFrame,
                    bar_start) -> tuple[float, int]:
    """같은 KST 시각의 과거 평일만 사용하며 기존 Massive 거래량을 보존한다."""
    current = _instant(bar_start).tz_convert(KST)
    columns = ["start_utc", "ticker", "volume"]
    source = history[columns].copy()
    recent = nh_bars[columns].copy()
    source["start_utc"] = pd.to_datetime(source["start_utc"], utc=True)
    recent["start_utc"] = pd.to_datetime(recent["start_utc"], utc=True)
    recent["ticker"] = recent["ticker"].replace({SYMBOL: DATA_SYMBOL})
    combined = pd.concat([source, recent], ignore_index=True)
    combined = combined.loc[combined["ticker"].eq(DATA_SYMBOL)].drop_duplicates("start_utc", keep="first")
    local = combined["start_utc"].dt.tz_convert(KST)
    allowed = (local.lt(current.normalize()) & local.dt.dayofweek.lt(5)
               & local.dt.hour.eq(current.hour) & local.dt.minute.eq(current.minute))
    past = combined.loc[allowed].sort_values("start_utc").tail(20)
    if len(past) < 5:
        raise DataNotReady("상대 거래량을 계산할 같은 시각의 과거 평일 봉이 최소 5개 필요합니다.")
    values = pd.to_numeric(past["volume"], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(values).all() or (values < 0).any() or (values % 1 != 0).any():
        raise DataNotReady("과거 상대 거래량 분모의 계약 수가 올바르지 않습니다.")
    average = float(values.mean())
    if average <= 0:
        raise DataNotReady("과거 같은 시각의 평균 거래량이 0이어서 상대 거래량을 계산할 수 없습니다.")
    return average, len(past)


class FrozenModel:
    """선택 파일에 고정된 24시간 학습 XGBoost를 읽어 예측만 수행한다."""

    def __init__(self, week_root: Path, selection_file: Path | None = None):
        self.root = Path(week_root).resolve()
        self.symbol = SYMBOL
        self.feature_names = tuple(FEATURES)
        selection = _json(_path(self.root, selection_file or "trading/assets/selected_model.json", ".json"))
        if (selection.get("type") != "xgboost" or selection.get("run_id") != FROZEN_RUN_ID
                or selection.get("symbol") != SYMBOL or selection.get("threshold") != 0.5
                or selection.get("data_ticker") != DATA_SYMBOL or selection.get("quantity") != 1
                or selection.get("holding_minutes") != 30 or selection.get("last_trade_date") != "2026-12-29"):
            raise ModelError("선택 파일은 지정된 24시간 학습 XGBoost·MGCZ26·기준 0.5를 가리켜야 합니다.")
        self.run_id = selection["run_id"]
        self.threshold = 0.5
        self.last_trade_date = selection["last_trade_date"]
        runtime = _json(_path(self.root, "trading/assets/runtime_manifest.json", ".json"))
        if (runtime.get("schema_version") != 1 or runtime.get("run_id") != self.run_id
                or runtime.get("feature_names") != list(FEATURES)
                or runtime.get("source_ticker") != DATA_SYMBOL):
            raise ModelError("매매용 자산 명세의 실행·특징·종목 정보가 다릅니다.")
        model_path = _path(self.root, selection.get("model_path"), ".json")
        metadata_path = _path(self.root, selection.get("metadata_path"), ".json")
        manifest_path = _path(self.root, selection.get("manifest_path"), ".json")
        if model_path.parent.name != self.run_id or model_path.name != "xgboost.json":
            raise ModelError("선택한 모델 파일이 고정 학습 실행 폴더와 다릅니다.")
        if metadata_path.parent != model_path.parent or manifest_path.parent != model_path.parent:
            raise ModelError("모델·설정·목록 파일은 동일한 고정 실행 폴더에 있어야 합니다.")
        metadata, manifest = _json(metadata_path), _json(manifest_path)
        config = metadata.get("configuration", {})
        if (metadata.get("run_id") != self.run_id or manifest.get("run_id") != self.run_id
                or metadata.get("fingerprint") != manifest.get("fingerprint")
                or not str(metadata.get("fingerprint", "")).startswith("cd35483a5aa3")
                or config.get("features") != list(FEATURES) or manifest.get("features") != list(FEATURES)
                or config.get("train_hours") != "all-day" or manifest.get("train_hours") != "all-day"
                or config.get("threshold") != 0.5 or manifest.get("threshold") != 0.5
                or config.get("split_days") != [230, 10]):
            raise ModelError("모델 출처·특징 순서·학습 시간·230/10 분할 기록이 고정 설정과 다릅니다.")
        listed = manifest.get("models", {}).get("xgboost", {})
        self.model_hash = _sha(model_path)
        # 학습 명세의 경로는 원본 기록이다. 실행 시 연구 폴더를 열지 않는다.
        original_folder = f"models/artifacts/{self.run_id}"
        if (self.model_hash != FROZEN_MODEL_SHA256
                or self.model_hash != selection.get("model_sha256")
                or self.model_hash != runtime.get("model_sha256")
                or self.model_hash != listed.get("sha256")
                or str(listed.get("path", "")).replace("\\", "/") != f"{original_folder}/xgboost.json"
                or str(manifest.get("metadata", "")).replace("\\", "/") != f"{original_folder}/metadata.json"):
            raise ModelError("고정 모델의 실제 SHA-256과 선택·목록 기록이 일치하지 않습니다.")
        for label, path in (("metadata", metadata_path), ("manifest", manifest_path)):
            expected = selection.get(label + "_sha256")
            if not expected or _sha(path) != expected or _sha(path) != runtime.get(label + "_sha256"):
                raise ModelError("고정 모델 설정 파일의 저장된 SHA-256이 다릅니다.")
        expected_code = config.get("code_sha256", {}).get("dataset.py")
        runtime_code = runtime.get("runtime_features_sha256")
        if (not expected_code or expected_code != runtime.get("training_dataset_sha256")
                or not runtime_code
                or _sha(_path(self.root, "trading/features.py", ".py")) != runtime_code
                or _sha(Path(__file__).with_name("features.py")) != runtime_code):
            raise ModelError("실시간 특징 계산 코드가 선택 모델 학습 당시 코드와 다릅니다.")
        sources = [(path, item) for path, item in config.get("sources", {}).items()
                   if str(path).replace("\\", "/").endswith("_240days_5min.csv")]
        if len(sources) != 1:
            raise ModelError("상대 거래량 기준으로 사용할 학습 원본 240일 CSV가 하나여야 합니다.")
        self.source_csv_hash = sources[0][1].get("sha256")
        if not self.source_csv_hash or self.source_csv_hash != runtime.get("source_csv_sha256"):
            raise ModelError("상대 거래량 기준 CSV의 SHA-256이 학습 출처와 다릅니다.")
        source_path = _path(self.root, runtime.get("volume_history_path"), ".csv")
        if _sha(source_path) != runtime.get("volume_history_sha256"):
            raise ModelError("매매용 상대 거래량 기준 CSV의 SHA-256이 다릅니다.")
        try:
            history = pd.read_csv(source_path, encoding="utf-8-sig", usecols=["start_utc", "ticker", "volume"])
            history["start_utc"] = pd.to_datetime(history["start_utc"], utc=True, errors="raise")
            history["volume"] = pd.to_numeric(history["volume"], errors="raise")
            if not history["ticker"].eq(DATA_SYMBOL).all():
                raise ValueError("source ticker")
            history = history.sort_values("start_utc").reset_index(drop=True)
            if (history.empty or history["start_utc"].isna().any()
                    or len(history) != runtime.get("volume_history_rows")
                    or history["start_utc"].duplicated().any()):
                raise ValueError("source history")
            if (history["start_utc"].astype("int64") % STEP.value != 0).any():
                raise ValueError("source interval")
            values = history["volume"].to_numpy(dtype=float)
            if not np.isfinite(values).all() or (values < 0).any() or (values % 1 != 0).any():
                raise ValueError("source volume")
            self._volume_history = history
        except (OSError, ValueError, TypeError, UnicodeError) as exc:
            raise ModelError("학습 출처 CSV의 상대 거래량 이력을 읽지 못했습니다.") from exc
        try:
            from xgboost import XGBClassifier
            self._model = XGBClassifier()
            self._model.load_model(model_path)
            booster = self._model.get_booster()
            objective = json.loads(booster.save_config())["learner"]["objective"]["name"]
            if (booster.feature_names != list(FEATURES) or booster.num_features() != len(FEATURES)
                    or objective != "binary:logistic" or not np.array_equal(self._model.classes_, [0, 1])):
                raise ModelError("저장된 모델의 특징 순서·개수 또는 이진 예측 목표가 다릅니다.")
        except ModelError:
            raise
        except Exception as exc:
            raise ModelError("고정 XGBoost 모델을 불러오지 못했습니다.") from exc

    def predict(self, nh_bars: pd.DataFrame, now: datetime) -> dict:
        complete = completed_bars(nh_bars, now)
        context = price_context(complete)
        if len(context) <= 100:
            raise DataNotReady(f"NH 가격 지표 준비 중입니다: {len(context)}/101개 완성봉")
        try:
            latest = compute_features(context).iloc[-1]
        except (ValueError, RuntimeError, TypeError) as exc:
            raise DataNotReady("NH 완성봉의 가격 특징을 계산하지 못했습니다.") from exc
        average, volume_count = volume_baseline(self._volume_history, complete, latest["start_utc"])
        values = {name: float(latest[name]) for name in FEATURES}
        values["relative_volume"] = float(latest["volume"]) / average
        if int(latest["_observed_count"]) <= 100 or not np.isfinite(list(values.values())).all():
            raise DataNotReady("연속 봉 또는 지표 준비가 부족해 12개 입력값이 완성되지 않았습니다.")
        inputs = pd.DataFrame([[values[name] for name in FEATURES]], columns=list(FEATURES))
        try:
            probability = float(self._model.predict_proba(inputs)[0, 1])
        except Exception as exc:
            raise ModelError("고정 XGBoost 모델의 예측에 실패했습니다.") from exc
        if not np.isfinite(probability) or not 0 <= probability <= 1:
            raise ModelError("모델의 상승 확률이 0~1 범위를 벗어났습니다.")
        bar_start = _instant(latest["start_utc"])
        identifier = json.dumps([self.symbol, bar_start.isoformat(), self.model_hash], separators=(",", ":"))
        return {"decision_id": hashlib.sha256(identifier.encode("utf-8")).hexdigest(),
                "bar_start": bar_start.isoformat(), "decision_at": (bar_start + STEP).isoformat(),
                "generated_at": _instant(now).isoformat(),
                "side": "LONG" if probability >= self.threshold else "SHORT",
                "probability_up": probability, "reference_price": float(latest["close"]),
                "features": values, "model_hash": self.model_hash,
                "history_count": int(latest["_observed_count"]), "volume_history_count": volume_count}
