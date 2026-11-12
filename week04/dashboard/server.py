"""로컬 전용 웹 대시보드. 127.0.0.1에만 바인딩하고 실행 폴더 파일만 읽는다.

    python -X utf8 -m week04.dashboard.server [--run-dir DIR] [--port 8765]

GET  /            한 페이지 대시보드 (2초마다 /api/state 조회)
GET  /api/state   build_state() 결과 JSON
POST /api/control {"command": ..., "run": 표시 중인 실행 폴더 이름, "confirm": true(flatten)}
                  → 실행 폴더의 control_commands.jsonl에 요청 한 줄만 추가한다.

이 서버는 NH 서버·브로커를 호출하지 않는다. 계좌번호 형태·토큰·키는 state.mask()로 가린다.
"""
from __future__ import annotations

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sys
import threading
import time

from .control import LABELS, ControlError, submit_command
from .state import StateCache, build_state, latest_run_dir

LOOPBACK_HOSTS = ("127.0.0.1", "localhost")
PAGE = Path(__file__).with_name("page.html")


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, run_dir=None, port=8765, host="127.0.0.1", *, results=None, ledger_path=None,
                 selected_strategy_path=None):
        if host not in LOOPBACK_HOSTS:
            raise ValueError("대시보드는 127.0.0.1(로컬)에만 바인딩할 수 있습니다.")
        self.run_dir = Path(run_dir) if run_dir else None
        self.results, self.ledger_path, self.strategy_path = results, ledger_path, selected_strategy_path
        self.token = secrets.token_urlsafe(24)  # 다른 웹 페이지가 로컬 제어 API를 호출하지 못하게 한다.
        self._lock = threading.Lock()
        self._caches, self._cached, self._last_command = {}, None, 0.0
        super().__init__(("127.0.0.1", port), _Handler)

    def current_run_dir(self):
        return self.run_dir or latest_run_dir(self.results)

    def state(self):
        with self._lock:
            now = time.monotonic()
            if self._cached and now - self._cached[0] < 1.0:
                return self._cached[1]
            directory = self.current_run_dir()
            if len(self._caches) > 4:
                self._caches.clear()
            cache = self._caches.setdefault(str(directory), StateCache())
            state = build_state(directory, ledger_path=self.ledger_path,
                                selected_strategy_path=self.strategy_path, cache=cache)
            state["dashboard"] = {"following_latest_run": self.run_dir is None,
                                  "command_labels": LABELS, "refresh_seconds": 2}
            self._cached = (now, state)
            return state

    def control(self, body):
        """요청을 검증해 명령 파일에 한 줄 추가한다. (HTTP 상태, 응답 dict)"""
        if not isinstance(body, dict) or not isinstance(body.get("command"), str):
            return 400, {"ok": False, "error": "invalid_request", "message": "요청 형식이 올바르지 않습니다."}
        directory = self.current_run_dir()
        if directory is None:
            return 409, {"ok": False, "error": "no_run_folder", "message": "대상 실행 폴더가 없습니다."}
        if body.get("run") != Path(directory).name:
            return 409, {"ok": False, "error": "run_changed",
                         "message": "화면의 실행 폴더와 현재 대상이 다릅니다. 화면을 확인한 뒤 다시 시도하세요."}
        with self._lock:
            now = time.monotonic()
            if now - self._last_command < 0.5:
                return 429, {"ok": False, "error": "too_many_requests", "message": "잠시 후 다시 시도하세요."}
            self._last_command = now
        try:
            request = submit_command(directory, body["command"], confirm=body.get("confirm") is True, source="web")
        except ControlError as exc:
            return (400 if exc.code in ("unknown_command", "flatten_requires_confirm") else 409), {
                "ok": False, "error": exc.code, "message": exc.message}
        with self._lock:
            self._cached = None
        return 200, {"ok": True, "request": request, "run": Path(directory).name,
                     "message": "요청을 기록했습니다. 매매 프로세스의 응답을 기다립니다."}


class _Handler(BaseHTTPRequestHandler):
    server_version = "Week04Dashboard"
    sys_version = ""

    def log_message(self, *args):
        pass

    def _local(self):
        """Host·Origin이 로컬 주소가 아니면 거부한다 (DNS 재바인딩·교차 출처 요청 차단)."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        if host not in LOOPBACK_HOSTS:
            return False
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        port = self.server.server_address[1]
        return origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def _send(self, status, body, content_type="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "connect-src 'self'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._local():
            return self._send(403, {"ok": False, "error": "local_only"})
        path = self.path.split("?", 1)[0]
        try:
            if path in ("/", "/index.html"):
                page = PAGE.read_text(encoding="utf-8").replace("__TOKEN__", self.server.token)
                return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            if path == "/api/state":
                return self._send(200, self.server.state())
        except Exception as exc:  # 표시 실패는 이 응답에만 영향을 준다.
            return self._send(500, {"ok": False, "error": "state_unavailable", "error_type": type(exc).__name__})
        self._send(404, {"ok": False, "error": "not_found"})

    def do_POST(self):
        if not self._local():
            return self._send(403, {"ok": False, "error": "local_only"})
        if self.path.split("?", 1)[0] != "/api/control":
            return self._send(404, {"ok": False, "error": "not_found"})
        if not hmac.compare_digest(self.headers.get("X-Dashboard-Token") or "", self.server.token):
            return self._send(403, {"ok": False, "error": "invalid_token",
                                    "message": "대시보드 페이지에서 보낸 요청만 허용합니다. 페이지를 새로 고치세요."})
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._send(415, {"ok": False, "error": "json_required"})
        try:
            length = int(self.headers.get("Content-Length") or "")
            if not 0 < length <= 4096:
                raise ValueError
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeError, RecursionError):
            return self._send(400, {"ok": False, "error": "invalid_request", "message": "요청 형식이 올바르지 않습니다."})
        try:
            status, result = self.server.control(body)
        except Exception as exc:
            status, result = 500, {"ok": False, "error": "control_failed", "error_type": type(exc).__name__}
        self._send(status, result)


def main(argv=None):
    parser = argparse.ArgumentParser(description="로컬 운영 대시보드 (127.0.0.1 전용)")
    parser.add_argument("--run-dir", help="실행 폴더. 생략하면 가장 최근에 기록된 실행 폴더를 따라간다")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1", help="127.0.0.1만 허용")
    args = parser.parse_args(argv)
    try:
        server = DashboardServer(args.run_dir, args.port, args.host)
    except (ValueError, OSError) as exc:
        print(f"대시보드를 시작하지 못했습니다: {exc}", file=sys.stderr)
        return 2
    target = args.run_dir or "가장 최근 실행 폴더(자동 추적)"
    print(f"대시보드: http://127.0.0.1:{server.server_address[1]}/  · 대상: {target}  · Ctrl+C로 종료", file=sys.stderr)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
