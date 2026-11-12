"""Offline tests for the Polymarket event researcher (fake opener, no network)."""
from __future__ import annotations

import json
import math
import random
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest

from week03.competition.research import polymarket as pm

NOW = datetime(2026, 11, 12, 6, 0, 0, tzinfo=timezone.utc)
KST = timezone(timedelta(hours=9))


def _market(mid, question, *, active=True, closed=False, end="2026-12-31T00:00:00Z",
            liquidity=1000.0, price=0.5, events=None):
    row = {
        "id": str(mid), "question": question, "active": active, "closed": closed,
        "archived": False, "endDate": end,
        "outcomes": json.dumps(["Yes", "No"]),
        "outcomePrices": json.dumps([str(price), str(round(1 - price, 4))]),
        "clobTokenIds": json.dumps([f"{mid}001", f"{mid}002"]),
        "volumeNum": 5000.0, "volume24hr": 250.0, "liquidityNum": liquidity,
        "updatedAt": "2026-11-12T05:59:00Z", "oneHourPriceChange": 0.01,
        "oneDayPriceChange": -0.02,
    }
    if events is not None:
        row["events"] = events
    return row


def _event(eid, title, markets):
    return {"id": str(eid), "slug": title.lower().replace(" ", "-"), "title": title,
            "markets": markets}


FED = _market(11, "Will the Fed decrease interest rates by 25 bps after the December 2026 meeting?",
              liquidity=500000.0, price=0.4)
OPEC = _market(21, "Will another country leave OPEC in 2026?", liquidity=90000.0, price=0.2)
HORMUZ = _market(22, "Strait of Hormuz traffic returns to normal by December 31?",
                 liquidity=250000.0, price=0.3)
SENATE = _market(31, "Will John Thune be the next Senate Majority Leader?", liquidity=9e6)
HOUSE = _market(32, "Will the Democratic Party win the House in 2026?", liquidity=9e6)
MIDTERM = _market(33, "Will turnout exceed 85m in the 2026 midterm elections?", liquidity=9e6)
CLOSED = _market(41, "Will OPEC dissolve in 2026?", closed=True)
INACTIVE = _market(42, "Will WTI crude oil hit $160 in November?", active=False)
EXPIRED = _market(43, "Will the Fed decision in October be a cut?", end="2026-11-01T00:00:00Z")
SPORT = _market(51, "Will the Lakers win the NBA title?",
                events=[{"id": "900", "slug": "nba-title", "title": "NBA title"}])


def make_opener(*, history=None, fail_gamma=False, fail_history=False, calls=None):
    """Fake ``opener(url) -> bytes`` covering search, markets pages and price history."""
    def opener(url):
        if calls is not None:
            calls.append(url)
        if url.startswith(pm.GAMMA_BASE + "/public-search"):
            if fail_gamma:
                raise OSError("network down")
            events = [
                _event(1, "Fed Decision in December?", [FED, EXPIRED]),
                _event(2, "OPEC in 2026", [OPEC, CLOSED, INACTIVE]),
                _event(3, "Strait of Hormuz", [HORMUZ]),
                _event(4, "Next Senate Majority Leader?", [SENATE]),
                _event(5, "Which party will win the House in 2026?", [HOUSE, MIDTERM]),
            ]
            return json.dumps({"events": events, "pagination": {"hasMore": False}}).encode()
        if url.startswith(pm.GAMMA_BASE + "/markets"):
            if fail_gamma:
                raise OSError("network down")
            return json.dumps([SPORT, SENATE]).encode()
        if url.startswith(pm.CLOB_BASE + "/prices-history"):
            if fail_history or history is None:
                raise pm.PolymarketError("HTTP 451 Unavailable For Legal Reasons")
            return json.dumps({"history": history}).encode()
        raise AssertionError(f"unexpected url {url}")
    return opener


def synthetic(n=600, seed=7, beta=0.1, step=0.002):
    """Bars whose NEXT 1-minute return is driven by the latest probability change."""
    rng = random.Random(seed)
    start = NOW - timedelta(minutes=n)
    prob, close = 0.5, 4000.0
    series, bars = [], []
    pending = 0.0  # probability change observed at the previous bar close
    for j in range(n):
        bar_start = start + timedelta(minutes=j)
        close *= math.exp(beta * pending + rng.gauss(0.0, 5e-5))
        change = rng.choice((-step, step))
        prob += change
        pending = change
        close_ts = int(bar_start.timestamp()) + 60
        series.append({"t": close_ts - 5, "p": round(prob, 6)})
        bars.append({"start": bar_start.astimezone(KST).isoformat(), "close": close})
    return series, bars


# --------------------------------------------------------------------------- markets

def test_is_excluded_election_markets():
    assert pm.is_excluded("Which party will win the Senate in 2026?")
    assert pm.is_excluded("Will the Democratic Party win the House in 2026?")
    assert pm.is_excluded("Will the Republican Party hold exactly 44 Senate seats after the "
                          "2026 midterm elections?")
    assert pm.is_excluded("2026 Midterms: House Turnout")
    assert pm.is_excluded("Will Hakeem Jeffries be the first Speaker of the House?")
    assert pm.is_excluded("which-party-will-win-the-house-in-2026")
    assert not pm.is_excluded("Fed Decision in December?")
    assert not pm.is_excluded("Will the White House announce an Iran ceasefire?")
    assert not pm.is_excluded("Strait of Hormuz traffic returns to normal by December 31?")


def test_fetch_markets_drops_excluded_closed_expired():
    markets = pm.fetch_markets(NOW, opener=make_opener())
    ids = {m["market_id"] for m in markets}
    assert ids == {"11", "21", "22", "51"}
    assert not ids & {"31", "32", "33"}  # elections
    assert not ids & {"41", "42", "43"}  # closed / inactive / expired
    fed = next(m for m in markets if m["market_id"] == "11")
    assert fed["outcomes"] == ["Yes", "No"]
    assert fed["token_ids"] == ["11001", "11002"]
    assert fed["outcome_prices"] == [0.4, 0.6]
    assert fed["event_id"] == "1" and fed["event_slug"] == "fed-decision-in-december?"
    assert fed["active"] is True and fed["closed"] is False
    assert fed["end_date"] == "2026-12-31T00:00:00+00:00"
    assert fed["fetched_at"] == NOW.isoformat()
    assert fed["source_url"].startswith(pm.GAMMA_BASE)
    assert len(fed["evidence_id"]) == 16
    for key in ("volume", "volume_24h", "liquidity", "updated_at", "question"):
        assert fed[key] is not None


def test_fetch_markets_raises_when_everything_fails():
    errors = []
    with pytest.raises(pm.PolymarketError):
        pm.fetch_markets(NOW, opener=make_opener(fail_gamma=True), errors=errors)
    assert errors and all(e["stage"].startswith("gamma") for e in errors)


def test_match_topics():
    matched = pm.match_topics(pm.fetch_markets(NOW, opener=make_opener()))
    by_root = {}
    for m in matched:
        by_root.setdefault(m["root"], []).append(m)
    assert [m["market_id"] for m in by_root["MGC"]] == ["11"]
    assert by_root["MGC"][0]["topic"] == "fed_policy"
    assert "gold" in by_root["MGC"][0]["channel"]
    assert by_root["MGC"][0]["matched_keyword"]
    # ranked by liquidity: Hormuz (250k) ahead of OPEC (90k)
    assert [m["market_id"] for m in by_root["MCL"]] == ["22", "21"]
    assert [m["topic"] for m in by_root["MCL"]] == ["strait_of_hormuz", "opec"]
    assert all(m["market_id"] != "51" for m in matched)  # unrelated market not matched
    capped = pm.match_topics(pm.fetch_markets(NOW, opener=make_opener()), max_per_root=1)
    assert [m["market_id"] for m in capped if m["root"] == "MCL"] == ["22"]


def test_topics_shape():
    assert set(pm.TOPICS) == {"MGC", "MCL"}
    for topics in pm.TOPICS.values():
        for topic in topics:
            assert topic["channel"] and topic["sign_hint"]
            assert all(k == k.lower() for k in topic["keywords"])


# --------------------------------------------------------------------------- history

def test_fetch_history_records_fidelity():
    points = [{"t": 1_794_460_000 + 60 * i, "p": 0.4 + 0.001 * i} for i in range(10)]
    meta = {}
    history = pm.fetch_history("11001", opener=make_opener(history=points), meta=meta)
    assert history == [{"t": p["t"], "p": p["p"]} for p in points]
    assert meta["median_step_seconds"] == 60 and meta["points"] == 10
    assert meta["requested_fidelity_minutes"] == 1 and len(meta["evidence_id"]) == 16
    with pytest.raises(pm.PolymarketError):
        pm.fetch_history("11001", opener=make_opener(fail_history=True))


# --------------------------------------------------------------------------- lead-lag

def test_lead_lag_flat_series_not_verified():
    series, bars = synthetic()
    flat = [{"t": p["t"], "p": 0.5} for p in series]
    out = pm.lead_lag(flat, bars)
    assert out["status"] == "LEAD_NOT_VERIFIED"
    assert out["nonzero_changes"] == 0 and out["samples"] >= 120


def test_lead_lag_verified_when_probability_truly_leads():
    series, bars = synthetic()
    out = pm.lead_lag(series, bars)
    assert out["status"] == "LEAD_VERIFIED"
    assert out["best_lag"] == 1 and out["corr"] > 0.5
    assert out["p_adj"] < 0.01 and out["nonzero_changes"] >= 30
    assert [e["lag"] for e in out["by_lag"]] == [1, 2, 3, 5, 10, 15]


def test_lead_lag_independent_series_not_verified():
    series, bars = synthetic(beta=0.0)
    assert pm.lead_lag(series, bars)["status"] == "LEAD_NOT_VERIFIED"


def test_lead_lag_insufficient_data():
    series, bars = synthetic(n=60)
    assert pm.lead_lag(series, bars)["status"] == "INSUFFICIENT_DATA"
    assert pm.lead_lag([], synthetic()[1])["status"] == "INSUFFICIENT_DATA"
    assert pm.lead_lag(synthetic()[0], [])["status"] == "INSUFFICIENT_DATA"


def test_lead_lag_does_not_use_future_probability_values():
    series, bars = synthetic()
    assert pm.lead_lag(series, bars)["status"] == "LEAD_VERIFIED"
    # the same values published 3 minutes later cannot lead the return any more
    late = [{"t": p["t"] + 180, "p": p["p"]} for p in series]
    shifted = pm.lead_lag(late, bars)
    assert shifted["status"] == "LEAD_NOT_VERIFIED"
    assert abs(shifted["by_lag"][0]["corr"]) < 0.2
    # values stamped entirely after the last bar are never visible: all missing
    future = [{"t": p["t"] + 60 * len(bars) + 600, "p": p["p"]} for p in series]
    out = pm.lead_lag(future, bars)
    assert out["status"] == "INSUFFICIENT_DATA" and out["samples"] == 0
    # one observation stamped 1 s after a bar close is not used for that bar
    first_close = int(datetime.fromisoformat(bars[0]["start"]).timestamp()) + 60
    one = pm.lead_lag([{"t": first_close + 1, "p": 0.9}], bars[:1], min_samples=1)
    assert one["samples"] == 0


def test_lead_lag_forward_fill_limit():
    series, bars = synthetic()
    sparse = series[::10]  # one observation every 10 minutes: gaps beyond the 5 min fill
    out = pm.lead_lag(sparse, bars)
    assert out["by_lag"][0]["samples"] < len(bars) * 0.6
    assert out["status"] != "LEAD_VERIFIED"


def test_lead_lag_rejects_naive_bar_timestamps():
    series, _ = synthetic()
    with pytest.raises(ValueError):
        pm.lead_lag(series, [{"start": "2026-11-12T06:00:00", "close": 1.0}] * 200)


# --------------------------------------------------------------------------- research

def test_research_api_failure_reports_unavailable_and_fabricates_nothing(tmp_path):
    result = pm.research(NOW, {}, str(tmp_path), opener=make_opener(fail_gamma=True))
    assert result["status"] == "EVENT_API_UNAVAILABLE"
    assert result["errors"]
    for entry in result["by_root"].values():
        assert entry["status"] == "EVENT_API_UNAVAILABLE"
        assert entry["markets"] == [] and entry["modifier"] is None
    snapshot = json.loads((tmp_path / "polymarket_snapshot.json").read_text(encoding="utf-8"))
    assert snapshot["status"] == "EVENT_API_UNAVAILABLE"
    assert all(e["markets"] == [] for e in snapshot["by_root"].values())
    lines = (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["status"] == "EVENT_API_UNAVAILABLE"
    state = pm.event_state(result, NOW)
    assert all(s == {"status": "EVENT_UNVERIFIED", "modifier": None} for s in state.values())


def test_research_history_failure_keeps_real_markets_but_no_signal(tmp_path):
    series, bars = synthetic()
    result = pm.research(NOW, {"MGC": bars, "MCL": bars}, str(tmp_path),
                         opener=make_opener(fail_history=True))
    assert result["status"] == "EVENT_API_UNAVAILABLE"
    assert result["api"] == {"gamma": "OK", "clob_history": "UNAVAILABLE"}
    assert any(e["stage"] == "clob_history" for e in result["errors"])
    for entry in result["by_root"].values():
        assert entry["modifier"] is None and entry["markets"]
        for m in entry["markets"]:
            assert m["modifier"] is None and m["history"] is None
            assert m["prob_now"] is None and m["change_1h_pp"] is None
            assert m["change_6h_pp"] is None and m["change_24h_pp"] is None
            assert m["lead_lag"]["status"] == "INSUFFICIENT_DATA"
            assert m["probability_gamma"] == m["outcome_prices"][0]  # real Gamma value


def test_research_without_bars_is_unverified(tmp_path):
    series, _ = synthetic()
    calls = []
    result = pm.research(NOW, {}, str(tmp_path), opener=make_opener(history=series, calls=calls))
    assert result["status"] == "EVENT_UNVERIFIED"
    assert all(u.startswith((pm.GAMMA_BASE, pm.CLOB_BASE)) for u in calls)
    for entry in result["by_root"].values():
        assert entry["status"] == "EVENT_UNVERIFIED" and entry["modifier"] is None
        for m in entry["markets"]:
            assert m["lead_lag"]["status"] == "INSUFFICIENT_DATA"
            assert m["history"]["median_step_seconds"] == 60
            assert m["prob_now"] == series[-1]["p"]
            assert m["change_1h_pp"] == round((series[-1]["p"] - series[-61]["p"]) * 100, 4)
            assert m["change_24h_pp"] is None  # only 10 h of history: not invented
            assert len(m["evidence_id"]) == 16 and m["token_id"] == m["token_ids"][0]
    pm.research(NOW, {}, str(tmp_path), opener=make_opener(history=series))
    assert len((tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()) == 2


def test_research_modifier_only_when_lead_verified(tmp_path):
    series, bars = synthetic()
    result = pm.research(NOW, {"MGC": bars}, str(tmp_path), opener=make_opener(history=series))
    assert result["status"] == "EVENT_VERIFIED"
    mgc, mcl = result["by_root"]["MGC"], result["by_root"]["MCL"]
    assert mgc["status"] == "EVENT_VERIFIED"
    assert set(mgc["modifier"]) == {"direction", "strength", "evidence_id"}
    # corr > 0, so the direction follows the sign of the last observed probability change
    last_change = series[-1]["p"] - series[-2]["p"]
    assert mgc["modifier"]["direction"] == ("LONG" if last_change > 0 else "SHORT")
    assert 0 < mgc["modifier"]["strength"] <= 1 and len(mgc["modifier"]["evidence_id"]) == 16
    # MCL had no bars: no verification, so no direction
    assert mcl["status"] == "EVENT_UNVERIFIED" and mcl["modifier"] is None
    for m in mgc["markets"] + mcl["markets"]:
        assert (m["modifier"] is not None) == (m["lead_lag"]["status"] == "LEAD_VERIFIED")
    state = pm.event_state(result, NOW + timedelta(seconds=60))
    assert state["MGC"]["status"] == "EVENT_VERIFIED"
    assert state["MGC"]["modifier"] == mgc["modifier"]
    assert state["MCL"] == {"status": "EVENT_UNVERIFIED", "modifier": None}


def test_research_stale_signal_gives_no_modifier(tmp_path):
    series, bars = synthetic()
    later = NOW + timedelta(hours=2)  # verified relationship, but the last move is 2 h old
    result = pm.research(later, {"MGC": bars}, str(tmp_path), opener=make_opener(history=series))
    assert result["by_root"]["MGC"]["modifier"] is None
    assert result["status"] == "EVENT_UNVERIFIED"


# --------------------------------------------------------------------------- event_state

def _verified_result(as_of):
    return {"status": "EVENT_VERIFIED", "as_of": as_of.isoformat(), "errors": [],
            "by_root": {"MGC": {"status": "EVENT_VERIFIED", "markets": [],
                                "modifier": {"direction": "LONG", "strength": 0.4,
                                             "evidence_id": "abc"}},
                        "MCL": {"status": "EVENT_UNVERIFIED", "markets": [], "modifier": None}}}


def test_event_state_fresh_and_stale():
    unverified = {"status": "EVENT_UNVERIFIED", "modifier": None}
    result = _verified_result(NOW)
    fresh = pm.event_state(result, NOW + timedelta(seconds=899))
    assert fresh["MGC"]["status"] == "EVENT_VERIFIED"
    assert fresh["MGC"]["modifier"]["direction"] == "LONG"
    assert fresh["MCL"] == unverified
    stale = pm.event_state(result, NOW + timedelta(seconds=901))
    assert stale == {"MGC": unverified, "MCL": unverified}
    assert pm.event_state(result, NOW + timedelta(seconds=60), ttl_seconds=30)["MGC"] == unverified
    # a result dated in the future, a malformed result and None are never trusted
    assert pm.event_state(result, NOW - timedelta(minutes=5))["MGC"] == unverified
    assert pm.event_state(None, NOW) == {"MGC": unverified, "MCL": unverified}
    assert pm.event_state({"as_of": "garbage", "by_root": result["by_root"]}, NOW)["MGC"] == unverified
    bad = _verified_result(NOW)
    bad["by_root"]["MGC"]["modifier"]["direction"] = "BUY"
    assert pm.event_state(bad, NOW)["MGC"] == unverified


# --------------------------------------------------------------------------- allowlist

@pytest.mark.parametrize("url", [
    "https://example.com/markets",
    "http://gamma-api.polymarket.com/markets",
    "https://gamma-api.polymarket.com.evil.example/markets",
    "https://evil.example/?h=gamma-api.polymarket.com",
    "https://user@clob.polymarket.com/prices-history",
    "https://polymarket.com/",
    "file:///etc/passwd",
])
def test_host_allowlist_rejects_other_hosts(url, monkeypatch):
    def no_network(*args, **kwargs):  # the check must fire before any socket is opened
        raise AssertionError("network must not be touched")
    monkeypatch.setattr(urllib.request, "build_opener", no_network)
    with pytest.raises(pm.HostNotAllowedError):
        pm.default_opener(url)
    with pytest.raises(pm.HostNotAllowedError):
        pm._get(url, lambda u: b"{}")  # injected openers are held to the same allowlist


def test_allowlist_accepts_polymarket_and_refuses_cross_host_redirect():
    assert pm.check_url(pm.GAMMA_BASE + "/markets?limit=1")
    assert pm.check_url(pm.CLOB_BASE + "/prices-history?market=1")
    handler = pm._AllowlistRedirectHandler()
    request = urllib.request.Request(pm.GAMMA_BASE + "/markets")
    with pytest.raises(pm.HostNotAllowedError):
        handler.redirect_request(request, None, 302, "Found", {}, "https://evil.example/x")
    ok = handler.redirect_request(request, None, 302, "Found", {},
                                  pm.CLOB_BASE + "/prices-history?market=1")
    assert ok is not None and ok.full_url.startswith(pm.CLOB_BASE)
