"""후보 → 모델 판단 → 승인 → 주문을 한 실행에서 연결한다."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime
import json
import math
from pathlib import Path
import sys
import time

from .engine import OpportunityEngine
from .execution import PairExecutor
from .execution_runtime import TradeCoordinator
from .execution_rehearsal import RehearsalBroker
from .io import RunRecorder, read_json
from .models import EngineConfig, KST


class PipelineConnectionError(RuntimeError):
    """연결기의 허용된 분류·숫자만 담는 공개 연결 실패 안내."""


class PipelineSession:
    """시세·모델·계좌 작업자의 결과는 주 스레드에서만 기록한다."""

    def __init__(self, config, engine, broker, provider, recorder, *, base, mode, clock):
        from .terminal_events import print_terminal_event
        self.engine, self.broker, self.provider, self.recorder = engine, broker, provider, recorder
        self.llm_enabled = provider is not None
        self.approval_is_final = self.llm_enabled
        self.recorder.event_sink = print_terminal_event
        self.mode, self.clock = mode, clock
        simulated = mode != "demo"
        state_path = (recorder.directory / "execution.jsonl" if simulated else
                      Path(base) / "results" / "domestic_demo_execution_state.jsonl")
        lock_path = recorder.directory / "execution.lock" if simulated else None
        self.executor = PairExecutor(config, broker, state_path, now=clock, lock_path=lock_path,
                                     approval_is_final=self.approval_is_final)
        self.execution = self.decisions = None
        self.started = False
        self.closed = False
        self.execution_joined = self.decision_joined = True
        self._failure_reason = None
        try:
            if self.executor.summary().get("recovery_required"):
                raise RuntimeError("이전 미종결 거래 기록과 계좌를 먼저 확인해야 합니다.")
            self.execution = TradeCoordinator(config, engine, self.executor, recorder,
                                              clock=clock, approval_required=self.llm_enabled, simulation=simulated,
                                              repeat_after_close=True, approval_is_final=self.approval_is_final,
                                              poll_interval=5.0 if mode == "demo" else 2.0)
            if self.llm_enabled:
                from .decision_runtime import DecisionCoordinator
                self.decisions = DecisionCoordinator(config, engine, self.execution, provider,
                                                     recorder=recorder, clock=clock,
                                                     approval_is_final=self.approval_is_final)
        except BaseException:
            self.executor.close()
            raise

    def start(self):
        self.execution.start()
        self.started = True

    def capture(self, event):
        if event.get("type") == "snapshot":
            self.recorder.emit("observations", event["snapshot"])
            if getattr(self.broker, "simulation", False):
                from .models import PairSnapshot
                self.broker.set_snapshot(PairSnapshot.from_dict(event["snapshot"]))
        elif event.get("type") == "engine":
            result = event["result"]
            self.recorder.emit("events", result)
            if result.get("status") == "candidate":
                self.recorder.emit("candidates", result["candidate"])
        elif event.get("type") == "ws_message":
            self.recorder.emit("ws_messages", {"received_at": event["received_at"], "message": event["message"]})
        else:
            self.recorder.emit("events", event)
        self.execution.capture(event)
        if event.get("status") in {"stream_reset", "invalid_stream_record"}:
            self._record_failure("market_stream_invalid")
            if self.decisions is not None:
                self.decisions.request_stop("market_stream_invalid")
        if self.decisions is not None:
            self.decisions.capture(event)

    def _record_failure(self, reason):
        if self._failure_reason is None:
            self._failure_reason = reason
            self.recorder.emit("events", {"status": "pipeline_halted", "reason": reason,
                                         "observed_at": self.clock().isoformat()})

    def raise_if_failed(self):
        """치명적 중단 뒤 시세만 계속 받는 실행을 종료한다. 정리는 호출자가 수행한다."""
        if self._failure_reason is not None:
            raise RuntimeError("pipeline_halted_" + self._failure_reason)

    def poll(self):
        events = (self.decisions.poll() if self.decisions is not None else []) + self.execution.drain()
        state = self.execution.summary()
        if self.decisions is not None and (state.get("worker_finished") or state.get("recovery_required")):
            self.decisions.request_stop("execution_completed")
        if state.get("recovery_required"):
            self._record_failure("execution_recovery_required")
        elif state.get("worker_finished") and not state.get("stop_requested"):
            self._record_failure("execution_worker_stopped")
        if (self.decisions is not None and self.decisions.summary().get("decision_stopped")
                and not state.get("stop_requested")):
            self._record_failure("decision_worker_stopped")
        return events

    def stop(self, reason="run_finished"):
        if self.decisions is not None:
            self.decisions.request_stop(reason)
        self.execution.request_stop(reason)

    def disconnect(self, reason="feed_disconnected"):
        if self.decisions is not None:
            self.decisions.request_stop(reason)
        self.execution.invalidate_feed(reason)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.stop()
        self.execution_joined = self.execution.join(timeout=60)
        if not self.started:
            self.executor.close()
        self.decision_joined = self.decisions.close(timeout=35) if self.decisions is not None else True
        self.poll()
        if self.decision_joined and self.provider is not None:
            self.provider.close()

    def summary(self):
        execution = self.execution.summary()
        decisions = self.decisions.summary() if self.decisions is not None else {
            "enabled": False, "requests_submitted": 0, "provider_calls": 0, "mock_decisions": 0,
            "decisions_applied": 0, "approvals_submitted": 0, "responses_blocked": 0,
            "llm_calls": 0, "model_version": None, "synthetic": False,
            "decision_pending": False, "decision_stopped": False, "decision_stop_reason": None,
            "decision_worker_running": False,
        }
        simulated = self.mode != "demo"
        simulated_orders = self.broker.orders_sent if simulated else 0
        return {"pipeline_mode": self.mode, "execution_mode": "paper" if simulated else "domestic_demo",
                "cost_filter_enabled": self.engine.config.cost_filter_enabled,
                "llm_enabled": self.llm_enabled, "approval_required": self.llm_enabled,
                "approval_is_final": self.approval_is_final,
                "entry_signal_basis": "completed_bar", "executable_z_filter_enabled": False,
                "decision_mode": "llm_review" if self.llm_enabled else "quant_only",
                "model_provider": self.provider.model_version if self.provider is not None else None,
                "synthetic_model": self.provider.synthetic if self.provider is not None else False,
                "orders_sent": 0 if simulated else self.broker.orders_sent,
                "simulated_orders": simulated_orders,
                "llm_usage": self.provider.usage_summary() if hasattr(self.provider, "usage_summary") else None,
                "llm_context": self.provider.context_summary() if hasattr(self.provider, "context_summary") else None,
                "llm_calls": decisions.get("llm_calls", 0), "decision_flow": decisions,
                "execution": execution, "execution_worker_joined": self.execution_joined,
                "pipeline_failure_reason": self._failure_reason,
                "decision_worker_joined": self.decision_joined,
                "recovery_required": not self.execution_joined or execution.get("recovery_required", False),
                "notice": (("모델 응답과 체결이 가상인 전체 연결 시험입니다. NH 계좌 주문·전략 성과가 아닙니다."
                            if self.llm_enabled else "LLM 없이 합성 시세·가상 체결로 규칙 실행을 검사합니다. NH 계좌에 주문하지 않습니다.")
                           if self.mode == "rehearsal" else
                           "실제 시세와 가상 체결을 사용합니다. NH 계좌에 주문하지 않습니다."
                           if simulated else "LLM 승인 후보에 한해 국내 모의계좌 주문·체결·청산을 수행합니다."
                           if self.llm_enabled else "LLM 없이 규칙 후보를 재검사해 국내 모의계좌 주문·체결·청산을 수행합니다.")}


def _provider(args, config, recorder, clock):
    if args.llm_provider == "none":
        return None
    from .decision_providers import MockDecisionProvider, ConfiguredDecisionProvider
    if args.llm_provider == "mock":
        return MockDecisionProvider(args.mock_decision, clock=clock)
    return ConfiguredDecisionProvider(config, audit_dir=recorder.directory / "llm_audit",
                                      evidence_path=args.llm_evidence, risk_path=args.llm_risk_config,
                                      env_file=args.env_file, clock=clock)


def _validate_options(args):
    if args.mode not in {"rehearsal", "paper", "demo"} or args.llm_provider not in {"mock", "configured", "none"}:
        raise ValueError("실행 모드·모델 연결 방식을 확인하세요.")
    if isinstance(args.duration, bool) or not math.isfinite(args.duration) or not 0 < args.duration <= 23400:
        raise ValueError("실행 시간은 0초 초과 23400초 이하입니다.")
    if args.mode == "demo" and (not args.demo_orders or args.llm_provider not in {"configured", "none"}):
        raise ValueError("NH 모의 주문은 --mode demo --demo-orders와 configured 또는 none 모델 설정이 필요합니다. 가짜 승인은 사용할 수 없습니다.")
    if args.mode != "demo" and args.demo_orders:
        raise ValueError("--demo-orders는 --mode demo에서만 사용합니다.")
    if args.mode == "rehearsal" and args.llm_provider not in {"mock", "none"}:
        raise ValueError("합성 연결 시험은 --llm-provider mock 또는 none을 사용합니다.")
    if args.llm_provider == "none" and (getattr(args, "llm_evidence", None) or getattr(args, "llm_risk_config", None)):
        raise ValueError("LLM 비활성 모드에는 --llm-evidence와 --llm-risk-config를 함께 사용할 수 없습니다.")
    if args.mode == "rehearsal" and (args.warmup or args.history_reference):
        raise ValueError("합성 연결 시험에는 과거 실시간 시세를 공급하지 않습니다.")
    if args.mode == "rehearsal" and getattr(args, "use_app_token", False):
        raise ValueError("앱 토큰은 실제 시세를 사용하는 paper 또는 demo 모드에서만 선택합니다.")
    if args.mode != "rehearsal" and not args.config:
        raise ValueError("실제 시세를 사용하려면 --config가 필요합니다.")


def _pump(session, predicate, *, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        session.poll()
        if predicate():
            return
        time.sleep(0.005)
    raise RuntimeError("합성 연결 시험의 처리 제한시간을 초과했습니다.")


def _execution_config(config, args):
    override = getattr(args, "cost_filter_enabled", None)
    return config if override is None else replace(config, cost_filter_enabled=override)


def _record_cost_filter(config, recorder):
    event = {"status": "cost_filter_mode", "cost_filter_enabled": config.cost_filter_enabled,
             "cost_buffer": config.cost_buffer, "cost_estimates_recorded": True}
    recorder.emit("events", event)
    print(json.dumps(event, ensure_ascii=False), file=sys.stderr, flush=True)


def _rehearsal(args, base):
    from .synthetic import demo_config, demo_snapshots
    config, rows = _execution_config(demo_config(), args), demo_snapshots()
    current = [rows[0].observed_at]
    clock = lambda: current[0]
    recorder = RunRecorder(args.output, Path(base), "approved_pipeline_rehearsal", config.to_dict())
    _record_cost_filter(config, recorder)
    provider = session = None
    failure = None
    found = False
    try:
        provider = _provider(args, config, recorder, clock)
        engine, broker = OpportunityEngine(config), RehearsalBroker()
        session = PipelineSession(config, engine, broker, provider, recorder,
                                  base=base, mode="rehearsal", clock=clock)
        session.start()
        for row in rows:
            current[0] = row.observed_at
            session.capture({"type": "snapshot", "snapshot": row.to_dict()})
            result = engine.update(row)
            session.capture({"type": "engine", "result": result})
            session.poll()
            if result.get("status") == "candidate":
                found = True
                break
        if not found:
            raise RuntimeError("합성 시세에서 검토할 후보가 생성되지 않았습니다.")
        if args.llm_provider == "none" or args.mock_decision == "ENTER":
            _pump(session, lambda: session.execution.summary().get("phase") in {"OPEN", "RECOVERY_REQUIRED"})
            if session.execution.summary().get("phase") != "OPEN":
                raise RuntimeError("합성 승인 후 두 종목 진입을 확인하지 못했습니다.")
            # 종료 신호도 같은 주문 작업자를 거쳐 실제 보유 수량을 청산한다.
            session.stop("rehearsal_completed")
            _pump(session, lambda: session.execution.summary().get("worker_finished"))
        else:
            target = "rejected" if args.mock_decision == "REJECT" else "waiting"
            _pump(session, lambda: recorder.statuses[target] > 0)
    except Exception as exc:
        failure = type(exc).__name__ + ": 전체 연결 시험을 완료하지 못했습니다."
    finally:
        if session:
            session.close()
        elif provider:
            provider.close()
    details = session.summary() if session else {"orders_sent": 0, "llm_calls": 0,
                                                "cost_filter_enabled": config.cost_filter_enabled}
    state = details.get("execution", {})
    expected = (state.get("phase") == "CLOSED" and state.get("flat_verified") and details.get("simulated_orders") == 4
                if args.llm_provider == "none" or args.mock_decision == "ENTER" else details.get("simulated_orders") == 0)
    details["success"] = bool(found and expected and not failure and not details.get("recovery_required")
                              and details.get("decision_worker_joined", False))
    return recorder.directory, recorder.finish(error=failure, execution=details)


def _live(args, base):
    from .app_token import AppTokenError, AppTokenSessionProvider
    from .bootstrap import warmup_live
    from .calibration import validate_daily_calibration
    from .demo_broker import DemoPairBroker
    from .environment import load_live_environment
    from .execution_commands import _SharedSession
    from .nh_websocket import DemoSessionProvider, NHWebSocketClient, safe_disconnect_details
    from .streaming import StreamOpportunity

    config = _execution_config(EngineConfig.from_dict(read_json(args.config)), args)
    clock = lambda: datetime.now(KST)
    now = clock()
    if config.beta_calibration is not None and args.llm_provider == "mock":
        validate_daily_calibration(config.beta_calibration, config, now)
    if config.bar_seconds != 60:
        raise ValueError("현재 수집기는 1분봉을 사용합니다.")
    for instrument in (config.stock, config.index):
        if (instrument.symbol.startswith("SYN_") or "REQUIRED" in instrument.symbol or
                instrument.expiry_date is None or instrument.expiry_date <= now.date().isoformat()):
            raise ValueError("현재 거래 가능한 두 종목의 설정이 필요합니다.")
    if args.mode == "demo" and (now.weekday() >= 5 or now.strftime("%H:%M") >= config.entry_cutoff):
        raise ValueError("신규 진입 마감 이후입니다. --mode paper로 시세를 관측할 수 있습니다.")
    recorder = RunRecorder(args.output, Path(base), "approved_pipeline_" + args.mode, config.to_dict())
    _record_cost_filter(config, recorder)
    provider = session = None
    failure = None
    received_market_messages = 0
    client = None
    auth_provider = None
    websocket_failure = None
    stage = "model_setup"
    try:
        print("초기 준비: LLM을 끄고 규칙 기반 매매를 준비합니다." if args.llm_provider == "none" else
              "초기 준비: 모델 설정과 기업 자료 수집을 확인합니다.", file=sys.stderr, flush=True)
        provider = _provider(args, config, recorder, clock)
        stage = "broker_configuration"
        credentials = load_live_environment(Path(base).parent / ".env", env_file=args.env_file)
        if getattr(args, "use_app_token", False):
            auth_provider = AppTokenSessionProvider(environ=credentials, clock=clock)
            # 앱 토큰 선택 실패는 자동 발급으로 대체하지 않고 작업자 시작 전에 중단한다.
            auth_provider.get_access_token()
            authentication = auth_provider.authentication_metadata
            recorder.emit("events", {"status": "broker_token_source", **authentication})
            print(json.dumps({"status": "broker_token_source", **authentication}, ensure_ascii=False),
                  file=sys.stderr, flush=True)
        else:
            auth_provider = DemoSessionProvider(environ=credentials)
        auth = _SharedSession(auth_provider)
        if args.llm_provider in {"configured", "none"}:
            from .runtime_calibration import prepare_daily_config
            print("초기 준비: 당일 베타를 확인하고 필요하면 다시 조회합니다.", file=sys.stderr, flush=True)
            stage = "daily_calibration"
            config = prepare_daily_config(config, auth, clock=clock, output_dir=recorder.directory)
            if provider is not None:
                provider.config = config
            calibration = config.beta_calibration
            if calibration is not None:
                reused = (recorder.directory / "daily_calibration_reuse.json").exists()
                print(json.dumps({"status": "daily_calibration_ready",
                                  "source": "same_session_cache" if reused else "validated_configuration_or_rest",
                                  "session_date": calibration["session_date"],
                                  "window": calibration["window"], "beta": calibration["fit"]["beta"],
                                  "last_price_date": calibration["fit"].get("last_price_date")},
                                 ensure_ascii=False), file=sys.stderr, flush=True)
            if provider is not None:
                print(json.dumps({"status": "model_ready", "model": provider.model_version,
                                  "context": provider.context_summary()}, ensure_ascii=False), file=sys.stderr, flush=True)
        recorder.emit("events", {"status": "decision_mode", "llm_enabled": provider is not None,
                                  "decision_mode": "quant_only" if provider is None else "llm_review",
                                  "approval_required": provider is not None,
                                  "approval_is_final": provider is not None,
                                  "entry_signal_basis": "completed_bar", "executable_z_filter_enabled": False,
                                  "llm_calls": 0})
        if provider is not None:
            print(json.dumps({"status": "approval_execution_mode", "approval_is_final": True,
                              "market_rechecks_after_approval": False,
                              "entry_signal_basis": "completed_bar", "executable_z_filter_enabled": False},
                             ensure_ascii=False),
                  file=sys.stderr, flush=True)
        stage = "execution_setup"
        broker = (DemoPairBroker(session_provider=auth, orders_enabled=True,
                                max_order_quantity=max(config.stock.max_contracts, config.index.max_contracts))
                  if args.mode == "demo" else RehearsalBroker())
        stream = StreamOpportunity(config, lambda event: session.capture(event))
        session = PipelineSession(config, stream.engine, broker, provider, recorder,
                                  base=base, mode=args.mode, clock=clock)
        if args.warmup:
            stage = "history_warmup"
            print("초기 준비: 과거 분봉을 공급한 뒤 실시간 시세를 기다립니다.", file=sys.stderr, flush=True)
            warmup = warmup_live(config, auth, stream, recorder, base, reference_path=args.history_reference)
            if isinstance(warmup, dict):
                ready = warmup.get("history_loaded") is True
                history_status = {"status": "history_ready" if ready else "history_waiting",
                                  "history_loaded": ready,
                                  "source": warmup.get("source", "NH_DOMESTIC_DEMO_REST"),
                                  "bars": len(stream.engine.history)}
                if not ready:
                    history_status.update(reason=warmup.get("reason"),
                                          required_completed_bars=config.baseline_window)
                print(json.dumps(history_status, ensure_ascii=False), file=sys.stderr, flush=True)
        session.start()
        stage = "market_stream"
        client = NHWebSocketClient([config.stock.symbol, config.index.symbol], session_provider=auth)
        flow = "규칙 후보 → 최신 가격·계좌 재검사 → " if provider is None else "규칙 후보 → LLM 승인 → 주문 실행 → "
        print(flow + ("NH 모의 주문" if args.mode == "demo" else "가상 주문") +
              " · 동시 한 페어 · 정상 청산 확인 후 자동 재진입", file=sys.stderr, flush=True)
        def on_message(message, at):
            stream.feed(message, at)
            session.poll()
            session.raise_if_failed()
        def on_idle(at):
            stream.advance(at)
            session.poll()
            session.raise_if_failed()
        def on_disconnect(at, reason):
            nonlocal websocket_failure
            if reason == "stream_stopped":
                # 정상 종료에는 마지막 호가를 유지하며 새로운 진입만 차단한다.
                session.stop("duration_finished")
                recorder.emit("events", {"status": "stream_stopped", "reason": (
                                             "failed_run_stopped" if websocket_failure else "run_finished"),
                                         "observed_at": at.isoformat()})
                session.poll()
                return
            # 종료 콜백이 원래 실패 이유를 지우지 않도록 이 시점의 진단을 보존한다.
            diagnostic = getattr(client, "disconnect_details", {})
            websocket_failure = safe_disconnect_details({**diagnostic, "reason": reason}
                                                        if isinstance(diagnostic, dict) else {"reason": reason})
            recorder.emit("events", {"status": "market_connection_failed",
                                     "reason": websocket_failure["reason"],
                                     "connection_phase": websocket_failure.get("phase"),
                                     **{key: websocket_failure[key] for key in (
                                         "http_status", "codes", "exception_type", "connected_seconds", "market_messages",
                                         "close_code", "received_close_code", "sent_close_code",
                                         "response_diagnostics", "close_message_kind")
                                        if key in websocket_failure}, "observed_at": at.isoformat()})
            # 연결 단절을 잘못된 가격 데이터로 분류하기 전에 연결 실패로 기록한다.
            session._record_failure("market_connection_lost")
            session.disconnect("feed_disconnected")
            stream.reset(at, "feed_disconnected")
            session.poll()
            # 거래 작업자가 중지된 뒤 시세만 재접속하는 반쪽 실행을 계속하지 않는다.
            description = "웹소켓 연결 실패: " + websocket_failure["reason"]
            if "phase" in websocket_failure:
                description += " / 단계: " + websocket_failure["phase"]
            if "http_status" in websocket_failure:
                description += " / HTTP " + str(websocket_failure["http_status"])
            raise PipelineConnectionError(description)
        result = asyncio.run(client.run(on_message, on_disconnect, duration=args.duration, on_idle=on_idle))
        received_market_messages = result.get("received_market_messages", 0)
        if type(received_market_messages) is not int or received_market_messages <= 0:
            received_market_messages = 0
            failure = "시세 메시지를 받지 못해 연결을 확인하지 못했습니다."
    except KeyboardInterrupt:
        failure = "사용자 종료 요청"
    except Exception as exc:
        from .runtime_calibration import DailyCalibrationError
        public_errors = (DailyCalibrationError, AppTokenError, PipelineConnectionError)
        if args.llm_provider != "none":
            from .decision_providers import DecisionProviderError
            public_errors += (DecisionProviderError,)
        # 이 예외는 연결기에서 공개 가능한 고정 메시지로 정규화했다.
        failure = (str(exc) if isinstance(exc, public_errors) else
                   type(exc).__name__ + ": 통합 실행을 완료하지 못했습니다.")
    finally:
        if session:
            session.close()
        elif provider:
            provider.close()
        observed = getattr(client, "received_market_messages", 0)
        if type(observed) is int and observed > received_market_messages:
            received_market_messages = observed
    details = session.summary() if session else {"orders_sent": 0, "llm_calls": 0,
        "cost_filter_enabled": config.cost_filter_enabled,
        "llm_enabled": args.llm_provider != "none", "approval_required": args.llm_provider != "none",
        "approval_is_final": args.llm_provider != "none",
        "entry_signal_basis": "completed_bar", "executable_z_filter_enabled": False,
        "decision_mode": "quant_only" if args.llm_provider == "none" else "llm_review",
        "model_provider": getattr(provider, "model_version", None),
        "synthetic_model": getattr(provider, "synthetic", False)}
    if websocket_failure is not None:
        details["websocket_disconnect"] = websocket_failure
    if auth_provider is not None:
        authentication = getattr(auth_provider, "authentication_metadata", None)
        if isinstance(authentication, dict):
            details["authentication"] = authentication
    details.update(received_market_messages=received_market_messages,
                   failure_stage=stage if failure else None,
                   connection_verified=received_market_messages > 0,
                   paired_observations_received=recorder.counts["observations"] > 0)
    details["success"] = bool(not failure and not details.get("recovery_required")
                              and details.get("decision_worker_joined", False))
    return recorder.directory, recorder.finish(error=failure, execution=details)


def run_pipeline(args, base):
    _validate_options(args)
    return _rehearsal(args, base) if args.mode == "rehearsal" else _live(args, base)
