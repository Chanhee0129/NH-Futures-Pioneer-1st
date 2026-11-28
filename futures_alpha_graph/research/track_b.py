"""Track B — intraday graph-guided factor trading (Phase 2 v2 results) : verification, liquidity re-costing and the
pre-registered low-turnover variant B-LT v1. Exploratory; v2 artifacts and the forward protocol are not modified.

  python -m futures_alpha_graph.research.track_b
"""
from __future__ import annotations

import glob
import json
import os
import time
from pathlib import Path

os.environ.setdefault("FAG_RESEARCH_CONFIG", "research_v2.json")

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest import engine
from futures_alpha_graph.data import nh_bars
from futures_alpha_graph.data.integrity import liquidity_ticks
from futures_alpha_graph.factors import dsl
from futures_alpha_graph.research import pipeline as P
from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso, read_json, write_json

OUT = ARTIFACTS / "track_b"


def bar_volume_lookup():
    cache = {}

    def vol(contract: str, t: pd.Timestamp) -> float:
        if contract not in cache:
            d = nh_bars.load_bars("min5", contract)
            cache[contract] = d.drop_duplicates("start_utc").set_index("start_utc")["volume"] if d is not None else pd.Series(dtype=float)
        s = cache[contract]
        return float(s.get(t, np.nan))
    return vol


def recost_v2(products) -> dict:
    """Re-price every stored v2 trade (selected config) with liquidity-tier ticks (C3L) using the leg's own bar volume
    at entry and exit. Signals, sizes and fills are unchanged."""
    vol = bar_volume_lookup()
    reg = {f["factor_id"]: f for f in read_json(ARTIFACTS / "factors" / "registry.json", [])}
    rows = []
    for fp in glob.glob(str(ARTIFACTS / "backtest" / "trades" / "*.json")):
        fid = Path(fp).stem.replace("_to_", ">")
        f = reg.get(fid, {})
        for t in read_json(Path(fp)):
            et, xt = pd.Timestamp(t["entry_time"]), pd.Timestamp(t["exit_time"])
            c3, c3l, ticks_e, ticks_x = 0.0, 0.0, [], []
            for leg in t["legs"]:
                base_code = leg["code"].replace("_M2", "")
                p = products[base_code]
                tv = p["tick_value_quote"] * leg.get("usd_rate", 1.0)
                te, tx = liquidity_ticks(vol(leg["contract"], et)), liquidity_ticks(vol(leg["contract"], xt))
                ticks_e.append(te)
                ticks_x.append(tx)
                c3 += leg["qty"] * (2 * 2.5 + 2 * 1.0 * tv)
                c3l += leg["qty"] * (2 * 2.5 + (te + tx) * tv)
            rows.append({"factor_id": fid, "group": f.get("group"), "book": "PAIR" if len(t["legs"]) > 1 else "SINGLE",
                         "period": t.get("period"), "gross": t["gross"], "cost_C3": c3, "cost_C3L": c3l,
                         "net_C3": t["gross"] - c3, "net_C3L": t["gross"] - c3l,
                         "mean_ticks_per_side": float(np.mean(ticks_e + ticks_x)), "month": str(et.tz_convert("Asia/Seoul").strftime("%Y-%m")),
                         "state": f.get("state")})
    df = pd.DataFrame(rows)
    agg = (df.groupby(["group", "book", "period"])[["gross", "cost_C3", "cost_C3L", "net_C3", "net_C3L"]].sum()
           .round(0).reset_index().to_dict(orient="records"))
    by_month = df.groupby("month")["mean_ticks_per_side"].mean().round(2).to_dict()
    per_factor = (df.groupby(["factor_id", "period"])[["gross", "net_C3", "net_C3L"]].sum().round(0).reset_index()
                  .to_dict(orient="records"))
    return {"n_trades": int(len(df)), "by_group_book_period": agg, "mean_ticks_per_side_by_month": by_month,
            "per_factor": per_factor,
            "note": "C3 = $2.5/contract/side + 1 tick per side (v2 base); C3L = $2.5 + liquidity-tier ticks (1/2/3 for bar "
                    "volume >=50 / 10-49 / <10). Only trades of each factor's v2-selected configuration are stored."}


def run_lowturn(signal, legs, cfg, hedge, extra_thr=0.5, ticks_mode="C3L", vol=None) -> pd.DataFrame:
    """B-LT v1: enter only when |z| >= threshold + extra_thr; at each scheduled exit, if |z| on the last completed
    bar is still >= threshold in the same direction, extend by another horizon (no exit/re-entry); exit at window end."""
    idx = signal.index
    z = engine.rolling_z(signal, cfg.z_lookback).to_numpy()
    in_win = engine.window_mask(idx, cfg.window)
    runs = np.flatnonzero(np.diff(np.r_[0, in_win.astype(int), 0]))
    last_in_run = np.full(len(idx), -1)
    for s_, e_ in zip(runs[::2], runs[1::2] - 1):
        last_in_run[s_:e_ + 1] = e_
    opn = [l.open.reindex(idx) for l in legs]
    cls = [l.close.reindex(idx) for l in legs]
    sym = [l.symbol.reindex(idx) for l in legs]
    trades, i, n = [], 0, len(idx)
    while i < n - 1:
        if not in_win[i] or not np.isfinite(z[i]) or abs(z[i]) < cfg.threshold + extra_thr:
            i += 1
            continue
        e, end = i + 1, last_in_run[i]
        if end < 0 or e > end:
            i += 1
            continue
        side = int(np.sign(z[i]) * cfg.direction)
        x = min(e + cfg.horizon, end)
        while x < end and np.isfinite(z[x - 1]) and abs(z[x - 1]) >= cfg.threshold and int(np.sign(z[x - 1]) * cfg.direction) == side:
            x = min(x + cfg.horizon, end)
        at_close = x == end
        ok = all(np.isfinite(opn[k].iat[e]) and np.isfinite(cls[k].iat[x] if at_close else opn[k].iat[x])
                 and sym[k].iat[e] == sym[k].iat[x] for k in range(len(legs)))
        if not ok:
            i += 1
            continue
        if len(legs) == 1:
            qty = [1]
        else:
            va = opn[0].iat[e] * legs[0].mult * legs[0].usd_rate(idx[e])
            vb = opn[1].iat[e] * legs[1].mult * legs[1].usd_rate(idx[e])
            q = engine.pair_quantities(float(hedge.iat[i]), va, vb, 5)
            if q is None:
                i += 1
                continue
            qty = list(q)
        gross = c3 = c3l = 0.0
        for k, leg in enumerate(legs):
            s_k = side if k == 0 else -side
            pe = float(opn[k].iat[e])
            px = float(cls[k].iat[x] if at_close else opn[k].iat[x])
            fx = leg.usd_rate(idx[x])
            gross += (px - pe) * leg.mult * qty[k] * s_k * fx
            tv = leg.tick_value * fx
            c3 += qty[k] * (2 * 2.5 + 2 * tv)
            te = liquidity_ticks(vol(sym[k].iat[e], idx[e])) if vol else 1.0
            tx = liquidity_ticks(vol(sym[k].iat[x], idx[x])) if vol else 1.0
            c3l += qty[k] * (2 * 2.5 + (te + tx) * tv)
        trades.append({"entry_time": idx[e], "exit_time": idx[x], "side": side, "gross": gross, "net_C3": gross - c3,
                       "net_C3L": gross - c3l, "hold_min": (idx[x] - idx[e]).total_seconds() / 60 + (5 if at_close else 0)})
        i = x if x > i else i + 1
    return pd.DataFrame(trades)


def lowturn_all() -> dict:
    ctx = P.build_context()
    rets, _ = P.returns_panel(ctx)
    ev = dsl.Evaluator(ctx["frames"], ctx["index"])
    vol = bar_volume_lookup()
    bounds = {k: P.period_bounds(v) for k, v in ctx["days"].items()}
    reg = read_json(ARTIFACTS / "factors" / "registry.json", [])
    out = []
    for f in reg:
        if not f.get("selected_config") or (f.get("static") or {}).get("state") != "STATIC_PASSED":
            continue
        try:
            vals, _ = P.factor_values(ctx, ev, rets, f)
        except Exception as e:      # data-limited factors are recorded, not hidden
            out.append({"factor_id": f["factor_id"], "group": f["group"], "error": str(e)[:120]})
            continue
        legs = P.make_legs(ctx, f)
        hedge = None
        if f["target"]["type"] == "pair":
            a, b = f["target"]["long_leg"], f["target"]["short_leg"]
            x_, y_ = rets[b], rets[a]
            mp = 144
            cov = (x_ * y_).rolling(288, min_periods=mp).mean() - x_.rolling(288, min_periods=mp).mean() * y_.rolling(288, min_periods=mp).mean()
            var = (x_ * x_).rolling(288, min_periods=mp).mean() - x_.rolling(288, min_periods=mp).mean() ** 2
            hedge = (cov / var.where(var > 1e-18)).ffill()
        sc = f["selected_config"]
        cfg = engine.Config(horizon=sc["horizon_bars"], threshold=sc["threshold_z"], direction=int(sc["direction"]),
                            window=tuple(P.CFG["trade_window_kst"]), z_lookback=P.CFG["zscore_lookback_bars"])
        tr = run_lowturn(vals, legs, cfg, hedge, vol=vol)
        rec = {"factor_id": f["factor_id"], "group": f["group"], "book": "PAIR" if f["target"]["type"] == "pair" else "SINGLE",
               "v2_state": f["state"], "config": sc}
        for per in ("train", "validation", "oos"):
            t = P.slice_trades(tr, bounds[per]) if len(tr) else tr
            rec[per] = {"n": int(len(t)), "gross": float(t["gross"].sum()) if len(t) else 0.0,
                        "net_C3": float(t["net_C3"].sum()) if len(t) else 0.0,
                        "net_C3L": float(t["net_C3L"].sum()) if len(t) else 0.0,
                        "avg_hold_min": float(t["hold_min"].mean()) if len(t) else None}
            v2p = (f.get(per if per != "oos" else "oos") or {}).get("base") or {}
            rec[per]["v2_n"] = v2p.get("n_trades")
            rec[per]["v2_net"] = v2p.get("net_pnl")
        out.append(rec)
    return {"factors": out}


def main():
    t0 = time.time()
    products = {p["code"]: p for p in read_json(ARTIFACTS / "universe" / "products.json") if p["market"] == "overseas"}
    s = read_json(ARTIFACTS / "backtest" / "experiment_summary.json", {})
    verify = {"run_version": s.get("run_version"), "run_type": s.get("run_type"),
              "groups": {g: {k: x[k] for k in ("by_state", "validation_pass", "oos_pass", "n_trials")} for g, x in s.get("groups", {}).items()}}
    rc = recost_v2(products)
    lt = lowturn_all()
    agg = {}
    for r in lt["factors"]:
        if "error" in r:
            continue
        key = f"{r['group']}|{r['book']}"
        a = agg.setdefault(key, {"factors": 0, **{f"{p}_{m}": 0.0 for p in ("train", "validation", "oos") for m in ("n", "gross", "net_C3", "net_C3L", "v2_net")}})
        a["factors"] += 1
        for p in ("train", "validation", "oos"):
            for m in ("n", "gross", "net_C3", "net_C3L"):
                a[f"{p}_{m}"] += r[p][m]
            a[f"{p}_v2_net"] += r[p]["v2_net"] or 0.0
    out = {"generated_at": now_kst_iso(), "runtime_s": round(time.time() - t0, 1), "verify_v2": verify,
           "recost_v2": rc, "lowturn": {"rules": "B-LT v1 (configs/overnight_tracks.json)", "by_group_book": agg,
                                        "factors": lt["factors"]},
           "labels": {"train/validation": "v2 development periods", "oos": "RETROSPECTIVE (opened holdout)"},
           "llm_calls": 0, "nh_calls": 0}
    write_json(OUT / "summary.json", out)
    print(out["runtime_s"], json.dumps(agg, indent=0)[:2500])
    print("ticks by month", rc["mean_ticks_per_side_by_month"])


if __name__ == "__main__":
    main()
