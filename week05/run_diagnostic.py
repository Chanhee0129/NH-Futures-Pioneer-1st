"""Run one BROKER_DIAGNOSTIC_ORDER cycle on the NH overseas DEMO server (M6B, 1 contract).

    python week05/run_diagnostic.py --confirm-demo-diagnostic

Never calls an LLM. Never runs against a non-DEMO host. Writes the journal under
week05/runtime/diagnostic (git-ignored) and a masked summary to week05/results.
"""
import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

WEEK = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(WEEK.parent))

from week05 import run_demo
from week05.backtest.costs import Costs
from week05.collect_data import DemoClient
from week05.execution.diagnostic import LABEL, DiagnosticCycle
from week05.execution.engine import TradingEngine
from week05.execution.feed import MarketFeed
from week05.execution.journal import Journal
from week05.execution.nh import NHBroker
from week05.models import Instrument, Quote


def mask(order_id):
    s = str(order_id or "")
    return ("*" * max(0, len(s) - 4) + s[-4:]) if s else None


async def main_async(args):
    config = json.loads(args.config.read_text(encoding="utf-8-sig"))
    reasons = run_demo.research_admission(config)
    if reasons:
        raise SystemExit("DIAGNOSTIC_BLOCKED: " + ", ".join(reasons))
    runtime = args.runtime / "diagnostic"
    runtime.mkdir(parents=True, exist_ok=True)
    client = DemoClient(runtime, budget=500)
    broker = NHBroker(client, config, research_demo=True, explicit_cli_approval=True)
    broker.write_guard()
    if client.authenticate() != "PASS":
        raise SystemExit("NH_AUTH_FAILED")
    instrument = Instrument(symbol=config["symbol"], expiry=config["expiry_date"])
    journal = Journal(runtime / "orders.sqlite")
    engine = TradingEngine(broker, journal, instrument, Costs(1.0, 2, 1), research_demo=True)
    feed = MarketFeed(broker, instrument.symbol)
    broker.current_quote = lambda: feed.quote
    cycle = DiagnosticCycle(engine, instrument, hold_seconds=args.hold_seconds)
    started = datetime.now(timezone.utc)
    cycle.log("RUN_LABEL", started, purpose="TECHNICAL_E2E_NOT_LLM_NOT_STRATEGY", symbol=instrument.symbol)
    print(json.dumps({"status": engine.reconcile(started), "position": engine.state["position"]}), flush=True)
    stop = {"done": False}

    async def tick(f, now):
        if stop["done"]:
            return
        q = f.quote or Quote(instrument.symbol, 0, 0, now, now)
        phase = await asyncio.to_thread(cycle.step, q if f.quote else None, now)
        if cycle.events and cycle.events[-1].get("_printed") is None:
            ev = dict(cycle.events[-1]); cycle.events[-1]["_printed"] = True
            ev.pop("server_order", None)
            print(json.dumps({"phase": phase, **ev}, ensure_ascii=False, default=str), flush=True)
        if phase in ("done", "done_no_entry", "blocked", "halted"):
            stop["done"] = True
            raise asyncio.CancelledError

    try:
        await feed.run(args.seconds, tick)
    except asyncio.CancelledError:
        pass
    finally:
        if engine.state["position"] or engine.state["pending"]:
            now = datetime.now(timezone.utc)
            for _ in range(10):
                if not engine.state["pending"]:
                    break
                engine.poll(datetime.now(timezone.utc)); await asyncio.sleep(2)
            if engine.state["position"] and not engine.state["pending"] and feed.quote is not None:
                engine.exit(feed.quote, datetime.now(timezone.utc), cycle.decision_id + "-shutdown", "SHUTDOWN_EXIT")
        journal.close()
    t = cycle.times
    lat = lambda a, b: round((t[b] - t[a]).total_seconds() * 1000) if a in t and b in t else None
    orders = [e.get("server_order") for e in cycle.events if e.get("server_order")]
    out = {"label": LABEL, "not_llm_decision": True, "not_strategy_trade": True,
           "generated_at": datetime.now(timezone.utc).isoformat(), "symbol": instrument.symbol,
           "host": "https://apidemo.futures.co.kr", "final_phase": cycle.phase,
           "nh_order_numbers_masked": [mask(o) for o in orders], "NH_MOCK_ORDERS": len(orders),
           "entry_price": engine.state.get("entry_price"),
           "final_position": engine.state["position"], "pending_after": bool(engine.state["pending"]),
           "day_pnl_usd_with_assumed_1usd_per_side": engine.state.get("day_pnl"),
           "latency_ms": {"entry_request_to_ack": lat("entry_request", "entry_ack"),
                          "entry_request_to_fill_seen": lat("entry_request", "entry_fill"),
                          "exit_request_to_fill_seen": lat("exit_request", "exit_fill")},
           "events": [{k: (mask(v) if k == "server_order" else v) for k, v in e.items() if k != "_printed"}
                      for e in cycle.events],
           "journal": str(runtime / "orders.sqlite")}
    path = WEEK / "results" / f"broker_diagnostic_{started:%Y%m%d}.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("final_phase", "NH_MOCK_ORDERS", "nh_order_numbers_masked",
                                          "final_position", "pending_after", "latency_ms")}, default=str), flush=True)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--confirm-demo-diagnostic", action="store_true", required=True)
    p.add_argument("--config", type=Path, default=WEEK / "config" / "demo.example.json")
    p.add_argument("--runtime", type=Path, default=WEEK / "runtime")
    p.add_argument("--seconds", type=int, default=600)
    p.add_argument("--hold-seconds", type=float, default=30)
    asyncio.run(main_async(p.parse_args(argv)))


if __name__ == "__main__":
    main()
