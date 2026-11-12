"""과거 평가일의 5세션 고정 분석을 공개 형식의 합성 파일만으로 확인한다."""
from dataclasses import replace
from datetime import date, datetime, timedelta
import hashlib
import json
from unittest.mock import patch

import pytest

from week04.validation import analyze_fixed_five_day as analysis
from week04.validation import analyze_trading_windows as windows
from opportunity.models import KST
from opportunity.synthetic import demo_config


EVALUATION = date(2026, 11, 10)
NOW = datetime(2026, 11, 11, 11, 0, tzinfo=KST)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def write_bars(directory, rows, manifest):
    raw = "".join(json.dumps(row) + "\n" for row in rows).encode("utf-8")
    (directory / "bars.jsonl").write_bytes(raw)
    manifest["bars_sha256"] = hashlib.sha256(raw).hexdigest()
    write_json(directory / "manifest.json", manifest)


@pytest.fixture
def retrospective_files(tmp_path):
    original = demo_config()
    cfg = replace(original, baseline_window=60, max_holding_seconds=3600,
        naver=replace(original.stock, symbol="A116C000", name="삼성전자 선물 2026-12",
                      underlying_name="삼성전자", contract_month="2026-12", expiry_date="2026-12-10", multiplier=10),
        index=replace(original.index, symbol="A056C000", name="미니코스피 선물 2026-12",
                      contract_month="2026-12", expiry_date="2026-12-10", multiplier=50000))
    data = tmp_path / "data"
    data.mkdir()
    sessions = windows.previous_sessions(EVALUATION)
    rows = []
    for n, session in enumerate(sessions):
        start = datetime.combine(session, datetime.min.time(), KST).replace(hour=9, minute=1)
        for i in range(65):
            rows.append({"bar_end": (start + timedelta(minutes=i)).isoformat(),
                "session_date": session.isoformat(), "stock_close": 100+n*.2+i*.01+(i % 3)*.04,
                "index_close": 50+i*.01, "stock_volume": 10, "index_volume": 10})
    start = datetime.combine(EVALUATION, datetime.min.time(), KST).replace(hour=9, minute=24)
    for i in range(10):
        rows.append({"bar_end": (start + timedelta(minutes=i)).isoformat(),
            "session_date": EVALUATION.isoformat(), "stock_close": 102+i*.01,
            "index_close": 50+i*.01, "stock_volume": 10, "index_volume": 10})
    manifest = {"schema": "domestic_bar_research_v1", "status": "collected",
        "symbols": {"stock": cfg.stock.symbol, "index": cfg.index.symbol},
        "contract_month": "2026-12", "as_of": NOW.isoformat(),
        "evaluation_date": EVALUATION.isoformat(),
        "training_sessions": [day.isoformat() for day in sessions],
        "days": [], "bars_file": "bars.jsonl", "complete_sessions_verified": False,
        "time_label": "REST_label_plus_one_minute_unverified", "live_execution_verified": False}
    write_bars(data, rows, manifest)

    close_days = windows.previous_sessions(EVALUATION, count=21)
    raw = {cfg.stock.symbol: [], cfg.index.symbol: []}
    stock, index = 100., 50.
    for i, day in enumerate(close_days):
        if i:
            x = ((i-1) % 7 - 3) / 1000
            index *= 1+x
            stock *= 1+.001+1.2*x
        for symbol, price in ((cfg.stock.symbol, stock), (cfg.index.symbol, index)):
            raw[symbol].append({"symbol": symbol, "date": day.isoformat(), "close": repr(price), "volume": 10})
    stock_identity = {"name": "삼성전자", "symbol": cfg.stock.symbol, "contract_month": "2026-12",
                      "expiry_date": "2026-12-10", "master_multiplier": 10.0}
    index_identity = {"name": "미니코스피200", "symbol": cfg.index.symbol, "contract_month": "2026-12",
                      "expiry_date": "2026-12-10", "multiplier": 50000.0, "kind": "index"}
    daily = {"status": "success", "mode": "domestic_demo_stock_comparison",
        "source": "NH_DOMESTIC_DEMO_REST", "as_of": (NOW-timedelta(minutes=2)).isoformat(),
        "completed_at": (NOW-timedelta(minutes=1)).isoformat(),
        "contract_month": "2026-12", "contract_series": "same_month_without_roll",
        "stocks": [stock_identity], "index": index_identity, "raw_daily_rows": raw,
        "quotes": {symbol: {"symbol": symbol, "identity_verified": True, "status": "available",
            "contract_month": "2026-12", "expiry_date": "2026-12-10", "collected_at": NOW.isoformat()}
            for symbol in raw}}
    report_path = tmp_path / "daily.json"
    write_json(report_path, daily)
    return cfg, data, report_path, manifest, rows, daily


def test_reconstructs_beta_from_only_previous_twenty_one_session_closes(retrospective_files):
    cfg, _, _, _, _, daily = retrospective_files
    for symbol in daily["raw_daily_rows"]:
        # 평가일과 미래의 잘못된 값도 과거 베타 계산에 관여하면 안 된다.
        daily["raw_daily_rows"][symbol].extend([
            {"symbol": symbol, "date": EVALUATION.isoformat(), "close": "NaN", "volume": -1},
            {"symbol": symbol, "date": "2026-11-11", "close": True, "volume": False}])
    fit = analysis.reconstruct_beta(daily, cfg, EVALUATION, NOW)
    assert fit["samples"] == 20
    assert fit["beta"] == pytest.approx(1.2)
    assert fit["last_price_date"] == windows.previous_sessions(EVALUATION, count=1)[0].isoformat()
    assert fit["point_in_time_verified"] is False


def test_fixed_analysis_is_retrospective_without_fabricated_sixty_bar_comparison(retrospective_files):
    cfg, data, daily, *_ = retrospective_files
    with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("외부 호출 금지")), \
            patch("socket.create_connection", side_effect=AssertionError("외부 호출 금지")):
        report = analysis.analyze(data, daily, cfg, EVALUATION, NOW)
    assert report["success"] is True
    assert report["status"] == "analyzed_provisional" and report["provisional"] is True
    assert report["evaluation_date"] == EVALUATION.isoformat()
    assert report["daily_beta"]["samples"] == 20
    assert report["point_in_time_verified"] is False
    assert report["calibration_basis"] == "reconstructed_from_later_collected_history"
    assert "comparisons" not in report
    assert report["fixed_five_day"]["evaluated_bars"] == 10
    assert report["orders_sent"] == report["llm_calls"] == report["broker_calls"] == 0
    assert report["execution_allowed"] is False


@pytest.mark.parametrize("fault", ["hash", "month", "future_manifest", "training_session"])
def test_invalid_or_future_training_manifest_is_rejected(retrospective_files, fault):
    cfg, data, daily, manifest, *_ = retrospective_files
    if fault == "hash": manifest["bars_sha256"] = "0"*64
    elif fault == "month": manifest["contract_month"] = "2026-11"
    elif fault == "future_manifest": manifest["as_of"] = (NOW+timedelta(seconds=1)).isoformat()
    else: manifest["training_sessions"][-1] = EVALUATION.isoformat()
    write_json(data / "manifest.json", manifest)
    with pytest.raises(windows.AnalysisDataError):
        analysis.analyze(data, daily, cfg, EVALUATION, NOW)


def test_missing_training_day_does_not_fall_back_to_four_sessions(retrospective_files):
    cfg, data, daily, manifest, rows, _ = retrospective_files
    missing = manifest["training_sessions"][0]
    rows = [row for row in rows if row["session_date"] != missing]
    write_bars(data, rows, manifest)
    with pytest.raises((windows.AnalysisWaiting, windows.AnalysisDataError)):
        analysis.analyze(data, daily, cfg, EVALUATION, NOW)


def test_partial_collection_requires_explicit_research_override(retrospective_files):
    cfg, data, daily, manifest, *_ = retrospective_files
    manifest["status"] = "partial"
    write_json(data / "manifest.json", manifest)
    with pytest.raises(windows.AnalysisWaiting):
        analysis.analyze(data, daily, cfg, EVALUATION, NOW)
    report = analysis.analyze(data, daily, cfg, EVALUATION, NOW, allow_partial=True)
    assert report["provisional"] is True and report["execution_allowed"] is False


@pytest.mark.parametrize("fault", ["missing_close", "zero_volume", "contract_identity", "unverified_quote"])
def test_beta_never_reuses_missing_or_other_contract_data(retrospective_files, fault):
    cfg, _, _, _, _, daily = retrospective_files
    symbol = cfg.stock.symbol
    if fault == "missing_close": daily["raw_daily_rows"][symbol].pop(2)
    elif fault == "zero_volume": daily["raw_daily_rows"][symbol][2]["volume"] = 0
    elif fault == "contract_identity": daily["stocks"][0]["contract_month"] = "2026-11"
    else: daily["quotes"][symbol]["identity_verified"] = False
    with pytest.raises((windows.AnalysisWaiting, windows.AnalysisDataError)):
        analysis.reconstruct_beta(daily, cfg, EVALUATION, NOW)


def test_cli_writes_only_requested_output_and_preserves_inputs(retrospective_files, tmp_path, monkeypatch):
    cfg, data, daily, *_ = retrospective_files
    config = tmp_path / "config.json"
    write_json(config, cfg.to_dict())
    before = {p: p.read_bytes() for p in [daily, config, data / "bars.jsonl", data / "manifest.json"]}
    output = tmp_path / "result"
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)
    monkeypatch.setattr(analysis, "datetime", Clock)
    with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("외부 호출 금지")):
        code = analysis.main(["--data", str(data), "--daily-report", str(daily),
            "--config", str(config), "--evaluation-date", EVALUATION.isoformat(), "--output", str(output)])
    assert code == 0
    result = json.loads((output / "report.json").read_text(encoding="utf-8"))
    assert result["point_in_time_verified"] is False and result["orders_sent"] == 0
    assert all(p.read_bytes() == raw for p, raw in before.items())
    assert analysis.main(["--data", str(data), "--daily-report", str(daily),
        "--config", str(config), "--evaluation-date", EVALUATION.isoformat(), "--output", str(output)]) == 2
