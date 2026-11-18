"""MGC 원본을 확인하고 미래 참조 없이 공통 특징과 30분 정답을 만든다."""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Callable, Iterable, Mapping

import numpy as np
import pandas as pd


FEATURES = (
    "return_5m", "return_15m", "return_30m", "ema_gap",
    "ema20_distance", "ema20_slope_15m", "volatility_60m",
    "range_ratio", "body_ratio", "relative_volume", "time_sin", "time_cos",
)
SPLITS = ("train", "test")
KST = "Asia/Seoul"
STEP = pd.Timedelta(minutes=5)
HORIZON = pd.Timedelta(minutes=30)
WARMUP_BARS = 100
VOLUME_HISTORY = 20
MIN_VOLUME_HISTORY = 5
PRICE_COLUMNS = ("open", "high", "low", "close")
REVIEWED_GAP_STARTS = tuple(pd.date_range("2026-02-26 03:05", periods=18, freq="5min", tz=KST))


class DatasetError(RuntimeError):
    """잘못된 원자료 또는 학습 자료 구성을 나타낸다."""


def _log(log: Callable[[str], None] | None, message: str) -> None:
    if log is not None:
        log(message)


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _resolve(root: Path, value: str | Path, suffix: str) -> Path:
    path = Path(str(value).replace("\\", "/"))
    if not path.is_absolute():
        path = root / path
    path = path.resolve()
    if not path.is_relative_to(root) or path.suffix.lower() != suffix:
        raise DatasetError("원자료 참조 경로나 파일 확장자가 허용 범위를 벗어났습니다.")
    if not path.is_file():
        raise DatasetError(f"필요한 원자료가 없습니다: {path.name}")
    return path


def _json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, UnicodeError, OSError) as exc:
        raise DatasetError(f"JSON을 읽지 못했습니다: {path.name}") from exc
    if not isinstance(value, dict):
        raise DatasetError(f"JSON 최상위 구조가 올바르지 않습니다: {path.name}")
    return value


def _page_rows(pages: list, name: str) -> list[dict]:
    if not isinstance(pages, list) or not pages:
        raise DatasetError(f"원본 페이지가 없습니다: {name}")
    rows = []
    for page in pages:
        if (not isinstance(page, dict)
                or page.get("status", "OK") not in {"OK", "DELAYED"}
                or not isinstance(page.get("results"), list)):
            raise DatasetError(f"원본 페이지 형식이 올바르지 않습니다: {name}")
        rows.extend(page["results"])
    if pages[-1].get("next_url"):
        raise DatasetError(f"마지막 API 페이지가 저장되지 않았습니다: {name}")
    return rows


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


def _raw_frame(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        raise DatasetError("저장된 원본 분봉이 없습니다.")
    values = []
    try:
        for row in rows:
            ns = int(row["window_start"])
            if ns != row["window_start"] or ns % STEP.value:
                raise ValueError("window_start")
            values.append({"start_utc": pd.Timestamp(ns, unit="ns", tz="UTC"),
                           "ticker": row["ticker"],
                           **{k: row[k] for k in (*PRICE_COLUMNS, "volume")},
                           "transactions": row.get("transactions"),
                           "cme_session_date": str(row["session_end_date"])})
    except (KeyError, ValueError, TypeError, OverflowError) as exc:
        raise DatasetError("원본 분봉의 시각 또는 필수 필드를 해석하지 못했습니다.") from exc
    # 각 요청 구간은 따로 정렬되어 있으므로 병합 후 전역 순서로 정렬한다.
    return _validate_bars(pd.DataFrame(values).sort_values("start_utc"), "원본 JSON")


def _accepted_gaps(ref: dict, csv_hash: str, raw_hash: str, dates: list[str]) -> list[str]:
    """정확히 재검토된 18개 공백 외의 미검증 자료는 허용하지 않는다."""
    quality = ref.get("quality", {})
    if (quality.get("all_api_pages_received") is not True
            or quality.get("duplicate_timestamps") != 0 or quality.get("invalid_ohlcv") != 0
            or quality.get("bars_outside_provider_schedule") != []
            or quality.get("session_volume_mismatch_count") != 0
            or quality.get("zero_fill_applied") is not False):
        raise DatasetError("원자료 품질 검사에 공백 이외의 미해결 항목이 있습니다.")
    for flag in ("existing_20days_preserved", "reused_source_rows_preserved"):
        if flag in quality and quality[flag] is not True:
            raise DatasetError("기존 봉의 보존 검사가 완료되지 않았습니다.")
    checks = quality.get("session_volume_checks")
    if not isinstance(checks, list) or not checks or any(x.get("equal") is not True for x in checks):
        raise DatasetError("완전한 세션의 거래량 대조 결과를 확인하지 못했습니다.")
    if any(("intraday_volume" in x or "session_volume" in x)
           and x.get("intraday_volume") != x.get("session_volume") for x in checks):
        raise DatasetError("세션 거래량의 실제 대조 값이 일치하지 않습니다.")
    missing = quality.get("scheduled_slots_without_bars")
    if not isinstance(missing, list):
        raise DatasetError("예정 시각의 누락 검사 목록이 없습니다.")
    if ref.get("state") == "VERIFIED" and not missing:
        return []
    expected = [t.isoformat() for t in REVIEWED_GAP_STARTS]
    if (len(dates) != 240 or ref.get("state") != "COLLECTED_PENDING_REVIEW" or missing != expected):
        raise DatasetError("허용된 2026-02-26 18개 공백 외의 미검증 자료는 사용할 수 없습니다.")
    if (quality.get("observed_scheduled_slots") != quality.get("bars")
            or quality.get("expected_scheduled_slots") != quality.get("bars", -1) + len(expected)):
        raise DatasetError("공백 개수와 전체 일정·관측 봉 수가 일치하지 않습니다.")
    review = ref.get("gap_review", {})
    if review.get("source_hashes") != {"csv": csv_hash, "raw_json": raw_hash}:
        raise DatasetError("공백 재검토의 CSV·원본 JSON 해시가 현재 자료와 다릅니다.")
    diagnoses = review.get("diagnoses")
    if not isinstance(diagnoses, list) or len(diagnoses) != 1:
        raise DatasetError("정확한 공백 재조회 진단이 없습니다.")
    diagnosis = diagnoses[0]
    lower = REVIEWED_GAP_STARTS[0].tz_convert("UTC") - pd.Timedelta(minutes=15)
    upper = REVIEWED_GAP_STARTS[-1].tz_convert("UTC") + pd.Timedelta(minutes=20)
    if (diagnosis.get("ticker") != "MGCJ6" or diagnosis.get("missing_5min_count") != 18
            or diagnosis.get("reappeared_5min_starts_kst") != []
            or diagnosis.get("still_missing_5min_starts_kst") != expected
            or diagnosis.get("start_utc_inclusive") != lower.isoformat()
            or diagnosis.get("end_utc_exclusive") != upper.isoformat()):
        raise DatasetError("재조회 진단의 시각·월물·재누락 결과가 허용 공백과 다릅니다.")
    coverage = diagnosis.get("one_minute_coverage")
    if not isinstance(coverage, list) or len(coverage) != 18:
        raise DatasetError("18개 공백의 1분봉 대조 기록이 없습니다.")
    for item, moment in zip(coverage, REVIEWED_GAP_STARTS):
        minute_starts = [(moment + pd.Timedelta(minutes=i)).isoformat() for i in range(5)]
        if (item.get("bar_start_kst") != moment.isoformat() or item.get("expected_minutes") != 5
                or item.get("observed_minutes") != 0 or item.get("missing_minute_starts_kst") != minute_starts):
            raise DatasetError("공백의 1분봉 재누락 진단이 일치하지 않습니다.")
    responses = review.get("responses", {})
    expected_keys = {f"MGCJ6|{resolution}|{lower.isoformat()}|{upper.isoformat()}"
                     for resolution in ("5min", "1min")}
    if not isinstance(responses, dict) or set(responses) != expected_keys:
        raise DatasetError("공백 진단에 대응하는 두 종류의 원본 응답이 없습니다.")
    gap_lower = REVIEWED_GAP_STARTS[0].tz_convert("UTC")
    gap_upper = REVIEWED_GAP_STARTS[-1].tz_convert("UTC") + STEP
    for key, pages in responses.items():
        resolution = key.split("|")[1]
        unit = STEP if resolution == "5min" else pd.Timedelta(minutes=1)
        seen = set()
        for row in _page_rows(pages, key):
            try:
                ns = int(row["window_start"])
                moment = pd.Timestamp(ns, unit="ns", tz="UTC")
                if (ns != row["window_start"] or ns % unit.value or row["ticker"] != "MGCJ6"
                        or not lower <= moment < upper or moment in seen):
                    raise ValueError("response timestamp")
            except (KeyError, ValueError, TypeError, OverflowError) as exc:
                raise DatasetError("공백 재조회 원본의 월물·시각·중복 검사가 실패했습니다.") from exc
            seen.add(moment)
            if gap_lower <= moment < gap_upper:
                raise DatasetError("공백 재조회 원본에 해당 시각의 봉이 실제로 존재합니다.")
        if diagnosis.get("received_" + resolution + "_bars") != len(seen):
            raise DatasetError("공백 진단의 응답 봉 수가 원본 페이지와 다릅니다.")
    return expected


def _source_csv(path: Path, dates: list[str], meta: dict, extended: bool) -> pd.DataFrame:
    try:
        frame = pd.read_csv(path, encoding="utf-8-sig", dtype={"ticker": str})
    except (ValueError, OSError, UnicodeError) as exc:
        raise DatasetError(f"CSV를 읽지 못했습니다: {path.name}") from exc
    required = {"start_kst", "end_kst", "start_utc"}
    if extended:
        required.update(("cme_session_date", "roll_boundary"))
    if not required.issubset(frame.columns):
        raise DatasetError(f"CSV에 필요한 시각·월물 연결 열이 없습니다: {path.name}")
    frame = _validate_bars(frame, path.name)
    try:
        recorded_start = pd.to_datetime(frame["start_kst"], utc=True, errors="raise")
        recorded_end = pd.to_datetime(frame["end_kst"], utc=True, errors="raise")
    except (TypeError, ValueError) as exc:
        raise DatasetError("CSV의 한국시간을 해석하지 못했습니다.") from exc
    if (not recorded_start.equals(frame["start_utc"])
            or not ((recorded_end - frame["start_utc"]) == STEP).all()):
        raise DatasetError("CSV의 한국시간·UTC 또는 5분 봉 길이가 일치하지 않습니다.")
    actual_dates = frame["start_utc"].dt.tz_convert(KST).dt.strftime("%Y-%m-%d")
    if sorted(actual_dates.unique().tolist()) != dates or len(frame) != meta.get("bars"):
        raise DatasetError("CSV의 날짜·봉 수가 수집 기록과 다릅니다.")
    if "roll_boundary" in frame:
        changes = frame["ticker"].ne(frame["ticker"].shift())
        changes.iloc[0] = False
        flag = frame["roll_boundary"].map(lambda x: str(x).lower())
        if not flag.isin(["true", "false"]).all() or not np.array_equal(flag.eq("true"), changes):
            raise DatasetError("CSV의 월물 교체 표시가 실제 월물 변경과 다릅니다.")
    return frame


def _load_inputs(root: Path, source: Path, reference: Path,
                 log: Callable[[str], None] | None) -> tuple[pd.DataFrame, pd.DataFrame, list[str], dict]:
    root = root.resolve()
    source = _resolve(root, source, ".csv")
    reference = _resolve(root, reference, ".json")
    _log(log, "중첩 원자료·품질 기록과 SHA-256 확인")
    root_ref = _json(reference)
    raw_path = _resolve(root, root_ref.get("raw_json", ""), ".json")
    records_by_path = {}
    visited = set()

    def track(path, expected=None):
        actual = _sha(path)
        if expected is not None and actual != expected:
            raise DatasetError(f"재사용 원자료의 저장된 SHA-256이 변경되었습니다: {path.name}")
        key = str(path.relative_to(root))
        prior = records_by_path.get(key)
        if prior is not None and prior["sha256"] != actual:
            raise DatasetError("원자료 검사 중 파일 해시가 변경되었습니다.")
        entry = {"path": key, "sha256": actual,
                 "hash_validation": "MATCHED_SAVED_SHA256" if expected is not None else "RECORDED_CURRENT_SHA256"}
        if expected is not None:
            entry["expected_sha256"] = expected
        if prior is None or expected is not None:
            records_by_path[key] = entry
        return actual

    def node(path, csv_path, reference_path=None, expected_json=None,
             expected_csv=None, expected_reference=None, parent_dates=None):
        if path in visited:
            raise DatasetError("재사용 원본 JSON의 순환 또는 중복 참조를 발견했습니다.")
        visited.add(path)
        raw_hash = track(path, expected_json)
        document = _json(path)
        meta = document.get("metadata", {})
        dates = meta.get("target_dates_kst")
        count = meta.get("trading_days")
        if (meta.get("interval") != "5min" or not isinstance(dates, list)
                or count not in (20, 120, 240) or len(dates) != count
                or dates != sorted(set(dates))
                or any(pd.Timestamp(d).dayofweek >= 5 for d in dates)):
            raise DatasetError("원자료의 20·120·240개 한국시간 평일 목록을 확인하지 못했습니다.")
        if parent_dates is not None and (not set(dates).issubset(parent_dates) or dates[-1] != max(parent_dates)):
            raise DatasetError("중첩 원자료의 날짜 범위가 상위 자료에 포함되지 않습니다.")
        csv_hash = track(csv_path, expected_csv)
        if csv_hash != meta.get("csv_sha256"):
            raise DatasetError("원본 JSON과 연결된 CSV 해시가 다릅니다.")
        linked_reference = _resolve(root, meta.get("calendar_reference", ""), ".json")
        if reference_path is not None and linked_reference != reference_path:
            raise DatasetError("원본 JSON과 지정된 품질 기록의 경로가 다릅니다.")
        track(linked_reference, expected_reference)
        ref = _json(linked_reference)
        extended = "segments" in document
        accepted = []
        if extended:
            if (meta.get("state") != "COLLECTED" or ref.get("target_dates_kst") != dates
                    or _resolve(root, ref.get("csv", ""), ".csv") != csv_path
                    or _resolve(root, ref.get("raw_json", ""), ".json") != path
                    or ref.get("quality", {}).get("csv_sha256") != csv_hash
                    or ref.get("quality", {}).get("bars") != meta.get("bars")
                    or ref.get("quality", {}).get("dates") != count):
                raise DatasetError("통합 원본 JSON·CSV·품질 기록의 연결 정보가 다릅니다.")
            accepted = _accepted_gaps(ref, csv_hash, raw_hash, dates)
        else:
            if meta.get("all_pages_received") is not True or count != 20:
                raise DatasetError("기존 20일 원본의 전체 페이지 수집이 확인되지 않았습니다.")
            if "quality" in ref:
                if (ref.get("state") != "VERIFIED" or ref["quality"].get("csv_sha256") != csv_hash
                        or ref.get("target_dates_kst") != dates):
                    raise DatasetError("기존 20일 자료의 품질 기록이 CSV와 다릅니다.")
            else:
                summary = ref.get("summary", {})
                if (summary.get("all_requested_weekdays_observed") is not True
                        or summary.get("reference_contract") != meta.get("ticker")
                        or summary.get("requested_weekdays") != count):
                    raise DatasetError("기존 20일 원본의 계약·달력 참조 내용을 확인하지 못했습니다.")
        lower = pd.Timestamp(meta["start_utc_inclusive"])
        upper = pd.Timestamp(meta["end_utc_exclusive"])
        expected_lower = pd.Timestamp(dates[0], tz=KST).tz_convert("UTC")
        expected_upper = (pd.Timestamp(dates[-1], tz=KST) + pd.Timedelta(days=1)).tz_convert("UTC")
        if lower.tzinfo is None or upper.tzinfo is None or lower != expected_lower or upper != expected_upper:
            raise DatasetError("원본 JSON의 수집 범위가 한국시간 날짜 목록과 다릅니다.")
        raw_rows = []
        if extended:
            segments = document.get("segments")
            reused = document.get("reused_sources")
            if not isinstance(segments, dict) or not segments or not isinstance(reused, list) or not reused:
                raise DatasetError("통합 원본의 수집 구간 또는 중첩 재사용 연결이 없습니다.")
            ranges = []
            for label, segment in segments.items():
                segment_lower = pd.Timestamp(segment["start_utc"])
                segment_upper = pd.Timestamp(segment["end_utc"])
                ticker = segment["ticker"]
                expected_key = f"{ticker}|{segment_lower.isoformat()}|{segment_upper.isoformat()}"
                if (segment_lower.tzinfo is None or segment_upper.tzinfo is None
                        or not lower <= segment_lower < segment_upper <= upper or label != expected_key):
                    raise DatasetError("수집 구간의 식별자·월물·시각 범위가 올바르지 않습니다.")
                if any(a < segment_upper and segment_lower < b for a, b in ranges):
                    raise DatasetError("통합 원본 JSON의 수집 구간 범위가 중첩됩니다.")
                ranges.append((segment_lower, segment_upper))
                rows = _page_rows(segment.get("pages"), str(label))
                for row in rows:
                    moment = pd.Timestamp(int(row["window_start"]), unit="ns", tz="UTC")
                    if row.get("ticker") != ticker or not segment_lower <= moment < segment_upper:
                        raise DatasetError("원본 API 봉이 요청한 월물·시각 범위를 벗어났습니다.")
                raw_rows.extend(rows)
            for item in reused:
                child_path = _resolve(root, item.get("json", ""), ".json")
                child_csv = _resolve(root, item.get("csv", ""), ".csv")
                if child_csv != child_path.with_suffix(".csv"):
                    raise DatasetError("재사용 CSV와 JSON 경로가 대응하지 않습니다.")
                child_reference = None
                if "reference" in item or "reference_sha256" in item:
                    if not item.get("reference_sha256"):
                        raise DatasetError("재사용 품질 기록의 SHA-256 연결이 없습니다.")
                    child_reference = _resolve(root, item.get("reference", ""), ".json")
                if not item.get("json_sha256") or not item.get("csv_sha256"):
                    raise DatasetError("재사용 CSV·JSON의 SHA-256 연결이 없습니다.")
                _, _, child_rows, child_meta, _ = node(
                    child_path, child_csv, child_reference, item["json_sha256"], item["csv_sha256"],
                    item.get("reference_sha256"), set(dates))
                child_lower = pd.Timestamp(child_meta["start_utc_inclusive"])
                child_upper = pd.Timestamp(child_meta["end_utc_exclusive"])
                if any(a < child_upper and child_lower < b for a, b in ranges):
                    raise DatasetError("추가 수집 범위가 재사용 원자료 범위와 중첩됩니다.")
                ranges.append((child_lower, child_upper))
                raw_rows.extend(child_rows)
        else:
            raw_rows = _page_rows(document.get("aggregate_pages"), path.name)
            if any(row.get("ticker") != meta.get("ticker") for row in raw_rows):
                raise DatasetError("기존 20일 원본에 다른 월물 봉이 들어 있습니다.")
        raw = _raw_frame(raw_rows)
        if not ((raw["start_utc"] >= lower) & (raw["start_utc"] < upper)).all():
            raise DatasetError("원본 봉 시각이 저장된 수집 범위를 벗어났습니다.")
        frame = _source_csv(csv_path, dates, meta, extended)
        date_mask = raw["start_utc"].dt.tz_convert(KST).dt.strftime("%Y-%m-%d").isin(dates)
        if len(frame) != int(date_mask.sum()):
            raise DatasetError("원본 JSON과 CSV의 한국시간 평일 봉 수가 다릅니다.")
        indexed = raw.set_index("start_utc")
        if not frame["start_utc"].isin(indexed.index).all():
            raise DatasetError("일부 CSV 봉에 대응하는 원본 JSON 봉이 없습니다.")
        matched = indexed.loc[frame["start_utc"]].reset_index()
        for field in ("ticker", *PRICE_COLUMNS, "volume", "cme_session_date", "transactions"):
            if field in frame and field in matched and not np.array_equal(matched[field].to_numpy(), frame[field].to_numpy()):
                raise DatasetError(f"CSV와 원본 JSON의 값이 다릅니다: {field}")
        if accepted:
            gap_index = pd.DatetimeIndex(pd.to_datetime(accepted, utc=True))
            if raw["start_utc"].isin(gap_index).any():
                raise DatasetError("검토된 공백 시각에 통합 원본 봉이 실제로 존재합니다.")
        return frame, raw, raw_rows, meta, accepted

    source_frame, raw, _, meta, accepted = node(raw_path, source, reference)
    dates = meta["target_dates_kst"]
    if len(dates) not in (120, 240):
        raise DatasetError("학습 원자료는 120일 또는 240일 자료여야 합니다.")
    _log(log, "토요일 새벽을 포함한 원본 분봉 병합·검사 완료")
    return source_frame, raw, dates, {
        "source_hashes": list(records_by_path.values()), "source_rows": len(source_frame),
        "raw_rows": len(raw), "raw_non_target_rows": len(raw) - len(source_frame),
        "source_quality_state": root_ref["state"], "accepted_gaps": accepted,
        "accepted_gap_policy": "ONLY_EXACT_REVIEWED_18_SLOTS_2026_02_26; SOURCE_STATE_UNCHANGED",
        "provenance_depth": "RECURSIVE_CSV_JSON_REFERENCE_HASHES; NO_DUPLICATE_OR_CYCLIC_SOURCE",
    }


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


def label_and_split(frame: pd.DataFrame, target_starts: Iterable,
                    split_dates: Mapping[str, list[str]],
                    log: Callable[[str], None] | None = None, *,
                    train_hours: str = "operating") -> tuple[pd.DataFrame, dict]:
    """완성 시점의 다음 봉 진입과 30분 뒤 종료를 구성하고 날짜 경계를 제거한다."""
    if train_hours not in ("operating", "all-day"):
        raise DatasetError("train_hours는 operating 또는 all-day여야 합니다.")
    required = {"start_utc", "ticker", "open", "_continuous_run", "_observed_count",
                "_relative_volume_history_count", "_relative_volume_history_end", *FEATURES}
    if not required.issubset(frame.columns):
        raise DatasetError("정답 생성 전에 공통 특징 계산이 필요합니다.")
    if set(split_dates) != set(SPLITS):
        raise DatasetError("학습·평가 날짜는 train과 test 두 구간으로 지정해야 합니다.")
    day_to_split = {}
    last_day = None
    for split in SPLITS:
        days = list(split_dates[split])
        if not days or days != sorted(set(days)):
            raise DatasetError("각 분할의 날짜가 중복되거나 시간순이 아닙니다.")
        if last_day is not None and days[0] <= last_day:
            raise DatasetError("학습·평가의 시간순 경계가 겹칩니다.")
        for day in days:
            if day in day_to_split:
                raise DatasetError("같은 날짜가 여러 분할에 포함되었습니다.")
            day_to_split[day] = split
        last_day = days[-1]
    data = frame.copy().reset_index(drop=True)
    start = pd.to_datetime(data["start_utc"], utc=True)
    decision = start + STEP
    entry = start.shift(-1)
    exit_time = start.shift(-7)
    entry_price = data["open"].shift(-1)
    exit_price = data["open"].shift(-7)
    local_decision = decision.dt.tz_convert(KST)
    local_entry = entry.dt.tz_convert(KST)
    local_exit = exit_time.dt.tz_convert(KST)
    base_days = start.dt.tz_convert(KST).dt.strftime("%Y-%m-%d")
    decision_days = local_decision.dt.strftime("%Y-%m-%d")
    entry_days = local_entry.dt.strftime("%Y-%m-%d")
    exit_days = local_exit.dt.strftime("%Y-%m-%d")
    base_split = base_days.map(day_to_split)
    decision_split = decision_days.map(day_to_split)
    entry_split = entry_days.map(day_to_split)
    exit_split = exit_days.map(day_to_split)
    target_starts = pd.DatetimeIndex(pd.to_datetime(list(target_starts), utc=True))
    candidate = start.isin(target_starts)
    minutes = local_decision.dt.hour * 60 + local_decision.dt.minute
    exit_minutes = local_exit.dt.hour * 60 + local_exit.dt.minute
    operating = ((local_decision.dt.dayofweek < 5) & minutes.ge(7 * 60)
                 & minutes.le(23 * 60 + 20))
    ready = data["_observed_count"] > WARMUP_BARS
    volume_ready = data["_relative_volume_history_count"] >= MIN_VOLUME_HISTORY
    finite_features = pd.Series(np.isfinite(data[list(FEATURES)].to_numpy(dtype=float)).all(axis=1), index=data.index)
    future_present = entry.notna() & exit_time.notna()
    forward_continuous = (data["_continuous_run"].eq(data["_continuous_run"].shift(-7))
                          & entry.eq(decision) & (exit_time - entry).eq(HORIZON)
                          & data["ticker"].eq(data["ticker"].shift(-7)))
    before_cutoff = (exit_days.eq(decision_days) & exit_minutes.le(23 * 60 + 50))
    within_split = (base_split.notna() & base_split.eq(decision_split)
                    & base_split.eq(entry_split) & base_split.eq(exit_split))
    train_start = pd.Timestamp(split_dates["train"][0], tz=KST).tz_convert("UTC")
    test_start = pd.Timestamp(split_dates["test"][0], tz=KST).tz_convert("UTC")
    if train_hours == "all-day":
        all_day_train = (base_split.eq("train") & decision_split.eq("train")
                         & local_decision.dt.dayofweek.lt(5))
        train_time_boundary = entry.ge(train_start) & exit_time.lt(test_start)
        # 금요일 판단의 토요일 새벽 청산도 실제 연속 봉이 있으면 포함한다.
        # 평가 시작 시각에 닿는 정답은 학습에 넣지 않는다.
        operating = operating | all_day_train
        before_cutoff = before_cutoff.where(~all_day_train, train_time_boundary)
        within_split = within_split.where(~all_day_train, train_time_boundary)
    checks = [
        ("outside_operating_hours", operating),
        ("indicator_warmup", ready),
        ("insufficient_relative_volume_history", volume_ready),
        ("nonfinite_or_unready_features", finite_features),
        ("missing_future_bars", future_present),
        ("forward_gap_or_contract_change", forward_continuous),
        ("label_exit_outside_operating_day", before_cutoff),
        ("label_crosses_split_boundary", within_split),
    ]
    remaining = candidate.copy()
    exclusions = {}
    overlapping = {}
    for reason, mask in checks:
        mask = mask.fillna(False)
        exclusions[reason] = int((remaining & ~mask).sum())
        overlapping[reason] = int((candidate & ~mask).sum())
        remaining &= mask
    _log(log, f"유효 시점과 30분 정답 확인: 대상 {int(candidate.sum()):,}행 → {int(remaining.sum()):,}행")
    if not remaining.any():
        raise DatasetError("특징 준비·운용 시간·정답 경계 검사 후 남은 학습 자료가 없습니다.")
    subset = data.loc[remaining].copy()
    result = subset[list(FEATURES)].astype(float)
    result["bar_start_kst"] = start.loc[remaining].dt.tz_convert(KST).map(lambda value: value.isoformat())
    result["decision_kst"] = local_decision.loc[remaining].map(lambda value: value.isoformat())
    result["entry_kst"] = local_entry.loc[remaining].map(lambda value: value.isoformat())
    result["exit_kst"] = local_exit.loc[remaining].map(lambda value: value.isoformat())
    result["ticker"] = subset["ticker"]
    result["split"] = base_split.loc[remaining]
    result["entry_price"] = entry_price.loc[remaining].astype(float)
    result["exit_price"] = exit_price.loc[remaining].astype(float)
    result["forward_return"] = result["exit_price"] / result["entry_price"] - 1
    result["target"] = (result["exit_price"] > result["entry_price"]).astype("int8")
    result["relative_volume_history_count"] = subset["_relative_volume_history_count"].astype("int64")
    result["volume_history_end_kst"] = subset["_relative_volume_history_end"].dt.tz_convert(KST).map(
        lambda value: value.isoformat())
    result = result.reset_index(drop=True)
    split_counts = {}
    for split in SPLITS:
        part = result.loc[result["split"] == split]
        if part.empty:
            raise DatasetError(f"특징 준비·경계 제외 후 {split} 구간에 유효한 자료가 없습니다.")
        if part["target"].nunique() < 2:
            raise DatasetError(f"{split} 구간의 정답이 한 종류뿐이어서 두 방향 비교가 불가능합니다.")
        split_counts[split] = {"rows": len(part), "dates": int(pd.to_datetime(part["decision_kst"]).dt.date.nunique()),
                               "up": int(part["target"].sum()), "non_up": int((part["target"] == 0).sum()),
                               "unchanged": int((part["exit_price"] == part["entry_price"]).sum()),
                               "first_decision_kst": part["decision_kst"].iloc[0],
                               "last_decision_kst": part["decision_kst"].iloc[-1],
                               "last_label_exit_kst": part["exit_kst"].iloc[-1],
                               "latest_relative_volume_history_kst": part["volume_history_end_kst"].max()}
    history_end = pd.to_datetime(result["volume_history_end_kst"], utc=True)
    current_day_start = pd.to_datetime(result["bar_start_kst"], utc=True).dt.tz_convert(KST).dt.normalize().dt.tz_convert("UTC")
    if not (history_end < current_day_start).all():
        raise DatasetError("최종 자료의 상대 거래량에 현재 날짜가 포함되었습니다.")
    if not ((pd.to_datetime(result["exit_kst"], utc=True)
             - pd.to_datetime(result["entry_kst"], utc=True)) == HORIZON).all():
        raise DatasetError("최종 정답의 진입~종료 간격이 30분이 아닙니다.")
    if train_hours == "all-day":
        train_result = result.loc[result["split"].eq("train")]
        if not (pd.to_datetime(train_result["exit_kst"], utc=True) < test_start).all():
            raise DatasetError("24시간 학습 정답이 평가 시작 시각에 도달했습니다.")
    audit = {"feature_columns": list(FEATURES), "feature_count": len(FEATURES),
             "candidate_rows": int(candidate.sum()), "eligible_rows": len(result),
             "excluded_rows": int(candidate.sum()) - len(result),
             "exclusion_counts_first_reason": exclusions,
             "exclusion_counts_nonexclusive": overlapping,
             "split_dates": {key: list(value) for key, value in split_dates.items()},
             "splits": split_counts,
             "time_policy": {
                 "timezone": KST,
                 "train": {"mode": train_hours,
                           "decision_weekdays_only": True,
                           "decision_hours_kst": "00:00~23:59" if train_hours == "all-day" else "07:00~23:20",
                           "label_may_cross_midnight": train_hours == "all-day",
                           "entry_not_before_kst": train_start.tz_convert(KST).isoformat(),
                           "label_exit_strictly_before_kst": test_start.tz_convert(KST).isoformat(),
                           "same_day_exit_by_kst": None if train_hours == "all-day" else "23:50"},
                 "test": {"mode": "operating", "decision_weekdays_only": True,
                          "decision_hours_kst": "07:00~23:20", "same_day_exit_by_kst": "23:50",
                          "label_may_cross_midnight": False},
                 "base_and_decision_must_belong_to_same_split": True,
                 "actual_continuous_same_contract_bars_required": True,
             },
             "label": {"entry_offset_bars": 1, "exit_offset_bars": 7,
                       "horizon_minutes_from_entry": 30, "positive": "exit_open > entry_open",
                       "zero": "exit_open <= entry_open; 보합 포함"},
             "feature_history": {"ema_warmup_excluded_observations": WARMUP_BARS,
                                 "relative_volume_max_past_weekday_slots": VOLUME_HISTORY,
                                 "relative_volume_min_past_weekday_slots": MIN_VOLUME_HISTORY,
                                 "current_date_excluded_from_volume_baseline": True},
             "invariants": {"feature_future_reference": False,
                            "relative_volume_uses_only_dates_before_current": True,
                            "label_stays_within_split": True,
                            "label_stays_within_continuous_same_contract_window": True,
                            "label_entry_to_exit_is_exactly_30_minutes": True,
                            "future_prices_excluded_from_features": True,
                            "zero_fill_applied": False},
             "notes": ["30분 정답 구간이 겹치므로 각 행은 독립 표본이나 독립 거래가 아니다.",
                       "기존 마지막 20일의 규칙 분석 이력이 있어 완전 독립 외부 평가라고 부르지 않는다."]}
    return result, audit


def build_dataset(root: Path, source: Path, reference: Path,
                  log: Callable[[str], None], *, train_hours: str = "operating") -> tuple[pd.DataFrame, dict]:
    """저장된 파일만 읽는다. API·환경파일·학습 모델에 접근하지 않는다."""
    if train_hours not in ("operating", "all-day"):
        raise DatasetError("train_hours는 operating 또는 all-day여야 합니다.")
    source_frame, raw, dates, provenance = _load_inputs(root, source, reference, log)
    _log(log, f"과거 이력 {len(raw):,}봉의 공통 입력 12개 계산")
    reviewed_gaps = provenance.get("accepted_gaps", [])
    featured = compute_features(raw, reviewed_gaps=reviewed_gaps)
    split_dates = {"train": dates[:-10], "test": dates[-10:]}
    dataset, audit = label_and_split(featured, source_frame["start_utc"], split_dates, log,
                                   train_hours=train_hours)
    audit.update(provenance)
    audit["reviewed_gap_boundaries"] = {
        "accepted_missing_bar_starts_kst": list(reviewed_gaps),
        "ema_restart_bar_starts_kst": featured.loc[featured["_reviewed_gap_reset"], "start_utc"].dt.tz_convert(KST).map(
            lambda value: value.isoformat()).tolist(),
        "ema_warmup_observations_after_restart": WARMUP_BARS,
        "normal_maintenance_and_weekend_ema_behavior_changed": False,
        "returns_volatility_and_labels_require_actual_continuity": True,
        "source_quality_state_changed": False,
    }
    _log(log, "학습·평가 자료 구성 완료: " + ", ".join(
        f"{name} {audit['splits'][name]['rows']:,}행" for name in SPLITS))
    return dataset, audit
