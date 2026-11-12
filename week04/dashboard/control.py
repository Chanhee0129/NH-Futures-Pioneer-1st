"""운영자 명령 요청을 실행 폴더의 control_commands.jsonl에 한 줄 추가한다.

대시보드는 요청만 기록한다. 브로커·NH 서버를 호출하지 않으며, 실제 처리는 매매
프로세스(opportunity/operator_control.py)가 자기 순서에 맞춰 수행하고 events.jsonl에
status=operator_command 응답을 남긴다.

    python -X utf8 -m week04.dashboard.control halt_entries --run-dir <실행 폴더>
    python -X utf8 -m week04.dashboard.control flatten --run-dir <실행 폴더> --yes
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import sys

from .state import COMMAND_FILE, KST

COMMANDS = ("halt_entries", "resume_entries", "flatten", "requery_orders", "reconcile")
LABELS = {"halt_entries": "신규 진입 중지", "resume_entries": "신규 진입 재개", "flatten": "긴급 청산 요청",
          "requery_orders": "주문 상태 재조회", "reconcile": "계좌 대사 실행"}
MESSAGES = {
    "unknown_command": "알 수 없는 명령입니다.",
    "flatten_requires_confirm": "긴급 청산은 명시적 확인(--yes 또는 확인 창)이 필요합니다.",
    "not_a_run_folder": "events.jsonl이 있는 실행 폴더가 아닙니다.",
    "run_finished": "이미 종료된 실행입니다. 명령을 받을 프로세스가 없습니다.",
    "engine_channel_unavailable": "이 실행의 매매 프로세스는 운영자 명령 채널을 읽지 않습니다 (이전 버전이거나 기동 중).",
    "command_file_too_large": "명령 파일이 비정상적으로 큽니다. 기록하지 않았습니다.",
    "write_failed": "명령 파일에 기록하지 못했습니다.",
}
_READY = b'"status":"operator_control_ready"'


class ControlError(ValueError):
    """code는 고정 분류이며 화면 문구는 MESSAGES에서 찾는다."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code
        self.message = MESSAGES.get(code, code)


def engine_listens(directory):
    """매매 프로세스가 명령 채널을 열었다는 기록(실행 초기에 한 번 남음)을 확인한다."""
    try:
        with open(Path(directory) / "events.jsonl", "rb") as handle:
            return _READY in handle.read(4 * 1024 * 1024)
    except OSError:
        return False


def submit_command(run_dir, command, *, confirm=False, source="cli", now=None):
    """요청 한 줄을 추가하고 그 요청(dict)을 반환한다. 다른 파일은 건드리지 않는다."""
    if command not in COMMANDS:
        raise ControlError("unknown_command")
    if command == "flatten" and confirm is not True:
        raise ControlError("flatten_requires_confirm")
    directory = Path(run_dir)
    if not directory.is_dir() or not (directory / "events.jsonl").is_file():
        raise ControlError("not_a_run_folder")
    if (directory / "summary.json").exists():
        raise ControlError("run_finished")
    if not engine_listens(directory):
        raise ControlError("engine_channel_unavailable")
    path = directory / COMMAND_FILE
    try:
        if path.exists() and path.stat().st_size > 1_000_000:
            raise ControlError("command_file_too_large")
        now = (now or datetime.now(KST)).astimezone(KST)
        request = {"command": command, "id": "c" + now.strftime("%Y%m%dT%H%M%S") + "_" + secrets.token_hex(4),
                   "requested_at": now.isoformat(timespec="seconds"),
                   "source": source if source in ("cli", "web") else "other"}
        line = (json.dumps(request, ensure_ascii=True) + "\n").encode("ascii")
        with open(path, "ab") as handle:  # 한 번의 쓰기로 한 줄을 추가한다.
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        raise ControlError("write_failed") from None
    return request


def main(argv=None):
    parser = argparse.ArgumentParser(description="운영자 명령 요청 기록 (브로커 호출 없음)")
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--run-dir", required=True, help="대상 실행 폴더")
    parser.add_argument("--yes", action="store_true", help="flatten(긴급 청산) 확인")
    args = parser.parse_args(argv)
    try:
        request = submit_command(args.run_dir, args.command, confirm=args.yes, source="cli")
    except ControlError as exc:
        print(json.dumps({"ok": False, "error": exc.code, "message": exc.message}, ensure_ascii=False),
              file=sys.stderr)
        return 2
    print(json.dumps({"ok": True, "label": LABELS[args.command], "request": request,
                      "note": "요청만 기록했습니다. 처리 결과는 대시보드의 명령 기록 또는 events.jsonl의 "
                              "operator_command 응답에서 확인하세요."}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
