"""같은 학습·평가 구간에서 두 모델의 방향 분류 결과를 비교해 저장한다."""

import csv
from datetime import timedelta, timezone
import io
import json
from pathlib import Path


MODEL_ORDER = ("random_forest", "xgboost")
SPLITS = ("train", "test")
THRESHOLD = 0.5
METADATA_COLUMNS = (
    "bar_start_kst", "decision_kst", "entry_kst", "exit_kst", "ticker", "split",
    "entry_price", "exit_price", "forward_return", "target",
)
KST = timezone(timedelta(hours=9))


class EvaluationError(RuntimeError):
    pass


def _checked_inputs(frame, probabilities):
    import numpy as np
    import pandas as pd

    missing = sorted(set(METADATA_COLUMNS) - set(frame.columns))
    if missing:
        raise EvaluationError("평가 자료에 필요한 열이 없습니다: " + ", ".join(missing))
    if not len(frame):
        raise EvaluationError("평가할 유효 행이 없습니다.")
    if set(probabilities) != set(MODEL_ORDER):
        raise EvaluationError("랜덤포레스트와 XGBoost의 예측을 모두 전달해야 합니다.")
    target_values = np.asarray(frame["target"])
    if not np.isin(target_values, (0, 1)).all():
        raise EvaluationError("정답은 상승 1 또는 비상승 0이어야 합니다.")
    target = target_values.astype("int8")
    returns = np.asarray(frame["forward_return"], dtype="float64")
    if not np.isfinite(returns).all():
        raise EvaluationError("미래 수익률에 유효하지 않은 값이 있습니다.")
    if not np.array_equal((returns > 0).astype("int8"), target):
        raise EvaluationError("미래 수익률의 부호와 상승·비상승 정답이 일치하지 않습니다.")
    split = np.asarray(frame["split"].astype(str))
    if set(split) != set(SPLITS):
        raise EvaluationError("학습과 평가 두 구간만 있어야 합니다.")
    decision = pd.to_datetime(frame["decision_kst"], utc=True, errors="raise")
    if decision.isna().any() or not decision.is_monotonic_increasing or decision.duplicated().any():
        raise EvaluationError("판단 시각은 중복 없이 시간순으로 정렬되어야 합니다.")
    days = decision.dt.tz_convert(KST).dt.strftime("%Y-%m-%d").to_numpy()
    normalized = {}
    for name in MODEL_ORDER:
        values = np.asarray(probabilities[name], dtype="float64")
        if values.ndim == 2 and values.shape == (len(frame), 2):
            values = values[:, 1]
        if values.shape != (len(frame),):
            raise EvaluationError(f"{name}의 예측 수와 자료 행 수가 일치하지 않습니다.")
        if not np.isfinite(values).all() or ((values < 0) | (values > 1)).any():
            raise EvaluationError(f"{name}의 상승 확률은 유한한 0~1 값이어야 합니다.")
        normalized[name] = values
    return target, returns, split, days, normalized


def _metrics(target, probability, returns, forced_class=None):
    import numpy as np
    from sklearn.metrics import roc_auc_score

    if not len(target):
        raise EvaluationError("빈 구간의 지표를 계산할 수 없습니다.")
    predicted = ((probability >= THRESHOLD).astype("int8") if forced_class is None
                 else np.full(len(target), forced_class, dtype="int8"))
    positive = target == 1
    predicted_positive = predicted == 1
    tp = int(np.count_nonzero(positive & predicted_positive))
    tn = int(np.count_nonzero(~positive & ~predicted_positive))
    fp = int(np.count_nonzero(~positive & predicted_positive))
    fn = int(np.count_nonzero(positive & ~predicted_positive))
    positives, negatives = tp + fn, tn + fp

    def ratio(numerator, denominator):
        return float(numerator / denominator) if denominator else None

    recall_up = ratio(tp, positives)
    recall_nonup = ratio(tn, negatives)
    both_classes = bool(positives and negatives)
    clipped = np.clip(probability, 1e-15, 1 - 1e-15)
    signed_return = np.where(predicted_positive, returns, -returns)
    return {
        "samples": int(len(target)),
        "up_samples": positives,
        "nonup_samples": negatives,
        "flat_samples": int(np.count_nonzero(returns == 0)),
        "accuracy": float(np.mean(predicted == target)),
        "balanced_accuracy": float((recall_up + recall_nonup) / 2) if both_classes else None,
        "roc_auc": float(roc_auc_score(target, probability)) if both_classes else None,
        "precision_up": ratio(tp, tp + fp),
        "recall_up": recall_up,
        "precision_nonup": ratio(tn, tn + fn),
        "recall_nonup": recall_nonup,
        "tp": tp, "tn": tn, "fp": fp, "fn": fn,
        "predicted_up": int(np.count_nonzero(predicted_positive)),
        "predicted_nonup": int(np.count_nonzero(~predicted_positive)),
        "predicted_up_share": float(np.mean(predicted_positive)),
        "log_loss": float(-np.mean(target * np.log(clipped) + (1 - target) * np.log(1 - clipped))),
        "brier_score": float(np.mean((probability - target) ** 2)),
        "mean_forward_return": float(np.mean(returns)),
        "mean_signed_forward_return": float(np.mean(signed_return)),
    }


def evaluate_predictions(frame, probabilities, log):
    """학습 지표는 진단용으로, 평가 지표는 두 모델의 나란한 비교로 계산한다."""
    import numpy as np

    target, returns, splits, days, values = _checked_inputs(frame, probabilities)
    train_mask = splits == "train"
    if len(np.unique(target[train_mask])) < 2:
        raise EvaluationError("학습 구간에는 상승과 비상승 정답이 모두 필요합니다.")

    log("같은 학습·평가 구간에서 두 모델의 분류 지표를 계산합니다.")

    up_prior = float(np.mean(target[train_mask]))
    majority_class = int(up_prior > 0.5)  # 같은 수이면 비상승 0.
    baseline_probability = np.full(len(frame), up_prior, dtype="float64")
    comparison, daily = [], []
    models_with_baseline = (*MODEL_ORDER, "majority_baseline")
    for name in models_with_baseline:
        is_baseline = name == "majority_baseline"
        probability = baseline_probability if is_baseline else values[name]
        forced_class = majority_class if is_baseline else None
        for split in SPLITS:
            mask = splits == split
            metrics = _metrics(target[mask], probability[mask], returns[mask], forced_class)
            comparison.append({"model": name, "split": split, **metrics})
            for day in sorted(set(days[mask])):
                day_mask = mask & (days == day)
                daily.append({"model": name, "split": split, "date_kst": str(day),
                              **_metrics(target[day_mask], probability[day_mask], returns[day_mask], forced_class)})
        log(f"구간·날짜별 지표 계산 완료: {name}")

    return {
        "comparison_protocol": {
            "mode": "TRAIN_THEN_TEST",
            "validation_used": False,
            "automatic_model_selection": False,
            "ranking_applied": False,
            "prediction_threshold": THRESHOLD,
            "threshold_tuned": False,
            "reporting_order": list(MODEL_ORDER),
            "training_metrics_role": "DIAGNOSTIC_ONLY",
            "purpose": "같은 학습 자료로 학습한 두 모델을 같은 평가 구간에서 나란히 보고한다.",
        },
        "baseline": {"name": "majority_baseline", "training_up_share": up_prior,
                     "predicted_class": majority_class, "tie_break_class": 0,
                     "probability_basis": "학습 구간의 상승 비중. 예측 클래스는 학습 다수 정답이며 동률이면 0."},
        "comparison": comparison,
        "daily_metrics": daily,
        "notes": [
            "정답 0은 하락과 보합을 포함한 비상승이다. 보합 건수를 별도로 표시한다.",
            "균형정확도와 AUC는 상승·비상승이 모두 있는 구간에서만 계산한다. 계산 불가 값은 null로 저장한다.",
            "별도 검증 구간 없이 두 모델을 같은 학습 구간으로 학습하고 같은 평가 구간에 적용했다.",
            "평가 결과는 나란히 비교해 보고하며 자동 우승 모델 선택·순위 부여·주문을 수행하지 않는다.",
            "학습 구간의 지표는 학습 적합 정도를 보는 진단값이며 이후 성능의 근거로 사용하지 않는다.",
            "5분마다 만든 30분 정답은 서로 겹친다. 행 수를 독립적인 관측·거래 횟수로 해석하지 않는다.",
            "방향을 반영한 평균 수익률은 가격 변화 진단값이다. 실제 매매·거래비용·손절을 반영한 손익이 아니다.",
            "이 과정은 분류 평가이며 주문·포지션 운용·모델 재학습을 실행하지 않는다.",
        ],
    }


def _atomic_text(path, text, encoding="utf-8"):
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        with temporary.open("w", encoding=encoding, newline="") as stream:
            stream.write(text)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _write_rows(path, rows):
    if not rows:
        raise EvaluationError("저장할 결과 행이 없습니다.")
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    _atomic_text(path, stream.getvalue(), encoding="utf-8-sig")


def _format(value, percent=True):
    if value is None:
        return "계산 불가"
    return f"{value:.2%}" if percent else f"{value:.4f}"


def _summary_markdown(report):
    labels = {"random_forest": "랜덤포레스트", "xgboost": "XGBoost", "majority_baseline": "학습 다수 정답 기준"}
    lines = ["# MGC 30분 방향 예측 결과", "",
             "시간순 학습 후 같은 평가 구간에 적용한 두 모델의 결과다.",
             "별도 검증 구간과 자동 우승 모델 선택은 없으며, 표 순서는 성능 순위가 아니다.", "",
             "## 평가 구간 비교", "",
             "| 모델 | 행 수 | 정확도 | 균형정확도 | AUC | 상승 예측 비중 | 보합 수 |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for row in report["comparison"]:
        if row["split"] != "test":
            continue
        lines.append(f"| {labels.get(row['model'], row['model'])} | "
                     f"{row['samples']:,} | {_format(row['accuracy'])} | {_format(row['balanced_accuracy'])} | "
                     f"{_format(row['roc_auc'], False)} | {_format(row['predicted_up_share'])} | {row['flat_samples']:,} |")
    lines.extend(["", "## 학습 적합 진단", "",
                  "아래 수치는 학습 자료에 대한 결과이며 평가 구간의 성능과 구분한다.", "",
                  "| 모델 | 행 수 | 정확도 | 균형정확도 | AUC |",
                  "|---|---:|---:|---:|---:|"])
    for row in report["comparison"]:
        if row["split"] != "train":
            continue
        lines.append(f"| {labels.get(row['model'], row['model'])} | {row['samples']:,} | "
                     f"{_format(row['accuracy'])} | {_format(row['balanced_accuracy'])} | "
                     f"{_format(row['roc_auc'], False)} |")
    lines.extend(["", "## 해석 범위", ""])
    lines.extend("- " + note for note in report["notes"])
    lines.extend(["", "## 파일", "", "- `comparison.csv`: 모델·구간별 지표",
                  "- `daily_metrics.csv`: 날짜별 지표", "- `predictions.csv`: 각 유효 행의 정답·예측·확률",
                  "- `summary.json`: 비교 절차와 전체 결과·실행 정보", ""])
    return "\n".join(lines)


def write_outputs(frame, probabilities, report, output_dir, log):
    """보고서와 예측을 지정한 결과 폴더에만 원자적으로 저장한다."""
    target, returns, splits, days, values = _checked_inputs(frame, probabilities)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    _write_rows(destination / "comparison.csv", report["comparison"])
    _write_rows(destination / "daily_metrics.csv", report["daily_metrics"])
    predictions = frame.loc[:, list(METADATA_COLUMNS)].copy()
    for name in MODEL_ORDER:
        predictions[name + "_probability_up"] = values[name]
        predictions[name + "_prediction"] = (values[name] >= THRESHOLD).astype("int8")
    predictions["majority_baseline_prediction"] = report["baseline"]["predicted_class"]
    # pandas 객체의 repr 대신 CSV를 사용하여 시각·숫자를 명시적인 열로 유지한다.
    _atomic_text(destination / "predictions.csv", predictions.to_csv(index=False, lineterminator="\n"), "utf-8-sig")
    _atomic_text(destination / "summary.json", json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    _atomic_text(destination / "summary.md", _summary_markdown(report))
    log("비교표·날짜별 지표·예측·요약 저장 완료")
