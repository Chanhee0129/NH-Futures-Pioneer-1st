"""시간·신호 시험. --demo-orders는 국내 모의계좌로 실제 1계약을 주문합니다."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

import test_api as api
from demo_broker import DemoBroker, BrokerError, SchemaError, OrderRejected, UnknownOrderOutcome


class RehearsalError(ValueError):
    """인증정보를 포함하지 않는 내부 검사 오류."""


@dataclass(frozen=True)
class Schedule:
    cutoff: datetime
    entry: datetime
    exit: datetime

    @property
    def ready_by(self):
        return self.entry - timedelta(seconds=30)

    def public(self):
        return {name: getattr(self, name).isoformat() for name in
                ("cutoff", "ready_by", "entry", "exit")}


def make_schedule(day, cutoff, entry, exit_time, *, timer_only=False):
    if not re.fullmatch(r"[0-9]{8}", day):
        raise RehearsalError("날짜는 YYYYMMDD입니다.")
    parsed = []
    for value in (cutoff, entry, exit_time):
        if not re.fullmatch(r"[0-9]{2}:[0-9]{2}(:[0-9]{2})?", value):
            raise RehearsalError("시간은 HH:MM 또는 HH:MM:SS입니다.")
        fmt = "%Y%m%d %H:%M:%S" if value.count(":") == 2 else "%Y%m%d %H:%M"
        parsed.append(datetime.strptime(day + " " + value, fmt).replace(tzinfo=api.KST))
    plan = Schedule(*parsed)
    if not plan.cutoff < plan.entry < plan.exit:
        raise RehearsalError("관측 마감 < 진입 < 청산 순서여야 합니다.")
    if not timer_only:
        if plan.cutoff >= plan.ready_by:
            raise RehearsalError("관측 마감은 진입 30초 전보다 빨라야 합니다.")
        if plan.cutoff.weekday() >= 5:
            raise RehearsalError("주말은 온라인 시험일로 사용할 수 없습니다.")
        if plan.cutoff.strftime("%H%M%S") < "090000" or plan.exit.strftime("%H%M%S") >= "153500":
            raise RehearsalError("온라인 리허설은 09:00 이후, 15:35 이전으로 설정합니다.")
    return plan


def cutoff_signal(body, symbol, plan, previous_close, *, quantity=1):
    """봉 시각을 시작 시각으로 보수적으로 취급. 늦은 봉/다른 날짜는 제외."""
    if body.get("sym") != symbol or not isinstance(body.get("Occurs1"), list):
        raise RehearsalError("분봉 종목 또는 응답 구조가 다릅니다.")
    previous_close = Decimal(str(previous_close))
    if not previous_close.is_finite() or previous_close <= 0:
        raise RehearsalError("전 거래일 종가가 유효하지 않습니다.")
    eligible = []
    seen = {}
    for row in body["Occurs1"]:
        if not isinstance(row, dict):
            raise RehearsalError("분봉 행이 객체가 아닙니다.")
        if str(row.get("occurs1_ref_dt", "")) != plan.cutoff.strftime("%Y%m%d"):
            continue
        stamp = str(row.get("occurs1_exch_tm", ""))
        if not re.fullmatch(r"[0-9]{6}", stamp):
            raise RehearsalError("당일 분봉 시각 형식을 확인해야 합니다.")
        start = datetime.strptime(plan.cutoff.strftime("%Y%m%d") + stamp, "%Y%m%d%H%M%S").replace(tzinfo=api.KST)
        end = start + timedelta(minutes=1)
        if start.strftime("%H%M%S") < "084500" or end > plan.cutoff:
            continue
        close = Decimal(str(row.get("occurs1_close_pric", "")))
        if not close.is_finite() or close <= 0:
            raise RehearsalError("사용 범위의 분봉 종가가 유효하지 않습니다.")
        if start in seen and seen[start] != close:
            raise RehearsalError("동일 시각의 분봉 종가가 서로 다릅니다.")
        seen[start] = close
        eligible.append((end, start, close))
    if not eligible:
        raise RehearsalError("관측 마감까지 완성된 당일 분봉이 없습니다.")
    end, start, close = max(eligible, key=lambda x: x[0])
    age = (plan.cutoff - end).total_seconds()
    if age > 120:
        raise RehearsalError("마지막 완성봉이 관측 마감보다 2분 넘게 오래됐습니다.")
    ratio = close / previous_close - 1
    direction = "BUY" if ratio > 0 else "SELL" if ratio < 0 else "NO_TRADE"
    return {
        "rule": "sign(cutoff_price / previous_regular_close - 1)",
        "previous_close": str(previous_close), "cutoff_price": str(close),
        "return": str(ratio), "direction": direction, "planned_quantity": quantity if ratio else 0,
        "bar_timestamp": start.isoformat(), "assumed_bar_end": end.isoformat(),
        "bar_time_assumption": "start; conservative, live timestamp semantics not verified",
        "cutoff": plan.cutoff.isoformat(), "age_at_cutoff_seconds": age,
        "eligible_unique_bars": len(seen), "frozen": True,
    }


class Recorder:
    def __init__(self, mode, plan, symbol, root=api.RESULT_DIR, *, prefix="schedule",
                 purpose="operational rehearsal, not strategy performance"):
        name = prefix + "_" + datetime.now(api.KST).strftime("%Y%m%d_%H%M%S_%f") + "_" + uuid4().hex[:8]
        self.directory = Path(root) / name
        self.directory.mkdir(parents=True)
        self.secrets = ()
        self.best_effort = False
        self.mode = mode
        self.events = self.directory / "events.jsonl"
        self.emit("start", mode=mode, symbol=symbol, schedule=plan.public(),
                  orders_sent=0, fills_verified=0, purpose=purpose)

    def emit(self, event, **values):
        record = {"recorded_at": datetime.now(api.KST).isoformat(timespec="milliseconds"),
                  "event": event, "mode": self.mode, **values}
        try:
            with self.events.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(api.redact(record, self.secrets), ensure_ascii=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        except OSError:
            if not self.best_effort:
                raise
            # 오류 정리 중에는 이벤트 파일 장애로 조회·청산까지 막지 않습니다.
            # 주문 전 진행 상태의 영구 저장은 여전히 필수입니다.
            print("이벤트 파일 기록 실패:", json.dumps(api.redact(record, self.secrets), ensure_ascii=False), flush=True)
        print(record["recorded_at"], event, flush=True)

    def save(self, name, value):
        with (self.directory / name).open("x", encoding="utf-8") as stream:
            json.dump(api.redact(value, self.secrets), stream, ensure_ascii=False, indent=2)
            stream.write("\n")


def wait_until(target, *, now=None, sleep=time.sleep):
    now = now or (lambda: datetime.now(api.KST))
    while True:
        remaining = (target - now()).total_seconds()
        if remaining <= 0:
            return now()
        sleep(min(0.2, remaining))


def event_at(log, label, target):
    actual = wait_until(target)
    late = (actual - target).total_seconds()
    log.emit(label, scheduled_at=target.isoformat(), triggered_at=actual.isoformat(timespec="microseconds"),
             delay_seconds=round(late, 6), timing_ok=late <= 2, order_sent=False)
    return late <= 2


def authenticate(log):
    settings = api.read_settings()
    problem = api.settings_problem(settings)
    if problem:
        raise RehearsalError(problem)
    log.secrets = tuple(dict.fromkeys((*log.secrets, settings["NH_APP_KEY"], settings["NH_APP_SECRET"])))
    status, body = api.post(api.TOKEN_PATH, {
        "grant_type": "client_credentials", "appkey": settings["NH_APP_KEY"],
        "appsecret": settings["NH_APP_SECRET"],
    })
    if api.response_state(status, body, token=True) != "응답 수신":
        raise RehearsalError("인증 실패")
    token = body.get("access_token")
    if not isinstance(token, str) or not token:
        raise RehearsalError("접근토큰 누락")
    log.secrets += (token,)
    log.emit("authentication_ok", http_status=status)
    return str(body.get("token_type") or "Bearer").strip() + " " + token


def prepare_signal(log, plan, symbol, refresh, *, quantity=1):
    if datetime.now(api.KST) >= plan.ready_by:
        raise RehearsalError("준비 마감 시각이 지났습니다. 이후 시각으로 새 시험을 설정하세요.")
    auth = refresh()
    report = {"requests_attempted": 0, "checks": []}
    try:
        api.history_check(report, symbol, plan.cutoff.strftime("%Y%m%d"), auth, log.secrets)
    finally:
        log.save("previous_close.json", report)
    check = next((item for item in report["checks"] if item["name"] == "previous-close-check"), {})
    log.emit("previous_close_check", result=check)
    if check.get("status") != "통과":
        raise RehearsalError("전 거래일 종가 대조가 통과되지 않았습니다.")
    wait_until(plan.cutoff)
    if datetime.now(api.KST) >= plan.ready_by:
        raise RehearsalError("분봉 조회 전 준비 마감 시각이 지났습니다.")
    # 오래 켜 두어도 관측 시점에 인증을 다시 확인. 실패하면 신호를 만들지 않음.
    auth = refresh()
    day = plan.cutoff.strftime("%Y%m%d")
    log.emit("cutoff_request_started", observation_cutoff=plan.cutoff.isoformat())
    query = api.query_check("chart-minute", {
        "sym": symbol, "nght_tp": "1", "dcnt": "1", "inq_strt_dt": day,
        "inq_ed_dt": day, "strt_tm": "084500", "ed_tm": plan.cutoff.strftime("%H%M%S"),
        "req_qty": "9999", "cidx_yn": "0", "fut_cidx_exp_mod": "0", "nxt_key": "99999999",
    }, auth, log.secrets)
    log.emit("cutoff_response_received", elapsed_ms=query.get("elapsed_ms"), status=query["status"])
    log.save("cutoff_data.json", query)
    if query["status"] != "응답 수신":
        raise RehearsalError("관측 분봉 조회 실패")
    signal = cutoff_signal(query.get("market_response", {}), symbol, plan, check["daily_close"], quantity=quantity)
    if datetime.now(api.KST) >= plan.ready_by:
        raise RehearsalError("계산·검증이 준비 마감 시각을 넘겼습니다.")
    log.emit("signal_frozen", **signal)
    return signal


def online_rehearsal(log, plan, symbol):
    signal = prepare_signal(log, plan, symbol, lambda: authenticate(log))
    ready = event_at(log, "entry_timer", plan.entry)
    active = ready and signal["direction"] != "NO_TRADE"
    log.emit("entry_intent" if active else "entry_skipped", direction=signal["direction"],
             quantity=1 if active else 0, order_sent=False,
             reason="read-only rehearsal" if active else "zero signal or timer late")
    exit_ready = event_at(log, "exit_timer", plan.exit)
    log.emit("exit_intent" if active else "exit_skipped",
             direction=("SELL" if signal["direction"] == "BUY" else "BUY") if active else None,
             quantity=1 if active else 0, order_sent=False, position_verified=False,
             reason="planned reverse direction only; no order or fill")
    return ready and exit_ready


RUNTIME_DIR = api.TEST_DIR.parent / "runtime" / "scheduled_demo"
TERMINAL = {"completed", "no_trade", "entry_unfilled", "not_entered"}


class RuntimeGuard:
    """동시 실행 잠금과 재시작용 상태. 미완료 실행은 --resume으로만 이어갑니다."""
    def __init__(self, directory=RUNTIME_DIR):
        self.directory = Path(directory)
        self.path = self.directory / "active.json"
        self.state = None

    def __enter__(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = (self.directory / "process.lock").open("a+b")
        self.lock.seek(0, 2)
        if self.lock.tell() == 0:
            self.lock.write(b"0")
            self.lock.flush()
        self.lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock.close()
            raise RehearsalError("다른 모의 거래 시험이 실행 중입니다.") from None
        try:
            if self.path.exists():
                self.state = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(self.state, dict) or self.state.get("version") != 1:
                    raise RehearsalError("저장 상태 형식 확인 필요. 새 주문을 차단합니다.")
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def save(self, state):
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(state, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.path)
        self.state = state

    def __exit__(self, *args):
        if not self.lock.closed:
            self.lock.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock.fileno(), fcntl.LOCK_UN)
            self.lock.close()


class DemoSession:
    """모의 실행 엔진. 미확정 주문은 재전송하지 않고 실제 체결 수량을 대조합니다."""
    def __init__(self, broker, log, guard, plan, symbol, *, now=None, sleep=time.sleep,
                 wait=None, monotonic=time.monotonic, resume=False, quantity=1,
                 allowed_prefixes=("A65",), capture_quotes=False, day_record=None):
        self.broker, self.log, self.guard = broker, log, guard
        self.plan, self.symbol = plan, symbol
        self.allowed_prefixes = allowed_prefixes
        self.capture_quotes = capture_quotes
        self.day_record = Path(day_record) if day_record is not None else None
        if type(quantity) is not int or not 1 <= quantity <= 20:
            raise RehearsalError("계약 수량은 1~20의 정수여야 합니다.")
        self.quantity = quantity
        self.now = now or (lambda: datetime.now(api.KST))
        self.sleep, self.wait, self.monotonic = sleep, wait or wait_until, monotonic
        if resume:
            self.state = guard.state
            if self.state:
                self.quantity = self.state.get("quantity", 1)
                if type(self.quantity) is not int or not 1 <= self.quantity <= 20:
                    raise RehearsalError("복구할 계약 수량을 확인해야 합니다.")
                if self.state.get("symbol") != symbol or self.state.get("schedule") != plan.public():
                    raise RehearsalError("복구 설정이 저장된 종목·일정과 다릅니다.")
            if not self.state or self.state.get("phase") in TERMINAL:
                raise RehearsalError("이어갈 미완료 시험이 없습니다.")
            if self.state["day"] != self.now().strftime("%Y%m%d"):
                raise RehearsalError("지난 거래일의 미완료 시험입니다. HTS에서 주문·잔고를 확인하세요.")
        else:
            if guard.state and guard.state.get("phase") not in TERMINAL:
                raise RehearsalError("미완료 시험이 있습니다. --demo-orders --resume으로 대조하세요.")
            if self.day_record is not None and self.day_record.exists():
                raise RehearsalError("이 계좌의 오늘 10년물 전략은 이미 실행됐습니다. 중복 진입을 차단합니다.")
            self.state = {"version": 1, "phase": "preparing", "mode": "DEMO", "symbol": symbol,
                "quantity": quantity, "purpose": "strategy" if day_record is not None else "rehearsal",
                "day": plan.entry.strftime("%Y%m%d"), "schedule": plan.public(),
                "result_directory": str(log.directory), "legs": [], "entry": None,
                "exit": None, "baseline_ids": [], "signal": None, "flat_verified": False}
            self.store()

    def store(self, **updates):
        self.state.update(updates)
        self.state["updated_at"] = self.now().isoformat()
        self.guard.save(self.state)

    def snapshot(self):
        orders, positions = self.broker.orders(), self.broker.positions()
        if len({o["id"] for o in orders}) != len(orders):
            raise SchemaError("중복 주문번호가 있어 대조할 수 없습니다.")
        self.log.emit("reconciliation", total_orders=len(orders), total_positions=len(positions),
                      orders=[o for o in orders if o["symbol"] == self.symbol],
                      positions=[p for p in positions if p["symbol"] == self.symbol])
        return orders, positions

    def position(self, positions):
        own = [p for p in positions if p["symbol"] == self.symbol and p["quantity"]]
        if len(own) > 1 or any(p["quantity"] > self.quantity for p in own):
            raise RehearsalError("시험 종목에 예상하지 못한 복수 포지션이 있습니다.")
        return own[0] if own else None

    def resolve(self, leg, orders):
        if not leg.get("id"):
            fresh = [o for o in orders if o["id"] not in leg["baseline_ids"] and o["kind"] == "1"]
            def within_request_window(order):
                stamp = order.get("exchange_received_time")
                if order.get("source") != "R" or not stamp:
                    return False
                try:
                    server_time = datetime.fromisoformat(self.now().strftime("%Y-%m-%d")+"T"+stamp).replace(tzinfo=api.KST)
                    requested = datetime.fromisoformat(leg.get("sent_at") or leg["intent_at"])
                except (TypeError, ValueError):
                    return False
                return requested-timedelta(seconds=2) <= server_time <= self.now()+timedelta(seconds=2)
            matches = [o for o in fresh if o["symbol"] == self.symbol and o["side"] == leg["side"]
                       and o["quantity"] == leg["quantity"] and o["date"] == self.state["day"] and within_request_window(o)]
            if len(fresh) == len(matches) == 1:
                leg["id"] = matches[0]["id"]
                self.store()
                self.log.emit("order_identified_after_uncertain_response", stage=leg["stage"], order_id=leg["id"])
            elif fresh:
                raise RehearsalError("응답 미확정 주문과 새 주문내역을 유일하게 연결할 수 없습니다.")
        matches = [o for o in orders if o["id"] == leg.get("id")]
        if not matches:
            return None
        order = matches[0]
        if (order["symbol"], order["side"], order["quantity"], order["kind"], order["date"]) != (self.symbol, leg["side"], leg["quantity"], "1", self.state["day"]):
            raise RehearsalError("주문내역이 요청한 종목·방향·수량·날짜와 다릅니다.")
        previous_filled = leg.get("observation", {}).get("filled", 0)
        if order["filled"] < previous_filled:
            raise SchemaError("누적 체결 수량이 이전 조회보다 줄었습니다.")
        if order["filled"] > previous_filled:
            leg.setdefault("first_fill_observed_at", self.now().isoformat())
            self.log.emit("fill_progress", stage=leg["stage"], order_id=leg["id"],
                          filled=order["filled"], remaining=order["remaining"], avg_price=order.get("avg_price"),
                          execution_price=order.get("execution_price"), fill_price=order.get("fill_price"),
                          price_source=order.get("price_source"))
        leg["observation"] = order
        leg["observed_at"] = self.now().isoformat()
        self.store()
        return order

    def expected_position(self):
        total = 0
        for leg in self.state["legs"]:
            filled = leg.get("observation", {}).get("filled", 0)
            total += filled * (1 if leg["side"] == "BUY" else -1)
        return total

    def consistent(self, positions):
        pos = self.position(positions)
        actual = 0 if not pos else pos["quantity"] * (1 if pos["side"] == "BUY" else -1)
        return actual == self.expected_position()

    def settled(self, order):
        if order is None or order["remaining"] != 0:
            return False
        quantity = order.get("quantity", self.quantity)
        return (order["filled"] + order["cancelled"] == quantity or
                order["filled"] == 0 and order["status"] in {"8", "9"})

    def reserve_day(self):
        """공유 잠금 안에서 일일 실행 의도를 저장해 중복 진입을 막습니다."""
        if self.day_record is None:
            return
        self.day_record.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self.day_record.open("x", encoding="utf-8") as stream:
                json.dump({"date": self.state["day"], "symbol": self.symbol,
                           "result_directory": self.state["result_directory"],
                           "reserved_at": self.now().isoformat()}, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            raise RehearsalError("같은 거래일의 중복 진입을 차단합니다.") from None

    def poll(self, leg, seconds=20):
        deadline = self.monotonic() + seconds
        while self.monotonic() < deadline:
            try:
                orders, positions = self.snapshot()
                order = self.resolve(leg, orders)
                if order is None and leg.get("response_error") == "OrderRejected" and not leg.get("id") and self.consistent(positions):
                    return {"filled": 0, "remaining": 0, "cancelled": 0, "status": "9", "source": "rejected_response_and_reconciliation"}
                if self.settled(order) and self.consistent(positions):
                    leg.setdefault("settled_observed_at", self.now().isoformat())
                    self.store()
                    return order
            except BrokerError as exc:
                self.log.emit("reconciliation_retry", stage=leg["stage"], reason=str(exc))
            self.sleep(1)
        return None

    def send(self, stage, side, orders, quantity=None):
        quantity = quantity if quantity is not None else (self.quantity if stage == "entry" else abs(self.expected_position()))
        if type(quantity) is not int or not 1 <= quantity <= self.quantity:
            raise RehearsalError("확인된 주문 수량 범위를 벗어났습니다.")
        if stage == "entry":
            self.reserve_day()
        leg = {"stage": stage, "side": side, "quantity": quantity, "baseline_ids": [o["id"] for o in orders],
               "intent_at": self.now().isoformat(), "id": None, "cancel_sent": False}
        self.state["legs"].append(leg)
        self.state[stage] = len(self.state["legs"]) - 1
        self.store(phase=stage + "_pending", flat_verified=False)
        # 저장 자체가 지연된 경우에도 늦은 신규 진입을 하지 않습니다.
        if stage == "entry" and (self.now() - self.plan.entry).total_seconds() > 2:
            leg["not_sent"] = True
            self.store()
            self.log.emit("entry_not_sent", reason="주문 의도 저장 후 진입 허용 시각 초과")
            return leg
        # 상태를 먼저 저장한 뒤 한 번만 전송. 응답 미확정 시 내역부터 대조합니다.
        try:
            ack = self.broker.send_order(self.symbol, side, quantity)
            leg.update(id=ack["id"], sent_at=ack["sent_at"], received_at=ack["received_at"])
            self.log.emit("order_acknowledged", stage=stage, **ack)
        except (UnknownOrderOutcome, OrderRejected) as exc:
            leg["response_error"] = type(exc).__name__
            leg["sent_at"] = getattr(exc, "sent_at", None) or self.broker.last_request.get("sent_at")
            self.log.emit("order_response_needs_reconciliation", stage=stage, reason=str(exc))
        self.store()
        return leg

    def cancel_pending(self, leg):
        for _ in range(3):
            orders, positions = self.snapshot()
            order = self.resolve(leg, orders)
            if self.settled(order) and self.consistent(positions):
                return order
            if not order or not order["remaining"] or leg["cancel_sent"]:
                break
            if leg.get("cancel_attempts", 0) >= 3:
                break
            leg["cancel_sent"] = True
            leg["cancel_attempts"] = leg.get("cancel_attempts", 0) + 1
            self.store()
            try:
                ack = self.broker.cancel_order(order)
                leg["cancel_ack"] = ack
                self.log.emit("cancel_acknowledged", stage=leg["stage"], **ack)
            except OrderRejected as exc:
                # 명시적 거절은 새 잔량을 조회한 뒤 제한적으로 다시 취소합니다.
                leg["cancel_sent"] = False
                leg["cancel_rejected"] = True
                self.store()
                self.log.emit("cancel_rejected", stage=leg["stage"], reason=str(exc))
                self.sleep(1)
                continue
            except UnknownOrderOutcome as exc:
                # 취소 응답 유실은 이미 접수됐을 수 있으므로 다시 보내지 않습니다.
                self.log.emit("cancel_needs_reconciliation", reason=str(exc))
            self.store()
            break
        return self.poll(leg)

    def finish(self, phase):
        orders, positions = self.snapshot()
        active = [o for o in orders if o["symbol"] == self.symbol and o["remaining"] > 0]
        if self.position(positions) or active:
            raise RehearsalError("청산 완료 조건인 잔고 0·관련 미체결 없음이 확인되지 않았습니다.")
        self.store(phase=phase, flat_verified=True, finished_at=self.now().isoformat())
        self.log.emit("flat_verified", phase=phase, checked_at=self.state["finished_at"])

    def preflight(self, signal):
        if not self.symbol.startswith(self.allowed_prefixes):
            raise RehearsalError("이 실행에서 허용된 국채선물 종목이 아닙니다.")
        orders, positions = self.snapshot()
        if any(p["quantity"] for p in positions) or any(o["remaining"] for o in orders):
            raise RehearsalError("기존 보유 또는 미체결 주문이 있어 신규 시험을 중단합니다.")
        price = self.broker.request("price", {"sym": self.symbol})
        expiry = str(price.get("lst_trd_dt", ""))
        if price.get("sym_exch") != self.symbol or not re.fullmatch(r"[0-9]{8}", expiry):
            raise RehearsalError("종목 또는 최종거래일 응답 확인 필요")
        if expiry <= self.state["day"]:
            raise RehearsalError("최종거래일이거나 만기가 지난 월물은 시험하지 않습니다.")
        multiplier = Decimal(str(price.get("mltplr", "")))
        if not multiplier.is_finite() or multiplier != Decimal("1000000"):
            raise RehearsalError("손익 계산용 거래승수 확인 필요")
        if signal["direction"] != "NO_TRADE" and self.broker.orderable(self.symbol, signal["direction"], price.get("last_pric")) < self.quantity:
            raise RehearsalError(f"신규 주문가능수량이 목표 {self.quantity}계약보다 적습니다.")
        self.broker.ensure_token(max(30, (self.plan.exit - self.now()).total_seconds() + 180))
        signal = {**signal, "planned_quantity": self.quantity if signal["direction"] != "NO_TRADE" else 0}
        self.store(signal=signal, baseline_ids=[o["id"] for o in orders], multiplier=str(multiplier),
                   tick_size="0.01", phase="ready")
        if self.now() >= self.plan.ready_by:
            raise RehearsalError("주문 전 준비가 진입 30초 전까지 끝나지 않았습니다.")
        return orders

    def check_holding(self, snapshot):
        orders, positions = snapshot
        entry = self.state["legs"][self.state["entry"]]
        position = self.position(positions)
        known = {leg.get("id") for leg in self.state["legs"]}
        unknown = [o for o in orders if o["symbol"] == self.symbol and o["kind"] == "1"
                   and o["id"] not in known and o["id"] not in self.state["baseline_ids"]]
        if unknown or any(o["symbol"] == self.symbol and o["remaining"] for o in orders):
            raise RehearsalError("시험 외 새 주문 또는 미체결이 있어 자동 반대 주문을 차단합니다.")
        if not self.consistent(positions) or not position or position["side"] != entry["side"] or position["closable"] != position["quantity"]:
            raise RehearsalError("확인된 체결 수량과 청산 가능한 잔고가 일치하지 않습니다.")
        return position["quantity"]

    def close(self, snapshot=None):
        entry = self.state["legs"][self.state["entry"]]
        opposite = "SELL" if entry["side"] == "BUY" else "BUY"
        deadline = self.monotonic() + 180
        while self.monotonic() < deadline:
            if self.state["exit"] is not None:
                leg = self.state["legs"][self.state["exit"]]
                order = self.poll(leg)
                if order is None:
                    order = self.cancel_pending(leg)
                if order is None:
                    raise RehearsalError("청산 주문 결과 미확정. 재주문하지 않습니다.")
                snapshot = None
            if self.expected_position() == 0:
                self.finish("completed")
                return
            if not "090000" <= self.now().strftime("%H%M%S") < "153500":
                raise RehearsalError("자동 주문 시간 밖입니다. HTS에서 미완료 상태를 확인하세요.")
            snapshot = snapshot or self.snapshot()
            remaining = self.check_holding(snapshot)
            if sum(leg["stage"] == "exit" for leg in self.state["legs"]) >= 3:
                break
            self.send("exit", opposite, snapshot[0], quantity=remaining)
            snapshot = None
        raise RehearsalError("청산 재시도 범위에서 잔고 0을 확인하지 못했습니다.")

    def record_quotes(self, stage):
        """주문 준비 단계의 호가를 기록. 실패해도 필요한 청산을 막지 않습니다."""
        if not self.capture_quotes:
            return
        requested_at = self.now().isoformat()
        try:
            body = self.broker.request("price-bid", {"sym": self.symbol, "exch_cd": "KSP"})
            if body.get("sym") != self.symbol or not isinstance(body.get("Occurs1"), list):
                raise SchemaError("호가 종목·응답 구조 확인 필요")
            observed_at = self.now().isoformat()
            levels = []
            for row in body["Occurs1"]:
                if not isinstance(row, dict):
                    raise SchemaError("호가 행 형식 확인 필요")
                bid = Decimal(str(row.get("occurs1_bid_best_pric", "0")))
                ask = Decimal(str(row.get("occurs1_ask_best_pric", "0")))
                if bid.is_finite() and ask.is_finite() and 0 < bid < ask:
                    levels.append({"bid": str(bid), "ask": str(ask),
                                   "bid_quantity": str(row.get("occurs1_bid_qty", "")),
                                   "ask_quantity": str(row.get("occurs1_ask_qty", ""))})
            best = levels[0] if levels else None
            spread = str((Decimal(best["ask"]) - Decimal(best["bid"])) / Decimal("0.01")) if best else None
            self.log.save(f"{stage}_quotes_{uuid4().hex[:8]}.json", {
                "requested_at": requested_at, "observed_at": observed_at,
                "exchange_quote_time": body.get("qt_tm"), "symbol": self.symbol,
                "spread_ticks": spread, "levels": levels, "market_response": body,
                "note": "주문 준비 단계 호가이며 실제 주문 시점의 체결 가격·잔량을 보장하지 않음"})
            self.log.emit("quotes_recorded", stage=stage, observed_at=observed_at,
                          exchange_quote_time=body.get("qt_tm"), best=best, spread_ticks=spread)
        except (BrokerError, ValueError, TypeError, InvalidOperation, OSError) as exc:
            self.log.emit("quotes_unavailable", stage=stage, error_type=type(exc).__name__)

    def run(self, signal=None, *, resume=False):
        if not resume:
            orders = self.preflight(signal)
            if signal["direction"] == "NO_TRADE":
                self.reserve_day()
                self.log.emit("entry_skipped", reason="관측수익률 0: 미거래 규칙")
                self.finish("no_trade")
                return
            self.wait(self.plan.ready_by-timedelta(seconds=15))
            self.record_quotes("entry")
            orders, positions = self.snapshot()
            if any(p["quantity"] for p in positions) or any(o["remaining"] for o in orders):
                raise RehearsalError("진입 직전 재확인에서 보유·미체결이 발견됐습니다.")
            self.store(baseline_ids=[o["id"] for o in orders])
            if self.now() >= self.plan.ready_by:
                raise RehearsalError("진입 직전 재확인이 준비 마감 시각을 넘겼습니다.")
            trigger = self.wait(self.plan.entry)
            late = (trigger - self.plan.entry).total_seconds()
            self.log.emit("entry_trigger", scheduled_at=self.plan.entry.isoformat(), triggered_at=trigger.isoformat(), delay_seconds=late)
            if late > 2:
                self.finish("not_entered")
                return
            leg = self.send("entry", signal["direction"], orders)
        else:
            if self.state["entry"] is None:
                self.store(phase="not_entered")
                self.log.emit("resume_no_entry", reason="전송 전 중단. 늦은 신규 주문은 하지 않습니다.")
                return
            leg = self.state["legs"][self.state["entry"]]
            # 이미 청산 요청까지 했다면 과거 진입 잔고와 비교하지 않고 청산 내역부터 복구.
            if self.state["exit"] is not None:
                self.close()
                return
        if leg.get("not_sent"):
            self.finish("not_entered")
            return
        order = self.poll(leg)
        if order is None:
            order = self.cancel_pending(leg)
        if order is None:
            raise RehearsalError("진입 주문 결과 미확정. 자동 중복 주문을 차단합니다.")
        if order["filled"] == 0:
            self.finish("entry_unfilled")
            return
        self.store(phase="holding")
        self.log.emit("entry_fill_verified", order=order, verified_at=self.now().isoformat())
        # 청산 직전까지 보유·주문내역을 대조하고 마지막 30초는 시간 대기에 사용.
        prepare_exit = self.plan.exit - timedelta(seconds=30)
        while self.now() < prepare_exit:
            self.sleep(min(30, (prepare_exit - self.now()).total_seconds()))
            if self.now() < prepare_exit:
                self.check_holding(self.snapshot())
        self.broker.ensure_token(max(30, (self.plan.exit - self.now()).total_seconds() + 180))
        self.record_quotes("exit")
        snapshot = self.snapshot()
        self.check_holding(snapshot)
        checked = self.now()
        trigger = self.wait(self.plan.exit)
        self.log.emit("exit_trigger", scheduled_at=self.plan.exit.isoformat(), triggered_at=trigger.isoformat(),
                      delay_seconds=(trigger-self.plan.exit).total_seconds())
        if (self.now()-checked).total_seconds() > 45:
            snapshot = None
        self.close(snapshot)

    def abort(self):
        """오류·중단 시 확인 가능한 본 시험 포지션만 정리. 불명확하면 보류."""
        if self.state["phase"] in TERMINAL:
            return
        if not self.state["legs"]:
            self.store(phase="not_entered")
            return
        try:
            if self.state["exit"] is not None:
                self.close()
                return
            entry = self.state["legs"][self.state["entry"]]
            if entry.get("not_sent"):
                self.finish("not_entered")
                return
            order = self.poll(entry) or self.cancel_pending(entry)
            if order is None:
                raise RehearsalError("진입 결과가 불명확해 반대 주문 수량을 확정할 수 없습니다.")
            if order["filled"] > 0:
                self.log.emit("early_exit", reason="실행 오류 또는 사용자 중단에 따른 조기 청산")
                self.close()
            else:
                self.finish("entry_unfilled")
        except (Exception, KeyboardInterrupt) as exc:
            reason = str(exc) if isinstance(exc, (RehearsalError, BrokerError)) else type(exc).__name__
            try:
                self.store(phase="attention", last_error=reason)
                self.log.emit("attention_required", reason=reason, flat_verified=False)
            finally:
                print("청산 완료를 확인하지 못했습니다. HTS에서 잔고·미체결을 확인하거나 --demo-orders --resume으로 대조하세요.", flush=True)

    def report(self, *, suffix=""):
        if suffix not in {"", "_corrected"}:
            raise RehearsalError("지원하지 않는 보고서 접미사")
        state = self.state
        entry = state["legs"][state["entry"]] if state["entry"] is not None else {}
        exits = [leg for leg in state["legs"] if leg["stage"] == "exit"]
        first_exit = exits[0] if exits else {}
        last_exit = exits[-1] if exits else {}
        opened = entry.get("observation", {})
        closed = [leg.get("observation", {}) for leg in exits]
        entry_qty = opened.get("filled", 0)
        exit_qty = sum(order.get("filled", 0) for order in closed)
        def displayed_price(order):
            if not order.get("filled", 0):
                return None
            return order.get("avg_price") or order.get("fill_price") or order.get("execution_price")

        def weighted_exit(price_of):
            if not exit_qty or not all(price_of(order) for order in closed if order.get("filled", 0)):
                return None
            return sum(Decimal(price_of(order)) * order["filled"]
                       for order in closed if order.get("filled", 0))

        entry_price = displayed_price(opened)
        exit_amount = weighted_exit(displayed_price)
        exit_average_amount = weighted_exit(lambda order: order.get("avg_price"))
        exit_price = exit_amount / exit_qty if exit_amount is not None else None
        exit_vwap = exit_average_amount / exit_qty if exit_average_amount is not None else None
        price_basis = "unavailable"
        if entry_price is not None and exit_price is not None:
            price_basis = "average" if opened.get("avg_price") and exit_vwap is not None else "reported_execution"
        can_calculate = (state["phase"] == "completed" and state["flat_verified"]
                         and entry_qty == exit_qty and entry_qty > 0)

        def calculate(open_price, close_amount):
            if not can_calculate or open_price is None or close_amount is None:
                return None, None, None
            difference = (close_amount - Decimal(open_price) * entry_qty) * (1 if entry["side"] == "BUY" else -1)
            contract_ticks = difference / Decimal(state["tick_size"])
            return (str(difference * Decimal(state["multiplier"])),
                    str(contract_ticks / entry_qty), str(contract_ticks))

        gross, ticks, contract_ticks = calculate(opened.get("avg_price"), exit_average_amount)
        reference, reference_ticks, reference_contract_ticks = (None, None, None)
        if price_basis == "reported_execution":
            reference, reference_ticks, reference_contract_ticks = calculate(entry_price, exit_amount)
        pnl_status = ("평균 체결가 기준, 비용 차감 전" if gross is not None else
                      "일반 체결가 기준 참고손익: 다계약 가중평균 체결가 미확인" if reference is not None else
                      "미확인: 체결 수량·가격 또는 청산 완료 조건 부족")

        def delay(leg, target, field="sent_at"):
            value = leg.get(field)
            return round((datetime.fromisoformat(value) - target).total_seconds(), 6) if value else None

        entry_delay, exit_delay = delay(entry, self.plan.entry), delay(first_exit, self.plan.exit)
        public_legs = []
        for leg in state["legs"]:
            public = {k: v for k, v in leg.items() if k != "baseline_ids"}
            if leg.get("sent_at"):
                sent = datetime.fromisoformat(leg["sent_at"])
                public["first_fill_observed_delay_seconds"] = delay(leg, sent, "first_fill_observed_at")
                public["settled_observed_delay_seconds"] = delay(leg, sent, "settled_observed_at")
            public_legs.append(public)
        result = {"mode": "DEMO", "symbol": self.symbol, "date": state["day"], "status": state["phase"],
            "purpose": state.get("purpose", "rehearsal"), "planned_quantity": self.quantity,
            "schedule": state["schedule"], "signal": state.get("signal"),
            "entry": public_legs[state["entry"]] if state["entry"] is not None else {},
            "exit": public_legs[state["exit"]] if state["exit"] is not None else {},
            "legs": public_legs, "flat_verified": state["flat_verified"],
            "entry_quantity": entry_qty, "exit_quantity": exit_qty,
            "entry_price": entry_price, "exit_price": str(exit_price) if exit_price is not None else None,
            "entry_vwap": opened.get("avg_price"), "exit_vwap": str(exit_vwap) if exit_vwap is not None else None,
            "price_basis": price_basis,
            "price_note": "표시가격은 평균체결가 우선, 없으면 일반 체결가. 여러 청산 주문은 각 체결수량으로 가중합산.",
            "entry_send_delay_seconds": entry_delay, "exit_send_delay_seconds": exit_delay,
            "send_timing_ok": all(v is not None and 0 <= v <= 2 for v in (entry_delay, exit_delay)),
            "gross_pnl_krw": gross, "gross_pnl_ticks": ticks, "gross_pnl_contract_ticks": contract_ticks,
            "reference_pnl_krw": reference, "reference_pnl_ticks": reference_ticks,
            "reference_pnl_contract_ticks": reference_contract_ticks,
            "pnl_status": pnl_status,
            "tick_metric": "gross_pnl_ticks는 계약당 평균 손익 틱, gross_pnl_contract_ticks는 수량을 반영한 합계",
            "fees_krw": None, "net_pnl_krw": None,
            "fee_status": "확인 불가: 비용 차감 후 손익은 계산하지 않음", "error": state.get("last_error")}
        if state.get("price_recovery"):
            result["price_recovery"] = state["price_recovery"]
        self.log.save(f"summary{suffix}.json", result)
        fields = {"date": state["day"], "symbol": self.symbol, "status": state["phase"],
            "planned_quantity": self.quantity, "side": entry.get("side"), "entry_sent_at": entry.get("sent_at"),
            "entry_filled_time": opened.get("exchange_filled_time"), "entry_price": entry_price,
            "entry_quantity": entry_qty, "exit_sent_at": first_exit.get("sent_at"),
            "exit_filled_time": last_exit.get("observation", {}).get("exchange_filled_time"),
            "exit_price": result["exit_price"], "exit_quantity": exit_qty,
            "entry_vwap": result["entry_vwap"], "exit_vwap": result["exit_vwap"], "price_basis": price_basis,
            "gross_pnl_krw": gross, "reference_pnl_krw": reference,
            "reference_pnl_ticks": reference_ticks, "reference_pnl_contract_ticks": reference_contract_ticks,
            "pnl_status": pnl_status,
            "gross_pnl_ticks": ticks, "gross_pnl_contract_ticks": contract_ticks,
            "fees_krw": None, "net_pnl_krw": None, "flat_verified": state["flat_verified"],
            "entry_send_delay_seconds": entry_delay, "exit_send_delay_seconds": exit_delay}
        with (self.log.directory / f"trades{suffix}.csv").open("x", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(fields))
            writer.writeheader()
            writer.writerow(fields)
        def show(value):
            return "미확인" if value is None else format(Decimal(str(value)).normalize(), "f")

        lines = ["# 국내 국채선물 모의 실행 결과", "", f"- 종목: {self.symbol}", f"- 목표 수량: {self.quantity}계약",
                 f"- 결과: {state['phase']}", f"- 잔고 0·관련 미체결 없음 확인: {state['flat_verified']}",
                 f"- 진입 체결 수량 / 표시 체결가: {entry_qty} / {show(entry_price)}",
                 f"- 청산 체결 합계 / 표시 체결가: {exit_qty} / {show(result['exit_price'])}",
                 f"- 진입 / 청산 가중평균 체결가: {show(result['entry_vwap'])} / {show(result['exit_vwap'])}",
                 f"- 목표 대비 진입 전송 지연: {entry_delay}초", f"- 최초 청산 전송 지연: {exit_delay}초"]
        if gross is not None:
            lines.append(f"- 비용 차감 전 손익: {show(gross)}원 / 계약당 평균 {show(ticks)}틱")
        elif reference is not None:
            lines.append(f"- 일반 체결가 기준 참고손익: {show(reference)}원 / 계약당 {show(reference_ticks)}틱 (비용 차감 전)")
            lines.append("- 다계약 가중평균 체결가가 없어 실제 평균 체결가 기준 손익은 미확인")
        else:
            lines.append("- 손익: 미확인 (체결 수량·가격 또는 청산 완료 조건 부족)")
        lines += ["- 수수료·순손익: 확인 불가", "",
                  "일반 체결가와 평균체결가 원본은 summary 파일의 legs에서 확인합니다.",
                  "일반 체결가가 여러 체결 중 마지막 가격일 수 있어, 평균 미확인 시 참고손익과 평균 기준 손익을 구분합니다.",
                  "주문 전송·체결 확인 시각은 PC, 거래소 체결 시각은 서버 기준입니다. 두 시각의 차이를 체결 지연으로 해석하지 않습니다."]
        if state.get("price_recovery"):
            lines += ["", "기존 실행 기록과 저장된 재조회 응답으로 가격만 보완한 보고서입니다. 신규 주문·조회는 하지 않았습니다.",
                      "원래 신호 시각과 체결 시각·수량은 변경하지 않았습니다."]
        (self.log.directory / f"summary{suffix}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")




def save_market_history(log, plan, symbol, authorization):
    """포지션 정리 뒤 분석용 분봉 저장. 실패해도 거래 종료 사실을 바꾸지 않습니다."""
    day = plan.entry.strftime("%Y%m%d")
    query = api.query_check("chart-minute", {"sym": symbol, "nght_tp": "1", "dcnt": "1",
        "inq_strt_dt": day, "inq_ed_dt": day, "strt_tm": "084500", "ed_tm": "235959",
        "req_qty": "9999", "cidx_yn": "0", "fut_cidx_exp_mod": "0", "nxt_key": "99999999"},
        authorization, log.secrets)
    log.save("post_trade_data.json", query)
    body = query.get("market_response", {})
    if query["status"] != "응답 수신" or body.get("sym") != symbol or not isinstance(body.get("Occurs1"), list):
        raise RehearsalError("거래 종료 후 분봉 조회 응답 확인 필요")
    columns = {"date": "occurs1_ref_dt", "time": "occurs1_exch_tm", "open": "occurs1_open_pric",
        "high": "occurs1_high_pric", "low": "occurs1_low_pric", "close": "occurs1_close_pric", "volume": "occurs1_cum_trd_qty"}
    rows = [{name: row.get(field) for name, field in columns.items()} for row in body["Occurs1"]
            if isinstance(row, dict) and str(row.get("occurs1_ref_dt")) == day]
    rows.sort(key=lambda row: str(row["time"]))
    with (log.directory / "prices.csv").open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(columns))
        writer.writeheader(); writer.writerows(rows)
    log.emit("post_trade_prices_saved", rows=len(rows), used_to_change_signal=False)


def execute_demo(args, log, plan):
    session = None
    ok = False
    with RuntimeGuard() as guard:
        quantity = getattr(args, "quantity", 1)
        strategy_run = getattr(args, "strategy_run", False)
        broker = DemoBroker(log, max_order_quantity=quantity)
        try:
            if args.resume and (not guard.state or guard.state.get("schedule") != plan.public()
                                or guard.state.get("symbol") != args.symbol
                                or guard.state.get("quantity", 1) != quantity):
                raise RehearsalError("복구할 상태가 변경됐습니다. 다시 실행하세요.")
            if not args.resume and guard.state and guard.state.get("phase") not in TERMINAL:
                raise RehearsalError("미완료 실행이 있습니다. 원래 실행 파일의 --demo-orders --resume으로 대조하세요.")
            if args.resume and (guard.state.get("purpose") == "strategy") != strategy_run:
                raise RehearsalError("저장된 실행을 시작한 파일의 --demo-orders --resume을 사용하세요.")
            broker.connect()
            owner = hashlib.sha256(broker.settings["NH_APP_KEY"].encode("utf-8")).hexdigest()
            if args.resume and guard.state.get("owner_fingerprint") != owner:
                raise RehearsalError("저장된 실행과 현재 모의 키가 다릅니다. 다른 계좌에는 주문하지 않습니다.")
            day_record = guard.directory / "strategy_days" / owner / (args.date + "_A67.json") if strategy_run else None
            session = DemoSession(broker, log, guard, plan, args.symbol, resume=args.resume,
                                  quantity=quantity, allowed_prefixes=("A67",) if strategy_run else ("A65",),
                                  capture_quotes=strategy_run, day_record=day_record)
            if not args.resume:
                session.store(owner_fingerprint=owner)
            if args.resume:
                log.emit("resume_started", previous_results=session.state.get("result_directory"))
                session.run(resume=True)
            else:
                def refresh():
                    broker.ensure_token(max(30, (plan.exit-datetime.now(api.KST)).total_seconds()+180))
                    return broker.authorization
                signal = prepare_signal(log, plan, args.symbol, refresh, quantity=quantity)
                session.run(signal)
            ok = session.state["phase"] in {"completed", "no_trade"}
        except (Exception, KeyboardInterrupt) as exc:
            reason = str(exc) if isinstance(exc, (RehearsalError, BrokerError)) else type(exc).__name__
            log.best_effort = True
            try:
                log.emit("demo_error", reason=reason)
                print("실행 오류:", reason, flush=True)
            except Exception:
                print("오류 기록 저장 실패:", type(exc).__name__, flush=True)
            if session:
                try:
                    session.store(last_error=reason)
                except Exception:
                    print("상태 저장 실패. 기존 주문의 정리 가능 여부를 확인합니다.", flush=True)
                finally:
                    try:
                        session.abort()
                    except (Exception, KeyboardInterrupt):
                        print("자동 정리 완료를 확인하지 못했습니다. HTS에서 잔고·미체결을 즉시 확인하세요.", flush=True)
        finally:
            if session:
                try:
                    session.report()
                    if session.state["phase"] == "completed":
                        try:
                            save_market_history(log, plan, args.symbol, broker.authorization)
                        except Exception as price_error:
                            log.emit("post_trade_prices_unavailable", error_type=type(price_error).__name__)
                    log.emit("demo_finished", success=ok, phase=session.state["phase"],
                             orders_attempted_this_process=broker.orders_sent,
                             flat_verified=session.state["flat_verified"])
                except Exception:
                    ok = False
                    print("최종 보고서 저장 실패. 거래 상태:", session.state["phase"], flush=True)
    return ok


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cutoff", default="14:55", help="관측 마감, 한국시간 HH:MM")
    parser.add_argument("--entry", default="15:00", help="진입 주문 전송 목표 시각")
    parser.add_argument("--exit", default="15:30", help="청산 주문 전송 목표 시각")
    parser.add_argument("--date", default=datetime.now(api.KST).strftime("%Y%m%d"))
    parser.add_argument("--symbol", default="A656C000")
    parser.add_argument("--resume", action="store_true", help="미완료 모의 시험의 저장 상태·주문내역을 대조하여 정리")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--demo-orders", action="store_true", help="국내 모의계좌에 실제 1계약 시장가 진입·청산 주문")
    group.add_argument("--online", action="store_true", help="모의 시세 조회·신호·시간 리허설. 주문 없음")
    group.add_argument("--timer-only", action="store_true", help="인증·시세 없이 PC 시계 동작만 확인")
    args = parser.parse_args(argv)
    try:
        if args.resume:
            if not args.demo_orders:
                raise RehearsalError("--resume은 --demo-orders와 함께 사용합니다.")
            state = json.loads((RUNTIME_DIR / "active.json").read_text(encoding="utf-8"))
            if state.get("phase") in TERMINAL:
                raise RehearsalError("이어갈 미완료 시험이 없습니다.")
            args.symbol, args.date = state["symbol"], state["day"]
            plan = Schedule(*(datetime.fromisoformat(state["schedule"][name]) for name in ("cutoff", "entry", "exit")))
        else:
            plan = make_schedule(args.date, args.cutoff, args.entry, args.exit, timer_only=args.timer_only)
        if not re.fullmatch(r"[A-Za-z0-9]{6,20}", args.symbol):
            raise RehearsalError("종목코드는 영문·숫자 6~20자입니다.")
        if args.online or args.timer_only or args.demo_orders:
            now = datetime.now(api.KST)
            if args.date != now.strftime("%Y%m%d"):
                raise RehearsalError("실행 시험은 한국시간 오늘 날짜만 가능합니다.")
            if not args.resume and now >= (plan.cutoff if args.timer_only else plan.ready_by):
                raise RehearsalError("시험 시작 시각이 지났습니다. 이후 시각으로 다시 설정하세요.")
            if args.demo_orders and plan.exit.strftime("%H%M%S") > "153200":
                raise RehearsalError("모의 주문은 청산 확인 여유를 위해 청산 시각을 15:32 이내로 설정합니다.")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.error(str(exc) if isinstance(exc, RehearsalError) else "날짜·시간 또는 저장된 복구 상태를 확인하세요.")
    mode = "demo_orders" if args.demo_orders else "read_only_online" if args.online else "timer_only" if args.timer_only else "configuration_preview"
    log = Recorder(mode, plan, args.symbol)
    print(json.dumps(plan.public(), ensure_ascii=False, indent=2))
    ok = True
    try:
        if args.demo_orders:
            print("국내 모의계좌에 실제 주문합니다: 1계약 시장가 진입 및 반대 주문 청산. 이 계좌에서 다른 주문을 동시에 하지 마세요.", flush=True)
            ok = execute_demo(args, log, plan)
        elif args.online:
            ok = online_rehearsal(log, plan, args.symbol)
        elif args.timer_only:
            outcomes = [event_at(log, name + "_timer", getattr(plan, name)) for name in ("cutoff", "entry", "exit")]
            ok = all(outcomes)
        else:
            print("설정 확인만 완료. 실제 모의 주문은 --demo-orders, 조회만은 --online입니다.")
    except (Exception, KeyboardInterrupt) as exc:
        ok = False
        message = str(exc) if isinstance(exc, (RehearsalError, BrokerError)) else type(exc).__name__
        log.emit("stopped", error_type=type(exc).__name__, reason=message)
    if not args.demo_orders:
        log.emit("finished", success=ok, orders_sent=0, fills_verified=0, account_flat_verified=False)
        print("이 모드는 주문·체결·잔고 0 확인을 수행하지 않았습니다.")
    print("기록:", log.directory)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
