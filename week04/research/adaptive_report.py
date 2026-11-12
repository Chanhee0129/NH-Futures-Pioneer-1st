"""Run the cost-aware study over the fixed pair universe and write the result set.

    python -X utf8 -m week04.research.adaptive_report --llm          # new Claude proposals (API cost)
    python -X utf8 -m week04.research.adaptive_report --replay week04/results/cost_aware/factor_candidates.json

Every file carries the run id; nothing under week04/results/ written by earlier runs is
touched. A file is written only when the step behind it actually ran.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import glob
import json
import os
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd

from . import DSL_VERSION, adaptive, expectancy as ex, factor_generator as gen, sim
from .universe_pairs import BOARD_REJECTS, PAIRS

WEEK04 = Path(__file__).resolve().parents[1]
OUT = WEEK04 / "results" / "cost_aware"
KST = timezone(timedelta(hours=9))
STRATEGY_VERSION = "cost-aware-adaptive-1.0"
MIN_OOS_TRADES = 8
STORED_PROPOSALS = ("research_samsung_mini", "research_samsung_hynix", "research_hynix_mini")
COST_AWARE_OBJECTIVE = (
    "Costs dominate: a round trip costs about {cost:.0f} bp of leg-A notional while the typical reversion of a "
    "2-sigma excursion is about {move:.0f} bp. A factor is useful only if it separates the few excursions whose "
    "favourable move exceeds the cost (and comes before the stop) from the many that do not. Propose factors that "
    "predict the SIZE of the coming move relative to cost, the speed of reversion, or regime states (trend vs "
    "mean reversion, volatility expansion, volume shocks, time of day) in which reverting trades pay. "
    "Sign convention: the factor is multiplied by the trade direction, so a larger value should mean a better trade.")


def git_sha():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=WEEK04, capture_output=True, text=True,
                              timeout=10).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def board(path):
    rows = {}
    if Path(path).exists():
        with Path(path).open(encoding="utf-8-sig") as stream:
            for row in csv.DictReader(stream):
                rows[row["symbol"]] = row
    return rows


def _f(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def stored_factors():
    seen, out = set(), []
    for name in STORED_PROPOSALS:
        path = WEEK04 / "results" / name / "llm_proposals_20261112.json"
        if not path.exists():
            continue
        for factor in json.loads(path.read_text(encoding="utf-8"))["factors"]:
            if factor.get("generation_model") == "seed_library" or not factor.get("formula"):
                continue
            if factor["formula"] in seen:
                continue
            seen.add(factor["formula"])
            out.append({"name": factor["name"], "formula": factor["formula"], "hypothesis": factor.get("hypothesis"),
                        "generation_model": factor.get("generation_model"), "origin": f"{name} (2026-11-12 오전)",
                        "generation_prompt_hash": factor.get("generation_prompt_hash")})
    return out


def llm_provider(key, pair, *, use_llm, env_file, replay, llm_log, log):
    """Returns a callable that study() invokes with the train window to obtain factor candidates."""
    def provide(panel, splits, result):
        factors = stored_factors()
        if replay is not None:
            known = {f["formula"] for f in factors}
            for stored in replay.get(key, []):      # proposals made for this pair in the recorded run
                if stored["formula"] not in known:
                    known.add(stored["formula"])
                    factors.append({**{k: stored.get(k) for k in ("name", "formula", "hypothesis", "failure_conditions",
                                                                 "generation_model", "generation_prompt_hash",
                                                                 "data_cutoff")}, "origin": "cost_aware_round"})
            return factors
        if not use_llm:
            return factors
        cost_bps = result["feasibility"].get("round_trip_cost_bps")
        train = result["mean_reversion"]["train"] if "mean_reversion" in result else None
        summary = gen.train_summary(panel[panel["present"]], splits["train"], pair["label"],
                                    {"round_trip_cost_bps_of_leg_a_notional": None if cost_bps is None else round(cost_bps, 1),
                                     "note": "market orders on both legs, today's tick size, 0.5 tick slippage per fill"})
        payload = gen.build_payload(summary, [{"name": f["name"], "formula": f["formula"]} for f in factors[:40]],
                                    None, 10, 1)
        payload["cost_aware_objective"] = COST_AWARE_OBJECTIVE.format(
            cost=cost_bps or 0.0, move=1.5 * (summary["spread_change_std_bps"].get("60bar") or 0.0))
        entry = {"pair": key, "prompt_hash": gen.prompt_hash(payload), "requested_at": datetime.now(KST).isoformat()}
        try:
            proposals, usage = gen.call_claude(payload, env_file)
            entry.update(status="ok", proposals=len(proposals), **usage)
            for item in proposals:
                if isinstance(item, dict) and item.get("formula"):
                    factors.append({"name": item.get("name"), "formula": item["formula"],
                                    "hypothesis": item.get("hypothesis"), "generation_model": usage["model"],
                                    "origin": "cost_aware_round", "generation_prompt_hash": entry["prompt_hash"],
                                    "failure_conditions": item.get("failure_conditions"),
                                    "data_cutoff": splits["train"][-1]})
        except Exception as exc:        # fixed codes only
            entry.update(status="failed", error=getattr(exc, "code", type(exc).__name__))
        llm_log.append(entry)
        log(f"  [{key}] LLM: {entry.get('status')} {entry.get('proposals', 0)} proposals")
        return factors
    return provide


def oos_trades(result, strategy):
    return [t for t in result.get("trades", []) if t["strategy"] == strategy and t["split"] in ("validation", "test")]


def bootstrap_p(result, strategy, *, samples=2000, seed=20261112):
    """Day-block bootstrap: probability that the mean out-of-sample daily PnL is <= 0."""
    days = result["splits"]["validation"] + result["splits"]["test"]
    daily = {day: 0.0 for day in days}
    for trade in oos_trades(result, strategy):
        daily[trade["date"]] += trade["net_pnl"]
    values = np.array(list(daily.values()))
    if not len(values) or not np.any(values != 0):
        return None
    rng = np.random.default_rng(seed)
    means = rng.choice(values, size=(samples, len(values)), replace=True).mean(axis=1)
    return float((means <= 0).mean())


def gates(result, strategy, candidates_tested, order_path_verified):
    """The five gates for one pair/strategy. Returns (passed: dict, reasons: dict)."""
    row = result["strategies"][strategy]
    reasons = {f"gate{i}": [] for i in range(1, 6)}
    feasibility = result["feasibility"]
    if not feasibility.get("feasible_under_limits"):
        reasons["gate1"].append(feasibility.get("infeasible_reason", "정수 헤지 불가"))
    if result.get("board_problem"):
        reasons["gate1"].append(result["board_problem"])
    if "validation" not in row:
        reasons["gate2"].append(row.get("reason") or row.get("status", "전략 미평가"))
        reasons["gate3"].append("평가할 표본 외 결과 없음")
    else:
        oos_n = row["validation"]["trades"] + row["test"]["trades"]
        oos_net = row["validation"]["net_pnl"] + row["test"]["net_pnl"]
        if oos_n < MIN_OOS_TRADES:
            reasons["gate2"].append(f"표본 외 거래 {oos_n}건 < {MIN_OOS_TRADES}건")
        if row["kind"] in ("baseline", "filtered", "expectancy", "llm", "ou") and not result["mean_reversion"]["train"]["mean_reversion_valid"]:
            reasons["gate2"].append("학습 구간에서 평균회귀가 유효하지 않음")
        if oos_net <= 0:
            reasons["gate3"].append(f"표본 외 순손익 {oos_net:,.0f}원 ≤ 0")
        if row["test"]["net_pnl"] <= 0:
            reasons["gate3"].append(f"Test 순손익 {row['test']['net_pnl']:,.0f}원 ≤ 0")
        wf = row.get("walk_forward") or {}
        if wf.get("net_pnl", 0) <= 0:
            reasons["gate3"].append(f"Walk-forward 순손익 {wf.get('net_pnl', 0):,.0f}원 ≤ 0")
        stress = (row.get("scenarios") or {}).get("today_tick_stress")
        if stress is not None and stress["validation"]["net_pnl"] + stress["test"]["net_pnl"] <= 0:
            reasons["gate3"].append("슬리피지 1틱 스트레스에서 표본 외 순손익 ≤ 0")
        baseline = result["strategies"]["A_baseline_zscore"]
        if strategy != "A_baseline_zscore" and oos_net <= baseline["validation"]["net_pnl"] + baseline["test"]["net_pnl"]:
            reasons["gate3"].append("기준선 A 대비 표본 외 순손익 개선 없음")
        p = bootstrap_p(result, strategy)
        threshold = 0.05 / max(1, candidates_tested)
        if p is None or p > threshold:
            reasons["gate3"].append(f"일 단위 부트스트랩 P(평균≤0) = {'-' if p is None else f'{p:.3f}'} > {threshold:.4f} "
                                    f"(후보 {candidates_tested}개 다중비교 보정)")
        breaches = row["validation"].get("loss_limit_breaches", 0) + row["test"].get("loss_limit_breaches", 0)
        if breaches:
            reasons["gate4"].append(f"거래당 손실 한도 초과 체결 {breaches}건")
        if max(row["validation"]["max_drawdown"], row["test"]["max_drawdown"]) > sim.Risk().daily_loss_limit * 2:
            reasons["gate4"].append("최대낙폭이 일일 손실 한도의 2배 초과")
        if max(row["validation"].get("max_hedge_error", 0), row["test"].get("max_hedge_error", 0)) > 0.05 + 1e-9:
            reasons["gate4"].append("헤지 오차 5% 초과 체결")
    if not order_path_verified:
        reasons["gate5"].append("이 상품쌍의 NH DEMO 주문·체결·청산 경로 미검증(별도 승인 필요)")
    return {name: not why for name, why in reasons.items()}, reasons


def write_csv(path, header, rows):
    with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        for row in rows:
            writer.writerow([("" if value is None else (round(value, 6) if isinstance(value, float) else value))
                             for value in row])


METRICS = ["days", "trades", "net_pnl", "account_return", "win_rate", "avg_win", "avg_loss", "expectancy",
           "profit_factor", "max_drawdown", "avg_holding_minutes", "fees", "spread_slippage_cost",
           "frictionless_pnl", "max_adverse_excursion", "forced_exit_trades", "forced_exit_pnl", "max_hedge_error",
           "best_day_share", "loss_limit_breaches", "sharpe", "sortino", "ratios_reliable", "sharpe_reliable",
           "sample_warning"]


def run(out=OUT, *, use_llm=False, env_file=None, replay=None, board_path=None, log=print):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    now = datetime.now(KST)
    run_id = "ca_" + now.strftime("%Y%m%d_%H%M%S")
    board_rows = board(board_path or OUT / "futures_board.csv")
    days = sorted({os.path.basename(p)[:-4].split("_")[1]
                   for p in glob.glob(str(WEEK04 / "data" / "research" / "minute_bars" / "A116B000_*.csv"))})
    meta = {"run_id": run_id, "generated_at": now.isoformat(timespec="seconds"), "git_commit": git_sha(),
            "strategy_version": STRATEGY_VERSION, "dsl_version": DSL_VERSION + f" (coverage {ex.COVERAGE})",
            "execution_mode": "BACKTEST", "data_range": [days[0], days[-1]] if days else None,
            "data_source": "NH domestic DEMO chart-minute / chart-daily (read-only)",
            "pnl_basis": sim.PNL_BASIS, "primary_scenario": adaptive.PRIMARY,
            "risk_limits": {"max_loss_per_trade": 300000, "daily_loss_limit": 600000, "max_gross_notional": 100000000,
                            "max_hedge_error": 0.05, "max_holding_minutes_baseline": 30},
            "model": {"llm": "claude-sonnet-5-5" if use_llm or replay else None,
                      "expectancy_estimators": list(ex.ESTIMATORS), "bootstrap_samples": ex.BOOTSTRAP,
                      "profit_buffer": adaptive.PROFIT_BUFFER}}
    replay_factors = None
    if replay:
        stored = json.loads(Path(replay).read_text(encoding="utf-8"))
        replay_factors = {}
        for factor in stored.get("factors", []):
            replay_factors.setdefault(factor["pair"], []).append(factor)
        meta["replayed_from"] = str(replay)
    results, llm_log = {}, []
    for key, pair in PAIRS.items():
        sym_a, sym_b = pair["a"].order_symbol, pair["b"].order_symbol
        prices = {"a": _f((board_rows.get(sym_a) or {}).get("last")), "b": _f((board_rows.get(sym_b) or {}).get("last"))}
        provider = llm_provider(key, pair, use_llm=use_llm, env_file=env_file, replay=replay_factors,
                                llm_log=llm_log, log=log)
        outcome = adaptive.study(key, pair, days, prices, llm_factors=provider, log=log)
        result = outcome[0] if isinstance(outcome, tuple) else outcome
        result["order_symbols"], result["order_prices"] = (sym_a, sym_b), prices
        problems = [f"{s}: 시세판에 없음" for s in (sym_a, sym_b) if s not in board_rows]
        problems += [f"{s}: 당일 거래량 0" for s in (sym_a, sym_b) if s in board_rows and not _f(board_rows[s]["volume"])]
        result["board_problem"] = "; ".join(problems) or None
        results[key] = result
        log(f"[{key}] {result['status']} sessions={result.get('tradable_sessions')}")

    tested = sum(1 for r in results.values() if r["status"] == "ok" for s in r["strategies"].values() if "validation" in s)
    verified_pairs = {"samsung_mini"}     # 2026-11-12 09:57 DEMO round trip on the December contracts
    decisions = []
    for key, result in results.items():
        if result["status"] != "ok":
            continue
        for strategy in result["strategies"]:
            passed, reasons = gates(result, strategy, tested, key in verified_pairs)
            row = result["strategies"][strategy]
            oos = None if "validation" not in row else {
                "trades": row["validation"]["trades"] + row["test"]["trades"],
                "net_pnl": row["validation"]["net_pnl"] + row["test"]["net_pnl"],
                "max_drawdown": max(row["validation"]["max_drawdown"], row["test"]["max_drawdown"])}
            decisions.append({"pair": key, "strategy": strategy, "passed": passed, "reasons": reasons, "oos": oos,
                              "bootstrap_p": bootstrap_p(result, strategy) if oos else None})
    eligible = [d for d in decisions if all(d["passed"][f"gate{i}"] for i in range(1, 5))]
    eligible.sort(key=lambda d: -(d["oos"]["net_pnl"] / max(1, d["oos"]["trades"])))
    selected = eligible[0] if eligible else None

    # ---------------- files
    def stamp(row):
        return [run_id, *row]

    rows = []
    for key, result in results.items():
        pair, f = PAIRS[key], result.get("feasibility", {})
        hedge = f.get("integer_hedge") or f.get("nearest_integer_hedge") or {}
        mr = (result.get("mean_reversion") or {}).get("train", {})
        typical = mr.get("target_move_bps_median")
        cost_bps = f.get("round_trip_cost_bps")
        best = [d for d in decisions if d["pair"] == key]
        rows.append(stamp([key, pair["label"], pair["source"], result["order_symbols"][0], result["order_symbols"][1],
                           result["status"], result.get("reason"), result.get("tradable_sessions"),
                           result.get("beta_estimator_name"), f.get("beta_last_session"), hedge.get("qa"), hedge.get("qb"),
                           hedge.get("hedge_error"), hedge.get("gross_notional"), f.get("feasible_under_limits"),
                           f.get("feasible_session_share"), f.get("infeasible_reason"),
                           (f.get("round_trip_cost_krw") or {}).get("total"), cost_bps,
                           mr.get("mean_reversion_valid"), mr.get("half_life_minutes"),
                           mr.get("reversion_prob_30m"), typical,
                           None if not (typical and cost_bps) else typical / (cost_bps * 1.5),
                           mr.get("jumps_per_session"), mr.get("beta_cv"),
                           all(d["passed"]["gate1"] for d in best) if best else False,
                           any(all(d["passed"][f"gate{i}"] for i in (1, 2, 3, 4)) for d in best) if best else False]))
    for key, item in BOARD_REJECTS.items():
        rows.append(stamp([key, item["label"], "brief", item["legs"][0], item["legs"][1], "rejected_at_board",
                           item["reason"]] + [None] * 21))
    write_csv(out / "candidate_pairs.csv",
              ["run_id", "pair", "label", "source", "order_symbol_a", "order_symbol_b", "status", "reason",
               "tradable_sessions", "beta_estimator", "beta_last_session", "contracts_a", "contracts_b", "hedge_error",
               "gross_notional_krw", "feasible_under_limits", "feasible_session_share", "infeasible_reason",
               "round_trip_cost_krw", "round_trip_cost_bps_of_leg_a", "mean_reversion_valid_train",
               "half_life_minutes_train", "reversion_prob_30m_train", "target_move_bps_median_train",
               "opportunity_to_cost_gate_ratio", "jumps_per_session_train", "beta_cv_train", "gate1_instrument",
               "any_strategy_passes_gates_1_to_4"], rows)

    seen, rows = set(), []
    for result in results.values():
        for q in result.get("quality", []):
            ident = (q["symbol"], q["date"])
            if ident in seen or q["symbol"] is None:
                continue
            seen.add(ident)
            rows.append(stamp([q["symbol"], q["date"], q["status"], q.get("bars"), q.get("missing_minutes"),
                               q.get("gap_count"), q.get("max_gap_minutes"), q.get("gaps_10min_or_more"),
                               q.get("first_bar"), q.get("last_bar"), q.get("outside_grid_bars"),
                               q.get("duplicate_bars"), q.get("zero_volume_bars"), q.get("volume")]))
    write_csv(out / "market_data_quality.csv",
              ["run_id", "symbol", "date", "status", "bars", "missing_minutes", "gap_count", "max_gap_minutes",
               "gaps_10min_or_more", "first_bar", "last_bar", "outside_grid_bars", "duplicate_bars",
               "zero_volume_bars", "volume"], sorted(rows, key=lambda r: (r[1], r[2])))

    rows = []
    for key, result in results.items():
        for item in result.get("contract_map", []):
            rows.append(stamp([key, item["date"], item["research_contract_a"], item["research_contract_b"],
                               item["order_contract_a"], item["order_contract_b"], item["same_as_order_contract"]]))
    write_csv(out / "contract_map.csv", ["run_id", "pair", "date", "research_contract_a", "research_contract_b",
                                         "order_contract_a", "order_contract_b", "same_as_order_contract"], rows)

    rows = []
    for key, result in results.items():
        info = result.get("beta_estimator") or {}
        scores = info.get("scores_residual_std_5min") or {}
        for name, value in scores.items():
            rows.append(stamp([key, "beta_estimator", name, value, name == info.get("chosen"),
                               info.get("common_train_sessions"), info.get("rule")]))
        model = result.get("ou_model") or {}
        params = model.get("params")
        rows.append(stamp([key, "ou_model", "kappa_per_minute", (params or {}).get("kappa"), params is not None,
                           None, model.get("reason")]))
        rows.append(stamp([key, "ou_model", "sigma_equilibrium_bps", None if not params else params["sigma_equilibrium"] * 1e4,
                           params is not None, None, None]))
        for horizon, level in (model.get("best_by_horizon") or {}).items():
            rows.append(stamp([key, "ou_optimal_level", f"horizon_{horizon}m",
                               None if level is None else level["expected_net_spread"] * 1e4, level is not None, None,
                               "비용을 넘는 진입 수준 없음" if level is None else
                               f"entry {level['entry_sigma']}σ, exit {level['exit_sigma']}σ, stop {level['stop_sigma']}σ, "
                               f"win {level['win_probability']:.2f}, visit prob {level['visit_probability']:.4f}"]))
        zero = model.get("zero_cost_best")
        if zero:
            rows.append(stamp([key, "ou_optimal_level", "zero_cost_reference", zero["expected_net_spread"] * 1e4, True, None,
                               f"entry {zero['entry_sigma']}σ, exit {zero['exit_sigma']}σ, horizon {zero['horizon_minutes']}m"]))
    write_csv(out / "spread_model_comparison.csv",
              ["run_id", "pair", "model", "item", "value", "chosen_or_valid", "train_sessions", "note"], rows)

    keys = ["sessions", "transitions", "ar1_slope_pooled", "ar1_t_vs_unit_root", "mean_reversion_valid",
            "kappa_per_minute", "half_life_minutes", "ou_sigma_equilibrium_bps", "session_half_life_median",
            "adf_sessions", "adf_median", "adf_reject_5pct_share", "lag1_autocorr_of_changes", "jump_share_per_minute",
            "jumps_per_session", "beta_mean", "beta_cv", "session_half_mean_shift_sigma", "entry_band_events",
            *[f"reversion_prob_{h}m" for h in (10, 15, 30, 45, 60)], "minutes_to_target_median",
            "target_move_bps_median", "worst_move_before_exit_bps_median"]
    rows = [stamp([key, window, *[diag.get(k) for k in keys]]) for key, result in results.items()
            for window, diag in (result.get("mean_reversion") or {}).items()]
    write_csv(out / "mean_reversion_diagnostics.csv", ["run_id", "pair", "window", *keys], rows)

    rows = []
    for key, result in results.items():
        for name, row in (result.get("strategies") or {}).items():
            for window, table in (("train", row.get("train_conditional_table")), ("validation+test", row.get("conditional_table"))):
                for cell in table or []:
                    rows.append(stamp([key, name, row.get("family"), row.get("estimator"), window, cell["signal_bin"],
                                       cell["events"], cell["p_win"], cell["avg_gross_gain"], cell["avg_gross_loss"],
                                       cell["avg_cost"], cell["expected_net_formula"], cell["realised_mean_net"],
                                       cell["model_expected_net_mean"], cell["model_lower_bound_mean"],
                                       cell["standard_error"]]))
    write_csv(out / "conditional_expectancy.csv",
              ["run_id", "pair", "strategy", "signal_family", "estimator", "window", "abs_signal_bin", "events",
               "p_win_gross", "avg_gross_gain_krw", "avg_gross_loss_krw", "avg_cost_krw", "expected_net_formula_krw",
               "realised_mean_net_krw", "model_expected_net_krw", "model_lower_bound_krw", "standard_error_krw"], rows)

    rows, wf_rows = [], []
    for key, result in results.items():
        for name, row in (result.get("strategies") or {}).items():
            if "validation" not in row:
                rows.append(stamp([key, name, row["kind"], adaptive.PRIMARY, "not_evaluated", row.get("status"),
                                   row.get("reason")] + [None] * len(METRICS)))
                continue
            for split in ("train", "validation", "test"):
                if split in row and "trades" in row[split]:
                    rows.append(stamp([key, name, row["kind"], adaptive.PRIMARY, split, "ok",
                                       json.dumps(row[split].get("rejected", {}), ensure_ascii=False),
                                       *[row[split].get(m) for m in METRICS]]))
            for scenario, by_split in (row.get("scenarios") or {}).items():
                for split, summary in by_split.items():
                    rows.append(stamp([key, name, row["kind"], scenario, split, "ok",
                                       json.dumps(summary.get("rejected", {}), ensure_ascii=False),
                                       *[summary.get(m) for m in METRICS]]))
            wf = row.get("walk_forward")
            if wf:
                wf_rows.append(stamp([key, name, row["kind"], adaptive.PRIMARY, *[wf.get(m) for m in METRICS]]))
    write_csv(out / "strategy_comparison.csv",
              ["run_id", "pair", "strategy", "kind", "scenario", "split", "status", "rejections", *METRICS], rows)
    write_csv(out / "walk_forward_results.csv", ["run_id", "pair", "strategy", "kind", "scenario", *METRICS], wf_rows)

    rows = []
    for key, result in results.items():
        for item in result.get("sensitivity", []):
            rows.append(stamp([key, "A_baseline_zscore", "oos_sensitivity", item["case"], item["trades"],
                               item["net_pnl"], item["expectancy"], item["max_drawdown"], None, None, None]))
        for name, row in (result.get("strategies") or {}).items():
            for cell in row.get("holding_time_table") or []:
                rows.append(stamp([key, name, "train_holding_time",
                                   f"hold {cell['horizon_minutes']}m target {cell['target_sigma']}σ stop {cell['stop_sigma']}σ",
                                   cell["train_events"], None, cell["mean_net"], None, cell["mean_frictionless"],
                                   cell["mean_cost"], cell["mean_holding_minutes"]]))
    write_csv(out / "sensitivity_analysis.csv",
              ["run_id", "pair", "strategy", "analysis", "case", "trades_or_events", "net_pnl_krw",
               "mean_net_per_trade_krw", "max_drawdown_krw", "mean_frictionless_krw", "mean_cost_krw",
               "mean_holding_minutes"], rows)

    factors, rows = [], []
    for key, result in results.items():
        for item in result.get("llm_factors", []):
            factors.append({"pair": key, **item})
            rows.append(stamp([key, item["name"], item.get("generation_model"), item.get("origin"), item["status"],
                               item.get("reason"), item["formula"], item.get("train_rank_ic_vs_net"),
                               item.get("validation_rank_corr_without"), item.get("validation_rank_corr_with_factor"),
                               item.get("validation_gain")]))
    if factors:
        (out / "factor_candidates.json").write_text(json.dumps(
            {**meta, "llm_requests": llm_log, "selection_rule": "모형 C의 검증 구간 순위상관을 0.01 넘게 높인 팩터만 D에 추가(최대 3개)",
             "factors": factors}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        write_csv(out / "factor_validation.csv",
                  ["run_id", "pair", "name", "generation_model", "origin", "status", "reason", "formula",
                   "train_rank_ic_vs_net", "validation_rank_corr_model_c", "validation_rank_corr_with_factor",
                   "validation_gain"], rows)

    trades = [t for result in results.values() for t in result.get("trades", [])]
    if trades:
        keys_t = ["pair", "strategy", "split", "date", "side", "signal_time", "entry_time", "exit_time", "exit_reason",
                  "exit_delay_minutes", "holding_bars", "qa", "qb", "beta", "effective_beta", "hedge_error",
                  "gross_notional", "a_entry", "b_entry", "a_exit", "b_exit", "frictionless_pnl",
                  "spread_slippage_cost", "fees", "net_pnl", "mae", "estimated_round_trip_cost", "expected_net",
                  "lower_bound", "loss_limit_breached"]
        write_csv(out / "backtest_trades.csv", ["run_id", *keys_t], [stamp([t.get(k) for k in keys_t]) for t in trades])

    def brief(decision):
        return {"pair": decision["pair"], "strategy": decision["strategy"], "gates": decision["passed"],
                "reasons": {k: v for k, v in decision["reasons"].items() if v}, "out_of_sample": decision["oos"],
                "bootstrap_p_mean_le_0": decision["bootstrap_p"]}

    selection = {**meta, "candidates_tested": tested,
                 "gates": {"gate1": "Instrument Feasibility", "gate2": "Signal Validity", "gate3": "Economic Viability",
                           "gate4": "Risk Feasibility", "gate5": "Execution Readiness"},
                 "decision": "SELECTED" if selected else "NONE_SELECTED",
                 "live_mode": "DEMO_ELIGIBLE_AFTER_GATE5" if selected else "SHADOW",
                 "selected": brief(selected) if selected else None,
                 "reason": ("표본 외·비용 차감·위험 기준을 모두 통과한 상품쌍·전략" if selected else
                            "모든 상품쌍·전략이 Gate 1~4 중 하나 이상에서 탈락. 상품쌍을 확정하지 않고 SHADOW 유지"),
                 "evaluations": [brief(d) for d in decisions],
                 "board_rejects": BOARD_REJECTS}
    (out / "selected_pair_strategy.json").write_text(json.dumps(selection, ensure_ascii=False, indent=1, default=str),
                                                    encoding="utf-8")
    (out / "run_metadata.json").write_text(json.dumps({**meta, "llm_requests": llm_log, "pairs": list(results),
                                                        "candidates_tested": tested}, ensure_ascii=False, indent=1,
                                                       default=str), encoding="utf-8")
    log(f"run {run_id}: tested {tested} pair/strategy candidates, decision {selection['decision']}")
    return results, selection


def main(argv=None):
    parser = argparse.ArgumentParser(description="Cost-aware adaptive spread study (BACKTEST)")
    parser.add_argument("--llm", action="store_true", help="Claude로 비용 인식 팩터를 새로 생성(API 비용)")
    parser.add_argument("--replay", help="저장된 cost_aware/factor_candidates.json의 제안을 API 호출 없이 재사용")
    parser.add_argument("--env-file", default=str(WEEK04 / ".env"))
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)
    run(args.out, use_llm=args.llm, env_file=args.env_file, replay=args.replay)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
