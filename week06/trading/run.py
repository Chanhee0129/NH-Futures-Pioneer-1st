"""고정된 금 방향 모델을 관찰하거나 NH 해외 모의계좌에 연결한다."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import threading
import time
from zoneinfo import ZoneInfo

import pandas as pd

from .locks import exclusive_run, RunLockError
from .engine import JsonStore, TradingEngine, ExecutionError, QUOTE_MAX_AGE
from .model import FrozenModel, DataNotReady, ModelError
from .nh import DemoBroker, BrokerError
from .observe import ObservationTap
from .risk import ENTRY_START_KST, HOLD_TIME, SESSION_ATR, SESSION_END_KST, build_risk_plan, latest_entry_at


UTC = timezone.utc
KST = ZoneInfo("Asia/Seoul")
ROOT = Path(__file__).resolve().parents[1]
STEP = timedelta(minutes=5)
COLUMNS = ["start_utc", "ticker", "open", "high", "low", "close", "volume"]


def utc_now():
    return datetime.now(UTC)


def boundary(value):
    """실행 당시가 정확한 경계여도 다음 새 5분 판단부터 시작한다."""
    return pd.Timestamp(value).floor("5min").to_pydatetime() + STEP


def parser():
    cli = argparse.ArgumentParser(description="MGCZ26 XGBoost · ATR 위험관리 · NH 해외 모의 실행", add_help=False)
    cli.add_argument("-h", "--help", action="help", help="사용 방법 표시")
    cli.add_argument("--demo-orders", action="store_true", help="NH 모의계좌 시장가 주문 허용; 생략하면 관찰만 수행")
    cli.add_argument("--probe", action="store_true", help="인증·분봉·모델·계좌·웹소켓 조회 후 종료; 주문하지 않음")
    cli.add_argument("--date", help="운영일(한국시간 YYYY-MM-DD); 기본 오늘")
    cli.add_argument("--start", help="진입 시작 HH:MM (07:00~23:30); 기본 현재 이후 첫 5분 경계")
    cli.add_argument("--end", default="23:50", help="전체 청산 시각 HH:MM; 기본 23:50")
    cli.add_argument("--observe", action="store_true",
                     help="PECO Risk Explorer용 observation.jsonl 기록(메모리 시세·상태 복사, 판단 불변)")
    return cli


def schedule(args, now):
    local = now.astimezone(KST)
    day = datetime.strptime(args.date, "%Y-%m-%d").date() if args.date else local.date()
    if day < local.date():
        raise ValueError("과거 날짜의 거래를 재실행할 수 없습니다.")
    if day.weekday() >= 5:
        raise ValueError("운영일은 한국시간 평일로 지정하세요.")
    def at(value):
        clock = datetime.strptime(value, "%H:%M").time()
        return datetime.combine(day, clock, KST).astimezone(UTC)
    end = at(args.end)
    earliest = datetime.combine(day, ENTRY_START_KST, KST).astimezone(UTC)
    latest_end = datetime.combine(day, SESSION_END_KST, KST).astimezone(UTC)
    cutoff = latest_entry_at(end).astimezone(UTC)
    start = at(args.start) if args.start else min(cutoff, max(earliest, boundary(now)))
    if not earliest <= start <= cutoff or not start < end <= latest_end:
        raise ValueError("진입은 07:00~23:30입니다. 23:50보다 일찍 종료하면 진입에 30분을 남겨야 합니다.")
    if now >= end:
        raise ValueError("오늘의 종료 시각이 지났습니다. 다음 운영일을 지정하세요.")
    first = max(start, boundary(now))
    # 명시한 시작 시각이 5분 경계가 아니면 이후 최초의 완성봉으로 맞춘다.
    if first.minute % 5 or first.second or first.microsecond:
        first = boundary(first)
    if first > cutoff and now < cutoff:
        raise ValueError("5분 경계로 맞춘 뒤 진입 가능한 시각이 없습니다. 운영 구간을 늘리세요.")
    return start, end, first, cutoff


class Events:
    def __init__(self, destination):
        self.path = destination
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.previous = {}

    def __call__(self, event, when=None, **fields):
        now = when or utc_now()
        if "status" in fields:
            fields["api_status"] = fields.pop("status")
        entry = {"time_kst": now.astimezone(KST).isoformat(timespec="seconds"),
                 "status": event, **fields}
        # 반복 상태의 파일 기록은 30초 간격으로 제한하고 주문·체결 변화는 모두 남긴다.
        repeated = event in {"HOLDING", "ACCOUNT_RECONCILED", "WAITING_FOR_FILL"}
        with self.lock:
            if repeated and time.monotonic() - self.previous.get(event, -1e10) < 30:
                return
            self.previous[event] = time.monotonic()
            line = json.dumps(entry, ensure_ascii=False, allow_nan=False, default=str)
            quiet = event in {"HOLDING", "ACCOUNT_RECONCILED", "WAITING_FOR_FILL"}
            quiet |= event == "NH_API" and fields.get("api_status") == 200 and fields.get("code") == "OK"
            if not quiet:
                try:
                    print(line, flush=True)
                except (OSError, UnicodeError):
                    pass
            try:
                with self.path.open("a", encoding="utf-8", newline="\n") as stream:
                    stream.write(line + "\n")
            except OSError:
                # 상태 저장은 엔진이 별도로 확정한다. 표시 로그 실패가 청산 호출을 막지 않게 한다.
                pass


def merge_bars(existing, incoming):
    if incoming.empty:
        return existing
    frame = incoming[COLUMNS].copy()
    if not existing.empty:
        frame = pd.concat([existing[COLUMNS], frame], ignore_index=True)
    frame["start_utc"] = pd.to_datetime(frame["start_utc"], utc=True, errors="raise")
    # API에서 재조회한 과거 봉은 최신 제공값으로 갱신한다. 이미 사용한 신호는 로그에 고정돼 있다.
    return frame.drop_duplicates("start_utc", keep="last").sort_values("start_utc").reset_index(drop=True)


def read_bars(path):
    if not path.exists():
        return pd.DataFrame(columns=COLUMNS)
    frame = pd.read_csv(path, encoding="utf-8-sig", usecols=COLUMNS)
    frame["start_utc"] = pd.to_datetime(frame["start_utc"], utc=True, errors="raise")
    if frame["start_utc"].duplicated().any() or not frame["ticker"].eq("MGCZ6").all():
        raise ValueError("저장된 NH 금 시세의 중복·종목을 확인하세요.")
    return frame.sort_values("start_utc").reset_index(drop=True)


def save_bars(path, bars):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".csv.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="") as stream:
            bars.to_csv(stream, index=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def safe_problem(exc):
    if isinstance(exc, (BrokerError, ModelError, DataNotReady, ExecutionError, RunLockError)):
        return str(exc)
    # requests의 일반 예외는 URL·인증정보를 담을 수 있어 원문을 출력하지 않는다.
    return type(exc).__name__


def probe(broker, model, bars, path, emit):
    model_ready = stream_ready = False
    bars = merge_bars(bars, broker.fetch_bars(now=utc_now(), max_pages=3))
    save_bars(path, bars)
    emit("FIVE_MINUTE_BARS_READY", bars=len(bars), latest_bar_start=str(bars["start_utc"].iloc[-1]) if len(bars) else None)
    try:
        emit("MODEL_READY", signal=model.predict(bars, utc_now()))
        model_ready = True
    except DataNotReady as exc:
        emit("DATA_NOT_READY", detail=str(exc))
    snapshot = broker.snapshot("MGCZ26")
    emit("ACCOUNT_READ_ONLY", position=snapshot["position"],
         pending_orders=sum(1 for order in snapshot["orders"] if order.get("remaining", 0) > 0))
    broker.start_stream()
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        quote = broker.get_quote()
        now = utc_now()
        if (quote and quote.get("connected") and
                quote.get("book_received_at") and all(
                    timedelta(0) <= now - pd.Timestamp(quote[field]).to_pydatetime() <= QUOTE_MAX_AGE
                    for field in ("observed_at", "received_at", "book_received_at"))):
            emit("MARKET_STREAM_READY", quote=quote)
            stream_ready = True
            break
        time.sleep(.5)
    else:
        emit("MARKET_STREAM_NOT_READY", detail="유효한 실시간 체결과 최우선호가를 모두 확인하지 못했습니다.")
    emit("PROBE_COMPLETE", orders_enabled=False, model_ready=model_ready, stream_ready=stream_ready)
    return 0 if model_ready and stream_ready else 2


def cleanup(engine, emit):
    """정상 중단 시 신규 진입을 멈추고 소유 주문·포지션만 정리한다."""
    deadline = time.monotonic() + 60
    emit("SHUTDOWN_RECONCILING")
    while True:
        try:
            if engine.shutdown(utc_now()):
                emit("SHUTDOWN_FLAT_CONFIRMED")
                return 0
        except Exception as exc:
            emit("SHUTDOWN_READ_FAILED", detail=safe_problem(exc))
        if time.monotonic() >= deadline:
            emit("UNRESOLVED_ACCOUNT_STATE", position=engine.state.get("position"),
                 pending=engine.state.get("pending"),
                 detail="계좌·미체결을 직접 확인하세요. 같은 주문을 자동 재전송하지 않습니다.")
            return 2
        time.sleep(2)


def next_account_check(engine, now, end):
    """정상 보유 중에는 조회하지 않고 주문 처리·청산에 필요한 다음 시각만 반환한다."""
    if engine is None:
        return end
    state = engine.state
    if state.get("pending") or state.get("account_verified", True) is False:
        return now + timedelta(seconds=3)
    if state.get("position"):
        due = min(pd.Timestamp(state["exit_due"]).to_pydatetime(), end)
        if state.get("risk_exit"):
            return min(due, now + timedelta(seconds=3)) if due > now else now + timedelta(seconds=3)
        return due if due > now else now + timedelta(seconds=3)
    return end


def loop(broker, model, bars, bar_path, engine, emit, first, cutoff, end, tap=None):
    next_signal = first
    next_read = utc_now()
    # 평소에는 소켓 호가만 읽고, 청산이 발동하면 계좌를 다시 확인한다.
    next_manage = next_account_check(engine, utc_now(), end)
    stream_check = time.monotonic()
    end_deadline = None
    while True:
        now = utc_now()
        if engine and now < end and (now >= next_manage or engine.watch_risk(now)):
            engine.tick(now)
            next_manage = next_account_check(engine, utc_now(), end)
            if engine.state.get("halted"):
                emit("EXECUTION_HALTED", reason=engine.state.get("halt_reason"))
                return cleanup(engine, emit)
        if now >= end:
            if engine is None:
                emit("OBSERVATION_COMPLETE")
                return 0
            if end_deadline is None:
                end_deadline = time.monotonic() + 60
            if now >= next_manage:
                if engine.shutdown(utc_now(), reason="TIME_EXIT"):
                    emit("SESSION_FLAT_CONFIRMED")
                    return 0
                next_manage = utc_now() + timedelta(seconds=3)
            if time.monotonic() >= end_deadline:
                emit("UNRESOLVED_ACCOUNT_STATE", position=engine.state.get("position"), pending=engine.state.get("pending"))
                return 2
        if next_signal <= cutoff and now >= next_signal + timedelta(seconds=2):
            if engine and (engine.state.get("position") or engine.state.get("pending")):
                # 보유 중에는 지연될 수 있는 분봉 REST 호출 대신 소켓 호가를 계속 감시한다.
                emit("SIGNAL_SKIPPED_BUSY", now, decision_at=next_signal.isoformat(),
                     position=engine.state.get("position"), phase=engine.state.get("phase"),
                     exit_due=engine.state.get("exit_due"))
                next_signal = max(next_signal + STEP, boundary(now))
            elif now > next_signal + timedelta(seconds=15):
                emit("SIGNAL_EXPIRED", decision_at=next_signal.isoformat())
                next_signal = max(next_signal + STEP, boundary(now))
            elif now >= next_read:
                try:
                    incoming = broker.fetch_bars(now=utc_now(), max_pages=1)
                    bars = merge_bars(bars, incoming)
                    save_bars(bar_path, bars)
                    if tap:
                        tap.offer_bars(bars)
                    generated = utc_now()
                    signal = model.predict(bars, generated)
                    decision = pd.Timestamp(signal["decision_at"]).to_pydatetime()
                    if decision != next_signal or generated - decision > timedelta(seconds=15):
                        raise DataNotReady("예정한 최신 5분 판단과 수신된 완성봉이 일치하지 않습니다.")
                    signal["risk_plan"] = build_risk_plan(bars, decision)
                    emit("SIGNAL", generated, **signal)
                    if engine:
                        after = engine.state.get("next_signal_after")
                        if not after or decision >= pd.Timestamp(after).to_pydatetime():
                            engine.tick(utc_now(), signal)
                            next_manage = next_account_check(engine, utc_now(), end)
                    else:
                        emit("OBSERVATION_ONLY", side=signal["side"], probability_up=signal["probability_up"],
                             risk_plan=signal["risk_plan"])
                    next_signal += STEP
                except (BrokerError, DataNotReady) as exc:
                    emit("SIGNAL_DATA_WAIT", detail=str(exc), decision_at=next_signal.isoformat())
                next_read = utc_now() + timedelta(seconds=2)
        if time.monotonic() - stream_check >= 30:
            # 내부 연결 확인만 수행한다. 주기 상태 로그와 계좌 조회는 만들지 않는다.
            broker.start_stream()
            stream_check = time.monotonic()
        if tap:
            tap.offer_tick(broker, engine)
        time.sleep(.5)


def main(argv=None):
    args = parser().parse_args(argv)
    if args.probe and args.demo_orders:
        parser().error("--probe와 --demo-orders는 함께 지정할 수 없습니다.")
    now = utc_now()
    destination = ROOT / "results" / "trading" / "MGCZ26"
    emit = Events(destination / now.astimezone(KST).strftime("%Y%m%d") / "runtime.jsonl")
    broker = engine = store = tap = None
    try:
        with exclusive_run(destination / "engine.lock"):
            model = FrozenModel(ROOT)
            if now.astimezone(KST).date().isoformat() > model.last_trade_date:
                raise ModelError("선택한 12월물의 최종 거래일이 지났습니다. 월물·모델 설정을 검토하세요.")
            broker = DemoBroker(ROOT, enable_orders=args.demo_orders, emit=emit)
            broker.authenticate()
            path = destination / "cache" / "MGCZ26.csv"
            bars = read_bars(path)
            if args.probe:
                return probe(broker, model, bars, path, emit)
            start, end, first, cutoff = schedule(args, now)
            emit("SCHEDULED", mode="NH_DEMO" if args.demo_orders else "OBSERVATION",
                 symbol="MGCZ26", model_run=model.run_id, model_sha256=model.model_hash,
                 start_kst=start.astimezone(KST).isoformat(), first_decision_kst=first.astimezone(KST).isoformat(),
                 last_entry_kst=cutoff.astimezone(KST).isoformat(), end_kst=end.astimezone(KST).isoformat(),
                 quantity=1, threshold=.5, holding_minutes=HOLD_TIME // timedelta(minutes=1),
                 bar_timestamp_assumption="START_OF_MINUTE")
            emit("RISK_POLICY", strategy="ATR_ONLY",
                 sessions={name: {"stop_atr": str(stop), "target_atr": str(target)}
                           for _, _, name, stop, target in SESSION_ATR})
            if args.observe:
                tap = ObservationTap(destination / now.astimezone(KST).strftime("%Y%m%d") / "observation.jsonl")
                emit("OBSERVATION_TAP", path="observation.jsonl", interval_seconds=tap.interval)
            if first > cutoff:
                emit("RECOVERY_ONLY", detail="신규 진입 시각이 지나 기존 주문·포지션 확인과 청산만 수행합니다.")
            try:
                if start.astimezone(KST).date().isoformat() > model.last_trade_date:
                    raise ModelError("예약 운영일이 선택한 12월물의 최종 거래일을 넘습니다.")
                if args.demo_orders:
                    store = JsonStore(destination / "state.json")
                    engine = TradingEngine(broker, store, model_hash=model.model_hash, enable_orders=True,
                                           start_at=start, end_at=end, emit=emit)
                    engine.tick(utc_now())
                    if engine.state.get("halted"):
                        return cleanup(engine, emit)
                broker.start_stream()
                # 재시작 직후 포지션·주문이 있으면 긴 이력 조회보다 체결·청산 관리를 먼저 한다.
                if not engine or not (engine.state.get("position") or engine.state.get("pending")):
                    try:
                        bars = merge_bars(bars, broker.fetch_bars(now=utc_now(), max_pages=3))
                        save_bars(path, bars)
                        if tap:
                            tap.offer_bars(bars)
                        emit("FIVE_MINUTE_BARS_READY", bars=len(bars), latest_bar_start=str(bars["start_utc"].iloc[-1]) if len(bars) else None)
                    except BrokerError as exc:
                        emit("BOOTSTRAP_DATA_WAIT", detail=str(exc))
                return loop(broker, model, bars, path, engine, emit, first, cutoff, end, tap=tap)
            except KeyboardInterrupt:
                return cleanup(engine, emit) if engine else 0
            except Exception as exc:
                emit("EXECUTION_ERROR", detail=safe_problem(exc))
                return cleanup(engine, emit) if engine else 1
            finally:
                # 계좌 정리는 잠금을 해제하기 전에 끝낸다.
                if tap:
                    tap.close()
                if broker:
                    broker.stop_stream()
                if store:
                    store.close()
    except KeyboardInterrupt:
        emit("STARTUP_INTERRUPTED")
        return 1
    except Exception as exc:
        emit("STARTUP_FAILED", detail=safe_problem(exc))
        return 1
    finally:
        if broker:
            broker.stop_stream()
        if store:
            store.close()
