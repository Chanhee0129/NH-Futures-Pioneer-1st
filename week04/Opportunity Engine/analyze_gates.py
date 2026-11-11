"""저장된 실행 원장만 읽어 진입 구간 도달 봉의 게이트 탈락 원인을 분해한다. 통신·주문 없음.

입력: approved_pipeline_* 실행 폴더(events.jsonl, observations.jsonl, warmup_history.jsonl,
runtime_config.json). 엔진과 같은 식으로 기준 통계·사이징·비용을 다시 계산해 원장의 값과
대조하고, 봉 종가 기준 Z와 실행 호가 기준 Z의 차이를 베타 치환·가격 기준·시각 지연으로 나눈다.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from opportunity.io import read_json
from opportunity.models import EngineConfig, PairSnapshot, parse_time
from opportunity.sizing import choose_quantities
from opportunity.statistics import describe, spread_value

GATES = ("executable_signal_not_valid", "cost_exceeds_opportunity")


def _rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def _bars(directory):
    """엔진 이력과 같은 순서: 초기 적재봉 → 실시간 완료봉(각 bar_end의 첫 snapshot)."""
    rows = [PairSnapshot.from_dict(r) for r in _rows(directory / "warmup_history.jsonl")]
    seen = {r.naver.bar_end for r in rows}
    for raw in _rows(directory / "observations.jsonl"):
        row = PairSnapshot.from_dict(raw)
        if row.naver.bar_end not in seen:
            seen.add(row.naver.bar_end)
            rows.append(row)
    rows.sort(key=lambda r: r.naver.bar_end)
    return rows


def _stats(history, beta, ref_a, ref_b):
    values = [spread_value(s.naver.close, s.index.close, beta, ref_a, ref_b) for s in history]
    return describe(values)


def _cost(config, row, na, ni):
    a, b = row.naver, row.index
    an, bi = na * config.naver.multiplier, ni * config.index.multiplier
    spread_cost = an * (a.ask - a.bid) + bi * (b.ask - b.bid)
    stock_tick = max(config.stock.tick_at(a.bid), config.stock.tick_at(a.ask))
    index_tick = max(config.index.tick_at(b.bid), config.index.tick_at(b.ask))
    slippage = 2 * config.slippage_ticks * (an * stock_tick + bi * index_tick)
    fees = 2 * (na * config.stock.fee_at(a.ask) + ni * config.index.fee_at(b.ask))
    return {"bid_ask": spread_cost, "slippage": slippage, "fees": fees, "total": spread_cost + slippage + fees,
            "stock_tick": stock_tick, "index_tick": index_tick, "stock_spread": a.ask - a.bid, "index_spread": b.ask - b.bid,
            "stock_fee_per_contract": config.stock.fee_at(a.ask), "index_fee_per_contract": config.index.fee_at(b.ask),
            "stock_notional": an * a.ask, "index_notional": bi * b.ask}


def analyze(directory, config=None):
    directory = Path(directory)
    config = config or EngineConfig.from_dict(read_json(directory / "runtime_config.json"))
    beta = config.beta_calibration["fit"]["beta"]
    bars = _bars(directory)
    events = [e for e in _rows(directory / "events.jsonl") if e.get("reason") in GATES]
    index = {row.naver.bar_end: i for i, row in enumerate(bars)}
    cases = []
    for event in events:
        now = parse_time(event["observed_at"])
        bar_end = parse_time(event["metrics"]["baseline"]["last_bar_end"])  # 기준 통계의 마지막 봉 = 직전 봉
        position = index[bar_end] + 1
        row = bars[position]
        history = bars[position - config.baseline_window:position]
        reference = history[0]
        ref_a, ref_b = reference.naver.close, reference.index.close
        mean_m, std_m = _stats(history, beta, ref_a, ref_b)
        z_bar = (spread_value(row.naver.close, row.index.close, beta, ref_a, ref_b) - mean_m) / std_m
        a, b = row.naver, row.index
        ma, mb = (a.bid + a.ask) / 2, (b.bid + b.ask) / 2
        sizing = choose_quantities(config, beta, ref_a, ref_b, a.ask, b.ask)
        eff = sizing["effective_beta"]
        mean_e, std_e = _stats(history, eff, ref_a, ref_b)
        z_exec = (spread_value(ma, mb, eff, ref_a, ref_b) - mean_e) / std_e
        z_close_eff = (spread_value(a.close, b.close, eff, ref_a, ref_b) - mean_e) / std_e
        z_mid_model = (spread_value(ma, mb, beta, ref_a, ref_b) - mean_m) / std_m
        z_last = None
        na, ni = sizing["naver_quantity"], sizing["index_quantity"]
        cost = _cost(config, row, na, ni)
        sign = 1 if z_exec > 0 else -1
        coefficient = na * config.naver.multiplier * ref_a
        target = coefficient * (mean_e + sign * config.exit_z * std_e + (1 - eff))
        cash = na * config.naver.multiplier * ma - ni * config.index.multiplier * mb
        expected_gross = (cash - target) * sign
        recorded = event.get("trade_check", {})
        cases.append({
            "observed_at": event["observed_at"], "bar_end": row.naver.bar_end.isoformat(),
            "gate": event["reason"],
            "ledger": {"z_bar": event["metrics"]["z_score"], "z_exec": recorded.get("z_score"),
                       "round_trip_cost": recorded.get("round_trip_cost"),
                       "cost_components": recorded.get("cost_components"),
                       "gross_if_target": recorded.get("gross_profit_if_target_reached")},
            "recomputed": {"z_bar": z_bar, "z_exec_mid_effective_beta": z_exec,
                           "z_close_effective_beta": z_close_eff, "z_mid_model_beta": z_mid_model,
                           "beta_model": beta, "beta_effective": eff, "hedge_error": sizing["hedge_error"],
                           "baseline_model": {"mean": mean_m, "std": std_m},
                           "baseline_effective": {"mean": mean_e, "std": std_e},
                           "reference": {"bar_end": reference.naver.bar_end.isoformat(), "stock": ref_a, "index": ref_b},
                           "sizing": {"stock": na, "index": ni, "gross_notional": sizing["gross_notional"]},
                           "cost": cost, "expected_gross_if_target": expected_gross,
                           "cost_times_buffer": cost["total"] * config.cost_buffer,
                           "passes_cost_gate": expected_gross > cost["total"] * config.cost_buffer},
            "decomposition": {"beta_substitution": z_close_eff - z_bar,
                              "price_basis_close_to_mid": z_exec - z_close_eff,
                              "total_gap": z_exec - z_bar},
            "quotes": {"stock": {"close": a.close, "bid": a.bid, "ask": a.ask, "mid": ma, "bid_qty": a.bid_qty, "ask_qty": a.ask_qty,
                                 "quote_time": a.quote_time.isoformat(), "quote_age_s": (now - a.quote_time).total_seconds(),
                                 "close_minus_mid_ticks": (a.close - ma) / cost["stock_tick"]},
                       "index": {"close": b.close, "bid": b.bid, "ask": b.ask, "mid": mb, "bid_qty": b.bid_qty, "ask_qty": b.ask_qty,
                                 "quote_time": b.quote_time.isoformat(), "quote_age_s": (now - b.quote_time).total_seconds(),
                                 "close_minus_mid_ticks": (b.close - mb) / cost["index_tick"]},
                       "evaluation_delay_after_bar_end_s": (now - row.naver.bar_end).total_seconds()},
        })
    return {"directory": str(directory), "beta": beta, "cases": cases,
            "config": {k: getattr(config, k) for k in ("entry_z", "exit_z", "stop_z", "slippage_ticks", "cost_buffer",
                                                         "max_hedge_error", "max_gross_notional", "baseline_window")}}


def main(argv=None):
    parser = argparse.ArgumentParser(description="진입 구간 도달 봉의 게이트 탈락 분해. 통신·주문 없음")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    result = analyze(args.input)
    text = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
