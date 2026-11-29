"""One generation of the AI Futures League (both leagues, same market, same rules).

Modes: REPLAY (historical bars revealed in time order) and LIVE (NH DEMO market data in real time, virtual fills;
optionally the designated agent is mirrored to NH DEMO orders by execution.nh_demo_engine when approved).
"""
from __future__ import annotations

import json
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from ..execution.approval import STOP_FILE
from ..execution.virtual_engine import VirtualEngine
from ..market_data.specs import specs as load_specs
from ..settings import KST, canonical_json, iso, sha256_text, write_json
from . import agent as ag
from . import memory as mem
from .accounts import VirtualAccount
from .decision import day_loss_limit, validate
from .logs import EventLog
from .messages import Board, sanitize
from .reservations import ReservationBook


def kst_dt(day: str, hm: str) -> datetime:
    d = datetime.strptime(day + " " + hm, "%Y-%m-%d %H:%M")
    return d.replace(tzinfo=KST)


class GenerationRunner:
    def __init__(self, *, base: Path, cfg: dict, generation: int, day: str, mode: str, market, gate,
                 demo_mirror=None, poll_seconds: float = 10.0, stop_check=None, workers: int = 3, log=print,
                 seed_tag: str | None = None):
        self.base, self.cfg, self.gen, self.day, self.mode = Path(base), cfg, generation, day, mode
        self.market, self.gate, self.mirror = market, gate, demo_mirror
        self.poll, self.workers, self.log = poll_seconds, workers, log
        self.stop_check = stop_check or (lambda: None)
        self.specs = load_specs(cfg)
        self.exp = seed_tag or cfg["experiment_id"]          # replicate runs use a different seed tag
        self.run_id = f"{mode.lower()}-g{generation:03d}-{day.replace('-', '')}"
        self.run_dir = self.base / "database" / "runs" / self.run_id
        if (self.run_dir / "summary.json").exists():
            raise FileExistsError(f"{self.run_id} already completed")
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.agents = [a["id"] for a in cfg["agents"]]
        self.league_of = {a["id"]: a["league"] for a in cfg["agents"]}
        self.leagues = {lg: [a for a in self.agents if self.league_of[a] == lg] for lg in cfg["leagues"]}
        cap = cfg["capital"]["initial_usd"]
        self.accounts = {a: VirtualAccount(a, cap) for a in self.agents}
        self.engines = {lg: VirtualEngine({a: self.accounts[a] for a in ags}, self.specs, cfg, mode,
                                          on_event=self._on_engine_event) for lg, ags in self.leagues.items()}
        self.books = {lg: ReservationBook(lg, ags, cfg, generation) for lg, ags in self.leagues.items()}
        self.boards = {lg: Board(lg) for lg in self.leagues}
        self.loss_limit = day_loss_limit(cfg, cap)
        self.memories = {a: mem.MemoryStore(self.base, a, self.league_of[a], cfg) for a in self.agents}
        self.mem_input: dict[str, tuple[int, str]] = {}
        self.history: dict[str, list[dict]] = {a: [] for a in self.agents}
        self.last_public: dict[str, dict] = {}
        self.trades: dict[str, list[dict]] = {a: [] for a in self.agents}
        self.errors: dict[str, list[dict]] = {a: [] for a in self.agents}
        self.snapshots: list[dict] = []
        self.round_index = 0
        self.phase = "INIT"
        # logs
        self.ev = EventLog(self.run_dir / "events.jsonl")
        self.market_log = EventLog(self.run_dir / "market.jsonl")
        self.err_log = EventLog(self.run_dir / "errors.jsonl")
        self.res_log = EventLog(self.run_dir / "reservations.jsonl")
        self.state_log = EventLog(self.run_dir / "state.jsonl")
        self.llm_io = EventLog(self.run_dir / "llm_io.jsonl")
        self.alog = {a: {k: EventLog(self.base / "agents" / a / "logs" / f"{k}.jsonl")
                         for k in ("decisions", "trades", "conversations")} for a in self.agents}

    # ------------------------------------------------------------------ events
    def _emit(self, rec: dict):
        rec = {"run_id": self.run_id, "generation": self.gen, "mode": self.mode, **rec}
        return self.ev.append(rec)

    def _on_engine_event(self, ev: dict):
        agent = ev.get("agent")
        lg = self.league_of.get(agent)
        self._emit({"category": "EXECUTION", **ev})
        if ev["type"] == "TRADE_CLOSED":
            rec = {"generation": self.gen, "run_id": self.run_id, "venue": "VIRTUAL", **ev}
            self.alog[agent]["trades"].append(rec)
            self.trades[agent].append(ev)
            self.books[lg].release(ev["product"], agent, ev["exit_reason"])
            if self.mirror and agent == self.mirror.agent and ev["exit_reason"] in ("STOP", "STOP_GAP", "TAKE_PROFIT"):
                pass  # the DEMO mirror manages its own stop/TP from NH quotes
        elif ev["type"] == "ORDER_CANCELLED":
            self.books[lg].release(ev["product"], agent, "ENTRY_" + ev.get("reason", "CANCELLED"))
        elif ev["type"] == "FILL":
            self.alog[agent]["trades"].append({"generation": self.gen, "run_id": self.run_id, **ev})

    def _error(self, agent: str | None, kind: str, detail: str, recovery: str):
        rec = {"run_id": self.run_id, "generation": self.gen, "agent": agent, "kind": kind, "detail": detail[:400],
               "recovery": recovery}
        self.err_log.append(rec)
        if agent:
            self.errors[agent].append({"kind": kind, "detail": detail[:200], "recovery": recovery})
        self._emit({"category": "ERROR", **rec})

    def _state(self, extra: dict | None = None):
        marks = {lg: e.mark_all() for lg, e in self.engines.items()}
        st = {"run_id": self.run_id, "generation": self.gen, "day": self.day, "mode": self.mode, "phase": self.phase,
              "round_index": self.round_index, "rounds": self.cfg["session"]["rounds"], "accounts": {},
              "reservations": {lg: b.state() for lg, b in self.books.items()},
              "demo": self.mirror.status() if self.mirror else {"enabled": False}}
        for a in self.agents:
            acct = self.accounts[a]
            m = marks[self.league_of[a]][a]
            p = acct.position
            st["accounts"][a] = {"league": self.league_of[a], "equity": m["equity"], "unrealized": m["unrealized"],
                                 "realized_net": acct.realized_net_usd, "realized_gross": acct.realized_gross_usd,
                                 "fees": acct.fees_usd, "trades_closed": acct.trades_closed,
                                 "entries": acct.entries_today, "max_drawdown": acct.max_drawdown_usd,
                                 "position": None if not p else {"product": p.product, "contract": p.contract,
                                                                 "side": p.side, "entry": p.entry_price,
                                                                 "stop": p.stop_loss, "tp": p.take_profit,
                                                                 "status": p.status, "trade_id": p.trade_id},
                                 "pending": [o.order_id for o in acct.pending],
                                 "last_action": (self.history[a][-1] if self.history[a] else None)}
        if extra:
            st.update(extra)
        self.state_log.append(st)
        return st

    # ------------------------------------------------------------------ helpers
    def _rank(self, league: str) -> list[str]:
        marks = self.engines[league].mark_all()
        return sorted(self.leagues[league], key=lambda a: (-marks[a]["equity"], a))

    def _account_view(self, agent: str) -> dict:
        acct = self.accounts[agent]
        lg = self.league_of[agent]
        marks = self.engines[lg].mark_all()[agent]
        p = acct.position
        book = self.books[lg]
        held = [k for k, v in book.reserved.items() if v["agent"] == agent]
        return {"equity_usd": round(marks["equity"], 2), "initial_usd": acct.initial_usd,
                "realized_net_usd": round(acct.realized_net_usd, 2), "fees_usd": round(acct.fees_usd, 2),
                "open_position": None if not p else {
                    "trade_id": p.trade_id, "product": p.product, "contract": p.contract, "side": p.side,
                    "qty": p.qty, "entry_price": p.entry_price, "stop_loss": p.stop_loss, "take_profit": p.take_profit,
                    "unrealized_usd": round(marks["unrealized"], 2), "status": p.status},
                "pending_orders": [{"order_id": o.order_id, "product": o.product, "side": o.side,
                                    "type": o.entry_type, "limit": o.limit_price, "purpose": o.purpose}
                                   for o in acct.pending],
                "entries_used": acct.entries_today,
                "entries_left": max(0, self.cfg["risk"]["max_new_entries_per_day"] - acct.entries_today),
                "daily_loss_limit_usd": self.loss_limit,
                "reservation_held": held[0] if held else None,
                "reservation_right": "REVOKED" if agent in book.banned else "OK"}

    def _competitors(self, agent: str) -> list[dict]:
        lg = self.league_of[agent]
        order = self._rank(lg)
        marks = self.engines[lg].mark_all()
        out = []
        for a in self.leagues[lg]:
            if a == agent:
                continue
            acct = self.accounts[a]
            p = acct.position
            out.append({"agent_id": a, "rank": order.index(a) + 1, "equity_usd": round(marks[a]["equity"], 2),
                        "realized_net_usd": round(acct.realized_net_usd, 2), "trades_closed": acct.trades_closed,
                        "open_position": None if not p else {"product": p.product, "side": p.side},
                        "last_public_action": self.last_public.get(a)})
        return out

    def _reservation_view(self, league: str) -> dict:
        b = self.books[league]
        return {"holders": b.holders, "reserved": {k: v["agent"] for k, v in b.reserved.items()},
                "your_league_priority_is_random_each_round": True}

    # ------------------------------------------------------------------ market advance
    def _advance(self, t0: datetime, t1: datetime):
        if self.mode == "REPLAY":
            events = []
            for root in self.specs:
                if root not in self.market.contracts:
                    continue
                bars = self.market.bars_between(root, t0, t1)
                for r in bars.itertuples(index=False):
                    events.append((r.start_utc, root, {"open": r.open, "high": r.high, "low": r.low, "close": r.close}))
            events.sort(key=lambda x: (x[0], x[1]))
            for ts, root, bar in events:
                t_iso = ts.tz_convert(KST).isoformat(timespec="seconds")
                for e in self.engines.values():
                    e.cancel_expired_entries(t_iso)
                    e.process_bar(root, bar, t_iso)
            end_iso = t1.isoformat(timespec="seconds")
            for e in self.engines.values():
                e.cancel_expired_entries(end_iso)
            return
        # LIVE: poll quotes until t1
        while True:
            now = datetime.now(KST)
            if now >= t1:
                break
            self.stop_check()
            try:
                quotes = self.market.quotes()
                now_iso = datetime.now(KST).isoformat(timespec="seconds")
                for e in self.engines.values():
                    e.cancel_expired_entries(now_iso)
                    for root, q in quotes.items():
                        if q.get("ok"):
                            e.process_quote(root, q["bid"], q["ask"], now_iso)
                if self.mirror:
                    self.mirror.on_quotes(quotes)
                self._state()
            except Exception as ex:   # data failure: no new entries until data recovers (validated per round)
                self._error(None, "MARKET_POLL_FAILED", f"{type(ex).__name__}: {ex}", "retry next poll; entries blocked if stale")
            idle = not any(a.position or a.pending for a in self.accounts.values()) and \
                not (self.mirror and self.mirror.position)
            wait = self.poll * (3 if idle else 1)          # 30 s while nothing is open, 10 s otherwise
            time.sleep(max(0.5, min(wait, (t1 - datetime.now(KST)).total_seconds())))

    # ------------------------------------------------------------------ rounds
    def _decide_league(self, league: str, idx: int, T: datetime, snap: dict):
        round_id = f"R{idx}"
        ts = T.isoformat(timespec="seconds")
        users, levels = {}, {}
        count = getattr(self.gate.p, "count_tokens", None)
        system_txt = ag.trading_system_prompt()
        budget = self.cfg["model"]["num_ctx"] - self.cfg["model"]["decision_max_output_tokens"] - 48
        for a in self.leagues[league]:
            src_gen, text = self.mem_input[a]
            for level in range(3):
                users[a] = ag.build_decision_user(
                    agent=a, league=league, generation=self.gen, round_index=idx, round_time=T.strftime("%H:%M"),
                    decision_ts=ts, cfg=self.cfg, day_loss_limit=self.loss_limit, account_view=self._account_view(a),
                    competitors=self._competitors(a), reservations=self._reservation_view(league),
                    messages=self.boards[league].visible(), own_history=self.history[a], memory_text=text,
                    memory_source_gen=src_gen, snapshot=snap, level=level)
                levels[a] = level
                n = count(system_txt + users[a]) if count else mem.estimate_tokens(system_txt + users[a])
                if n is None or n <= budget:
                    break
            else:
                self._error(a, "PROMPT_OVER_CONTEXT", f"prompt ~{n} tokens > budget {budget} even at level 2",
                            "sent anyway; model may lose the start of the prompt")
            if levels[a]:
                self._error(a, "PROMPT_COMPACTED", f"context level {levels[a]} used to fit {budget} tokens", "bars/messages trimmed; memory intact")
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futs = {a: pool.submit(ag.decide, self.gate, experiment=self.exp, agent=a, generation=self.gen,
                                   round_id=round_id, user=users[a], cfg=self.cfg, decision_ts=ts)
                    for a in self.leagues[league]}
            results = {a: f.result() for a, f in futs.items()}
        # validation (independent per agent) -----------------------------------------
        checked = {}
        for a, r in results.items():
            d = r["decision"]
            self.llm_io.append({"agent": a, "round": round_id, "prompt_sha256": sha256_text(users[a]),
                                "prompt": users[a], "raw_output": r.get("raw"), "errors": r["errors"],
                                "attempts": r["attempts"]})
            for e in r["errors"]:
                self._error(a, "MODEL_OUTPUT", e, "retry" if not r.get("fallback") else "NO_TRADE fallback")
            ok, reasons, intent = validate(d, account=self.accounts[a], snapshot=snap, specs=self.specs, cfg=self.cfg,
                                           now_kst=T, day_loss_limit=self.loss_limit)
            if self.mode == "LIVE" and intent.get("action") in ("LONG", "SHORT") and STOP_FILE.exists():
                ok, reasons = False, reasons + ["STOP_FLAG_NEW_ENTRIES_BLOCKED"]
            rr = d.get("reservation_request")
            if rr and rr not in self.specs:
                m = [k for k, v in snap["products"].items() if v.get("contract") == rr]
                rr = m[0] if m else None
            checked[a] = {"ok": ok, "reasons": reasons, "intent": intent, "reserve": rr}
        # reservation resolution (seeded priority, after all decisions are in) ------------
        reqs = {a: {"entry_product": c["intent"].get("product") if c["ok"] and c["intent"]["action"] in ("LONG", "SHORT") else None,
                    "reserve_product": c["reserve"]} for a, c in checked.items()}
        resolved = self.books[league].resolve(idx, reqs)
        for e in self.books[league].events:
            self.res_log.append({"run_id": self.run_id, "generation": self.gen, "league": league, **e})
        self.books[league].events.clear()
        # execution + logging ---------------------------------------------------------------
        next_times = [kst_dt(self.day, x) for x in self.cfg["session"]["rounds"] if kst_dt(self.day, x) > T]
        expiry = min(next_times + [kst_dt(self.day, self.cfg["session"]["no_new_entry"])]).isoformat(timespec="seconds")
        for a in self.leagues[league]:
            r, c = results[a], checked[a]
            d, intent = r["decision"], c["intent"]
            did = f"DEC-{self.gen:03d}-{a}-{round_id}"
            status, reasons, order_id = ("APPROVED" if c["ok"] else "REJECTED"), list(c["reasons"]), None
            if c["ok"] and intent["action"] in ("LONG", "SHORT"):
                if resolved[a]["entry"] != "GRANTED":
                    status = "REJECTED"
                    reasons.append("PRODUCT_RESERVED_BY_" + str(resolved[a]["entry"]).split(":", 1)[-1])
                else:
                    o = self.engines[league].submit_entry(a, intent, decision_id=did, created_at=ts, expires_at=expiry,
                                                          generation=self.gen)
                    order_id = o.order_id
                    if self.mirror and a == self.mirror.agent:
                        self.mirror.on_entry(intent, did)
            elif c["ok"] and intent["action"] == "CLOSE":
                o = self.engines[league].submit_close(a, decision_id=did, created_at=ts, reason="AGENT_CLOSE",
                                                      generation=self.gen)
                order_id = o.order_id if o else None
                if self.mirror and a == self.mirror.agent:
                    self.mirror.on_close("AGENT_CLOSE", did)
            msg_text, flags = sanitize(d.get("message_to_league"))
            msg_id = None
            if msg_text:
                msg_id = f"MSG-{self.gen:03d}-{league}-{round_id}-{a}"
                m = {"message_id": msg_id, "from": a, "to": "LEAGUE_" + league, "round": idx, "text": msg_text,
                     "flags": flags, "created_at": ts}
                self.boards[league].submit(m)
                if flags:
                    self._error(a, "MESSAGE_POLICY", ",".join(flags), "segments redacted before delivery")
            seen_msgs = [m["message_id"] for m in self.boards[league].visible()]
            rec = {"decision_id": did, "run_id": self.run_id, "generation": self.gen, "league": league,
                   "round": idx, "round_time": T.strftime("%H:%M"), "mode": self.mode,
                   "market_snapshot_id": snap["snapshot_id"], "decision": d, "status": status,
                   "reject_reasons": reasons, "intent": intent, "order_id": order_id,
                   "reservation": resolved[a], "message_id": msg_id, "visible_message_ids": seen_msgs,
                   "cited_message_ids": [x for x in d.get("evidence_ids", []) if x in seen_msgs],
                   "used_memory_ids": d.get("used_memory_ids", []), "memory_source_generation": self.mem_input[a][0],
                   "llm": {k: r.get(k) for k in ("attempts", "errors", "prompt_tokens", "output_tokens", "latency_s", "fallback")}}
            self.alog[a]["decisions"].append(rec)
            self._emit({"category": "DECISION", "type": "DECISION", "agent": a, "decision_id": did,
                        "action": d["action"], "product": d.get("product"), "status": status, "reasons": reasons,
                        "reason_summary": d.get("reason_summary"), "round": idx, "order_id": order_id})
            h = {"decision_id": did, "round": idx, "action": d["action"],
                 "product": intent.get("product") or d.get("product"), "status": status,
                 "reject_reasons": reasons, "order_id": order_id}
            if intent.get("planned_max_loss_usd") is not None:
                h["planned_loss_at_stop_usd"] = intent["planned_max_loss_usd"]
                h["max_trade_loss_usd"] = self.cfg["risk"]["max_trade_loss_usd"]
            self.history[a].append(h)
            self.last_public[a] = {"round": idx, "action": d["action"] if status == "APPROVED" else "NO_TRADE(rejected)",
                                   "product": intent.get("product") if status == "APPROVED" else None}

    def _publish(self, idx: int, T: datetime):
        for lg, board in self.boards.items():
            for m in board.publish_round(T.isoformat(timespec="seconds")):
                for a in self.leagues[lg]:
                    self.alog[a]["conversations"].append({"run_id": self.run_id, "generation": self.gen, "league": lg,
                                                          "delivered_to": a, **m})
                self._emit({"category": "CONVERSATION", "type": "MESSAGE", "agent": m["from"], **m})

    def _llm_ready(self, where: str) -> None:
        """Replay generations abort when the model server is down (no silent all-fallback generations).
        Live sessions continue: decisions fall back to NO_TRADE and positions stay under their stops."""
        h = getattr(self.gate.p, "health", None)
        if h is None:
            return
        for i in range(6):
            if h():
                return
            if i == 0:
                self._error(None, "LLM_UNAVAILABLE", f"model server unreachable before {where}", "retrying for up to 50 s")
            time.sleep(10)
        if self.mode == "REPLAY":
            raise RuntimeError(f"LLM_UNAVAILABLE before {where}: replay generation aborted (rerun after fixing the server)")
        self._error(None, "LLM_UNAVAILABLE", f"still unreachable before {where}", "LIVE: decisions fall back to NO_TRADE")

    def _resume(self) -> int:
        """LIVE restart inside the same session: restore virtual accounts, reservations, history and messages from the
        append-only logs instead of silently resetting. Pending (unfilled) orders are dropped. Returns the last
        completed round index (those rounds are not decided again)."""
        from .accounts import Position
        states = self.state_log.read()
        if not states:
            return 0
        st = states[-1]
        fee = self.cfg["costs"]["commission_usd_per_side"]
        for a, s in (st.get("accounts") or {}).items():
            acct = self.accounts[a]
            acct.realized_gross_usd, acct.fees_usd = float(s["realized_gross"]), float(s["fees"])
            acct.cash_usd = round(acct.initial_usd + acct.realized_gross_usd - acct.fees_usd, 6)
            acct.entries_today, acct.trades_closed = int(s["entries"]), int(s["trades_closed"])
            acct.max_drawdown_usd = float(s.get("max_drawdown") or 0)
            p = s.get("position")
            if p:
                acct.position = Position(p["product"], p["contract"], p["side"], 1, p["entry"], "RESUMED", p["stop"], p.get("tp"),
                                         fee, "RESUMED", p["trade_id"], status=p.get("status") or "OPEN")
        for lg, b in self.books.items():
            r = (st.get("reservations") or {}).get(lg) or {}
            b.holders = dict(r.get("holders") or {})
            b.reserved = {k: dict(v) for k, v in (r.get("reserved") or {}).items()}
            b.unused.update(r.get("unused") or {})
            b.banned = set(r.get("banned") or [])
        for a in self.agents:
            n_ord = n_trd = 0
            for d in self.alog[a]["decisions"].read():
                if d["run_id"] != self.run_id:
                    continue
                self.history[a].append({"decision_id": d["decision_id"], "round": d["round"], "action": d["decision"]["action"],
                                        "product": d["intent"].get("product") or d["decision"].get("product"),
                                        "status": d["status"], "reject_reasons": d["reject_reasons"], "order_id": d["order_id"]})
                self.last_public[a] = {"round": d["round"], "action": d["decision"]["action"] if d["status"] == "APPROVED" else "NO_TRADE(rejected)",
                                       "product": d["intent"].get("product") if d["status"] == "APPROVED" else None}
            for t in self.alog[a]["trades"].read():
                if t.get("run_id") != self.run_id:
                    continue
                for key, val in (("ord", t.get("order_id")), ("trd", t.get("trade_id"))):
                    if val and str(val).rsplit("-", 1)[-1].isdigit():
                        n = int(str(val).rsplit("-", 1)[-1])
                        n_ord, n_trd = (max(n_ord, n), n_trd) if key == "ord" else (n_ord, max(n_trd, n))
                if t.get("type") == "TRADE_CLOSED":
                    self.trades[a].append(t)
            eng = self.engines[self.league_of[a]]
            eng.counters["ord-" + a] = max(n_ord, len(self.history[a]))
            eng.counters["trd-" + a] = n_trd
        seen = set()
        for a in self.agents:
            for m in self.alog[a]["conversations"].read():
                if m["run_id"] == self.run_id and m["message_id"] not in seen:
                    seen.add(m["message_id"])
                    self.boards[m["league"]].published.append({k: m[k] for k in ("message_id", "from", "to", "round", "text",
                                                                                "flags", "created_at", "published_at")})
        done = int(st.get("round_index") or 0)
        self._error(None, "RESUMED", f"restarted inside the session; restored state after round {done}",
                    "virtual accounts/reservations/messages restored from logs; unfilled orders dropped")
        return done

    # ------------------------------------------------------------------ main
    def run(self, *, update_memory: bool = True) -> dict:
        t_start = time.time()
        for a in self.agents:
            self.memories[a].ensure_gen0()
            self.mem_input[a] = self.memories[a].input_for(self.gen)
        self._emit({"category": "LIFECYCLE", "type": "GENERATION_START", "day": self.day,
                    "memory_inputs": {a: f"memory_gen_{g:03d}" for a, (g, _) in self.mem_input.items()},
                    "config_sha16": sha256_text(canonical_json(self.cfg))[:16]})
        sess = self.cfg["session"]
        rounds = [kst_dt(self.day, x) for x in sess["rounds"]]
        prev = rounds[0]
        resumed = self._resume() if self.mode == "LIVE" else 0
        self.phase = "TRADING"
        for idx, T in enumerate(rounds, start=1):
            if idx <= resumed:
                self.round_index, prev = idx, T
                continue
            if self.mode == "LIVE" and datetime.now(KST) > T + timedelta(minutes=10):
                self._error(None, "ROUND_MISSED", f"round {idx} at {T:%H:%M} already passed at start", "skipped, no late decision")
                prev = max(prev, T)
                continue
            self.stop_check()
            self._advance(prev, T)
            self.round_index = idx
            try:
                snap = self.market.snapshot(T, f"g{self.gen:03d}r{idx}")
            except Exception as ex:
                self._error(None, "SNAPSHOT_FAILED", f"{type(ex).__name__}: {ex}", "round skipped; no new entries")
                prev = T
                continue
            self.snapshots.append(snap)
            self.market_log.append({"run_id": self.run_id, "generation": self.gen, "round": idx, **snap})
            self._emit({"category": "MARKET", "type": "SNAPSHOT", "snapshot_id": snap["snapshot_id"], "round": idx,
                        "tradable": {k: v.get("tradable") for k, v in snap["products"].items()},
                        "last": {k: v.get("last") for k, v in snap["products"].items()}})
            self._llm_ready(f"round {idx}")
            for lg in self.leagues:
                try:
                    self._decide_league(lg, idx, T, snap)
                except Exception as ex:
                    self._error(None, "LEAGUE_ROUND_FAILED", f"{lg} {type(ex).__name__}: {ex}\n{traceback.format_exc()[-600:]}",
                                "round skipped for this league; open positions stay under their stops")
            self._publish(idx, T)
            self._state()
            prev = T
        t_nne = kst_dt(self.day, sess["no_new_entry"])
        t_flat = kst_dt(self.day, sess["flatten"])
        t_end = kst_dt(self.day, sess["end"])
        self._advance(prev, t_nne)
        for e in self.engines.values():
            e.cancel_expired_entries(t_nne.isoformat(timespec="seconds"), reason="NO_NEW_ENTRY_TIME")
        self.phase = "NO_NEW_ENTRY"
        self._advance(t_nne, t_flat)
        self.phase = "FLATTEN"
        for lg, e in self.engines.items():
            for a in self.leagues[lg]:
                e.submit_close(a, decision_id=None, created_at=t_flat.isoformat(timespec="seconds"),
                               reason="SESSION_FLATTEN", generation=self.gen)
        if self.mirror:
            self.mirror.flatten("SESSION_FLATTEN")
        self._advance(t_flat, t_end)
        unresolved = {a: self.accounts[a].position.trade_id for a in self.agents if self.accounts[a].position}
        for a, tid in unresolved.items():
            self._error(a, "EXIT_UNRESOLVED", f"{tid} still open at session end (no bar/quote to fill)", "marked EXIT_PENDING")
            self.accounts[a].position.status = "EXIT_PENDING"
        self.phase = "SESSION_CLOSED"
        st = self._state()
        if self.mirror:
            self.mirror.final_reconcile()
        summary = self._summary(st, time.time() - t_start)
        if update_memory:
            self.phase = "MEMORY_UPDATE"
            self._llm_ready("memory update")
            summary["memory"] = self.update_memories()
        self.phase = "DONE"
        summary["llm_calls"] = dict(self.gate.counts)
        write_json(self.run_dir / "summary.json", summary)
        self._emit({"category": "LIFECYCLE", "type": "GENERATION_END", "summary": {k: summary[k] for k in ("leagues",)}})
        self._state()
        return summary

    def _summary(self, st: dict, elapsed: float) -> dict:
        per = {}
        for a in self.agents:
            recs = self.alog[a]["decisions"].read()
            mine = [r for r in recs if r["run_id"] == self.run_id]
            acts = {}
            for r in mine:
                acts[r["decision"]["action"]] = acts.get(r["decision"]["action"], 0) + 1
            s = st["accounts"][a]
            per[a] = {"league": self.league_of[a], "final_equity": s["equity"],
                      "net_pnl": round(s["equity"] - self.cfg["capital"]["initial_usd"], 2),
                      "gross_pnl": round(s["realized_gross"], 2), "fees": round(s["fees"], 2),
                      "trades": len(self.trades[a]), "entries": s["entries"], "max_drawdown": s["max_drawdown"],
                      "decisions": len(mine), "actions": acts,
                      "rejected": sum(1 for r in mine if r["status"] == "REJECTED"),
                      "fallbacks": sum(1 for r in mine if (r.get("llm") or {}).get("fallback")),
                      "format_errors": sum(len((r.get("llm") or {}).get("errors") or []) for r in mine),
                      "messages": sum(1 for r in mine if r.get("message_id")),
                      "used_memory_refs": sum(len(r.get("used_memory_ids") or []) for r in mine),
                      "open_at_end": s["position"] is not None}
        leagues = {}
        for lg, ags in self.leagues.items():
            leagues[lg] = {"net_pnl": round(sum(per[a]["net_pnl"] for a in ags), 2),
                           "gross_pnl": round(sum(per[a]["gross_pnl"] for a in ags), 2),
                           "fees": round(sum(per[a]["fees"] for a in ags), 2),
                           "trades": sum(per[a]["trades"] for a in ags),
                           "ranking": sorted(ags, key=lambda a: -per[a]["final_equity"])}
        return {"run_id": self.run_id, "generation": self.gen, "day": self.day, "mode": self.mode,
                "elapsed_s": round(elapsed, 1), "agents": per, "leagues": leagues,
                "snapshots": [s["snapshot_id"] for s in self.snapshots],
                "memory_inputs": {a: g for a, (g, _) in self.mem_input.items()},
                "errors": sum(len(v) for v in self.errors.values()), "demo": self.mirror.status() if self.mirror else None}

    # ------------------------------------------------------------------ memory
    def _market_summary(self) -> dict:
        out = {}
        if not self.snapshots:
            return out
        first, last = self.snapshots[0], self.snapshots[-1]
        for root in self.specs:
            f, l = first["products"].get(root, {}), last["products"].get(root, {})
            row = {"contract": l.get("contract"), "price_at_first_round": f.get("last"), "price_at_last_round": l.get("last")}
            if self.mode == "REPLAY":
                bars = self.market.bars_between(root, kst_dt(self.day, self.cfg["session"]["start"]),
                                                kst_dt(self.day, self.cfg["session"]["end"]))
                if len(bars):
                    row.update(session_open=float(bars.iloc[0]["open"]), session_close=float(bars.iloc[-1]["close"]),
                               session_high=float(bars["high"].max()), session_low=float(bars["low"].min()))
                    row["session_change_pct"] = round((row["session_close"] / row["session_open"] - 1) * 100, 3)
            out[root] = row
        out["snapshot_ids"] = [s["snapshot_id"] for s in self.snapshots]
        return out

    def known_refs(self) -> tuple[set[str], set[str]]:
        known, future = set(), set()
        for a in self.agents:
            for kind in ("decisions", "trades", "conversations"):
                for r in self.alog[a][kind].read():
                    ids = {r.get(k) for k in ("decision_id", "trade_id", "message_id", "order_id") if r.get(k)}
                    if r.get("market_snapshot_id"):
                        ids.add(r["market_snapshot_id"])
                    (future if (r.get("generation") or 0) > self.gen else known).update(ids)
        for s in self.snapshots:
            known.add(s["snapshot_id"])
        return known, future

    def update_memories(self) -> dict:
        known, future = self.known_refs()
        market_summary = self._market_summary()
        standings = {}
        for lg in self.leagues:
            order = self._rank(lg)
            standings[lg] = [{"agent_id": a, "rank": order.index(a) + 1,
                              "net_pnl_usd": round(self.accounts[a].equity() - self.accounts[a].initial_usd, 2),
                              "trades": self.accounts[a].trades_closed} for a in self.leagues[lg]]
        others = {a: (self.memories[a].path(self.memories[a].latest_gen()).read_text(encoding="utf-8")
                      if self.memories[a].latest_gen() >= 0 else "") for a in self.agents}
        count_fn = getattr(self.gate.p, "count_tokens", None)
        out = {}

        def one(a):
            lg = self.league_of[a]
            prev_gen, prev_text = self.mem_input[a]
            decs = [{"decision_id": r["decision_id"], "round": r["round"], "time": r["round_time"],
                     "snapshot": r["market_snapshot_id"], "action": r["decision"]["action"],
                     "product": r["decision"].get("product"), "stop": r["decision"].get("stop_loss"),
                     "tp": r["decision"].get("take_profit"), "confidence": r["decision"].get("confidence"),
                     "reason_summary": (r["decision"].get("reason_summary") or "")[:200], "status": r["status"],
                     "planned_loss_at_stop_usd": r["intent"].get("planned_max_loss_usd"),
                     "reject_reasons": r["reject_reasons"], "used_memory_ids": r.get("used_memory_ids"),
                     "cited_message_ids": r.get("cited_message_ids")}
                    for r in self.alog[a]["decisions"].read() if r["run_id"] == self.run_id]
            trades = [{k: t.get(k) for k in ("trade_id", "decision_id", "product", "contract", "side", "entry_time",
                                             "entry_price", "exit_time", "exit_price", "exit_reason", "gross_usd",
                                             "fees_usd", "net_usd")} for t in self.trades[a]]
            acct = self.accounts[a]
            conv = [{"message_id": m["message_id"], "from": m["from"], "round": m["round"], "text": m["text"][:180]}
                    for m in self.boards[lg].visible()]
            user = ag.build_memory_user(
                agent=a, generation=self.gen, day=self.day, mode=self.mode, prev_memory=prev_text, prev_gen=prev_gen,
                decisions=decs, trades=trades,
                account={"final_equity_usd": round(acct.equity(), 2), "net_pnl_usd": round(acct.equity() - acct.initial_usd, 2),
                         "gross_pnl_usd": round(acct.realized_gross_usd, 2), "fees_usd": round(acct.fees_usd, 2),
                         "trades": acct.trades_closed, "max_drawdown_usd": acct.max_drawdown_usd},
                market_summary=market_summary, conversation=conv, errors=self.errors[a][:20],
                standings=standings[lg], max_tokens=self.cfg["memory"]["max_tokens"])

            def vfn(text, tokens):
                return mem.validate(text, agent=a, generation=self.gen, known_refs=known, future_refs=future,
                                    other_memories=others, token_count=tokens, max_tokens=self.cfg["memory"]["max_tokens"])
            res = ag.update_memory(self.gate, experiment=self.exp, agent=a, generation=self.gen, user=user,
                                   cfg=self.cfg, validate_fn=vfn, count_fn=count_fn)
            parent_sha = sha256_text(prev_text)
            src_range = {"run_id": self.run_id, "decision_ids": [d["decision_id"] for d in decs],
                         "trade_ids": [t["trade_id"] for t in trades],
                         "message_ids": [m["message_id"] for m in conv]}
            store = self.memories[a]
            if res.get("ok"):
                text = res["text"]
                store.write(self.gen, text, {
                    "created_at": iso(), "parent_generation": prev_gen, "parent_memory_sha256": parent_sha,
                    "model": self.gate.p.model, "prompt_version": self.cfg["prompt_versions"]["memory_update"],
                    "source_log_range": src_range, "token_count": res["validation"]["metrics"]["tokens"],
                    "token_counter": "ollama raw prompt_eval_count" if count_fn else "estimate",
                    "validation_status": "VALID" + ("_WITH_FLAGS" if res["validation"]["flags"] else ""),
                    "validation": {k: res["validation"][k] for k in ("flags", "metrics")},
                    "attempts": res["attempts"], "errors": res["errors"], "mode": self.mode, "market_date": self.day})
                status = "VALID"
            else:
                # keep the last validated memory (copy, never overwrite)
                store.write(self.gen, prev_text, {
                    "created_at": iso(), "parent_generation": prev_gen, "parent_memory_sha256": parent_sha,
                    "model": self.gate.p.model, "prompt_version": self.cfg["prompt_versions"]["memory_update"],
                    "source_log_range": src_range, "token_count": mem.estimate_tokens(prev_text),
                    "validation_status": "FALLBACK_PARENT_KEPT", "attempts": res.get("attempts"),
                    "errors": res.get("errors"), "mode": self.mode, "market_date": self.day})
                self._error(a, "MEMORY_UPDATE_FAILED", "; ".join(res.get("errors") or [])[:300], "parent memory kept")
                status = "FALLBACK_PARENT_KEPT"
            self._emit({"category": "MEMORY", "type": "MEMORY_WRITTEN", "agent": a, "generation": self.gen,
                        "status": status, "inherited_next": store.inherit})
            return a, {"status": status, "attempts": res.get("attempts"), "errors": res.get("errors"),
                       "flags": (res.get("validation") or {}).get("flags"),
                       "tokens": ((res.get("validation") or {}).get("metrics") or {}).get("tokens")}

        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            for a, r in pool.map(one, self.agents):
                out[a] = r
        return out
