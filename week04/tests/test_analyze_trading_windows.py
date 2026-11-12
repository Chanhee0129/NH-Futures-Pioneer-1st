"""저장 파일만 읽는 Z 비교의 시점·표본·가격 사건 경계를 검사한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from week04.validation import analyze_trading_windows as analysis
from opportunity.calibration import build_daily_calibration
from opportunity.models import KST, MarketLeg, PairSnapshot
from opportunity.synthetic import demo_config
from opportunity.statistics import describe, spread_value

NOW = datetime(2026, 11, 11, 10, 0, tzinfo=KST)


def write_lines(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def config_fixture():
    base = demo_config()
    cfg = replace(base, baseline_window=60, beta_window=60,
        naver=replace(base.stock, symbol="A116C000", contract_month="2026-12", expiry_date="2026-12-10"),
        index=replace(base.index, symbol="A056C000", contract_month="2026-12", expiry_date="2026-12-10"))
    days = []
    day = date(2026, 10, 1)
    while day < NOW.date():
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    returns = [{"before": a.isoformat(), "after": b.isoformat(),
                "returns": {cfg.stock.symbol: .001 + 1.2 * ((i % 7 - 3) / 1000),
                            cfg.index.symbol: (i % 7 - 3) / 1000}}
               for i, (a, b) in enumerate(zip(days, days[1:]))]
    leg = lambda item: {key: getattr(item, key) for key in ("symbol", "contract_month", "expiry_date")}
    prepared = NOW.replace(hour=9, minute=0)
    report = {"status": "success", "mode": "domestic_demo_stock_comparison",
        "source": "NH_DOMESTIC_DEMO_REST", "as_of": (prepared - timedelta(minutes=2)).isoformat(),
        "completed_at": (prepared - timedelta(minutes=1)).isoformat(),
        "contract_series": "same_month_without_roll", "stocks": [leg(cfg.stock)], "index": leg(cfg.index),
        "analysis": {"status": "ready", "index_symbol": cfg.index.symbol, "exploratory": True,
            "calendar_continuity_verified": False, "intraday_mean_reversion_verified": False,
            "common_daily_returns": returns}}
    calibration = build_daily_calibration(report, cfg, prepared, window=20)
    return replace(cfg, beta_calibration=calibration)


def pair(cfg, stamp, stock, index, *, source="NH_DOMESTIC_DEMO_WS"):
    kind = "live_market" if source.endswith("WS") else "recorded_market"
    legs = [MarketLeg(symbol, stamp, price, 10, bid=price-.01, ask=price+.01,
                      bid_qty=50, ask_qty=50, quote_time=stamp+timedelta(seconds=2))
            for symbol, price in ((cfg.stock.symbol, stock), (cfg.index.symbol, index))]
    return PairSnapshot(stamp+timedelta(seconds=2), kind, source, *legs)


@pytest.fixture
def dataset(tmp_path):
    cfg = config_fixture()
    data, run = tmp_path / "data", tmp_path / "run"
    data.mkdir(); run.mkdir()
    sessions = analysis.previous_sessions(NOW.date())
    rows = []
    for n, day in enumerate(sessions):
        start = datetime.combine(day, datetime.min.time(), KST).replace(hour=9, minute=1)
        for i in range(65):
            rows.append({"bar_end": (start+timedelta(minutes=i)).isoformat(), "session_date": day.isoformat(),
                "stock_close": 100+n*.2+i*.01+(i % 3)*.04,
                "index_close": 50+i*.01, "stock_volume": 10, "index_volume": 10})
    write_lines(data / "bars.jsonl", rows)
    manifest = {"schema": "domestic_bar_research_v1", "status": "collected",
        "symbols": {"stock": cfg.stock.symbol, "index": cfg.index.symbol},
        "contract_month": "2026-12", "as_of": NOW.isoformat(),
        "training_sessions": [day.isoformat() for day in sessions], "days": [],
        "bars_file": "bars.jsonl", "bars_sha256": hashlib.sha256((data / "bars.jsonl").read_bytes()).hexdigest(),
        "complete_sessions_verified": False, "time_label": "REST_label_plus_one_minute_unverified"}
    (data / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    seed_start = NOW.replace(day=10, hour=14, minute=0)
    seed = [pair(cfg, seed_start+timedelta(minutes=i), 100+i*.02+(i % 4)*.03,
                 50+i*.01, source="NH_DOMESTIC_DEMO_REST").to_dict() for i in range(65)]
    write_lines(run / "warmup_history.jsonl", seed)
    today = [pair(cfg, NOW.replace(hour=9, minute=24)+timedelta(minutes=i),
                  102+i*.01, 50+i*.01).to_dict() for i in range(10)]
    write_lines(run / "observations.jsonl", today)
    write_lines(run / "events.jsonl", [{"status": "candidate"}])
    (run / "runtime_config.json").write_text(json.dumps(cfg.to_dict()), encoding="utf-8")
    return cfg, data, run, manifest, rows, today


def test_runtime_beta_and_same_observations_are_used_without_external_calls(dataset):
    cfg, data, run, *_ = dataset
    with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("외부 호출 금지")), \
            patch("socket.create_connection", side_effect=AssertionError("외부 호출 금지")):
        report = analysis.analyze(data, run, cfg, NOW)
    assert report["success"] is True
    assert report["common_evaluated_bars"] == 10
    assert report["daily_beta"]["samples"] == 20
    assert report["daily_beta"]["beta"] == pytest.approx(1.2)
    assert report["run_quality"]["configuration"].endswith("runtime_config.json")
    assert report["data_quality"]["complete_sessions_verified"] is False
    assert report["orders_sent"] == report["llm_calls"] == report["broker_calls"] == 0
    assert report["execution_allowed"] is False
    first = report["comparisons"]["rolling_60_bars"]["observations"][0]
    assert first["baseline_last_bar_end"] < first["bar_end"]
    assert first["baseline_samples"] == 60
    seed_rows = [json.loads(line) for line in (run / "warmup_history.jsonl").read_text(encoding="utf-8").splitlines()]
    expected_reference = seed_rows[-60]["naver"]
    five = report["comparisons"]["fixed_previous_5_sessions"]["observations"]
    sixty = report["comparisons"]["rolling_60_bars"]["observations"]
    for short, long in zip(sixty, five):
        for key in ("reference_time", "reference_stock", "reference_index", "spread"):
            assert short[key] == long[key]
        assert short["reference_time"] == expected_reference["bar_end"]
        assert short["reference_stock"] == expected_reference["close"]


@pytest.mark.parametrize("change,reason", [("hash", "research_bars_hash_mismatch"),
    ("future_session", "five_completed_sessions_mismatch"),
    ("symbol", "research_contract_or_schema_mismatch"),
    ("path", "research_bars_path_not_allowed")])
def test_invalid_research_is_not_silently_used(dataset, change, reason):
    cfg, data, run, manifest, *_ = dataset
    if change == "hash":manifest["bars_sha256"] = "0"*64
    elif change == "future_session":manifest["training_sessions"][-1] = NOW.date().isoformat()
    elif change == "symbol":manifest["symbols"]["stock"] = "A116B000"
    else:manifest["bars_file"] = "../private.jsonl"
    (data / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(analysis.AnalysisDataError, match=reason):analysis.analyze(data, run, cfg, NOW)


def test_runtime_without_daily_beta_waits_instead_of_using_selected_config(dataset):
    cfg, data, run, *_ = dataset
    (run / "runtime_config.json").write_text(json.dumps(replace(cfg, beta_calibration=None).to_dict()), encoding="utf-8")
    with pytest.raises(analysis.AnalysisWaiting, match="daily_beta_not_ready"):
        analysis.analyze(data, run, cfg, NOW)


def test_partial_last_line_is_ignored_but_complete_invalid_json_is_rejected(dataset):
    cfg, data, run, *_, today = dataset
    path = run / "observations.jsonl"
    with path.open("a", encoding="utf-8") as stream:stream.write(json.dumps(today[-1])+"\n"+'{"unfinished":')
    result = analysis.analyze(data, run, cfg, NOW)
    assert result["available_today_bars"] == 10
    assert result["run_quality"]["observation_duplicate_bars"] == 1
    assert result["run_quality"]["observations"]["incomplete_last_line"] is True
    with path.open("a", encoding="utf-8") as stream:stream.write("\n")
    with pytest.raises(analysis.AnalysisDataError, match="invalid_complete_jsonl_record"):
        analysis.analyze(data, run, cfg, NOW)


def test_conflicting_ws_close_is_rejected(dataset):
    cfg, data, run, *_, today = dataset
    other = deepcopy(today[-1]);other["naver"]["close"] += 1
    with (run / "observations.jsonl").open("a", encoding="utf-8") as stream:stream.write(json.dumps(other)+"\n")
    with pytest.raises(analysis.AnalysisDataError, match="conflicting_completed_bar"):
        analysis.analyze(data, run, cfg, NOW)


def test_ws_and_rest_are_not_merged_when_prices_conflict(dataset):
    cfg, data, run, manifest, rows, today = dataset
    row = today[0]
    rows.append({"bar_end": row["naver"]["bar_end"], "session_date": NOW.date().isoformat(),
        "stock_close": row["naver"]["close"]+1, "index_close": row["index"]["close"],
        "stock_volume": 10, "index_volume": 10})
    write_lines(data / "bars.jsonl", rows)
    manifest["bars_sha256"] = hashlib.sha256((data / "bars.jsonl").read_bytes()).hexdigest()
    (data / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    result = analysis.analyze(data, run, cfg, NOW)
    assert result["source"] == "NH_DOMESTIC_DEMO_WS"
    assert result["available_today_bars"] == 10
    assert len(result["rest_ws_conflicting_bar_ends"]) == 1


def test_current_outlier_is_not_part_of_its_own_baseline():
    stamp = NOW.replace(hour=9, minute=1)
    seed = [analysis.Bar(stamp+timedelta(minutes=i), 100+i*.1, 50, 10, 10) for i in range(60)]
    current = analysis.Bar(stamp+timedelta(minutes=60), 200, 50, 10, 10)
    result = analysis.z_observations([current], seed, 1.2, window=60)[0]
    values = [spread_value(row.stock, row.index, 1.2, seed[0].stock, seed[0].index) for row in seed]
    mu, sigma = describe(values)
    assert result["z_score"] == pytest.approx((1-mu)/sigma)
    assert result["baseline_samples"] == 60


def test_close_only_entries_need_rearm_and_do_not_invent_end_exit():
    cfg = config_fixture()
    start = NOW.replace(hour=9, minute=1)
    values = [2.2, .4, 2.3, .5, 2.4, 2.5]
    rows = [{"bar_end": (start+timedelta(minutes=i)).isoformat(), "z_score": value,
             "spread": value, "baseline_mean": 0, "baseline_std": 1} for i, value in enumerate(values)]
    report = analysis.simulate_excursions(rows, cfg)
    assert report["price_only_entries"] == 3
    assert report["outcomes"] == {"spread_target": 2, "censored_end": 1}
    assert report["price_only_completed"] == 2


def test_session_flatten_wins_over_target_and_timeout():
    cfg = replace(config_fixture(), max_holding_seconds=120, entry_cutoff="15:29")
    rows = [{"bar_end": NOW.replace(hour=15, minute=28+i).isoformat(), "z_score": value,
             "spread": value, "baseline_mean": 0, "baseline_std": 1} for i, value in enumerate([2.2,2.1,.4])]
    report = analysis.simulate_excursions(rows, cfg)
    assert report["outcomes"] == {"session_flatten": 1}


def test_cli_writes_own_report_and_preserves_runtime_files(dataset, tmp_path):
    cfg, data, run, *_ = dataset
    selected = tmp_path / "config.json"
    selected.write_text(json.dumps(cfg.to_dict()), encoding="utf-8")
    before = {str(p):p.read_bytes() for p in run.iterdir() if p.is_file()}
    class Clock:
        @staticmethod
        def now(tz=None):return NOW
    output = tmp_path / "out"
    with patch.object(analysis, "datetime", Clock):
        assert analysis.main(["--data",str(data),"--run",str(run),"--config",str(selected),"--output",str(output)]) == 0
    assert json.loads((output / "report.json").read_text(encoding="utf-8"))["success"] is True
    assert before == {str(p):p.read_bytes() for p in run.iterdir() if p.is_file()}
    assert analysis.main(["--output",str(output)]) == 2


def test_watch_waits_for_download_and_stops_without_touching_sources(dataset, tmp_path):
    cfg, data, run, *_ = dataset
    selected = tmp_path / "config.json"
    selected.write_text(json.dumps(cfg.to_dict()), encoding="utf-8")
    output = tmp_path / "watch"
    class Clock:
        @staticmethod
        def now(tz=None):return NOW
    with patch.object(analysis, "datetime", Clock), \
            patch.object(analysis, "_find_data", side_effect=analysis.AnalysisWaiting("five_day_download_not_available")), \
            patch.object(analysis.time, "sleep", side_effect=KeyboardInterrupt) as sleep:
        result = analysis.main(["--watch", "--config", str(selected), "--output", str(output)])
    assert result == 130
    sleep.assert_called_once_with(60)
    report = json.loads((output / "report.json").read_text(encoding="utf-8"))
    assert report["status"] == "waiting"
    assert report["reason"] == "five_day_download_not_available"
    assert report["orders_sent"] == report["llm_calls"] == 0
    assert list(output.iterdir()) == [output / "report.json"]


def test_latest_run_is_selected_by_timestamp_before_mode(dataset, tmp_path):
    cfg, *_ = dataset
    result_root = tmp_path / "trading" / "Opportunity Engine" / "results"
    old_paper = result_root / "approved_pipeline_paper_20261111_090000_000000_old"
    new_demo = result_root / "approved_pipeline_demo_20261111_093000_000000_new"
    for directory in (old_paper, new_demo):
        directory.mkdir(parents=True)
        (directory / "runtime_config.json").write_text(json.dumps(cfg.to_dict()), encoding="utf-8")
    with patch.object(analysis, "BASE", tmp_path):
        assert analysis._find_run(cfg, NOW) == new_demo


def test_five_session_names_do_not_replace_minimum_bar_samples(dataset):
    cfg, data, _, manifest, rows, *_ = dataset
    rows = [rows[i * 65] for i in range(5)]
    write_lines(data / "bars.jsonl", rows)
    manifest["bars_sha256"] = hashlib.sha256((data / "bars.jsonl").read_bytes()).hexdigest()
    (data / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(analysis.AnalysisWaiting, match="insufficient_training_bars"):
        analysis.load_research(data, cfg, NOW)


def test_price_gap_censors_position_without_inventing_target_fill():
    cfg = config_fixture()
    start = NOW.replace(hour=9, minute=1)
    rows = [{"bar_end": (start+timedelta(minutes=i)).isoformat(), "z_score": value,
             "spread": value, "baseline_mean": 0, "baseline_std": 1}
            for i, value in ((0, 2.2), (3, .4))]
    report = analysis.simulate_excursions(rows, cfg)
    assert report["gap_count"] == 1
    assert report["price_only_completed"] == 0
    assert report["outcomes"] == {"censored_gap": 1}


def mark_partial(dataset):
    cfg, data, run, manifest, *_ = dataset
    manifest.update(status="partial", reason="pagination_incomplete",
        pagination_incomplete_days=[manifest["training_sessions"][0]],
        pagination_incomplete_details=[{"date": manifest["training_sessions"][0], "legs": {
            "stock": {"status": "available", "pages": 2, "reason": "duplicate_page"},
            "index": {"status": "available", "pages": 2, "reason": "no_progress"}}}])
    (data / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return cfg, data, run, manifest


def test_partial_collection_requires_explicit_option_and_is_provisional(dataset):
    cfg, data, run, manifest = mark_partial(dataset)
    before = {str(path): path.read_bytes() for folder in (data, run) for path in folder.iterdir() if path.is_file()}
    with pytest.raises(analysis.AnalysisWaiting, match="five_sessions_not_collected"):
        analysis.analyze(data, run, cfg, NOW)
    with patch("socket.create_connection", side_effect=AssertionError("외부 호출 금지")):
        report = analysis.analyze(data, run, cfg, NOW, allow_partial=True)
    assert report["success"] is True
    assert report["status"] == "analyzed_provisional"
    assert report["provisional"] is True
    quality = report["data_quality"]
    assert quality["collection_status"] == "partial"
    assert quality["partial_collection_used"] is True
    assert quality["pagination_incomplete_details"] == manifest["pagination_incomplete_details"]
    assert "partial_collection_explicitly_allowed_provisional_research_only" in quality["warnings"]
    assert report["orders_sent"] == report["llm_calls"] == report["broker_calls"] == 0
    assert before == {str(path): path.read_bytes() for folder in (data, run) for path in folder.iterdir() if path.is_file()}


@pytest.mark.parametrize("status,reason,exception,expected", [
    ("failed", "pagination_incomplete", analysis.AnalysisWaiting, "five_sessions_not_collected"),
    ("failed", "collection_setup_failed", analysis.AnalysisDataError, "research_collection_setup_failed"),
    ("partial", "collection_setup_failed", analysis.AnalysisDataError, "research_collection_setup_failed")])
def test_allow_partial_does_not_accept_failed_collection(dataset, status, reason, exception, expected):
    cfg, data, run, manifest = mark_partial(dataset)
    manifest.update(status=status, reason=reason)
    (data / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(exception, match=expected):
        analysis.analyze(data, run, cfg, NOW, allow_partial=True)


def test_allow_partial_still_requires_all_five_sessions(dataset):
    cfg, data, run, manifest = mark_partial(dataset)
    rows = dataset[4][65:]
    write_lines(data / "bars.jsonl", rows)
    manifest["bars_sha256"] = hashlib.sha256((data / "bars.jsonl").read_bytes()).hexdigest()
    (data / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(analysis.AnalysisWaiting, match="five_sessions_have_missing_bars"):
        analysis.analyze(data, run, cfg, NOW, allow_partial=True)


@pytest.mark.parametrize("invalid", ["hash", "beta"])
def test_allow_partial_keeps_hash_and_runtime_beta_validation(dataset, invalid):
    cfg, data, run, manifest = mark_partial(dataset)
    if invalid == "hash":
        manifest["bars_sha256"] = "0" * 64
        (data / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        expected, exception = "research_bars_hash_mismatch", analysis.AnalysisDataError
    else:
        (run / "runtime_config.json").write_text(json.dumps(replace(cfg, beta_calibration=None).to_dict()), encoding="utf-8")
        expected, exception = "daily_beta_not_ready", analysis.AnalysisWaiting
    with pytest.raises(exception, match=expected):
        analysis.analyze(data, run, cfg, NOW, allow_partial=True)


def test_allow_partial_cli_reports_provisional_in_terminal(dataset, tmp_path, capsys):
    cfg, data, run, _ = mark_partial(dataset)
    selected = tmp_path / "config.json"
    selected.write_text(json.dumps(cfg.to_dict()), encoding="utf-8")
    output = tmp_path / "partial"
    class Clock:
        @staticmethod
        def now(tz=None):return NOW
    with patch.object(analysis, "datetime", Clock):
        result = analysis.main(["--allow-partial", "--data", str(data), "--run", str(run),
            "--config", str(selected), "--output", str(output)])
    assert result == 0
    compact = json.loads(capsys.readouterr().out.strip())
    assert compact["provisional"] is True
    assert compact["status"] == "analyzed_provisional"


def test_cli_captures_evaluation_time_after_appended_log_snapshots(dataset, tmp_path):
    cfg, data, run, *_ = dataset
    selected = tmp_path / "config.json"
    selected.write_text(json.dumps(cfg.to_dict()), encoding="utf-8")
    output = tmp_path / "race"
    appended = pair(cfg, NOW, 102.2, 50.2).to_dict()
    appended["observed_at"] = (NOW+timedelta(seconds=1)).isoformat()
    capture = analysis.read_run_snapshots
    state = {"captured": False}
    class Clock:
        @staticmethod
        def now(tz=None):
            return NOW+timedelta(seconds=2) if state["captured"] else NOW
    def append_then_capture(directory):
        with (run / "observations.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(appended)+"\n")
        snapshots = capture(directory)
        state["captured"] = True
        return snapshots
    with patch.object(analysis, "datetime", Clock), \
            patch.object(analysis, "read_run_snapshots", side_effect=append_then_capture) as read:
        result = analysis.main(["--data", str(data), "--run", str(run),
            "--config", str(selected), "--output", str(output)])
    assert result == 0
    read.assert_called_once_with(run)
    report = json.loads((output / "report.json").read_text(encoding="utf-8"))
    assert report["success"] is True
    assert report["available_today_bars"] == 11
    assert report["as_of"] == (NOW+timedelta(seconds=2)).isoformat()


def test_snapshots_still_reject_genuinely_future_observations(dataset):
    cfg, data, run, *_ = dataset
    future = pair(cfg, NOW, 102.2, 50.2).to_dict()
    future["observed_at"] = (NOW+timedelta(seconds=1)).isoformat()
    with (run / "observations.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(future)+"\n")
    snapshots = analysis.read_run_snapshots(run)
    with pytest.raises(analysis.AnalysisDataError, match="future_run_bar"):
        analysis.analyze(data, run, cfg, NOW, run_snapshots=snapshots)


def test_append_after_fixed_snapshot_is_deferred_to_next_cycle(dataset):
    cfg, data, run, *_ = dataset
    snapshots = analysis.read_run_snapshots(run)
    future = pair(cfg, NOW, 102.2, 50.2).to_dict()
    future["observed_at"] = (NOW+timedelta(seconds=1)).isoformat()
    with (run / "observations.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(future)+"\n")
    report = analysis.analyze(data, run, cfg, NOW, run_snapshots=snapshots)
    assert report["available_today_bars"] == 10
    assert report["run_quality"]["observations"]["rows"] == 10
