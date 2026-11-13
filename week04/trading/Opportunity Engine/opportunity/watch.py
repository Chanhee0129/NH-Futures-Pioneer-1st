"""기존 실행의 로그만 읽어 거래 진행·오류 요약을 표시한다."""
import json
from pathlib import Path
import sys
import time

from .terminal_events import print_terminal_event


def watch_events(base, *, input_path=None, follow=True, sleep=time.sleep):
    if input_path is None:
        runs = sorted((Path(base) / "results").glob("approved_pipeline_demo_*/events.jsonl"), reverse=True)
        if not runs:
            raise ValueError("감시할 NH 모의 통합 실행 로그가 없습니다.")
        path = runs[0]
    else:
        path = Path(input_path)
    try:
        source = path.open("rb")
    except OSError:
        raise ValueError("감시할 실행 로그를 읽을 수 없습니다.") from None
    print("매매 관련 상태만 표시합니다. 로그 감시는 거래를 실행하지 않습니다.", file=sys.stderr, flush=True)
    pending, discard = b"", False
    try:
        with source:
            while True:
                chunk = source.readline(2_000_001)
                if not chunk:
                    if not follow or (not pending and (path.parent / "summary.json").exists()):
                        break
                    sleep(0.25)
                    continue
                discard = discard or len(pending) + len(chunk) > 2_000_000
                if discard:
                    if chunk.endswith(b"\n"):
                        pending, discard = b"", False
                    continue
                pending += chunk
                if not pending.endswith(b"\n"):
                    continue
                raw, pending = pending, b""
                try:
                    event = json.loads(raw.decode("utf-8-sig"))
                except (ValueError, UnicodeError, RecursionError):
                    continue
                print_terminal_event(event)
    except KeyboardInterrupt:
        pass
    return 0
