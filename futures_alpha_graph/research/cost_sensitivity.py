"""Transaction-cost sensitivity audit (RETROSPECTIVE; factors, signals, configs and selection are NOT changed).

Cost conditions
  C0   no costs (next-bar-open fills)
  C1a  0.025% of traded notional PER SIDE (paper P01 rate, one-way reading)
  C1b  0.025% PER ROUND TRIP = 0.0125% per side (round-trip reading); P01 does not state which applies
  C2   NH per-contract commission only (2.5 USD/side assumption; observed NH DEMO micro fee was 2 USD/side)
  C3   commission + 0.5 tick half spread + 0.5 tick slippage per side (= v1/v2 base)
  C4   adverse stress: 3.75 USD/side + 0.5 + 1.5 ticks per side and adverse fills (= v2 stressed)
Intraday Graph track: every v2 factor that was backtested, at its v2-selected config.
Daily Paper track: v1 factor set (valid factors), decile LS / LO and multi-factor portfolios with polarity fixed at
its C3 values, so only the cost model differs. Costs are charged on position CHANGES (turnover).

  FAG_NO_LLM=1 FAG_RESEARCH_CONFIG=research_v2.json python -m futures_alpha_graph.research.cost_sensitivity
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest import engine
from futures_alpha_graph.backtest import portfolio as pf
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

COND = {
    "C0": dict(commission=0.0, slippage_ticks=0.0, half_spread_ticks=0.0, fill="next_bar_open"),
    "C1a": dict(commission=0.0, slippage_ticks=0.0, half_spread_ticks=0.0, fill="next_bar_open", pct_notional_per_side=0.00025),
    "C1b": dict(commission=0.0, slippage_ticks=0.0, half_spread_ticks=0.0, fill="next_bar_open", pct_notional_per_side=0.000125),
    "C2": dict(commission=2.5, slippage_ticks=0.0, half_spread_ticks=0.0, fill="next_bar_open"),
    "C3": dict(commission=2.5, slippage_ticks=0.5, half_spread_ticks=0.5, fill="next_bar_open"),
    "C4": dict(commission=3.75, slippage_ticks=1.5, half_spread_ticks=0.5, fill="adverse"),
}
PERIODS = ("train", "validation", "oos")


# =========================================================================================== intraday graph track
def intraday():
    from futures_alpha_graph.factors import dsl
    from futures_alpha_graph.research import pipeline as P
    reg = read_json(ARTIFACTS / "factors" / "registry.json", [])
    ctx = P.build_context()
    ev = dsl.Evaluator(ctx["frames"], ctx["index"])
    rets = pd.DataFrame({c: ev.field(c, "ret") for c in ctx["frames"]})
    bounds = {k: P.period_bounds(v) for k, v in ctx["days"].items()}
    cap = P.CFG["capital_usd_per_strategy"]
    per_factor = {}
    for f in reg:
        sc = f.get("selected_config")
        if not sc:
            continue
        if f.get("kind") == "NETWORK":
            w = (f.get("static") or {}).get("parsed_info", {}).get("network_weights_train") or {}
            vals = sum(rets[n].fillna(0).rolling(f.get("k", 3)).sum() * wt for n, wt in w.items())
        else:
            vals = ev.eval(dsl.parse(f["factor_calculation"]))
        legs = P.make_legs(ctx, f)
        hedge = None
        if f["target"]["type"] == "pair":
            a, b = f["target"]["long_leg"], f["target"]["short_leg"]
            x, y = rets[b], rets[a]
            m = lambda s: s.rolling(288, min_periods=144).mean()
            hedge = ((m(x * y) - m(x) * m(y)) / (m(x * x) - m(x) ** 2).where(lambda v: v > 1e-18)).ffill()
        cfg = engine.Config(horizon=sc["horizon_bars"], threshold=sc["threshold_z"], direction=int(f["expected_direction"]),
                            window=tuple(P.CFG["trade_window_kst"]), z_lookback=P.CFG["zscore_lookback_bars"])
        rec = {"group": f["group"], "book": f["target"]["type"], "state_v2": f["state"], "config": sc}
        for cn, cd in COND.items():
            tr = engine.run(vals, legs, cfg, engine.Costs(**cd), hedge_beta=hedge,
                            max_q=P.CFG["max_contracts_per_leg"]).trades
            rec[cn] = {}
            for per in PERIODS:
                t = P.slice_trades(tr, bounds[per])
                mt = P.period_metrics(t, ctx["days"][per])
                sides = float(sum(2 * l["qty"] for legs_ in t["legs"] for l in legs_)) if len(t) else 0.0
                notional = float(sum(l["qty"] * leg_mult(ctx, l) * abs(l["entry"]) * (l.get("usd_rate") or 1.0)
                                     for legs_ in t["legs"] for l in legs_)) if len(t) else 0.0
                churn = 0
                if len(t) > 1:
                    tt = t.sort_values("entry_time")
                    gap = (pd.to_datetime(tt["entry_time"]).shift(-1) - pd.to_datetime(tt["exit_time"])).dt.total_seconds()
                    same = tt["side"].shift(-1) == tt["side"]
                    churn_mask = gap.between(0, 300) & same
                    churn = int(churn_mask.sum())
                    churn_cost = float(tt.loc[churn_mask, "cost"].sum())
                else:
                    churn_cost = 0.0
                rec[cn][per] = {"n_trades": mt["n_trades"], "gross": mt["gross_pnl"], "net": mt["net_pnl"],
                                "sharpe": mt["sharpe"], "cost": mt["cost_total"],
                                "cost_per_trade": mt["cost_total"] / mt["n_trades"] if mt["n_trades"] else None,
                                "contract_sides": sides, "turnover_notional_per_day_x_capital":
                                    (2 * notional / cap / mt["n_days"]) if mt["n_days"] else None,
                                "avoidable_reentries": churn, "avoidable_reentry_cost": churn_cost,
                                "breakeven_cost_per_contract_side_usd": (mt["gross_pnl"] / sides) if sides else None}
        per_factor[f["factor_id"]] = rec
    return per_factor


def leg_mult(ctx, leg):
    base = leg["code"][:-3] if leg["code"].endswith("_M2") else leg["code"]
    p = ctx["products"][base]
    return p["tick_value_quote"] / p["tick_size_quote"]


def summarise_intraday(per_factor: dict) -> dict:
    out = {}
    for key in sorted({(r["group"], r["book"]) for r in per_factor.values()}):
        rows = [r for r in per_factor.values() if (r["group"], r["book"]) == key]
        d = {"factors": len(rows)}
        for cn in COND:
            for per in PERIODS:
                xs = [r[cn][per] for r in rows]
                n = sum(x["n_trades"] for x in xs)
                g, nt, c = sum(x["gross"] for x in xs), sum(x["net"] for x in xs), sum(x["cost"] for x in xs)
                sides = sum(x["contract_sides"] for x in xs)
                d[f"{cn}|{per}"] = {"n_trades": n, "gross": g, "net": nt, "cost": c,
                                    "cost_per_trade": c / n if n else None,
                                    "avg_sharpe": float(np.mean([x["sharpe"] for x in xs])) if xs else None,
                                    "factors_net_positive": sum(1 for x in xs if x["net"] > 0),
                                    "breakeven_cost_per_contract_side_usd": g / sides if sides else None,
                                    "avoidable_reentry_cost": sum(x["avoidable_reentry_cost"] for x in xs)}
        out[f"{key[0]}|{key[1]}"] = d
    return out


# =========================================================================================== daily paper track
def paper_daily():
    from futures_alpha_graph.factors import paper_factors
    from futures_alpha_graph.research import paper_track as PT
    from futures_alpha_graph.research.pipeline import build_context, fx_series
    v1 = read_json(PKG / "runs" / "v1_20261129_0250" / "artifacts" / "paper" / "paper_daily_oo.json")
    valid = {r["factor_id"]: r for r in v1["factors"] if r["state"] == "VALID"}
    ctx = build_context()
    frames = PT.daily_frames(ctx)
    idx = pd.DatetimeIndex(sorted(set().union(*[set(d["start_utc"]) for d in frames.values()])))
    splits = {k: [pd.Timestamp(d).tz_localize("UTC") for d in v] for k, v in ctx["days"].items()}
    pidx = {k: idx[idx.isin(v)] for k, v in splits.items()}
    fwd = PT.forward_returns(frames, idx, "oo")
    notional = pd.DataFrame({c: d.set_index("start_utc")["notional_usd"].reindex(idx) for c, d in frames.items()}).ffill()
    close = pd.DataFrame({c: d.set_index("start_utc")["close"].reindex(idx) for c, d in frames.items()}).ffill()

    def rate(cn):
        cd = COND[cn]
        if "pct_notional_per_side" in cd:
            return pd.DataFrame(cd["pct_notional_per_side"], index=idx, columns=notional.columns)
        cols = {}
        for c in notional.columns:
            p = ctx["products"][c]
            usd = notional[c] / (close[c] * p["multiplier_quote"])
            ticks = cd["half_spread_ticks"] + cd["slippage_ticks"]
            cols[c] = (cd["commission"] + ticks * p["tick_value_quote"] * usd) / notional[c]
        return pd.DataFrame(cols)

    exprs = {fid: valid[fid]["expr"] for fid in valid}
    scores = {fid: PT.score_panel(frames, idx, e) for fid, e in exprs.items()}
    arms = {}
    for fid, r in valid.items():
        arms.setdefault(r["arm"], []).append(fid)
    rates = {cn: rate(cn) for cn in COND if cn != "C4"}
    c4 = dict(COND["C3"], commission=3.75, slippage_ticks=1.5)    # daily book has no fill model: cost-only stress
    COND_DAILY = dict(COND, C4=c4)
    rates["C4"] = (lambda cd: pd.DataFrame({c: (cd["commission"] + (cd["half_spread_ticks"] + cd["slippage_ticks"])
                                                * ctx["products"][c]["tick_value_quote"]
                                                * (notional[c] / (close[c] * ctx["products"][c]["multiplier_quote"])))
                                               / notional[c] for c in notional.columns}))(c4)
    per_factor, single_c3 = {}, {}
    for fid, sc in scores.items():
        rec = {"arm": valid[fid]["arm"]}
        for cn in COND:
            res, W = pf.run_portfolio(sc, fwd, rates[cn], long_only=False)
            lo, _ = pf.run_portfolio(sc, fwd, rates[cn], long_only=True)
            if cn == "C3":
                single_c3[fid] = {"ls": res, "lo": lo}
            dW = W.diff().abs()
            rec[cn] = {}
            for per, pi in pidx.items():
                r = res.reindex(pi)
                rec[cn][per] = {"gross_ann": float(r["gross"].mean() * 252), "net_ann": float(r["net"].mean() * 252),
                                "sharpe": pf.perf(r["net"], 252)["sharpe"], "lo_net_ann": float(lo.reindex(pi)["net"].mean() * 252),
                                "position_changes": int((dW.reindex(pi) > 1e-12).sum().sum()),
                                "turnover_mean": float(r["turnover"].mean()),
                                "cost_per_rebalance_bps": float(r["cost"].mean() * 1e4),
                                "breakeven_one_way_bps": float(r["gross"].mean() / r["turnover"].mean() * 1e4)
                                if r["turnover"].mean() > 0 else None}
        # holding audit: a day with unchanged weights must cost nothing
        r3 = single_c3[fid]["ls"]
        rec["unchanged_position_days_with_cost"] = int(((r3["turnover"] == 0) & (r3["cost"] > 0)).sum())
        per_factor[fid] = rec
    multi = {}
    arm_sets = dict(arms)
    if "B1" in arms and "B2" in arms:
        arm_sets["B1+B2"] = arms["B1"] + arms["B2"]
    zs = {fid: pf.cs_zscore(s) for fid, s in scores.items()}
    for arm, fids in arm_sets.items():
        if len(fids) < 2:
            continue
        sub = {f: single_c3[f] for f in fids}
        pol = {"static": pd.DataFrame({f: pd.Series(pf.static_polarity(sub, pidx["train"], "ls")[f], index=idx) for f in fids}),
               "dynamic_ls": pf.dynamic_polarity(sub, "ls", 2), "dynamic_lo": pf.dynamic_polarity(sub, "lo", 2)}
        multi[arm] = {}
        for vname, p in pol.items():
            comp = pf.composite({f: zs[f] for f in fids}, p)
            if vname == "static":
                comp.loc[comp.index.isin(pidx["train"])] = np.nan
            for cn in COND:
                res, _ = pf.run_portfolio(comp, fwd, rates[cn], long_only=False)
                multi[arm][f"{vname}|{cn}"] = {per: {"gross_ann": float(res.reindex(pi)["gross"].mean() * 252),
                                                     "net_ann": float(res.reindex(pi)["net"].mean() * 252),
                                                     "sharpe": pf.perf(res.reindex(pi)["net"], 252)["sharpe"],
                                                     "turnover_mean": float(res.reindex(pi)["turnover"].mean())}
                                               for per, pi in pidx.items() if per != "train" or vname != "static"}
    summary = {}
    for arm in sorted(set(arms)):
        fids = arms[arm]
        summary[arm] = {}
        for cn in COND:
            for per in ("validation", "oos"):
                xs = [per_factor[f][cn][per] for f in fids]
                summary[arm][f"{cn}|{per}"] = {"factors": len(xs),
                                               "mean_gross_ann": float(np.mean([x["gross_ann"] for x in xs])),
                                               "mean_net_ann": float(np.mean([x["net_ann"] for x in xs])),
                                               "factors_net_positive": sum(1 for x in xs if x["net_ann"] > 0),
                                               "mean_turnover": float(np.mean([x["turnover_mean"] for x in xs])),
                                               "mean_cost_per_rebalance_bps": float(np.mean([x["cost_per_rebalance_bps"] for x in xs])),
                                               "median_breakeven_one_way_bps": float(np.nanmedian([x["breakeven_one_way_bps"] or np.nan for x in xs]))}
    return {"per_factor": per_factor, "multi": multi, "summary": summary, "cost_conditions_daily": COND_DAILY,
            "c3_typical_one_way_bps": {c: float(rates["C3"][c].median() * 1e4) for c in rates["C3"].columns},
            "c2_typical_one_way_bps": {c: float(rates["C2"][c].median() * 1e4) for c in rates["C2"].columns}}


def main():
    os.environ["FAG_NO_LLM"] = "1"
    intr = intraday()
    daily = paper_daily()
    out = {"generated_at": now_kst_iso(),
           "label": "RETROSPECTIVE AUDIT on already-opened data; lower-cost results are NOT evidence of tradability",
           "conditions": COND,
           "paper_fee_basis": "P01 Sec. 5.1 states a 0.025% transaction fee; one-way vs round trip and the base it is "
                              "charged on are NOT STATED (verified in the earlier full-text read). Reported as C1a / C1b.",
           "intraday": {"per_factor": intr, "summary": summarise_intraday(intr)}, "daily": daily}
    write_json(ARTIFACTS / "audit" / "cost_sensitivity.json", out)
    s = out["intraday"]["summary"]
    for k, v in s.items():
        print(k, {c: (round(v[f"{c}|validation"]["gross"]), round(v[f"{c}|validation"]["net"]), v[f"{c}|validation"]["factors_net_positive"]) for c in COND})
    for arm, v in daily["summary"].items():
        print(arm, {c: (round(v[f"{c}|oos"]["mean_net_ann"], 3), v[f"{c}|oos"]["factors_net_positive"]) for c in COND})


if __name__ == "__main__":
    main()
