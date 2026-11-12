"""5거래일 연구용 수집의 요청·시간·품질 경계를 외부 통신 없이 검증한다."""
from dataclasses import replace
from datetime import datetime, date
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from week04.validation import collect_five_day_bars as subject
from opportunity.diagnostics import DiagnosticFailure
from opportunity.models import KST
from opportunity.synthetic import demo_config


NOW = datetime(2026, 11, 11, 9, 30, 2, tzinfo=KST)
TOKEN = "TEST_ONLY_PRIVATE_TOKEN"


def config():
    source = demo_config()
    return replace(source,
        naver=replace(source.stock, symbol="A116C000", contract_month="2026-12", expiry_date="2026-12-10"),
        index=replace(source.index, symbol="A056C000", contract_month="2026-12", expiry_date="2026-12-10"))


def row(day, label="090000", price="200000", volume="1"):
    return {"occurs1_ref_dt": day, "occurs1_exch_tm": label,
            "occurs1_close_pric": price, "occurs1_cum_trd_qty": volume}


class HTTP:
    def __init__(self, respond=None):
        self.calls = []
        self.respond = respond

    def fetch_chart(self, body, token):
        assert token == TOKEN
        self.calls.append(dict(body))
        if self.respond is not None:
            return self.respond(body, len(self.calls))
        bars = [row(body["inq_strt_dt"])]
        return {"sym": body["sym"], "Occurs1": bars, "nrec": len(bars), "nxt_key": ""}


def response(body, rows, cursor=""):
    return {"sym": body["sym"], "Occurs1": rows, "nrec": len(rows), "nxt_key": cursor}


def test_exact_previous_sessions_and_today_are_separate():
    assert subject.previous_sessions(date(2026, 11, 11)) == [date(2026, 11, i) for i in (4, 5, 6, 9, 10)]
    assert subject.previous_sessions(date(2026, 6, 4), count=1) == [date(2026, 6, 2)]
    with pytest.raises(ValueError, match="unverified_session_calendar"):
        subject.previous_sessions(date(2027, 1, 5))
    http = HTTP()
    report, bars = subject.collect(config(), TOKEN, now=NOW, include_today=True, http=http, clock=lambda: NOW)
    assert report["status"] == "collected"
    assert report["training_sessions"] == [f"2026-11-{i:02}" for i in (4, 5, 6, 9, 10)]
    assert "2026-11-11" not in report["training_sessions"]
    assert len(http.calls) == report["requests_attempted"] == 12
    assert report["max_requests"] == 36
    assert len(bars) == 6
    assert bars[-1]["session_date"] == "2026-11-11"
    assert all(c["req_qty"] == "2000" and c["dcnt"] == "1" and c["cidx_yn"] == "0"
               and c["fut_cidx_exp_mod"] == "0" and c["inq_strt_dt"] == c["inq_ed_dt"] for c in http.calls)
    assert report["orders_sent"] == report["llm_calls"] == report["broker_account_queries"] == 0
    assert report["complete_sessions_verified"] is report["minute_semantics_verified"] is False
    assert report["history_loaded"] is report["execution_allowed"] is False
    assert report["pagination_incomplete_days"] == []
    assert all(day["pagination_complete"] for day in report["days"])


def test_today_excludes_unfinished_label_without_fabricating_values():
    def respond(body, _):
        labels = ("092800", "092900", "093000") if body["inq_strt_dt"] == "20261111" else ("090000",)
        return response(body, [row(body["inq_strt_dt"], label) for label in labels])
    report, bars = subject.collect(config(), TOKEN, now=NOW, include_today=True, http=HTTP(respond), clock=lambda: NOW)
    today = [r for r in bars if r["session_date"] == "2026-11-11"]
    assert [r["bar_end"] for r in today] == ["2026-11-11T09:29:00+09:00", "2026-11-11T09:30:00+09:00"]
    assert report["days"][-1]["stock"]["unfinished_rows"] == 1


def test_historical_evaluation_uses_prior_five_sessions_and_actual_collection_time():
    def respond(body, _):
        return response(body, [row(body["inq_strt_dt"], "090000"),
                               row(body["inq_strt_dt"], "154400")])
    http = HTTP(respond)
    report, bars = subject.collect(config(), TOKEN, now=NOW, evaluation_date="2026-11-10",
                                   http=http, clock=lambda: NOW)
    expected = [f"2026-11-{i:02}" for i in (3, 4, 5, 6, 9)]
    assert report["training_sessions"] == expected
    assert report["evaluation_date"] == "2026-11-10"
    assert report["include_today"] is False
    assert [day["date"] for day in report["days"]] == expected + ["2026-11-10"]
    assert report["as_of"] == report["collected_at"] == NOW.isoformat()
    assert report["completed_at"] == NOW.isoformat()
    assert report["requests_attempted"] == 12 and report["max_requests"] == 36
    assert report["status"] == "collected" and len(bars) == 12
    assert {request["inq_strt_dt"] for request in http.calls} == {
        "20261103", "20261104", "20261105", "20261106", "20261109", "20261110"}
    assert bars[-1]["bar_end"] == "2026-11-10T15:45:00+09:00"
    assert all(day["stock"]["unfinished_rows"] == 0 for day in report["days"])


@pytest.mark.parametrize("evaluation_date,reason", [
    ("2026-11-11", "must_precede_collection_date"),
    ("2026-11-12", "must_precede_collection_date"),
    ("2026-11-08", "must_be_krx_session"),
    ("2026-06-03", "must_be_krx_session"),
    ("20261110", "requires_yyyy_mm_dd"),
    ("2026-11-31", "requires_yyyy_mm_dd"),
])
def test_historical_evaluation_rejects_incomplete_non_session_or_invalid_dates(evaluation_date, reason):
    http = HTTP()
    with pytest.raises(ValueError, match=reason):
        subject.collect(config(), TOKEN, now=NOW, evaluation_date=evaluation_date, http=http)
    assert http.calls == []


def test_historical_evaluation_and_include_today_are_mutually_exclusive():
    http = HTTP()
    with pytest.raises(ValueError, match="conflicts_with_include_today"):
        subject.collect(config(), TOKEN, now=NOW, include_today=True,
                        evaluation_date=date(2026, 11, 10), http=http)
    assert http.calls == []
    with pytest.raises(SystemExit):
        subject.arguments(["--use-app-token", "--include-today", "--evaluation-date", "2026-11-10"])


@pytest.mark.parametrize("status", [401, 403, 429])
def test_authorization_failure_preserves_prior_days_and_stops_without_retry(status):
    def respond(body, number):
        if number == 3:
            raise DiagnosticFailure("http_error", http_status=status, codes={"errorCode": "EGW023"})
        return response(body, [row(body["inq_strt_dt"])])
    http = HTTP(respond)
    report, bars = subject.collect(config(), TOKEN, now=NOW, http=http, clock=lambda: NOW)
    assert len(http.calls) == 3
    assert report["status"] == "partial" and len(bars) == 1
    assert report["stopped_reason"] == "http_authorization_or_rate_limit"
    assert report["days"][1]["stock"]["http_status"] == status
    assert TOKEN not in json.dumps(report)


def test_conflicting_duplicate_aborts_and_does_not_publish_that_day():
    def respond(body, _):
        return response(body, [row(body["inq_strt_dt"]), row(body["inq_strt_dt"], price="200100")])
    report, bars = subject.collect(config(), TOKEN, now=NOW, http=HTTP(respond), clock=lambda: NOW)
    assert report["status"] == "failed" and bars == []
    assert report["requests_attempted"] == 1
    assert report["stopped_reason"] == "conflicting_chart_rows"
    assert report["days"][0]["stock"]["conflicting_rows"] == 1


def test_zero_volume_unpaired_rows_and_gaps_are_reported_not_filled():
    def respond(body, _):
        rows = [row(body["inq_strt_dt"], "090000"), row(body["inq_strt_dt"], "090100", volume="0"),
                row(body["inq_strt_dt"], "090300")]
        if body["sym"] == "A056C000":
            rows[1] = row(body["inq_strt_dt"], "090100")
            rows.append(row(body["inq_strt_dt"], "090200"))
        return response(body, rows)
    report, bars = subject.collect(config(), TOKEN, now=NOW, http=HTTP(respond), clock=lambda: NOW)
    day = report["days"][0]
    assert day["common_bars"] == 3 and day["common_positive_bars"] == 2
    assert day["zero_volume_common_bars"] == 1 and day["unpaired_bars"] == 1
    assert day["missing_minute_slots_between_first_last"] == 2
    assert len(bars) == 10 and all(r["stock_volume"] > 0 and r["index_volume"] > 0 for r in bars)


def test_duplicate_page_stops_and_never_claims_complete_session():
    def respond(body, _):
        return response(body, [row(body["inq_strt_dt"])], "12345678")
    report, bars = subject.collect(config(), TOKEN, now=NOW, http=HTTP(respond), clock=lambda: NOW)
    assert report["requests_attempted"] == 20 and len(bars) == 5
    assert report["status"] == "partial"
    assert report["complete_sessions_verified"] is False
    assert report["pagination_incomplete_days"] == report["training_sessions"]
    assert report["reason"] == "pagination_incomplete"
    assert report["pagination_incomplete_details"][0]["legs"]["stock"]["reason"] == "duplicate_page"
    assert all(not d["stock"]["pagination_complete"] and d["stock"]["stop_reason"] == "duplicate_page" for d in report["days"])


def test_page_cap_limits_total_requests_without_hidden_continuation():
    def respond(body, number):
        per_leg_page = (number - 1) % 3
        return response(body, [row(body["inq_strt_dt"], f"090{per_leg_page}00")], f"{number:08}")
    report, bars = subject.collect(config(), TOKEN, now=NOW, http=HTTP(respond), clock=lambda: NOW)
    assert report["requests_attempted"] == report["max_requests"] == 30
    assert len(bars) == 15 and report["status"] == "partial"
    assert report["pagination_incomplete_days"] == report["training_sessions"]
    assert report["reason"] == "pagination_incomplete"
    assert all(d["stock"]["stop_reason"] == "page_limit" for d in report["days"])


def test_cursor_cycle_with_new_rows_still_keeps_only_partial_collection():
    def respond(body, number):
        page = (number - 1) % 2
        return response(body, [row(body["inq_strt_dt"], f"090{page}00")], "12345678")
    report, bars = subject.collect(config(), TOKEN, now=NOW, http=HTTP(respond), clock=lambda: NOW)
    assert report["requests_attempted"] == 20 and len(bars) == 10
    assert report["status"] == "partial" and report["reason"] == "pagination_incomplete"
    assert all(day["stock"]["stop_reason"] == "cursor_cycle" for day in report["days"])
    assert all(not day["pagination_complete"] for day in report["days"])


def test_research_transport_paces_all_chart_requests_two_seconds_apart():
    at, sleeps = [0.0], []
    def sleep(seconds):
        sleeps.append(seconds)
        at[0] += seconds
    http = subject.ResearchHistoryHTTP(("A116C000", "A056C000"), clock=lambda: at[0], sleep=sleep)
    http._pace(); http._pace(); at[0] += 0.5; http._pace()
    assert sleeps == [2.0, 1.5]


@pytest.mark.parametrize("incomplete", [False, True])
@pytest.mark.parametrize("evaluation_date", [None, "2026-11-10"])
def test_cli_uses_app_cache_only_and_writes_hash_without_authentication_values(tmp_path, monkeypatch, capsys, incomplete, evaluation_date):
    cfg = tmp_path / "market.json"
    cfg.write_text(json.dumps(config().to_dict()), encoding="utf-8")
    load = Mock(return_value={"NH_ENV": "DEMO", "NH_APP_KEY": "PRIVATE_APP_KEY"})
    provider = SimpleNamespace(get_access_token=Mock(return_value=TOKEN),
                               authentication_metadata={"source": "app_cache", "token_obtained": True})
    monkeypatch.setattr(subject, "load_live_environment", load)
    monkeypatch.setattr(subject, "AppTokenSessionProvider", lambda credentials, clock: provider)
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)
    monkeypatch.setattr(subject, "datetime", FixedDateTime)
    original = subject.collect
    http = HTTP(lambda body, _: response(body, [row(body["inq_strt_dt"])], "12345678")) if incomplete else HTTP()
    monkeypatch.setattr(subject, "collect", lambda c, t, **kw: original(c, t, **kw, http=http, clock=lambda: NOW))
    output = tmp_path / "capture"
    selection = ["--evaluation-date", evaluation_date] if evaluation_date else ["--include-today"]
    assert subject.main(["--use-app-token", *selection, "--config", str(cfg), "--output", str(output)]) == (1 if incomplete else 0)
    report = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    raw = (output / "bars.jsonl").read_bytes()
    assert report["bars_sha256"] == hashlib.sha256(raw).hexdigest()
    assert report["authentication"]["source"] == "app_cache"
    assert report["status"] == ("partial" if incomplete else "collected")
    assert report["evaluation_date"] == evaluation_date
    assert report["as_of"] == report["collected_at"] == NOW.isoformat()
    assert report["training_sessions"] == [f"2026-11-{i:02}" for i in
                                            ((3, 4, 5, 6, 9) if evaluation_date else (4, 5, 6, 9, 10))]
    provider.get_access_token.assert_called_once_with()
    printed = capsys.readouterr().out
    summary = json.loads(printed)
    assert summary["days"][0]["stock_status"] == "available"
    assert "stock" not in summary["days"][0] and "stock" in report["days"][0]
    text = printed + (output / "manifest.json").read_text(encoding="utf-8") + raw.decode()
    assert TOKEN not in text and "PRIVATE_APP_KEY" not in text
    assert report["bar_count"] == 6


def test_cli_rejects_invalid_evaluation_before_authentication_or_output(tmp_path, monkeypatch, capsys):
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)
    monkeypatch.setattr(subject, "datetime", FixedDateTime)
    load = Mock(side_effect=AssertionError("외부 호출 금지"))
    monkeypatch.setattr(subject, "load_live_environment", load)
    output = tmp_path / "invalid"
    assert subject.main(["--use-app-token", "--evaluation-date", "2026-11-11",
                         "--output", str(output)]) == 2
    assert json.loads(capsys.readouterr().out)["reason"] == "invalid_collection_dates"
    assert not output.exists()
    load.assert_not_called()


def test_cli_refuses_overwrite_before_auth_and_requires_explicit_app_token(tmp_path, monkeypatch):
    load = Mock(side_effect=AssertionError("인증 호출 금지"))
    monkeypatch.setattr(subject, "load_live_environment", load)
    with pytest.raises(SystemExit):
        subject.main([])
    output = tmp_path / "existing"
    output.mkdir()
    original = output / "keep.txt"
    original.write_text("preserve", encoding="utf-8")
    assert subject.main(["--use-app-token", "--output", str(output)]) == 2
    assert original.read_text(encoding="utf-8") == "preserve"
    load.assert_not_called()
