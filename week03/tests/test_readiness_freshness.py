"""Read-only audit checks; no external requests, credentials or broker calls."""
import asyncio
from datetime import datetime, timedelta, timezone
import json

import pytest

from week03.scripts import audit_political_freshness as audit

AT = datetime(2026, 11, 3, 13, 42, 48, tzinfo=timezone.utc)


def market():
    return dict(id="562793", outcomes='["Yes", "No"]',
                clobTokenIds=json.dumps([audit.ASSET, "no-token"]),
                outcomePrices='["0.775", "0.225"]', conditionId=audit.CONDITION,
                question="Will the Democratic Party win the Senate in 2026?",
                description="Fixture resolution criteria, not a live market record.",
                active=True, closed=False, acceptingOrders=True, updatedAt=AT.isoformat())


def book():
    return dict(event_type="book", asset_id=audit.ASSET, market=audit.CONDITION,
                timestamp=str(int((AT - timedelta(seconds=1)).timestamp() * 1000)),
                bids=[{"price": "0.77", "size": "5"}],
                asks=[{"price": "0.78", "size": "6"}])


def test_recent_metadata_is_never_source_price_freshness():
    row = audit.metadata(market())
    assert row["display_probability"] == .775
    assert row["metadata_updated_at"] == AT.isoformat()
    assert row["source_price_freshness_verified"] is False


@pytest.mark.parametrize("field,value", [
    ("id", "wrong"), ("conditionId", "changed"),
    ("clobTokenIds", '["wrong", "no-token"]'),
    ("outcomes", '["Republican", "Democratic"]'),
    ("question", "Will the Republican Party win the Senate in 2026?"),
    ("description", ""), ("outcomePrices", '["NaN", "0"]'),
    ("outcomePrices", '["1.1", "0"]'),
])
def test_changed_identity_or_invalid_probability_rejected(field, value):
    row = market(); row[field] = value
    with pytest.raises(ValueError):
        audit.metadata(row)


def test_explicit_yes_mapping_not_outcome_array_position():
    row = market()
    row.update(outcomes='["No", "Yes"]', outcomePrices='["0.225", "0.775"]',
               clobTokenIds=json.dumps(["no-token", audit.ASSET]))
    assert audit.metadata(row)["display_probability"] == .775


def test_valid_book_proves_sample_timestamp_only_not_order_permission():
    row = audit.book_quality(book(), audit.metadata(market()), AT)
    assert row["source_age_seconds"] == 1
    assert row["midpoint"] == .775
    assert row["source_timestamp_sample_verified"] is True
    assert row["order_authority"] is False
    assert "not last price-change" in row["interpretation"]


@pytest.mark.parametrize("field,value", [
    ("timestamp", None), ("timestamp", "1793713367"),
    ("timestamp", str(int((AT + timedelta(seconds=1)).timestamp()*1000))),
    ("timestamp", str(int((AT - timedelta(seconds=16)).timestamp()*1000))),
    ("asset_id", "no-token"), ("market", "house"), ("event_type", "price_change"),
    ("bids", []), ("asks", []),
    ("bids", [{"price": ".79", "size": "1"}]),
    ("bids", [{"price": ".60", "size": "1"}]),
    ("bids", [{"price": ".77", "size": "0"}]),
    ("bids", [{"price": "NaN", "size": "1"}]),
])
def test_ineligible_book_sample_rejected(field, value):
    row = book(); row[field] = value
    with pytest.raises(ValueError):
        audit.book_quality(row, audit.metadata(market()), AT)


@pytest.mark.parametrize("field,value", [
    ("active", False), ("closed", True), ("accepting_orders", False)
])
def test_inactive_market_cannot_validate_book(field, value):
    selection = audit.metadata(market()); selection[field] = value
    with pytest.raises(ValueError, match="market_not_active"):
        audit.book_quality(book(), selection, AT)


def test_http_451_stops_after_one_attempt_without_redirect_proxy_or_retry(monkeypatch):
    from websockets.datastructures import Headers
    from websockets.exceptions import InvalidStatus
    from websockets.http11 import Response
    attempts = []

    class BlockedConnection:
        def __init__(self, uri, **kwargs):
            attempts.append((uri, kwargs))

        async def __aenter__(self):
            exc = InvalidStatus(Response(451, "Unavailable For Legal Reasons", Headers(),
                body=b'{"error_category":"legal","retryable":false}'))
            assert self.process_redirect(exc) is exc
            raise exc

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr("websockets.asyncio.client.connect", BlockedConnection)
    result = asyncio.run(audit.probe(audit.metadata(market()), 1))
    assert len(attempts) == 1
    assert attempts[0][0] == audit.WS and attempts[0][1]["proxy"] is None
    assert result["status"] == "HTTP_451"
    assert result["provider_error"]["retryable"] is False
    assert result["valid_books"] == [] and result["order_authority"] is False


def test_audit_artifacts_are_exclusive_and_finite(tmp_path):
    path = tmp_path / "audit.json"
    audit.save(path, {"orders_sent": 0, "auto_demo_ready": "BLOCKED"})
    assert json.loads(path.read_text())["orders_sent"] == 0
    with pytest.raises(FileExistsError):
        audit.save(path, {})
