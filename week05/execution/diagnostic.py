"""BROKER_DIAGNOSTIC_ORDER: one labelled M6B entry/exit cycle on the NH overseas DEMO server.

Technical end-to-end check of NH order submission -> acknowledgement -> fill -> exit ->
account reconciliation. It is NOT an LLM or strategy trade and is never reported as one.

Safety kept: DEMO host + research write guard (M6B only), expiry buffer, fresh quote and
max spread, flat reconciled account with no foreign orders, NH orderable-quantity check
(inside NHBroker.submit), one claimed decision id per day (journal), stop 10 ticks, KST
entry cutoff 17:30, marketable limit with 1 protection tick, unfilled orders cancelled once.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from week05.models import Candidate, KST, instant
from week05.risk import Limits

LABEL = "BROKER_DIAGNOSTIC_ORDER"


@dataclass
class DiagnosticCycle:
    engine: object
    instrument: object
    hold_seconds: float = 30
    stop_ticks: int = 10
    limits: Limits = field(default_factory=Limits)
    phase: str = "await_quote"
    decision_id: str = ""
    events: list = field(default_factory=list)
    times: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.decision_id:
            self.decision_id = f"{LABEL}-{datetime.now(KST):%Y%m%d}-1"

    def log(self, kind, now, **data):
        self.events.append({"at": instant(now).isoformat(), "kind": kind, **data})
        self.engine.record(kind, label=LABEL, **data)
        return kind

    def precheck(self, quote, now):
        now = instant(now); local = now.astimezone(KST); st = self.engine.state
        if self.instrument.product != "M6B":
            return "UNVALIDATED_INSTRUMENT_RISK"
        if not self.instrument.expiry or local.date() >= date.fromisoformat(self.instrument.expiry) - timedelta(days=2):
            return "EXPIRY_BUFFER"
        if local.time().replace(tzinfo=None) >= time(17, 30):
            return "ENTRY_CUTOFF"
        if quote is None or quote.symbol != self.instrument.symbol or not quote.valid(now):
            return "INVALID_OR_STALE_QUOTE"
        if (quote.ask - quote.bid) / self.instrument.tick > self.limits.max_spread_ticks + 1e-8:
            return "WIDE_SPREAD"
        if st.get("blocked") or st.get("pending"):
            return "ORDER_STATE_UNKNOWN"
        if st.get("position", 0):
            return "POSITION_ALREADY_OPEN"
        if not st.get("reconciled") or not st.get("ownership_ok"):
            return "ACCOUNT_NOT_RECONCILED"
        return "PASS"

    def step(self, quote, now):
        """Advance one tick. Returns the current phase."""
        now = instant(now); e = self.engine; st = e.state
        if self.phase == "await_quote":
            check = self.precheck(quote, now)
            if check != "PASS":
                if check in ("ENTRY_CUTOFF", "EXPIRY_BUFFER", "UNVALIDATED_INSTRUMENT_RISK",
                             "POSITION_ALREADY_OPEN", "ORDER_STATE_UNKNOWN", "ACCOUNT_NOT_RECONCILED"):
                    self.log("DIAGNOSTIC_BLOCKED", now, reason=check)
                    self.phase = "blocked"
                return self.phase
            c = Candidate("momentum", "LONG", now, self.stop_ticks, 2 * self.stop_ticks, 5, (quote.bid + quote.ask) / 2)
            self.log("DIAGNOSTIC_ENTRY_REQUEST", now, side="LONG", quantity=1, bid=quote.bid, ask=quote.ask)
            self.times["entry_request"] = now
            status = e.submit("LONG", 1, quote, now, self.decision_id, False, c)
            self.times["entry_ack"] = datetime.now(timezone.utc)
            self.log("DIAGNOSTIC_ENTRY_SUBMIT_RESULT", now, status=status,
                     server_order=(st.get("pending") or {}).get("server_id"))
            self.phase = "entry_pending" if status == "ORDER_ACKNOWLEDGED_NOT_FILLED" else "done_no_entry"
            return self.phase
        if self.phase == "entry_pending":
            e.poll(now)
            if st.get("blocked"):
                self.phase = "halted"
            elif not st.get("pending"):
                if st.get("position") == 1:
                    self.times["entry_fill"] = now
                    self.log("DIAGNOSTIC_ENTRY_FILLED", now, price=st.get("entry_price"))
                    self.phase = "holding"
                else:
                    self.log("DIAGNOSTIC_ENTRY_NOT_FILLED", now)
                    self.phase = "done_no_entry"
            return self.phase
        if self.phase == "holding":
            safety = e.manage(quote, now) if quote is not None else None
            if safety:
                self.times["exit_request"] = now
                self.log("DIAGNOSTIC_SAFETY_EXIT", now, status=safety)
                self.phase = "exit_pending"
            elif now - self.times["entry_fill"] >= timedelta(seconds=self.hold_seconds):
                self.times["exit_request"] = now
                status = e.exit(quote, now, self.decision_id + "-exit", "DIAGNOSTIC_EXIT")
                self.log("DIAGNOSTIC_EXIT_SUBMIT_RESULT", now, status=status,
                         server_order=(st.get("pending") or {}).get("server_id"))
                self.phase = "exit_pending" if st.get("pending") else ("halted" if st.get("blocked") else "holding")
            return self.phase
        if self.phase == "exit_pending":
            e.poll(now)
            if st.get("blocked"):
                self.phase = "halted"
            elif not st.get("pending"):
                if st.get("position") == 0:
                    self.times["exit_fill"] = now
                    self.log("DIAGNOSTIC_EXIT_FILLED", now, day_pnl_assumed_fees=st.get("day_pnl"))
                    self.phase = "flat"
                else:
                    self.phase = "holding"   # exit not filled; manage/exit again next tick
            return self.phase
        if self.phase == "flat":
            status = e.reconcile(now)
            self.log("DIAGNOSTIC_FINAL_RECONCILE", now, status=status, position=st.get("position"))
            self.phase = "done" if status == "ACCOUNT_RECONCILED" and st.get("position") == 0 else "halted"
        return self.phase
