"""Instrument-pair selection from NH evidence. No orders, no network: reads the
compare-stocks report (public master + price + daily chart responses), the stored
minute bars, an account-check report and live quote observations.

    python -X utf8 -m week04.research.instruments --report <stock_comparison_report.json> \
        --account <account report.json> --observations <observations.jsonl> [...]
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import numpy as np

from . import backtest as bt, data, factor_dsl as dsl
from .pipeline import PAIRS, RESULTS

KST = timezone(timedelta(hours=9))


def daily_fit(report, a_symbol, b_symbol, window=20):
    rows = report.get("raw_daily_rows", {})
    a = {r["date"]: float(r["close"]) for r in rows.get(a_symbol, []) if r["volume"] > 0}
    b = {r["date"]: float(r["close"]) for r in rows.get(b_symbol, []) if r["volume"] > 0}
    days = sorted(set(a) & set(b))[-(window + 1):]
    if len(days) < 11:
        return {"ready": False, "samples": max(0, len(days) - 1)}
    ra = np.diff(np.log([a[d] for d in days]))
    rb = np.diff(np.log([b[d] for d in days]))
    xc, yc = rb - rb.mean(), ra - ra.mean()
    beta = float(xc @ yc / (xc @ xc))
    return {"ready": True, "beta": beta, "r_squared": float((xc @ yc) ** 2 / ((xc @ xc) * (yc @ yc))),
            "samples": int(len(ra)), "first": days[0], "last": days[-1]}


def quote_statistics(paths, symbols):
    """Median quoted spread (in price units) per symbol from live PairSnapshot records."""
    widths = {symbol: [] for symbol in symbols}
    for path in paths:
        try:
            with Path(path).open(encoding="utf-8") as stream:
                for line in stream:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    for key in ("naver", "index"):
                        leg = row.get(key) or {}
                        if leg.get("symbol") in widths and leg.get("bid") and leg.get("ask"):
                            widths[leg["symbol"]].append((leg["ask"] - leg["bid"], leg["bid"]))
        except OSError:
            continue
    out = {}
    for symbol, values in widths.items():
        if values:
            width = np.array([v[0] for v in values])
            mid = np.array([v[1] for v in values]) + width / 2
            out[symbol] = {"samples": int(len(width)), "median_width": float(np.median(width)),
                           "p90_width": float(np.quantile(width, 0.9)),
                           "median_width_bps": float(np.median(width / mid) * 1e4)}
    return out


def intraday_profile(pair, a_price, b_price):
    panel, meta = data.build_panel(pair["symbols"])
    usable = [m for m in meta if m.get("status") == "ok" and m.get("beta") is not None]
    if not usable:
        return {"sessions": 0}
    days = [m["date"] for m in usable]
    frame = panel[panel["date"].isin(days)]
    sigma = dsl.evaluate(dsl.parse("rolling_std(spread, 60)"), frame)
    z = dsl.evaluate(dsl.parse("rolling_zscore(spread, 60)"), frame)
    leg_a = bt.stress(pair["leg_a"], tick_bps=bt.krx_stock_futures_tick(a_price) / a_price * 1e4)
    extra = pair.get("settings", {})
    leg_b, settings = pair["leg_b"], bt.Settings(slippage_ticks=0.5, **extra)
    betas = np.array([m["beta"] for m in usable])
    beta = float(betas[-1])
    sizing = bt.choose_quantities(beta, a_price, b_price, leg_a, leg_b, settings)
    out = {"sessions": len(days), "first_session": days[0], "last_session": days[-1],
           "prior_beta_last": beta, "prior_beta_std": float(betas.std()), "prior_beta_min": float(betas.min()),
           "prior_beta_max": float(betas.max()),
           "spread_sigma60_bps_median": float(sigma.median() * 1e4),
           "spread_sigma60_bps_p90": float(sigma.quantile(0.9) * 1e4),
           "entry_band_bar_share": float(((z.abs() >= 2.0) & (z.abs() < 3.5)).mean()),
           "stale_bar_share": float(frame["stale"].mean()), "integer_hedge": sizing}
    lagged = frame.groupby("date", sort=False)["spread"].shift(1)
    change = frame["spread"] - lagged
    centered = lagged - lagged.groupby(frame["date"]).transform("mean")
    valid = change.notna() & centered.notna()
    slope = float(np.polyfit(centered[valid], change[valid], 1)[0]) if valid.sum() > 200 else np.nan
    out["ar1_reversion_per_bar"] = None if not np.isfinite(slope) else -slope
    out["half_life_bars"] = None if not (np.isfinite(slope) and -1 < slope < 0) else float(np.log(0.5) / np.log(1 + slope))
    if sizing:
        cost = bt.round_trip_cost(sizing["qa"], sizing["qb"], a_price, b_price, leg_a, leg_b, settings)
        notional_a = sizing["qa"] * leg_a.multiplier * a_price
        required = cost["total"] * settings.cost_buffer / notional_a
        typical = 1.5 * out["spread_sigma60_bps_median"] / 1e4      # (|Z|=2 -> 0.5) * sigma
        out.update(round_trip_cost_krw=cost, round_trip_cost_bps_of_leg_a=cost["total"] / notional_a * 1e4,
                   required_move_bps_for_cost_gate=required * 1e4,
                   typical_reversion_bps_at_z2=typical * 1e4,
                   opportunity_to_cost_ratio=typical / required,
                   share_of_bars_passing_cost_gate=float((((z.abs() - 0.5) * sigma > required)
                                                          & (z.abs() >= 2.0) & (z.abs() < 3.5)).mean()))
        for label, slip, gate in (("gate_on_base", 0.5, True), ("gate_off_base", 0.5, False),
                                  ("gate_off_frictionless", None, False)):
            if slip is None:
                la = bt.Leg("A", leg_a.multiplier, 0.0, leg_a.max_contracts, tick_size=1e-9, spread_ticks=0.0)
                lb = bt.Leg("B", leg_b.multiplier, 0.0, leg_b.max_contracts, tick_size=1e-9, spread_ticks=0.0)
                st = bt.Settings(slippage_ticks=0.0, cost_gate=False, **extra)
            else:
                la, lb, st = leg_a, leg_b, bt.Settings(slippage_ticks=slip, cost_gate=gate, **extra)
            summary = bt.summarize(bt.simulate(panel, bt.BaselineZ(), la, lb, st, days=days), days, st)
            out[f"baseline_{label}"] = {k: summary[k] for k in ("trades", "net_pnl", "win_rate", "expectancy")}
    return out


def select(report, account, observation_paths):
    quotes = report["quotes"]
    by_name = {q["name"]: q for q in quotes.values()}
    price = lambda name: by_name[name]["last_price"]  # noqa: E731
    symbol = lambda name: by_name[name]["symbol"]  # noqa: E731
    orderable = {(row["symbol"], row["side"]): row["quantity"] for row in (account or {}).get("orderable", [])}
    live = quote_statistics(observation_paths, [q["symbol"] for q in quotes.values()])
    candidates = {}
    for key, a_name, b_name in (("samsung_hynix", "삼성전자", "SK하이닉스"), ("samsung_mini", "삼성전자", "미니코스피200"),
                                ("hynix_mini", "SK하이닉스", "미니코스피200")):
        pair = PAIRS[key]
        profile = intraday_profile(pair, price(a_name), price(b_name))
        candidates[key] = {
            "description": pair["description"],
            "legs": [{"name": n, "symbol": symbol(n), "contract_month": by_name[n]["contract_month"],
                      "expiry_date": by_name[n]["expiry_date"], "multiplier": by_name[n]["multiplier"],
                      "last_price": price(n), "bid_ask_spread_bps_snapshot": by_name[n]["bid_ask_spread_bps"],
                      "volume_today_at_check": by_name[n]["volume"], "open_interest": by_name[n]["open_interest"],
                      "identity_verified_by_price_response": by_name[n]["identity_verified"],
                      "demo_orderable_quantity": {side: orderable.get((symbol(n), side)) for side in ("BUY", "SELL")},
                      "live_quote_width": live.get(symbol(n))} for n in (a_name, b_name)],
            "daily_relationship_20d": daily_fit(report, symbol(a_name), symbol(b_name)),
            "intraday": profile,
            "engine_reuse": {"samsung_mini": "기존 엔진·주문 경로 그대로 사용(2026-11-11 동일 구조로 DEMO 4건 체결 실증)",
                             "samsung_hynix": "주식선물–주식선물 조합은 엔진 설정으로 표현 가능하나 DEMO 주문 경로 미검증",
                             "hynix_mini": "엔진의 prepare-stock --stock hynix로 설정 가능. 단 지수 3계약·총명목 한도 변경 필요"}[key],
            "tradable_under_current_limits": "requires_limit_change" not in pair,
            "requires_limit_change": pair.get("requires_limit_change"),
        }
    current = bt.choose_quantities(
        candidates["hynix_mini"]["intraday"].get("prior_beta_last", float("nan")),
        price("SK하이닉스"), price("미니코스피200"),
        PAIRS["hynix_mini"]["leg_a"], PAIRS["samsung_mini"]["leg_b"], bt.Settings())
    candidates["hynix_mini"]["integer_hedge_under_current_limits"] = current
    rejected = {"hynix_mini": {
        "reason": ("현재 한도(미니 1계약·총명목 1억원·헤지 오차 5%)에서는 정수 계약 조합이 없어 주문 불가. "
                   "비용 대비 기회는 가장 크지만 한도 변경은 사용자 승인·설정 기록이 필요하므로 오늘 거래 대상에서 제외")
        if current is None else "feasible"}}

    def score(key):
        profile = candidates[key]["intraday"]
        return (candidates[key]["tradable_under_current_limits"] and profile.get("integer_hedge") is not None,
                profile.get("opportunity_to_cost_ratio") or 0.0)

    ranked = sorted(candidates, key=score, reverse=True)
    best = ranked[0]
    ratios = {key: candidates[key]["intraday"].get("opportunity_to_cost_ratio") for key in candidates}
    # Execution reuse breaks near-ties: an unverified order path is a real cost on the first trading day.
    if (best != "samsung_mini" and ratios.get("samsung_mini") and ratios.get(best)
            and ratios[best] < 1.25 * ratios["samsung_mini"]):
        best = "samsung_mini"
    return {
        "selected_at": datetime.now(KST).isoformat(),
        "source": {"contracts": "NH public master stk_fut_opt.mst + /domestic/price + /domestic/price-all-futures(prd 05)",
                   "daily": "NH /domestic/chart-daily (same contract month, no roll)",
                   "intraday": "NH /domestic/chart-minute 1-minute bars (week04/data/research/minute_bars)",
                   "account": "NH DEMO orderable-quantity / deposit (read-only)"},
        "criteria": ["both legs orderable in NH domestic DEMO", "valid contract month", "quote width and volume",
                     "stability of the price relationship", "integer hedge within limits",
                     "cost-adjusted opportunity (typical reversion / cost-gate requirement)", "execution engine reuse"],
        "selected_pair": best, "selected_legs": candidates[best]["legs"],
        "decision_basis": {"opportunity_to_cost_ratio": ratios,
                           "note": "변동성이 아니라 비용 차감 기대손익(비용 게이트 통과 가능성)과 체결 가능성으로 결정"},
        "candidates": candidates, "rejected": rejected,
        "limits_used": {"max_gross_notional": 100_000_000, "max_hedge_error": 0.05,
                        "cost": "오늘 호가단위, 호가폭 교차 + 체결당 0.5틱 슬리피지 + 수수료, 비용 버퍼 1.5"},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="거래 상품쌍 선정 근거 계산(주문 없음)")
    parser.add_argument("--report", required=True, help="compare-stocks의 stock_comparison_report.json")
    parser.add_argument("--account", help="check-account의 report.json")
    parser.add_argument("--observations", nargs="*", default=[], help="실시간 observations.jsonl 경로들")
    parser.add_argument("--out", default=str(RESULTS / "instrument_selection.json"))
    args = parser.parse_args(argv)
    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    account = json.loads(Path(args.account).read_text(encoding="utf-8")) if args.account else None
    result = select(report, account, args.observations)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps({"selected_pair": result["selected_pair"], **result["decision_basis"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
