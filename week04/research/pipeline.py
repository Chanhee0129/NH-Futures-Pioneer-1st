"""Research pipeline (BACKTEST mode): panel -> factor generation -> validation ->
strategy comparison -> pre-registered selection. Reads stored bars only; the only
network call is the optional Claude request for factor hypotheses.

    python -X utf8 -m week04.research.pipeline research --pair samsung_mini --llm --rounds 2
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import DSL_VERSION, backtest as bt, data, factor_generator as gen, factor_selector as sel
from .factor_validator import evaluate_factor, forward_change

WEEK04 = Path(__file__).resolve().parents[1]
RESULTS = WEEK04 / "results"
KST = timezone(timedelta(hours=9))

STOCK_FEE, INDEX_FEE = 8.5e-05, 1.45e-05   # NH public HTS schedule 2026-09-07 (account rate unverified)
PAIRS = {
    "samsung_mini": {
        "description": "삼성전자 주식선물(A) vs 미니코스피200 선물(B)",
        "symbols": [("A116B000", "A056B000"), ("A116C000", "A056C000")],
        "live_symbols": ("A116C000", "A056C000"),
        "leg_a": bt.Leg("삼성전자 주식선물", 10.0, STOCK_FEE, 30, tick_rule="krx_stock_futures", spread_ticks=1.0),
        "leg_b": bt.Leg("미니코스피200 선물", 50000.0, INDEX_FEE, 1, tick_size=0.02, spread_ticks=4.0),
    },
    "samsung_hynix": {
        "description": "삼성전자 주식선물(A) vs SK하이닉스 주식선물(B)",
        "symbols": [("A116B000", "A506B000"), ("A116C000", "A506C000")],
        "live_symbols": ("A116C000", "A506C000"),
        "leg_a": bt.Leg("삼성전자 주식선물", 10.0, STOCK_FEE, 30, tick_rule="krx_stock_futures", spread_ticks=1.0),
        "leg_b": bt.Leg("SK하이닉스 주식선물", 10.0, STOCK_FEE, 3, tick_rule="krx_stock_futures", spread_ticks=1.0),
    },
    # Not tradable under the current limits (1 mini contract, 100M KRW gross): the smallest
    # hedge within 5 % is 7 Hynix : 3 mini. Kept as a research candidate; trading it needs an
    # explicit, recorded limit change.
    "hynix_mini": {
        "description": "SK하이닉스 주식선물(A) vs 미니코스피200 선물(B) — 현재 한도에서는 주문 불가",
        "symbols": [("A506B000", "A056B000"), ("A506C000", "A056C000")],
        "live_symbols": ("A506C000", "A056C000"),
        "leg_a": bt.Leg("SK하이닉스 주식선물", 10.0, STOCK_FEE, 30, tick_rule="krx_stock_futures", spread_ticks=1.0),
        "leg_b": bt.Leg("미니코스피200 선물", 50000.0, INDEX_FEE, 3, tick_size=0.02, spread_ticks=4.0),
        "settings": {"max_gross_notional": 230_000_000.0},
        "requires_limit_change": {"index_max_contracts": "1 -> 3", "max_gross_notional": "100,000,000 -> 230,000,000"},
    },
}
PRIMARY = "today_tick_base"


def scenarios(pair, a_price_today):
    """Cost scenarios. `today_*` force leg A's tick to today's bps (KRX stock-futures
    tick jumps 100 -> 500 KRW at 200,000 KRW), because that is what a live order pays."""
    leg_a, leg_b, extra = pair["leg_a"], pair["leg_b"], pair.get("settings", {})
    today_a = bt.stress(leg_a, tick_bps=bt.krx_stock_futures_tick(a_price_today) / a_price_today * 1e4)
    make = lambda **values: bt.Settings(**{**extra, **values})  # noqa: E731
    return {
        "today_tick_base": (today_a, leg_b, make(slippage_ticks=0.5)),
        "today_tick_observed": (today_a, leg_b, make(slippage_ticks=0.0)),
        "today_tick_stress": (today_a, leg_b, make(slippage_ticks=1.0)),
        "today_tick_base_nogate": (today_a, leg_b, make(slippage_ticks=0.5, cost_gate=False)),
        "historical_tick_base": (leg_a, leg_b, make(slippage_ticks=0.5)),
    }


def run(panel, strategy, splits, scenario, *, prepared=None):
    leg_a, leg_b, settings = scenario
    prepared = prepared if prepared is not None else strategy.prepare(panel)
    out = {}
    for name, days in splits.items():
        trades = bt.simulate(panel, strategy, leg_a, leg_b, settings, days=days, prepared=prepared)
        out[name] = bt.summarize(trades, days, settings)
        out[name]["_trades"] = trades
    return out


def fit_stats(values, label, panel, days, direction):
    mask = panel["date"].isin(days)
    sample = values[mask].dropna()
    mean, std = float(sample.mean()), float(sample.std())
    score = direction * (values[mask] - mean) / std
    frame = pd.concat([score, label[mask]], axis=1, keys=["s", "y"]).dropna()
    gamma = float(np.polyfit(frame["s"], frame["y"], 1)[0]) if len(frame) >= 100 and std > 0 else 0.0
    return mean, std, gamma


def score_strategy(name, items, panel, days, theta, horizon):
    """items: [Evaluation]. Standardisation and gamma are fitted on `days` only."""
    label = forward_change(panel, horizon)
    formulas, combined = [], []
    for item in items:
        direction = item.spec["expected_direction"]
        mean, std, _ = fit_stats(item.values, label, panel, days, direction)
        formulas.append((item.spec["formula"], direction, mean, std))
        combined.append(direction * (item.values - mean) / std)
    score = pd.concat(combined, axis=1).mean(axis=1, skipna=False)
    mask = panel["date"].isin(days)
    frame = pd.concat([score[mask], label[mask]], axis=1, keys=["s", "y"]).dropna()
    gamma = float(np.polyfit(frame["s"], frame["y"], 1)[0]) if len(frame) >= 100 else 0.0
    return bt.ScoreStrategy(name=name, formulas=tuple(formulas), theta=theta, gamma=gamma, horizon=horizon)


def tune_theta(name, items, panel, train_days, horizon, scenario):
    results = {}
    for theta in sel.THETA_GRID:
        strategy = score_strategy(name, items, panel, train_days, theta, horizon)
        results[theta] = run(panel, strategy, {"train": train_days}, scenario)["train"]
    theta, note = sel.choose_theta(results)
    return theta, note, {str(k): {"trades": v["trades"], "net_pnl": v["net_pnl"]} for k, v in results.items()}


def walk_forward(build, panel, days, start, scenario):
    """Expanding window: parameters refitted on days[:k], evaluated on day k only."""
    leg_a, leg_b, settings = scenario
    trades = []
    for k in range(start, len(days)):
        strategy = build(days[:k])
        trades += bt.simulate(panel, strategy, leg_a, leg_b, settings, days=[days[k]])
    return bt.summarize(trades, days[start:], settings)


def _public(summary):
    return {key: value for key, value in summary.items() if not key.startswith("_")}


def _round(value):
    return round(value, 6) if isinstance(value, float) else value


SPEC_KEYS = ("name", "category", "hypothesis", "formula", "expected_direction", "holding_horizon",
             "failure_conditions", "generation_model", "generation_prompt_hash", "generated_at",
             "data_cutoff", "round")


def research(pair_key, *, a_price_today, use_llm=True, rounds=2, per_round=10, env_file=None,
             out_dir=None, days=None, replay=None, log=print):
    """`replay`: a stored factor_candidates.json. Its LLM proposals are re-validated in the
    recorded order without any API call, so a run can be reproduced exactly."""
    pair = PAIRS[pair_key]
    out_dir = Path(out_dir or RESULTS / f"research_{pair_key}")
    out_dir.mkdir(parents=True, exist_ok=True)
    panel, meta = data.build_panel(pair["symbols"], days=days)
    usable = [m["date"] for m in meta if m.get("status") == "ok" and m.get("beta") is not None]
    if len(usable) < 4:
        raise SystemExit(f"표본 부족: 베타가 있는 거래일 {len(usable)}일. 최소 4일이 필요합니다.")
    splits = data.split_days(usable)
    scen = scenarios(pair, a_price_today)
    primary = scen[PRIMARY]
    log(f"[{pair_key}] sessions={len(usable)} train={splits['train']} val={splits['validation']} test={splits['test']}")

    # ---- factor candidates: seed library, then LLM rounds (train-only information)
    cutoff = splits["train"][-1]
    evaluations, accepted, llm_log = [], [], []
    for spec in gen.seed_specs(cutoff):
        item = evaluate_factor(spec, panel, splits, accepted)
        evaluations.append(item)
        if item.status == "valid":
            accepted.append(item)
    if replay:
        stored = json.loads(Path(replay).read_text(encoding="utf-8"))
        llm_log = stored.get("llm_rounds", [])
        for record_ in stored["factors"]:
            if record_.get("generation_model") == "seed_library":
                continue
            item = evaluate_factor({key: record_.get(key) for key in SPEC_KEYS}, panel, splits, accepted)
            evaluations.append(item)
            if item.status == "valid":
                accepted.append(item)
        log(f"  replayed {len(evaluations) - len(gen.SEED_LIBRARY)} stored LLM proposals from {Path(replay).name}")
    elif use_llm:
        leg_a, leg_b, settings = primary
        ref_a = float(panel.loc[panel["date"].isin(splits["train"]), "a_close"].iloc[-1])
        ref_b = float(panel.loc[panel["date"].isin(splits["train"]), "b_close"].iloc[-1])
        beta = float(panel.loc[panel["date"].isin(splits["train"]), "beta"].dropna().iloc[-1])
        sizing = bt.choose_quantities(beta, ref_a, ref_b, leg_a, leg_b, settings)
        cost_note = {"note": "round trip, both legs, crossing the quoted spread plus slippage and fees; live tick regime"}
        if sizing:
            cost = bt.round_trip_cost(sizing["qa"], sizing["qb"], ref_a, ref_b, leg_a, leg_b, settings)
            notional_a = sizing["qa"] * leg_a.multiplier * ref_a
            cost_note.update(round_trip_cost_bps_of_leg_a_notional=round(cost["total"] / notional_a * 1e4, 1),
                             required_spread_move_bps_to_pass_cost_gate=round(
                                 cost["total"] * settings.cost_buffer / notional_a * 1e4, 1),
                             leg_a_tick_bps=round(leg_a.tick(ref_a) / ref_a * 1e4, 1))
        summary = gen.train_summary(panel, splits["train"], pair["description"], cost_note)
        feedback = None
        for round_number in range(1, rounds + 1):
            known = [{"name": e.spec.get("name"), "formula": e.spec.get("formula")} for e in evaluations
                     if e.status in {"valid", "duplicate"}]
            payload = gen.build_payload(summary, known, feedback, per_round, round_number)
            entry = {"round": round_number, "prompt_hash": gen.prompt_hash(payload),
                     "requested_at": datetime.now(KST).isoformat()}
            try:
                factors, usage = gen.call_claude(payload, env_file)
                entry.update(status="ok", proposals=len(factors), **usage)
            except Exception as exc:   # fixed error codes only; never the response body
                entry.update(status="failed", error=getattr(exc, "code", type(exc).__name__))
                llm_log.append(entry)
                log(f"  LLM round {round_number} failed: {entry['error']}")
                break
            (out_dir / f"llm_round{round_number}_payload.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            new = []
            for spec in gen.to_specs(factors, model=usage["model"], payload=payload, data_cutoff=cutoff,
                                     round_number=round_number):
                item = evaluate_factor(spec, panel, splits, accepted)
                evaluations.append(item)
                new.append(item)
                if item.status == "valid":
                    accepted.append(item)
            entry["valid"] = sum(e.status == "valid" for e in new)
            entry["invalid"] = sum(e.status == "invalid" for e in new)
            entry["duplicate"] = sum(e.status == "duplicate" for e in new)
            llm_log.append(entry)
            log(f"  LLM round {round_number}: {entry['proposals']} proposals -> valid {entry['valid']}, "
                f"invalid {entry['invalid']}, duplicate {entry['duplicate']}")
            feedback = gen.feedback_rows(evaluations)

    # ---- strategies
    rows, trade_log = {}, []
    baseline, momentum = bt.BaselineZ(), bt.RelativeMomentum()

    def record(name, kind, strategy, *, all_scenarios=False, extra=None, wf_build=None):
        result = run(panel, strategy, splits, primary)
        row = {"kind": kind, **{split: _public(result[split]) for split in splits}}
        row["stress_test"] = _public(run(panel, strategy, {"test": splits["test"]}, scen["today_tick_stress"])["test"])
        if wf_build is not None:
            row["walk_forward"] = walk_forward(wf_build, panel, usable, len(splits["train"]), primary)
        if all_scenarios:
            row["scenarios"] = {}
            for key, scenario in scen.items():
                other = result if key == PRIMARY else run(panel, strategy, splits, scenario)
                row["scenarios"][key] = {split: _public(other[split]) for split in splits}
                for split in splits:
                    for trade in other[split]["_trades"]:
                        trade_log.append({"strategy": name, "scenario": key, "split": split, **trade})
        if extra:
            row.update(extra)
        rows[name] = row
        return row

    record("baseline_zscore", "baseline", baseline, all_scenarios=True, wf_build=lambda _days: baseline)
    record("relative_momentum", "control", momentum, all_scenarios=True, wf_build=lambda _days: momentum)
    factor_rows = {}
    for item in accepted:
        horizon = item.spec["holding_horizon"]
        name = item.spec["factor_id"]
        llm = item.spec["generation_model"] != "seed_library"
        theta, note, grid = tune_theta(name, [item], panel, splits["train"], horizon, primary)
        single = score_strategy(f"single:{name}", [item], panel, splits["train"], theta, horizon)
        gate = bt.GatedBaseline(f"gated:{name}", baseline, single)
        factor_rows[name] = {
            "theta": theta, "theta_note": note, "theta_grid": grid,
            "single": record(f"single:{name}", "llm_single" if llm else "seed_single", single,
                             extra={"factor_ids": [name], "theta": theta, "horizon": horizon},
                             wf_build=lambda d, i=item, t=theta, h=horizon, n=name:
                             score_strategy(f"single:{n}", [i], panel, d, t, h)),
            "gated": record(f"gated:{name}", "llm_gated" if llm else "seed_gated", gate,
                            extra={"factor_ids": [name]},
                            wf_build=lambda d, i=item, t=theta, h=horizon, n=name:
                            bt.GatedBaseline(f"gated:{n}", baseline, score_strategy(n, [i], panel, d, t, h))),
        }

    # ---- multi-factor: LLM factors only, chosen with train + validation information
    llm_valid = [e for e in accepted if e.spec["generation_model"] != "seed_library"]
    ranked = sorted((e for e in llm_valid if e.splits["train"]["direction_consistent"]
                     and e.splits["validation"]["direction_consistent"]),
                    key=lambda e: -abs(e.splits["validation"]["rank_ic"] or 0.0))
    chosen, train_mask = [], panel["date"].isin(splits["train"])
    for item in ranked:
        if all(abs(item.values[train_mask].corr(other.values[train_mask])) < 0.7 for other in chosen):
            chosen.append(item)
        if len(chosen) == 3:
            break
    multi_name = None
    if len(chosen) >= 2:
        horizon = int(np.median([e.spec["holding_horizon"] for e in chosen]))
        theta, note, grid = tune_theta("multi", chosen, panel, splits["train"], horizon, primary)
        multi = score_strategy("llm_multi_factor", chosen, panel, splits["train"], theta, horizon)
        multi_name = "llm_multi_factor"
        record(multi_name, "llm_multi", multi, all_scenarios=True,
               extra={"factor_ids": [e.spec["factor_id"] for e in chosen], "theta": theta, "horizon": horizon,
                      "theta_note": note, "theta_grid": grid},
               wf_build=lambda d, t=theta, h=horizon: score_strategy("llm_multi_factor", chosen, panel, d, t, h))
    singles = [name for name, row in rows.items() if row["kind"] == "llm_single"]
    best_single = max(singles, key=lambda n: (rows[n]["validation"]["net_pnl"], rows[n]["validation"]["trades"]),
                      default=None)

    decision = sel.select(rows)
    now = datetime.now(KST).isoformat()

    # ---- outputs
    (out_dir / "factor_candidates.json").write_text(json.dumps({
        "generated_at": now, "pair": pair_key, "dsl_version": DSL_VERSION, "data_cutoff_train": cutoff,
        "replayed_from": str(replay) if replay else None,
        "splits": splits, "llm_rounds": llm_log,
        "counts": {status: sum(e.status == status for e in evaluations) for status in ("valid", "invalid", "duplicate")},
        "factors": [e.record() for e in evaluations]}, ensure_ascii=False, indent=1), encoding="utf-8")

    with (out_dir / "factor_validation.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["factor_id", "name", "category", "generation_model", "round", "status", "reason", "formula",
                         "expected_direction", "holding_horizon", "lookback", "coverage", "causality_violations",
                         "train_rank_ic", "train_t", "validation_rank_ic", "validation_t", "test_rank_ic", "test_t",
                         "validation_direction_consistent", "theta",
                         "single_train_trades", "single_train_net", "single_validation_trades", "single_validation_net",
                         "single_test_trades", "single_test_net", "gated_validation_trades", "gated_validation_net",
                         "gated_test_trades", "gated_test_net"])
        for item in evaluations:
            spec, static, ic = item.spec, item.static or {}, item.splits or {}
            extra = factor_rows.get(spec.get("factor_id"), {})
            single, gated = extra.get("single", {}), extra.get("gated", {})
            get = lambda split, key: _round((ic.get(split) or {}).get(key))  # noqa: E731
            pick = lambda row, split, key: _round((row.get(split) or {}).get(key))  # noqa: E731
            writer.writerow([spec.get("factor_id"), spec.get("name"), spec.get("category"), spec.get("generation_model"),
                             spec.get("round"), item.status, item.reason or item.duplicate_of, spec.get("formula"),
                             spec.get("expected_direction"), spec.get("holding_horizon"), static.get("lookback"),
                             _round(static.get("coverage")), static.get("causality_violations"),
                             get("train", "rank_ic"), get("train", "t_stat"), get("validation", "rank_ic"),
                             get("validation", "t_stat"), get("test", "rank_ic"), get("test", "t_stat"),
                             get("validation", "direction_consistent"), extra.get("theta"),
                             pick(single, "train", "trades"), pick(single, "train", "net_pnl"),
                             pick(single, "validation", "trades"), pick(single, "validation", "net_pnl"),
                             pick(single, "test", "trades"), pick(single, "test", "net_pnl"),
                             pick(gated, "validation", "trades"), pick(gated, "validation", "net_pnl"),
                             pick(gated, "test", "trades"), pick(gated, "test", "net_pnl")])

    headline = ["baseline_zscore", "relative_momentum"] + ([best_single] if best_single else []) + \
               ([multi_name] if multi_name else [])
    labels = {"baseline_zscore": "Baseline Z-score", "relative_momentum": "Relative Momentum",
              best_single: "LLM-generated Single Factor", multi_name: "LLM-generated Multi Factor"}
    metric_keys = ["days", "trades", "net_pnl", "account_return", "win_rate", "avg_win", "avg_loss", "expectancy",
                   "profit_factor", "max_drawdown", "avg_holding_bars", "fees", "spread_slippage_cost",
                   "frictionless_pnl", "max_adverse_excursion", "forced_exit_trades", "forced_exit_pnl",
                   "max_hedge_error", "best_day_share", "sharpe", "sortino", "ratios_reliable", "sharpe_reliable",
                   "sample_warning"]
    with (out_dir / "strategy_comparison.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["label", "strategy", "kind", "scenario", "split", *metric_keys])
        for name in headline:
            row = rows[name]
            if "scenarios" not in row:   # best single was recorded on the primary scenario only
                row["scenarios"] = {}
                strategy = score_strategy(name, [e for e in accepted if e.spec["factor_id"] in row["factor_ids"]],
                                          panel, splits["train"], row["theta"], row["horizon"])
                for key, scenario in scen.items():
                    other = run(panel, strategy, splits, scenario)
                    row["scenarios"][key] = {split: _public(other[split]) for split in splits}
                    for split in splits:
                        for trade in other[split]["_trades"]:
                            trade_log.append({"strategy": name, "scenario": key, "split": split, **trade})
            for key, by_split in row["scenarios"].items():
                for split, summary in by_split.items():
                    writer.writerow([labels[name], name, row["kind"], key, split,
                                     *[_round(summary.get(k)) for k in metric_keys]])
            if "walk_forward" in row:
                writer.writerow([labels[name], name, row["kind"], PRIMARY, "walk_forward",
                                 *[_round(row["walk_forward"].get(k)) for k in metric_keys]])
    if trade_log:
        keys = ["strategy", "scenario", "split", "date", "side", "signal_time", "entry_time", "exit_time",
                "exit_reason", "qa", "qb", "beta", "effective_beta", "hedge_error", "gross_notional",
                "a_entry", "b_entry", "a_exit", "b_exit", "holding_bars", "frictionless_pnl",
                "spread_slippage_cost", "fees", "net_pnl", "mae", "signal_value", "expected_gross",
                "estimated_round_trip_cost", "residual_notional"]
        with (out_dir / "backtest_trades.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(keys)
            for trade in trade_log:
                writer.writerow([_round(trade.get(k)) for k in keys])

    selected = decision["strategy"]
    selected_row = rows[selected]
    leg_a, leg_b, settings = primary
    record_out = {
        "selected_at": now, "pair": pair_key, "pair_description": pair["description"],
        "live_symbols": {"leg_a": pair["live_symbols"][0], "leg_b": pair["live_symbols"][1]},
        "strategy_id": selected, "strategy_name": labels.get(selected, selected), "kind": selected_row["kind"],
        "live_mode": decision["live_mode"], "llm_contribution": decision["llm_contribution"],
        "reason": decision["reason"], "baseline_check": decision["baseline_check"],
        "challengers": decision["challengers"], "policy": decision["policy"],
        "parameters": {"baseline": {"window": baseline.window, "entry_z": baseline.entry_z, "exit_z": baseline.exit_z,
                                    "stop_z": baseline.stop_z, "rearm_z": baseline.rearm_z,
                                    "max_hold_bars": baseline.max_hold},
                       "theta": selected_row.get("theta"), "horizon": selected_row.get("horizon")},
        "factor_gate": None,
        "factors": [e.record() for e in accepted if e.spec["factor_id"] in selected_row.get("factor_ids", [])],
        "cost_model": {"primary_scenario": PRIMARY, "slippage_ticks_per_fill": settings.slippage_ticks,
                       "cost_buffer": settings.cost_buffer, "cost_gate": settings.cost_gate,
                       "leg_a_tick_bps_today": round(leg_a.tick(a_price_today) / a_price_today * 1e4, 2),
                       "leg_a_spread_ticks": leg_a.spread_ticks, "leg_b_spread_ticks": leg_b.spread_ticks,
                       "fees": {"leg_a_rate": leg_a.fee_rate, "leg_b_rate": leg_b.fee_rate,
                                "source": "NH public HTS schedule 2026-09-07, account rate unverified"},
                       "quotes": "no historical quotes: spread width is an assumption checked against live observations"},
        "data": {"sessions": usable, "splits": splits, "bars": int(len(panel)), "bar": "1 minute",
                 "contracts_by_session": {m["date"]: [m["a_symbol"], m["b_symbol"]] for m in meta if m.get("status") == "ok"},
                 "sample_warning": f"거래일 {len(usable)}일. 10~20거래일 표본은 성과의 확정적 근거가 아님"},
        "performance": {name: {split: {k: _round(rows[name][split].get(k)) for k in ("trades", "net_pnl", "win_rate", "max_drawdown")}
                               for split in splits} | {"walk_forward": {k: _round(rows[name].get("walk_forward", {}).get(k))
                                                                         for k in ("trades", "net_pnl")}}
                        for name in headline},
        "headline": {labels[name]: name for name in headline},
        "dsl_version": DSL_VERSION,
    }
    (out_dir / "selected_strategy.json").write_text(json.dumps(record_out, ensure_ascii=False, indent=1),
                                                    encoding="utf-8")
    (out_dir / "panel_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"[{pair_key}] selected={selected} live_mode={decision['live_mode']} :: {decision['reason']}")
    for name in headline:
        log("  {:<34} val {:>3} trades {:>12,.0f} | test {:>3} trades {:>12,.0f}".format(
            name[:34], rows[name]["validation"]["trades"], rows[name]["validation"]["net_pnl"],
            rows[name]["test"]["trades"], rows[name]["test"]["net_pnl"]))
    return record_out, rows


PROMOTED = ("factor_candidates.json", "factor_validation.csv", "strategy_comparison.csv")


def promote(pair_key, *, source=None, target=RESULTS, note=None):
    """Freeze one pair's research output as the live policy input (week04/results/).

    selected_strategy.json keeps a change history: the previous selection is appended to
    `history` instead of being overwritten, so the policy in force at any time is traceable.
    """
    source = Path(source or RESULTS / f"research_{pair_key}")
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    for name in PROMOTED:
        (target / name).write_bytes((source / name).read_bytes())
    selected = json.loads((source / "selected_strategy.json").read_text(encoding="utf-8"))
    path = target / "selected_strategy.json"
    history = []
    if path.exists():
        previous = json.loads(path.read_text(encoding="utf-8"))
        history = previous.pop("history", [])
        history.append({key: previous.get(key) for key in (
            "frozen_at", "selected_at", "pair", "strategy_id", "live_mode", "reason")})
    selected.update(frozen_at=datetime.now(KST).isoformat(), frozen_note=note, source_directory=source.name,
                    history=history)
    path.write_text(json.dumps(selected, ensure_ascii=False, indent=1), encoding="utf-8")
    return selected


def main(argv=None):
    parser = argparse.ArgumentParser(description="Week04 LLM 팩터 연구 파이프라인 (BACKTEST)")
    sub = parser.add_subparsers(dest="command", required=True)
    freeze = sub.add_parser("promote", help="한 상품쌍의 연구 결과를 week04/results의 실거래 정책 입력으로 고정")
    freeze.add_argument("--pair", choices=sorted(PAIRS), required=True)
    freeze.add_argument("--note")
    cmd = sub.add_parser("research")
    cmd.add_argument("--pair", choices=sorted(PAIRS), required=True)
    cmd.add_argument("--a-price-today", type=float, required=True, help="오늘 A 레그 가격(호가단위 구간 결정)")
    cmd.add_argument("--llm", action="store_true", help="Claude로 팩터 가설 생성(API 비용 발생)")
    cmd.add_argument("--rounds", type=int, default=2)
    cmd.add_argument("--per-round", type=int, default=10)
    cmd.add_argument("--env-file", default=str(WEEK04 / ".env"))
    cmd.add_argument("--replay", help="저장된 factor_candidates.json의 LLM 제안을 API 호출 없이 재검증")
    cmd.add_argument("--out")
    args = parser.parse_args(argv)
    if args.command == "promote":
        selected = promote(args.pair, note=args.note)
        print(json.dumps({key: selected[key] for key in ("pair", "strategy_id", "live_mode", "frozen_at")},
                         ensure_ascii=False))
        return 0
    research(args.pair, a_price_today=args.a_price_today, use_llm=args.llm, rounds=args.rounds,
             per_round=args.per_round, env_file=args.env_file, out_dir=args.out, replay=args.replay)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
