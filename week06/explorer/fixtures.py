"""TEST FIXTURE 생성기: 실제 TradingEngine·Events 코드를 가짜 브로커와 가짜 시계로 구동한다.

생성물은 실제 NH 거래가 아니며 week06/results/explorer/test_fixture/ 아래에만 저장된다.
가격·확률·특징 값은 테스트용 합성 값이다(TEST_FIXTURE로 표시).

python -X utf8 -m week06.explorer.fixtures --out week06/results/explorer/test_fixture
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import shutil

import pandas as pd

from week06.trading.engine import JsonStore, TradingEngine
from week06.trading.risk import build_risk_plan, exit_levels
from week06.trading.run import Events

UTC = timezone.utc
KST = timezone(timedelta(hours=9))
SYMBOL = "MGCZ26"
MODEL_HASH = "f" * 64  # 테스트 전용 해시(실제 모델 해시와 다르게 표시)
DAY = (2026, 11, 20)


def at(hour, minute=0, second=0):
    return datetime(*DAY, hour, minute, second, tzinfo=KST).astimezone(UTC)


class FixtureBroker:
    account_tag = "fixture-account"

    def __init__(self):
        self.now = at(20, 55)
        self.position = 0
        self.orders = []
        self.bid, self.ask, self.last = 3999.9, 4000.1, 4000.0
        self.book_at = None
        self.quote_at = None
        self.fail_snapshot = False
        self.fail_market = False
        self.before_entry_send = lambda: True

    def clock(self):
        return self.now

    def get_quote(self):
        q = (self.quote_at or self.now).isoformat()
        return {"symbol": SYMBOL, "last": self.last, "connected": True, "observed_at": q, "received_at": q,
                "bid": self.bid, "ask": self.ask, "book_received_at": (self.book_at or self.now).isoformat()}

    def snapshot(self, symbol):
        if self.fail_snapshot:
            raise ConnectionError("fixture snapshot failure")
        return {"position": self.position, "orders": [dict(o) for o in self.orders]}

    def market(self, side, closing=False):
        if self.fail_market:
            raise TimeoutError("fixture: order response lost")
        if not closing and not self.before_entry_send():
            return {"outcome": "REJECTED"}
        oid = str(880000 + len(self.orders) + 1)
        self.orders.append({"order_id": oid, "symbol": SYMBOL, "side": side, "quantity": 1, "filled": 0,
                            "remaining": 1, "status": "ACCEPTED", "average_price": None})
        return {"outcome": "ACK", "order_id": oid}

    def fill(self, price):
        self.orders[-1].update(filled=1, remaining=0, status="FILLED", average_price=price)
        self.position += 1 if self.orders[-1]["side"] == "LONG" else -1


def price_path():
    """합성 가격 경로(1분 해상도, KST 키)."""
    pts = [((19, 0), 4000.0), ((20, 59), 4000.0), ((21, 3), 3998.0), ((21, 7), 3993.4), ((21, 9), 3993.2),
           ((21, 10), 3993.0), ((21, 14), 3984.8), ((21, 16), 3985.5), ((21, 20), 3986.0), ((21, 35), 3988.5),
           ((21, 50), 3987.4), ((22, 20), 3989.0), ((22, 45), 3990.0)]
    out = {}
    for (a, pa), (b, pb) in zip(pts, pts[1:]):
        ta, tb = a[0] * 60 + a[1], b[0] * 60 + b[1]
        for m in range(ta, tb + 1):
            out[m] = pa + (pb - pa) * (m - ta) / max(1, tb - ta)
    return out


def make_bars():
    path = price_path()
    rows = []
    for start in range(19 * 60, 22 * 60 + 45, 5):
        seg = [path[m] for m in range(start, start + 6) if m in path]
        wiggle = 2.0 if start < 21 * 60 else 0.6
        o, c = seg[0], seg[-1]
        hi, lo = max(seg) + wiggle, min(seg) - wiggle
        rows.append({"start_utc": datetime(*DAY, start // 60, start % 60, tzinfo=KST).astimezone(UTC),
                     "ticker": "MGCZ6", "open": round(o, 1), "high": round(hi, 1), "low": round(lo, 1),
                     "close": round(c, 1), "volume": 1000})
    return pd.DataFrame(rows)


def generate(out: Path) -> dict:
    root = Path(out) / "trading" / SYMBOL
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    folder = root / "20261120"
    bars = make_bars()
    (root / "cache").mkdir()
    frame = bars.copy()
    frame["start_utc"] = frame["start_utc"].astype(str)
    frame.to_csv(root / "cache" / "MGCZ26.csv", index=False)
    emit = Events(folder / "runtime.jsonl")
    broker = FixtureBroker()
    observations = []
    store = JsonStore(root / "state.json")
    engine = TradingEngine(broker, store, model_hash=MODEL_HASH, enable_orders=True, start_at=at(21),
                           end_at=at(23, 50), emit=emit, clock=broker.clock, poll_interval=0)

    def observe():
        state = {k: engine.state.get(k) for k in ("phase", "position", "pending", "halted", "halt_reason",
                                                   "account_verified", "entry_price", "exit_due", "risk_exit")}
        observations.append({"kind": "tick", "time_utc": broker.now.isoformat(), "quote": broker.get_quote(),
                             "state": json.loads(json.dumps(state, default=str)), "dropped": 0, "offer_errors": 0,
                             "fixture": True})

    def move(when, bid=None, ask=None, book_age=0):
        broker.now = when
        if bid is not None:
            broker.bid, broker.ask, broker.last = bid, ask, round((bid + ask) / 2, 2)
        broker.book_at = when - timedelta(seconds=book_age)
        broker.quote_at = when

    def signal(decision, side, prob, *, stale=False):
        plan = build_risk_plan(bars, decision)
        generated = decision + timedelta(seconds=2)
        move(generated)
        if stale:
            broker.quote_at = generated - timedelta(seconds=40)
        sig = {"decision_id": f"fixture-{decision.astimezone(KST):%H%M}", "bar_start": (decision - timedelta(minutes=5)).isoformat(),
               "decision_at": decision.isoformat(), "generated_at": generated.isoformat(), "side": side,
               "probability_up": prob, "reference_price": broker.last, "model_hash": MODEL_HASH,
               "features": {name: round(math.sin(i + prob) / 100, 6) for i, name in enumerate((
                   "return_5m", "return_15m", "return_30m", "ema_gap", "ema20_distance", "ema20_slope_15m",
                   "volatility_60m", "range_ratio", "body_ratio", "relative_volume", "time_sin", "time_cos"))},
               "history_count": 240, "volume_history_count": 20, "risk_plan": plan}
        emit("SIGNAL", generated, **sig)
        broker.now = generated + timedelta(milliseconds=400)
        status = engine.tick(broker.now, sig)
        observe()
        return status

    def busy(decision):
        move(decision + timedelta(seconds=2))
        emit("SIGNAL_SKIPPED_BUSY", broker.now, decision_at=decision.isoformat(), position=engine.state["position"],
             phase=engine.state["phase"], exit_due=engine.state["exit_due"])

    def fill(when, price):
        broker.fill(price)
        move(when)
        engine.tick(when)
        observe()

    move(at(20, 50))
    emit("NH_API", broker.now, endpoint="token", api_status=200, code="OK")
    emit("SCHEDULED", broker.now, mode="NH_DEMO", symbol=SYMBOL, model_run="TEST_FIXTURE", model_sha256=MODEL_HASH,
         start_kst=at(21).astimezone(KST).isoformat(), first_decision_kst=at(21).astimezone(KST).isoformat(),
         last_entry_kst=at(23, 30).astimezone(KST).isoformat(), end_kst=at(23, 50).astimezone(KST).isoformat(),
         quantity=1, threshold=.5, holding_minutes=30, bar_timestamp_assumption="START_OF_MINUTE", fixture=True)
    emit("RISK_POLICY", broker.now, strategy="ATR_ONLY", sessions={"morning": {"stop_atr": "1.2258", "target_atr": "1.8672"},
                                                                   "evening": {"stop_atr": "1.2956", "target_atr": "1.9547"}})
    engine.tick(broker.now)
    # 1) LONG → 호가 장애·복구 → 보유 중 신호 건너뜀 → ATR 손절
    move(at(21, 0, 1), 3999.9, 4000.1)
    signal(at(21), "LONG", 0.5731)
    fill(at(21, 0, 6), 4000.0)
    stop, target = exit_levels(engine.state["entry_signal"]["risk_plan"], "LONG", 4000.0)
    move(at(21, 1), 3998.9, 3999.1, book_age=30)
    engine.watch_risk(broker.now)
    observe()
    move(at(21, 1, 9), 3998.7, 3998.9)
    engine.watch_risk(broker.now)
    observe()
    busy(at(21, 5))
    engine.tick(broker.now, {"decision_id": "fixture-2105", "bar_start": at(21).isoformat(), "decision_at": at(21, 5).isoformat(),
                             "generated_at": broker.now.isoformat(), "side": "LONG", "probability_up": .55,
                             "model_hash": MODEL_HASH, "risk_plan": build_risk_plan(bars, at(21, 5))})
    trigger_bid = round(float(stop) - 0.3, 1)
    move(at(21, 7, 12), trigger_bid, round(trigger_bid + 0.2, 1))
    engine.watch_risk(broker.now)
    observe()
    move(at(21, 7, 13))
    engine.tick(broker.now)
    fill(at(21, 7, 15), round(float(stop) - 1.2, 1))
    # 2) SHORT → ATR 익절
    move(at(21, 10, 1), 3992.9, 3993.1)
    signal(at(21, 10), "SHORT", 0.4127)
    fill(at(21, 10, 6), 3993.0)
    stop2, target2 = exit_levels(engine.state["entry_signal"]["risk_plan"], "SHORT", 3993.0)
    move(at(21, 12), 3989.0, 3989.2)
    engine.watch_risk(broker.now)
    observe()
    ask = round(float(target2) - 0.1, 1)
    move(at(21, 14, 21), round(ask - 0.2, 1), ask)
    engine.watch_risk(broker.now)
    observe()
    move(at(21, 14, 22))
    engine.tick(broker.now)
    fill(at(21, 14, 24), round(ask + 0.2, 1))
    # 3) 오래된 시세 → 신규 진입 차단
    move(at(21, 15, 1), 3985.4, 3985.6)
    signal(at(21, 15), "LONG", 0.5212, stale=True)
    # 4) LONG → 30분 시간 청산
    move(at(21, 20, 1), 3985.9, 3986.1)
    signal(at(21, 20), "LONG", 0.5480)
    fill(at(21, 20, 6), 3986.0)
    for minute in (25, 30, 35, 40, 45):
        busy(at(21, minute))
        move(at(21, minute, 30), 3986.0 + minute / 20, 3986.2 + minute / 20)
        engine.watch_risk(broker.now)
        observe()
    move(at(21, 50, 1), 3987.3, 3987.5)
    engine.tick(broker.now)
    fill(at(21, 50, 4), 3987.3)
    # 5) 계좌 조회 실패(진입 없음)
    broker.fail_snapshot = True
    move(at(21, 52))
    engine.tick(broker.now)
    broker.fail_snapshot = False
    move(at(21, 53))
    engine.tick(broker.now)
    observe()
    # 세션 1 종료: 엔진 종료 절차로 포지션 0·미체결 0 확인
    move(at(22, 0), 3988.0, 3988.2)
    if engine.shutdown(broker.now, reason="TIME_EXIT"):
        emit("SESSION_FLAT_CONFIRMED", broker.now)
    observe()
    store.close()
    # 세션 2: 재시작 → 주문 응답 유실(ORDER_STATE_UNKNOWN) → 미해결 종료
    store = JsonStore(root / "state.json")
    move(at(22, 25))
    emit("SCHEDULED", broker.now, mode="NH_DEMO", symbol=SYMBOL, model_run="TEST_FIXTURE", model_sha256=MODEL_HASH,
         start_kst=at(22, 30).astimezone(KST).isoformat(), first_decision_kst=at(22, 30).astimezone(KST).isoformat(),
         last_entry_kst=at(23, 30).astimezone(KST).isoformat(), end_kst=at(23, 50).astimezone(KST).isoformat(),
         quantity=1, threshold=.5, holding_minutes=30, bar_timestamp_assumption="START_OF_MINUTE", fixture=True)
    engine = TradingEngine(broker, store, model_hash=MODEL_HASH, enable_orders=True, start_at=at(22, 30),
                           end_at=at(23, 50), emit=emit, clock=broker.clock, poll_interval=0)
    engine.tick(broker.now)
    broker.fail_market = True
    move(at(22, 30, 1), 3989.4, 3989.6)
    signal(at(22, 30), "LONG", 0.5602)
    emit("EXECUTION_HALTED", broker.now, reason=engine.state.get("halt_reason"))
    move(at(22, 30, 5))
    emit("SHUTDOWN_RECONCILING", broker.now)
    engine.shutdown(broker.now)
    move(at(22, 31, 5))
    emit("UNRESOLVED_ACCOUNT_STATE", broker.now, position=engine.state.get("position"),
         pending=engine.state.get("pending"), detail="계좌·미체결을 직접 확인하세요. 같은 주문을 자동 재전송하지 않습니다.")
    observe()
    store.close()
    with (folder / "observation.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        bar_rows = [{"start_utc": r.start_utc.isoformat(), "open": r.open, "high": r.high, "low": r.low,
                     "close": r.close, "volume": r.volume} for r in bars.itertuples(index=False)]
        stream.write(json.dumps({"kind": "bars", "time_utc": at(22, 45).isoformat(), "bars": bar_rows,
                                 "fixture": True}) + "\n")
        for row in observations:
            stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    # 기록 중 불완전 줄 처리를 보여주기 위해 마지막 줄을 개행 없이 남긴다.
    with (folder / "runtime.jsonl").open("a", encoding="utf-8", newline="\n") as stream:
        stream.write('{"time_kst": "2026-11-20T22:31:06+09:00", "status": "NH_A')
    (Path(out) / "README.md").write_text(
        "# TEST FIXTURE\n\n실제 NH 주문이 아닙니다. `python -X utf8 -m week06.explorer.fixtures`가 실제 "
        "TradingEngine/Events 코드를 가짜 브로커·가짜 시계로 실행해 만든 로그입니다. 가격·확률·특징은 합성 값입니다.\n",
        encoding="utf-8")
    return {"root": root.as_posix(), "date": "2026-11-20"}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "results/explorer/test_fixture"))
    args = cli.parse_args(argv)
    print(json.dumps(generate(Path(args.out)), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
