"""후보 → 모델 판단 → 승인 재검사 → 주문을 한 실행에서 연결한다."""
from __future__ import annotations

import asyncio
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


class PipelineSession:
    """시세·모델·계좌 작업자의 결과는 주 스레드에서만 기록한다."""

    def __init__(self, config, engine, broker, provider, recorder, *, base, mode, clock):
        from .decision_runtime import DecisionCoordinator
        self.engine, self.broker, self.provider, self.recorder = engine, broker, provider, recorder
        self.mode, self.clock = mode, clock
        simulated = mode != "demo"
        state_path = (recorder.directory / "execution.jsonl" if simulated else
                      Path(base) / "results" / "domestic_demo_execution_state.jsonl")
        lock_path = recorder.directory / "execution.lock" if simulated else None
        self.executor = PairExecutor(config, broker, state_path, now=clock, lock_path=lock_path)
        if callable(getattr(provider, "recheck_risk", None)):
            self.executor.entry_risk_check = provider.recheck_risk
        self.execution = self.decisions = None
        self.started = False
        self.closed = False
        self.execution_joined = self.decision_joined = True
        try:
            if self.executor.summary().get("recovery_required"):
                raise RuntimeError("이전 미종결 거래 기록과 계좌를 먼저 확인해야 합니다.")
            self.execution = TradeCoordinator(config, engine, self.executor, recorder,
                                              clock=clock, approval_required=True, simulation=simulated)
            self.decisions = DecisionCoordinator(config, engine, self.execution, provider,
                                                 recorder=recorder, clock=clock)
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
            self.decisions.request_stop("market_stream_invalid")
        self.decisions.capture(event)

    def poll(self):
        events = self.decisions.poll() + self.execution.drain()
        state = self.execution.summary()
        if state.get("worker_finished") and state.get("candidate_attempts", 0):
            self.decisions.request_stop("execution_completed")
        for event in events:
            if event.get("status") in {"reviewed_candidate", "rejected", "waiting", "decision_blocked",
                                        "state_changed", "execution_candidate_queued", "execution_worker_failed"}:
                print(json.dumps({key: event[key] for key in ("status", "phase", "reason") if key in event},
                                 ensure_ascii=False), file=sys.stderr, flush=True)
        return events

    def stop(self, reason="run_finished"):
        self.decisions.request_stop(reason)
        self.execution.request_stop(reason)

    def disconnect(self, reason="feed_disconnected"):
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
        self.decision_joined = self.decisions.close(timeout=35)
        self.poll()
        if self.decision_joined:
            self.provider.close()

    def summary(self):
        execution = self.execution.summary()
        decisions = self.decisions.summary()
        simulated = self.mode != "demo"
        simulated_orders = self.broker.orders_sent if simulated else 0
        return {"pipeline_mode": self.mode, "execution_mode": "paper" if simulated else "domestic_demo",
                "approval_required": True, "model_provider": self.provider.model_version,
                "synthetic_model": self.provider.synthetic,
                "orders_sent": 0 if simulated else self.broker.orders_sent,
                "simulated_orders": simulated_orders,
                "llm_usage": self.provider.usage_summary() if hasattr(self.provider, "usage_summary") else None,
                "llm_context": self.provider.context_summary() if hasattr(self.provider, "context_summary") else None,
                "llm_calls": decisions.get("llm_calls", 0), "decision_flow": decisions,
                "execution": execution, "execution_worker_joined": self.execution_joined,
                "decision_worker_joined": self.decision_joined,
                "recovery_required": not self.execution_joined or execution.get("recovery_required", False),
                "notice": ("모델 응답과 체결이 가상인 전체 연결 시험입니다. NH 계좌 주문·전략 성과가 아닙니다."
                           if self.mode == "rehearsal" else
                           "실제 시세와 가상 체결을 사용합니다. NH 계좌에 주문하지 않습니다."
                           if simulated else "LLM 승인 후보에 한해 국내 모의계좌 주문·체결·청산을 수행합니다.")}


def _provider(args, config, recorder, clock):
    from .decision_providers import MockDecisionProvider, ConfiguredDecisionProvider
    if args.llm_provider == "mock":
        return MockDecisionProvider(args.mock_decision, clock=clock)
    return ConfiguredDecisionProvider(config, audit_dir=recorder.directory / "llm_audit",
                                      evidence_path=args.llm_evidence, risk_path=args.llm_risk_config,
                                      env_file=args.env_file, clock=clock)


def _validate_options(args):
    if args.mode not in {"rehearsal", "paper", "demo"} or args.llm_provider not in {"mock", "configured"}:
        raise ValueError("실행 모드·모델 연결 방식을 확인하세요.")
    if isinstance(args.duration, bool) or not math.isfinite(args.duration) or not 0 < args.duration <= 23400:
        raise ValueError("실행 시간은 0초 초과 23400초 이하입니다.")
    if args.mode == "demo" and (not args.demo_orders or args.llm_provider != "configured"):
        raise ValueError("NH 모의 주문은 --mode demo --llm-provider configured --demo-orders가 모두 필요합니다. 가짜 승인은 사용할 수 없습니다.")
    if args.mode != "demo" and args.demo_orders:
        raise ValueError("--demo-orders는 --mode demo에서만 사용합니다.")
    if args.mode == "rehearsal" and args.llm_provider != "mock":
        raise ValueError("합성 연결 시험은 --llm-provider mock을 사용합니다.")
    if args.mode == "rehearsal" and (args.warmup or args.history_reference):
        raise ValueError("합성 연결 시험에는 과거 실시간 시세를 공급하지 않습니다.")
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


def _rehearsal(args, base):
    from .synthetic import demo_config, demo_snapshots
    config, rows = demo_config(), demo_snapshots()
    current = [rows[0].observed_at]
    clock = lambda: current[0]
    recorder = RunRecorder(args.output, Path(base), "approved_pipeline_rehearsal", config.to_dict())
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
        if args.mock_decision == "ENTER":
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
    details = session.summary() if session else {"orders_sent": 0, "llm_calls": 0}
    state = details.get("execution", {})
    expected = (state.get("phase") == "CLOSED" and state.get("flat_verified") and details.get("simulated_orders") == 4
                if args.mock_decision == "ENTER" else details.get("simulated_orders") == 0)
    details["success"] = bool(found and expected and not failure and not details.get("recovery_required")
                              and details.get("decision_worker_joined", False))
    return recorder.directory, recorder.finish(error=failure, execution=details)


def _live(args, base):
    from .bootstrap import warmup_live
    from .calibration import validate_daily_calibration
    from .demo_broker import DemoPairBroker
    from .environment import load_live_environment
    from .execution_commands import _SharedSession
    from .nh_websocket import DemoSessionProvider, NHWebSocketClient
    from .streaming import StreamOpportunity

    config = EngineConfig.from_dict(read_json(args.config))
    clock = lambda: datetime.now(KST)
    now = clock()
    if config.beta_calibration is not None and args.llm_provider != "configured":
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
    provider = session = None
    failure = None
    received_market_messages = 0
    client = None
    try:
        print("초기 준비: 모델 설정과 기업 자료 수집을 확인합니다.", file=sys.stderr, flush=True)
        provider = _provider(args, config, recorder, clock)
        credentials = load_live_environment(Path(base).parent / ".env", env_file=args.env_file)
        auth = _SharedSession(DemoSessionProvider(environ=credentials))
        if args.llm_provider == "configured":
            from .runtime_calibration import prepare_daily_config
            print("초기 준비: 당일 베타를 확인하고 필요하면 다시 조회합니다.", file=sys.stderr, flush=True)
            config = prepare_daily_config(config, auth, clock=clock, output_dir=recorder.directory)
            provider.config = config
            print(json.dumps({"status": "model_ready", "model": provider.model_version,
                              "context": provider.context_summary()}, ensure_ascii=False), file=sys.stderr, flush=True)
        broker = (DemoPairBroker(session_provider=auth, orders_enabled=True,
                                max_order_quantity=max(config.stock.max_contracts, config.index.max_contracts))
                  if args.mode == "demo" else RehearsalBroker())
        stream = StreamOpportunity(config, lambda event: session.capture(event))
        session = PipelineSession(config, stream.engine, broker, provider, recorder,
                                  base=base, mode=args.mode, clock=clock)
        if args.warmup:
            print("초기 준비: 과거 분봉을 공급한 뒤 실시간 시세를 기다립니다.", file=sys.stderr, flush=True)
            warmup_live(config, auth, stream, recorder, base, reference_path=args.history_reference)
        session.start()
        client = NHWebSocketClient([config.stock.symbol, config.index.symbol], session_provider=auth)
        print("후보 → 모델 판단 → 승인 재검사 → " + ("NH 모의 주문" if args.mode == "demo" else "가상 주문") +
              " · 한 실행에서 최대 한 페어 진입", file=sys.stderr, flush=True)
        def on_message(message, at):
            stream.feed(message, at)
            session.poll()
        def on_idle(at):
            stream.advance(at)
            session.poll()
        def on_disconnect(at, reason):
            if reason == "stream_stopped":
                # 정상 종료에는 마지막 호가를 유지하며 새로운 진입만 차단한다.
                session.stop("duration_finished")
                recorder.emit("events", {"status": "stream_stopped", "reason": "run_finished",
                                         "observed_at": at.isoformat()})
                session.poll()
                return
            session.disconnect("feed_disconnected")
            stream.reset(at, "feed_disconnected")
            session.poll()
            # 거래 작업자가 중지된 뒤 시세만 재접속하는 반쪽 실행을 계속하지 않는다.
            raise RuntimeError("market_connection_lost")
        result = asyncio.run(client.run(on_message, on_disconnect, duration=args.duration, on_idle=on_idle))
        received_market_messages = result.get("received_market_messages", 0)
        if type(received_market_messages) is not int or received_market_messages <= 0:
            received_market_messages = 0
            failure = "시세 메시지를 받지 못해 연결을 확인하지 못했습니다."
    except KeyboardInterrupt:
        failure = "사용자 종료 요청"
    except Exception as exc:
        from .decision_providers import DecisionProviderError
        # 이 예외는 연결기에서 공개 가능한 고정 메시지로 정규화했다.
        failure = str(exc) if isinstance(exc, DecisionProviderError) else type(exc).__name__ + ": 통합 실행을 완료하지 못했습니다."
    finally:
        if session:
            session.close()
        elif provider:
            provider.close()
        observed = getattr(client, "received_market_messages", 0)
        if type(observed) is int and observed > received_market_messages:
            received_market_messages = observed
    details = session.summary() if session else {"orders_sent": 0, "llm_calls": 0}
    details.update(received_market_messages=received_market_messages,
                   connection_verified=received_market_messages > 0,
                   paired_observations_received=recorder.counts["observations"] > 0)
    details["success"] = bool(not failure and not details.get("recovery_required")
                              and details.get("decision_worker_joined", False))
    return recorder.directory, recorder.finish(error=failure, execution=details)


def run_pipeline(args, base):
    _validate_options(args)
    return _rehearsal(args, base) if args.mode == "rehearsal" else _live(args, base)
