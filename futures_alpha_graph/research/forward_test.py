"""Forward test of the frozen design on NEW read-only NH data (dates >= frozen forward_start).

  python -m futures_alpha_graph.research.forward_test --collect   # read-only chart-minute top-up, then evaluate
  python -m futures_alpha_graph.research.forward_test             # evaluate on data already on disk

Uses only configs/frozen_design.json: frozen factor expressions, network weights, configs, costs. Earlier history
is used only as indicator warm-up. Nothing is re-selected; no LLM is called; no order is sent.
"""
from __future__ import annotations

import argparse
from datetime import datetime

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest import engine
from futures_alpha_graph.factors import dsl
from futures_alpha_graph.research import pipeline as P
from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, KST, UTC, now_kst_iso, read_json, write_json

OUT = ARTIFACTS / "forward"


def collect_new(design: dict):
    from futures_alpha_graph.connectors.nh_readonly import NHReadOnly
    from futures_alpha_graph.data import collect
    targets = [t for t in read_json(ARTIFACTS / "data" / "minute_targets.json", [])
               if t["code"] in set(design["dataset"]["representatives"])]
    since = datetime.fromisoformat(design["forward_start"]).replace(tzinfo=KST).astimezone(UTC) - pd.Timedelta(days=3)
    log = {}
    collect.step_minutes(targets, since, log)
    return log


def evaluate(design: dict) -> dict:
    fstart = pd.Timestamp(design["forward_start"]).tz_localize(KST).tz_convert("UTC")
    ctx = P.build_context()
    rets, _ = P.returns_panel(ctx)
    costs = {k: engine.Costs.from_cfg(v) for k, v in design["research_config"]["costs"].items()}
    ev = dsl.Evaluator(ctx["frames"], ctx["index"])
    fwd_days = sorted({d for d in ctx["kdates"][ctx["window"]].unique() if pd.Timestamp(d) >= fstart.tz_convert(KST).tz_localize(None).normalize()})
    out = {"evaluated_at": now_kst_iso(), "forward_start": design["forward_start"], "forward_days": len(fwd_days),
           "design_sha256": design["design_sha256"], "strategies": []}
    if not fwd_days:
        out["note"] = "no forward data yet (needs trading days on/after the forward start)"
        return out
    bounds = P.period_bounds(fwd_days)
    fac = {f["factor_id"]: f for f in design["relation_book"]["factors"]}
    for s in design["relation_book"]["frozen_strategies"]:
        f = fac[s["factor_id"]]
        spec = {"factor_id": f["factor_id"], "target": f["target"], "expected_direction": s["config"]["direction"],
                "kind": f.get("kind"), "neighbours": f.get("neighbours"), "factor_calculation": f.get("expr")}
        if f.get("kind") == "NETWORK":
            w = f["network_weights_train"]
            vals = sum(rets[n].fillna(0).rolling(3).sum() * wt for n, wt in w.items())
        else:
            vals = ev.eval(dsl.parse(f["expr"]))
        legs = P.make_legs(ctx, spec)
        c = s["config"]
        cfg = engine.Config(horizon=c["horizon_bars"], threshold=c["threshold_z"], direction=int(c["direction"]),
                            window=tuple(design["research_config"]["trade_window_kst"]),
                            z_lookback=design["research_config"]["zscore_lookback_bars"])
        row = {"strategy_id": s["strategy_id"], "factor_id": f["factor_id"], "group": s["group"]}
        for ck in ("base", "stressed"):
            tr = engine.run(vals, legs, cfg, costs[ck]).trades
            row[ck] = P.period_metrics(P.slice_trades(tr, bounds), fwd_days)
        out["strategies"].append(row)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", action="store_true")
    a = ap.parse_args(argv)
    design = read_json(CONFIGS / "frozen_design.json")
    if not design:
        raise SystemExit("run python -m futures_alpha_graph.research.freeze first")
    if a.collect:
        collect_new(design)
    res = evaluate(design)
    write_json(OUT / "forward_report.json", res)
    print({k: res[k] for k in ("forward_start", "forward_days")}, res.get("note", ""))


if __name__ == "__main__":
    main()
