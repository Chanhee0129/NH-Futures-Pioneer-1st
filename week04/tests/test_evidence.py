"""Evidence tooling: trade classification, validation-trade guards, the trade bundle,
event pages, the manifest, the day's bars/Z and the corrected signal time. Offline."""
from datetime import datetime, timedelta, timezone
import hashlib
import json

import pytest

from week04 import reporting
from week04.evidence import capture, daydata, figures, pages, trade_evidence, validation_trade

KST = timezone(timedelta(hours=9))
TRADE_ID = "smoke-test0001"
RAW_IDS = ["9000000001", "9000000002", "9000000003", "9000000004"]


def masked(value):
    return "ord_" + hashlib.sha256(value.encode()).hexdigest()[:10]


def ledger_rows():
    def row(event, at, phase, **extra):
        return {"event": event, "at": f"2026-11-12T10:00:{at}+09:00", "phase": phase, "candidate_id": TRADE_ID,
                "orders_sent": extra.pop("sent", 0), **extra}
    legs = [("A116C000", "SELL", 16, "entry"), ("A056C000", "BUY", 1, "entry"),
            ("A116C000", "BUY", 16, "exit"), ("A056C000", "SELL", 1, "exit")]
    orders = [{"id": RAW_IDS[i], "symbol": s, "side": side, "quantity": q, "scope": scope, "filled": q, "remaining": 0}
              for i, (s, side, q, scope) in enumerate(legs)]
    rows = [row("state_changed", "01.000000", "ENTERING", reason="entry_requested")]
    for i, (symbol, side, quantity, _) in enumerate(legs):
        rows.append(row("order_intent", f"0{2 + i}.000000", "ENTERING" if i < 2 else "EXITING",
                        intent={"symbol": symbol, "side": side, "quantity": quantity}, sent=i))
        rows.append(row("order_acknowledged", f"0{2 + i}.500000", "ENTERING" if i < 2 else "EXITING",
                        order_id=RAW_IDS[i], sent=i + 1))
        if i == 1:
            rows.append(row("state_changed", "04.000000", "OPEN", reason="both_legs_filled", sent=2))
    rows.append(row("state_changed", "09.000000", "CLOSED", reason="smoke_flatten_after_fill", sent=4,
                    orders=orders, flat_verified=True, recovery_required=False, fills_observed=34))
    return rows


def account(cash, fee, orders=()):
    return {"taken_at": "2026-11-12T10:01:00+09:00", "open_position_count": 0, "pending_order_count": 0,
            "order_history_count": len(orders), "positions": [], "order_history": list(orders),
            "deposit": {"ord_psb_tot_amt": str(cash), "fee": str(fee)}}


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("".join(json.dumps(row) + chr(10) for row in ledger_rows()), encoding="utf-8")
    prices = [211500.0, 842.9, 212000.0, 842.36]
    history = [{"order_id_masked": masked(RAW_IDS[i]), "fill_price": prices[i], "price_source": "fill",
                "exchange_filled_time": f"10:00:0{3 + i}.000"} for i in range(4)]
    pre, post = tmp_path / "pre.json", tmp_path / "post.json"
    pre.write_text(json.dumps(account(100_000_000, 0)), encoding="utf-8")
    post.write_text(json.dumps(account(99_886_019, 6981, history)), encoding="utf-8")
    run = tmp_path / "results" / "run1"
    run.mkdir(parents=True)
    (run / "summary.json").write_text(json.dumps({
        "candidate": {"candidate_id": TRADE_ID, "direction": "SHORT_SPREAD", "created_at": "2026-11-12T10:00:00+09:00",
                      "sizing": {"effective_beta": 1.2, "hedge_error": 0.04, "gross_notional": 76_000_000.0}},
        "hold_seconds": 20.0}), encoding="utf-8")
    monkeypatch.setattr(trade_evidence, "ENGINE_RESULTS", tmp_path / "results")
    monkeypatch.setattr(trade_evidence, "TRADES", tmp_path / "trades")
    record = trade_evidence.build(TRADE_ID, "run1", pre=pre, post=post, approval="test approval", ledger=ledger)
    return record, tmp_path, ledger


def test_smoke_trades_are_validation_and_never_count_as_strategy_performance():
    assert trade_evidence.classify("smoke-abc") == {
        "trade_category": "validation", "strategy_trade": False, "operator_approved_demo_validation": True,
        "counts_for_strategy_performance": False, "counts_for_execution_evidence": True}
    strategy = trade_evidence.classify("cand-abc")
    assert strategy["trade_category"] == "strategy" and strategy["counts_for_strategy_performance"] is True


def test_trade_bundle_reconciles_fills_with_the_account_and_hides_order_numbers(bundle):
    record, tmp_path, _ = bundle
    pnl = record["pnl"]
    assert pnl["gross_krw"] == pytest.approx(-107_000.0)
    assert pnl["net_computed_krw"] == pytest.approx(-113_981.41, abs=0.01)
    assert pnl["account_cash_change_krw"] == -113_981.0 and pnl["reconciled"] is True
    assert record["trade_category"] == "validation" and record["counts_for_strategy_performance"] is False
    assert [o["scope"] for o in record["orders"]] == ["entry", "entry", "exit", "exit"]
    assert record["orders"][0]["acknowledged_at"].endswith("10:00:02.500000+09:00")
    assert record["hold_seconds_requested"] == 20.0
    text = (tmp_path / "trades" / TRADE_ID / "trade.json").read_text(encoding="utf-8")
    assert not any(raw in text for raw in RAW_IDS)


def test_trade_bundle_does_not_invent_a_price_when_the_account_has_no_fill(bundle, tmp_path):
    _, base, ledger = bundle
    empty = base / "empty.json"
    empty.write_text(json.dumps(account(99_886_019, 6981)), encoding="utf-8")
    record = trade_evidence.build(TRADE_ID, "run1", pre=base / "pre.json", post=empty, ledger=ledger)
    assert record["pnl"]["gross_krw"] is None and record["pnl"]["net_computed_krw"] is None
    assert "reconciled" not in record["pnl"]
    assert all(o["fill_price"] is None and o["fill_source"] == "not found in account snapshot" for o in record["orders"])


def test_event_pages_cover_each_step_and_say_what_they_are(bundle):
    record, _, _ = bundle
    keys = [view[0] for view in pages.views(record)]
    assert keys == ["order_entry_legA", "order_entry_legB", "fill_confirmation", "exit_order", "exit_fill"]
    held = {"taken_at": "2026-11-12T10:00:05+09:00", "open_position_count": 2, "pending_order_count": 0,
            "positions": [{"symbol": "A116C000", "side": "SELL", "quantity": 16}], "order_history": [], "deposit": {}}
    with_open = pages.views(record, held)
    assert [view[0] for view in with_open][3] == "position_open"
    assert not any(view[0] == "position_open" for view in pages.views(record, {"error": "RuntimeError"}))
    page = pages._page(record, "제목", "부제", with_open[0][5])
    assert "HTS 화면이 아님" in page and "전략 신호 거래 아님" in page and "test approval" in page


def test_validation_trade_guards():
    flat = {"open_position_count": 0, "pending_order_count": 0}
    at = lambda hour, minute: datetime(2026, 11, 12, hour, minute, tzinfo=KST)
    assert validation_trade.refusal(at(13, 0), ["a"], flat) is None
    assert validation_trade.refusal(at(13, 0), ["a", "b"], flat) == "daily_validation_limit_reached"
    assert validation_trade.refusal(at(14, 41), [], flat) == "outside_validation_window"
    assert validation_trade.refusal(at(8, 59), [], flat) == "outside_validation_window"
    assert validation_trade.refusal(datetime(2026, 11, 14, 13, 0, tzinfo=KST), [], flat) == "outside_validation_window"
    assert validation_trade.refusal(at(13, 0), [], None) == "account_snapshot_missing"
    assert validation_trade.refusal(at(13, 0), [], {"open_position_count": 1, "pending_order_count": 0}) == "account_not_flat"
    assert validation_trade.refusal(at(13, 0), [], {"open_position_count": 0, "pending_order_count": 2}) == "account_not_flat"


def test_validation_round_trips_count_only_smoke_trades_that_sent_orders(bundle, tmp_path):
    _, _, ledger = bundle
    assert validation_trade.validation_round_trips("2026-11-12", ledger) == [TRADE_ID]
    assert validation_trade.validation_round_trips("2026-11-13", ledger) == []
    quiet = tmp_path / "quiet.jsonl"
    quiet.write_text(json.dumps({"candidate_id": "smoke-noorder", "at": "2026-11-12T10:00:00+09:00",
                                 "orders_sent": 0}) + chr(10), encoding="utf-8")
    assert validation_trade.validation_round_trips("2026-11-12", quiet) == []


def test_manifest_rows_keep_the_fixed_columns(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "EVIDENCE", tmp_path)
    row = capture.record({"file_name": "close_run/x.png", "event_type": "test", "unknown": "dropped",
                          "operator_approved_demo_validation": True})
    assert list(row) == capture.FIELDS and "unknown" not in row and row["strategy_trade"] == ""
    lines = (tmp_path / "screenshots_manifest.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0])["file_name"] == "close_run/x.png"
    header = (tmp_path / "screenshots_manifest.csv").read_text(encoding="utf-8-sig").splitlines()[0]
    assert header.split(",") == capture.FIELDS


def _pair(bar_end, a, b, kind="live_market", **quotes):
    return {"observed_at": bar_end, "data_kind": kind,
            "naver": {"symbol": "A116C000", "bar_end": bar_end, "close": a, **{k: v for k, v in quotes.items() if k in ("bid", "ask")}},
            "index": {"symbol": "A056C000", "bar_end": bar_end, "close": b}}


def _run(tmp_path, name, warmup, observations, events=()):
    folder = tmp_path / name
    folder.mkdir()
    for file, rows in (("warmup_history.jsonl", warmup), ("observations.jsonl", observations), ("events.jsonl", events)):
        (folder / file).write_text("".join(json.dumps(row) + chr(10) for row in rows), encoding="utf-8")
    return folder


def test_a_live_bar_is_never_replaced_by_a_rest_bar(tmp_path):
    stamp = lambda minute: f"2026-11-12T09:{minute:02d}:00+09:00"
    first = _run(tmp_path, "shadow_a", [_pair(stamp(1), 100.0, 10.0, "recorded_market"), _pair(stamp(2), 101.0, 10.0, "recorded_market")],
                 [_pair(stamp(2), 102.0, 10.1)])
    second = _run(tmp_path, "shadow_b", [_pair(stamp(2), 999.0, 9.0, "recorded_market"), _pair(stamp(3), 103.0, 10.2, "recorded_market"),
                                         _pair("2026-11-11T09:03:00+09:00", 1.0, 1.0, "recorded_market")], [])
    bars = daydata.minute_bars("20261112", [first, second])
    assert list(bars) == [stamp(1), stamp(2), stamp(3)]
    assert (bars[stamp(1)]["source"], bars[stamp(2)]["source"], bars[stamp(3)]["source"]) == ("rest", "ws", "rest")
    assert bars[stamp(2)]["a"] == 102.0


def test_recomputed_z_uses_only_the_previous_window():
    base = datetime(2026, 11, 12, 9, 0, tzinfo=KST)
    bars = {}
    for i in range(1, 12):
        key = (base + timedelta(minutes=i)).isoformat()
        bars[key] = {"a": 100.0 + (i % 3) * 0.1, "b": 10.0, "source": "ws"}
    last = (base + timedelta(minutes=12)).isoformat()
    bars[last] = {"a": 105.0, "b": 10.0, "source": "ws"}
    settings = {"beta": 1.0, "window": 10, "coverage": 0.8, "bar_seconds": 60}
    zs = daydata.z_series(bars, settings)
    assert (base + timedelta(minutes=8)).isoformat() not in zs  # fewer than 8 earlier bars
    assert zs[last]["samples"] == 10 and zs[last]["z"] > 10  # the jump is not in its own baseline
    # A hole in the window lowers the sample count instead of reaching further back.
    del bars[(base + timedelta(minutes=5)).isoformat()]
    assert daydata.z_series(bars, settings)[last]["samples"] == 9


def test_signal_time_is_the_evaluated_bar_not_the_last_baseline_bar(tmp_path):
    observed = "2026-11-12T10:28:19.426737+09:00"
    event = {"status": "observing", "reason": "below_entry_threshold", "first_failed_gate": "entry_signal",
             "observed_at": observed,
             "metrics": {"beta": 1.2, "spread": 0.001, "z_score": 1.28,
                         "baseline": {"last_bar_end": "2026-11-12T10:27:00+09:00", "samples": 60}}}
    row = _pair("2026-11-12T10:28:00+09:00", 100.0, 10.0)
    row["observed_at"] = observed
    folder = _run(tmp_path, "shadow_x", [], [row], [event])
    rows, _, _ = reporting.signal_rows(folder, {})
    assert rows[0][0] == "2026-11-12T10:28:00+09:00" and rows[0][2] == "2026-11-12T10:28:00+09:00"
    # Without the snapshot the minute of the observation is used, never the baseline's last bar.
    bare = _run(tmp_path, "shadow_y", [], [], [event])
    assert reporting.signal_rows(bare, {})[0][0][0] == "2026-11-12T10:28:00+09:00"


def test_major_signal_needs_fresh_data_and_an_entry_band_bar_or_a_candidate():
    from week04.evidence.signal_watch import major_signal
    state = {"data_as_of": {"stale": False, "latest_event_at": "2026-11-12T11:36:06+09:00"}, "run": {"name": "r"},
             "spread": {"z_score": -3.2, "entry_z": 2.0, "engine_status": "blocked", "engine_reason": "cost_exceeds_opportunity"},
             "signals": {}}
    key, text = major_signal(state)
    assert key == ("r", "entry_band", "2026-11-12T11:36") and "cost_exceeds_opportunity" in text
    assert major_signal({**state, "spread": {"z_score": 1.9, "entry_z": 2.0}}) is None
    assert major_signal({**state, "data_as_of": {"stale": True}}) is None
    assert major_signal({**state, "signals": {"last_candidate": {"candidate_id": "c1"}}})[0] == ("r", "candidate", "c1")
    assert major_signal(None) is None
    # The candidate of a validation trade must never be reported as a strategy signal.
    assert major_signal({**state, "signals": {"last_candidate": {"candidate_id": "smoke-1"}}}) is None
    assert major_signal({**state, "run": {"name": "domestic_demo_validation_x"}}) is None


def test_market_data_rendering_drops_account_like_fields():
    cleaned = capture._public({"last_pric": "1", "ac_no": "123", "Occurs1": [{"bid_pric": "2", "Token": "x"}]})
    assert cleaned == {"last_pric": "1", "Occurs1": [{"bid_pric": "2"}]}


def test_trades_of_two_categories_are_never_added_together():
    from week04.evidence.summary import split_pnl
    rows = [{"trade_id": "smoke-1", "trade_category": "validation", "net_computed_krw": -100.0, "orders_sent": 4},
            {"trade_id": "cand-1", "trade_category": "strategy", "net_computed_krw": 30.0, "orders_sent": 4},
            {"trade_id": "smoke-2", "trade_category": "validation", "net_computed_krw": -50.0, "orders_sent": 4}]
    split = split_pnl(rows)
    assert split["validation"]["net_krw"] == -150.0 and split["strategy"]["net_krw"] == 30.0
    assert split["validation"]["counts_for_strategy_performance"] is False
    assert "total" not in split and set(split) == {"strategy", "validation"}
    unknown = split_pnl([{"trade_id": "smoke-3", "trade_category": "validation", "net_computed_krw": None, "orders_sent": 4}])
    assert unknown["validation"]["net_krw"] is None  # an unpriced trade is not reported as zero


def test_chart_breaks_the_line_at_missing_minutes_and_reports_missing_data():
    base = datetime(2026, 11, 12, 9, 0, tzinfo=KST)
    data = [(base + timedelta(minutes=m), float(m)) for m in (0, 1, 2, 10, 11)]
    svg = figures.chart([("x", "#000", data)])
    path = svg.split('<path d="')[1].split('"')[0]
    assert path.count("M") == 2 and path.count("L") == 3
    assert "차트를 그리지 않았다" in figures.chart([("x", "#000", [])])
