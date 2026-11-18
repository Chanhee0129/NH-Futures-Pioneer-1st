"""실행 진입점.

  live   : 실제 NH DEMO KA/KB + 실제 Claude + NH 국내 DEMO 주문(--demo-orders와 당일 승인 문구 필수)
  replay : 기록된 실제 KA/KB(market.jsonl)를 FakeBroker로 재생(테스트·E2E 확인용, 주문 없음)

SHADOW 모드는 없다. --demo-orders 없이 live를 실행하면 시작하지 않는다.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import queue
import sys
import threading
import time

from .config import StrategyConfig
from .engine import Engine
from .brokers import FakeBroker, NHExecution
from . import nh

RUNTIME = nh.WEEK04 / "orderflow" / "runtime"


class EventLog:
    def __init__(self, run_dir: Path, echo=True):
        run_dir.mkdir(parents=True, exist_ok=True)
        self.path = run_dir / "events.jsonl"
        self.market = (run_dir / "market.jsonl").open("a", encoding="utf-8")
        self.fh = self.path.open("a", encoding="utf-8")
        self.seq = 0
        self.echo = echo
        self.clock = nh.now_kst
        self.lock = threading.Lock()

    def __call__(self, kind, **data):
        with self.lock:
            self.seq += 1
            row = {"seq": self.seq, "ts": self.clock().isoformat(timespec="milliseconds"), "type": kind, **data}
            self.fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            self.fh.flush()
        if self.echo and (kind != "bar" or data.get("complete")):
            short = {k: v for k, v in data.items() if k not in ("checks", "usage", "bars", "account")}
            print(f"[{row['ts'][11:23]}] {kind} {json.dumps(short, ensure_ascii=False, default=str)[:300]}",
                  flush=True)

    def record_market(self, message, received_at):
        self.market.write(json.dumps({"received_at": received_at.isoformat(), **message}, ensure_ascii=False) + "\n")


def _approval_ok(text, cfg, today):
    return text == f"APPROVE {cfg.symbol} {today:%Y%m%d}"


def _decider_from_env(env, cfg):
    from .llm import ClaudeDecider
    key = env.get("ANTHROPIC_API_KEY")
    if not key:
        raise SystemExit("ANTHROPIC_API_KEY 없음: 실제 LLM 없이 실행하지 않습니다.")
    return ClaudeDecider(key, model=env.get("ANTHROPIC_MODEL", cfg.llm_model), timeout=cfg.llm_timeout_seconds,
                         effort=cfg.llm_effort)


def llm_health(decider, cfg, log):
    payload = {"purpose": "HEALTHCHECK_ONLY 실행 전 연결 확인. 시장 데이터 없음. NO_TRADE로 답하라.",
               "symbol": cfg.symbol, "state": "FLAT", "allowed_decisions": ["NO_TRADE"]}
    out = decider(payload)
    log("llm_health", **out)
    return out.get("source") == "claude" and out.get("valid")


def cmd_live(a):
    cfg = StrategyConfig(**json.loads(Path(a.config).read_text(encoding="utf-8"))) if a.config else StrategyConfig()
    today = nh.now_kst().date()
    if not a.demo_orders:
        raise SystemExit("--demo-orders가 필요합니다(SHADOW 모드 없음).")
    if not _approval_ok(a.approve or "", cfg, today):
        raise SystemExit(f'수동 승인 문구가 필요합니다: --approve "APPROVE {cfg.symbol} {today:%Y%m%d}"')
    env = nh.load_env(Path(a.env_file))
    run_dir = RUNTIME / ("live_" + nh.now_kst().strftime("%Y%m%d_%H%M%S"))
    log = EventLog(run_dir)
    log("run_start", mode="NH_DEMO_ORDERS", config=cfg.to_dict(), orders_enabled=True,
        approval=a.approve, token_source="app_cache" if a.use_app_token else "issued")
    provider = nh.make_provider(env, use_app_token=a.use_app_token)
    raw = nh.OrderflowBroker(provider=provider, orders_enabled=True,
                             order_window=(cfg.order_window_start, cfg.order_window_end),
                             emit=lambda e: e.get("status") in ("broker_request_failed",) and log("broker_status", **e))
    raw.connect()
    broker = NHExecution(raw)
    decider = _decider_from_env(env, cfg)
    # ---- 시작 전 차단 조건 ----
    acct = broker.account(cfg.symbol)
    deposit = raw.deposit()
    price = raw.price_snapshot(cfg.symbol)
    last = float(price["last_pric"])
    oq = {s: broker.orderable(cfg.symbol, s, last) for s in ("BUY", "SELL")}
    notional = last * cfg.multiplier
    log("startup_check", account=acct, deposit=deposit, price=price, orderable=oq, notional_krw=notional)
    problems = []
    if acct["position"] != 0 or acct["pending"] or acct.get("other_positions"):
        problems.append("account_not_clear")
    if min(oq.values()) < 1:
        problems.append("orderable_qty_zero")
    if notional > cfg.max_notional_krw:
        problems.append("notional_over_1e8")
    if not llm_health(decider, cfg, log):
        problems.append("llm_unavailable")
    if problems:
        log("startup_blocked", problems=problems)
        raise SystemExit("시작 차단: " + ", ".join(problems))
    engine = Engine(cfg, broker, decider, log, orders_live=True)
    _loop(engine, cfg, provider, log, a.duration)


def _loop(engine, cfg, provider, log, duration):
    q: queue.Queue = queue.Queue()
    stream = nh.BookStream(cfg.symbol, provider, max_reconnects=10)

    def ws():
        try:
            stream.run(lambda m, t: q.put(("m", m, t)), lambda t, r: q.put(("d", r, t)), duration=duration)
        except Exception as exc:
            q.put(("d", "stream_fatal:" + type(exc).__name__, nh.now_kst()))
        q.put(("end", None, nh.now_kst()))

    threading.Thread(target=ws, name="nh-ws", daemon=True).start()
    end_at = nh.now_kst() + timedelta(seconds=duration)
    flatten = datetime.combine(nh.now_kst().date(), datetime.strptime(cfg.flatten_time, "%H:%M").time(),
                               tzinfo=nh.now_kst().tzinfo)
    stop_at = min(end_at, flatten + timedelta(minutes=2))
    log("stream_start", symbol=cfg.symbol, stop_at=stop_at.isoformat())
    try:
        while True:
            items = []
            try:
                items.append(q.get(timeout=0.25))
                while True:
                    items.append(q.get_nowait())
            except queue.Empty:
                pass
            for kind, payload, at in items:
                if kind == "m":
                    log.record_market(payload, at)
                    engine.on_market(payload, at)
                elif kind == "d":
                    if payload != "stream_stopped":
                        engine.on_disconnect(at, payload)
            now = nh.now_kst()
            engine.step(now)
            if now >= stop_at and engine.position is None:
                break
            if now >= stop_at + timedelta(minutes=5):
                break
    except KeyboardInterrupt:
        log("interrupted")
    finally:
        flat = engine.shutdown(nh.now_kst())
        log("run_end", flat=flat)
        print("RUN DIR:", log.path.parent)


def cmd_replay(a):
    """기록된 실제 KA/KB 메시지를 FakeBroker로 재생. 실제 주문 없음."""
    cfg = StrategyConfig(**json.loads(Path(a.config).read_text(encoding="utf-8"))) if a.config else StrategyConfig()
    if a.symbol:
        cfg.symbol = a.symbol
    run_dir = RUNTIME / ("replay_" + nh.now_kst().strftime("%Y%m%d_%H%M%S"))
    log = EventLog(run_dir)
    rows = [json.loads(l) for l in Path(a.market).read_text(encoding="utf-8").splitlines() if l.strip()]
    if a.llm == "claude":
        decider = _decider_from_env(nh.load_env(Path(a.env_file)), cfg)
    else:
        raise SystemExit("replay는 --llm claude만 지원합니다(가짜 판단으로 신호를 만들지 않음).")
    holder = {}
    broker = FakeBroker(lambda: holder["engine"].book)
    engine = Engine(cfg, broker, decider, log, sleep=lambda s: None)
    holder["engine"] = engine
    log("run_start", mode="REPLAY_FAKE_BROKER", source=str(a.market), config=cfg.to_dict())
    for r in rows:
        at = datetime.fromisoformat(r["received_at"])
        engine.on_market(r, at)
        engine.step(at)
    engine.shutdown(at)
    print("RUN DIR:", run_dir)


def main(argv=None):
    p = argparse.ArgumentParser(description="Persistent Order Flow Pressure MVP (EXPLORATORY_UNVALIDATED)")
    sub = p.add_subparsers(dest="cmd", required=True)
    live = sub.add_parser("live")
    live.add_argument("--demo-orders", action="store_true")
    live.add_argument("--approve")
    live.add_argument("--use-app-token", action="store_true")
    live.add_argument("--env-file", default=str(nh.WEEK04 / ".env"))
    live.add_argument("--config")
    live.add_argument("--duration", type=float, default=8 * 3600)
    rp = sub.add_parser("replay")
    rp.add_argument("--market", required=True)
    rp.add_argument("--symbol")
    rp.add_argument("--llm", default="claude")
    rp.add_argument("--env-file", default=str(nh.WEEK04 / ".env"))
    rp.add_argument("--config")
    a = p.parse_args(argv)
    {"live": cmd_live, "replay": cmd_replay}[a.cmd](a)


if __name__ == "__main__":
    main()
