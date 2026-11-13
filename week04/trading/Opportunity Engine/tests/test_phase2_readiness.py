"""Phase 2 regressions: data freshness, gate evidence, isolated auth and Paper."""
from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from opportunity.candidate_diagnostics import diagnose_candidates
from opportunity.calibration import build_daily_calibration, validate_daily_calibration
from opportunity.session_calendar import previous_completed_session, StaleDailyData
from opportunity.demo_broker import DemoPairBroker, BrokerError
from opportunity.nh_websocket import DemoSessionProvider
from tests.test_calibration import fixture, NOW
from tests.test_demo_broker import Transport, Provider


@pytest.mark.parametrize("session,expected", [
    ("2026-11-10", "2026-11-09"), ("2026-11-09", "2026-11-06"),
    ("2026-10-12", "2026-10-08"), ("2026-05-04", "2026-04-30"),
    ("2026-02-19", "2026-02-13"), ("2026-06-04", "2026-06-02"),
    ("2026-07-20", "2026-07-16"),
])
def test_previous_session_uses_official_holidays(session, expected):
    assert previous_completed_session(date.fromisoformat(session)).isoformat() == expected


@pytest.mark.parametrize("session", ["2026-12-31", "2026-11-08", "2026-06-03", "2027-01-04"])
def test_closed_day_or_unknown_calendar_fails_closed(session):
    with pytest.raises(ValueError):
        previous_completed_session(date.fromisoformat(session))


def test_nov6_cannot_prepare_nov10_beta_despite_recent_timestamp():
    cfg, report = fixture()
    now = NOW+timedelta(days=1)
    report.update(as_of=now.isoformat(), completed_at=now.isoformat())
    with pytest.raises(StaleDailyData, match="expected=2026-11-09, actual=2026-11-06"):
        build_daily_calibration(report, cfg, now)


def test_relabelled_same_day_saved_beta_is_rejected():
    cfg, report = fixture()
    value = build_daily_calibration(report, cfg, NOW)
    now = NOW+timedelta(days=1)
    value.update(session_date="2026-11-10", created_at=now.isoformat(),
                 source_as_of=now.isoformat(), source_completed_at=now.isoformat())
    with pytest.raises(StaleDailyData):
        validate_daily_calibration(value, cfg, now)


def test_future_daily_close_rejected_before_regression():
    cfg, report = fixture()
    report["analysis"]["common_daily_returns"][-1]["after"] = "2026-11-10"
    with pytest.raises(ValueError):
        build_daily_calibration(report, cfg, NOW)


def test_expired_contract_cannot_be_refreshed():
    cfg, report = fixture()
    now = NOW.replace(day=12)
    report.update(as_of=now.isoformat(), completed_at=now.isoformat())
    with pytest.raises(ValueError, match="만기"):
        build_daily_calibration(report, cfg, now)


def test_same_day_stale_beta_fetches_once_and_rejects_still_missing_daily(tmp_path, monkeypatch):
    from opportunity.runtime_calibration import prepare_daily_config
    cfg, report = fixture()
    value = build_daily_calibration(report, cfg, NOW)
    now = NOW+timedelta(days=1)
    value.update(session_date="2026-11-10", created_at=now.isoformat(),
                 source_as_of=now.isoformat(), source_completed_at=now.isoformat())
    cfg = replace(cfg, beta_calibration=value)
    before = deepcopy(cfg.to_dict())
    report.update(as_of=now.isoformat(), completed_at=now.isoformat())
    collect = Mock(return_value=report)
    monkeypatch.setattr("opportunity.runtime_calibration.collect_stock_comparison", collect)
    monkeypatch.setattr("opportunity.runtime_calibration.ComparisonHTTP", Mock())
    auth = Mock()
    with pytest.raises(ValueError, match="missing_latest_completed_session"):
        prepare_daily_config(cfg, auth, clock=lambda: now, output_dir=tmp_path)
    collect.assert_called_once()
    auth.get_access_token.assert_called_once()
    assert cfg.to_dict() == before
    assert not (tmp_path/"runtime_config.json").exists()
    assert (tmp_path/"daily_calibration_report.json").exists()


def save_run(tmp_path, events):
    for name, rows in {"events": events, "candidates": [], "observations": [], "ws_messages": []}.items():
        (tmp_path/(name+".jsonl")).write_text("".join(json.dumps(x)+"\n" for x in rows), encoding="utf-8")
    (tmp_path/"settings_used.json").write_text(json.dumps({"entry_z": 2, "stop_z": 3.5}), encoding="utf-8")
    (tmp_path/"summary.json").write_text(json.dumps({"llm_calls": 0, "orders_sent": 0,
        "data_kinds": ["live_market"]}), encoding="utf-8")


@pytest.mark.parametrize("status,reason,z,gate,classification", [
    ("warming_up", "insufficient_baseline_samples", None, "preparation", "A"),
    ("blocked", "outside_entry_window", 2.5, "entry_window", "B"),
    ("observing", "below_entry_threshold", 1.7, "entry_signal", "D"),
    ("blocked", "no_feasible_integer_hedge", 2.5, "sizing", "C"),
    ("blocked", "cost_exceeds_opportunity", 2.5, "trade_check", "C"),
])
def test_zero_candidate_causes_follow_logged_first_gate(tmp_path, status, reason, z, gate, classification):
    event = {"status": status, "reason": reason, "observed_at": NOW.isoformat()}
    if z is not None:
        event["metrics"] = {"z_score": z}
    save_run(tmp_path, [event])
    r = diagnose_candidates(tmp_path)
    assert r["first_gate_counts"] == {gate: 1}
    assert classification in r["zero_candidate_types"]
    assert r["candidate_count"] == r["llm_calls"] == r["orders_sent"] == 0
    assert r["diagnostic_network_calls"] == 0


def test_quote_refreshes_do_not_inflate_z_or_first_gates(tmp_path):
    save_run(tmp_path, [{"status": "observing", "reason": "below_entry_threshold", "metrics": {"z_score": 1}},
        *[{"status": "quote_refreshed", "reason": "latest_quotes_updated", "metrics": {"z_score": 3}}]*100,
        {"status": "blocked", "reason": "stale_quote"}])
    result = diagnose_candidates(tmp_path)
    assert result["z_observations"] == 1
    assert result["entry_band_hits"] == 0
    assert result["first_gate_counts"] == {"entry_signal": 1}


def test_missing_candidates_is_unknown_not_zero(tmp_path):
    save_run(tmp_path, [])
    (tmp_path/"candidates.jsonl").unlink()
    assert diagnose_candidates(tmp_path)["candidate_count"] is None


def test_malformed_log_not_silently_skipped(tmp_path):
    save_run(tmp_path, [])
    (tmp_path/"events.jsonl").write_text("bad log", encoding="utf-8")
    with pytest.raises(ValueError, match="events.jsonl:1"):
        diagnose_candidates(tmp_path)


@pytest.mark.parametrize("failed", ["order-history", "deposit", "orderable-quantity"])
def test_late_account_401_preserves_successful_stage_results_without_secrets(failed):
    transport = Transport({failed: (401, {"errorCode": "EGW023", "errorMessage": "PRIVATE_RESPONSE"})})
    broker = DemoPairBroker(session_provider=Provider(), transport=transport, min_request_interval=0,
                            clock=lambda: NOW)
    with pytest.raises(BrokerError) as error:
        broker.account_preflight([{"symbol": "A116B000", "price": 199500},
                                  {"symbol": "A056B000", "price": 818}])
    result = broker.failure_report(error.value)
    assert result["failed_stage"] == failed
    balance = next(r for r in result["stages"] if r["stage"] == "open-interest")
    assert balance["status"] == "ok" and balance["open_position_count"] == 0
    assert balance["request"]["http_status"] == 200
    if failed == "deposit":
        orders = next(r for r in result["stages"] if r["stage"] == "order-history")
        assert orders["pending_order_count"] == 0
        assert orders["request"]["same_token_as_previous_request"] is True
    assert result["last_request"]["http_status"] == 401
    assert result["account_queries_succeeded"] is False and result["orders_sent"] == 0
    assert "PRIVATE_RESPONSE" not in json.dumps(result)
    assert "FAKE_TEST_TOKEN" not in json.dumps(result)


def test_explicit_token_priority_does_not_silently_issue_another():
    transport = Mock(side_effect=AssertionError("network forbidden"))
    p = DemoSessionProvider({"NH_ENV": "DEMO", "NH_ACCESS_TOKEN": "FAKE_EXPLICIT",
                             "NH_APP_KEY": "FAKE_KEY", "NH_APP_SECRET": "FAKE_SECRET"}, transport=transport)
    assert p.get_access_token() == "FAKE_EXPLICIT"
    with pytest.raises(Exception):
        p.get_access_token(force_refresh=True)
    transport.assert_not_called()


def test_app_expired_then_refreshed_file_is_reread_without_issuance(tmp_path):
    from opportunity.app_token import AppTokenError, AppTokenSessionProvider
    import yaml
    credentials = {"NH_ENV": "DEMO", "NH_APP_KEY": "FAKE_KEY", "NH_APP_SECRET": "FAKE_SECRET"}
    config_path, tokens_path = tmp_path/"config.yaml", tmp_path/"tokens.json"
    config_path.write_text(yaml.safe_dump({"paper": {"base_url": "https://apidemo.futures.co.kr",
        "domestic": {"app_key": "FAKE_KEY", "app_secret": "FAKE_SECRET"}}}), encoding="utf-8")
    record = {"access_token": "FAKE_EXPIRED", "token_type": "Bearer", "scopes": "S",
              "expires_at": (NOW-timedelta(seconds=1)).isoformat()}
    def save():
        tokens_path.write_text(json.dumps({"tokens": {"paper:domestic": record}}), encoding="utf-8")
    save()
    transport = Mock(side_effect=AssertionError("token issuance forbidden"))
    provider = AppTokenSessionProvider(credentials, transport=transport, clock=lambda: NOW,
                                        config_path=config_path, tokens_path=tokens_path)
    with pytest.raises(AppTokenError):
        provider.get_access_token()
    record.update(access_token="FAKE_REFRESHED", expires_at=(NOW+timedelta(hours=1)).isoformat())
    save()
    before = tokens_path.read_bytes()
    assert provider.get_access_token() == "FAKE_REFRESHED"
    assert tokens_path.read_bytes() == before
    transport.assert_not_called()


def test_synthetic_two_stage_review_can_only_execute_paper(tmp_path, monkeypatch):
    from opportunity.llm_paper_rehearsal import run
    from opportunity.demo_broker import DemoPairBroker
    monkeypatch.setattr(DemoPairBroker, "__init__", Mock(side_effect=AssertionError("NH broker forbidden")))
    folder, result = run(tmp_path, output=tmp_path/"synthetic")
    assert result["success"], result
    assert result["stage_calls"] == 2 and result["llm_calls"] == 0
    assert result["actions"] == ["FOLLOW_QUANT"]
    assert result["nh_orders_sent"] == result["orders_sent"] == 0
    assert result["simulated_orders"] == 4
    assert result["execution"]["flat_verified"]
    assert result["execution"]["synthetic_approval_used"]
    DemoPairBroker.__init__.assert_not_called()


def test_real_model_telemetry_stays_distinct_from_synthetic_approval(tmp_path):
    from opportunity.llm_paper_rehearsal import run
    from llm_bridge.fixtures import FixtureProvider
    def transport(log):
        provider = FixtureProvider()
        provider.model_version = "test-only:real-transport-counter"
        return provider
    _, result = run(tmp_path, output=tmp_path/"synthetic", transport_factory=transport)
    assert result["success"]
    assert result["llm_calls"] == 2
    assert result["synthetic_model"] is False and result["synthetic_approval"] is True
    assert result["nh_orders_sent"] == 0
