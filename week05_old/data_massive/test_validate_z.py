"""Z 탐색의 과거 가격 채움과 미래 참조 방지 검사."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from week05_old.data_massive import validate_z as module


def fixture_rows():
    t = datetime(2026, 3, 25, 7, tzinfo=timezone.utc)
    receipt = datetime(2026, 11, 18, 5, tzinfo=timezone.utc)
    rows = {}
    for minute in (-29, -10, -1, 0, 1, 2, 3, 4, 5):
        start = t + timedelta(minutes=minute)
        price = 1.3000 + (minute + 30) * .0001
        rows[start] = dict(ticker="6BM6", start=start, end=start + timedelta(minutes=1),
                           received=receipt, open=price, high=price, low=price, close=price, volume=1)
    seed = dict(ticker="6BM6", start_utc=(t - timedelta(minutes=31)).isoformat(),
                close=1.2999, received_at=receipt.isoformat())
    return {"event_id": "cpi", "time": t, "release_datetime_kst": "2026-03-25T16:00:00+09:00"}, rows, seed


def test_only_past_price_fills_pre_window_and_receipt_is_preserved():
    event, rows, seed = fixture_rows()
    before = {moment: dict(row) for moment, row in rows.items()}
    view, filled = module.feature_view(event, rows, seed)
    assert len([bar for bar in view if bar.start < event["time"]]) == 30
    assert filled == 27
    assert view[0].close == seed["close"]
    assert view[0].volume == 0
    assert view[0].received_at.isoformat() == seed["received_at"]
    assert rows == before
    assert {bar.start for bar in view if bar.start >= event["time"]} == {moment for moment in rows if moment >= event["time"]}


def test_leading_gap_without_anchor_is_not_backfilled():
    event, rows, _ = fixture_rows()
    with pytest.raises(ValueError, match="NO_CAUSAL_PRE_WINDOW_ANCHOR"):
        module.feature_view(event, rows, None)


def test_future_or_wrong_contract_anchor_is_rejected():
    event, rows, seed = fixture_rows()
    seed["start_utc"] = event["time"].isoformat()
    with pytest.raises(ValueError, match="INVALID_CAUSAL"):
        module.feature_view(event, rows, seed)
    seed["start_utc"] = (event["time"] - timedelta(minutes=31)).isoformat()
    seed["ticker"] = "M6BM6"
    with pytest.raises(ValueError, match="INVALID_CAUSAL"):
        module.feature_view(event, rows, seed)


def test_z_filter_can_reject_without_reading_future_missing_bars(monkeypatch):
    event, rows, seed = fixture_rows()
    monkeypatch.setattr(module, "reaction", lambda *args: SimpleNamespace(z=.2))
    monkeypatch.setattr(module, "simulate", lambda *args: pytest.fail("필터를 통과하지 못한 사건에서 매매를 계산했습니다."))
    cost = module.cost_scenarios(1)["base"]
    result = module.replay_event(event, rows, "6B", seed, 1.5, cost)
    assert result["status"] == "NO_SIGNAL"
    assert result["reason"] == "SMALL_IMPULSE"
