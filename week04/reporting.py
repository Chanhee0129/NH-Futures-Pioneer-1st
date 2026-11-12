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
    mode = {"paper": "SHADOW", "demo": "DEMO", "rehearsal": "BACKTEST"}.get(
        summary.get("pipeline_mode") or summary.get("execution_mode"), "SHADOW")
    seen, rows, counts = set(), [], {}
    for event in read_jsonl(run_dir / "events.jsonl"):
        status = event.get("status")
        if status and status != "quote_refreshed":
            key = f"{status}/{event.get('reason')}"
            counts[key] = counts.get(key, 0) + 1
        metrics = event.get("metrics")
        if not isinstance(metrics, dict):
            continue
        bar = (metrics.get("baseline") or {}).get("last_bar_end")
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

def export(day, patterns, out=RESULTS):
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
                     "finished": bool(summary)})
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
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="실행 근거를 week04/results로 정리(읽기 전용)")
    parser.add_argument("--date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--runs", nargs="+", required=True, help="Opportunity Engine/results 아래 실행 폴더 glob")
    parser.add_argument("--out", default=str(RESULTS))
    args = parser.parse_args(argv)
    summary = export(args.date, args.runs, args.out)
    print(json.dumps({key: summary[key] for key in ("live_bars", "signal_rows", "factor_signal_rows",
                                                    "z_score_range", "entry_band_bars", "demo_orders", "pnl")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
