"""저장된 진입 기록 복원과 기존 포지션용 호가 공급. 외부 호출·주문은 수행하지 않는다."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, time
import json
import math
from pathlib import Path

from .engine import OpportunityEngine
from .models import EngineConfig, KST, PairSnapshot, parse_time
from .streaming import normalize_message


def _records(path):
    try:
        with Path(path).open(encoding="utf-8-sig") as handle:
            for line in handle:
                if line.strip():
                    value = json.loads(line)
                    if not isinstance(value, dict):
                        raise ValueError()
                    yield value
    except (OSError, ValueError, TypeError, UnicodeError):
        raise ValueError("resume_record_unreadable") from None


def _count(value):
    if type(value) is not int or value < 0:
        raise ValueError("resume_invalid_order_quantity")
    return value


def _validate_context(config, candidate, state, opened_at, now):
    cid = candidate.get("candidate_id")
    if not isinstance(cid, str) or not cid or cid != state.get("candidate_id"):
        raise ValueError("resume_candidate_mismatch")
    created = parse_time(candidate["created_at"])
    reviewed = parse_time(candidate["reviewed_at"])
    decision = candidate["llm_decision"]
    expires = min(parse_time(candidate["expires_at"]), parse_time(decision["valid_until"]))
    if (created.date() != now.date() or candidate["model"]["session_day"] != now.date().isoformat()
            or not created <= reviewed < expires or not reviewed <= opened_at <= now):
        raise ValueError("resume_session_or_time_mismatch")
    if (decision.get("decision") != "ENTER" or decision.get("candidate_id") != cid
            or decision.get("synthetic") is not False
            or any(not isinstance(decision.get(key), str) or not decision[key].strip()
                   for key in ("decision_id", "model_version"))):
        raise ValueError("resume_valid_approval_required")
    if candidate.get("data_kind") != "live_market" or candidate.get("source") != "NH_DOMESTIC_DEMO_WS":
        raise ValueError("resume_live_market_required")
    snapshot = PairSnapshot.from_dict(candidate["snapshot"])
    if snapshot.data_kind != "live_market" or snapshot.source != "NH_DOMESTIC_DEMO_WS":
        raise ValueError("resume_live_market_required")
    direction = candidate["direction"]
    sides = {"SHORT_SPREAD": ("SELL", "BUY"), "LONG_SPREAD": ("BUY", "SELL")}.get(direction)
    legs, orders = candidate["legs"], state["orders"]
    if sides is None or len(legs) != 2 or len(orders) != 2:
        raise ValueError("resume_open_position_only")
    if (_count(state["orders_sent"]) != 2 or _count(state["order_attempts"]) != 2
            or _count(state["cancel_attempts"]) != 0):
        raise ValueError("resume_open_position_only")
    order_ids = set()
    for leg, instrument, quote, side in zip(legs, (config.stock, config.index),
                                            (snapshot.stock, snapshot.index), sides):
        quantity = _count(leg["quantity"])
        if (not 1 <= quantity <= instrument.max_contracts or leg.get("symbol") != instrument.symbol
                or quote.symbol != instrument.symbol or leg.get("side") != side
                or leg.get("multiplier") != instrument.multiplier
                or leg.get("contract_month") != instrument.contract_month
                or leg.get("expiry_date") != instrument.expiry_date):
            raise ValueError("resume_contract_or_quantity_mismatch")
        matching = [order for order in orders if order.get("symbol") == instrument.symbol]
        if len(matching) != 1:
            raise ValueError("resume_order_identity_mismatch")
        order = matching[0]
        identifier = order.get("id")
        if (not isinstance(identifier, str) or not identifier or identifier in order_ids
                or order.get("scope") != "entry" or order.get("side") != side
                or _count(order["quantity"]) != quantity or _count(order["filled"]) != quantity
                or _count(order["remaining"]) != 0 or _count(order["cancelled"]) != 0
                or order.get("observed") is not True or order.get("cancel_sent") is not False):
            raise ValueError("resume_full_entry_required")
        order_ids.add(identifier)
    frozen = candidate["frozen_spread"]
    for key in ("beta", "reference_naver", "reference_index", "std", "mean",
                "target_cash_spread", "stop_cash_spread"):
        value = frozen[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("resume_invalid_exit_plan")
        if key in {"beta", "reference_naver", "reference_index", "std"} and value <= 0:
            raise ValueError("resume_invalid_exit_plan")
    target, stop = frozen["target_cash_spread"], frozen["stop_cash_spread"]
    if (target >= stop) if direction == "SHORT_SPREAD" else (target <= stop):
        raise ValueError("resume_invalid_exit_plan")
    plan = candidate["risk_plan"]
    flatten = datetime.combine(created.date(), time.fromisoformat(config.flatten_time), created.tzinfo)
    if (plan["max_holding_seconds"] != config.max_holding_seconds
            or parse_time(plan["flatten_at"]) != flatten):
        raise ValueError("resume_exit_plan_mismatch")


def load_resume_context(base, *, source_directory=None, now=None):
    """최근 미종결 거래의 원래 승인·청산 계획을 읽는다. 계좌 조회나 기록 변경은 없다."""
    at = parse_time(now or datetime.now(KST))
    base = Path(base)
    journal = base / "results" / "domestic_demo_execution_state.jsonl"
    rows = list(_records(journal))
    state = None
    for row in rows:
        phase, cid = row.get("phase"), row.get("candidate_id")
        # 생성자가 덧붙인 빈 시작/종료 행은 원래 거래 상태를 대체하지 않는다.
        if not cid and row.get("event") in {"executor_started", "executor_closed"}:
            continue
        if phase in {"IDLE", "CLOSED"}:
            state = None
        elif isinstance(cid, str) and cid:
            state = row
    if state is None or state.get("phase") not in {"OPEN", "RECOVERY_REQUIRED"}:
        raise ValueError("resume_open_position_not_found")
    if state["phase"] == "RECOVERY_REQUIRED" and state.get("reason") not in {
            "account_reconciliation_failed", "unfinished_previous_execution"}:
        raise ValueError("resume_unknown_execution_outcome")
    cid = state["candidate_id"]
    opened = [parse_time(row["at"]) for row in rows
              if row.get("candidate_id") == cid and row.get("event") == "state_changed"
              and row.get("phase") == "OPEN" and row.get("reason") == "both_legs_filled"]
    if len(opened) != 1:
        raise ValueError("resume_original_open_time_missing")
    paths = ([Path(source_directory)] if source_directory is not None else
             sorted((base / "results").glob("approved_pipeline_demo_*"),
                    key=lambda path: path.stat().st_mtime, reverse=True))
    for directory in paths:
        candidate_file = directory / "reviewed_candidates.jsonl"
        if not candidate_file.is_file():
            continue
        matches = [row for row in _records(candidate_file) if row.get("candidate_id") == cid]
        if not matches:
            continue
        if len(matches) != 1:
            raise ValueError("resume_candidate_ambiguous")
        try:
            config = EngineConfig.from_dict(json.loads((directory / "runtime_config.json").read_text(
                encoding="utf-8-sig")))
            candidate = matches[0]
            _validate_context(config, candidate, state, opened[0], at)
        except (KeyError, TypeError, OSError, ValueError, OverflowError, AttributeError) as exc:
            code = str(exc)
            if isinstance(exc, ValueError) and code.startswith("resume_"):
                raise
            raise ValueError("resume_context_invalid") from None
        return {"config": config, "candidate": deepcopy(candidate), "state": deepcopy(state),
                "opened_at": opened[0], "source_directory": directory, "journal_path": journal}
    raise ValueError("resume_reviewed_candidate_not_found")


class PositionQuoteMonitor:
    """기존 완료 봉은 보존하고 현재 두 종목 호가만 공급한다. 진입 후보는 만들지 않는다."""
    def __init__(self, config, candidate_snapshot):
        self.config = config
        self.original = (candidate_snapshot if isinstance(candidate_snapshot, PairSnapshot)
                         else PairSnapshot.from_dict(candidate_snapshot))
        self.symbols = (config.stock.symbol, config.index.symbol)
        if ((self.original.stock.symbol, self.original.index.symbol) != self.symbols
                or self.original.data_kind != "live_market"
                or self.original.source != "NH_DOMESTIC_DEMO_WS"):
            raise ValueError("resume_snapshot_contract_mismatch")
        self._engine = OpportunityEngine(config)
        self._quotes = {}
        self._clock = None
        self.last_problem = "waiting_for_both_quotes"

    def feed(self, message, received_at):
        try:
            now = parse_time(received_at)
            if self._clock is not None and now < self._clock:
                raise ValueError("stream_clock_reversed")
            self._clock = now
            if now.date() != self.original.observed_at.date():
                raise ValueError("stream_session_changed")
            # 포지션 청산에는 호가만 사용한다. 체결 봉 집계·베타·Z 계산을 시작하지 않는다.
            header = message.get("header") if isinstance(message, dict) else None
            if isinstance(header, dict) and header.get("action_code") == "KA":
                return None
            event = normalize_message(message, now, self.symbols)
            if event is None or event["kind"] != "quote":
                return None
            previous = self._quotes.get(event["symbol"])
            if previous and event["event_time"] < previous["event_time"]:
                if (previous["event_time"] - event["event_time"]).total_seconds() <= 2:
                    return None
                raise ValueError("quote_time_reversed")
            self._quotes[event["symbol"]] = event
            if not all(symbol in self._quotes for symbol in self.symbols):
                return None
            legs = []
            for original in (self.original.stock, self.original.index):
                quote = self._quotes[original.symbol]
                legs.append(replace(original, bid=quote["bid"], ask=quote["ask"],
                                    bid_qty=quote["bid_qty"], ask_qty=quote["ask_qty"],
                                    quote_time=quote["effective_time"]))
            row = replace(self.original, observed_at=now, naver=legs[0], index=legs[1])
            self.last_problem = self._engine._quote_problem(row, now)
            return row if self.last_problem is None else None
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            self._quotes.clear()
            code = str(exc)
            allowed = {"invalid_message_object", "invalid_message_header", "invalid_message_body",
                       "stream_symbol_mismatch", "invalid_exchange_time", "future_stream_message",
                       "delayed_stream_message", "outside_domestic_demo_session", "invalid_best_bid",
                       "invalid_best_ask", "invalid_bid_depth", "invalid_ask_depth", "crossed_or_locked_quote",
                       "stream_clock_reversed", "stream_session_changed", "quote_time_reversed"}
            self.last_problem = code if code in allowed else "invalid_position_quote"
            raise ValueError(self.last_problem) from None
