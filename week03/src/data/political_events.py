"""Official political metadata/books. Gamma display prices are never quotes."""
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.parse import urlencode
from .polymarket import Polymarket, array, GAMMA, CLOB
from .http import ReadError
from ..common import digest, iso, finite

SLUGS = {"senate": "which-party-will-win-the-senate-in-2026",
         "house": "which-party-will-win-the-house-in-2026"}
IDENTITY = ("event_id", "market_id", "token_id", "outcome", "question",
            "resolution_criteria", "condition_id", "role")


def select_market(market, role, event_id=None):
    if role not in SLUGS:
        raise ReadError("unsupported_political_role")
    question = market.get("question", "")
    words = question.lower()
    if not all(w in words for w in ("democrat", role, "2026", "control")):
        raise ReadError("not_democratic_2026_chamber_control")
    labels, tokens = array(market.get("outcomes", [])), array(market.get("clobTokenIds", []))
    if market.get("version") == "v2" or set(labels) != {"Yes", "No"} or len(labels) != 2 or len(tokens) != 2:
        raise ReadError("explicit_yes_token_required")
    rules = market.get("description")
    events = market.get("events", [])
    event_id = event_id or (events[0]["id"] if len(events) == 1 else None)
    if not rules or not event_id:
        raise ReadError("missing_resolution_or_unique_event")
    if market.get("active") is not True or market.get("closed") is not False or market.get("acceptingOrders") is not True:
        raise ReadError("market_inactive_or_resolved")
    result = dict(role=role, event_id=str(event_id), market_id=str(market["id"]),
                  token_id=str(tokens[labels.index("Yes")]), outcome="Yes", question=question,
                  resolution_criteria=rules, condition_id=market.get("conditionId"),
                  active=True, closed=False, accepting_orders=True,
                  volume=market.get("volume"), liquidity=market.get("liquidity"),
                  status="METADATA_VERIFIED_NOT_LIVE_QUOTE",
                  source="https://gamma-api.polymarket.com/markets",
                  selected_at=iso(datetime.now(timezone.utc)))
    result["selection_hash"] = digest({k: result[k] for k in IDENTITY})
    return result


def load_selections(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = value.get("selections", value)
    if "senate" not in rows:
        raise ValueError("senate_selection_required")
    for role, s in rows.items():
        if role != s["role"] or s["selection_hash"] != digest({k:s[k] for k in IDENTITY}):
            raise ValueError("selection_hash_or_role_mismatch")
    if len({s["market_id"] for s in rows.values()}) != len(rows):
        raise ValueError("chamber_market_collision")
    return rows


class PoliticalMarkets(Polymarket):
    def discover(self):
        selected, errors = {}, {}
        for role, slug in SLUGS.items():
            try:
                events = self.http.get(GAMMA+"/events?"+urlencode({"slug":slug}))
                exact = [e for e in events if e.get("slug") == slug]
                if len(exact) != 1:
                    raise ReadError("event_not_unique")
                candidates = []
                for market in exact[0].get("markets", []):
                    if "democrat" in market.get("question", "").lower():
                        candidates.append(select_market(market, role, exact[0]["id"]))
                if len(candidates) != 1:
                    raise ReadError("democratic_market_not_unique")
                selected[role] = candidates[0]
            except (ReadError, ValueError, KeyError, TypeError) as exc:
                errors[role] = str(exc)
        return {"selections":selected, "errors":errors, "live_data_status":"NOT_VERIFIED"}

    def book(self, selected):
        meta = select_market(self.market(selected["market_id"]), selected["role"])
        if any(meta[k] != selected[k] for k in IDENTITY):
            raise ReadError("market_definition_changed_no_auto_switch")
        raw = self.http.get(CLOB+"/book?"+urlencode({"token_id":selected["token_id"]}))
        received = datetime.now(timezone.utc)
        if str(raw.get("asset_id")) != selected["token_id"] or raw.get("market") != selected["condition_id"]:
            raise ReadError("book_identity_mismatch")
        if not raw.get("timestamp"):
            raise ReadError("provider_timestamp_missing")
        observed = datetime.fromtimestamp(float(raw["timestamp"])/1000, timezone.utc)
        bids = [float(x["price"]) for x in raw.get("bids", []) if finite(x.get("size")) and float(x["size"]) > 0]
        asks = [float(x["price"]) for x in raw.get("asks", []) if finite(x.get("size")) and float(x["size"]) > 0]
        bid, ask = max(bids, default=None), min(asks, default=None)
        if bid is None or ask is None or not 0 <= bid <= ask <= 1:
            raise ReadError("invalid_political_book")
        if not 0 <= (received-observed).total_seconds() <= 30 or ask-bid > .04:
            raise ReadError("stale_or_wide_political_book")
        return {**meta, "kind":"probability", "bid":bid, "ask":ask, "midpoint":(bid+ask)/2,
                "observed_at":iso(observed), "received_at":iso(received),
                "provider_timestamp":raw["timestamp"], "provider_timestamp_present":True,
                "data_kind":"REAL_VERIFIED", "data_quality":"VALIDATED_OFFICIAL_BOOK",
                "source":"https://clob.polymarket.com/book", "raw_book":raw,
                "update_id":digest([selected["token_id"], raw["timestamp"], raw.get("hash")])}


def evidence_asof(documents, at, max_age):
    """Publication AND actual local availability must precede the decision."""
    from ..common import stamp
    accepted, rejected = [], []
    seen = set()
    for document in documents:
        reason = None
        try:
            p, r, t = stamp(document["published_at"]), stamp(document["received_at"]), stamp(at)
            if document["id"] in seen:
                reason = "duplicate_document_id"
            elif p > r or max(p, r) > t:
                reason = "future_or_reversed_evidence_time"
            elif (t-p).total_seconds() > max_age:
                reason = "old_document_not_current_news"
            elif not document.get("source") or not document.get("text"):
                reason = "missing_evidence_source"
            seen.add(document["id"])
        except (ValueError, KeyError, TypeError):
            reason = "invalid_document"
        (rejected if reason else accepted).append(
            {"id":document.get("id"), "reason":reason} if reason else dict(document))
    return accepted, rejected
