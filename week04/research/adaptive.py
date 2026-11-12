"""Cost-aware adaptive spread study for one pair (BACKTEST, stored data only).

Order of work, fixed in advance:
1. gap-aware panel, data quality, contract map (panel.py);
2. chronological split; beta estimator chosen on train (hedge quality, not PnL);
3. mean-reversion diagnostics and OU entry/exit levels from the train window;
4. strategies on identical data, fills, costs, sizing and risk limits:
   A  baseline_zscore      - the live engine's rule, unchanged
   B  halflife_filtered    - A, only while the recent spread actually reverts fast enough
   C  cost_aware           - enter when E[NetPnL | x] > buffer and its lower bound > 0
   C' cost_aware_momentum  - the same machinery on momentum signals (control)
   D  llm_enhanced         - C with validated LLM factors as extra features
   O  ou_boundary          - levels from the OU model with costs (Leung & Li application)
5. validation picks estimators / features, the test window is read once at the end.
Nothing here places orders or calls a broker.
"""
from __future__ import annotations

from dataclasses import replace
import math

import numpy as np
import pandas as pd

from . import backtest as bt, data, expectancy as ex, factor_dsl as dsl, ou, panel as P, sim

COVERAGE = ex.COVERAGE
HOLDING_CANDIDATES = (10, 15, 30, 45, 60)
TARGET_SIGMAS, STOP_SIGMAS = (1.0, 1.5, 2.0), (1.5, 2.0)
PROFIT_BUFFER = 0.25          # expected net must exceed this share of the round-trip cost
MIN_BARRIER_EVENTS = 30
PRIMARY = "today_tick_base"
RISK = sim.Risk()


def scenarios(pair, prices):
    """Cost scenarios. Stock legs use today's tick in bp (the tick an order pays now)."""
    def today(leg, price):
        if leg.tick_rule == "krx_stock_futures" and price:
            return bt.stress(leg, tick_bps=bt.krx_stock_futures_tick(price) / price * 1e4)
        return leg

    leg_a, leg_b = today(pair["leg_a"], prices.get("a")), today(pair["leg_b"], prices.get("b"))
    return {
        "today_tick_base": (leg_a, leg_b, bt.Settings(slippage_ticks=0.5)),
        "today_tick_observed": (leg_a, leg_b, bt.Settings(slippage_ticks=0.0)),
        "today_tick_stress": (leg_a, leg_b, bt.Settings(slippage_ticks=1.0)),
        "historical_tick_base": (pair["leg_a"], pair["leg_b"], bt.Settings(slippage_ticks=0.5)),
    }


def nearest_sizing(beta, price_a, price_b, leg_a, leg_b):
    """Closest integer hedge ignoring the limits, to quote cost and say why a pair is infeasible."""
    if not (np.isfinite(beta) and beta > 0):
        return None
    best = None
    for qb in range(1, leg_b.max_contracts + 1):
        ideal = qb * leg_b.multiplier * price_b / (beta * leg_a.multiplier * price_a)
        qa = int(min(leg_a.max_contracts, max(1, round(ideal))))
        effective = qb * leg_b.multiplier * price_b / (qa * leg_a.multiplier * price_a)
        row = {"qa": qa, "qb": qb, "effective_beta": effective, "hedge_error": abs(effective / beta - 1),
               "gross_notional": qa * leg_a.multiplier * price_a + qb * leg_b.multiplier * price_b}
        if best is None or row["hedge_error"] < best["hedge_error"]:
            best = row
    return best


def _summary(trades, days, settings):
    summary = bt.summarize(trades, days, settings)
    summary["loss_limit_breaches"] = int(sum(t.get("loss_limit_breached", False) for t in trades))
    summary["avg_holding_minutes"] = summary.pop("avg_holding_bars")
    summary["exit_reasons"] = dict(pd.Series([t["exit_reason"] for t in trades]).value_counts()) if trades else {}
    return summary


# ---------------------------------------------------------------- rule-based signals

def baseline_signals(panel, table, *, entry_z=2.0, exit_z=0.5, stop_z=3.5, rearm_z=1.0, horizon=30):
    z, sigma = table["z60"], table["sigma60"]
    magnitude = z.abs()
    active = (magnitude >= entry_z) & (magnitude < stop_z)
    out = pd.DataFrame(index=panel.index)
    out["side"] = (-np.sign(z)).where(active, 0.0).fillna(0.0)
    out["target"] = ((magnitude - exit_z) * sigma).where(active)
    out["stop"] = ((stop_z - magnitude) * sigma).where(active)
    out["horizon"] = horizon
    out["rearm"] = (magnitude <= rearm_z).fillna(False)
    out["signal"] = z
    out["edge"] = out["target"]
    return out


def engine_cost_gate(settings):
    """The live engine's gate: expected gross to the target must exceed cost * buffer."""
    def admit(row, candidate):
        expected = candidate["notional_a"] * row["edge"] if np.isfinite(row["edge"]) else np.nan
        if not (np.isfinite(expected) and expected > candidate["cost"]["total"] * settings.cost_buffer):
            return False, "cost_exceeds_opportunity"
        return True, None
    return admit


def halflife_gate(settings, max_half_life):
    base = engine_cost_gate(settings)
    limit = -math.log(2) / max_half_life      # AR(1) slope on the deviation: faster than this

    def admit(row, candidate):
        slope = row.get("reversion_slope")
        if slope is None or not np.isfinite(slope) or slope > limit:
            return False, "reversion_too_slow"
        return base(row, candidate)
    return admit


def expectancy_gate(buffer=PROFIT_BUFFER):
    def admit(row, candidate):
        expected, lower = row.get("expected_net"), row.get("lower_bound")
        if expected is None or not np.isfinite(expected):
            return False, "no_expectancy_estimate"
        if expected <= buffer * candidate["cost"]["total"]:
            return False, "expected_net_below_buffer"
        if lower is None or not np.isfinite(lower) or lower <= 0:
            return False, "conservative_bound_not_positive"
        return True, None
    return admit


# ---------------------------------------------------------------- cost-aware model

def barrier_search(panel, event_table, train_days, legs, settings):
    """Target / stop / holding time chosen on the TRAIN window: highest mean net per
    labelled event among strong signals. Returns (best, rows for the holding-time table)."""
    leg_a, leg_b = legs
    train = event_table[event_table["date"].isin(train_days)]
    strong = train[train["signal"].abs() >= train["signal"].abs().quantile(0.5)] if len(train) else train
    rows, best = [], None
    for horizon in HOLDING_CANDIDATES:
        for target in TARGET_SIGMAS:
            for stop in STOP_SIGMAS:
                spec = pd.DataFrame({"side": strong["side"], "target": target * strong["sigma"],
                                     "stop": stop * strong["sigma"], "horizon": horizon})
                labels = sim.label_events(panel, spec, leg_a, leg_b, settings, RISK)
                if len(labels) < MIN_BARRIER_EVENTS:
                    continue
                row = {"horizon_minutes": horizon, "target_sigma": target, "stop_sigma": stop,
                       "train_events": int(len(labels)), "mean_net": float(labels["net"].mean()),
                       "mean_frictionless": float(labels["frictionless"].mean()),
                       "mean_cost": float(labels["cost"].mean()), "win_rate_net": float((labels["net"] > 0).mean()),
                       "mean_holding_minutes": float(labels["holding_minutes"].mean()),
                       "target_exit_share": float((labels["exit_reason"] == "target").mean()),
                       "stop_exit_share": float((labels["exit_reason"] == "stop").mean())}
                rows.append(row)
                if best is None or row["mean_net"] > best["mean_net"]:
                    best = row
    return best, rows


def model_signals(panel, event_table, barrier, prediction, lower):
    out = pd.DataFrame(index=panel.index)
    out["side"], out["target"], out["stop"] = 0.0, np.nan, np.nan
    out["horizon"], out["rearm"], out["signal"] = barrier["horizon_minutes"], True, np.nan
    out["expected_net"], out["lower_bound"] = np.nan, np.nan
    rows = prediction.index
    out.loc[rows, "side"] = event_table.loc[rows, "side"]
    out.loc[rows, "target"] = barrier["target_sigma"] * event_table.loc[rows, "sigma"]
    out.loc[rows, "stop"] = barrier["stop_sigma"] * event_table.loc[rows, "sigma"]
    out.loc[rows, "signal"] = event_table.loc[rows, "signal"]
    out.loc[rows, "expected_net"], out.loc[rows, "lower_bound"] = prediction, lower
    return out


def cost_aware(panel, table, family, splits, legs, settings, *, extra=(), log=lambda *_: None):
    """Fit, select and evaluate the conditional-expectancy strategy for one signal family."""
    leg_a, leg_b = legs
    event_table = ex.events(panel, table, family)
    result = {"family": family, "events": int(len(event_table)), "status": "ok"}
    barrier, barrier_rows = barrier_search(panel, event_table, splits["train"], legs, settings)
    result["holding_time_table"] = barrier_rows
    if barrier is None:
        return {**result, "status": "insufficient_train_events"}, None
    spec = pd.DataFrame({"side": event_table["side"], "target": barrier["target_sigma"] * event_table["sigma"],
                         "stop": barrier["stop_sigma"] * event_table["sigma"], "horizon": barrier["horizon_minutes"]})
    labels = sim.label_events(panel, spec, leg_a, leg_b, settings, RISK)
    if labels.empty:
        return {**result, "status": "no_labelled_events"}, None
    x = ex.design(event_table, table, labels, extra)
    name, selection = ex.choose_estimator(x, labels, splits["train"], splits["validation"])
    result.update(barrier=barrier, estimator_selection=selection, labelled_events=int(len(labels)))
    if name is None:
        return {**result, "status": "insufficient_train_events"}, None
    out, predictions, bounds = {}, {}, {}
    stages = (("validation", splits["train"], splits["validation"]),
              ("test", splits["train"] + splits["validation"], splits["test"]))
    for stage, fit_days, eval_days in stages:
        model, bound, refits = ex.fit_with_bound(name, x, labels, fit_days)
        mask = labels["date"].isin(eval_days)
        pred = pd.Series(model.predict(x[mask]), index=labels.index[mask])
        low = pd.Series(bound(x[mask]), index=labels.index[mask])
        predictions[stage], bounds[stage] = pred, low
        signals = model_signals(panel, event_table, barrier, pred, low)
        trades, diagnostics = sim.simulate(panel, signals, leg_a, leg_b, settings, RISK, days=eval_days,
                                           admit=expectancy_gate())
        out[stage] = {**_summary(trades, eval_days, settings), "rejected": diagnostics["rejected"],
                      "model_score": ex.score(pred.to_numpy(), labels.loc[mask, "net"].to_numpy()),
                      "bootstrap_refits": refits, "_trades": trades}
        admitted = (pred > PROFIT_BUFFER * labels.loc[mask, "estimated_cost"]) & (low > 0)
        out[stage]["events_passing_expectancy_gate"] = int(admitted.sum())
        out[stage]["events_scored"] = int(mask.sum())
        out[stage]["max_expected_net"] = float(pred.max()) if len(pred) else None
        out[stage]["max_lower_bound"] = float(low.max()) if len(low) else None
    all_pred = pd.concat([predictions["validation"], predictions["test"]])
    all_low = pd.concat([bounds["validation"], bounds["test"]])
    result["conditional_table"] = ex.conditional_table(x.loc[all_pred.index], labels.loc[all_pred.index], all_pred, all_low)
    result["train_conditional_table"] = ex.conditional_table(
        x[labels["date"].isin(splits["train"])], labels[labels["date"].isin(splits["train"])],
        pd.Series(np.nan, index=labels.index[labels["date"].isin(splits["train"])]),
        pd.Series(np.nan, index=labels.index[labels["date"].isin(splits["train"])]))
    result["estimator"] = name
    result.update(out)
    context = {"event_table": event_table, "labels": labels, "x": x, "barrier": barrier, "estimator": name}
    return result, context


def walk_forward_model(panel, context, days, start, legs, settings):
    """Expanding window: refit on days[:k], trade day k only."""
    leg_a, leg_b = legs
    labels, x, trades = context["labels"], context["x"], []
    for k in range(start, len(days)):
        fit_days = days[:k]
        if labels["date"].isin(fit_days).sum() < ex.MIN_TRAIN_EVENTS:
            continue
        model, bound, _ = ex.fit_with_bound(context["estimator"], x, labels, fit_days, samples=40)
        mask = labels["date"] == days[k]
        if not mask.any():
            continue
        pred = pd.Series(model.predict(x[mask]), index=labels.index[mask])
        low = pd.Series(bound(x[mask]), index=labels.index[mask])
        signals = model_signals(panel, context["event_table"], context["barrier"], pred, low)
        day_trades, _ = sim.simulate(panel, signals, leg_a, leg_b, settings, RISK, days=[days[k]],
                                     admit=expectancy_gate())
        trades += day_trades
    return _summary(trades, days[start:], settings), trades


# ---------------------------------------------------------------- OU boundary strategy

def ou_signals(panel, table, params, best, cost_spread):
    """Deviation from the 60-minute mean in units of the TRAIN equilibrium sigma."""
    out = pd.DataFrame(index=panel.index)
    out["side"], out["target"], out["stop"], out["horizon"], out["rearm"] = 0.0, np.nan, np.nan, 30, True
    if best is None:
        out["signal"] = np.nan
        return out
    mean = dsl.evaluate(dsl.parse("rolling_mean(spread, 60)"), panel, coverage=COVERAGE)
    dev = (panel["spread"] - mean) / params["sigma_equilibrium"]
    active = dev.abs() >= best["entry_sigma"]
    out["side"] = (-np.sign(dev)).where(active, 0.0).fillna(0.0)
    out["target"] = ((dev.abs() - best["exit_sigma"]) * params["sigma_equilibrium"]).where(active)
    out["stop"] = ((best["stop_sigma"] - dev.abs()) * params["sigma_equilibrium"]).clip(lower=0).where(active)
    out["horizon"], out["signal"] = best["horizon_minutes"], dev
    out["rearm"] = (dev.abs() < best["entry_sigma"] / 2).fillna(False)
    return out


# ---------------------------------------------------------------- one pair

def study(key, pair, days, prices, *, llm_factors=None, log=print):
    """Full study of one pair. Returns a dict of plain results (no frames)."""
    sessions, report = P.build(pair["a"], pair["b"], days=days)
    tradable = [row["date"] for row in report["sessions"] if row.get("status") == "ok"]
    result = {"pair": key, "label": pair["label"], "source": pair["source"], "quality": report["quality"],
              "contract_map": report["contract_map"], "session_rows": report["sessions"],
              "tradable_sessions": len(tradable), "status": "ok"}
    if len(tradable) < 8:
        return {**result, "status": "insufficient_sessions",
                "reason": f"거래 가능 세션 {len(tradable)}일 < 8일"}
    estimator, beta_info = P.choose_estimator(sessions, tradable[:max(1, len(tradable) // 2)])
    panel = P.with_spread(sessions, estimator)
    usable = sorted(panel["date"].unique()) if len(panel) else []
    if len(usable) < 8:
        return {**result, "status": "insufficient_sessions", "beta_estimator": beta_info,
                "reason": f"베타가 있는 세션 {len(usable)}일 < 8일"}
    splits = data.split_days(usable)
    scen = scenarios(pair, prices)
    leg_a, leg_b, settings = scen[PRIMARY]
    legs = (leg_a, leg_b)
    table = ex.features(panel)
    train_panel = panel[panel["date"].isin(splits["train"])]
    result.update(sessions=usable, splits=splits, beta_estimator=beta_info, beta_estimator_name=estimator,
                  beta_by_session={d: float(v) for d, v in panel.groupby("date")["beta"].first().items()})

    # feasibility at order prices
    beta_last = float(panel[panel["date"] == usable[-1]]["beta"].iloc[0])
    sizing = bt.choose_quantities(beta_last, prices["a"], prices["b"], leg_a, leg_b, settings) if prices.get("a") else None
    feasibility = {"beta_last_session": beta_last, "integer_hedge": sizing,
                   "feasible_under_limits": sizing is not None,
                   "feasible_session_share": float(np.mean([
                       bt.choose_quantities(float(b), prices["a"], prices["b"], leg_a, leg_b, settings) is not None
                       for b in panel.groupby("date")["beta"].first()])) if prices.get("a") else None}
    nearest = nearest_sizing(beta_last, prices["a"], prices["b"], leg_a, leg_b) if prices.get("a") else None
    feasibility["nearest_integer_hedge"] = nearest
    if sizing is None and nearest is not None:
        reasons = []
        if nearest["hedge_error"] > settings.max_hedge_error:
            reasons.append(f"헤지 오차 {nearest['hedge_error']:.1%} > {settings.max_hedge_error:.0%}")
        if nearest["gross_notional"] > settings.max_gross_notional:
            reasons.append(f"총명목 {nearest['gross_notional'] / 1e8:.2f}억원 > {settings.max_gross_notional / 1e8:.0f}억원")
        feasibility["infeasible_reason"] = "; ".join(reasons) or "정수 계약 조합 없음"
    reference = sizing or nearest       # cost is quoted for the closest real contract combination
    if reference:
        cost = bt.round_trip_cost(reference["qa"], reference["qb"], prices["a"], prices["b"], leg_a, leg_b, settings)
        notional_a = reference["qa"] * leg_a.multiplier * prices["a"]
        feasibility.update(round_trip_cost_krw=cost, notional_a=notional_a,
                           round_trip_cost_bps=cost["total"] / notional_a * 1e4,
                           cost_quoted_for="feasible hedge" if sizing else "nearest integer hedge (not tradable under limits)")
    result["feasibility"] = feasibility

    # mean reversion: parameters from train only, full-sample numbers for the report
    train_diag, all_diag = ou.diagnose(train_panel), ou.diagnose(panel)
    result["mean_reversion"] = {"train": train_diag, "all": all_diag}
    ou_rows, ou_best, params = [], None, None
    if train_diag["mean_reversion_valid"] and reference:
        params = {"kappa": train_diag["kappa_per_minute"],
                  "sigma_equilibrium": train_diag["ou_sigma_equilibrium_bps"] / 1e4}
        cost_spread = feasibility["round_trip_cost_bps"] / 1e4
        ou_rows, best_by_horizon = ou.optimal_boundaries(params["kappa"], params["sigma_equilibrium"], cost_spread)
        candidates = [row for row in best_by_horizon.values() if row is not None]
        ou_best = max(candidates, key=lambda row: row["value_rate"]) if candidates else None
        profitable = sorted(row["entry_sigma"] for row in ou_rows if row["expected_net_spread"] > 0)
        result["ou_model"] = {"params": params, "cost_spread_bps": cost_spread * 1e4,
                              "best_by_horizon": best_by_horizon, "best": ou_best,
                              "min_profitable_entry_sigma": profitable[0] if profitable else None,
                              "zero_cost_best": max(ou.optimal_boundaries(params["kappa"], params["sigma_equilibrium"], 0.0)[0],
                                                    key=lambda row: row["value_rate"])}
    else:
        result["ou_model"] = {"params": None, "reason": "학습 구간에서 유효한 평균회귀(AR(1) 기울기 0~1, 단위근 기각)가 추정되지 않음"}

    strategies, trades_log = {}, []

    def run_rule(name, signals, admit, *, scenario=PRIMARY, split_days=None):
        la, lb, st = scen[scenario]
        out = {}
        for split, split_d in (split_days or splits).items():
            trades, diagnostics = sim.simulate(panel, signals, la, lb, st, RISK, days=split_d, admit=admit(st))
            out[split] = {**_summary(trades, split_d, st), "rejected": diagnostics["rejected"], "_trades": trades}
        return out

    base_signals = baseline_signals(panel, table)
    base_signals["reversion_slope"] = table["reversion_slope"]
    oos_days = splits["validation"] + splits["test"]
    wf_days = {"walk_forward": usable[len(splits["train"]):]}

    def record_rule(name, kind, signals, admit, *, extra=None):
        primary = run_rule(name, signals, admit)
        row = {"kind": kind, **{split: primary[split] for split in splits},
               "walk_forward": run_rule(name, signals, admit, split_days=wf_days)["walk_forward"],
               "scenarios": {s: run_rule(name, signals, admit, scenario=s) for s in scen if s != PRIMARY}}
        if extra:
            row.update(extra)
        strategies[name] = row
        return row

    record_rule("A_baseline_zscore", "baseline", base_signals, engine_cost_gate)
    max_half_life = 30.0
    record_rule("B_halflife_filtered", "filtered", base_signals,
                lambda st: halflife_gate(st, max_half_life), extra={"max_half_life_minutes": max_half_life})
    if ou_best is not None:
        signals = ou_signals(panel, table, params, ou_best, feasibility["round_trip_cost_bps"] / 1e4)
        signals["edge"] = signals["target"]
        record_rule("O_ou_boundary", "ou", signals, lambda st: (lambda row, cand: (True, None)),
                    extra={"levels": ou_best})
    else:
        strategies["O_ou_boundary"] = {"kind": "ou", "status": "no_profitable_level",
                                       "reason": (result["ou_model"].get("reason")
                                                  or "OU 모형상 비용을 넘는 진입 수준이 없음(평형 4σ 이내)")}

    contexts = {}
    for name, family in (("C_cost_aware", "reversion"), ("Cm_cost_aware_momentum", "momentum")):
        model_result, context = cost_aware(panel, table, family, splits, legs, settings)
        if context is not None:
            wf, _ = walk_forward_model(panel, context, usable, len(splits["train"]), legs, settings)
            model_result["walk_forward"] = wf
            contexts[name] = context
        strategies[name] = {"kind": "expectancy" if family == "reversion" else "expectancy_control", **model_result}

    # LLM factors: an extra feature only if it adds validation information to model C
    llm_report = []
    if callable(llm_factors):      # generator that sees the train window only
        # no request is made for a pair that has no expectancy model to improve
        llm_factors = llm_factors(panel, splits, result) if "C_cost_aware" in contexts else []
    if llm_factors and "C_cost_aware" in contexts:
        base_context = contexts["C_cost_aware"]
        base_score = (strategies["C_cost_aware"]["estimator_selection"]["candidates"]
                      [base_context["estimator"]].get("rank_corr") or -1.0)
        accepted, extra_formulas = [], {}
        for factor in llm_factors:
            entry = {key: factor.get(key) for key in ("name", "formula", "hypothesis", "failure_conditions",
                                                      "generation_model", "origin", "generation_prompt_hash",
                                                      "data_cutoff")}
            try:
                node = dsl.parse(factor["formula"])
                values = dsl.evaluate(node, panel, coverage=COVERAGE)
                violations = sum(dsl.causality_violations(node, frame, coverage=COVERAGE)
                                 for _, frame in list(panel.groupby("date", sort=False))[:2])
            except dsl.DSLError as exc:
                llm_report.append({**entry, "status": "invalid", "reason": str(exc)})
                continue
            if violations:
                llm_report.append({**entry, "status": "invalid", "reason": "미래정보 검사 실패"})
                continue
            column = f"llm_{len(extra_formulas)}_{factor['name']}"[:60]
            trial = table.copy()
            trial[column] = values
            x = ex.design(base_context["event_table"], trial, base_context["labels"], (column,))
            labels = base_context["labels"]
            train, validation = labels["date"].isin(splits["train"]), labels["date"].isin(splits["validation"])
            coverage_share = float(x.loc[train, column].notna().mean()) if train.any() else 0.0
            if coverage_share < 0.3 or x.loc[train, column].std() <= 1e-12:
                llm_report.append({**entry, "status": "invalid", "reason": f"학습 구간 계산 가능 비율 {coverage_share:.2f}"})
                continue
            duplicate = None
            for other in list(ex.MODEL_FEATURES) + [c for c, _ in accepted]:
                source = x[other] if other in x else None
                if source is None:
                    continue
                pair_frame = pd.concat([x.loc[train, column], source[train]], axis=1).dropna()
                if len(pair_frame) > 100:
                    rank = pair_frame.iloc[:, 0].rank().corr(pair_frame.iloc[:, 1].rank())
                    if np.isfinite(rank) and abs(rank) >= 0.95:
                        duplicate = other
                        break
            if duplicate:
                llm_report.append({**entry, "status": "duplicate", "reason": f"{duplicate}와 순위상관 0.95 이상"})
                continue
            model = ex.ESTIMATORS[base_context["estimator"]]().fit(x[train], labels[train])
            scored = ex.score(model.predict(x[validation]), labels.loc[validation, "net"])
            gain = (scored["rank_corr"] or -1.0) - base_score
            train_ic = float((x.loc[train, column]).rank().corr(labels.loc[train, "net"].rank()))
            status = "adds_information" if gain > 0.01 else "no_added_information"
            llm_report.append({**entry, "status": status, "train_rank_ic_vs_net": train_ic,
                               "validation_rank_corr_with_factor": scored["rank_corr"],
                               "validation_rank_corr_without": base_score, "validation_gain": gain})
            if status == "adds_information":
                accepted.append((column, gain))
                extra_formulas[column] = factor["formula"]
        accepted = [c for c, _ in sorted(accepted, key=lambda item: -item[1])[:3]]
        if accepted:
            table_d = table.copy()
            for column in accepted:
                table_d[column] = dsl.evaluate(dsl.parse(extra_formulas[column]), panel, coverage=COVERAGE)
            model_result, context = cost_aware(panel, table_d, "reversion", splits, legs, settings, extra=tuple(accepted))
            if context is not None:
                wf, _ = walk_forward_model(panel, context, usable, len(splits["train"]), legs, settings)
                model_result["walk_forward"] = wf
            strategies["D_llm_enhanced"] = {"kind": "llm", "factors": [extra_formulas[c] for c in accepted],
                                            "factor_columns": accepted, **model_result}
        else:
            strategies["D_llm_enhanced"] = {"kind": "llm", "status": "no_factor_added_information",
                                            "reason": "검증 구간에서 모형 C의 예측을 개선한 LLM 팩터가 없음"}
    elif llm_factors is not None:
        strategies["D_llm_enhanced"] = {"kind": "llm", "status": "base_model_unavailable"}
    result["llm_factors"] = llm_report

    # sensitivity of the two headline strategies on the out-of-sample days
    sensitivity = []

    def sens(label, signals, admit, la=leg_a, lb=leg_b, st=settings, risk=RISK, days_=None, panel_=None):
        trades, _ = sim.simulate(panel_ if panel_ is not None else panel, signals, la, lb, st, risk,
                                 days=days_ or oos_days, admit=admit(st))
        summary = _summary(trades, days_ or oos_days, st)
        sensitivity.append({"case": label, "trades": summary["trades"], "net_pnl": summary["net_pnl"],
                            "expectancy": summary["expectancy"], "max_drawdown": summary["max_drawdown"]})

    sens("A: base", base_signals, engine_cost_gate)
    for slip in (0.0, 0.25, 1.0):
        sens(f"A: slippage {slip} tick", base_signals, engine_cost_gate, st=replace(settings, slippage_ticks=slip))
    for buffer in (1.0, 2.0):
        sens(f"A: cost buffer {buffer}", base_signals, engine_cost_gate, st=replace(settings, cost_buffer=buffer))
    for label, risk in (("A: entry 09:30-14:30", replace(RISK, entry_start="09:30", entry_cutoff="14:30")),
                        ("A: no per-trade loss limit", replace(RISK, max_loss_per_trade=None)),
                        ("A: no daily loss limit", replace(RISK, daily_loss_limit=None))):
        sens(label, base_signals, engine_cost_gate, risk=risk)
    for scale in (0.9, 1.1):
        shifted = panel.copy()
        shifted["beta"] = shifted["beta"] * scale
        shifted["spread"] = shifted["a_close"] / shifted["ref_a"] - 1 - shifted["beta"] * (shifted["b_close"] / shifted["ref_b"] - 1)
        shifted_table = ex.features(shifted)
        sens(f"A: beta x{scale}", baseline_signals(shifted, shifted_table), engine_cost_gate, panel_=shifted)
    for horizon in HOLDING_CANDIDATES:
        sens(f"A: max hold {horizon}m", baseline_signals(panel, table, horizon=horizon), engine_cost_gate)
    for day in oos_days:
        sens(f"A: without {day}", base_signals, engine_cost_gate, days_=[d for d in oos_days if d != day])
    result["sensitivity"] = sensitivity

    for name, row in strategies.items():
        for split in ("train", "validation", "test"):
            for trade in (row.get(split) or {}).pop("_trades", []) or []:
                trades_log.append({"pair": key, "strategy": name, "split": split, **trade})
        for scenario_rows in (row.get("scenarios") or {}).values():
            for part in scenario_rows.values():
                part.pop("_trades", None)
        if isinstance(row.get("walk_forward"), dict):
            row["walk_forward"].pop("_trades", None)
    result["strategies"], result["trades"] = strategies, trades_log
    result["ou_rows"] = ou_rows
    result["train_summary_inputs"] = {"panel_rows": int(len(panel)), "present_rows": int(panel["present"].sum())}
    return result, panel
