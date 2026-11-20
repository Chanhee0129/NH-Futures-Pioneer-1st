"""호출 제한과 원본 분봉의 시각·누락 처리 회귀 검사."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json

import pytest
import requests

from week05_old.data_massive import collect as module


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeLimiter:
    def __init__(self):
        self.calls = 0
        self.delays = []

    def wait(self):
        self.calls += 1

    def defer(self, seconds):
        self.delays.append(seconds)


class FakeSession:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return next(self.responses)


def response(code=200, payload=None, headers=None):
    result = requests.Response()
    result.status_code = code
    result._content = json.dumps(payload if payload is not None else {"status": "OK", "results": []}).encode()
    result.headers.update(headers or {})
    return result


def test_rate_limit_survives_restart_and_stays_under_five_per_minute(tmp_path):
    clock = FakeClock()
    path = tmp_path / "rate.json"
    starts = []
    for _ in range(8):
        limiter = module.RateLimiter(path, clock.time, clock.sleep)
        limiter.wait()
        starts.append(clock.now)
    assert starts == [1000 + 13 * index for index in range(8)]
    assert all(starts[index + 5] - starts[index] > 60 for index in range(3))
    limiter.defer(120)
    module.RateLimiter(path, clock.time, clock.sleep).wait()
    assert clock.now == starts[-1] + 120


def test_retries_pagination_and_cache_share_rate_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "ROOT", tmp_path)
    key = "private_test_key"
    next_url = module.API + "/futures/v1/contracts?cursor=next&apiKey=" + key
    session = FakeSession([
        response(429, {"status": "ERROR"}, {"Retry-After": "120"}),
        response(payload={"status": "OK", "results": [{"ticker": "M6BZ4"}], "next_url": next_url}),
        response(),
    ])
    limiter = FakeLimiter()
    client = module.MassiveClient(key, session=session, limiter=limiter)
    pages = list(client.pages("/futures/v1/contracts", {"product_code": "M6B"}))
    assert len(pages) == 2
    assert limiter.calls == 3
    assert limiter.delays == [120]
    assert client.requests_sent == 3
    assert all("apiKey" not in url and key not in url for url, _ in session.calls)
    assert all(kwargs["headers"]["Authorization"] == "Bearer " + key for _, kwargs in session.calls)
    assert key not in "".join(path.read_text(encoding="utf-8") for path in tmp_path.rglob("*.json"))
    assert key not in (tmp_path / ".state" / "requests.jsonl").read_text(encoding="utf-8")
    assert list(client.pages("/futures/v1/contracts", {"product_code": "M6B"})) == pages
    assert limiter.calls == 3
    assert client.cache_hits == 2


@pytest.mark.parametrize("code", [200, 401, 403])
def test_permission_errors_are_not_retried_or_cached(tmp_path, monkeypatch, code):
    monkeypatch.setattr(module, "ROOT", tmp_path)
    session = FakeSession([response(code, {"status": "NOT_AUTHORIZED", "results": []})])
    limiter = FakeLimiter()
    client = module.MassiveClient("test_key", session=session, limiter=limiter)
    with pytest.raises(module.CollectionError, match="NOT_AUTHORIZED"):
        client.get("/futures/v1/contracts")
    assert limiter.calls == 1
    assert not list((tmp_path / ".cache").glob("*.json"))


def test_corrupt_cache_is_repaired(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "ROOT", tmp_path)
    limiter = FakeLimiter()
    session = FakeSession([response(), response()])
    client = module.MassiveClient("test_key", session=session, limiter=limiter)
    client.get("/futures/v1/contracts")
    cache = next((tmp_path / ".cache").glob("*.json"))
    cache.write_text('{"response": null}', encoding="utf-8")
    client.get("/futures/v1/contracts")
    assert client.requests_sent == 2
    assert json.loads(cache.read_text(encoding="utf-8"))["response"]["status"] == "OK"


def test_selects_active_outright_by_last_trade_date_with_null_type():
    class Client:
        def pages(self, path, params):
            assert params["active"] == "true"
            assert params["date"] == "2024-11-20"
            assert "type" not in params
            yield {"response": {"results": [
                {"ticker": "M6BH5", "last_trade_date": "2025-03-17", "type": None},
                {"ticker": "M6BZ4-M6BH5", "last_trade_date": "2024-12-16", "type": "single"},
                {"ticker": "M6BZ4", "last_trade_date": "2024-12-16", "type": None},
                {"ticker": "M6BX4", "last_trade_date": "2024-11-25", "type": None},
                {"ticker": "M6BU4", "last_trade_date": "2024-09-16"},
            ]}}
    moment = datetime(2024, 11, 20, 7, tzinfo=timezone.utc)
    assert module.select_contract(Client(), "M6B", moment)["ticker"] == "M6BZ4"


def test_missing_minutes_are_reported_and_download_receipt_is_preserved():
    t = datetime(2024, 11, 20, 7, tzinfo=timezone.utc)
    event = {"event_id": "cpi", "event_time": t}
    raw = []
    for offset in range(-30, 65):
        if offset == -5:
            continue
        raw.append({"window_start": int(module.timestamp_ns(t + timedelta(minutes=offset))),
                    "open": 1.25, "high": 1.26, "low": 1.24, "close": 1.25, "volume": 2})
    receipt = "2026-11-18T04:00:00+00:00"
    envelopes = [{"received_at": receipt, "response": {"results": raw + [raw[0]]}}]
    bars, duplicates, invalid = module.normalize_bars(envelopes, event, "M6B", "M6BZ4")
    report, missing = module.coverage(event, "M6B", {"ticker": "M6BZ4"}, bars, duplicates, invalid)
    assert report["received_minutes"] == 94
    assert report["duplicate_rows"] == 1
    assert report["status"] == "PARTIAL"
    assert not report["initial_33_complete"]
    assert len(missing) == 1
    assert missing[0]["start_utc"] == (t - timedelta(minutes=5)).isoformat()
    assert all(bar["received_at"] == receipt for bar in bars)
    assert bars[0]["start_kst"] == "2024-11-20T15:30:00+09:00"


def test_conflicting_bars_fail_instead_of_overwriting():
    t = datetime(2024, 11, 20, 7, tzinfo=timezone.utc)
    raw = {"window_start": int(module.timestamp_ns(t)), "open": 1.25,
           "high": 1.26, "low": 1.24, "close": 1.25, "volume": 2}
    envelope = {"received_at": t.isoformat(), "response": {"results": [raw, {**raw, "close": 1.26}]}}
    with pytest.raises(module.CollectionError, match="서로 다릅니다"):
        module.normalize_bars([envelope], {"event_id": "cpi", "event_time": t}, "M6B", "M6BZ4")


def test_rejects_foreign_pagination_host():
    with pytest.raises(module.CollectionError):
        module.safe_url("https://example.com/futures/v1/contracts")


def test_server_retry_date_is_respected(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "ROOT", tmp_path)
    now = datetime(2026, 11, 18, 4, tzinfo=timezone.utc)
    monkeypatch.setattr(module, "utc_now", lambda: now)
    later = format_datetime(now + timedelta(seconds=120), usegmt=True)
    limiter = FakeLimiter()
    session = FakeSession([response(429, {"status": "ERROR"}, {"Retry-After": later}), response()])
    client = module.MassiveClient("test_key", session=session, limiter=limiter)
    client.get("/futures/v1/contracts")
    assert limiter.delays == [120]


def test_another_collector_is_blocked_and_lock_is_released(tmp_path):
    path = tmp_path / "collector.lock"
    with module.collection_lock(path):
        with pytest.raises(module.CollectionError, match="다른 Massive"):
            with module.collection_lock(path):
                pytest.fail("동시 실행이 허용됐습니다.")
    with module.collection_lock(path):
        pass
