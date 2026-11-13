"""가상 시계·HTTP 응답으로 조회 제한 분류와 전송 간격을 확인한다."""
from datetime import datetime, timedelta, timezone
from email.message import Message
from email.utils import format_datetime
import io
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.demo_broker import (BrokerRateLimited, BrokerRejected, DemoPairBroker,
                                      UnknownOrderOutcome, _retry_after_seconds)
from opportunity.models import KST
from tests.test_demo_broker import Provider, Transport, page


class Clock:
    def __init__(self):
        self.elapsed = 0.0
        self.sleeps = []

    def now(self):
        return datetime(2026, 11, 9, 14, 0, tzinfo=KST) + timedelta(seconds=self.elapsed)

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.elapsed += seconds

    def monotonic(self):
        return self.elapsed


def broker(responses=None, **kwargs):
    clock = Clock()
    provider = Provider()
    transport = Transport(responses)
    events = []
    client = DemoPairBroker(session_provider=provider, transport=transport,
                            clock=clock.now, sleep=clock.sleep, monotonic=clock.monotonic,
                            emit=events.append, **kwargs)
    return client, clock, provider, transport, events


@pytest.mark.parametrize("status,body", [
    (429, {"errorCode": "EGW020"}),
    (429, {"message": "제한 응답 시험"}),
    (200, {"errorCode": "EGW020"}),
    (200, {"error": {"errorCode": "EGW020"}}),
])
def test_read_rate_limit_is_typed_and_never_retried_in_transport(status, body):
    client, clock, provider, transport, events = broker({"open-interest": (status, body)})
    with pytest.raises(BrokerRateLimited) as caught:
        client.positions()
    error = caught.value
    assert error.retryable is True
    assert error.retry_after_seconds == 5
    assert error.http_status == status
    assert error.api == "open-interest"
    assert len(transport.calls) == client.requests_attempted == provider.calls == 1
    assert client.orders_sent == client.cancels_sent == 0
    assert not clock.sleeps
    assert client.last_request["codes"] == next(
        event["codes"] for event in events if event["status"] == "broker_response")
    assert "FAKE_TEST_TOKEN" not in json.dumps(events) + str(error)


def test_cooldown_defers_other_read_without_sleep_authentication_or_transmission():
    client, clock, provider, transport, _ = broker(
        {"open-interest": [(429, {"errorCode": "EGW020"}), (200, page([]))]})
    with pytest.raises(BrokerRateLimited):
        client.positions()
    with pytest.raises(BrokerRateLimited) as immediate:
        client.orders()
    assert immediate.value.retry_after_seconds == 5
    clock.elapsed += 4
    with pytest.raises(BrokerRateLimited) as later:
        client.positions()
    assert later.value.retry_after_seconds == 1
    assert len(transport.calls) == provider.calls == client.requests_attempted == 1
    assert clock.sleeps == []
    clock.elapsed += 1
    assert client.positions() == []
    assert len(transport.calls) == provider.calls == client.requests_attempted == 2


def test_default_throttle_spaces_requests_one_second_apart():
    client, clock, _, transport, _ = broker()
    times = []
    original = client.transport

    def capture(*args):
        times.append(clock.monotonic())
        return original(*args)

    client.transport = capture
    client.positions()
    client.orders()
    client.positions()
    assert client.min_request_interval == 1.0
    assert times == [0.0, 1.0, 2.0]
    assert clock.sleeps == [1.0, 1.0]
    assert len(transport.calls) == 3


@pytest.mark.parametrize("name", ["order", "cancel"])
@pytest.mark.parametrize("status,error_type", [(429, UnknownOrderOutcome), (200, BrokerRejected)])
def test_mutation_rate_response_does_not_enable_retry(name, status, error_type):
    client, _, _, transport, _ = broker({name: (status, {"errorCode": "EGW020"})},
                                        orders_enabled=True)
    with pytest.raises(error_type) as caught:
        if name == "order":
            client.send_order("A116B000", "BUY", 2)
        else:
            client.cancel_order({"id": "123", "symbol": "A116B000", "side": "BUY", "remaining": 1})
    assert not isinstance(caught.value, BrokerRateLimited)
    assert not getattr(caught.value, "retryable", False)
    assert len(transport.calls) == client.requests_attempted == 1
    assert client.orders_sent == int(name == "order")
    assert client.cancels_sent == int(name == "cancel")


class Response(io.BytesIO):
    def __init__(self, body, retry_after):
        super().__init__(body)
        self.headers = Message()
        self.headers["Retry-After"] = retry_after

    def getcode(self):
        return 429


@pytest.mark.parametrize("header,expected", [("12", 12), ("0", 1), ("1.5", 1.5)])
@pytest.mark.parametrize("body", [b'{"errorCode":"EGW020"}', b"not-json"])
def test_http_retry_after_is_numeric_and_survives_non_json_limit_body(monkeypatch, header, expected, body):
    client, clock, _, _, _ = broker()
    response = Response(body, header)
    opener = type("Opener", (), {"open": lambda self, *args, **kwargs: response})()
    monkeypatch.setattr("urllib.request.build_opener", lambda *args: opener)
    client.transport = client._http
    with pytest.raises(BrokerRateLimited) as caught:
        client.positions()
    assert caught.value.retry_after_seconds == expected
    assert client.last_request["retry_after_seconds"] == expected
    assert "Retry-After" not in client.last_request
    assert clock.sleeps == []


def test_retry_after_http_date_uses_aware_clock():
    clock = Clock()
    date = format_datetime((clock.now() + timedelta(seconds=17)).astimezone(timezone.utc), usegmt=True)
    assert _retry_after_seconds(date, clock.now()) == 17


@pytest.mark.parametrize("value", [None, "", "NaN", "Infinity", "-4", "invalid-date"])
def test_invalid_retry_after_uses_no_untrusted_header_value(value):
    assert _retry_after_seconds(value, Clock().now()) is None
