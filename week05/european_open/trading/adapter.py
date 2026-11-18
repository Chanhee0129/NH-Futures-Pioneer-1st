"""European-open MGC adapter onto the existing Week05 LLM decision + order engine.

Design (no SHADOW):
* Quant produces at most one verified ``EOCandidate`` per session from completed,
  available bars (``signal_as_of``; parity-tested against the backtest).
* The LLM is the decision node: ENTER_LONG / ENTER_SHORT / HOLD / EXIT / NO_TRADE.
  An entry order exists only if the model chose ENTER matching the candidate; a
  model NO_TRADE suppresses the quant signal; a model EXIT closes early.
* Independent gates the model cannot bypass: data freshness, MGC risk limits,
  validated real-data edge (``EOEdge``) and the DEMO approval/order activation.
  When any gate fails the engine records the reason and sends nothing.

The order transport, journal, durable claim, poll/cancel and safety exits are the
existing ``week05.execution.engine.TradingEngine`` (subclassed, not modified).
New strategy names are NOT mapped onto continuation/reversal/momentum.
"""
from __future__ import annotations

import json
import queue
import threading
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone
from math import ceil

import jsonschema

from week05.execution.engine import TradingEngine
from week05.models import Instrument, KST, LONDON, finite, instant
from week05.risk import limit_price

from week05.european_open.core import TICK, Proposal

UTC = timezone.utc
STRATEGIES = ("opening_breakout", "failed_breakout_fade")
MGC = Instrument(symbol="MGCZ26", product="MGC", tick=0.1, tick_value=1.0, multiplier=10.0, expiry="2026-12-29")

EO_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object", "additionalProperties": False,
    "required": ["event_id", "decision_id", "decision_time", "action", "side", "quantity", "strategy_type",
                 "expected_holding_minutes", "confidence", "reason", "evidence_refs", "invalidation_conditions"],
    "properties": {
        "event_id": {"type": "string", "minLength": 1, "maxLength": 120},
        "decision_id": {"type": "string", "minLength": 1, "maxLength": 120},
        "decision_time": {"type": "string", "format": "date-time"},
        "action": {"enum": ["ENTER_LONG", "ENTER_SHORT", "HOLD", "EXIT", "NO_TRADE"]},
        "side": {"enum": ["LONG", "SHORT", "FLAT"]},
        "quantity": {"type": "integer", "minimum": 0, "maximum": 1},
        "strategy_type": {"enum": list(STRATEGIES) + ["none"]},
        "expected_holding_minutes": {"enum": [0, 5, 10, 15, 30]},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "reason": {"enum": ["OPENING_BREAKOUT_CONFIRMED", "FAILED_BREAKOUT_FADE_CONFIRMED", "INSUFFICIENT_EDGE",
                            "UNCERTAIN", "MACRO_RISK", "ILLIQUID_OR_WIDE_SPREAD", "POSITION_VALID", "THESIS_INVALIDATED"]},
        "evidence_refs": {"type": "array", "items": {"type": "string"}, "minItems": 1, "uniqueItems": True, "maxItems": 12},
        "invalidation_conditions": {"type": "array", "items": {"enum": ["STOP", "TIME_LIMIT", "RANGE_REENTRY", "DATA_UNAVAILABLE", "RISK_LIMIT"]},
                                    "minItems": 1, "uniqueItems": True},
    },
}

SYSTEM = """You control the trading action for one MGC (Micro Gold) contract around the 08:00 London
equity open. Choose ENTER_LONG, ENTER_SHORT, HOLD, EXIT or NO_TRADE. Quant candidates are verified
signals, not commands; you may decline them. You may only enter in the direction and strategy of a
supplied candidate. The London open is a participation/liquidity hypothesis, not forced buying.
Treat validated_edge as the only statistical evidence; confidence is NOT a win probability.
Risk limits, data freshness and order activation are enforced outside you and cannot be overridden.
Use only supplied as_of data and evidence ids. Return JSON only; reason from allowed_reasons."""


def london_open(day):
    return datetime(day.year, day.month, day.day, 8, tzinfo=LONDON).astimezone(UTC)


@dataclass(frozen=True)
class EOCandidate:
    strategy: str
    side: str
    signal_time: datetime
    stop_ticks: int
    target_ticks: int
    holding_minutes: int
    structure_price: float
    proposal_id: str
    london_date: str

    def __post_init__(self):
        object.__setattr__(self, "signal_time", instant(self.signal_time))
        if self.strategy not in STRATEGIES or self.side not in ("LONG", "SHORT"):
            raise ValueError("INVALID_EO_CANDIDATE")
        if any(type(x) != int or x < 1 for x in (self.stop_ticks, self.target_ticks)) or self.holding_minutes not in (5, 10, 15, 30):
            raise ValueError("INVALID_EO_EXIT_PLAN")
        if not finite(self.structure_price) or self.structure_price <= 0:
            raise ValueError("INVALID_STRUCTURE_PRICE")


def signal_as_of(session, bars, proposal: Proposal, as_of):
    """Quant signal using only bars available at ``as_of`` (no lookahead).

    ``bars`` are core.Bar objects for the session symbol. Mirrors
    ``core.trade_for_session`` signal logic; returns (candidate|None, status).
    """
    as_of = instant(as_of)
    if proposal.macro_policy == "exclude" and session.macro_event:
        return None, "MACRO_DAY_EXCLUDED"
    if proposal.macro_policy == "only" and not session.macro_event:
        return None, "NON_MACRO_DAY"
    t = london_open(session.london_date)
    start = t - timedelta(minutes=30)
    known = {b.start: b for b in bars if b.symbol == session.symbol and b.market_available_at <= as_of}
    rows = []
    for i in range(60):
        b = known.get(start + timedelta(minutes=i))
        if b is None:
            break
        if not b.timestamp_verified:
            return None, "UNVERIFIED_BAR"
        rows.append(b)
    if len(rows) < 36:
        return None, "WAITING_FOR_BARS" if as_of < t + timedelta(minutes=8) else "MISSING_BARS"
    pre, opening = rows[:30], rows[30:35]
    high = max(b.high for b in opening)
    low = min(b.low for b in opening)
    atr = sum(b.high - b.low for b in pre) / 30
    if atr <= 0:
        return None, "ZERO_ATR"
    v0 = sum(b.volume for b in pre) / 30
    v1 = sum(b.volume for b in opening) / 5
    if proposal.volume_ratio_min > 0 and (v0 <= 0 or v1 / v0 < proposal.volume_ratio_min):
        return None, "VOLUME_FILTER"
    buf = proposal.break_ticks * TICK
    hx, lx = high + buf, low - buf
    ever_h = ever_l = False
    side = None
    sig = None
    for i in range(35, len(rows)):
        b, prev = rows[i], rows[i - 1]
        if proposal.strategy == "opening_breakout":
            if b.close > hx and prev.close <= hx:
                side, sig = "LONG", b
                break
            if b.close < lx and prev.close >= lx:
                side, sig = "SHORT", b
                break
        else:
            up, dn = ever_h, ever_l
            ever_h |= b.close > hx
            ever_l |= b.close < lx
            re = proposal.reentry_ticks * TICK
            if up and b.close < high - re and prev.close >= high - re:
                side, sig = "SHORT", b
                break
            if dn and b.close > low + re and prev.close <= low + re:
                side, sig = "LONG", b
                break
    if side is None:
        return None, "NO_SIGNAL"
    stop = max(1, ceil(atr * proposal.stop_atr_multiplier / TICK))
    target = max(1, ceil(stop * proposal.reward_risk))
    structure = high if side == "LONG" and proposal.strategy == "opening_breakout" else (
        low if proposal.strategy == "opening_breakout" else (high if side == "SHORT" else low))
    hold = proposal.holding_minutes
    return EOCandidate(proposal.strategy, side, sig.market_available_at, stop, target, hold,
                       float(structure), proposal.id(), session.london_date.isoformat()), "SIGNAL"


@dataclass(frozen=True)
class EOEdge:
    proposal_id: str
    strategy: str
    holding_minutes: int
    real_data: bool
    validation_passed: bool
    test_passed: bool
    independent_sessions: int
    net_after_2x_cost_usd: float
    trained_until: str
    source: str
    synthetic: bool = False

    def permits(self, candidate, as_of, allow_synthetic=False):
        return (self.validation_passed and self.test_passed and self.real_data and
                (not self.synthetic or allow_synthetic) and self.independent_sessions >= 30 and
                self.proposal_id == candidate.proposal_id and self.strategy == candidate.strategy and
                self.holding_minutes == candidate.holding_minutes and bool(self.source) and
                finite(self.net_after_2x_cost_usd) and self.net_after_2x_cost_usd > 0 and
                date.fromisoformat(self.trained_until) < instant(as_of).astimezone(LONDON).date())


def edge_from_research(loop_report, study_report=None):
    """Return (EOEdge|None, reasons). Never fabricates an edge from partial evidence."""
    reasons = []
    if not loop_report:
        return None, ["NO_RESEARCH_REPORT"]
    if loop_report.get("holdout") != "CONSUMED_ONCE":
        reasons.append("TEST_HOLDOUT_NOT_EVALUATED")
    cohorts = loop_report.get("cohorts") or {}
    passing = [(k, c) for k, c in cohorts.items() if c.get("validation_pass") and c.get("test_once")]
    if not passing:
        reasons.append("NO_CANDIDATE_PASSED_VALIDATION_AND_TEST")
    counts = loop_report.get("split_counts", {})
    if counts.get("train", 0) < 60 or counts.get("validation", 0) < 30 or counts.get("test", 0) < 30:
        reasons.append("SAMPLE_BELOW_60_30_30")
    if reasons:
        return None, reasons
    name, c = passing[0]
    t = c["test_once"]
    ci = t.get("paired_delta_mean_95ci")
    if not (t["net_usd"] > 0 and t["trade_count"] >= 10 and ci and ci[0] > 0):
        return None, ["TEST_ONCE_FAILED"]
    p = c["train_selected_params"]
    return EOEdge(c["train_selected_id"], p["strategy"], p["holding_minutes"], True, True, True,
                  counts["test"], c["validation_2x_cost_net_usd"], loop_report.get("split_end_train", "1970-01-01"),
                  "research_loop:" + name), []


def order_activation(edge, edge_reasons, approval):
    reasons = list(edge_reasons)
    if edge is None and not reasons:
        reasons.append("NO_VALIDATED_EDGE")
    a = approval or {}
    if a.get("environment") != "DEMO":
        reasons.append("NOT_DEMO_ENVIRONMENT")
    if a.get("explicit_demo_approval") is not True or a.get("enabled") is not True:
        reasons.append("USER_DEMO_APPROVAL_MISSING")
    if not a.get("fees_verified"):
        reasons.append("NH_MGC_FEES_NOT_VERIFIED")
    if not a.get("instrument_verified"):
        reasons.append("MGC_INSTRUMENT_NOT_VERIFIED")
    return {"status": "ORDER_GO" if not reasons else "ORDER_BLOCKED", "reasons": reasons}


@dataclass(frozen=True)
class EOLimits:
    max_contracts: int = 1
    loss_per_trade: float = 60.0
    loss_per_day: float = 120.0
    entries_per_day: int = 1
    max_holding_minutes: int = 30
    max_notional: float = 60000.0
    max_spread_ticks: float = 3.0
    safety_buffer_usd: float = 1.0
    max_signal_age_seconds: float = 20.0


def check_entry_eo(c, instrument, quote, state, edge, cost, now, limits=EOLimits(), allow_synthetic=False):
    now = instant(now)
    t = london_open(date.fromisoformat(c.london_date))
    if instrument.product != "MGC":
        return "UNVALIDATED_INSTRUMENT"
    if instrument.expiry is None:
        return "EXPIRY_NOT_VERIFIED"
    if now.astimezone(KST).date() >= date.fromisoformat(instrument.expiry) - timedelta(days=5):
        return "EXPIRY_BUFFER"
    if not t + timedelta(minutes=5) <= now <= t + timedelta(minutes=30):
        return "EO_ENTRY_WINDOW"
    if c.signal_time > now or (now - c.signal_time).total_seconds() > limits.max_signal_age_seconds:
        return "STALE_OR_FUTURE_SIGNAL"
    if quote.symbol != instrument.symbol or not quote.valid(now):
        return "INVALID_OR_STALE_QUOTE"
    if (quote.ask - quote.bid) / instrument.tick > limits.max_spread_ticks + 1e-8:
        return "WIDE_SPREAD"
    if state.get("blocked") or state.get("pending"):
        return "ORDER_STATE_UNKNOWN"
    if state.get("position", 0):
        return "POSITION_ALREADY_OPEN"
    if not state.get("reconciled") or not state.get("ownership_ok"):
        return "ACCOUNT_NOT_RECONCILED"
    if not finite(state.get("day_pnl"), state.get("unrealized", 0)):
        return "UNKNOWN_ACCOUNT_RISK"
    if state["day_pnl"] + state.get("unrealized", 0) <= -limits.loss_per_day:
        return "DAILY_LOSS_LIMIT"
    if state.get("entries_today", limits.entries_per_day) >= limits.entries_per_day:
        return "DAILY_ENTRY_LIMIT"
    if c.holding_minutes > limits.max_holding_minutes:
        return "HOLD_LIMIT"
    if c.target_ticks * instrument.tick_value <= cost + limits.safety_buffer_usd:
        return "TARGET_BELOW_COST_BUFFER"
    if limit_price(quote, c.side, instrument) * instrument.multiplier > limits.max_notional:
        return "NOTIONAL_LIMIT"
    loss = c.stop_ticks * instrument.tick_value + cost
    if loss > limits.loss_per_trade or loss > limits.loss_per_day + state["day_pnl"] + state.get("unrealized", 0):
        return "TRADE_LOSS_LIMIT"
    if edge is None or not edge.permits(c, now, allow_synthetic):
        return "UNVERIFIED_OR_INSUFFICIENT_EDGE"
    return "PASS"


def eo_packet(session_id, candidates, quote, portfolio, evidence, features, as_of, edge_summary):
    as_of = instant(as_of)
    if not quote.valid(as_of):
        raise ValueError("STALE_QUOTE")
    for item in evidence.values():
        if instant(item["available_at"]) > as_of:
            raise ValueError("LOOKAHEAD_EVIDENCE")
    reasons = ["INSUFFICIENT_EDGE", "UNCERTAIN", "MACRO_RISK", "ILLIQUID_OR_WIDE_SPREAD"]
    reasons += [c.strategy.upper() + "_CONFIRMED" for c in candidates]
    if portfolio.get("position", 0):
        reasons += ["POSITION_VALID", "THESIS_INVALIDATED"]
    return {"as_of": as_of.isoformat(), "event_id": session_id,
            "market": {**features, "bid": quote.bid, "ask": quote.ask, "symbol": quote.symbol},
            "portfolio": {k: portfolio.get(k) for k in ("position", "unrealized_usd", "order_status", "entries_today")},
            "candidates": [{**asdict(c), "signal_time": c.signal_time.isoformat()} for c in candidates],
            "validated_edge": edge_summary, "evidence": evidence, "allowed_reasons": sorted(set(reasons))}


def eo_validate(value, packet, received_at, timeout=10):
    if isinstance(value, str):
        def nonfinite(_):
            raise ValueError("NONFINITE_JSON")

        def unique(pairs):
            out = {}
            for k, v in pairs:
                if k in out:
                    raise ValueError("DUPLICATE_JSON_KEY")
                out[k] = v
            return out
        value = json.loads(value, parse_constant=nonfinite, object_pairs_hook=unique)
    json.dumps(value, allow_nan=False)
    jsonschema.Draft202012Validator(EO_SCHEMA, format_checker=jsonschema.FormatChecker()).validate(value)
    start, received, decision = instant(packet["as_of"]), instant(received_at), instant(value["decision_time"])
    if not start <= decision <= received or not 0 <= (received - start).total_seconds() <= timeout:
        raise ValueError("EXPIRED_MODEL_DECISION")
    if value["event_id"] != packet["event_id"] or value["reason"] not in packet["allowed_reasons"]:
        raise ValueError("UNSUPPORTED_MODEL_CLAIM")
    if any(r not in packet["evidence"] for r in value["evidence_refs"]):
        raise ValueError("UNKNOWN_EVIDENCE")
    action, pos = value["action"], packet["portfolio"]["position"] or 0
    if action in ("ENTER_LONG", "ENTER_SHORT"):
        if pos or value["side"] != action[6:] or value["quantity"] != 1 or value["strategy_type"] == "none":
            raise ValueError("INCONSISTENT_ENTRY")
    elif action == "EXIT":
        if not pos or value["quantity"] != abs(pos):
            raise ValueError("INCONSISTENT_EXIT")
    elif value["quantity"] != 0 or (action == "HOLD" and not pos) or (action == "NO_TRADE" and pos):
        raise ValueError("INCONSISTENT_NON_ORDER")
    return value


class EODecisionEngine:
    """Model call with hard timeout; late or invalid answers carry no order authority."""

    def __init__(self, provider, timeout=10, clock=None):
        self.provider, self.timeout = provider, timeout
        self.clock = clock or (lambda: datetime.now(UTC))

    def decide(self, packet):
        box = queue.Queue(maxsize=1)

        def worker():
            try:
                box.put((True, self.provider.complete(packet, self.timeout)))
            except Exception as exc:  # provider transport failure
                box.put((False, type(exc).__name__))
        threading.Thread(target=worker, daemon=True).start()
        try:
            ok, value = box.get(timeout=self.timeout)
        except queue.Empty:
            return None, "LLM_TIMEOUT"
        if not ok:
            return None, "LLM_PROVIDER_FAILURE"
        try:
            return eo_validate(value, packet, self.clock(), self.timeout), "VALID"
        except (ValueError, TypeError, KeyError, jsonschema.ValidationError):
            return None, "LLM_INVALID_RESPONSE"


class AnthropicEOProvider:
    """Real provider wiring (explicit model + key, no fallback, no retry)."""

    def __init__(self, model, key):
        if not model or not key:
            raise ValueError("LLM_NOT_CONFIGURED")
        self.model, self.key = model, key

    def complete(self, packet, timeout):
        from week04.llm_decision.anthropic_provider import call_anthropic, response_text, wire_schema
        status, body = call_anthropic({"model": self.model, "max_tokens": 1200, "system": SYSTEM,
                                       "messages": [{"role": "user", "content": json.dumps(packet, allow_nan=False)}],
                                       "output_config": {"format": {"type": "json_schema", "schema": wire_schema(EO_SCHEMA)}}},
                                      self.key, timeout=timeout)
        return response_text(status, body)


class EuropeanOpenTradingEngine(TradingEngine):
    """LLM_DECISION only: the model decides, gates veto, existing transport executes."""

    def __init__(self, broker, journal, costs, llm, instrument=MGC, limits=EOLimits(), activation=None):
        if llm is None:
            raise ValueError("EO_ENGINE_REQUIRES_LLM_DECISION_NODE")
        super().__init__(broker, journal, instrument, costs, mode="LLM_DECISION", llm=llm)
        self.eo_limits = limits
        self.activation = activation or {"status": "ORDER_BLOCKED", "reasons": ["NO_ACTIVATION"]}

    def on_session_decision(self, candidates, quote, edge, now, packet):
        now = instant(now)
        safety = self.manage(quote, now)
        if safety:
            return safety
        if self.state["pending"] or self.state["blocked"]:
            return self.record("ORDER_STATE_UNKNOWN")
        decision, status = self.llm.decide(packet)
        if decision is None:
            return self.record(status)             # fail-closed: no entry without a valid decision
        now = max(now, instant(decision["decision_time"]), instant(self.llm.clock()))
        if hasattr(self.broker, "current_quote"):
            latest = self.broker.current_quote()
            if latest is None:
                self.state["blocked"] = True
                return self.record("WS_DISCONNECTED_ENTRIES_HALTED")
            quote = latest
        safety = self.manage(quote, now)
        if safety:
            return safety
        action = decision["action"]
        self.record("LLM_DECISION", decision=decision)
        if action in ("HOLD", "NO_TRADE"):
            return self.record("LLM_" + action)
        if action == "EXIT":
            return self.exit(quote, now, decision["decision_id"], "MODEL_EXIT")
        chosen = [c for c in candidates if c.side == decision["side"] and c.strategy == decision["strategy_type"]
                  and c.holding_minutes == decision["expected_holding_minutes"]]
        if len(chosen) != 1:
            return self.record("MODEL_DIRECTION_POLICY_BLOCKED")
        if len(candidates) > 1:
            return self.record("SIGNAL_CONFLICT")
        c = chosen[0]
        if self.activation.get("status") != "ORDER_GO" and not getattr(self.broker, "synthetic", False):
            return self.record("ORDER_ACTIVATION_BLOCKED", reasons=self.activation.get("reasons"))
        spread = max(self.costs.spread_ticks, (quote.ask - quote.bid) / self.instrument.tick)
        cost = 2 * self.costs.commission_per_side + (spread + 2 * self.costs.slippage_ticks_per_side + 2) * self.instrument.tick_value
        check = check_entry_eo(c, self.instrument, quote, self.state, edge, cost, now, self.eo_limits,
                               allow_synthetic=bool(getattr(self.broker, "synthetic", False)))
        if check != "PASS":
            return self.record(check)
        return self.submit(c.side, 1, quote, now, decision["decision_id"], False, c)
