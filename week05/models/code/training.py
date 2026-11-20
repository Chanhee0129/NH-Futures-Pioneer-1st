"""고정된 학습 구간에서 두 분류기를 학습하고 원자적으로 저장한다."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Callable


class TrainingError(RuntimeError):
    """손상된 모델이나 호환되지 않는 체크포인트를 발견했을 때의 오류."""


def model_parameters(jobs: int) -> dict:
    if not isinstance(jobs, int) or isinstance(jobs, bool) or jobs < 1:
        raise TrainingError("CPU 작업 수는 1 이상의 정수여야 합니다.")
    return {
        "random_forest": {
            "n_estimators": 300,
            "max_depth": 6,
            "min_samples_leaf": 30,
            "max_features": "sqrt",
            "class_weight": None,
            "random_state": 42,
            "n_jobs": jobs,
            "warm_start": True,
        },
        "xgboost": {
            "n_estimators": 300,
            "max_depth": 3,
            "learning_rate": 0.05,
            "subsample": 1.0,
            "colsample_bytree": 1.0,
            "reg_lambda": 5.0,
            "min_child_weight": 10,
            "tree_method": "hist",
            "device": "cpu",
            "random_state": 42,
            "n_jobs": jobs,
            "objective": "binary:logistic",
            "eval_metric": "logloss",
            "verbosity": 0,
        },
    }


def _training_signature(X, y, parameters: dict) -> tuple[str, list[str]]:
    """부분 모델에 다른 학습 행이나 다른 설정을 이어 붙이는 것을 막는다."""
    import numpy as np

    if not hasattr(X, "columns") or len(X) == 0:
        raise TrainingError("학습 입력은 비어 있지 않은 DataFrame이어야 합니다.")
    columns = list(X.columns)
    if not columns or any(not isinstance(c, str) for c in columns) or len(set(columns)) != len(columns):
        raise TrainingError("특징 이름은 중복되지 않는 문자열이어야 합니다.")
    try:
        values = np.asarray(X, dtype="<f8", order="C")
        labels = np.asarray(y, dtype="<f8")
    except (ValueError, TypeError) as exc:
        raise TrainingError("학습 입력과 정답은 숫자여야 합니다.") from exc
    if values.ndim != 2 or labels.ndim != 1 or len(values) != len(labels):
        raise TrainingError("학습 입력과 정답의 행 수 또는 차원이 다릅니다.")
    if not np.isfinite(values).all() or not np.isfinite(labels).all():
        raise TrainingError("학습 자료에 결측값 또는 무한대가 남아 있습니다.")
    if set(np.unique(labels).tolist()) != {0.0, 1.0}:
        raise TrainingError("학습 정답에는 상승 1과 비상승 0이 모두 있어야 합니다.")
    # 작업 스레드 수만 바꿔 재개하는 것은 학습 문제를 바꾸지 않는다.
    semantic_parameters = {k: v for k, v in parameters.items() if k != "n_jobs"}
    digest = hashlib.sha256()
    digest.update(json.dumps({"format": 1, "columns": columns, "shape": values.shape,
                              "parameters": semantic_parameters},
                             sort_keys=True, ensure_ascii=True).encode("ascii"))
    digest.update(values.tobytes(order="C"))
    digest.update(labels.astype("u1").tobytes())
    return digest.hexdigest(), columns


def _atomic_joblib(model, path: Path) -> None:
    import joblib

    temporary = path.with_name(path.stem + ".tmp" + path.suffix)
    try:
        joblib.dump(model, temporary, compress=1)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _atomic_xgb(model, path: Path) -> None:
    # 임시 파일도 .json 확장자를 유지해 저장 형식이 바뀌지 않게 한다.
    temporary = path.with_name(path.stem + ".tmp" + path.suffix)
    try:
        model.save_model(str(temporary))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _pulse(heartbeat: Callable | None) -> None:
    if heartbeat is not None:
        heartbeat()


def _validate_rf(model, signature: str, columns: list[str], target: int, *, final: bool) -> int:
    import numpy as np
    from sklearn.ensemble import RandomForestClassifier

    if not isinstance(model, RandomForestClassifier):
        raise TrainingError("랜덤포레스트 저장 파일의 모델 종류가 다릅니다.")
    count = len(getattr(model, "estimators_", []))
    if not 1 <= count <= target or (final and count != target):
        raise TrainingError("랜덤포레스트 저장 파일의 나무 수가 올바르지 않습니다.")
    if getattr(model, "_week05_training_signature", None) != signature:
        raise TrainingError("랜덤포레스트의 학습 자료 또는 설정이 현재 실행과 다릅니다.")
    if list(getattr(model, "feature_names_in_", [])) != columns:
        raise TrainingError("랜덤포레스트 저장 파일의 특징 이름 또는 순서가 다릅니다.")
    if not np.array_equal(getattr(model, "classes_", []), [0, 1]):
        raise TrainingError("랜덤포레스트 저장 파일의 정답 클래스가 다릅니다.")
    if model.n_estimators != count:
        raise TrainingError("랜덤포레스트 설정과 실제 저장된 나무 수가 다릅니다.")
    return count


def _load_rf(path: Path, signature: str, columns: list[str], target: int, *, final: bool):
    import joblib

    try:
        model = joblib.load(path)
        _validate_rf(model, signature, columns, target, final=final)
        return model
    except TrainingError:
        raise
    except Exception as exc:
        raise TrainingError(
            f"랜덤포레스트 파일을 읽지 못했습니다: {path.name}. "
            "손상 파일은 덮어쓰지 않았습니다. 새 실행 폴더로 다시 시작하세요."
        ) from exc


def _train_rf(X, y, destination: Path, parameters: dict, signature: str,
              columns: list[str], log: Callable, heartbeat: Callable | None):
    from sklearn.ensemble import RandomForestClassifier

    final_path = destination / "random_forest.joblib"
    partial_path = destination / "random_forest.partial.joblib"
    target = parameters["n_estimators"]
    if final_path.exists():
        model = _load_rf(final_path, signature, columns, target, final=True)
        log(f"랜덤포레스트: 저장된 완료 모델 재사용 ({target}/{target}개 나무)")
        return model
    if partial_path.exists():
        model = _load_rf(partial_path, signature, columns, target, final=False)
        completed = len(model.estimators_)
        model.set_params(n_jobs=parameters["n_jobs"])
        log(f"랜덤포레스트: 체크포인트 {completed}/{target}개 나무부터 재개")
    else:
        model = RandomForestClassifier(**parameters)
        model._week05_training_signature = signature
        completed = 0
        log(f"랜덤포레스트: 학습 시작 (0/{target}개 나무)")
    while completed < target:
        _pulse(heartbeat)
        next_count = min(target, completed + 50)
        model.set_params(n_estimators=next_count)
        model.fit(X, y)
        completed = _validate_rf(model, signature, columns, target, final=False)
        _atomic_joblib(model, partial_path)
        log(f"랜덤포레스트: {completed}/{target}개 나무 학습·저장 완료 ({completed / target:.0%})")
        _pulse(heartbeat)
    _atomic_joblib(model, final_path)
    saved = _load_rf(final_path, signature, columns, target, final=True)
    partial_path.unlink(missing_ok=True)
    log(f"랜덤포레스트: 최종 모델 저장 완료 — {final_path.name}")
    return saved


def _validate_booster(booster, signature: str, columns: list[str], target: int, *, final: bool) -> int:
    count = booster.num_boosted_rounds()
    if not 1 <= count <= target or (final and count != target):
        raise TrainingError("XGBoost 저장 파일의 부스팅 횟수가 올바르지 않습니다.")
    if booster.attr("week05_training_signature") != signature:
        raise TrainingError("XGBoost의 학습 자료 또는 설정이 현재 실행과 다릅니다.")
    if booster.feature_names != columns or booster.num_features() != len(columns):
        raise TrainingError("XGBoost 저장 파일의 특징 이름 또는 순서가 다릅니다.")
    config = json.loads(booster.save_config())
    if config["learner"]["objective"]["name"] != "binary:logistic":
        raise TrainingError("XGBoost 저장 파일의 예측 목표가 다릅니다.")
    return count


def _load_booster(path: Path, signature: str, columns: list[str], target: int, *, final: bool):
    import xgboost as xgb

    try:
        booster = xgb.Booster()
        booster.load_model(str(path))
        _validate_booster(booster, signature, columns, target, final=final)
        return booster
    except TrainingError:
        raise
    except Exception as exc:
        raise TrainingError(
            f"XGBoost 파일을 읽지 못했습니다: {path.name}. "
            "손상 파일은 덮어쓰지 않았습니다. 새 실행 폴더로 다시 시작하세요."
        ) from exc


def _load_xgb_classifier(path: Path, parameters: dict, signature: str, columns: list[str]):
    import xgboost as xgb

    _load_booster(path, signature, columns, parameters["n_estimators"], final=True)
    try:
        model = xgb.XGBClassifier(**parameters)
        model.load_model(str(path))
        _validate_booster(model.get_booster(), signature, columns,
                          parameters["n_estimators"], final=True)
        return model
    except TrainingError:
        raise
    except Exception as exc:
        raise TrainingError(f"XGBoost 분류기로 완료 모델을 읽지 못했습니다: {path.name}") from exc


def _train_xgb(X, y, destination: Path, parameters: dict, signature: str,
               columns: list[str], log: Callable, heartbeat: Callable | None):
    import xgboost as xgb

    final_path = destination / "xgboost.json"
    partial_path = destination / "xgboost.partial.json"
    target = parameters["n_estimators"]
    if final_path.exists():
        model = _load_xgb_classifier(final_path, parameters, signature, columns)
        log(f"XGBoost: 저장된 완료 모델 재사용 ({target}/{target}회)")
        return model
    if partial_path.exists():
        booster = _load_booster(partial_path, signature, columns, target, final=False)
        completed = booster.num_boosted_rounds()
        log(f"XGBoost: 체크포인트 {completed}/{target}회부터 재개")
    else:
        booster, completed = None, 0
        log(f"XGBoost: 학습 시작 (0/{target}회)")

    class SaveProgress(xgb.callback.TrainingCallback):
        def after_iteration(self, current, epoch, evals_log):
            _pulse(heartbeat)
            rounds = current.num_boosted_rounds()
            if rounds % 50 == 0 or rounds == target:
                current.set_attr(week05_training_signature=signature)
                _atomic_xgb(current, partial_path)
                log(f"XGBoost: {rounds}/{target}회 학습·저장 완료 ({rounds / target:.0%})")
            return False

    if completed < target:
        remaining_parameters = dict(parameters)
        remaining_parameters["n_estimators"] = target - completed
        # 학습에 검증·평가 자료를 전달하지 않는다. 진행 콜백만 사용한다.
        model = xgb.XGBClassifier(**remaining_parameters, callbacks=[SaveProgress()])
        _pulse(heartbeat)
        model.fit(X, y, xgb_model=booster, verbose=False)
        model.get_booster().set_attr(week05_training_signature=signature)
        _validate_booster(model.get_booster(), signature, columns, target, final=True)
        # 재개 시의 잔여 횟수가 완료 모델의 설정으로 남지 않게 한다.
        model.set_params(n_estimators=target, callbacks=None)
        _atomic_xgb(model, final_path)
    else:
        # 마지막 체크포인트 저장 뒤 중단됐다면 추가 학습 없이 분류기로 저장한다.
        model = xgb.XGBClassifier(**parameters)
        model.load_model(str(partial_path))
        _validate_booster(model.get_booster(), signature, columns, target, final=True)
        _atomic_xgb(model, final_path)
    saved = _load_xgb_classifier(final_path, parameters, signature, columns)
    partial_path.unlink(missing_ok=True)
    _pulse(heartbeat)
    log(f"XGBoost: 최종 모델 저장 완료 — {final_path.name}")
    return saved


def train_model(name: str, X_train, y_train, artifact_dir: Path, jobs: int,
                log: Callable[[str], None], heartbeat: Callable[[], None] | None = None):
    """학습 자료만 받아 고정 모델을 학습하거나 같은 실행의 체크포인트를 재개한다.

    전체 실행의 원자료·코드·라이브러리 버전 지문과 폴더 잠금은 상위 파이프라인이
    관리한다. 이 모듈은 체크포인트 안에도 학습 행·열 순서·정답·설정 지문을 남긴다.
    중단 후 최대 49개 나무/라운드를 다시 계산할 수 있다.
    """
    all_parameters = model_parameters(jobs)
    if name not in all_parameters:
        raise TrainingError(f"지원하지 않는 모델 이름입니다: {name}")
    parameters = all_parameters[name]
    signature, columns = _training_signature(X_train, y_train, parameters)
    destination = Path(artifact_dir)
    destination.mkdir(parents=True, exist_ok=True)
    _pulse(heartbeat)
    if name == "random_forest":
        return _train_rf(X_train, y_train, destination, parameters, signature, columns, log, heartbeat)
    return _train_xgb(X_train, y_train, destination, parameters, signature, columns, log, heartbeat)
