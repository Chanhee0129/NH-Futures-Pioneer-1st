"""MGC 120일 또는 240일 자료의 학습과 마지막 10일 평가를 연결한다."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
SOURCE_STEMS = {120: "MGC_2026-06-03_2026-11-17_120days",
                240: "MGC_2025-12-17_2026-11-17_240days"}
REQUIRED_PACKAGES = ("numpy", "pandas", "scikit-learn", "xgboost", "joblib")


class PipelineError(RuntimeError):
    pass


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def internal_path(value: str | Path) -> Path:
    path = Path(value)
    if not path.is_absolute():
        project_relative = Path.cwd() / path
        path = project_relative if project_relative.exists() else ROOT / path
    path = path.resolve()
    try:
        path.relative_to(ROOT)
    except ValueError:
        raise PipelineError("입력 파일은 week05new 내부에 있어야 합니다.") from None
    if not path.is_file():
        raise PipelineError(f"입력 파일이 없습니다: {path}")
    return path


def package_versions() -> dict:
    versions, missing = {}, []
    for name in REQUIRED_PACKAGES:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            missing.append(name)
    if missing:
        raise PipelineError("필요한 패키지: " + ", ".join(missing)
                            + "\n설치: python -m pip install -r week05new/requirements.txt")
    versions["python"] = sys.version.split()[0]
    return versions


def input_manifest(source: Path, reference: Path) -> dict:
    raw = source.with_suffix(".json")
    if not raw.exists():
        raise PipelineError("통합 CSV와 같은 이름의 원본 JSON이 필요합니다.")
    paths = {source, reference, raw}
    visited = set()

    def visit(path):
        if path in visited:
            raise PipelineError("원본 자료에 순환 또는 중복 참조가 있습니다.")
        visited.add(path)
        document = json.loads(path.read_text(encoding="utf-8-sig"))
        calendar_reference = document.get("metadata", {}).get("calendar_reference")
        if calendar_reference:
            paths.add(internal_path(calendar_reference))
        for item in document.get("reused_sources", []):
            for key in ("csv", "json", "reference"):
                if key not in item:
                    continue
                member = internal_path(item[key])
                expected = item.get(key + "_sha256")
                if not expected or file_hash(member) != expected:
                    raise PipelineError(f"재사용 원본의 {key} 해시가 다릅니다.")
                paths.add(member)
            if "json" in item:
                visit(internal_path(item["json"]))

    visit(raw)
    return {str(path.relative_to(ROOT)): {"sha256": file_hash(path), "bytes": path.stat().st_size}
            for path in sorted(paths)}


@contextmanager
def exclusive_run(path: Path):
    """종료·비정상 중단 시 운영체제가 자동 해제하는 파일 잠금."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"0")
        handle.flush()
    handle.seek(0)
    locked = False
    try:
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise PipelineError("같은 실행 폴더를 다른 프로세스가 사용 중입니다. 중복 실행을 종료하세요.") from None
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise PipelineError("같은 실행 폴더를 다른 프로세스가 사용 중입니다.") from None
        locked = True
        yield
    finally:
        if locked:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        handle.close()


class Progress:
    def __init__(self, destination: Path, heartbeat_seconds: int):
        self.path = destination
        self.start_time = time.monotonic()
        self.last_message = self.start_time
        self.number, self.title = 0, "준비"
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.heartbeat_seconds = heartbeat_seconds
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self.thread.start()

    def stage(self, number: int, title: str):
        self.number, self.title = number, title
        self.message(title)

    def message(self, message: str):
        with self.lock:
            now = time.monotonic()
            elapsed = int(now - self.start_time)
            prefix = f"[{elapsed // 60:02d}:{elapsed % 60:02d}] [{self.number}/7]"
            print(f"{prefix} {message}", flush=True)
            entry = {"time_utc": datetime.now(timezone.utc).isoformat(), "elapsed_seconds": elapsed,
                     "stage": self.number, "stage_title": self.title, "message": str(message)}
            try:
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError:
                print("진행 로그 파일 저장에 실패했습니다. 터미널 출력을 확인하세요.", file=sys.stderr, flush=True)
            self.last_message = now

    def heartbeat(self):
        if time.monotonic() - self.last_message >= self.heartbeat_seconds:
            self.message(f"{self.title}: 작업 중입니다. 다음 진행 지점을 기다립니다.")

    def _loop(self):
        while not self.stop_event.wait(self.heartbeat_seconds):
            self.heartbeat()

    def close(self):
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=2)


def validate_frame(frame, features):
    import numpy as np
    import pandas as pd
    if frame.empty:
        raise PipelineError("유효한 학습 사례가 없습니다. 제외 사유를 확인하세요.")
    required = [*features, "target", "split", "bar_start_kst", "decision_kst", "entry_kst", "exit_kst"]
    missing = [name for name in required if name not in frame]
    if missing:
        raise PipelineError("입력·정답 자료의 열이 없습니다: " + ", ".join(missing))
    if not np.isfinite(frame[list(features)].to_numpy(dtype=float)).all():
        raise PipelineError("모델 입력에 NaN 또는 무한대가 있습니다.")
    if not set(frame["target"].unique()).issubset({0, 1}):
        raise PipelineError("정답은 0 또는 1이어야 합니다.")
    moments = pd.to_datetime(frame["decision_kst"], utc=True)
    if moments.duplicated().any() or not moments.is_monotonic_increasing:
        raise PipelineError("판단 시각의 중복 또는 순서 오류가 있습니다.")
    entries = pd.to_datetime(frame["entry_kst"], utc=True)
    exits = pd.to_datetime(frame["exit_kst"], utc=True)
    if not ((moments == entries) & (exits - entries == pd.Timedelta(minutes=30))).all():
        raise PipelineError("정답 관측 시각은 실제 판단·진입 시각의 정확히 30분 뒤여야 합니다.")
    if set(frame["split"].unique()) != {"train", "test"}:
        raise PipelineError("자료는 학습·평가 두 구간으로만 나누어야 합니다.")
    for split in ("train", "test"):
        sample = frame[frame["split"] == split]
        if sample.empty:
            raise PipelineError(f"{split} 구간에 유효 사례가 없습니다.")
        if split != "test" and sample["target"].nunique() != 2:
            raise PipelineError(f"{split} 구간에 상승·비상승 두 정답이 모두 필요합니다.")
    for left, right in (("train", "test"),):
        last_exit = pd.to_datetime(frame.loc[frame["split"] == left, "exit_kst"], utc=True).max()
        first_decision = pd.to_datetime(frame.loc[frame["split"] == right, "decision_kst"], utc=True).min()
        if last_exit >= first_decision:
            raise PipelineError("학습·평가 경계에서 미래 정답 시각이 다음 구간과 겹칩니다.")


def prepare_dataset(root, source, reference, cache_dir, fingerprint, log, features, train_hours="operating"):
    import pandas as pd
    from dataset import build_dataset
    csv_path, audit_path = cache_dir / "dataset.csv", cache_dir / "dataset_audit.json"
    if csv_path.exists() and audit_path.exists():
        envelope = json.loads(audit_path.read_text(encoding="utf-8"))
        if envelope.get("fingerprint") != fingerprint or envelope.get("dataset_sha256") != file_hash(csv_path):
            raise PipelineError("저장된 학습 자료 캐시의 해시가 다릅니다. --run-name으로 새 이름을 지정하세요.")
        frame = pd.read_csv(csv_path, encoding="utf-8-sig", float_precision="round_trip")
        validate_frame(frame, features)
        log("입력·정답 캐시의 해시를 확인하여 재사용합니다.")
        return frame, envelope["audit"]
    frame, audit = build_dataset(root, source, reference, log, train_hours=train_hours)
    validate_frame(frame, features)
    temporary = csv_path.with_suffix(".csv.tmp")
    try:
        frame.to_csv(temporary, encoding="utf-8-sig", index=False, float_format="%.17g")
        temporary.replace(csv_path)
    finally:
        temporary.unlink(missing_ok=True)
    atomic_json(audit_path, {"fingerprint": fingerprint, "dataset_sha256": file_hash(csv_path), "audit": audit})
    return frame, audit


def save_state(path, fingerprint, status, stage, **extra):
    atomic_json(path, {"fingerprint": fingerprint, "status": status, "stage": stage,
                       "updated_at_utc": datetime.now(timezone.utc).isoformat(), **extra})


def run(args) -> int:
    total_days = args.trading_days
    train_days, test_days = total_days - 10, 10
    stem = SOURCE_STEMS[total_days]
    run_name = args.run_name or f"mgc_{total_days}d_train{train_days}_test{test_days}"
    if args.run_name is None and args.train_hours == "all-day":
        run_name += "_train24h"
    print(f"[준비] 패키지와 원자료를 확인합니다. {train_days}일 학습·{test_days}일 평가는 오프라인으로만 실행합니다.", flush=True)
    training_window = "평일 00:00~24:00" if args.train_hours == "all-day" else "평일 07:00~23:20"
    print(f"[준비] 학습 후보: {training_window}; 평가 후보: 평일 07:00~23:20", flush=True)
    versions = package_versions()
    from dataset import FEATURES
    from training import model_parameters, train_model
    from evaluation import evaluate_predictions, write_outputs
    import numpy as np
    source = internal_path(args.source or ROOT / "data" / "bars_5min" / (stem + "_5min.csv"))
    reference = internal_path(args.reference or ROOT / "data" / "reference" / (stem + ".json"))
    print("[준비] 원자료·원본 응답·코드의 해시를 계산합니다.", flush=True)
    parameters = model_parameters(args.jobs)
    config = {"schema": 4, "mode": "OFFLINE_TRAIN_TEST_COMPARISON_ONLY", "features": list(FEATURES),
              "horizon_minutes": 30, "threshold": 0.5, "split_days": [train_days, test_days],
              "split_names": ["train", "test"], "automatic_model_selection": False,
              "train_hours": args.train_hours,
              "sampling_hours_kst": {
                  "train": {"mode": args.train_hours, "decision_window": training_window,
                            "midnight_crossing_allowed": args.train_hours == "all-day",
                            "label_must_end_before_first_test_day": True},
                  "test": {"decision_from": "07:00", "decision_through": "23:20", "exit_by": "23:50"}},
              "jobs": args.jobs, "parameters": parameters, "versions": versions,
              "sources": input_manifest(source, reference),
              "code_sha256": {path.name: file_hash(path) for path in sorted(Path(__file__).parent.glob("*.py"))}}
    fingerprint = hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
    run_id = f"{run_name}_{fingerprint[:12]}"
    artifact_dir = ROOT / "models" / "artifacts" / run_id
    cache_dir = ROOT / "models" / "cache" / run_id
    result_dir = ROOT / "results" / "models" / run_id
    for folder in (artifact_dir, cache_dir, result_dir):
        folder.mkdir(parents=True, exist_ok=True)
    manifest_path = artifact_dir / "metadata.json"
    state_path = result_dir / "state.json"
    progress = Progress(result_dir / "progress.jsonl", args.heartbeat_seconds)
    stage = "초기화"
    with exclusive_run(artifact_dir / "run.lock"):
        progress.start()
        try:
            if manifest_path.exists():
                previous = json.loads(manifest_path.read_text(encoding="utf-8"))
                if previous.get("fingerprint") != fingerprint:
                    raise PipelineError("실행 정보가 다른 저장 폴더입니다. 다른 --run-name을 지정하세요.")
            atomic_json(manifest_path, {"run_id": run_id, "fingerprint": fingerprint, "configuration": config})
            atomic_json(ROOT / "results" / "models" / "latest.json", {
                "run_id": run_id, "results": str(result_dir.relative_to(ROOT)),
                "artifacts": str(artifact_dir.relative_to(ROOT)), "fingerprint": fingerprint})
            stage = "원자료·환경 확인"
            progress.stage(1, stage)
            save_state(state_path, fingerprint, "RUNNING", stage)
            progress.message(f"실행 구분: {run_id}; CPU 작업 수: {args.jobs}")
            stage = "입력·30분 정답 구성"
            progress.stage(2, stage)
            save_state(state_path, fingerprint, "RUNNING", stage)
            frame, audit = prepare_dataset(ROOT, source, reference, cache_dir, fingerprint, progress.message,
                                           FEATURES, train_hours=args.train_hours)
            actual_split_days = [len(audit["split_dates"][name]) for name in ("train", "test")]
            if actual_split_days != [train_days, test_days]:
                raise PipelineError("지정한 자료 일수와 실제 학습·평가 분할이 일치하지 않습니다.")
            counts = {s: int((frame["split"] == s).sum()) for s in ("train", "test")}
            progress.message("유효 행 수: " + ", ".join(f"{s}={n:,}" for s, n in counts.items()))
            save_state(state_path, fingerprint, "DATA_READY", stage, split_rows=counts)
            if args.prepare_only:
                progress.message("입력·정답 검사와 캐시 저장을 완료했습니다. 모델 학습은 실행하지 않았습니다.")
                return 0
            training_rows = frame["split"] == "train"
            X_train = frame.loc[training_rows, list(FEATURES)]
            y_train = frame.loc[training_rows, "target"].astype(int)
            models, probabilities = {}, {}
            for number, name, title in ((3, "random_forest", "랜덤포레스트 학습·저장"),
                                        (4, "xgboost", "XGBoost 학습·저장")):
                stage = title
                progress.stage(number, title)
                save_state(state_path, fingerprint, "RUNNING", stage, split_rows=counts)
                models[name] = train_model(name, X_train, y_train, artifact_dir, args.jobs,
                                           progress.message, progress.heartbeat)
                save_state(state_path, fingerprint, name.upper() + "_READY", stage, split_rows=counts)
            stage = "학습·평가 구간 예측"
            progress.stage(5, stage)
            save_state(state_path, fingerprint, "RUNNING", stage, split_rows=counts)
            for name, model in models.items():
                progress.message(f"{name}: 학습·평가 구간 예측값 계산")
                classes = np.asarray(model.classes_)
                index = np.flatnonzero(classes == 1)
                if len(index) != 1:
                    raise PipelineError(f"{name}: 상승 정답의 확률 열을 확인하지 못했습니다.")
                probabilities[name] = model.predict_proba(frame[list(FEATURES)])[:, int(index[0])]
            report = evaluate_predictions(frame, probabilities, progress.message)
            report["notes"].insert(0, f"학습 후보는 {training_window}이며, 평가는 기존과 같은 평일 07:00~23:20 판단 시점을 사용한다.")
            report["run"] = {"run_id": run_id, "fingerprint": fingerprint, "split_rows": counts,
                             "configuration": config, "dataset_audit": audit,
                             "dataset_cache": str((cache_dir / "dataset.csv").relative_to(ROOT)),
                             "artifact_directory": str(artifact_dir.relative_to(ROOT)),
                             "same_model_evaluated_without_refitting": True,
                             "trading_orders_sent": False}
            stage = "평가·비교 결과 저장"
            progress.stage(6, stage)
            save_state(state_path, fingerprint, "RUNNING", stage, split_rows=counts)
            write_outputs(frame, probabilities, report, result_dir, progress.message)
            stage = "저장 모델·재현 정보 정리"
            progress.stage(7, stage)
            model_files = {"random_forest": artifact_dir / "random_forest.joblib",
                           "xgboost": artifact_dir / "xgboost.json"}
            saved = {name: {"path": str(path.relative_to(ROOT)), "sha256": file_hash(path)}
                     for name, path in model_files.items()}
            atomic_json(artifact_dir / "model_manifest.json", {
                "run_id": run_id, "fingerprint": fingerprint,
                "comparison_protocol": report["comparison_protocol"], "models": saved,
                "features": list(FEATURES), "threshold": 0.5,
                "train_hours": args.train_hours, "evaluation_hours": "OPERATING_07_00_TO_23_20_KST",
                "label": "next_open_to_open_30_minutes_later_up_vs_non_up",
                "training_scope": f"FIRST_{train_days}_DAYS_ONLY_NO_FULL_{total_days}_DAY_REFIT",
                "metadata": str(manifest_path.relative_to(ROOT)),
                "note": "두 모델을 모두 저장하고 평가 결과만 비교한다. 실제 주문 연결은 이 명령에 포함되지 않음."})
            save_state(state_path, fingerprint, "COMPLETE", stage, automatic_model_selection=False,
                       split_rows=counts, summary=str((result_dir / "summary.md").relative_to(ROOT)))
            progress.message("완료: 랜덤포레스트·XGBoost의 10일 평가 결과 비교·저장")
            progress.message(f"비교 결과: {result_dir / 'summary.md'}")
            progress.message(f"저장 모델: {artifact_dir}")
            return 0
        except BaseException as exc:
            interrupted = isinstance(exc, KeyboardInterrupt)
            error = "사용자가 중단했습니다." if interrupted else f"{type(exc).__name__}: {exc}"
            details = traceback.format_exc()
            try:
                (result_dir / "error.log").write_text(details, encoding="utf-8")
                save_state(state_path, fingerprint, "INTERRUPTED" if interrupted else "FAILED", stage,
                           error=error, error_log="error.log")
            except OSError:
                pass
            progress.message(error)
            progress.message("같은 명령으로 다시 실행하면 완료 단계와 마지막 정상 체크포인트를 재사용합니다.")
            progress.message(f"오류 기록: {result_dir / 'error.log'}")
            raise
        finally:
            progress.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trading-days", type=int, choices=(120, 240), default=240, help="자료 일수; 마지막 10일 평가, 기본 240")
    parser.add_argument("--train-hours", choices=("operating", "all-day"), default="operating",
                        help="학습 후보 시각: operating은 07:00~23:20, all-day는 평일 24시간; 평가 시간은 기존 유지")
    parser.add_argument("--source", help="선택한 자료 일수의 기본 CSV 대신 사용할 파일")
    parser.add_argument("--reference", help="선택한 자료 일수의 기본 품질 기록 대신 사용할 파일")
    parser.add_argument("--run-name", help="재개할 실행 이름; 생략하면 자료 일수에 따라 자동 지정")
    parser.add_argument("--prepare-only", action="store_true", help="입력·정답만 확인하여 캐시에 저장하고 학습하지 않음")
    parser.add_argument("--jobs", type=int, default=max(1, min(4, os.cpu_count() or 1)), help="CPU 병렬 작업 수; 기본 최대 4")
    parser.add_argument("--heartbeat-seconds", type=int, default=15, help="진행 로그가 없을 때 상태를 표시할 간격")
    args = parser.parse_args()
    if args.run_name is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", args.run_name):
        parser.error("실행 이름은 영문·숫자·밑줄·하이픈 1~48자로 지정하세요.")
    if not 1 <= args.jobs <= max(1, os.cpu_count() or 1):
        parser.error("CPU 작업 수는 1~현재 CPU 수 사이로 지정하세요.")
    if not 5 <= args.heartbeat_seconds <= 60:
        parser.error("진행 표시 간격은 5~60초로 지정하세요.")
    try:
        return run(args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"실행 중단: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
