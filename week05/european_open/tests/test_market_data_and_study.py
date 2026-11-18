"""C1/C2 tests: qualification flags, atomic publish, Test sealing, ledger reconciliation.
All data here is synthetic and labelled as such; no network, no NH, no LLM."""
import csv
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from week05.european_open.core import read_bars, read_sessions
from week05.european_open.market_data import qualify as q
from week05.european_open.market_study import study
from week05.european_open.sample_data import make_synthetic

UTC = timezone.utc


def synth_rows(days, volume=40, drop=None, symbol="MGCZ26"):
    rows = []
    for d in days:
        for h in (7, 8, 9):
            for t in q.window_starts(d, h):
                if drop and (d, t) in drop:
                    continue
                rows.append({"symbol": symbol, "start": t.isoformat(), "open": 100.0, "high": 100.2,
                             "low": 99.9, "close": 100.1, "volume": volume, "label_verified": True,
                             "source": "SYNTHETIC_TEST"})
    return rows


def dedupe(rows):
    seen, out = set(), []
    for r in rows:
        if r["start"] in seen:
            continue
        seen.add(r["start"])
        out.append(r)
    return out


def run_q(rows, first, last, holidays=None, macro=None, scope=True):
    idx = q.load_bars(rows)
    return q.qualify(idx, "MGCZ26", first, last, holidays or {}, {2026}, macro or [], scope), idx


def test_complete_liquid_window_eligible_after_roll_transition():
    days = [date(2026, 9, d) for d in (1, 2, 3, 4, 7)]
    cov, _ = run_q(dedupe(synth_rows(days, volume=40)), days[0], days[-1])
    assert [c["roll_transition"] for c in cov] == [True, True, True, False, False]
    assert [c["eligible"] for c in cov] == [False, False, False, True, True]


def test_missing_minute_is_never_filled_and_flags_incomplete():
    days = [date(2026, 9, d) for d in (1, 2, 3, 4, 7)]
    gap = q.window_starts(days[4], 8)[50]
    cov, _ = run_q(dedupe(synth_rows(days, drop={(days[4], gap)})), days[0], days[-1])
    last = cov[-1]
    assert last["windows"][8]["present"] == 90 and last["windows"][8]["missing"] == 1
    assert "NO_GO_INCOMPLETE_91_MINUTE_WINDOW" in last["exclusion_reasons"] and not last["eligible"]


def test_illiquid_deferred_month_not_contract_verified():
    days = [date(2026, 9, d) for d in (1, 2, 3, 4, 7)]
    cov, _ = run_q(dedupe(synth_rows(days, volume=10)), days[0], days[-1])  # 910 < 2000
    assert not any(c["contract_verified"] for c in cov)
    assert all("ILLIQUID_DEFERRED_CONTRACT" in c["exclusion_reasons"] for c in cov)


def test_holiday_and_macro_flags_and_unverified_calendar():
    days = [date(2026, 8, d) for d in (25, 26, 27, 28, 31)]
    macro = [{"date": date(2026, 8, 28), "time": (7, 0), "org": "ONS", "name": "GDP", "url": "x"},
             {"date": date(2026, 8, 27), "time": (12, 0), "org": "BoE", "name": "MPC", "url": "x"}]
    cov, _ = run_q(dedupe(synth_rows(days)), days[0], days[-1], holidays={date(2026, 8, 31): "Summer bank holiday"}, macro=macro)
    by = {c["london_date"]: c for c in cov}
    assert by[date(2026, 8, 28)]["macro_event"] and not by[date(2026, 8, 27)]["macro_event"]  # 12:00 out of window
    assert not by[date(2026, 8, 31)]["lse_open_verified"]
    cov2, _ = run_q(dedupe(synth_rows(days)), days[0], days[-1], scope=False)
    assert not any(c["eligible"] for c in cov2)


def test_conflicting_duplicate_bar_blocks_window():
    days = [date(2026, 9, d) for d in (1, 2, 3, 4, 7)]
    rows = dedupe(synth_rows(days))
    target = q.window_starts(days[-1], 8)[45].isoformat()
    bad = dict(next(r for r in rows if r["start"] == target)); bad["close"] = 100.2
    cov, idx = run_q(rows + [bad], days[0], days[-1])
    assert len(idx.conflicts) == 1
    assert not cov[-1]["windows"][8]["complete"] and not cov[-1]["eligible"]


def test_synthetic_dataset_rejected():
    with pytest.raises(ValueError, match="SYNTHETIC"):
        q.load_bars([{"symbol": "MGCZ26", "start": "2026-09-01T07:00:00+00:00", "synthetic": True}])


def test_atomic_write_leaves_no_temp(tmp_path):
    p = tmp_path / "x.csv"
    q.atomic_write_text(p, "a\n")
    assert p.read_text() == "a\n" and not list(tmp_path.glob(".*.tmp"))


def test_published_bars_respect_core_contract(tmp_path):
    days = [date(2026, 9, d) for d in (1, 2, 3, 4, 7, 8)]
    cov, idx = run_q(dedupe(synth_rows(days)), days[0], days[-1])
    q.atomic_write_text(tmp_path / "b.csv", q.csv_text(q.BAR_COLUMNS, q.bar_rows(idx, cov)))
    q.atomic_write_text(tmp_path / "s.csv", q.csv_text(q.SESSION_COLUMNS, q.session_rows(cov)))
    bars = read_bars(tmp_path / "b.csv")
    sessions = read_sessions(tmp_path / "s.csv")
    assert len(sessions) == 3
    assert all((b.market_available_at - b.end).total_seconds() == 2 for b in bars)


@pytest.fixture(scope="module")
def synth(tmp_path_factory):
    out = tmp_path_factory.mktemp("synth")
    b, s = make_synthetic(out, days=60)
    return read_bars(b), read_sessions(s)


def test_study_never_scores_test_dates(synth):
    bars, sessions = synth
    report, feats, ledger = study.run_study(bars, sessions)
    test_dates = set(report["test_dates_sealed_no_metrics"])
    assert test_dates and not any(t["london_date"] in test_dates for t in ledger)
    assert report["oos_consumed"] is False and report["orders_sent"] == 0
    assert report["gates"]["final_promotion_60_30_30"] is False
    n_tv = report["split_counts"]["train"] + report["split_counts"]["validation"]
    assert report["placebo_comparable_sessions"] <= n_tv


def test_cost_scenarios_monotone_and_b0_zero(synth):
    bars, sessions = synth
    report, _, _ = study.run_study(bars, sessions)
    b1 = report["arms"]["B1_baseline_breakout"]["train"]
    nets = [b1[c]["net_usd"] for c in ("zero", "base", "x2", "x4")]
    assert nets == sorted(nets, reverse=True)
    assert all(m["net_usd"] == 0 for m in report["arms"]["B0_no_trade"]["train"].values())


def test_reconcile_detects_mismatch():
    with pytest.raises(AssertionError):
        study.reconcile({"trades": [{"london_date": "2026-09-01", "net_usd": 5.0}],
                         "daily_net_usd": {"2026-09-01": 4.0}})
