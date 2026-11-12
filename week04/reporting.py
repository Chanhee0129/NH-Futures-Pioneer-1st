"""Collect run evidence into week04/results/. Read-only: parses run folders, the DEMO
execution ledger and account-check reports. Never contacts NH and never edits a run.

    python -X utf8 -m week04.reporting --date 2026-11-12 --runs "shadow_quant_20261112*"

Real DEMO orders and simulated (SHADOW) fills are written to different files and are
never mixed: orders.csv / fills.csv / trades.csv hold NH DEMO ledger rows only.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

WEEK04 = Path(__file__).resolve().parent
ENGINE_RESULTS = WEEK04 / "Opportunity Engine" / "results"
RESULTS = WEEK04 / "results"
KST = timezone(timedelta(hours=9))
LEDGER = ENGINE_RESULTS / "domestic_demo_execution_state.jsonl"


def read_jsonl(path):
    rows = []
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                line = line.strip().lstrip("\x00")
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    try:   # the shared ledger prefixes some lines with a stray "0"
                        rows.append(json.loads(line.lstrip("0")))
                    except ValueError:
                        continue
    except OSError:
        pass
    return rows


def mask_id(value):
    """Order numbers are kept linkable but not readable."""
    if value in (None, ""):
        return None
    return "ord_" + hashlib.sha256(str(value).encode()).hexdigest()[:10]


def write_csv(path, header, rows):
    with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)
    return len(rows)


# ---------------------------------------------------------------- signals

SIGNAL_HEADER = ["event_timestamp", "received_timestamp", "data_as_of", "run", "mode", "strategy_id",
                 "factor_version", "stock_symbol", "index_symbol", "beta", "beta_source", "spread", "z_score",
                 "status", "reason", "first_failed_gate", "executable_z", "round_trip_cost_krw",
                 "gross_profit_if_target_krw", "net_profit_if_target_krw", "candidate_id"]


def signal_rows(run_dir, strategy):
    summary = _json(run_dir / "summary.json") or {}
    settings = _json(run_dir / "settings_used.json") or {}
    config = settings.get("config", settings)
    stock = (config.get("naver") or config.get("stock") or {}).get("symbol")
    index = (config.get("index") or {}).get("symbol")
    if summary.get("smoke_test"):
        mode = "DEMO_ORDER_PATH_SMOKE"
    else:
        mode = {"paper": "SHADOW", "demo": "DEMO", "domestic_demo": "DEMO", "rehearsal": "BACKTEST"}.get(
            summary.get("pipeline_mode") or summary.get("execution_mode"), "SHADOW")
    seen, rows, counts = set(), [], {}
    # The bar an event judged is the bar of the snapshot that triggered it. The baseline's
    # last bar is the bar BEFORE it (or older when a bar was missing), so it must not be
    # used as the signal time.
    bar_of = {}
    for row in read_jsonl(run_dir / "observations.jsonl"):
        bar_of.setdefault(row.get("observed_at"), (row.get("naver") or {}).get("bar_end"))
    for event in read_jsonl(run_dir / "events.jsonl"):
        status = event.get("status")
        if status and status != "quote_refreshed":
            key = f"{status}/{event.get('reason')}"
            counts[key] = counts.get(key, 0) + 1
        metrics = event.get("metrics")
        if not isinstance(metrics, dict):
            continue
        observed = event.get("observed_at")
        bar = bar_of.get(observed) or (f"{observed[:16]}:00{observed[-6:]}" if isinstance(observed, str) and len(observed) > 22
                                       else (metrics.get("baseline") or {}).get("last_bar_end"))
        key = (bar, status, event.get("reason"))
        if key in seen:
            continue
        seen.add(key)
        check = event.get("trade_check") or (event.get("candidate") or {}).get("trade_estimate") or {}
        rows.append([bar, event.get("observed_at"), bar, run_dir.name, mode, strategy.get("strategy_id"),
                     f"baseline_zscore/dsl{strategy.get('dsl_version')}", stock, index,
                     metrics.get("beta"), metrics.get("beta_source"), metrics.get("spread"), metrics.get("z_score"),
                     status, event.get("reason"), event.get("first_failed_gate"), check.get("z_score"),
                     check.get("round_trip_cost"), check.get("gross_profit_if_target_reached"),
                     check.get("net_profit_if_target_reached"),
                     event.get("candidate_id") or (event.get("candidate") or {}).get("candidate_id")])
    return rows, counts, {"run": run_dir.name, "mode": mode, "stock": stock, "index": index, "summary": summary}


def _json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- live bars and frozen factors

def live_bars(run_dirs):
    """One row per completed 1-minute bar the engine accepted, first sighting only."""
    bars = {}
    for run_dir in run_dirs:
        for row in read_jsonl(run_dir / "observations.jsonl"):
            a, b = row.get("naver") or {}, row.get("index") or {}
            stamp = a.get("bar_end")
            if not stamp or stamp != b.get("bar_end") or stamp in bars:
                continue
            bars[stamp] = {"bar_end": stamp, "received_at": row.get("observed_at"), "run": run_dir.name,
                           "a_symbol": a.get("symbol"), "b_symbol": b.get("symbol"),
                           "a_close": a.get("close"), "b_close": b.get("close"),
                           "a_volume": a.get("volume"), "b_volume": b.get("volume"),
                           "a_bid": a.get("bid"), "a_ask": a.get("ask"), "b_bid": b.get("bid"), "b_ask": b.get("ask")}
    return [bars[key] for key in sorted(bars)]


def factor_signals(bars, candidates, pair_key):
    """Evaluate the frozen (already validated) factors on today's live bars. SHADOW only:
    these values are recorded, not sent to the order path."""
    from week04.research import data, factor_dsl as dsl
    from week04.research.pipeline import PAIRS
    if not bars:
        return [], []
    frame = pd.DataFrame(bars)
    ts = pd.to_datetime(frame["bar_end"]).dt.tz_localize(None)
    frame["ts"] = ts
    for leg in ("a", "b"):
        for column in ("open", "high", "low"):       # live feed keeps the bar close only
            frame[f"{leg}_{column}"] = frame[f"{leg}_close"]
    frame["date"] = ts.dt.strftime("%Y-%m-%d")
    frame["tod"] = (((ts.dt.hour - 9) * 60 + ts.dt.minute) / data.SESSION_MINUTES).clip(0, 1)
    history, _ = data.build_panel(PAIRS[pair_key]["symbols"])
    prior = [part for _, part in history.groupby("date", sort=False)][-5:]
    beta, r2, samples = data._prior_beta(prior)
    frame["beta"] = beta
    frame["spread"] = (np.log(frame["a_close"] / frame["a_close"].iloc[0])
                       - beta * np.log(frame["b_close"] / frame["b_close"].iloc[0]))
    header = ["event_timestamp", "received_timestamp", "data_as_of", "run", "mode", "applied_to_orders",
              "a_close", "b_close", "a_volume", "b_volume", "beta_prior_sessions", "spread"]
    columns = []
    for factor in candidates:
        if factor.get("status") != "valid":
            continue
        try:
            values = dsl.evaluate(dsl.parse(factor["formula"]), frame)
        except dsl.DSLError:
            continue
        header.append(f"{factor['factor_id']}:{factor['name']}")
        columns.append(values)
    rows = []
    for i in range(len(frame)):
        rows.append([frame["bar_end"].iloc[i], frame["received_at"].iloc[i], frame["bar_end"].iloc[i],
                     frame["run"].iloc[i], "SHADOW", False, frame["a_close"].iloc[i], frame["b_close"].iloc[i],
                     frame["a_volume"].iloc[i], frame["b_volume"].iloc[i], round(float(beta), 6),
                     round(float(frame["spread"].iloc[i]), 8),
                     *[None if pd.isna(c.iloc[i]) else round(float(c.iloc[i]), 6) for c in columns]])
    return header, rows


# ---------------------------------------------------------------- DEMO ledger

def account_history(day, directory=None):
    """Latest read-only account snapshot of the day (week04/account_snapshot.py output).

    Returns ({order_id_masked: order row}, snapshot) - the account's own record of fills.
    """
    directory = Path(directory or RESULTS / "account")
    files = sorted(directory.glob(f"account_{day.replace('-', '')}_*.json"))
    if not files:
        return {}, None
    latest = _json(files[-1]) or {}
    return {row.get("order_id_masked"): row for row in latest.get("order_history", [])}, latest


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def ledger_tables(ledger, day, *, history=None, multipliers=None, fee_rates=None):
    """orders / fills / trades from the DEMO executor ledger, enriched with the account's
    order history when a snapshot exists. Paper (simulated) runs never reach this ledger."""
    history, multipliers, fee_rates = history or {}, multipliers or {}, fee_rates or {}
    events = [row for row in read_jsonl(ledger) if str(row.get("at", "")).startswith(day)
              and row.get("execution_mode") == "domestic_demo"]
    orders, fills, trades, final, pending_intent = [], [], [], {}, {}
    for row in events:
        trade_id = row.get("candidate_id")
        kind = row.get("event")
        if kind == "order_intent":
            pending_intent[trade_id] = row.get("intent") or {}
            intent = pending_intent[trade_id]
            orders.append([row.get("at"), trade_id, kind, intent.get("symbol"), intent.get("side"),
                           intent.get("quantity"), intent.get("scope"), None, row.get("phase"), None])
        elif kind in {"order_acknowledged", "order_rejected", "order_unknown", "cancel_requested",
                      "cancel_acknowledged"}:
            intent = pending_intent.get(trade_id, {})
            orders.append([row.get("at"), trade_id, kind, intent.get("symbol"), intent.get("side"),
                           intent.get("quantity"), intent.get("scope"), mask_id(row.get("order_id")),
                           row.get("phase"), row.get("reason") if kind != "order_acknowledged" else None])
        if trade_id and row.get("orders"):
            final[trade_id] = row
    for trade_id, row in final.items():
        gross, fees, priced, first_fill, last_fill = 0.0, 0.0, True, None, None
        for order in row["orders"]:
            masked = mask_id(order.get("id"))
            account = history.get(masked, {})
            price = _float(account.get("fill_price")) or _float(order.get("verified_price"))
            filled = order.get("filled") or 0
            fills.append([account.get("exchange_filled_time"), trade_id, masked, order.get("symbol"),
                          order.get("side"), order.get("scope"), order.get("quantity"), filled,
                          order.get("remaining"), order.get("cancelled"), order.get("observed"), price,
                          account.get("price_source"), "account_order_history" if account else "executor_ledger"])
            multiplier = multipliers.get(order.get("symbol"))
            if price is None or multiplier is None:
                priced = False
                continue
            notional = filled * multiplier * price
            gross += notional if order.get("side") == "SELL" else -notional
            fees += notional * fee_rates.get(order.get("symbol"), 0.0)
            stamp = account.get("exchange_filled_time")
            if stamp:
                first_fill = min(first_fill or stamp, stamp)
                last_fill = max(last_fill or stamp, stamp)
        legs = [f"{o.get('scope')}:{o.get('symbol')}:{o.get('side')}:{o.get('filled')}/{o.get('quantity')}"
                for o in row["orders"]]
        trades.append([trade_id, "order_path_smoke" if str(trade_id).startswith("smoke-") else "baseline_zscore",
                       None if str(trade_id).startswith("smoke-") else "baseline_zscore/dsl1.0",
                       row.get("at"), first_fill, last_fill, row.get("phase"), row.get("reason"),
                       row.get("flat_verified"), row.get("recovery_required"), row.get("orders_sent"),
                       row.get("fills_observed"), ";".join(legs),
                       ";".join(str(mask_id(o.get("id"))) for o in row["orders"]),
                       round(gross, 2) if priced else None, round(fees, 2) if priced else None,
                       round(gross - fees, 2) if priced else None,
                       "account_fill_prices_x_estimated_fee_rate" if priced else "unavailable",
                       row.get("net_pnl_krw")])
    return events, orders, fills, trades


ORDER_HEADER = ["at", "trade_id", "event", "symbol", "side", "quantity", "scope", "order_id_masked",
                "executor_phase", "reason"]
FILL_HEADER = ["exchange_filled_time", "trade_id", "order_id_masked", "symbol", "side", "scope", "ordered_quantity",
               "filled_quantity", "remaining", "cancelled", "observed_in_account", "fill_price", "price_source",
               "source"]
TRADE_HEADER = ["trade_id", "strategy_id", "factor_version", "last_event_at", "first_fill_time", "last_fill_time",
                "phase", "exit_reason", "flat_verified", "recovery_required", "orders_sent", "fills_observed",
                "legs", "order_ids_masked", "gross_pnl_krw", "fees_krw", "net_pnl_krw", "pnl_basis",
                "executor_net_pnl_krw"]


# ---------------------------------------------------------------- account snapshots

SNAPSHOT_HEADER = ["checked_at", "source", "success", "open_position_count", "pending_order_count",
                   "order_history_count", "account_clear", "orderable_cash_krw", "deposit_cash_krw", "fee_krw",
                   "orderable_quantities"]


def account_snapshots(day):
    rows = []
    compact = day.replace("-", "")
    for path in sorted(ENGINE_RESULTS.glob(f"*account_check*{compact}*/report.json")):
        report = _json(path) or {}
        deposit = report.get("deposit") or {}
        stamp = None
        for stage in report.get("stages", []):
            stamp = (stage.get("request") or {}).get("received_at") or stamp
        rows.append([stamp, path.parent.name, report.get("success"), report.get("open_position_count"),
                     report.get("pending_order_count"), report.get("order_history_count"),
                     report.get("account_clear"), deposit.get("ord_psb_tot_amt"), deposit.get("dps_csh_amt"),
                     deposit.get("fee"),
                     ";".join(f"{r.get('symbol')}:{r.get('side')}:{r.get('quantity')}" for r in report.get("orderable", []))])
    for path in sorted((RESULTS / "account").glob(f"account_{compact}_*.json")):
        report = _json(path) or {}
        deposit = report.get("deposit") or {}
        clear = report.get("open_position_count") == 0 and report.get("pending_order_count") == 0
        rows.append([report.get("taken_at"), path.stem, True, report.get("open_position_count"),
                     report.get("pending_order_count"), report.get("order_history_count"), clear,
                     deposit.get("ord_psb_tot_amt"), deposit.get("dps_csh_amt"), deposit.get("fee"), ""])
    return sorted(rows, key=lambda row: row[0] or "")


# ---------------------------------------------------------------- main

def export(day, patterns, out=RESULTS, demo_out=None):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    strategy = _json(out / "selected_strategy.json") or {}
    candidates = (_json(out / "factor_candidates.json") or {}).get("factors", [])
    run_dirs = sorted({path for pattern in patterns for path in ENGINE_RESULTS.glob(pattern) if path.is_dir()},
                      key=lambda path: path.stat().st_mtime)
    signals, runs, gate_counts = [], [], {}
    for run_dir in run_dirs:
        rows, counts, meta = signal_rows(run_dir, strategy)
        signals += rows
        for key, value in counts.items():
            gate_counts[key] = gate_counts.get(key, 0) + value
        summary = meta.pop("summary")
        runs.append({**meta, "bars_with_signal": len(rows), "candidates": (summary.get("counts") or {}).get("candidates"),
                     "orders_sent": summary.get("orders_sent"), "simulated_orders": summary.get("simulated_orders"),
                     "llm_calls": summary.get("llm_calls"), "error": summary.get("error"),
                     "pipeline_failure_reason": summary.get("pipeline_failure_reason"),
                     "finished": bool(summary),
                     "seconds_since_last_write": round(datetime.now().timestamp()
                                                       - (run_dir / "events.jsonl").stat().st_mtime, 1)
                     if (run_dir / "events.jsonl").exists() else None})
    signals.sort(key=lambda row: (row[0] or "", row[1] or ""))
    n_signals = write_csv(out / "signals.csv", SIGNAL_HEADER, signals)
    bars = live_bars(run_dirs)
    header, rows = factor_signals(bars, candidates, strategy.get("pair", "samsung_mini")) if bars else ([], [])
    n_factor = write_csv(out / "factor_signals.csv", header, rows) if header else 0
    history, account = account_history(day)
    multipliers, fee_rates = {}, {}
    for run_dir in run_dirs:
        config = (_json(run_dir / "settings_used.json") or {})
        config = config.get("config", config)
        for leg in (config.get("naver") or config.get("stock"), config.get("index")):
            if isinstance(leg, dict) and leg.get("symbol"):
                multipliers[leg["symbol"]] = leg.get("multiplier")
                fee_rates[leg["symbol"]] = leg.get("fee_rate") or 0.0
    events, orders, fills, trades = ledger_tables(LEDGER, day, history=history, multipliers=multipliers,
                                                  fee_rates=fee_rates)
    write_csv(out / "orders.csv", ORDER_HEADER, orders)
    write_csv(out / "fills.csv", FILL_HEADER, fills)
    write_csv(out / "trades.csv", TRADE_HEADER, trades)
    snapshots = account_snapshots(day)
    write_csv(out / "account_snapshots.csv", SNAPSHOT_HEADER, snapshots)

    def number(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    first, last = (snapshots[0], snapshots[-1]) if snapshots else (None, None)
    cash_change = (None if not snapshots or number(first[7]) is None or number(last[7]) is None
                   else number(last[7]) - number(first[7]))
    trade_rows = [dict(zip(TRADE_HEADER, t)) for t in trades]
    computed = [t["net_pnl_krw"] for t in trade_rows if isinstance(t["net_pnl_krw"], (int, float))]
    computed_fees = [t["fees_krw"] for t in trade_rows if isinstance(t["fees_krw"], (int, float))]
    difference = (None if cash_change is None or not computed else round(cash_change - sum(computed), 2))
    z_values = [row[12] for row in signals if isinstance(row[12], (int, float))]
    summary = {
        "date": day, "generated_at": datetime.now(KST).isoformat(),
        "strategy_id": strategy.get("strategy_id"), "live_mode": strategy.get("live_mode"),
        "runs": runs, "live_bars": len(bars), "signal_rows": n_signals, "factor_signal_rows": n_factor,
        "engine_event_counts": dict(sorted(gate_counts.items(), key=lambda item: -item[1])),
        "z_score_range": [min(z_values), max(z_values)] if z_values else None,
        "entry_band_bars": sum(1 for z in z_values if abs(z) >= 2.0),
        "demo_orders": {"ledger_events": len(events), "order_events": len(orders),
                        "orders_sent": sum(t["orders_sent"] or 0 for t in trade_rows),
                        "orders_filled": sum(1 for f in fills if f[7] and f[7] == f[6]),
                        "contracts_filled": sum(f[7] or 0 for f in fills),
                        "trades": len(trades),
                        "strategy_trades": sum(1 for t in trade_rows if t["strategy_id"] != "order_path_smoke"),
                        "order_path_smoke_trades": sum(1 for t in trade_rows if t["strategy_id"] == "order_path_smoke"),
                        "round_trips_flat_verified": sum(1 for t in trade_rows
                                                         if t["flat_verified"] and t["phase"] == "CLOSED"),
                        "recovery_required": any(t["recovery_required"] for t in trade_rows),
                        "account_order_history_rows": None if account is None else account.get("order_history_count"),
                        "account_open_positions": None if account is None else account.get("open_position_count"),
                        "account_pending_orders": None if account is None else account.get("pending_order_count")},
        "pnl": {"account_orderable_cash_change_krw": cash_change,
                "account_fee_field_krw": None if not snapshots else number(last[9]),
                "computed_net_pnl_krw": sum(computed) if computed else None,
                "computed_fees_krw": sum(computed_fees) if computed_fees else None,
                "account_minus_computed_krw": difference,
                "computed_basis": "계좌 주문내역의 체결가 × 수량 × 승수, 수수료는 추정 요율",
                "executor_net_pnl_krw": None,
                "note": "계좌 조회값과 내부 계산이 다르면 조정하지 않고 둘 다 기록한다. "
                        "실행기는 NH 응답으로 계약당 평균체결가를 검증하지 못해 자체 손익을 null로 둔다."},
        "account": {"first_snapshot": dict(zip(SNAPSHOT_HEADER, first)) if first else None,
                    "last_snapshot": dict(zip(SNAPSHOT_HEADER, last)) if last else None},
    }
    (out / "pnl_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "execution_report.md").write_text(execution_report(summary, trade_rows, fills, snapshots),
                                             encoding="utf-8")
    if demo_out is not None and events:      # written only when DEMO orders really exist for the day
        demo_out = Path(demo_out)
        demo_out.mkdir(parents=True, exist_ok=True)
        tag = lambda trade_id: ("order_path_verification" if str(trade_id).startswith("smoke-")  # noqa: E731
                                else "strategy")
        write_csv(demo_out / "demo_orders.csv", ["date", "execution_mode", "purpose", *ORDER_HEADER],
                  [[day, "DEMO", tag(row[1]), *row] for row in orders])
        write_csv(demo_out / "demo_fills.csv", ["date", "execution_mode", "purpose", *FILL_HEADER],
                  [[day, "DEMO", tag(row[1]), *row] for row in fills])
        write_csv(demo_out / "demo_trades.csv", ["date", "execution_mode", "purpose", *TRADE_HEADER],
                  [[day, "DEMO", tag(row[0]), *row] for row in trades])
        reconciliation = {
            "date": day, "generated_at": summary["generated_at"], "execution_mode": "DEMO",
            "strategy_trades": summary["demo_orders"]["strategy_trades"],
            "order_path_verification_trades": summary["demo_orders"]["order_path_smoke_trades"],
            "orders_sent": summary["demo_orders"]["orders_sent"], "orders_filled": summary["demo_orders"]["orders_filled"],
            "contracts_filled": summary["demo_orders"]["contracts_filled"],
            "round_trips_flat_verified": summary["demo_orders"]["round_trips_flat_verified"],
            "account": {"order_history_rows": summary["demo_orders"]["account_order_history_rows"],
                        "open_positions": summary["demo_orders"]["account_open_positions"],
                        "pending_orders": summary["demo_orders"]["account_pending_orders"],
                        "first_snapshot": summary["account"]["first_snapshot"],
                        "last_snapshot": summary["account"]["last_snapshot"]},
            "pnl": summary["pnl"],
            "reconciled": bool(summary["pnl"]["account_minus_computed_krw"] is not None
                               and abs(summary["pnl"]["account_minus_computed_krw"]) < 1.0
                               and summary["demo_orders"]["account_open_positions"] == 0
                               and summary["demo_orders"]["account_pending_orders"] == 0),
            "note": "주문 경로 검증 거래는 전략 기대수익의 표본이 아니다. 전략 신호에 의한 DEMO 거래와 구분해 집계한다."}
        (demo_out / "account_reconciliation.json").write_text(
            json.dumps(reconciliation, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def execution_report(summary, trades, fills, snapshots):
    """Plain facts from the files above. Nothing here is estimated or filled in by hand."""
    demo, pnl = summary["demo_orders"], summary["pnl"]
    money = lambda value: "확인 불가" if value is None else f"{value:,.0f}원"  # noqa: E731
    lines = [f"# 실행 보고 — {summary['date']}", "",
             f"생성 시각 {summary['generated_at']} · 선정 전략 `{summary['strategy_id']}` · live_mode `{summary['live_mode']}`", "",
             "## 1. 실시간 실행(SHADOW)", "",
             "| 실행 폴더 | 모드 | 신호 봉 | 후보 | NH 주문 | 가상 주문 | 종료 사유 |", "|---|---|---|---|---|---|---|"]
    for run in summary["runs"]:
        if run["finished"]:
            ended = run["pipeline_failure_reason"] or run["error"] or "정상 종료"
        elif run["seconds_since_last_write"] is not None and run["seconds_since_last_write"] < 120:
            ended = "진행 중"
        else:
            ended = "운영자 중단(요약 없음)"
        lines.append(f"| {run['run']} | {run['mode']} | {run['bars_with_signal']} | {run['candidates']} | "
                     f"{run['orders_sent']} | {run['simulated_orders']} | {ended} |")
    z = summary["z_score_range"]
    lines += ["", f"- 엔진이 받아들인 완료 분봉: {summary['live_bars']}개, Z-score가 계산된 봉: {summary['signal_rows']}개",
              f"- Z-score 범위: {'아직 없음(기준선 60봉 미충족)' if not z else f'{z[0]:+.3f} ~ {z[1]:+.3f}'}, "
              f"진입 구간(|Z| ≥ 2) 봉: {summary['entry_band_bars']}개",
              "- 엔진 이벤트 집계(시세 갱신 제외): " + ", ".join(
                  f"{key} {value}" for key, value in list(summary["engine_event_counts"].items())[:10]), "",
              "## 2. NH 국내 DEMO 주문", "",
              f"- 전략 신호에 의한 거래: **{demo['strategy_trades']}건**",
              f"- 주문 경로 검증(smoke) 거래: {demo['order_path_smoke_trades']}건",
              f"- 주문 {demo['orders_sent']}건, 전량 체결 주문 {demo['orders_filled']}건, 체결 계약 {demo['contracts_filled']}계약, "
              f"평탄 확인된 왕복 {demo['round_trips_flat_verified']}회, 복구 필요 {'예' if demo['recovery_required'] else '아니오'}",
              f"- 계좌 조회: 주문내역 {demo['account_order_history_rows']}행, 보유 {demo['account_open_positions']}, "
              f"미체결 {demo['account_pending_orders']}", ""]
    if fills:
        lines += ["| 체결시각(거래소) | 거래 ID | 종목 | 방향 | 구분 | 주문 | 체결 | 체결가 | 출처 |", "|---|---|---|---|---|---|---|---|---|"]
        for f in sorted(fills, key=lambda row: row[0] or ""):
            lines.append(f"| {f[0]} | {f[1]} | {f[3]} | {f[4]} | {f[5]} | {f[6]} | {f[7]} | {f[11]} | {f[13]} |")
        lines.append("")
    for trade in trades:
        lines.append(f"- 거래 `{trade['trade_id']}` ({trade['strategy_id']}): 상태 {trade['phase']}, 사유 {trade['exit_reason']}, "
                     f"평탄 {trade['flat_verified']}, 총손익 {money(trade['gross_pnl_krw'])}, "
                     f"수수료 {money(trade['fees_krw'])}, 순손익 {money(trade['net_pnl_krw'])}")
    lines += ["", "## 3. 손익 대사", "",
              f"- 체결가 기준 계산 순손익: {money(pnl['computed_net_pnl_krw'])} (수수료 {money(pnl['computed_fees_krw'])})",
              f"- 계좌 주문가능현금 변동(첫 조회 → 마지막 조회): {money(pnl['account_orderable_cash_change_krw'])}",
              f"- 계좌 수수료 항목: {money(pnl['account_fee_field_krw'])}",
              f"- 계좌 − 계산: {money(pnl['account_minus_computed_krw'])}",
              f"- {pnl['note']}", "", "## 4. 계좌 스냅샷", "",
              "| 시각 | 출처 | 보유 | 미체결 | 주문내역 | 주문가능현금 | 수수료 |", "|---|---|---|---|---|---|---|"]
    for row in snapshots:
        lines.append(f"| {row[0]} | {row[1]} | {row[3]} | {row[4]} | {row[5]} | {row[7]} | {row[9]} |")
    lines += ["", "주문번호는 해시로 가렸고 계좌번호·인증값은 기록하지 않았다. 가상 체결(SHADOW)은 2절 수치에 포함하지 않는다.", ""]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="실행 근거를 week04/results로 정리(읽기 전용)")
    parser.add_argument("--date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--runs", nargs="+", required=True, help="Opportunity Engine/results 아래 실행 폴더 glob")
    parser.add_argument("--out", default=str(RESULTS))
    parser.add_argument("--demo-out", help="demo_orders/fills/trades.csv와 account_reconciliation.json을 쓸 폴더")
    args = parser.parse_args(argv)
    summary = export(args.date, args.runs, args.out, args.demo_out)
    print(json.dumps({key: summary[key] for key in ("live_bars", "signal_rows", "factor_signal_rows",
                                                    "z_score_range", "entry_band_bars", "demo_orders", "pnl")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
