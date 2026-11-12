"""저장된 진입을 재주문하지 않고 국내 모의 포지션의 청산 관리를 재개한다."""
from __future__ import annotations

import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys

from .engine import OpportunityEngine
from .execution import PairExecutor
from .execution_runtime import TradeCoordinator
from .io import RunRecorder
from .models import KST
from .position_resume import PositionQuoteMonitor, load_resume_context
from .streaming import market_frame
from .terminal_events import print_terminal_event


class _ManagementFinished(RuntimeError):
    pass


class ResumeSession:
    """진입 후보·LLM 작업자를 만들지 않는 보유 포지션 전용 실행."""

    def __init__(self, context, broker, recorder, *, clock=None, lock_path=None):
        self.context, self.broker, self.recorder = context, broker, recorder
        self.config = context["config"]
        self.clock = clock or (lambda: datetime.now(KST))
        self.previous_orders_sent = context["state"]["orders_sent"]
        self.monitor = PositionQuoteMonitor(self.config, context["candidate"]["snapshot"])
        self.engine = OpportunityEngine(self.config)
        self.engine.set_position_active(True, self.clock())
        self.executor = PairExecutor(self.config, broker, context["journal_path"],
                                     now=self.clock, approval_is_final=True, lock_path=lock_path)
        try:
            self.executor.restore_open(context["candidate"], context["state"],
                                       opened_at=context["opened_at"], now=self.clock())
            self.execution = TradeCoordinator(self.config, self.engine, self.executor, recorder,
                                              poll_interval=5.0, clock=self.clock,
                                              approval_required=True, approval_is_final=True,
                                              repeat_after_close=False)
        except BaseException:
            self.executor.close()
            raise
        self.closed = False
        self.failure = None

    def start(self):
        self.execution.start()

    def poll(self, *, finish=True):
        self.execution.drain()
        state = self.execution.summary()
        if finish and state.get("worker_finished"):
            raise _ManagementFinished("position_management_finished")
        return state

    def on_message(self, message, at):
        frame = market_frame(message) if isinstance(message, dict) else None
        if frame is not None:
            self.recorder.emit("ws_messages", {"received_at": at.isoformat(), "message": frame})
        try:
            row = self.monitor.feed(message, at)
        except (ValueError, TypeError, KeyError):
            # 단일 잘못된 메시지는 다음 정상 호가로 대체한다. 계좌 감시는 계속된다.
            self.recorder.emit("events", {"status": "resume_quote_skipped",
                                          "reason": "invalid_quote_message", "observed_at": at.isoformat()})
            row = None
        if row is not None:
            if getattr(self.broker, "simulation", False):
                self.broker.set_snapshot(row)
            self.execution.update_snapshot(row)
            self.recorder.emit("observations", row.to_dict())
        self.poll()

    def on_idle(self, at):
        self.poll()

    def on_disconnect(self, at, reason):
        state = self.execution.summary()
        if not state.get("worker_finished"):
            self.failure = "market_connection_lost"
            self.execution.invalidate_feed("market_connection_lost")

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.execution.request_stop("resume_run_finished")
        self.joined = self.execution.join(timeout=60)
        self.poll(finish=False)

    def summary(self):
        state = self.execution.summary()
        return {"execution_mode": "domestic_demo", "resume_position": True,
                "new_entries_allowed": False, "llm_calls": 0,
                "source_run": str(self.context["source_directory"]),
                "original_opened_at": self.context["opened_at"].isoformat(),
                "orders_sent_before_resume": self.previous_orders_sent,
                "orders_sent_this_run": self.broker.orders_sent,
                "orders_sent": state.get("orders_sent", self.previous_orders_sent),
                "execution": state, "execution_worker_joined": getattr(self, "joined", False),
                "recovery_required": state.get("recovery_required", False) or not getattr(self, "joined", False),
                "success": state.get("phase") == "CLOSED" and state.get("flat_verified") is True,
                "notice": "기존 모의 포지션의 청산 관리 재개 기록입니다. 신규 진입·LLM 호출은 수행하지 않습니다."}


def run_resume(args, base):
    """--check-config는 파일만 읽는다. 실계좌와 자동 재진입은 지원하지 않는다."""
    base = Path(base)
    try:
        context = load_resume_context(base, source_directory=getattr(args, "resume_source", None))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        # 파일의 임의 문자열이나 계좌 정보를 예외 메시지로 내보내지 않는다.
        print(json.dumps({"ready_to_resume": False, "error_type": type(exc).__name__,
                          "notice": "복구할 원본 진입 기록을 확인하지 못했습니다.",
                          "orders_sent": 0, "llm_calls": 0, "network_calls": 0}, ensure_ascii=False))
        return 2
    if getattr(args, "check_config", False):
        print(json.dumps({"ready_to_resume": True, "resume_position": True,
                          "source_run": str(context["source_directory"]),
                          "candidate_id": context["candidate"]["candidate_id"],
                          "original_opened_at": context["opened_at"].isoformat(),
                          "legs": context["candidate"]["legs"], "new_entries_allowed": False,
                          "orders_sent": 0, "llm_calls": 0, "network_calls": 0,
                          "notice": "저장 파일만 확인했습니다. 현재 계좌 잔고 확인 결과는 아닙니다."},
                         ensure_ascii=False, indent=2))
        return 0
    if not getattr(args, "demo_orders", False):
        print("기존 모의 포지션을 자동 청산하려면 --demo-orders가 필요합니다.", file=sys.stderr)
        return 2

    from .app_token import AppTokenSessionProvider
    from .demo_broker import DemoPairBroker
    from .environment import load_live_environment
    from .nh_websocket import DemoSessionProvider, NHWebSocketClient

    config = context["config"]
    recorder = RunRecorder(getattr(args, "output", None), base, "domestic_demo_position_resume", config.to_dict())
    recorder.event_sink = print_terminal_event
    session = None
    error = None
    try:
        credentials = load_live_environment(base.parent / ".env", env_file=args.env_file)
        auth = (AppTokenSessionProvider(environ=credentials) if getattr(args, "use_app_token", False)
                else DemoSessionProvider(environ=credentials))
        auth.get_access_token()
        broker = DemoPairBroker(session_provider=auth, orders_enabled=True,
                                max_order_quantity=max(config.stock.max_contracts, config.index.max_contracts))
        session = ResumeSession(context, broker, recorder)
        recorder.emit("events", {"status": "position_resume_started", "new_entries_allowed": False,
                                  "original_opened_at": context["opened_at"].isoformat(),
                                  "llm_calls": 0, "orders_sent_this_run": 0})
        print("기존 포지션 청산 관리 재개 · 신규 진입 없음 · LLM 호출 없음", file=sys.stderr, flush=True)
        session.start()
        client = NHWebSocketClient([config.stock.symbol, config.index.symbol], session_provider=auth)
        try:
            asyncio.run(client.run(session.on_message, session.on_disconnect,
                                   duration=args.duration, on_idle=session.on_idle))
        except Exception:
            # 포지션 청산 완료를 콜백에서 알리면 WS 래퍼가 예외로 전달할 수 있다.
            state = session.poll(finish=False)
            if state.get("phase") != "CLOSED" or state.get("flat_verified") is not True:
                error = "position_resume_interrupted"
    except KeyboardInterrupt:
        error = "사용자 종료 요청"
    except Exception as exc:
        error = "position_resume_failed:" + type(exc).__name__
    finally:
        if session is not None:
            session.close()
    details = session.summary() if session is not None else {
        "resume_position": True, "new_entries_allowed": False, "llm_calls": 0,
        "orders_sent": 0, "orders_sent_this_run": 0, "recovery_required": True, "success": False}
    summary = recorder.finish(error=error, execution=details)
    print(json.dumps({"output": str(recorder.directory), **summary}, ensure_ascii=False, indent=2))
    return 0 if summary.get("success") else 1
