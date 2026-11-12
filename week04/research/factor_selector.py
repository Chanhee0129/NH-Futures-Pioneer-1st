"""Pre-registered selection policy. Thresholds are constants written before any
result was looked at; they are not tuned on validation or test data.

Order of decisions
1. An LLM strategy replaces the baseline only if it beats it out of sample, after
   costs, with enough trades, without relying on one day, and survives the cost stress.
2. Otherwise the baseline stays - if the baseline itself clears cost and risk checks.
3. Otherwise new orders are halted and the system runs in SHADOW.
"""
from __future__ import annotations

MIN_TEST_TRADES = 5
MIN_OOS_TRADES = 8            # validation + test
MAX_BEST_DAY_SHARE = 0.6
THETA_GRID = (1.0, 1.5, 2.0, 2.5, 3.0)
MIN_TRAIN_TRADES = 5
DEFAULT_THETA = 2.0


def choose_theta(results):
    """results: {theta: summary on the TRAIN window}. Returns (theta, note)."""
    eligible = {theta: s for theta, s in results.items() if s["trades"] >= MIN_TRAIN_TRADES and s["net_pnl"] > 0}
    if not eligible:
        return DEFAULT_THETA, "train_unprofitable_default_theta"
    best = max(eligible, key=lambda theta: (eligible[theta]["net_pnl"], -theta))
    return best, "train_grid"


def _oos(row):
    return {"trades": row["validation"]["trades"] + row["test"]["trades"],
            "net_pnl": row["validation"]["net_pnl"] + row["test"]["net_pnl"]}


def passes_cost_and_risk(row):
    """Checks shared by every strategy that wants to send orders."""
    oos, reasons = _oos(row), []
    if oos["trades"] < MIN_OOS_TRADES:
        reasons.append(f"표본 외 거래 {oos['trades']}건 < {MIN_OOS_TRADES}건")
    if oos["net_pnl"] <= 0:
        reasons.append(f"표본 외 비용 차감 순손익 {oos['net_pnl']:,.0f}원 ≤ 0")
    if row["test"]["net_pnl"] <= 0:
        reasons.append(f"Test 순손익 {row['test']['net_pnl']:,.0f}원 ≤ 0")
    stress = row.get("stress_test")
    if stress is not None and stress["net_pnl"] <= 0:
        reasons.append(f"비용 스트레스(슬리피지 1틱) Test 순손익 {stress['net_pnl']:,.0f}원 ≤ 0")
    share = row["test"].get("best_day_share")
    if share is not None and share > MAX_BEST_DAY_SHARE:
        reasons.append(f"Test 수익의 {share:.0%}가 하루에 집중")
    return not reasons, reasons


def beats_baseline(row, baseline):
    reasons = []
    if row["test"]["trades"] < MIN_TEST_TRADES:
        reasons.append(f"Test 거래 {row['test']['trades']}건 < {MIN_TEST_TRADES}건")
    if row["validation"]["net_pnl"] <= baseline["validation"]["net_pnl"]:
        reasons.append("Validation 순손익이 Baseline 이하")
    if row["test"]["net_pnl"] <= baseline["test"]["net_pnl"]:
        reasons.append("Test 순손익이 Baseline 이하")
    forward = row.get("walk_forward")
    if forward is not None and forward["net_pnl"] <= 0:
        reasons.append(f"Walk-forward 순손익 {forward['net_pnl']:,.0f}원 ≤ 0")
    return not reasons, reasons


def select(rows, *, baseline_name="baseline_zscore"):
    """rows: {strategy_name: {'kind','validation','test','stress_test','walk_forward', ...}}

    Returns the decision record written to selected_strategy.json.
    """
    baseline = rows[baseline_name]
    considered = []
    winner = None
    challengers = sorted((name for name, row in rows.items() if row.get("kind") in {"llm_single", "llm_multi", "llm_gated"}),
                         key=lambda name: -rows[name]["validation"]["net_pnl"])   # ranked on validation only
    for name in challengers:
        row = rows[name]
        ok_cost, why_cost = passes_cost_and_risk(row)
        ok_base, why_base = beats_baseline(row, baseline)
        considered.append({"strategy": name, "kind": row["kind"], "accepted": ok_cost and ok_base,
                           "reasons": why_cost + why_base})
        if winner is None and ok_cost and ok_base:
            winner = name
    baseline_ok, baseline_reasons = passes_cost_and_risk(baseline)
    if winner:
        decision = {"strategy": winner, "live_mode": "DEMO_ELIGIBLE", "llm_contribution": True,
                    "reason": "LLM 팩터 전략이 표본 외·비용 차감 기준으로 Baseline을 상회"}
    elif baseline_ok:
        decision = {"strategy": baseline_name, "live_mode": "DEMO_ELIGIBLE", "llm_contribution": False,
                    "reason": "LLM 팩터의 추가 가치가 확인되지 않아 Baseline 유지"}
    else:
        decision = {"strategy": baseline_name, "live_mode": "SHADOW", "llm_contribution": False,
                    "reason": "Baseline이 비용·위험 검증을 통과하지 못해 신규 주문 중단, SHADOW 관측만 수행"}
    decision.update(baseline_check={"passed": baseline_ok, "reasons": baseline_reasons},
                    challengers=considered,
                    policy={"min_test_trades": MIN_TEST_TRADES, "min_oos_trades": MIN_OOS_TRADES,
                            "max_best_day_share": MAX_BEST_DAY_SHARE, "theta_grid": list(THETA_GRID),
                            "ranking": "validation net PnL only; test is read once for the final check"})
    return decision
