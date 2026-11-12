"""NH 국내 모의계좌 주문 경로 스모크 시험. 전략 신호와 격리된 1회 진입·즉시 청산.

이 모듈은 Z-score 신호와 비용 대비 기회 판정을 사용하지 않는다. 대신 전략과 같은
정수 헤지 사이징, 호가 신선도·잔량, 총명목금액 한도, 수수료 설정, 계좌 잔고·미체결·
주문가능수량 검사, 두 레그 체결 추적, 부분 체결 취소·청산 복구를 그대로 사용한다.
스모크 결과는 "주문 API 경로가 실제 DEMO 서버에서 동작한다"는 증거일 뿐, 전략
거래 성공(STRATEGY_E2E_SUCCESS)으로 보고하지 않는다. LLM은 호출하지 않는다.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, time as dtime, timedelta
import hashlib
import json
import math
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
import threading
import time

from .engine import OpportunityEngine
from .execution import ExecutionError, PairExecutor
from .models import KST, PairSnapshot, parse_time
from .sizing import choose_quantities
from .statistics import spread_value

SMOKE_MODEL_ID = "demo_order_path_smoke"
SKIPPED_STRATEGY_GATES = ("executable_signal_not_valid", "cost_exceeds_opportunity")
_FAR = 1e15  # 스모크 후보의 목표·손절 현금 스프레드는 도달 불가능한 값으로 둔다.


def _positive(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)


def smoke_trade_check(config, candidate, row, now):
    """엔진의 안전 검사만 수행하고 신호·수익성 게이트는 건너뛴다. 생략 항목은 결과에 명시한다."""
    engine = OpportunityEngine(config)
    problem = engine._quote_problem(row, now)
    if problem:
        return {"ready": False, "reason": problem}
    if (now - row.naver.bar_end).total_seconds() > config.max_bar_age_seconds:
        return {"ready": False, "reason": "stale_bar"}
    frozen = candidate["frozen_spread"]
    na, ni = [leg["quantity"] for leg in candidate["legs"]]
    a, b = row.naver, row.index
    high = candidate["direction"] == "SHORT_SPREAD"
    available = (a.bid_qty, b.ask_qty) if high else (a.ask_qty, b.bid_qty)
    if na > available[0] or ni > available[1]:
        return {"ready": False, "reason": "insufficient_quote_depth"}
    an, bi = na * config.naver.multiplier, ni * config.index.multiplier
    gross_notional = an * a.ask + bi * b.ask
    if gross_notional > config.max_gross_notional:
        return {"ready": False, "reason": "gross_notional_limit"}
    # 후보 생성 시 사용한 기준가격으로 정수 헤지 오차를 다시 계산한다.
    effective_beta = bi * frozen["reference_index"] / (an * frozen["reference_naver"])
    hedge_error = abs(effective_beta / candidate["model"]["beta"] - 1)
    if hedge_error > config.max_hedge_error + 1e-12:
        return {"ready": False, "reason": "hedge_error_limit", "hedge_error": hedge_error}
    stock_fee, index_fee = config.stock.fee_at(a.ask), config.index.fee_at(b.ask)
    if stock_fee is None or index_fee is None:
        return {"ready": False, "reason": "unverified_instrument_metadata"}
    spread_cost = an * (a.ask - a.bid) + bi * (b.ask - b.bid)
    stock_tick = max(config.stock.tick_at(a.bid), config.stock.tick_at(a.ask))
    index_tick = max(config.index.tick_at(b.bid), config.index.tick_at(b.ask))
    slippage = 2 * config.slippage_ticks * (an * stock_tick + bi * index_tick)
    fees = 2 * (na * stock_fee + ni * index_fee)
    ma, mb = (a.bid + a.ask) / 2, (b.bid + b.ask) / 2
    return {"ready": True, "reason": "smoke_safety_checks_passed",
            "strategy_signal_gates_skipped": list(SKIPPED_STRATEGY_GATES),
            "z_score": None, "spread": spread_value(ma, mb, frozen["beta"], frozen["reference_naver"], frozen["reference_index"]),
            "cash_spread": an * ma - bi * mb, "gross_notional": gross_notional,
            "hedge_error": hedge_error, "effective_beta": effective_beta,
            "round_trip_cost": spread_cost + slippage + fees,
            "cost_components": {"bid_ask": spread_cost, "slippage": slippage, "fees": fees},
            "expected_pnl": None, "fees_estimated": True,
            "fee_sources": [config.stock.fee_source, config.index.fee_source],
            "checked_at": now.isoformat()}


class SmokePairExecutor(PairExecutor):
    """기존 집행 상태기계를 그대로 쓰되, 진입 재검사에서 신호 게이트만 스모크 검사로 바꾼다.

    두 레그 체결이 확인된 OPEN 상태에서는 스프레드 목표를 기다리지 않고 즉시 청산한다.
    hold_seconds(기본 0, 최대 60)를 주면 그 시간만 보유한 뒤 청산한다. 보유 중 계좌 잔고를
    읽기 전용으로 조회해 증거를 남기기 위한 것이며, 장 마감·최대 보유·손절 신호는 그대로 우선한다.
    """

    hold_seconds = 0.0

    def _trade_check(self, candidate, snapshot, at):
        if candidate.get("smoke_test") is not True or candidate.get("model", {}).get("model_id") != SMOKE_MODEL_ID:
            raise ExecutionError("smoke_candidate_required")
        return smoke_trade_check(self.config, candidate, snapshot, at)

    def _exit_signal(self, at):
        standard = super()._exit_signal(at)
        if standard in ("session_flatten", "max_holding_time"):
            return standard
        if self.hold_seconds and self.opened_at and (at - self.opened_at).total_seconds() < self.hold_seconds:
            return standard if standard == "spread_stop" else None
        return "smoke_flatten_after_fill"


def build_smoke_candidate(config, beta, row, now, *, calibration=None):
    """실제 호가·당일 베타로 전략과 같은 정수 헤지 수량을 정하고 잔량이 있는 방향을 고른다."""
    now = parse_time(now)
    if not isinstance(row, PairSnapshot) or row.data_kind != "live_market" or row.source != "NH_DOMESTIC_DEMO_WS":
        raise ExecutionError("live_market_snapshot_required")
    if not _positive(beta):
        raise ExecutionError("nonpositive_beta")
    engine = OpportunityEngine(config)
    problem = engine._quote_problem(row, now)
    if problem:
        raise ExecutionError(problem)
    a, b = row.naver, row.index
    ref_a, ref_b = (a.bid + a.ask) / 2, (b.bid + b.ask) / 2
    sizing = choose_quantities(config, beta, ref_a, ref_b, a.ask, b.ask)
    if not sizing["ready"]:
        raise ExecutionError(sizing["reason"])
    na, nb = sizing["naver_quantity"], sizing["index_quantity"]
    if a.bid_qty >= na and b.ask_qty >= nb:
        direction, sign = "SHORT_SPREAD", 1
    elif a.ask_qty >= na and b.bid_qty >= nb:
        direction, sign = "LONG_SPREAD", -1
    else:
        raise ExecutionError("insufficient_quote_depth")
    coefficient = na * config.naver.multiplier * ref_a
    frozen = {"mean": 0.0, "std": 1.0, "beta": sizing["effective_beta"],
              "reference_naver": ref_a, "reference_index": ref_b,
              "cash_scale": coefficient, "cash_offset": 1 - sizing["effective_beta"],
              "target_cash_spread": -sign * _FAR, "stop_cash_spread": sign * _FAR,
              "smoke_note": "목표·손절은 도달 불가능한 값이며 체결 확인 즉시 청산한다."}
    expires = min(now + timedelta(seconds=config.candidate_ttl_seconds),
                  datetime.combine(now.date(), dtime.fromisoformat(config.entry_cutoff), now.tzinfo))
    model = {"model_id": SMOKE_MODEL_ID, "session_day": now.date().isoformat(), "beta": beta,
             "reference_naver": ref_a, "reference_index": ref_b,
             "beta_source": "daily_calibration" if calibration else "explicit",
             "beta_session_date": calibration.get("session_date") if calibration else None,
             "beta_window": calibration.get("window") if calibration else None}
    candidate = {"schema_version": "1.0", "smoke_test": True, "created_at": now.isoformat(),
                 "expires_at": expires.isoformat(), "data_kind": row.data_kind, "source": row.source,
                 "execution_mode": "domestic_demo_smoke", "direction": direction, "model": model,
                 "signal": {"kind": "none", "note": "전략 Z-score 신호가 아닌 주문 경로 스모크 시험"},
                 "sizing": sizing, "frozen_spread": frozen,
                 "legs": [{"symbol": config.naver.symbol, "name": config.naver.name,
                           "side": "SELL" if sign > 0 else "BUY", "quantity": na,
                           "multiplier": config.naver.multiplier, "contract_month": config.naver.contract_month,
                           "expiry_date": config.naver.expiry_date},
                          {"symbol": config.index.symbol, "name": config.index.name,
                           "side": "BUY" if sign > 0 else "SELL", "quantity": nb,
                           "multiplier": config.index.multiplier, "contract_month": config.index.contract_month,
                           "expiry_date": config.index.expiry_date}],
                 "risk_plan": {"max_holding_seconds": config.max_holding_seconds,
                               "flatten_at": datetime.combine(now.date(), dtime.fromisoformat(config.flatten_time), now.tzinfo).isoformat(),
                               "exit_policy": "flatten_immediately_after_both_legs_fill",
                               "requires_account_margin_and_loss_checks": True,
                               "requires_two_leg_fill_management": True},
                 "snapshot": row.to_dict(),
                 "limitations": ["전략 신호가 아닌 주문 API 스모크 시험", "전략 성과·수렴·수익성과 무관",
                                 "비용 추정이며 체결·증거금 확인은 별도 필요"]}
    evaluation = smoke_trade_check(config, candidate, row, now)
    if not evaluation["ready"]:
        raise ExecutionError(evaluation["reason"])
    candidate["trade_estimate"] = evaluation
    candidate["candidate_id"] = "smoke-" + hashlib.sha256(json.dumps(
        {"time": now.isoformat(), "direction": direction, "sizing": sizing, "symbols": [config.naver.symbol, config.index.symbol]},
        sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
    return candidate


def smoke_preconditions(config, now, *, latest_start="14:45"):
    """주문 전 시각·종목·보정 조건. 통신 없음."""
    from .calibration import validate_daily_calibration
    now = parse_time(now)
    if config.beta_calibration is None:
        raise ValueError("당일 일봉 베타(beta_calibration)가 있는 설정이 필요합니다.")
    fit = validate_daily_calibration(config.beta_calibration, config, now)
    for instrument in (config.stock, config.index):
        if (instrument.symbol.startswith("SYN_") or "REQUIRED" in instrument.symbol
                or instrument.multiplier is None or instrument.expiry_date is None
                or instrument.expiry_date <= now.date().isoformat()):
            raise ValueError("현재 거래 가능한 두 실제 종목 설정이 필요합니다.")
        if instrument.fee_per_contract is None and instrument.fee_rate is None:
            raise ValueError("비용 추정에 사용할 수수료 설정이 필요합니다.")
    clock = now.time().replace(tzinfo=None)
    if now.weekday() >= 5 or not dtime.fromisoformat(config.entry_start) <= clock < dtime.fromisoformat(config.entry_cutoff):
        raise ValueError("신규 진입 시간(09:00~15:00) 밖에서는 스모크 시험을 시작하지 않습니다.")
    if clock >= dtime.fromisoformat(latest_start):
        raise ValueError(f"{latest_start} 이후에는 {config.flatten_time} 전 안전한 청산을 보장할 수 없어 시작하지 않습니다.")
    return fit


def _fresh(config, row, now):
    if row is None:
        return "latest_snapshot_unavailable"
    if not 0 <= (now - row.observed_at).total_seconds() <= config.max_quote_age_seconds:
        return "stale_execution_snapshot"
    problem = OpportunityEngine(config)._quote_problem(row, now)
    if problem:
        return problem
    if (now - row.naver.bar_end).total_seconds() > config.max_bar_age_seconds:
        return "stale_bar"
    return None


def _mask_order(order):
    """주문번호는 해시로만 남긴다."""
    masked = {key: value for key, value in order.items() if key not in ("id", "broker_row")}
    if order.get("id"):
        masked["id_sha256_12"] = hashlib.sha256(str(order["id"]).encode()).hexdigest()[:12]
    return masked


def account_view(broker, at):
    """보유 중 계좌 상태(주문내역·잔고·예수금)를 같은 세션으로 읽기만 한다. 주문번호는 해시로 가린다.

    증거 수집용이며 거래 흐름을 바꾸지 않는다. 조회 실패는 오류 분류만 남기고 삼킨다.
    """
    mask = lambda value: None if value in (None, "") else "ord_" + hashlib.sha256(str(value).encode()).hexdigest()[:10]
    try:
        orders = [{"order_id_masked": mask(row.get("id")), "original_id_masked": mask(row.get("original_id")),
                   **{key: value for key, value in row.items() if key not in ("id", "original_id", "broker_row")}}
                  for row in broker.orders()]
        positions = broker.positions()
        deposit = broker.deposit()
    except Exception as exc:
        return {"taken_at": at.isoformat(), "error": type(exc).__name__}
    return {"taken_at": at.isoformat(), "environment": "DEMO", "source": "smoke-demo session (read-only, during hold)",
            "order_history": orders, "order_history_count": len(orders),
            "pending_order_count": sum(1 for row in orders if (row.get("remaining") or 0) > 0),
            "positions": positions, "open_position_count": len(positions),
            "deposit": {key: deposit.get(key) for key in ("business_date", "ord_psb_tot_amt", "ord_psb_csh_amt",
                                                          "fee", "dps_csh_amt")}}


def smoke_demo(args, base):
    """NH 국내 DEMO에서 스모크 1회: 사전검사 → 두 레그 시장가 진입 → 체결 확인 → 즉시 청산 → 잔고 대사."""
    from .demo_broker import DemoPairBroker
    from .environment import load_live_environment
    from .execution_commands import _SharedSession
    from .io import RunRecorder, read_json
    from .models import EngineConfig
    from .nh_websocket import DemoSessionProvider, NHWebSocketClient
    from .streaming import StreamOpportunity
    from .terminal_events import print_terminal_event

    if not getattr(args, "demo_orders", False):
        raise ValueError("smoke-demo에는 --demo-orders가 필요합니다. 이 명령은 NH 모의계좌에 실제 주문을 보냅니다.")
    wait_seconds = float(getattr(args, "wait_seconds", 300) or 300)
    max_seconds = float(getattr(args, "max_seconds", 240) or 240)
    if not 10 <= wait_seconds <= 900 or not 30 <= max_seconds <= 900:
        raise ValueError("대기 시간은 10~900초, 거래 제한시간은 30~900초입니다.")
    hold_seconds = float(getattr(args, "hold_seconds", 0) or 0)
    if not 0 <= hold_seconds <= 60 or hold_seconds + 30 > max_seconds:
        raise ValueError("보유 시간은 0~60초이며 거래 제한시간보다 30초 이상 짧아야 합니다.")
    config = EngineConfig.from_dict(read_json(args.config))
    clock = lambda: datetime.now(KST)
    fit = smoke_preconditions(config, clock())
    beta = fit["beta"]
    credentials = load_live_environment(Path(base).parent / ".env", env_file=getattr(args, "env_file", None))
    provider = _SharedSession(DemoSessionProvider(environ=credentials))
    recorder = RunRecorder(getattr(args, "output", None), Path(base), "domestic_demo_smoke", config.to_dict())
    recorder.event_sink = print_terminal_event
    queue = SimpleQueue()
    broker = DemoPairBroker(session_provider=provider, orders_enabled=True, emit=queue.put,
                            max_order_quantity=max(config.stock.max_contracts, config.index.max_contracts))
    symbols = [config.stock.symbol, config.index.symbol]
    report = {"mode": "domestic_demo_smoke", "smoke_test": True, "strategy_trade": False,
              "llm_calls": 0, "beta": beta, "beta_session_date": fit["session_date"],
              "started_at": clock().isoformat(), "orders_sent": 0, "cancels_sent": 0,
              "execution_journal": str(Path(base) / "results" / "domestic_demo_execution_state.jsonl"),
              "notice": "주문 API 경로 스모크 시험이며 전략 거래 성공이 아닙니다. 모의계좌 손익은 전략 성과가 아닙니다."}

    def drain(latest):
        while True:
            try:
                event = queue.get_nowait()
            except Empty:
                return latest
            kind = event.get("type")
            if kind == "snapshot":
                recorder.emit("observations", event["snapshot"])
                try:
                    latest = PairSnapshot.from_dict(event["snapshot"])
                except (ValueError, TypeError, KeyError):
                    latest = None
            elif kind == "engine":
                recorder.emit("events", dict(event["result"]))
            elif kind == "ws_message":
                recorder.emit("ws_messages", {"received_at": event["received_at"], "message": event["message"]})
            else:
                recorder.emit("events", {key: value for key, value in event.items() if key != "orders"} if event.get("event") else event)
                if event.get("status") in ("stream_reset", "invalid_stream_record"):
                    feed_state["valid"] = False
                    feed_state["reason"] = event.get("reason")
                    latest = None

    feed_state = {"valid": True, "reason": None, "stop": False, "messages": 0}
    executor = None
    error = None
    stage = "account_preflight"
    try:
        print("스모크 1단계: 계좌 사전검사(주문 없음)", file=sys.stderr, flush=True)
        preflight = broker.account_preflight([{"symbol": symbols[0]}, {"symbol": symbols[1]}])
        drain(None)
        report["preflight_before"] = preflight
        if not preflight.get("account_clear"):
            raise RuntimeError("기존 포지션 또는 미체결이 있어 스모크 주문을 보내지 않습니다.")
        stage = "executor"
        state_path = Path(base) / "results" / "domestic_demo_execution_state.jsonl"
        executor = SmokePairExecutor(config, broker, state_path, emit=queue.put)
        executor.hold_seconds = hold_seconds
        report["hold_seconds"] = hold_seconds
        if executor.summary().get("recovery_required"):
            raise RuntimeError("이전 미종결 거래 기록이 있어 스모크 주문을 보내지 않습니다.")
        executor.entry_guard = lambda: feed_state["valid"] and not feed_state["stop"]
        stage = "market_stream"
        stream = StreamOpportunity(config, queue.put)
        base_monotonic = time.monotonic
        client = NHWebSocketClient(symbols, session_provider=provider,
                                   monotonic=lambda: base_monotonic() + (1e6 if feed_state["stop"] else 0.0))

        def on_message(message, at):
            stream.feed(message, at)
            feed_state["messages"] += 1

        def on_idle(at):
            stream.advance(at)

        def on_disconnect(at, reason):
            if reason == "stream_stopped":
                return
            stream.reset(at, "feed_disconnected")
            feed_state["valid"] = False
            feed_state["reason"] = reason

        def run_stream():
            try:
                asyncio.run(client.run(on_message, on_disconnect, duration=wait_seconds + max_seconds + 120, on_idle=on_idle))
            except Exception as exc:  # 스레드 예외는 분류만 남긴다.
                feed_state["valid"] = False
                feed_state["reason"] = type(exc).__name__

        thread = threading.Thread(target=run_stream, name="nh-demo-smoke-stream", daemon=True)
        thread.start()
        print("스모크 2단계: 웹소켓 시세 수신 후 첫 완료 분봉·신선한 호가 대기", file=sys.stderr, flush=True)
        latest, candidate = None, None
        deadline = time.monotonic() + wait_seconds
        last_reason = None
        while time.monotonic() < deadline:
            latest = drain(latest)
            now = clock()
            if not feed_state["valid"]:
                raise RuntimeError("시세 수신이 중단되어 스모크 주문을 보내지 않습니다: " + str(feed_state["reason"]))
            problem = _fresh(config, latest, now)
            if problem is None:
                try:
                    candidate = build_smoke_candidate(config, beta, latest, now, calibration=config.beta_calibration)
                    break
                except ExecutionError as exc:
                    last_reason = str(exc)
            else:
                last_reason = problem
            time.sleep(0.5)
        if candidate is None:
            raise RuntimeError("신선한 두 레그 호가·완료 분봉을 확보하지 못해 주문을 보내지 않습니다: " + str(last_reason))
        recorder.emit("candidates", candidate)
        report["candidate"] = {key: candidate[key] for key in ("candidate_id", "direction", "legs", "sizing", "trade_estimate", "created_at", "expires_at")}
        print(json.dumps({"status": "smoke_candidate", "direction": candidate["direction"],
                          "legs": [(leg["symbol"], leg["side"], leg["quantity"]) for leg in candidate["legs"]],
                          "gross_notional": candidate["trade_estimate"]["gross_notional"],
                          "hedge_error": candidate["trade_estimate"]["hedge_error"]}, ensure_ascii=False),
              file=sys.stderr, flush=True)
        stage = "entry"
        latest_box = [latest]

        def refresh():
            # 계좌 조회(약 1초/건)가 끝난 뒤에도 최초 호가가 아닌 최신 호가로 주문 전 재검사한다.
            latest_box[0] = drain(latest_box[0])
            return latest_box[0]

        executor.snapshot_provider = refresh
        print("스모크 3단계: 두 레그 시장가 진입 주문(NH 모의계좌)", file=sys.stderr, flush=True)
        executor.enter(candidate, now=clock())
        latest = refresh()
        stage = "fill_tracking"
        deadline = time.monotonic() + max_seconds
        forced = False
        next_poll = time.monotonic() + 2.0
        while executor.phase not in executor.TERMINAL:
            latest = refresh()
            if time.monotonic() >= next_poll:
                executor.step(snapshot=latest, now=clock())
                next_poll = time.monotonic() + 2.0
                if hold_seconds and executor.phase == "OPEN" and "position_open_snapshot" not in report:
                    report["position_open_snapshot"] = account_view(broker, clock())
            if time.monotonic() >= deadline:
                if not forced:
                    forced = True
                    executor.force_exit("smoke_time_limit", now=clock())
                    deadline = time.monotonic() + 60
                else:
                    break
            time.sleep(0.25)
        latest = refresh()
        stage = "account_reconciliation"
        feed_state["stop"] = True
        print("스모크 4단계: 최종 잔고·미체결·예수금 대사(주문 없음)", file=sys.stderr, flush=True)
        after = broker.account_preflight([{"symbol": symbols[0]}, {"symbol": symbols[1]}])
        drain(latest)
        report["preflight_after"] = after
    except KeyboardInterrupt:
        error = "사용자 종료 요청"
    except Exception as exc:
        error = type(exc).__name__ + ": " + (str(exc) if isinstance(exc, (RuntimeError, ValueError)) else "스모크 실행을 완료하지 못했습니다.")
    finally:
        feed_state["stop"] = True
        details = executor.summary() if executor else {}
        if executor:
            try:
                executor.close()
            except Exception:
                pass
        drain(None)
    details = dict(details)
    details["orders"] = [_mask_order(order) for order in details.get("orders", [])]
    after = report.get("preflight_after") or {}
    report.update(error=error, failure_stage=stage if error else None, execution=details,
                  orders_sent=getattr(broker, "orders_sent", 0), cancels_sent=getattr(broker, "cancels_sent", 0),
                  requests_attempted=getattr(broker, "requests_attempted", 0),
                  received_market_messages=feed_state["messages"],
                  flat_verified=bool(details.get("flat_verified")),
                  final_account_clear=bool(after.get("account_clear")),
                  recovery_required=bool(details.get("recovery_required")) or (executor is not None and details.get("phase") not in ("CLOSED", "IDLE")),
                  deposit_before=(report.get("preflight_before") or {}).get("deposit"),
                  deposit_after=after.get("deposit"),
                  completed_at=clock().isoformat())
    report["success"] = bool(not error and details.get("phase") == "CLOSED" and details.get("flat_verified")
                             and after.get("account_clear") and report["orders_sent"] >= 2)
    report["demo_api_e2e_success"] = report["success"]
    return recorder.directory, recorder.finish(error=error, execution=report)
