"""Multimarket arrival-time alignment, separate from legacy oil features."""
from collections import defaultdict
from datetime import timedelta
import math
from ..common import stamp, iso, digest, finite
from ..data.align import MarketStore
from ..data.political_events import IDENTITY

DATA_KINDS = {"REAL_VERIFIED", "HISTORICAL_RESEARCH", "SYNTHETIC"}


def logit(p, epsilon=1e-6):
    if not finite(p) or not 0 <= p <= 1:
        raise ValueError("invalid_probability")
    v = min(1-epsilon, max(epsilon, p))
    return math.log(v/(1-v))


class PoliticalStore(MarketStore):
    """Invalid updates are retained on the availability timeline, not skipped."""
    def __init__(self, config):
        super().__init__(config)
        self.streams = defaultdict(list)
        self.political_seen = set()
        self.provenance = None

    def ingest(self, event):
        e = dict(event)
        if e.get("kind") == "quote":
            if e.get("data_kind") not in DATA_KINDS or (self.provenance and e["data_kind"] != self.provenance):
                self.invalid[("quote", "MCL")] = "mixed_data_provenance"
                return "mixed_data_provenance"
            if stamp(e["observed_at"]) > stamp(e["received_at"]):
                self.invalid[("quote", "MCL")] = "provider_receive_reversal"
                return "provider_receive_reversal"
            if e["data_kind"] == "REAL_VERIFIED" and (e.get("source") != "NH_DEMO_bid-price" or e.get("nh_symbol") != "MCLZ26"):
                self.invalid[("quote", "MCL")] = "quote_provenance_unverified"
                return "quote_provenance_unverified"
            self.provenance = e["data_kind"]
            return super().ingest(e)
        if e.get("kind") != "probability":
            return "unsupported_political_event"
        role = e.get("role")
        if role not in ("senate", "house", "placebo"):
            return "unknown_political_role"
        reason = None
        try:
            received, observed = stamp(e["received_at"]), stamp(e["observed_at"])
            e.update(received_at=iso(received), observed_at=iso(observed))
            ident = (role, e.get("update_id") or digest(e))
            if ident in self.political_seen:
                self.quality["duplicate_update"] += 1
                return None  # no fresh age, no extra information
            self.political_seen.add(ident)
            previous = self.streams[role][-1] if self.streams[role] else None
            if observed > received:
                reason = "provider_receive_reversal"
            elif previous and (received < stamp(previous["received_at"]) or observed < stamp(previous["observed_at"])):
                reason = "political_timestamp_reversal"
                # An out-of-order receive cannot rewrite an already processed decision.
                e["received_at"] = max(e["received_at"], previous["received_at"])
            selected = self.config.get("_political_selections", {}).get(role)
            if not selected:
                reason = reason or "political_selection_missing"
            elif any(e.get(k) != selected.get(k) for k in IDENTITY) or e.get("selection_hash") != selected["selection_hash"]:
                reason = reason or "political_identity_changed"
            kind = e.get("data_kind")
            if kind not in DATA_KINDS or (self.provenance and kind != self.provenance):
                reason = reason or "mixed_data_provenance"
            else:
                self.provenance = kind
            if kind == "REAL_VERIFIED" and (e.get("provider_timestamp_present") is not True or
                                           e.get("source") != "https://clob.polymarket.com/book"):
                reason = reason or "official_quote_provenance_missing"
            if kind == "HISTORICAL_RESEARCH" and not (
                e.get("availability_verified") is True and e.get("source") and e.get("resolution_seconds")):
                reason = reason or "historical_availability_unverified"
            if e.get("outcome") != "Yes":
                reason = reason or "wrong_outcome"
            if e.get("active") is not True or e.get("closed") is not False or e.get("accepting_orders") is not True:
                reason = reason or "political_market_closed"
            bid, ask = e.get("bid"), e.get("ask")
            if not finite(bid) or not finite(ask) or not 0 <= bid <= ask <= 1:
                reason = reason or "invalid_probability_book"
            elif ask-bid > self.config["quality"]["probability_max_spread"]:
                reason = reason or "political_spread"
            else:
                e["midpoint"] = (bid+ask)/2
            if (received-observed).total_seconds() > self.config["quality"]["probability_max_age_seconds"]:
                reason = reason or "stale_provider_probability"
        except (ValueError, KeyError, TypeError):
            # Fail closed until a new well-formed observation arrives.
            self.invalid[("probability", role)] = "invalid_political_schema"
            self.quality["invalid_political_schema"] += 1
            return "invalid_political_schema"
        e["_error"] = reason
        self.invalid.pop(("probability", role), None)
        self.streams[role].append(e)
        self.quality[reason or "accepted"] += 1
        return reason

    def observation(self, role, target, *, decision=None, tolerance=None):
        target, decision = stamp(target), stamp(decision or target)
        if ("probability", role) in self.invalid:
            return None, self.invalid[("probability", role)]
        eligible = [e for e in self.streams[role] if stamp(e["received_at"]) <= min(target, decision)]
        if not eligible:
            return None, role+"_missing"
        e = max(eligible, key=lambda v: stamp(v["received_at"]))
        if e["_error"]:
            return None, e["_error"]
        age = max((target-stamp(e[k])).total_seconds() for k in ("observed_at", "received_at"))
        limit = self.config["quality"]["probability_max_age_seconds"] if tolerance is None else tolerance
        if age < 0 or age > limit:
            return None, "stale_"+role
        return e, None

    def political_features(self, now, role="senate"):
        p = self.config["political"]
        current, reason = self.observation(role, now)
        if reason:
            return None, reason
        target = stamp(now)-timedelta(minutes=p["window_minutes"])
        previous, reason = self.observation(role, target, decision=now, tolerance=p["history_tolerance_seconds"])
        if reason:
            return None, "history_"+reason
        interval = [e for e in self.streams[role]
                    if stamp(previous["received_at"]) <= stamp(e["received_at"]) <= stamp(now)]
        if len(interval) < p["minimum_observations"]:
            return None, "insufficient_political_observations"
        if any(e["_error"] for e in interval):
            return None, "invalid_observation_in_window"
        if any((stamp(b["received_at"])-stamp(a["received_at"])).total_seconds() > p["maximum_gap_seconds"]
               for a,b in zip(interval, interval[1:])):
            return None, "political_observation_gap"
        a,b = current["midpoint"], previous["midpoint"]
        return {"probability":a, "previous_probability":b, "delta":a-b,
                "shock":logit(a,p["epsilon"])-logit(b,p["epsilon"]),
                "observed_at":current["observed_at"], "received_at":current["received_at"],
                "market_id":current["market_id"], "selection_hash":current["selection_hash"],
                "data_kind":current["data_kind"]}, None
