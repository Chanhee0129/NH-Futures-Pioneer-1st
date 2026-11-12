"""실제 웹소켓 관측을 기준으로 과거 자료를 검증하고 새 엔진을 준비한다."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path

from .io import read_jsonl
from .models import KST, MarketLeg, PairSnapshot, parse_time

# 재시작 직전까지 같은 파이프라인이 실시간 웹소켓으로 만든 완료 분봉만 이어받는다.
RESUME_MAX_GAP_SECONDS = 900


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
    paths = sorted((Path(base) / "results").glob("domestic_demo_websocket_*/observations.jsonl"), reverse=True)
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


def resume_rows(path, config, now):
    """당일 실시간 웹소켓으로 확정한 분봉을 재시작한 엔진의 초기 자료로 바꾼다.

    REST 과거 분봉을 검증할 수 없을 때만 쓰는 대체 경로다. 호가는 버리고 종가·거래량만
    남기며, 다른 날짜·다른 종목·가상 자료·서로 다른 값의 중복 봉은 쓰지 않는다. 마지막
    봉이 너무 오래됐으면 이어받지 않고 실시간 적재를 처음부터 다시 한다.
    """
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
        if stamp.date() != now.date() or stamp > now - timedelta(seconds=2):
            continue
        if row.observed_at > now or row.observed_at < stamp or min(row.naver.volume, row.index.volume) <= 0:
            continue
        old = unique.get(stamp)
        if old is None:
            unique[stamp] = row
        elif ((old.naver.close, old.naver.volume, old.index.close, old.index.volume)
              != (row.naver.close, row.naver.volume, row.index.close, row.index.volume)):
            raise ValueError("conflicting_reference_bar")
    if len(unique) < 3:
        raise ValueError("insufficient_reference_bars")
    stamps = sorted(unique)
    if (now - stamps[-1]).total_seconds() > RESUME_MAX_GAP_SECONDS:
        raise ValueError("stale_resume_bars")
    return [PairSnapshot(unique[stamp].observed_at, "recorded_market", "NH_DOMESTIC_DEMO_WS",
                         *[MarketLeg(leg.symbol, leg.bar_end, leg.close, leg.volume)
                           for leg in (unique[stamp].naver, unique[stamp].index)])
            for stamp in stamps]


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
    if not report["history_loaded"] and reference_path:
        # 운영자가 지정한 당일 실시간 기록이 있으면 REST 실패 뒤에도 재시작 전 분봉을 이어받는다.
        try:
            at = parse_time(clock())
            rows = resume_rows(reference_path, config, at)
            result = record_seed(stream, recorder, rows, at)
            report.update(history_loaded=True, seed=result, seed_source="live_websocket_resume",
                          rest_history_reason=report.pop("reason", None), resume_bars=len(rows))
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            code = str(exc)
            report["resume_reason"] = code if code in {
                "reference_too_large", "invalid_reference_record", "unaligned_reference_bar",
                "conflicting_reference_bar", "insufficient_reference_bars", "stale_resume_bars"} else "resume_seed_failed"
        except OSError:
            report["resume_reason"] = "resume_reference_unreadable"
    report["completed_at"] = parse_time(clock()).isoformat()
    recorder.write_json("warmup_report.json", report)
    if not report["history_loaded"]:
        recorder.emit("events", {"status": "history_unavailable", "reason": report["reason"],
                                  "observed_at": report["completed_at"], "orders_sent": 0,
                                  "fallback": "websocket_warmup"})
    return report
