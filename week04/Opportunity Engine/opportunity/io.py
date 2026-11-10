"""오프라인 JSON 입출력. 인증정보를 읽거나 네트워크에 연결하지 않는다."""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import json
from pathlib import Path
from uuid import uuid4

from .models import KST


def _reject_constant(value):
    raise ValueError(f"유한하지 않은 JSON 숫자는 사용할 수 없습니다: {value}")


def loads(text: str):
    return json.loads(text, parse_constant=_reject_constant)


def read_json(path: str | Path):
    return loads(Path(path).read_text(encoding="utf-8-sig"))


def read_jsonl(path: str | Path):
    """잘못된 행도 행 번호와 함께 반환하여 나머지 입력을 검사할 수 있게 한다."""
    with Path(path).open(encoding="utf-8-sig") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                value = loads(line)
                if not isinstance(value, dict):
                    raise ValueError("각 행에는 JSON 객체가 필요합니다.")
                yield line_number, value, None
            except (ValueError, TypeError) as exc:
                yield line_number, None, str(exc)


class RunRecorder:
    """실행마다 새 폴더를 사용한다. 기존 기록을 덮어쓰지 않는다."""

    NAMES = ("events", "observations", "candidates", "llm_decisions", "reviewed_candidates", "ws_messages")

    def __init__(self, output: str | Path | None, base: Path, mode: str, config: dict):
        stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S_%f")
        self.directory = Path(output) if output else base / "results" / f"{mode}_{stamp}_{uuid4().hex[:6]}"
        self.directory.mkdir(parents=True, exist_ok=False)
        self.streams = {name: (self.directory / f"{name}.jsonl").open("x", encoding="utf-8") for name in self.NAMES}
        self.mode = mode
        self.counts = Counter()
        self.statuses = Counter()
        self.kinds = set()
        self.closed = False
        self.event_sink = None
        self.write_json("settings_used.json", config)

    def write_json(self, name: str, value: dict):
        with (self.directory / name).open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write("\n")

    def emit(self, name: str, value: dict):
        if self.closed:
            raise RuntimeError("이미 종료한 기록기입니다.")
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        self.streams[name].write(encoded + "\n")
        self.streams[name].flush()
        self.counts[name] += 1
        if name == "events":
            self.statuses[str(value.get("status", "unknown"))] += 1
        if name == "observations":
            self.kinds.add(value["data_kind"])
        if name == "events" and self.event_sink is not None:
            # 파일 기록은 유지하고 터미널 출력 오류가 체결 관리를 중단하지 않게 한다.
            try:
                self.event_sink(value)
            except Exception:
                pass

    def finish(self, *, error: str | None = None, execution: dict | None = None) -> dict:
        summary = {
            "mode": self.mode,
            "execution_mode": "none",
            "orders_sent": 0,
            "fills_generated": 0,
            "data_kinds": sorted(self.kinds),
            "counts": {name: self.counts[name] for name in self.NAMES},
            "statuses": dict(self.statuses),
            "error": error,
            "notice": "계산·후보·LLM 응답 검증 기록입니다. 모의계좌 주문·체결 또는 수익률 기록이 아닙니다.",
        }
        if execution is not None:
            summary.update(execution)
        if not self.closed:
            for stream in self.streams.values():
                stream.close()
            self.closed = True
            self.write_json("summary.json", summary)
        return summary
