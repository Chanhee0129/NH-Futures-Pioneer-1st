"""Assemble handoff_C.json for D from the published C1/C2 outputs (atomic, last step)."""
from __future__ import annotations

import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .qualify import atomic_write_text, sha256_file


def load(path):
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--runtime", type=Path, default=Path("week05/european_open/runtime"))
    a.add_argument("--results", type=Path, default=Path("week05/european_open/results"))
    a.add_argument("--tests", default="")
    args = a.parse_args(argv)
    cov = load(args.results / "market_data/coverage_report.json") or {}
    prov = load(args.results / "market_data/data_provenance.json") or {}
    study = load(args.results / "market_study/european_open_baseline.json") or {}
    loop = load(args.results / "research_loop/research_loop_report.json") or {}
    counts = study.get("split_counts", {})
    bars, sess = args.runtime / "verified_mgc_bars.csv", args.runtime / "verified_sessions.csv"
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    b1 = study.get("arms", {}).get("B1_baseline_breakout", {})
    handoff = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": cov.get("status", "BLOCKED"),
        "actual_91bar_eligible": cov.get("actual_91bar_eligible", 0),
        "actual_months_verified": cov.get("months_with_eligible_sessions", []),
        "train_validation_test_counts": counts,
        "actual_eligible_train_sessions_ge_30": counts.get("train", 0) >= 30,
        "llm_30_train_gate": "PASS" if counts.get("train", 0) >= 30 else "FAIL",
        "final_60_30_30_gate": "PASS" if study.get("gates", {}).get("final_promotion_60_30_30") else "FAIL",
        "test_dates_sealed": study.get("test_dates_sealed_no_metrics", []),
        "macro_day_exclusions": cov.get("eligible_macro_event_sessions"),
        "placebo_comparable": study.get("placebo_comparable"),
        "baseline_B1_net_after_base_costs_usd": {k: b1.get(k, {}).get("base", {}).get("net_usd") for k in ("train", "validation")},
        "research_loop_status": loop.get("status"), "llm_calls": loop.get("llm_calls", 0),
        "OOS_consumed": False, "nh_orders": 0, "nh_network_calls": 0,
        "data_paths": {
            "verified_mgc_bars.csv": {"path": str(bars), "sha256": sha256_file(bars) if bars.exists() else None},
            "verified_sessions.csv": {"path": str(sess), "sha256": sha256_file(sess) if sess.exists() else None}},
        "raw_source_sha256": prov.get("source_files", {}).get("dataset_json", {}).get("sha256"),
        "raw_source_bytes": prov.get("source_files", {}).get("dataset_json", {}).get("bytes"),
        "no_go_incomplete_91_minute_window_dates": cov.get("no_go_incomplete_91_minute_window_dates", []),
        "no_go_cause": "MGCZ26 was a thin deferred month before the 2026-07-29 roll; NH history for MGCQ26/MGCM26 "
                       "was not captured. Fix: obtain expired-month 1-minute history (e.g. CME DataMine / Databento "
                       "GLBX.MDP3 ohlcv-1m, paid) or keep collecting forward sessions.",
        "tests": args.tests, "git_head": head,
        "do_not_edit_owner_D": ["research_agent.py", "run_research.py"],
    }
    atomic_write_text(args.results / "handoff_C.json", json.dumps(handoff, indent=2, ensure_ascii=False))
    print(json.dumps({k: handoff[k] for k in ("status", "actual_91bar_eligible", "train_validation_test_counts", "llm_30_train_gate", "final_60_30_30_gate")}))


if __name__ == "__main__":
    main()
