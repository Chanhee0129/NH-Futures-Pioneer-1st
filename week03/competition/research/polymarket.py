"""Polymarket event researcher for the MGC / MCL futures strategy.

Reads public Polymarket data (Gamma market metadata, CLOB price history) and
decides whether any prediction market has a *statistically verified* lead over
the futures price.  The default and expected outcome is ``EVENT_UNVERIFIED``.

Hard rules implemented here:

* Nothing is fabricated.  Every number in the output comes from an API payload
  (identified by an ``evidence_id`` = sha256 prefix of that payload).  When an
  API call fails the failure is recorded in ``errors`` and the status says so
  (``EVENT_API_UNAVAILABLE``).
* A trade direction (``modifier``) is emitted only when ``lead_lag`` returned
  ``LEAD_VERIFIED``.  ``sign_hint`` in ``TOPICS`` is documentation only and is
  never used to derive a direction.
* 2026 US Senate / House / midterm election markets are excluded: those
  elections are over and must not be used as a new signal.
* Only ``gamma-api.polymarket.com`` and ``clob.polymarket.com`` are contacted,
  over https, with a generic User-Agent, a 10 s timeout and a 5 MB cap.

Stdlib only.  All datetimes are timezone-aware UTC ISO-8601 strings.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

GAMMA_BASE = "https://gamma-api.polymarket.com"
CLOB_BASE = "https://clob.polymarket.com"
ALLOWED_HOSTS = frozenset({"gamma-api.polymarket.com", "clob.polymarket.com"})
USER_AGENT = "Mozilla/5.0"
TIMEOUT_SECONDS = 10
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
GAMMA_PAGE_SIZE = 100  # the API caps /markets at 100 rows per page

STATUS_VERIFIED = "EVENT_VERIFIED"
STATUS_UNVERIFIED = "EVENT_UNVERIFIED"
STATUS_API_UNAVAILABLE = "EVENT_API_UNAVAILABLE"
LEAD_VERIFIED = "LEAD_VERIFIED"
LEAD_NOT_VERIFIED = "LEAD_NOT_VERIFIED"
LEAD_INSUFFICIENT = "INSUFFICIENT_DATA"

Opener = Callable[[str], bytes]

# root -> list of topics.  ``keywords`` are lowercase and matched on word
# boundaries against the market question / event title.  ``queries`` are the
# Gamma public-search strings used to discover markets.  ``channel`` is the
# economic transmission path.  ``sign_hint`` is DOCUMENTATION ONLY.
TOPICS: dict[str, list[dict[str, Any]]] = {
    "MGC": [
        {
            "topic": "fed_policy",
            "keywords": ["fed decision", "fomc", "fed rate", "fed decrease interest rates",
                         "fed increase interest rates", "fed rate cut", "fed rate hike",
                         "rate cut", "rate hike", "federal funds", "interest rates"],
            "queries": ["fed decision", "fomc", "fed rate"],
            "channel": "lower expected policy rate -> lower real yields -> gold up",
            "sign_hint": "P(cut) up => gold up; P(hike) up => gold down (documentation only)",
        },
        {
            "topic": "inflation",
            "keywords": ["cpi", "core cpi", "inflation us", "us inflation", "annual inflation",
                         "pce"],
            "queries": ["cpi", "us inflation"],
            "channel": "higher inflation surprise -> inflation hedge demand up, but higher "
                       "expected policy rate -> real yields up; net sign ambiguous",
            "sign_hint": "ambiguous; depends on the real-yield response (documentation only)",
        },
        {
            "topic": "recession",
            "keywords": ["us recession", "recession"],
            "queries": ["us recession"],
            "channel": "higher recession odds -> safe-haven demand and lower expected rates "
                       "-> gold up",
            "sign_hint": "P(recession) up => gold up (documentation only)",
        },
        {
            "topic": "gold_price",
            "keywords": ["gold (xauusd)", "xauusd", "gold price", "price of gold", "gold (gc)",
                         "gold futures"],
            "queries": ["gold price", "xauusd"],
            "channel": "market-implied probability of gold reaching a strike -> direct "
                       "repricing of the underlying",
            "sign_hint": "P(hit HIGH strike) up => gold up; P(hit LOW strike) up => gold down "
                         "(documentation only)",
        },
        {
            "topic": "us_dollar",
            "keywords": ["dollar index", "dxy", "us dollar"],
            "queries": ["dollar index"],
            "channel": "stronger US dollar -> dollar-denominated gold more expensive abroad "
                       "-> gold down",
            "sign_hint": "P(DXY higher) up => gold down (documentation only)",
        },
        {
            "topic": "geopolitical_escalation",
            "keywords": ["invade", "invasion", "military strike", "strikes on", "nuclear",
                         "war", "ceasefire", "escalation"],
            "queries": ["ceasefire", "invade", "nuclear deal"],
            "channel": "geopolitical escalation -> safe-haven demand -> gold up",
            "sign_hint": "P(escalation) up => gold up; P(ceasefire/deal) up => gold down "
                         "(documentation only)",
        },
    ],
    "MCL": [
        {
            "topic": "opec",
            "keywords": ["opec", "opec+"],
            "queries": ["opec"],
            "channel": "OPEC supply cut / cohesion -> tighter crude supply -> oil up",
            "sign_hint": "P(cut) up => oil up; P(dissolution / output hike) up => oil down "
                         "(documentation only)",
        },
        {
            "topic": "crude_price",
            "keywords": ["wti", "crude oil", "crude", "brent", "oil price"],
            "queries": ["crude oil", "wti"],
            "channel": "market-implied probability of WTI reaching a strike -> direct "
                       "repricing of the underlying",
            "sign_hint": "P(hit HIGH strike) up => oil up; P(hit LOW strike) up => oil down "
                         "(documentation only)",
        },
        {
            "topic": "iran",
            "keywords": ["iran", "iranian"],
            "queries": ["iran"],
            "channel": "Iran conflict / sanctions -> Gulf export and transit risk -> oil up",
            "sign_hint": "P(escalation) up => oil up; P(deal) up => oil down "
                         "(documentation only)",
        },
        {
            "topic": "russia_sanctions",
            "keywords": ["russia sanctions", "sanctions on russia", "russian oil",
                         "russian diesel", "russian crude", "price cap"],
            "queries": ["russia sanctions", "russian oil"],
            "channel": "tighter sanctions on Russian energy -> less seaborne supply -> oil up",
            "sign_hint": "P(sanctions tightened) up => oil up; P(lifted) up => oil down "
                         "(documentation only)",
        },
        {
            "topic": "strait_of_hormuz",
            "keywords": ["hormuz"],
            "queries": ["hormuz"],
            "channel": "Strait of Hormuz disruption -> ~20% of seaborne crude at risk -> oil up",
            "sign_hint": "P(disruption) up => oil up; P(traffic normal) up => oil down "
                         "(documentation only)",
        },
        {
            "topic": "ceasefire",
            "keywords": ["ceasefire", "peace deal", "truce"],
            "queries": ["ceasefire"],
            "channel": "ceasefire / de-escalation -> geopolitical risk premium unwinds -> "
                       "oil down",
            "sign_hint": "P(ceasefire) up => oil down (documentation only)",
        },
    ],
}

# 2026 US congressional election markets: finished, never a new signal.
_EXCLUDE_PATTERNS = [re.compile(p) for p in (
    r"\bsenate\b",
    r"\bsenator(s|ial)?\b",
    r"\bmid-?terms?\b",
    r"\bhouse of representatives\b",
    r"\bspeaker of the house\b",
    r"\bhouse\b.*\b(seats?|majority|control|races?|elections?|districts?|turnout|popular vote)\b",
    r"\b(win|wins|control|controls|flip|flips|sweep|sweeps|retake|retakes|majority in|"
    r"majority of)\b.*\bhouse\b",
    r"\bcongress(ional)?\b.*\b(elections?|control|majority|seats?|districts?|races?)\b",
    r"\bbalance of power\b",
    r"\b(dem|democrats?|democratic|gop|republicans?|republican)\b.*\bsweep\b",
    r"\bmajority leader\b",
)]


class PolymarketError(RuntimeError):
    """A Polymarket API call failed (network, HTTP status, size, or bad payload)."""


class HostNotAllowedError(PolymarketError):
    """A URL (or redirect target) points outside the Polymarket host allowlist."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _to_dt(value: Any) -> datetime:
    """Parse a tz-aware datetime or ISO-8601 string into an aware UTC datetime."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        dt = datetime.fromisoformat(value.strip())
    else:
        raise ValueError(f"not a datetime: {value!r}")
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"datetime must be timezone-aware: {value!r}")
    return dt.astimezone(timezone.utc)


def _iso(value: Any) -> str:
    return _to_dt(value).isoformat()


def _iso_or_none(value: Any) -> str | None:
    if value in (None, ""):
        return None
    try:
        return _iso(value)
    except (ValueError, TypeError):
        return None


def _float_or_none(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _json_list(value: Any) -> list:
    """Gamma encodes list fields as JSON strings ('["Yes", "No"]')."""
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except ValueError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def evidence_id(payload: Any) -> str:
    """sha256 prefix (16 hex chars) of a source payload (bytes, str or JSON-able)."""
    if isinstance(payload, (bytes, bytearray)):
        raw = bytes(payload)
    elif isinstance(payload, str):
        raw = payload.encode("utf-8")
    else:
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


# ---------------------------------------------------------------------------
# HTTP (host allowlist, no cross-host redirects, size cap)
# ---------------------------------------------------------------------------

def check_url(url: str) -> str:
    """Return ``url`` if it is https on an allowlisted host, else raise."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or host not in ALLOWED_HOSTS:
        raise HostNotAllowedError(f"host not allowed: {parts.scheme}://{host}")
    if parts.username or parts.password or parts.port not in (None, 443):
        raise HostNotAllowedError(f"url form not allowed: {parts.scheme}://{parts.netloc}")
    return url


class _AllowlistRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse any redirect that leaves the allowlist."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def default_opener(url: str) -> bytes:
    """GET ``url`` (allowlisted hosts only) and return the body bytes."""
    check_url(url)
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}, method="GET")
    opener = urllib.request.build_opener(_AllowlistRedirectHandler())
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            check_url(response.geturl())
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except HostNotAllowedError:
        raise
    except urllib.error.HTTPError as exc:
        raise PolymarketError(f"HTTP {exc.code} {exc.reason}") from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise PolymarketError(f"{type(exc).__name__}: {exc}") from exc
    if len(body) > MAX_RESPONSE_BYTES:
        raise PolymarketError(f"response larger than {MAX_RESPONSE_BYTES} bytes")
    return body


def _get(url: str, opener: Opener | None) -> tuple[Any, bytes]:
    """Fetch and decode JSON.  The allowlist applies to injected openers too."""
    check_url(url)
    try:
        body = (opener or default_opener)(url)
    except PolymarketError:
        raise
    except Exception as exc:  # an injected opener may raise anything
        raise PolymarketError(f"{type(exc).__name__}: {exc}") from exc
    if not isinstance(body, (bytes, bytearray)):
        raise PolymarketError("opener did not return bytes")
    if len(body) > MAX_RESPONSE_BYTES:
        raise PolymarketError(f"response larger than {MAX_RESPONSE_BYTES} bytes")
    try:
        return json.loads(bytes(body).decode("utf-8")), bytes(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise PolymarketError(f"invalid JSON payload: {exc}") from exc


def _error(stage: str, url: str, exc: Exception, now: Any = None) -> dict[str, Any]:
    out = {"stage": stage, "url": url, "error": str(exc), "type": type(exc).__name__}
    if now is not None:
        out["at"] = _iso(now)
    return out


# ---------------------------------------------------------------------------
# markets
# ---------------------------------------------------------------------------

def is_excluded(question: str) -> bool:
    """True for 2026 US Senate / House / midterm election markets (never a signal)."""
    text = (question or "").lower().replace("white house", " ")
    text = re.sub(r"[-_]+", " ", text)
    return any(p.search(text) for p in _EXCLUDE_PATTERNS)


def _normalize_market(raw: dict, event: dict | None, fetched_at: str, source_url: str,
                      now: datetime) -> dict[str, Any] | None:
    """Normalize one Gamma market row; None when it must not be used."""
    if not isinstance(raw, dict) or raw.get("id") in (None, "") or not raw.get("question"):
        return None
    if event is None:
        events = raw.get("events")
        event = events[0] if isinstance(events, list) and events and isinstance(events[0], dict) else {}
    question = str(raw["question"])
    active, closed = raw.get("active") is True, raw.get("closed") is True
    if not active or closed or raw.get("archived") is True:
        return None
    end_date = _iso_or_none(raw.get("endDate"))
    if end_date is None or _to_dt(end_date) <= now:
        return None  # unknown or past end date: not usable as a live signal
    event_title, event_slug = str(event.get("title") or ""), str(event.get("slug") or "")
    if is_excluded(question) or is_excluded(event_title) or is_excluded(event_slug):
        return None
    outcomes = [str(o) for o in _json_list(raw.get("outcomes"))]
    token_ids = [str(t) for t in _json_list(raw.get("clobTokenIds"))]
    prices = [_float_or_none(p) for p in _json_list(raw.get("outcomePrices"))]
    if not outcomes or len(token_ids) != len(outcomes) or len(prices) != len(outcomes):
        return None
    if any(p is None for p in prices):
        return None
    return {
        "event_id": str(event.get("id")) if event.get("id") not in (None, "") else None,
        "event_slug": event_slug or None,
        "event_title": event_title or None,
        "market_id": str(raw["id"]),
        "question": question,
        "outcomes": outcomes,
        "token_ids": token_ids,
        "outcome_prices": prices,
        "active": active,
        "closed": closed,
        "end_date": end_date,
        "volume": _float_or_none(raw.get("volumeNum", raw.get("volume"))),
        "volume_24h": _float_or_none(raw.get("volume24hr")),
        "liquidity": _float_or_none(raw.get("liquidityNum", raw.get("liquidity"))),
        "updated_at": _iso_or_none(raw.get("updatedAt")),
        "fetched_at": fetched_at,
        "source_url": source_url,
        # Gamma's own change fields (fraction of 1, first outcome); None if absent.
        "gamma_change_1h": _float_or_none(raw.get("oneHourPriceChange")),
        "gamma_change_24h": _float_or_none(raw.get("oneDayPriceChange")),
        "evidence_id": evidence_id(raw),
    }


def default_queries() -> list[str]:
    seen: list[str] = []
    for topics in TOPICS.values():
        for topic in topics:
            for query in topic.get("queries", []):
                if query not in seen:
                    seen.append(query)
    return seen


def fetch_markets(now: Any, *, opener: Opener | None = None, limit: int = 300,
                  queries: Iterable[str] | None = None, search_limit: int = 20,
                  errors: list | None = None) -> list[dict[str, Any]]:
    """Fetch active, open, unexpired, non-election markets from Gamma.

    Sources: ``/public-search`` once per topic query, plus the top ``limit``
    markets by 24h volume from ``/markets`` (100 per page).  Partial failures
    are appended to ``errors``; if *every* request fails ``PolymarketError`` is
    raised (nothing is returned in place of real data).
    """
    now_dt = _to_dt(now)
    fetched_at = now_dt.isoformat()
    errors = errors if errors is not None else []
    markets: dict[str, dict[str, Any]] = {}
    attempts = successes = 0

    def add(raw: Any, event: dict | None, url: str) -> None:
        normalized = _normalize_market(raw, event, fetched_at, url, now_dt)
        if normalized is not None:
            markets.setdefault(normalized["market_id"], normalized)

    for query in (default_queries() if queries is None else list(queries)):
        url = GAMMA_BASE + "/public-search?" + urllib.parse.urlencode(
            {"q": query, "limit_per_type": int(search_limit), "events_status": "active"})
        attempts += 1
        try:
            payload, _ = _get(url, opener)
            if not isinstance(payload, dict):
                raise PolymarketError("unexpected search payload shape")
            for event in payload.get("events") or []:
                if isinstance(event, dict):
                    for raw in event.get("markets") or []:
                        add(raw, event, url)
            successes += 1
        except PolymarketError as exc:
            errors.append(_error("gamma_search", url, exc, now_dt))

    for offset in range(0, max(0, int(limit)), GAMMA_PAGE_SIZE):
        url = GAMMA_BASE + "/markets?" + urllib.parse.urlencode(
            {"active": "true", "closed": "false", "limit": GAMMA_PAGE_SIZE, "offset": offset,
             "order": "volume24hr", "ascending": "false"})
        attempts += 1
        try:
            payload, _ = _get(url, opener)
            if not isinstance(payload, list):
                raise PolymarketError("unexpected markets payload shape")
            for raw in payload:
                add(raw, None, url)
            successes += 1
            if len(payload) < GAMMA_PAGE_SIZE:
                break
        except PolymarketError as exc:
            errors.append(_error("gamma_markets", url, exc, now_dt))

    if attempts and not successes:
        raise PolymarketError(f"all {attempts} Gamma requests failed")
    return list(markets.values())


def _keyword_in(keyword: str, text: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(keyword) + r"(?![a-z0-9])", text) is not None


def _is_informative(market: dict) -> bool:
    """First-outcome price away from 0/1: a pinned market cannot lead anything."""
    prices = market.get("outcome_prices") or []
    return bool(prices) and 0.03 <= prices[0] <= 0.97


def match_topics(markets: Iterable[dict[str, Any]], *,
                 max_per_root: int = 8) -> list[dict[str, Any]]:
    """Annotate markets with root/topic/channel and keep the top N per root.

    Ranking: markets whose price is not pinned at 0/1 first, then liquidity,
    then 24h volume.  A market may appear once per root it matches.
    """
    by_root: dict[str, list[dict[str, Any]]] = {root: [] for root in TOPICS}
    for market in markets:
        question = str(market.get("question") or "")
        if is_excluded(question):
            continue
        text = (question + " | " + str(market.get("event_title") or "")).lower()
        if re.search(r"\bvs\.?\s", text):  # head-to-head sports / comparison markets
            continue
        for root, topics in TOPICS.items():
            for topic in topics:
                keyword = next((k for k in topic["keywords"] if _keyword_in(k, text)), None)
                if keyword is None:
                    continue
                annotated = dict(market)
                annotated.update({
                    "root": root, "topic": topic["topic"], "channel": topic["channel"],
                    "sign_hint": topic["sign_hint"], "matched_keyword": keyword,
                })
                by_root[root].append(annotated)
                break  # first matching topic per root
    out: list[dict[str, Any]] = []
    for root in TOPICS:
        ranked = sorted(by_root[root], key=lambda m: (
            0 if _is_informative(m) else 1, -(m.get("liquidity") or 0.0),
            -(m.get("volume_24h") or 0.0), m.get("market_id") or ""))
        for rank, market in enumerate(ranked[:max(0, int(max_per_root))], start=1):
            market["rank"] = rank
            out.append(market)
    return out


# ---------------------------------------------------------------------------
# price history
# ---------------------------------------------------------------------------

def fetch_history(token_id: str, *, opener: Opener | None = None, interval: str = "1d",
                  fidelity: int = 1, meta: dict | None = None) -> list[dict[str, Any]]:
    """CLOB price history for one outcome token: ``[{'t': epoch_s, 'p': float}]``.

    Requests 1-minute fidelity over the last day.  The fidelity the API really
    returned (median spacing of the points) is written into ``meta`` when a dict
    is passed: ``requested_fidelity_minutes, median_step_seconds, points,
    first_t, last_t, source_url, evidence_id``.  Raises ``PolymarketError`` on
    any failure; never returns synthetic points.
    """
    if not re.fullmatch(r"[0-9A-Za-z]{1,100}", str(token_id) or ""):
        raise PolymarketError("invalid token id")
    url = CLOB_BASE + "/prices-history?" + urllib.parse.urlencode(
        {"market": str(token_id), "interval": interval, "fidelity": int(fidelity)})
    payload, body = _get(url, opener)
    rows = payload.get("history") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise PolymarketError("unexpected prices-history payload shape")
    points: dict[int, float] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        t, p = _float_or_none(row.get("t")), _float_or_none(row.get("p"))
        if t is None or p is None or not 0.0 <= p <= 1.0:
            continue
        points[int(t)] = p
    history = [{"t": t, "p": points[t]} for t in sorted(points)]
    if meta is not None:
        steps = sorted(b["t"] - a["t"] for a, b in zip(history, history[1:]))
        meta.update({
            "requested_fidelity_minutes": int(fidelity),
            "interval": interval,
            "points": len(history),
            "median_step_seconds": steps[len(steps) // 2] if steps else None,
            "first_t": history[0]["t"] if history else None,
            "last_t": history[-1]["t"] if history else None,
            "source_url": url,
            "evidence_id": evidence_id(body),
        })
    return history


def _prob_at(history: list[dict], ts: float, tolerance: float) -> float | None:
    """Last observation at or before ``ts`` if it is at most ``tolerance`` s old."""
    times = [h["t"] for h in history]
    i = bisect.bisect_right(times, ts) - 1
    if i < 0 or ts - times[i] > tolerance:
        return None
    return history[i]["p"]


def _changes_pp(history: list[dict], now_ts: float) -> dict[str, Any]:
    """Probability now and change in percentage points over 1h / 6h / 24h."""
    out: dict[str, Any] = {"prob_now": None, "prob_now_t": None,
                           "change_1h_pp": None, "change_6h_pp": None, "change_24h_pp": None}
    usable = [h for h in history if h["t"] <= now_ts]
    if not usable:
        return out
    last = usable[-1]
    out["prob_now"], out["prob_now_t"] = last["p"], datetime.fromtimestamp(
        last["t"], tz=timezone.utc).isoformat()
    for label, seconds in (("change_1h_pp", 3600), ("change_6h_pp", 21600),
                           ("change_24h_pp", 86400)):
        # last point at or before the target; failing that the first one after it.
        # 15 minute tolerance: the 1d window can start a few minutes inside 24h.
        target = last["t"] - seconds
        times = [h["t"] for h in usable]
        i = bisect.bisect_right(times, target) - 1
        if i < 0 or target - times[i] > 900:
            i += 1
        if 0 <= i < len(times) - 1 and abs(times[i] - target) <= 900:
            out[label] = round((last["p"] - usable[i]["p"]) * 100.0, 4)
    return out


# ---------------------------------------------------------------------------
# lead-lag verification
# ---------------------------------------------------------------------------

def _normal_two_sided_p(t_stat: float) -> float:
    return math.erfc(abs(t_stat) / math.sqrt(2.0))


def _correlation(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0.0 or syy <= 0.0:
        return None
    r = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(sxx * syy)
    return max(-1.0, min(1.0, r))


def lead_lag(prob_series: Iterable[dict[str, Any]] | None, bars: Iterable[dict[str, Any]] | None,
             *, lags: tuple[int, ...] = (1, 2, 3, 5, 10, 15), min_samples: int = 120,
             alpha: float = 0.01, min_nonzero_changes: int = 30,
             max_ffill_seconds: int = 300) -> dict[str, Any]:
    """Does the probability change over the last k minutes lead the NEXT k-minute return?

    ``bars``: 1-minute bars ``{'start': ISO-8601 with offset, 'close': float}``.
    The probability at a bar close is the last observation with timestamp <=
    that close (no lookahead), forward-filled at most ``max_ffill_seconds``;
    older than that it is missing.  For each lag k the sample at close T is
    ``x = p(T) - p(T - k min)`` and ``y = ln(close(T + k min) / close(T))``.

    The t-statistic uses an effective sample size n/k because k-minute windows
    sampled every minute overlap; the two-sided p-value uses the normal
    approximation and is Bonferroni-corrected across all requested lags.  A lag
    is only eligible with >= ``min_samples`` samples and >= ``min_nonzero_changes``
    non-zero probability changes (a stale flat series can never pass).
    """
    lags = tuple(sorted({int(k) for k in lags if int(k) > 0}))
    result: dict[str, Any] = {"status": LEAD_INSUFFICIENT, "samples": 0, "nonzero_changes": 0,
                              "best_lag": None, "corr": None, "t": None, "p_adj": None,
                              "last_change": None, "last_change_t": None, "reason": None,
                              "by_lag": [],
                              "params": {"lags": list(lags), "min_samples": int(min_samples),
                                         "alpha": float(alpha),
                                         "min_nonzero_changes": int(min_nonzero_changes),
                                         "max_ffill_seconds": int(max_ffill_seconds)}}
    if not lags:
        result["reason"] = "no_lags"
        return result
    points: dict[int, float] = {}
    for row in prob_series or []:
        t, p = _float_or_none(row.get("t")), _float_or_none(row.get("p"))
        if t is not None and p is not None:
            points[int(t)] = p
    times = sorted(points)
    rows: dict[int, tuple[float | None, float]] = {}
    for bar in bars or []:
        close = _float_or_none(bar.get("close"))
        if close is None or close <= 0.0:
            continue
        close_ts = int(_to_dt(bar["start"]).timestamp()) + 60
        i = bisect.bisect_right(times, close_ts) - 1  # only observations <= bar close
        prob = None
        if i >= 0 and close_ts - times[i] <= max_ffill_seconds:
            prob = points[times[i]]
        rows[close_ts] = (prob, close)
    if not times:
        result["reason"] = "no_probability_series"
        return result
    if len(rows) < min_samples:
        result["reason"] = "not_enough_bars"
        return result

    ordered = sorted(rows)
    n_tests = len(lags)
    by_lag: list[dict[str, Any]] = []
    for k in lags:
        step = 60 * k
        xs: list[float] = []
        ys: list[float] = []
        last_change = last_change_t = None
        for ts in ordered:
            prob, close = rows[ts]
            prev = rows.get(ts - step)
            if prob is None or prev is None or prev[0] is None:
                continue
            last_change, last_change_t = prob - prev[0], ts  # most recent observed change
            nxt = rows.get(ts + step)
            if nxt is None:
                continue
            xs.append(prob - prev[0])
            ys.append(math.log(nxt[1] / close))
        n = len(xs)
        nonzero = sum(1 for x in xs if abs(x) > 1e-12)
        entry: dict[str, Any] = {"lag": k, "samples": n, "nonzero_changes": nonzero,
                                 "corr": None, "t": None, "p": None, "p_adj": None,
                                 "eligible": False, "last_change": last_change,
                                 "last_change_t": last_change_t}
        corr = _correlation(xs, ys)
        n_eff = n / k
        if corr is not None and n_eff > 2:
            denom = max(1e-12, 1.0 - corr * corr)
            t_stat = corr * math.sqrt((n_eff - 2.0) / denom)
            p = _normal_two_sided_p(t_stat)
            entry.update({"corr": round(corr, 6), "t": round(t_stat, 4), "p": p,
                          "p_adj": min(1.0, p * n_tests),
                          "eligible": n >= min_samples and nonzero >= min_nonzero_changes})
        by_lag.append(entry)

    result["by_lag"] = by_lag
    result["samples"] = max(e["samples"] for e in by_lag)
    result["nonzero_changes"] = max(e["nonzero_changes"] for e in by_lag)
    if result["samples"] < min_samples:
        result["reason"] = "not_enough_aligned_samples"
        return result
    eligible = [e for e in by_lag if e["eligible"]]
    if not eligible:
        result["status"] = LEAD_NOT_VERIFIED
        result["reason"] = ("stale_probability_series"
                            if result["nonzero_changes"] < min_nonzero_changes
                            else "no_eligible_lag")
        return result
    best = min(eligible, key=lambda e: (e["p_adj"], e["lag"]))
    result.update({"best_lag": best["lag"], "corr": best["corr"], "t": best["t"],
                   "p_adj": best["p_adj"], "last_change": best["last_change"],
                   "last_change_t": best["last_change_t"]})
    if best["p_adj"] < alpha:
        result["status"] = LEAD_VERIFIED
        result["reason"] = "significant_after_bonferroni"
    else:
        result["status"] = LEAD_NOT_VERIFIED
        result["reason"] = "not_significant"
    return result


# ---------------------------------------------------------------------------
# orchestration
# ---------------------------------------------------------------------------

def _modifier(lead: dict[str, Any], market: dict[str, Any], now_ts: float,
              max_signal_age_seconds: int = 600) -> dict[str, Any] | None:
    """Direction from VERIFIED statistics only; None in every other case."""
    if lead.get("status") != LEAD_VERIFIED:
        return None
    corr, change, change_t = lead.get("corr"), lead.get("last_change"), lead.get("last_change_t")
    if corr is None or change is None or abs(change) <= 1e-12 or abs(corr) <= 0.0:
        return None  # verified relationship but no fresh probability move to act on
    if change_t is None or not 0 <= now_ts - change_t <= max_signal_age_seconds:
        return None  # the last observed probability move is stale (or in the future)
    direction = "LONG" if corr * change > 0 else "SHORT"
    strength = round(min(1.0, abs(corr)) * min(1.0, abs(change) / 0.02), 4)
    return {
        "direction": direction,
        "strength": strength,
        "evidence_id": evidence_id({"market": market.get("evidence_id"),
                                    "history": (market.get("history") or {}).get("evidence_id"),
                                    "lead_lag": lead}),
        "market_id": market.get("market_id"),
        "best_lag": lead.get("best_lag"),
        "corr": corr,
        "p_adj": lead.get("p_adj"),
    }


def _write_outputs(out_dir: str, snapshot: dict[str, Any], event_line: dict[str, Any]) -> None:
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "polymarket_snapshot.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(snapshot, handle, ensure_ascii=False, indent=2, sort_keys=True)
    os.replace(tmp, path)
    with open(os.path.join(out_dir, "events.jsonl"), "a", encoding="utf-8") as handle:
        handle.write(json.dumps(event_line, ensure_ascii=False, sort_keys=True) + "\n")


def research(now: Any, bars_by_root: dict[str, list[dict[str, Any]]] | None, out_dir: str, *,
             opener: Opener | None = None, max_per_root: int = 8, history_per_root: int = 3,
             market_limit: int = 300) -> dict[str, Any]:
    """Fetch markets, match topics, fetch history, verify lead-lag, persist, report.

    ``modifier`` is non-None only for a root with a ``LEAD_VERIFIED`` market.
    Status is ``EVENT_API_UNAVAILABLE`` when Gamma is unreachable, or when price
    history was requested and every request failed (verification impossible).
    """
    now_dt = _to_dt(now)
    as_of = now_dt.isoformat()
    bars_by_root = bars_by_root or {}
    errors: list[dict[str, Any]] = []
    api = {"gamma": "OK", "clob_history": "NOT_REQUESTED"}
    by_root: dict[str, dict[str, Any]] = {
        root: {"status": STATUS_UNVERIFIED, "markets": [], "modifier": None, "matched_total": 0}
        for root in TOPICS}
    matched: list[dict[str, Any]] = []
    total_markets = 0

    try:
        markets = fetch_markets(now_dt, opener=opener, limit=market_limit, errors=errors)
        total_markets = len(markets)
        if errors:
            api["gamma"] = "PARTIAL"
        every_match = match_topics(markets, max_per_root=len(markets) + 1)
        for market in every_match:
            by_root[market["root"]]["matched_total"] += 1
        matched = [m for m in every_match if m["rank"] <= max_per_root]
    except PolymarketError as exc:
        api["gamma"] = "UNAVAILABLE"
        errors.append(_error("gamma", GAMMA_BASE, exc, now_dt))

    history_attempts = history_ok = 0
    for market in matched:
        root = market["root"]
        item = dict(market)
        item["token_id"] = market["token_ids"][0]
        item["outcome"] = market["outcomes"][0]
        item["probability_gamma"] = market["outcome_prices"][0]
        item["gamma_change_1h_pp"] = (None if market.get("gamma_change_1h") is None
                                      else round(market["gamma_change_1h"] * 100.0, 4))
        item["gamma_change_24h_pp"] = (None if market.get("gamma_change_24h") is None
                                       else round(market["gamma_change_24h"] * 100.0, 4))
        item["history"] = None
        item.update({"prob_now": None, "prob_now_t": None, "change_1h_pp": None,
                     "change_6h_pp": None, "change_24h_pp": None})
        lead = {"status": LEAD_INSUFFICIENT, "samples": 0, "nonzero_changes": 0,
                "best_lag": None, "corr": None, "t": None, "p_adj": None, "by_lag": [],
                "reason": "history_not_requested"}
        if market["rank"] <= history_per_root:
            history_attempts += 1
            meta: dict[str, Any] = {}
            try:
                history = fetch_history(item["token_id"], opener=opener, meta=meta)
                history = [h for h in history if h["t"] <= now_dt.timestamp()]
                history_ok += 1
                item["history"] = meta
                item.update(_changes_pp(history, now_dt.timestamp()))
                try:
                    lead = lead_lag(history, bars_by_root.get(root) or [])
                except (ValueError, KeyError, TypeError) as exc:
                    errors.append(_error("lead_lag", root, exc, now_dt))
                    lead["reason"] = "invalid_bars"
            except PolymarketError as exc:
                errors.append(_error("clob_history", CLOB_BASE + "/prices-history", exc, now_dt))
                lead["reason"] = "history_unavailable"
        item["lead_lag"] = lead
        item["modifier"] = _modifier(lead, item, now_dt.timestamp())
        by_root[root]["markets"].append(item)

    if history_attempts:
        api["clob_history"] = ("OK" if history_ok == history_attempts
                               else "UNAVAILABLE" if history_ok == 0 else "PARTIAL")
    unavailable = api["gamma"] == "UNAVAILABLE" or api["clob_history"] == "UNAVAILABLE"

    for root, entry in by_root.items():
        verified = [m for m in entry["markets"] if m["modifier"] is not None]
        if verified:
            best = min(verified, key=lambda m: (m["lead_lag"]["p_adj"], m["rank"]))
            entry["status"], entry["modifier"] = STATUS_VERIFIED, {
                k: best["modifier"][k] for k in ("direction", "strength", "evidence_id")}
            entry["modifier_market_id"] = best["market_id"]
        elif unavailable:
            entry["status"] = STATUS_API_UNAVAILABLE

    if any(e["status"] == STATUS_VERIFIED for e in by_root.values()):
        status = STATUS_VERIFIED
    elif unavailable:
        status = STATUS_API_UNAVAILABLE
    else:
        status = STATUS_UNVERIFIED

    result: dict[str, Any] = {"status": status, "as_of": as_of, "by_root": by_root,
                              "errors": errors, "api": api,
                              "markets_fetched": total_markets}
    result["evidence_id"] = evidence_id({"as_of": as_of, "by_root": by_root, "errors": errors})
    snapshot = dict(result)
    snapshot["source"] = {"gamma": GAMMA_BASE, "clob": CLOB_BASE}
    snapshot["bars_supplied"] = {root: len(bars_by_root.get(root) or []) for root in TOPICS}
    event_line = {
        "as_of": as_of, "status": status, "api": api, "evidence_id": result["evidence_id"],
        "markets_fetched": total_markets, "error_count": len(errors),
        "by_root": {root: {"status": entry["status"], "modifier": entry["modifier"],
                           "markets": len(entry["markets"]),
                           "matched_total": entry["matched_total"],
                           "lead_lag": [m["lead_lag"]["status"] for m in entry["markets"]
                                        if m["rank"] <= history_per_root]}
                    for root, entry in by_root.items()},
    }
    _write_outputs(out_dir, snapshot, event_line)
    return result


def event_state(result: dict[str, Any] | None, now: Any, *,
                ttl_seconds: int = 900) -> dict[str, dict[str, Any]]:
    """Per-root state for live use.  Stale, future-dated, malformed or unverified
    results all collapse to ``{'status': 'EVENT_UNVERIFIED', 'modifier': None}``."""
    roots = list(TOPICS)
    by_root = result.get("by_root") if isinstance(result, dict) else None
    if isinstance(by_root, dict):
        roots += [r for r in by_root if r not in roots]
    state = {root: {"status": STATUS_UNVERIFIED, "modifier": None} for root in roots}
    if not isinstance(by_root, dict):
        return state
    try:
        age = (_to_dt(now) - _to_dt(result.get("as_of"))).total_seconds()
    except (ValueError, TypeError):
        return state
    if age < -5 or age > ttl_seconds:
        return state
    for root, entry in by_root.items():
        if not isinstance(entry, dict) or entry.get("status") != STATUS_VERIFIED:
            continue
        modifier = entry.get("modifier")
        if not isinstance(modifier, dict) or modifier.get("direction") not in ("LONG", "SHORT"):
            continue
        strength = _float_or_none(modifier.get("strength"))
        if strength is None or strength <= 0.0 or not modifier.get("evidence_id"):
            continue
        state[root] = {"status": STATUS_VERIFIED,
                       "modifier": {"direction": modifier["direction"],
                                    "strength": min(1.0, strength),
                                    "evidence_id": str(modifier["evidence_id"])}}
    return state


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Polymarket live snapshot (no futures bars: lead-lag is INSUFFICIENT_DATA)")
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument("--max-per-root", type=int, default=8)
    parser.add_argument("--history-per-root", type=int, default=3)
    parser.add_argument("--market-limit", type=int, default=300)
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    result = research(now, {}, args.out, max_per_root=args.max_per_root,
                      history_per_root=args.history_per_root, market_limit=args.market_limit)
    summary = {
        "status": result["status"], "as_of": result["as_of"], "api": result["api"],
        "markets_fetched": result["markets_fetched"],
        "by_root": {root: {
            "status": entry["status"], "modifier": entry["modifier"],
            "matched": len(entry["markets"]), "matched_total": entry["matched_total"],
            "top": [{"question": m["question"], "topic": m["topic"],
                     "probability_gamma": m["probability_gamma"], "liquidity": m["liquidity"],
                     "history_points": (m["history"] or {}).get("points"),
                     "history_step_s": (m["history"] or {}).get("median_step_seconds"),
                     "lead_lag": m["lead_lag"]["status"]} for m in entry["markets"][:5]],
        } for root, entry in result["by_root"].items()},
        "error_count": len(result["errors"]),
        "errors_sample": [{"stage": e["stage"], "error": e["error"]}
                          for e in result["errors"][:3]],
        "snapshot": os.path.join(args.out, "polymarket_snapshot.json"),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
