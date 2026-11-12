"""운영 대시보드(week04/dashboard)의 오프라인 검사. 값은 모두 가짜 테스트 자료이며 NH 접속은 없다."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import urllib.error
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "week04" / "Opportunity Engine"
for entry in (str(ROOT), str(ENGINE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from week04.dashboard import console, control, server, state as dashboard_state
from week04.dashboard.state import StateCache, build_state, latest_run_dir, mask, tail_rows

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 12, 10, 0, 30, tzinfo=KST)  # 목요일 장중
STOCK, INDEX = "A116C000", "A056C000"
SETTINGS = {
    "naver": {"symbol": STOCK, "name": "삼성전자 주식선물 2026-12", "multiplier": 10.0, "tick_size": 500.0,
              "fee_per_contract": None, "max_contracts": 30, "contract_month": "2026-12",
              "expiry_date": "2026-12-10", "fee_rate": 8.5e-05},
    "index": {"symbol": INDEX, "name": "미니코스피200 선물 2026-12", "multiplier": 50000.0, "tick_size": 0.02,
              "fee_per_contract": None, "max_contracts": 1, "contract_month": "2026-12",
              "expiry_date": "2026-12-10", "fee_rate": 1.45e-05},
    "bar_seconds": 60, "entry_z": 2.0, "exit_z": 0.5, "stop_z": 3.5, "max_gross_notional": 100000000.0,
    "max_holding_seconds": 1800, "max_stream_delay_seconds": 5.0,
    "entry_start": "09:00", "entry_cutoff": "15:00", "flatten_time": "15:30",
}


def at(clock):
    return f"2026-11-12T{clock}+09:00"


def write_jsonl(path, rows, compact=True):
    separators = (",", ":") if compact else (", ", ": ")
    path.write_text("".join(json.dumps(row, ensure_ascii=False, separators=separators) + "\n" for row in rows),
                    encoding="utf-8")


def order(identifier, symbol, side, quantity, scope, price):
    return {"id": identifier, "symbol": symbol, "side": side, "quantity": quantity, "scope": scope,
            "filled": quantity, "remaining": 0, "cancelled": 0, "observed": True, "cancel_sent": False,
            "verified_price": price}


def ledger_row(event, clock, phase, candidate, orders, **extra):
    return {"event": event, "at": at(clock), "execution_mode": "simulated_broker", "phase": phase, "state": phase,
            "reason": extra.pop("reason", "ready"), "position_active": phase not in ("IDLE", "CLOSED"),
            "recovery_required": phase == "RECOVERY_REQUIRED", "candidate_id": candidate,
            "order_attempts": extra.pop("orders_sent", 0), "orders_sent": extra.get("sent", 0),
            "cancel_attempts": 0, "flat_verified": phase == "CLOSED", "gross_pnl_krw": None, "fees_krw": None,
            "net_pnl_krw": None, "fees_estimated": True, "fills_observed": sum(o["filled"] for o in orders),
            "orders": orders, **extra}


def metrics(z):
    return {"beta": 1.2, "r_squared": 0.8, "beta_source": "daily_returns", "spread": 0.0031, "z_score": z,
            "baseline": {"mean": 0.001, "std": 0.0017, "samples": 60}}


def make_run(directory, *, mode="paper", finished=False):
    """장중에 가상 포지션을 보유한 SHADOW 실행 폴더를 손으로 만든다."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "settings_used.json").write_text(json.dumps(SETTINGS, ensure_ascii=False), encoding="utf-8")
    events = [
        {"status": "operator_control_ready", "pipeline_mode": mode, "command_file": "control_commands.jsonl",
         "entries_halted": False, "observed_at": at("09:00:01")},
        {"status": "blocked", "reason": "cost_exceeds_opportunity", "first_failed_gate": "trade_check",
         "metrics": metrics(2.31), "observed_at": at("09:44:05")},
        {"status": "candidate", "reason": "spread_excursion", "first_failed_gate": None, "metrics": metrics(2.6),
         "candidate": {"candidate_id": "cand-2"}, "observed_at": at("09:49:05")},
        {"status": "decision_requested", "reason": "candidate_submitted", "candidate_id": "cand-2",
         "observed_at": at("09:49:05")},
        {"status": "execution_candidate_blocked", "reason": "llm_approval_required", "candidate_id": "cand-2",
         "execution_mode": "simulated_broker", "observed_at": at("09:49:05")},
        {"status": "observing", "reason": "below_entry_threshold", "first_failed_gate": "entry_signal",
         "metrics": metrics(1.25), "observed_at": at("10:00:05")},
    ] + [{"status": "quote_refreshed", "reason": "latest_quotes_updated", "observed_at": at(f"10:00:{second:02d}")}
         for second in range(6, 30)]
    write_jsonl(directory / "events.jsonl", events)

    def observation(clock, bar):
        def leg(symbol, close, bid, ask):
            return {"symbol": symbol, "bar_end": at(bar), "close": close, "volume": 10, "bid": bid, "ask": ask,
                    "bid_qty": 5, "ask_qty": 7, "quote_time": at(clock)}
        return {"observed_at": at(clock), "data_kind": "live_market", "source": "NH_DOMESTIC_DEMO_WS",
                "naver": leg(STOCK, 209500.0, 209000.0, 209500.0), "index": leg(INDEX, 841.0, 841.0, 841.1)}

    write_jsonl(directory / "observations.jsonl",
                [observation("09:58:05", "09:58:00"), observation("09:59:05", "09:59:00"),
                 observation("10:00:05", "10:00:00"), observation("10:00:29", "10:00:00")])
    write_jsonl(directory / "ws_messages.jsonl", [{"received_at": at("10:00:29.800000"), "message": {"header": {}}}])
    write_jsonl(directory / "candidates.jsonl", [{
        "candidate_id": "cand-2", "created_at": at("09:49:05"), "expires_at": at("09:49:35"),
        "direction": "SHORT_SPREAD", "signal": {"z_score": 2.6},
        "legs": [{"symbol": STOCK, "side": "SELL", "quantity": 4}, {"symbol": INDEX, "side": "BUY", "quantity": 1}],
        "trade_estimate": {"gross_notional": 50400000.0, "round_trip_cost": 31000.0,
                           "net_profit_if_target_reached": 52000.0}}])
    write_jsonl(directory / "llm_decisions.jsonl", [{
        "candidate_id": "cand-2", "decision_id": "dec-2", "decision": "ENTER", "reason": "근거 요약",
        "model_version": "mock:decision-v1", "synthetic": True, "evidence": [{}],
        "received_at": at("09:49:06")}])
    first = [order("1", STOCK, "SELL", 5, "entry", 208000.0), order("2", INDEX, "BUY", 1, "entry", 839.0),
             order("3", STOCK, "BUY", 5, "exit", 208200.0), order("4", INDEX, "SELL", 1, "exit", 838.9)]
    second = [order("5", STOCK, "SELL", 4, "entry", 210000.0), order("6", INDEX, "BUY", 1, "entry", 840.0)]
    write_jsonl(directory / "execution.jsonl", [
        ledger_row("executor_started", "09:00:01", "IDLE", None, []),
        ledger_row("state_changed", "09:20:00", "OPEN", "cand-1", first[:2], sent=2, reason="both_legs_filled"),
        {**ledger_row("state_changed", "09:40:00", "CLOSED", "cand-1", first, sent=4, reason="spread_target"),
         "gross_pnl_krw": -15000.0, "fees_krw": 2500.0, "net_pnl_krw": -17500.0},
        ledger_row("state_changed", "09:50:00", "ENTERING", "cand-2", [], sent=4, reason="entry_requested"),
        ledger_row("state_changed", "09:50:01", "OPEN", "cand-2", second, sent=6, reason="both_legs_filled"),
        {**ledger_row("account_reconciled", "10:00:28", "OPEN", "cand-2", second, sent=6, reason="both_legs_filled"),
         "positions_match": True},
    ], compact=False)
    if finished:
        (directory / "summary.json").write_text(json.dumps({"pipeline_mode": mode, "error": None, "success": True}),
                                                encoding="utf-8")
    stamp = NOW.timestamp() - 0.5
    for path in directory.iterdir():
        os.utime(path, (stamp, stamp))
    return directory


@pytest.fixture
def shadow(tmp_path):
    return make_run(tmp_path / "shadow_run")


@pytest.fixture(scope="module")
def rehearsal(tmp_path_factory):
    """엔진의 외부 접속 없는 합성 리허설 결과 폴더."""
    from opportunity import pipeline_commands
    base = tmp_path_factory.mktemp("rehearsal")
    args = SimpleNamespace(mode="rehearsal", llm_provider="mock", mock_decision="ENTER", config=None, env_file=None,
                           llm_evidence=None, llm_risk_config=None, duration=1800, demo_orders=False, warmup=False,
                           history_reference=None, output=str(base / "run"))
    directory, summary = pipeline_commands.run_pipeline(args, base)
    assert summary["success"], summary
    return Path(directory)


def missing_strategy(tmp_path):
    return tmp_path / "no_selected_strategy.json"


def test_state_from_offline_rehearsal_run_folder(rehearsal, tmp_path):
    state = build_state(rehearsal, selected_strategy_path=missing_strategy(tmp_path))
    json.dumps(state, allow_nan=False)
    assert state["mode"]["label"] == "BACKTEST" and state["mode"]["real_broker_orders"] is False
    assert state["run"]["status"] == "finished" and state["run"]["success"] is True
    assert state["connection"]["websocket"]["state"] == "NOT_APPLICABLE"
    assert state["executor"]["phase"] == "CLOSED" and state["executor"]["flat_verified"] is True
    assert state["positions"]["flat"] is True
    assert state["counts"]["bars"] == 84 and state["counts"]["candidates"] == 1
    assert state["counts"]["llm_decisions"] == 1 and state["counts"]["llm_reviews_requested"] == 1
    assert state["counts"]["orders_sent"] == 4 and state["counts"]["fills_observed"] == 12
    assert state["pnl"]["realized_net_krw"] == -15000.0 and state["pnl"]["fees_krw"] == 3000.0
    assert state["pnl"]["daily_net_krw"] == -15000.0 and state["pnl"]["closed_trades"] == 1
    assert state["signals"]["last_candidate"]["direction"] == "SHORT_SPREAD"
    assert state["signals"]["recent_rejections"][-1]["gate"] == "trade_check"
    assert state["llm"]["last_decision"]["decision"] == "ENTER"
    assert state["spread"]["z_score"] == pytest.approx(2.7259908621257103)
    assert state["strategy"] == {"selected": False, "label": "미선정", "path": str(missing_strategy(tmp_path))}
    assert state["controls"]["channel_available"] is False  # 종료된 실행에는 명령을 보낼 수 없다.
    assert state["instruments"]["stock"]["symbol"] == "SYN_NAVER"


def test_state_from_live_like_shadow_folder(shadow, tmp_path):
    state = build_state(shadow, selected_strategy_path=missing_strategy(tmp_path), now=NOW)
    json.dumps(state, allow_nan=False)
    assert state["mode"] == {"label": "SHADOW", "engine_mode": "paper", "source": "operator_control_ready",
                             "note": "실제 시세·가상 주문 (NH 계좌 주문 없음)", "real_broker_orders": False}
    assert state["run"]["status"] == "active" and state["data_as_of"]["stale"] is False
    assert state["connection"]["websocket"]["state"] == "CONNECTED"
    assert state["connection"]["websocket"]["last_message_age_seconds"] == pytest.approx(0.2)
    assert state["connection"]["rest_api"]["state"] == "NOT_USED"
    assert state["session"]["state"] == "ENTRY_OPEN" and state["session"]["next_boundary"]["name"] == "entry_cutoff"
    assert state["instruments"]["contract_month"] == "2026-12"
    stock = state["quotes"]["stock"]
    assert (stock["last"], stock["bid"], stock["ask"], stock["quote_age_seconds"]) == (209500.0, 209000.0, 209500.0, 1.0)
    assert state["quotes"]["index"]["ask"] == 841.1
    assert state["spread"]["z_score"] == 1.25 and state["spread"]["age_seconds"] == 25.0
    assert state["engine"]["status"] == "observing" and state["engine"]["gate"] == "entry_signal"
    assert [(row["status"], row["gate"]) for row in state["signals"]["recent_rejections"]] == [("blocked", "trade_check")]
    assert state["signals"]["last_candidate"]["candidate_id"] == "cand-2"
    assert state["executor"]["phase"] == "OPEN" and state["executor"]["opened_at"] == at("09:50:01")
    assert state["executor"]["last_account_reconciled"] == {"at": at("10:00:28"), "positions_match": True}
    assert [(leg["symbol"], leg["net_quantity"], leg["side"]) for leg in state["positions"]["legs"]] == [
        (STOCK, -4, "SHORT"), (INDEX, 1, "LONG")]
    # 매도 4계약 210,000 → 매도호가 209,500, 매수 1계약 840.0 → 매수호가 841.0
    assert state["pnl"]["unrealized_gross_krw"] == pytest.approx(20000.0 + 50000.0)
    fees = 4 * 209500.0 * 10 * 8.5e-05 + 841.0 * 50000 * 1.45e-05
    assert state["pnl"]["estimated_exit_fees_krw"] == pytest.approx(fees)
    assert state["pnl"]["realized_net_krw"] == -17500.0 and state["pnl"]["fees_krw"] == 2500.0
    assert state["pnl"]["daily_net_krw"] == pytest.approx(-17500.0 + 70000.0 - fees)
    assert state["pnl"]["session_date"] == "2026-11-12" and state["pnl"]["simulated"] is True
    assert state["risk"]["gross_notional_in_use"] == pytest.approx(4 * 209500.0 * 10 + 841.1 * 50000)
    assert state["risk"]["gross_notional_remaining"] == pytest.approx(1e8 - (4 * 209500.0 * 10 + 841.1 * 50000))
    assert [(leg["held"], leg["remaining"]) for leg in state["risk"]["legs"]] == [(4, 26), (1, 0)]
    assert state["risk"]["holding_elapsed_seconds"] == 629.0
    assert state["risk"]["holding_limit_at"] == at("10:20:01")
    assert state["next_check"]["kind"] == "next_bar_evaluation" and state["next_check"]["at"] == at("10:01:05")
    assert state["counts"] == {"bars": 3, "observations": 4, "candidates": 1, "llm_reviews_requested": 1,
                               "llm_decisions": 1, "llm_calls": None, "orders_sent": 6, "fills_observed": 17,
                               "closed_trades": 1, "events": 30, "index_complete": True}
    assert state["last_error"] is None
    assert state["controls"]["channel_available"] is True and state["controls"]["entries_halted"] is False
    assert state["data_as_of"]["latest_event_at"] == at("10:00:29")
    assert state["data_as_of"]["files"]["events.jsonl"]["age_seconds"] == 0.5


def test_unknown_values_stay_none_and_stale_data_is_flagged(shadow, tmp_path, monkeypatch):
    monkeypatch.delenv("WEEK04_MAX_POSITION_LOSS_KRW", raising=False)
    later = build_state(shadow, selected_strategy_path=missing_strategy(tmp_path), now=NOW + timedelta(seconds=90))
    assert later["run"]["status"] == "stale" and later["data_as_of"]["stale"] is True
    assert later["data_as_of"]["stale_reason"] == "no_recent_writes"
    assert later["connection"]["websocket"]["state"] == "SILENT"
    assert later["next_check"]["kind"] != "next_bar_evaluation"  # 멈춘 실행의 다음 분봉 시각을 지어내지 않는다.
    assert later["risk"]["max_position_loss_krw"] is None and later["risk"]["position_loss_remaining_krw"] is None
    assert later["counts"]["llm_calls"] is None
    monkeypatch.setenv("WEEK04_MAX_POSITION_LOSS_KRW", "100000")
    limited = build_state(shadow, selected_strategy_path=missing_strategy(tmp_path), now=NOW)
    assert limited["risk"]["max_position_loss_krw"] == 100000.0
    assert limited["risk"]["position_loss_remaining_krw"] == 100000.0  # 미실현 이익이면 한도는 그대로다.


def test_truncated_last_lines_are_ignored(shadow, tmp_path):
    before = build_state(shadow, selected_strategy_path=missing_strategy(tmp_path), now=NOW)
    for name, fragment in (("events.jsonl", '{"status":"observing","metrics":{"z_score":9.9'),
                           ("observations.jsonl", '{"observed_at":"2026-11-12T10:00:30+09:00","naver":{"symbol"'),
                           ("execution.jsonl", '{"event": "state_changed", "phase": "RECOVERY_REQ'),
                           ("candidates.jsonl", '{"candidate_id": "cand-3", "created'),
                           ("llm_decisions.jsonl", "{\"decision\": \"REJ"),
                           ("ws_messages.jsonl", '{"received_at":"2026-11-12T10:0')):
        with (shadow / name).open("ab") as handle:
            handle.write(fragment.encode("utf-8"))
        stamp = NOW.timestamp() - 0.5
        os.utime(shadow / name, (stamp, stamp))
    (shadow / "control_commands.jsonl").write_bytes(b'{"command": "halt_entries", "id": "tr')
    after = build_state(shadow, selected_strategy_path=missing_strategy(tmp_path), now=NOW)
    for key in ("spread", "quotes", "executor", "positions", "pnl", "signals", "llm", "counts", "connection"):
        assert after[key] == before[key], key
    assert after["controls"]["commands"] == []
    # 깨진 줄이 중간에 있어도 나머지를 읽는다.
    with (shadow / "events.jsonl").open("ab") as handle:
        handle.write(b'\n\xff\xfe garbage\n[1,2]\n{"status":"observing","reason":"below_entry_threshold",'
                     b'"metrics":{"z_score":0.4},"observed_at":"2026-11-12T10:00:30+09:00"}\n')
    assert build_state(shadow, selected_strategy_path=missing_strategy(tmp_path), now=NOW)["spread"]["z_score"] == 0.4


def test_missing_files_and_missing_folder_do_not_raise(tmp_path):
    empty = tmp_path / "empty_run"
    empty.mkdir()
    state = build_state(empty, selected_strategy_path=missing_strategy(tmp_path), now=NOW)
    json.dumps(state, allow_nan=False)
    assert state["run"]["status"] == "not_started" and state["data_as_of"]["stale"] is True
    assert state["mode"]["label"] is None and state["mode"]["real_broker_orders"] is None
    for key in ("quotes", "spread", "engine", "executor", "positions", "last_error"):
        assert state[key] is None, key
    assert state["counts"]["bars"] is None and state["counts"]["orders_sent"] is None
    assert state["pnl"]["realized_net_krw"] is None and state["pnl"]["daily_net_krw"] is None
    assert state["controls"]["channel_available"] is False
    assert "미확인" in console.render_text(state) or "기록 없음" in console.render_text(state)

    gone = build_state(tmp_path / "does_not_exist", selected_strategy_path=missing_strategy(tmp_path), now=NOW)
    json.dumps(gone, allow_nan=False)
    assert gone["run"]["status"] == "missing" and gone["mode"] is None
    assert "실행 폴더를 찾지 못했습니다" in console.render_text(gone)
    assert build_state(None, selected_strategy_path=missing_strategy(tmp_path))["run"]["status"] == "missing"

    partial = tmp_path / "only_settings"
    partial.mkdir()
    (partial / "settings_used.json").write_text("{not json", encoding="utf-8")
    (partial / "events.jsonl").write_bytes(b"")
    assert build_state(partial, selected_strategy_path=missing_strategy(tmp_path), now=NOW)["instruments"]["stock"] is None


@pytest.mark.parametrize("moment, expected", [
    (datetime(2026, 11, 14, 10, 0, tzinfo=KST), "CLOSED_WEEKEND"),
    (datetime(2026, 11, 12, 8, 59, tzinfo=KST), "PRE_OPEN"),
    (datetime(2026, 11, 12, 9, 0, tzinfo=KST), "ENTRY_OPEN"),
    (datetime(2026, 11, 12, 15, 0, tzinfo=KST), "ENTRY_CLOSED"),
    (datetime(2026, 11, 12, 15, 30, tzinfo=KST), "FLATTEN_ONLY"),
    (datetime(2026, 11, 12, 15, 45, tzinfo=KST), "CLOSED"),
])
def test_session_state_follows_kst_clock_and_run_config(shadow, tmp_path, moment, expected):
    state = build_state(shadow, selected_strategy_path=missing_strategy(tmp_path), now=moment)
    assert state["session"]["state"] == expected
    assert state["session"]["regular_session"] == "09:00-15:45"


def test_selected_strategy_is_shown_and_secrets_are_masked(shadow, tmp_path):
    selected = tmp_path / "selected_strategy.json"
    selected.write_text(json.dumps({
        "strategy_id": "S-07", "strategy_name": "삼성전자-미니 Z 2.0", "live_mode": "SHADOW",
        "factor_gate": {"name": "vol_regime", "max": 1.5}, "parameters": {"entry_z": 2.0, "api_key": "FAKE-KEY-123456"},
        "note": "계좌 123-45-678901 은 가짜 테스트 값"}, ensure_ascii=False), encoding="utf-8")
    rows = [json.loads(line) for line in (shadow / "llm_decisions.jsonl").read_text(encoding="utf-8").splitlines()]
    rows[-1]["reason"] = "계좌 123-45-678901 Bearer abcdefghijklmnop 참고"
    write_jsonl(shadow / "llm_decisions.jsonl", rows)
    state = build_state(shadow, selected_strategy_path=selected, now=NOW)
    strategy = state["strategy"]
    assert strategy["selected"] is True and strategy["strategy_id"] == "S-07" and strategy["live_mode"] == "SHADOW"
    assert strategy["factor_gate"] == {"name": "vol_regime", "max": 1.5}
    assert strategy["parameters"] == {"entry_z": 2.0, "api_key": "***56"}
    dumped = json.dumps(state, ensure_ascii=False)
    assert "123-45-678901" not in dumped and "abcdefghijklmnop" not in dumped and "FAKE-KEY-123456" not in dumped
    assert mask({"access_token": "tok_secret_value", "nested": [{"account_no": "12345678901"}], "z": 1.5}) == {
        "access_token": "***ue", "nested": [{"account_no": "***01"}], "z": 1.5}
    assert "삼성전자-미니 Z 2.0" in console.render_text(state)


def test_demo_mode_uses_shared_ledger_and_only_rows_of_this_run(tmp_path):
    run = make_run(tmp_path / "demo_run", mode="demo")
    (run / "execution.jsonl").unlink()
    ledger = tmp_path / "domestic_demo_execution_state.jsonl"
    closed = [order("11", STOCK, "BUY", 2, "entry", 200000.0), order("12", STOCK, "SELL", 2, "exit", 200500.0)]
    rows = [
        # 이 실행 시작(설정 파일 기록 시각) 전에 끝난 같은 날의 다른 실행
        {**ledger_row("state_changed", "08:59:00", "CLOSED", "old-1", closed, sent=2), "execution_mode": "domestic_demo",
         "gross_pnl_krw": 10000.0, "fees_krw": 700.0, "net_pnl_krw": 9300.0},
        {**ledger_row("executor_started", "10:00:29.900000", "IDLE", None, []), "execution_mode": "domestic_demo"},
    ]
    write_jsonl(ledger, rows, compact=False)
    state = build_state(run, ledger_path=ledger, selected_strategy_path=missing_strategy(tmp_path), now=NOW)
    assert state["mode"]["label"] == "DEMO" and state["mode"]["real_broker_orders"] is True
    assert state["executor"]["phase"] == "IDLE" and state["executor"]["orders_sent"] == 0
    assert state["positions"]["flat"] is True and state["counts"]["fills_observed"] == 0
    assert state["pnl"]["scope"] == "shared_demo_ledger_same_date"
    assert state["pnl"]["realized_net_krw"] == 9300.0 and state["pnl"]["closed_trades"] == 1
    assert state["connection"]["rest_api"]["state"] is None  # 계좌 API 기록이 없으면 정상이라고 하지 않는다.
    assert state["data_as_of"]["files"]["ledger"]["path"] == str(ledger)
    text = console.render_text(state)
    assert "[DEMO]" in text and "NH 국내 모의계좌 주문" in text


def test_large_files_are_read_from_the_end_and_indexed_incrementally(tmp_path, monkeypatch):
    run = make_run(tmp_path / "big_run")
    filler = b'{"status":"quote_refreshed","reason":"latest_quotes_updated","observed_at":"2026-11-12T10:00:29+09:00"}\n'
    with (run / "events.jsonl").open("ab") as handle:
        handle.write(filler * 40000)  # 약 4MB
    opened = []
    real_open = open

    def counting_open(path, *args, **kwargs):
        opened.append(Path(path).name)
        return real_open(path, *args, **kwargs)

    rows, skipped = tail_rows(run / "events.jsonl", 4096)
    assert skipped is True and 0 < len(rows) < 60
    cache = StateCache()
    first = build_state(run, selected_strategy_path=missing_strategy(tmp_path), now=NOW, cache=cache)
    assert first["counts"]["events"] == 40030 and first["counts"]["index_complete"] is True
    assert first["spread"]["z_score"] == 1.25  # 끝 구간 밖의 값은 색인에서 찾는다.
    index = cache.indexes[(str(run / "events.jsonl"), False)]
    offset = index.offset
    with (run / "events.jsonl").open("ab") as handle:
        handle.write(filler * 3 + b'{"status":"quote_refre')
    second = build_state(run, selected_strategy_path=missing_strategy(tmp_path), now=NOW, cache=cache)
    assert second["counts"]["events"] == 40033
    assert index.offset == offset + 3 * len(filler)  # 새로 쓰인 완결 줄만 더 읽었다.
    assert not any(name.endswith(".lock") for name in os.listdir(run))


def test_latest_run_dir_picks_most_recently_written_events(tmp_path):
    assert latest_run_dir(tmp_path / "missing") is None
    old, new = make_run(tmp_path / "results" / "run_a"), make_run(tmp_path / "results" / "run_b")
    (tmp_path / "results" / "not_a_run").mkdir()
    os.utime(old / "events.jsonl", (NOW.timestamp() - 100, NOW.timestamp() - 100))
    os.utime(new / "events.jsonl", (NOW.timestamp(), NOW.timestamp()))
    assert latest_run_dir(tmp_path / "results") == new


def test_console_panel_is_korean_and_marks_shadow(shadow, tmp_path, capsys):
    text = console.render_text(build_state(shadow, selected_strategy_path=missing_strategy(tmp_path), now=NOW))
    for needle in ("[SHADOW]", "실제 시세·가상 주문", "전략    : 미선정", "Z 1.25", "실행기  : OPEN", f"{STOCK} -4",
                   "총명목", "다음 분봉 평가", "카운트", "자료기준"):
        assert needle in text, needle
    assert console.main(["--once", "--run-dir", str(shadow)]) == 0
    assert "[SHADOW]" in capsys.readouterr().out


def snapshot(directory):
    return {path.name: path.read_bytes() for path in sorted(directory.iterdir())}


def test_control_writes_one_request_line_and_nothing_else(shadow):
    before = snapshot(shadow)
    request = control.submit_command(shadow, "halt_entries", source="cli", now=NOW)
    assert set(request) == {"command", "id", "requested_at", "source"}
    assert request["command"] == "halt_entries" and request["requested_at"] == at("10:00:30")
    after = snapshot(shadow)
    assert after.pop("control_commands.jsonl") == (json.dumps(request) + "\n").encode()
    assert after == before  # 다른 파일은 바꾸지 않는다.
    second = control.submit_command(shadow, "reconcile", source="web", now=NOW)
    lines = (shadow / "control_commands.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["id"] for line in lines] == [request["id"], second["id"]] and request["id"] != second["id"]
    state = build_state(shadow, now=NOW)
    assert [(row["command"], row["status"]) for row in state["controls"]["commands"]] == [
        ("halt_entries", "pending"), ("reconcile", "pending")]


def test_control_refuses_flatten_without_confirm_and_invalid_targets(shadow, tmp_path, capsys):
    with pytest.raises(control.ControlError) as error:
        control.submit_command(shadow, "flatten")
    assert error.value.code == "flatten_requires_confirm"
    assert control.main(["flatten", "--run-dir", str(shadow)]) == 2
    assert not (shadow / "control_commands.jsonl").exists()
    assert control.main(["flatten", "--run-dir", str(shadow), "--yes"]) == 0
    assert json.loads((shadow / "control_commands.jsonl").read_text(encoding="utf-8"))["command"] == "flatten"
    assert json.loads(capsys.readouterr().out)["ok"] is True
    for directory, code in ((tmp_path / "nowhere", "not_a_run_folder"),
                            (make_run(tmp_path / "done", finished=True), "run_finished")):
        with pytest.raises(control.ControlError) as error:
            control.submit_command(directory, "halt_entries")
        assert error.value.code == code
    with pytest.raises(control.ControlError) as error:
        control.submit_command(shadow, "sell_everything")
    assert error.value.code == "unknown_command"
    legacy = make_run(tmp_path / "legacy")
    rows = (legacy / "events.jsonl").read_text(encoding="utf-8").splitlines()[1:]  # 준비 기록이 없는 이전 버전 실행
    (legacy / "events.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    with pytest.raises(control.ControlError) as error:
        control.submit_command(legacy, "halt_entries")
    assert error.value.code == "engine_channel_unavailable"
    assert not (legacy / "control_commands.jsonl").exists()


def test_dashboard_request_is_accepted_by_engine_command_reader(shadow):
    from opportunity.operator_control import OperatorControl

    class Execution:
        halted = None

        def set_entry_halt(self, active):
            self.halted = active

        def summary(self):
            return {}

    request = control.submit_command(shadow, "halt_entries", source="web", now=NOW)
    events, execution = [], Execution()
    operator = OperatorControl(shadow, execution, events.append, mode="paper", interval=0.0)
    assert operator.poll() == 1 and execution.halted is True
    ack = [row for row in events if row["status"] == "operator_command"][0]
    assert (ack["id"], ack["command"], ack["result"], ack["source"]) == (request["id"], "halt_entries", "halted", "web")
    with (shadow / "events.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(ack, separators=(",", ":")) + "\n")
    state = build_state(shadow, now=NOW)
    assert state["controls"]["entries_halted"] is True
    assert state["controls"]["commands"][-1]["status"] == "answered"
    assert state["controls"]["commands"][-1]["result"] == "halted"
    assert "신규 진입 중지됨" in console.render_text(state)


def test_server_refuses_non_loopback_bind(shadow):
    for host in ("0.0.0.0", "192.168.0.10", "", "::"):
        with pytest.raises(ValueError):
            server.DashboardServer(shadow, 0, host)
    assert server.main(["--run-dir", str(shadow), "--port", "0", "--host", "0.0.0.0"]) == 2


@pytest.fixture
def web(shadow):
    instance = server.DashboardServer(shadow, 0)
    thread = threading.Thread(target=instance.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield instance
    instance.shutdown()
    instance.server_close()
    thread.join(5)


def call(web, path, *, body=None, headers=None):
    port = web.server_address[1]
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method="GET" if body is None else "POST",
                                     data=None if body is None else json.dumps(body).encode("utf-8"),
                                     headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read().decode("utf-8"), dict(response.headers)
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8"), dict(error.headers)


def test_server_serves_page_and_state_on_loopback_only(web, shadow):
    assert web.server_address[0] == "127.0.0.1"
    status, page, headers = call(web, "/")
    assert status == 200 and "NH 페어 운영 대시보드" in page and "/api/state" in page and "__TOKEN__" not in page
    assert "setInterval(refresh, 2000)" in page and "window.confirm" in page
    assert "<script src" not in page and "<link" not in page  # 외부 자원 없이 한 파일로 동작한다.
    assert headers["Cache-Control"] == "no-store"
    status, body, _ = call(web, "/api/state")
    state = json.loads(body)
    assert status == 200 and state["mode"]["label"] == "SHADOW" and state["run"]["name"] == shadow.name
    assert state["dashboard"]["command_labels"]["flatten"] == "긴급 청산 요청"
    assert call(web, "/api/state", headers={"Host": "evil.example"})[0] == 403  # DNS 재바인딩 차단
    assert call(web, "/nope")[0] == 404


def test_server_control_requires_token_confirm_and_matching_run(web, shadow):
    token = {"Content-Type": "application/json", "X-Dashboard-Token": web.token}
    halt = {"command": "halt_entries", "run": shadow.name}

    def post(body, headers=token):
        web._last_command = 0.0
        return call(web, "/api/control", body=body, headers=headers)

    assert post(halt, {"Content-Type": "application/json"})[0] == 403  # 토큰 없음
    assert post(halt, {**token, "Origin": "http://evil.example"})[0] == 403  # 교차 출처
    assert post(halt, {"Content-Type": "text/plain", "X-Dashboard-Token": web.token})[0] == 415
    status, body, _ = post({"command": "flatten", "run": shadow.name})
    assert status == 400 and json.loads(body)["error"] == "flatten_requires_confirm"
    assert post({"command": "flatten", "run": shadow.name, "confirm": "yes"})[0] == 400  # true만 확인으로 본다.
    assert post({"command": "halt_entries", "run": "another_run"})[0] == 409
    assert post({"command": "sell_everything", "run": shadow.name})[0] == 400
    assert post(["flatten"])[0] == 400
    assert not (shadow / "control_commands.jsonl").exists()  # 거부된 요청은 아무것도 쓰지 않는다.

    status, body, _ = post({"command": "flatten", "run": shadow.name, "confirm": True})
    assert status == 200 and json.loads(body)["ok"] is True
    status, body, _ = post(halt)
    assert status == 200
    assert call(web, "/api/control", body=halt, headers=token)[0] == 429  # 연속 요청 제한
    lines = [json.loads(line) for line in (shadow / "control_commands.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(row["command"], row["source"]) for row in lines] == [("flatten", "web"), ("halt_entries", "web")]
    state = json.loads(call(web, "/api/state")[1])
    assert [row["status"] for row in state["controls"]["commands"]] == ["pending", "pending"]


def test_dashboard_never_imports_engine_or_network_clients():
    import ast
    allowed = {"__future__", "argparse", "collections", "datetime", "hmac", "http.server", "json", "math", "os",
               "pathlib", "re", "secrets", "sys", "threading", "time", "control", "state"}
    for module in (dashboard_state, console, control, server):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import) else
                     [node.module] if isinstance(node, ast.ImportFrom) else [])
            for name in names:
                assert name in allowed, (module.__name__, name)  # 엔진·브로커·네트워크 클라이언트를 쓰지 않는다.
