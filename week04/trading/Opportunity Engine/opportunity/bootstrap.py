"""실제 웹소켓 관측을 기준으로 과거 자료를 검증하고 새 엔진을 준비한다."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re

from .io import read_jsonl
from .models import KST, PairSnapshot, parse_time


def read_reference(path, config, now, *, minimum_bars=3):
    """호가 갱신 중복을 제거한다. 가상 자료나 다른 종목을 검증 근거로 쓰지 않는다."""
    path, now = Path(path), parse_time(now)
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("reference_too_large")
    unique = {}
    for line, data, error in read_jsonl(path):
        if line > 100000:
            raise ValueError("reference_too_large")
        if error:
            raise ValueError("invalid_reference_record")
        row = PairSnapshot.from_dict(data)
        if row.data_kind != "live_market" or row.source != "NH_DOMESTIC_DEMO_WS":
            continue
        if (row.naver.symbol, row.index.symbol) != (config.naver.symbol, config.index.symbol):
            continue
        stamp = row.naver.bar_end
        if stamp != row.index.bar_end or stamp.second or stamp.microsecond:
            raise ValueError("unaligned_reference_bar")
        if stamp > now - timedelta(seconds=2) or row.observed_at > now or row.observed_at < stamp:
            continue
        if stamp.date() < (now - timedelta(days=6)).date():
            continue
        if min(row.naver.volume, row.index.volume) <= 0:
            continue
        old = unique.get(stamp)
        if old is not None:
            before = (old.naver.close, old.naver.volume, old.index.close, old.index.volume)
            after = (row.naver.close, row.naver.volume, row.index.close, row.index.volume)
            if before != after:
                raise ValueError("conflicting_reference_bar")
        else:
            unique[stamp] = row
    if len(unique) < minimum_bars:
        raise ValueError("insufficient_reference_bars")
    return [unique[stamp] for stamp in sorted(unique)[-40:]]


def find_reference(base, config, now, explicit_path=None):
    if explicit_path:
        path = Path(explicit_path)
        return [path], read_reference(path, config, now)
    directory = Path(base) / "results"
    patterns = ("domestic_demo_websocket_*/observations.jsonl",
                "approved_pipeline_demo_*/observations.jsonl",
                "approved_pipeline_paper_*/observations.jsonl")
    def chronological(path):
        # 실행 종류의 접두사와 무관하게 폴더의 실제 날짜·시각 순으로 비교한다.
        stamp = re.search(r"_(\d{8})(?:_(\d{6}))?", path.parent.name)
        return (stamp.group(1), stamp.group(2) or "", str(path)) if stamp else ("", "", str(path))
    paths = sorted({path for pattern in patterns for path in directory.glob(pattern)},
                   key=chronological, reverse=True)
    chosen, unique = [], {}
    for path in paths[:20]:
        try:
            rows = read_reference(path, config, now, minimum_bars=1)
        except (ValueError, KeyError, TypeError, OSError, OverflowError):
            continue
        chosen.append(path)
        for row in rows:
            stamp = row.naver.bar_end
            old = unique.get(stamp)
            if old is not None:
                before = (old.naver.close, old.naver.volume, old.index.close, old.index.volume)
                after = (row.naver.close, row.naver.volume, row.index.close, row.index.volume)
                if before != after:
                    raise ValueError("conflicting_reference_bar")
            else:
                unique[stamp] = row
    if len(unique) < 3:
        raise ValueError("no_verified_websocket_reference")
    # REST의 최근 구간 반영이 늦더라도 이전 실측 구간으로 검증할 수 있다.
    # 현재 가격으로 과거 값을 대체하지 않고 각 봉의 실제 시각을 유지한다.
    return chosen, [unique[stamp] for stamp in sorted(unique)]


def record_seed(stream, recorder, rows, at):
    """검증·적재에 성공한 과거 자료만 별도 저장하고 재생 가능한 초기 이벤트를 남긴다."""
    result = stream.engine.seed_history(rows, at)
    # 엔진이 제거한 과거 호가와 잘린 오래된 표본은 다시 저장하지 않는다.
    stored = [row.to_dict() for row in stream.engine.history]
    path = recorder.directory / "warmup_history.jsonl"
    with path.open("x", encoding="utf-8") as handle:
        for row in stored:
            handle.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    recorder.emit("ws_messages", {"event": "history_seed", "received_at": at.isoformat(), "rows": stored})
    recorder.emit("events", result)
    return result


def same_session_history_cache(base, config, now, reference):
    """당일 적재 성공 기록과 실제 완료 WS 봉만 재사용한다. 외부 요청은 하지 않는다."""
    from .engine import OpportunityEngine

    now = parse_time(now)
    if not reference:
        return None
    required = max(60, config.baseline_window)
    paths = sorted((Path(base) / "results").glob("*/warmup_report.json"),
                   key=lambda path: path.stat().st_mtime, reverse=True)
    for report_path in paths:
        try:
            if report_path.stat().st_size > 10 * 1024 * 1024:
                continue
            report = json.loads(report_path.read_text(encoding="utf-8-sig"))
            started = parse_time(report["started_at"])
            completed = parse_time(report["completed_at"])
            detail, seed = report["history"], report["seed"]
            if (report.get("history_loaded") is not True or detail.get("status") != "ready"
                    or detail.get("sufficient_samples") is not True
                    or started.date() != now.date() or not started <= completed <= now
                    or seed.get("status") != "history_seeded"):
                continue
            path = report_path.parent / "warmup_history.jsonl"
            if not path.is_file() or path.stat().st_size > 64 * 1024 * 1024:
                continue
            raw = path.read_bytes()
            digest = sha256(raw).hexdigest()
            if report.get("warmup_history_sha256", digest) != digest:
                continue
            rows = [PairSnapshot.from_dict(json.loads(line))
                    for line in raw.decode("utf-8-sig").splitlines() if line.strip()]
            if (not required <= len(rows) <= 10000 or len(rows) != seed.get("bars")
                    or rows[0].stock.bar_end.isoformat() != seed.get("first_bar_end")
                    or rows[-1].stock.bar_end.isoformat() != seed.get("last_bar_end")
                    or any(row.data_kind != "recorded_market" or row.source not in
                           {"NH_DOMESTIC_DEMO_REST", "NH_DOMESTIC_DEMO_WS"} for row in rows)):
                continue
            # 본체의 계약·시각·수치를 기존 엔진과 같은 규칙으로 확인한다.
            OpportunityEngine(config).seed_history(rows, now)
            merged = {row.stock.bar_end: row for row in rows}
            added, replaced = 0, 0
            for row in reference:
                if row.data_kind != "live_market" or row.source != "NH_DOMESTIC_DEMO_WS":
                    raise ValueError("invalid_cached_reference")
                stamp = row.stock.bar_end
                old = merged.get(stamp)
                if old is None:
                    added += 1
                elif (old.stock.close, old.stock.volume, old.index.close, old.index.volume) != (
                        row.stock.close, row.stock.volume, row.index.close, row.index.volume):
                    replaced += 1
                # 관측 시각과 WS 출처를 보존한다. 실제 시세를 REST 자료로 표시하지 않는다.
                merged[stamp] = replace(row, data_kind="recorded_market")
            combined = [merged[stamp] for stamp in sorted(merged)]
            OpportunityEngine(config).seed_history(combined, now)
            return combined, {
                "status": "ready", "source": "same_session_verified_cache",
                "sufficient_samples": True, "loaded_bars": len(combined),
                "first_bar_end": combined[0].stock.bar_end.isoformat(),
                "last_bar_end": combined[-1].stock.bar_end.isoformat(),
                "network_calls": 0, "cache_source": str(path),
                "cache_report": str(report_path), "cache_history_sha256": digest,
                "cache_completed_at": completed.isoformat(), "cached_bars": len(rows),
                "websocket_bars_added": added, "websocket_bars_replaced": replaced,
                "original_observed_at_first": min(row.observed_at for row in combined).isoformat(),
                "original_observed_at_last": max(row.observed_at for row in combined).isoformat(),
            }
        except (ValueError, TypeError, KeyError, OSError, RuntimeError, OverflowError, AttributeError):
            continue
    return None


def warmup_live(config, provider, stream, recorder, base, *, reference_path=None,
                clock=None, prepare=None):
    """시작 시에만 REST를 조회한다. 실패하면 실제 웹소켓 수집을 계속할 수 있게 기록한다."""
    clock = clock or (lambda: datetime.now(KST))
    started_at = parse_time(clock())
    report = {"mode": "domestic_demo_history_warmup", "started_at": started_at.isoformat(),
              "orders_sent": 0, "history_loaded": False}
    stage = "reference"
    try:
        paths, reference = find_reference(base, config, started_at, reference_path)
        report.update(reference_file=str(paths[0]) if len(paths) == 1 else None,
                      reference_files=[str(path) for path in paths], reference_bars=len(reference))
        cached = same_session_history_cache(base, config, started_at, reference)
        if cached is not None:
            rows, detail = cached
            stage = "seed"
            result = record_seed(stream, recorder, rows, parse_time(clock()))
            report.update(history_loaded=True, source="same_session_verified_cache", network_calls=0,
                          cache_source=detail["cache_source"], history=detail, seed=result,
                          warmup_history_sha256=sha256(
                              (recorder.directory / "warmup_history.jsonl").read_bytes()).hexdigest(),
                          completed_at=parse_time(clock()).isoformat())
            recorder.write_json("warmup_report.json", report)
            return report
        stage = "authentication"
        token = provider.get_access_token()
        stage = "history_query"
        if prepare is None:
            from .history import prepare_history
            prepare = prepare_history
        rows, detail = prepare(config, token, reference, now=started_at, clock=clock)
        report["history"] = detail
        if rows:
            stage = "seed"
            if any(row.data_kind != "recorded_market" or row.source != "NH_DOMESTIC_DEMO_REST" for row in rows):
                raise ValueError("invalid_history_provenance")
            result = record_seed(stream, recorder, rows, parse_time(clock()))
            report.update(history_loaded=True, seed=result)
        else:
            report["reason"] = detail.get("reason", "history_not_verified_or_insufficient")
    except (ValueError, TypeError, KeyError, OSError, RuntimeError, OverflowError) as exc:
        if stage == "seed" and isinstance(exc, OSError):
            raise RuntimeError("과거 초기 자료의 파일 기록에 실패했습니다.") from None
        # 예외 원문에는 토큰·서버 응답이 포함될 수 있으므로 분류만 남긴다.
        report["reason"] = {"reference": "websocket_reference_unavailable",
                            "authentication": "history_authentication_failed",
                            "history_query": "history_preparation_failed",
                            "seed": "history_seed_failed"}[stage]
    report["completed_at"] = parse_time(clock()).isoformat()
    recorder.write_json("warmup_report.json", report)
    if not report["history_loaded"]:
        recorder.emit("events", {"status": "history_unavailable", "reason": report["reason"],
                                  "observed_at": report["completed_at"], "orders_sent": 0,
                                  "fallback": "websocket_warmup"})
    return report
