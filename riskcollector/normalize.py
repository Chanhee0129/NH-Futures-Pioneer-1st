"""Source-preserving NH observations, frozen inputs and shadow opportunities."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from .store import instant, timestamp, stable_id, digest

KST = timezone(timedelta(hours=9))


def number(value, *, positive=False):
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not d.is_finite() or (positive and d <= 0):
        return None
    return str(d)


def market_time(day, clock):
    text = str(clock)
    if len(text) not in (6, 9) or not text.isdigit():
        return None
    try:
        d = datetime.strptime(day + text[:6], "%Y%m%d%H%M%S").replace(tzinfo=KST)
        if len(text) == 9:
            d = d.replace(microsecond=int(text[6:]) * 1000)
        return timestamp(d.isoformat())
    except ValueError:
        return None


def ingest_bars(store, symbol, rows, raw_id, *, available_at=None, capture_mode="legacy_import"):
    ids = []
    for row in rows:
        day = str(row.get("date", row.get("occurs1_ref_dt", "")))
        start = market_time(day, row.get("time", row.get("occurs1_exch_tm", "")))
        prices = {k: number(row.get(k, row.get("occurs1_" + k + "_pric")), positive=True)
                  for k in ("open", "high", "low", "close")}
        volume = number(row.get("volume", row.get("occurs1_cum_trd_qty")))
        logical = {"symbol": symbol, "day": day, "interval_start": start, **prices, "volume": volume}
        end = timestamp((instant(start) + timedelta(minutes=1)).isoformat()) if start else None
        completion_observation = bool(available_at and end and instant(available_at) >= instant(end))
        bid = (stable_id("bar", logical, "prospective", completion_observation)
               if capture_mode == "prospective" else stable_id("bar", logical))
        if store.get(bid):
            ids.append(bid)
            continue
        flags = ["bar_timestamp_semantics_unverified", "volume_semantics_unverified"]
        if not start or any(v is None for v in prices.values()):
            flags.append("invalid")
        elif not (Decimal(prices["low"]) <= min(Decimal(prices["open"]), Decimal(prices["close"]))
                  <= max(Decimal(prices["open"]), Decimal(prices["close"])) <= Decimal(prices["high"])):
            flags.append("invalid_ohlc")
        if available_at and end and instant(end) > instant(available_at):
            flags.append("incomplete_bar")
        payload = {**logical, "assumed_interval_end": end, "raw_id": raw_id,
                   "is_final": None, "observed_after_assumed_end": completion_observation,
                   "finality_basis": "not_verified", "quality_flags": flags}
        ids.append(store.put("bar", payload, record_id=bid, refs=[(raw_id, "source")],
                             available_at=available_at, capture_mode=capture_mode))
    return ids


def ingest_quote(store, symbol, body, raw_id, received_at, day, *, capture_mode="prospective"):
    levels = []
    for index, row in enumerate(body.get("Occurs1", []) if isinstance(body, dict) else []):
        if not isinstance(row, dict):
            continue
        levels.append({"level": index + 1,
            "bid": number(row.get("occurs1_bid_best_pric"), positive=True),
            "ask": number(row.get("occurs1_ask_best_pric"), positive=True),
            "bid_quantity": number(row.get("occurs1_bid_qty")),
            "ask_quantity": number(row.get("occurs1_ask_qty"))})
    first = levels[0] if levels else {}
    flags = []
    if not first.get("bid") or not first.get("ask") or Decimal(first["bid"]) >= Decimal(first["ask"]):
        flags.append("invalid_book")
    event_time = market_time(day, body.get("qt_tm", ""))
    if event_time is None:
        flags.append("unknown_market_time")
    elif received_at:
        age = (instant(received_at) - instant(event_time)).total_seconds()
        if age < -2:
            flags.append("future_market_time")
        elif age > 30:
            flags.append("stale")
    if body.get("sym") and body["sym"] != symbol:
        flags.append("symbol_mismatch")
    payload = {"symbol": symbol, "day": day, "event_time": event_time,
               "received_at": received_at, "levels": levels, "raw_id": raw_id,
               "last_price": number(body.get("last_pric"), positive=True),
               "market_time_basis": "provider_qt_tm_assumed_KST_same_trading_day",
               "quality_flags": flags}
    return store.put("quote", payload, record_id=stable_id("quote", raw_id),
                     refs=[(raw_id, "source")], capture_mode=capture_mode,
                     available_at=store.clock() if capture_mode == "prospective" else None)


def freeze_snapshot(store, refs, *, market_event_cutoff=None, missing_items=(), profile="context",
                    snapshot_id=None):
    cutoff = store.clock()
    included, excluded = [], []
    for rid in dict.fromkeys(refs):
        r = store.get(rid)
        if not r:
            raise ValueError("Missing snapshot input: " + rid)
        reason = None
        if r["capture_mode"] != "prospective" or not r["available_at"]:
            reason = "not_prospectively_available"
        elif instant(r["available_at"]) > instant(cutoff):
            reason = "future_availability"
        elif r["kind"] == "bar" and "incomplete_bar" in r["payload"].get("quality_flags", []):
            reason = "observed_while_bar_was_incomplete"
        elif r["kind"] == "quote" and set(r["payload"].get("quality_flags", [])) & {"future_market_time", "symbol_mismatch", "invalid_book"}:
            reason = "invalid_quote_or_source_clock"
        elif r["kind"] == "bar" and market_event_cutoff and (
            not r["payload"].get("assumed_interval_end") or
            instant(r["payload"]["assumed_interval_end"]) > instant(market_event_cutoff)):
            reason = "outside_completed_bar_window"
        if reason:
            excluded.append({"id": rid, "reason": reason})
        else:
            included.append(rid)
    inputs = [{"id": rid, "kind": store.get(rid)["kind"], "hash": store.get(rid)["payload_hash"]}
              for rid in included]
    payload = {"input_cutoff": cutoff, "market_event_cutoff": market_event_cutoff,
               "inputs": inputs, "excluded": excluded, "missing_items": list(missing_items),
               "profile": profile, "selection_policy_version": "explicit_inputs_v1",
               "input_hash": digest(inputs)}
    return store.put("snapshot", payload, record_id=snapshot_id,
                     refs=[(rid, "input") for rid in included])


def create_opportunity(store, symbol, signal, schedule, snapshot_id, *, source_id,
                       quantity=1, strategy="legacy_momentum_baseline", relation_id=None):
    oid = stable_id("opportunity", source_id, symbol, schedule["entry"], strategy)
    if store.get(oid):
        return oid
    payload = {"symbol": symbol, "signal": signal, "schedule": schedule,
               "experiment_id": store.state("active_experiment"),
               "planned_entry": timestamp(schedule["entry"]), "planned_exit": timestamp(schedule["exit"]),
               "snapshot_id": snapshot_id, "strategy_version": strategy + "_v1", "relation_id": relation_id,
               "quantity": quantity, "horizons_minutes": [1, 5, 15, 30, 60],
               "generated_at": store.clock(), "decision_deadline": timestamp(schedule.get("ready_by", schedule["entry"])),
               "source_id": source_id, "decision_mode": "shadow",
               "send_orders": False, "risk_budget_krw": None, "risk_budget_status": "not_configured"}
    for item in store.get(snapshot_id)["payload"]["inputs"]:
        row = store.get(item["id"])
        if row["kind"] == "instrument" and row["payload"].get("symbol") == symbol:
            payload["price_multiplier"] = number(row["payload"].get("price_multiplier"), positive=True)
            payload["instrument_version_id"] = row["id"]
    store.put("opportunity", payload, record_id=oid, refs=[(snapshot_id, "snapshot"), (source_id, "source"),
        (relation_id, "relation"), (payload["experiment_id"], "experiment")])
    direction = signal.get("direction", "NO_TRADE")
    store.put("decision", {"opportunity_id": oid, "policy": "baseline",
        "action": "allow" if direction in ("BUY", "SELL") else "abstain", "direction": direction,
        "decided_at": store.clock(), "quantity": quantity if direction != "NO_TRADE" else 0,
        "order_authority": False}, record_id=stable_id("decision", oid, "baseline"), refs=[(oid, "opportunity")])
    from .policies import record_rules
    record_rules(store, oid)
    job = {"scope": "context", "opportunity_id": oid, "snapshot_id": snapshot_id,
           "decision_deadline": payload["decision_deadline"], "prompt_version": "nh_context_v1"}
    store.put("llm_job", job, record_id=stable_id("llm_job", oid, "context"),
              refs=[(oid, "opportunity"), (snapshot_id, "snapshot")])
    return oid
