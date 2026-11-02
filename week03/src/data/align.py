"""Arrival-time store. Invalid latest observations never fall back to a good quote."""
from collections import Counter, defaultdict
from datetime import timedelta
from ..common import stamp, finite, digest
from ..instruments import trade_symbol

class MarketStore:
    def __init__(self, config):
        self.config = config
        self.history = defaultdict(list)
        self.latest = {}
        self.invalid = {}
        self.seen = set()
        self.quality = Counter()
        self.last_receive = None
        frozen = config.get('_selection')
        self.identity = (frozen['market_id'], frozen['token_id'], frozen['outcome']) if frozen else None

    def ingest(self, event):
        e = dict(event)
        key = (e.get("kind"), e.get("symbol", "POLY"))
        error = None
        try:
            received = stamp(e["received_at"])
            observed = stamp(e.get("observed_at", e["received_at"]))
            identity = e.get("update_id") or e.get("id") or digest(e)
            if identity in self.seen:
                error = "duplicate_update"
            elif self.last_receive and received < self.last_receive:
                error = "receive_timestamp_reversal"
            elif observed > received + timedelta(seconds=self.config["quality"]["clock_skew_seconds"]):
                error = "provider_clock_ahead"
            elif key in self.latest and observed < stamp(self.latest[key].get("observed_at",
                                                                             self.latest[key]["received_at"])):
                error = "provider_timestamp_reversal"
            if e.get("kind") == "probability":
                market = (e.get("market_id"), e.get("token_id"), e.get("outcome"))
                if not all(market) or e.get("outcome") != "Yes":
                    error = error or "invalid_market_identity"
                elif self.identity and market != self.identity:
                    error = error or "market_identity_changed"
                elif not self.identity:
                    self.identity = market
            self.seen.add(identity)
            self.last_receive = max(received, self.last_receive or received)
            e["received_at"], e["observed_at"] = received.isoformat(), observed.isoformat()
            if e.get("kind") not in {"probability", "bar", "quote"}:
                error = error or "unknown_event_type"
        except (ValueError, KeyError, TypeError):
            error = "invalid_timestamp_or_schema"
        if error:
            self.invalid[key] = error
            self.quality[error] += 1
            return error
        self.latest[key] = e
        self.invalid.pop(key, None)
        self.history[key].append(e)
        self.quality["accepted"] += 1
        return None

    def asof(self, key, target, *, decision, tolerance, time_field="received_at"):
        target, decision = stamp(target), stamp(decision)
        eligible = [e for e in self.history[key]
                    if stamp(e["received_at"]) <= decision and stamp(e[time_field]) <= target]
        if not eligible:
            return None
        best = max(eligible, key=lambda e: stamp(e[time_field]))
        return best if (target - stamp(best[time_field])).total_seconds() <= tolerance else None

    def probability_valid(self, e, now):
        if not e:
            return "probability_missing"
        if e.get('data_kind') == 'REAL' and not self.config.get('_selection'):
            return 'real_market_not_frozen'
        if e.get('data_kind') == 'REAL' and e.get('provider_timestamp_present') is not True:
            return 'provider_timestamp_unverified'
        if e.get("active") is not True or e.get("closed") is not False or e.get("accepting_orders") is not True:
            return "probability_market_inactive"
        bid, ask = e.get("bid"), e.get("ask")
        if not finite(bid) or not finite(ask) or not 0 < bid <= ask < 1:
            return "invalid_probability_book"
        if ask-bid > self.config["quality"]["probability_max_spread"]:
            return "probability_spread"
        age = (stamp(now)-stamp(e["received_at"])).total_seconds()
        provider_age = (stamp(now)-stamp(e["observed_at"])).total_seconds()
        if age < 0 or max(age, provider_age) > self.config["quality"]["probability_max_age_seconds"]:
            return "stale_probability"
        return None

    def shock(self, now):
        key = ("probability", "POLY")
        if key in self.invalid:
            return None, self.invalid[key]
        current = self.latest.get(key)
        reason = self.probability_valid(current, now)
        if reason:
            return None, reason
        # t is the decision's available-time clock, not a backdated provider timestamp.
        target = stamp(now)-timedelta(seconds=self.config["research"]["shock_seconds"])
        previous = self.asof(key, target, decision=now,
                             tolerance=self.config["research"]["shock_asof_tolerance_seconds"])
        if previous is None:
            return None, "probability_history_missing"
        reason = self.probability_valid(previous, previous["received_at"])
        if reason:
            return None, "historical_"+reason
        return ((current["bid"]+current["ask"])-(previous["bid"]+previous["ask"]))/2, None

    def bars(self, symbol, now):
        return [e for e in self.history[("bar", symbol)]
                if e.get("complete") is True and e.get("timestamp_semantics_verified") is True
                and stamp(e["end"]) <= stamp(e["received_at"]) <= stamp(now)]

    def quote_reason(self, e, now, symbol=None):
        symbol = symbol or trade_symbol(self.config)
        if not e or e.get("symbol") != symbol:
            return "quote_missing_or_wrong_symbol"
        if ("quote", symbol) in self.invalid:
            return self.invalid[("quote", symbol)]
        if e.get("session_open") is not True:
            return "broker_session_not_open"
        bid, ask = e.get("bid"), e.get("ask")
        if not finite(bid) or not finite(ask) or not 0 < bid <= ask:
            return "invalid_futures_book"
        tick = self.config["instruments"][symbol]["tick"]
        if any(abs(x/tick-round(x/tick)) > 1e-7 for x in (bid, ask)):
            return "off_tick_quote"
        if ask-bid > tick*self.config["quality"]["quote_max_spread_ticks"]:
            return "futures_spread"
        ages = [(stamp(now)-stamp(e[k])).total_seconds() for k in ("received_at","observed_at")]
        if min(ages) < -self.config["quality"]["clock_skew_seconds"] or max(ages) > self.config["quality"]["quote_max_age_seconds"]:
            return "stale_futures_quote"
        return None
