"""Track A — paper-based daily cross-sectional factor portfolios on the long NH daily history.

  python -m futures_alpha_graph.research.track_a [--universe daily|common]

Pre-registered in configs/overnight_tracks.json (track_a). No LLM calls (cached B2 factors), no NH calls.
Outputs: artifacts/track_a/<universe>/{summary,factors,multi}.json
"""
from __future__ import annotations

import argparse
import time

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest import portfolio as pf
from futures_alpha_graph.backtest.dsr import deflated
from futures_alpha_graph.data.daily_universe import KR_TICK, load_daily_frames
from futures_alpha_graph.factors import dsl, paper_factors
from futures_alpha_graph.research import ipca
from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, now_kst_iso, read_json, write_json

CFG = read_json(CONFIGS / "overnight_tracks.json")
UV2 = read_json(CONFIGS / "overnight_universe_v2.json")
COSTS = CFG["common"]["costs"]
PERIODS = ("train", "validation", "retrospective")     # set per book in run()
PIT_MASK = None


def splits(idx: pd.DatetimeIndex, spec: dict | None = None) -> dict:
    s = spec or CFG["track_a"]["splits"]
    d = idx.tz_localize(None)
    out = {}
    for name, (a, b) in s.items():
        lo = d.min() if a == "start" else pd.Timestamp(a)
        out[name] = idx[(d >= lo) & (d <= pd.Timestamp(b))]
    return out


def fwd_returns(frames, idx, mode):
    cols = {}
    for c, d in frames.items():
        s = d.set_index("start_utc").reindex(idx)
        o, cl, sym = s["open"], s["close"], s["symbol"]
        if mode == "cc":
            cols[c] = np.log(cl.shift(-1) / cl).where(sym.shift(-1) == sym)
        else:
            cols[c] = np.log(o.shift(-2) / o.shift(-1)).where(sym.shift(-2) == sym.shift(-1))
    return pd.DataFrame(cols)


def cost_rates(frames, idx, products, cand) -> dict[str, pd.DataFrame]:
    """One-way cost as a fraction of notional, per cost model. Execution bar = next session (t+1)."""
    mk = {c["code"]: c["market"] for c in cand}
    out = {k: {} for k in COSTS}
    for c, d in frames.items():
        s = d.set_index("start_utc").reindex(idx)
        nxt = s.shift(-1)
        px = nxt["open"].where(nxt["open"] > 0)
        notional = nxt["notional_usd"]
        dom = mk.get(c) == "domestic"
        if dom:
            tick_frac = KR_TICK.get(c, np.nan) / px
        else:
            p = products[("overseas", c)]
            tick_frac = p["tick_size_quote"] / px
        adverse = ((nxt["open"] + nxt["high"] + nxt["low"] + nxt["close"]) / 4 - nxt["open"]).abs() / px
        for k, cc in COSTS.items():
            if k == "C0":
                r = pd.Series(0.0, index=idx)
            elif k in ("C1a", "C1b"):
                r = pd.Series(cc["pct_per_side"], index=idx)
            else:
                comm = cc["domestic_pct_per_side"] if dom else cc["overseas_usd_per_contract_side"] / notional
                r = comm + cc.get("ticks_per_side", 0.0) * tick_frac
                if cc.get("adverse_fill"):
                    r = r + adverse
            out[k][c] = r
    return {k: pd.DataFrame(v).ffill() for k, v in out.items()}


def score(frames, idx, expr) -> pd.DataFrame:
    ev = dsl.Evaluator(frames, idx)
    return pd.DataFrame({c: ev.eval(dsl.parse(paper_factors.instantiate(expr, c))) for c in frames})


def validate(f, frames, idx, train_idx, existing) -> tuple[str, list, pd.DataFrame | None]:
    expr = f.get("expr")
    if not expr:
        return f.get("status", "NOT_REPRODUCIBLE"), [f.get("implementation_note", "no expression")], None
    try:
        p = dsl.parse(paper_factors.instantiate(expr, "AAA"))
    except dsl.DSLError as e:
        return "FORMULA_INVALID", [f"DSL: {e}"], None
    try:
        sc = score(frames, idx, expr)
    except (dsl.DSLError, ValueError, ZeroDivisionError) as e:
        return "FORMULA_INVALID", [f"evaluation failed: {e}"], None
    if PIT_MASK is not None:
        sc = sc.where(PIT_MASK.reindex(index=sc.index, columns=sc.columns).fillna(False))
    tr = sc.loc[sc.index.isin(train_idx)]
    # denominator = training dates on which >= 4 products were point-in-time eligible (a usable cross-section);
    # calendar dates with 1-3 eligible products cannot hold a decile portfolio for ANY factor
    if PIT_MASK is not None:
        usable = PIT_MASK.reindex(tr.index).fillna(False).sum(axis=1) >= 4
        tr = tr[usable.to_numpy()]
    cov = float(tr.notna().sum(axis=1).ge(4).mean()) if len(tr) else 0.0
    if cov < 0.5:
        return "DATA_INSUFFICIENT", [f"only {cov:.0%} of training dates have >= 4 products with a value "
                                     f"(max window {p.max_window} sessions)"], None
    rk = tr.rank(axis=1).stack()
    for fid, other in existing.items():
        j = pd.concat([rk, other.loc[other.index.isin(train_idx)].rank(axis=1).stack()], axis=1).dropna()
        if len(j) > 200 and abs(j.iloc[:, 0].corr(j.iloc[:, 1])) > 0.95:
            return "DUPLICATE", [f"cross-sectional rank correlation > 0.95 with {fid}"], sc
    return "VALID", [], sc


def rank_ic(sc, fwd, pidx):
    vals = []
    for t in pidx:
        j = pd.concat([sc.loc[t], fwd.loc[t]], axis=1).dropna()
        if len(j) >= 5:
            vals.append(j.iloc[:, 0].rank().corr(j.iloc[:, 1].rank()))
    v = pd.Series(vals, dtype=float).dropna()
    return {"mean": float(v.mean()) if len(v) else None, "n": int(len(v)),
            "t": float(v.mean() / v.std() * np.sqrt(len(v))) if len(v) > 3 and v.std() > 0 else None}


def contracts_sim(W: pd.DataFrame, frames, idx, products, cand, capital: float, cost_key: str) -> pd.Series:
    """Integer-contract version of a weight path: n = round(w x capital / notional) decided at t, traded at the
    open of t+1, marked to the open of t+2. Returns daily PnL / capital (net of the chosen cost model)."""
    mk = {c["code"]: c["market"] for c in cand}
    cc = COSTS[cost_key]
    pnl = pd.Series(0.0, index=idx)
    for c in W.columns:
        d = frames[c].set_index("start_utc").reindex(idx)
        o1, o2 = d["open"].shift(-1), d["open"].shift(-2)
        n1 = d["notional_usd"].shift(-1)
        mult_usd = n1 / o1                                 # USD per price point per contract
        n = (W[c] * capital / n1).round().fillna(0)
        same = d["symbol"].shift(-2) == d["symbol"].shift(-1)
        gain = (n * (o2 - o1) * mult_usd).where(same, 0.0).fillna(0)
        dn = n.diff().abs().fillna(n.abs())
        if cost_key == "C0":
            cost = 0.0 * dn
        elif cost_key in ("C1a", "C1b"):
            cost = dn * n1 * cc["pct_per_side"]
        else:
            dom = mk.get(c) == "domestic"
            tick = KR_TICK.get(c, np.nan) if dom else products[("overseas", c)]["tick_size_quote"]
            comm = dn * n1 * cc["domestic_pct_per_side"] if dom else dn * cc["overseas_usd_per_contract_side"]
            cost = comm + dn * cc.get("ticks_per_side", 0) * tick * mult_usd
        pnl = pnl.add((gain - cost.fillna(0)), fill_value=0)
    return pnl / capital


def build_frames(universe: str):
    """universe-v2 books: OV (stitched overseas chart-daily, OV_DAILY) and KR (domestic connected, KR_DAILY)."""
    from futures_alpha_graph.data import daily_universe as du
    from futures_alpha_graph.data import daily_panel
    V2 = read_json(ARTIFACTS / "universe" / "universe_v2.json")
    products = {(p["market"], p["code"]): p for p in read_json(ARTIFACTS / "universe" / "products.json")}
    frames, cand = {}, []
    if universe == "OV":
        e6, j6 = daily_panel.continuous_daily("6E"), daily_panel.continuous_daily("6J")
        fx_eur = e6.set_index("date")["close"] if not e6.empty else pd.Series(dtype=float)
        fx_jpy = j6.set_index("date")["close"] * 0.01 if not j6.empty else pd.Series(dtype=float)
        for c in V2["OV_DAILY"]:
            fr = du.frame_ov(c, products[("overseas", c)], fx_eur, fx_jpy)
            if not fr.empty and fr["notional_usd"].notna().any():
                frames[c] = fr
                cand.append({"code": c, "market": "overseas"})
    else:
        usdkrw = du.usdkrw_series()
        for c in V2["KR_DAILY"]:
            fr = du.frame_kr(c, products[("domestic", c)], usdkrw)
            if not fr.empty:
                frames[c] = fr
                cand.append({"code": c, "market": "domestic"})
    return frames, cand, products


def run(universe: str = "OV") -> dict:
    global PERIODS
    from futures_alpha_graph.data.universe_v2 import PIT_RULES, pit_daily_mask
    t0 = time.time()
    frames, cand, products = build_frames(universe)
    U = {"candidates": cand}
    codes = sorted(frames)
    idx = pd.DatetimeIndex(sorted(set().union(*[set(d["start_utc"]) for d in frames.values()])))
    book = UV2["track_a"][universe]
    sp = splits(idx, book["splits"])
    PERIODS = tuple(sp)
    global PIT_MASK
    PIT_MASK = pit_daily_mask(frames, idx, PIT_RULES["daily" if universe == "OV" else "kr_daily"])
    fwd = {"oo": fwd_returns(frames, idx, "oo"), "cc": fwd_returns(frames, idx, "cc")}
    costs = cost_rates(frames, idx, products, U["candidates"])
    b2 = read_json(ARTIFACTS / "paper" / "llm_factors_B2_daily.json")
    arms = {"B0": paper_factors.b0_daily(), "B1": paper_factors.b1_audit(), "B2": b2["factors"]}
    factors, single, zs, by_arm, existing = [], {}, {}, {}, {}
    for arm, fs in arms.items():
        by_arm[arm] = []
        for f in fs:
            st, reasons, sc = validate(f, frames, idx, sp["train"], existing)
            rec = {k: v for k, v in f.items() if k not in ("llm_call_id",)} | {"arm": arm, "state": st, "reasons": reasons}
            if st != "VALID":
                factors.append(rec)
                continue
            existing[f["factor_id"]] = sc
            zs[f["factor_id"]] = pf.cs_zscore(sc)
            res = {}
            for side in ("ls", "lo"):
                for ck in COSTS:
                    df, W = pf.run_portfolio(sc, fwd["oo"], costs[ck], long_only=(side == "lo"), simple=True)
                    res[f"{side}_{ck}"] = df
            df_cc, _ = pf.run_portfolio(sc, fwd["cc"], costs["C0"], long_only=False, simple=True)
            single[f["factor_id"]] = {"ls": res["ls_C3"], "lo": res["lo_C3"]}
            rec["perf"] = {k: {p: pf.perf(v["net"].reindex(sp[p]), 252) for p in PERIODS} for k, v in res.items()}
            rec["perf_cc_C0_ls"] = {p: pf.perf(df_cc["net"].reindex(sp[p]), 252) for p in PERIODS}
            rec["turnover_ls"] = float(res["ls_C3"]["turnover"].mean())
            rec["rank_ic_oo"] = {p: rank_ic(sc, fwd["oo"], sp[p]) for p in PERIODS}
            rec["n_products_mean"] = float(sc.notna().sum(axis=1)[sc.notna().sum(axis=1) > 0].mean())
            factors.append(rec)
            by_arm[arm].append(f["factor_id"])
    multi = {}
    arm_sets = dict(by_arm)
    arm_sets["B1+B2"] = by_arm["B1"] + by_arm["B2"]
    arm_sets["ALL"] = by_arm["B0"] + by_arm["B1"] + by_arm["B2"]
    for arm, fids in arm_sets.items():
        if len(fids) < 2:
            continue
        sub_s = {f: single[f] for f in fids}
        sub_z = {f: zs[f] for f in fids}
        pol_static = pf.static_polarity(sub_s, sp["train"], "ls")
        variants = {"static": pd.DataFrame({f: pd.Series(pol_static[f], index=idx) for f in fids}),
                    "dynamic_ls": pf.dynamic_polarity(sub_s, "ls", 2), "dynamic_lo": pf.dynamic_polarity(sub_s, "lo", 2)}
        multi[arm] = {"factors": fids, "static_polarity": pol_static}
        for v, pol in variants.items():
            comp = pf.composite(sub_z, pol)
            if v == "static":
                comp.loc[comp.index.isin(sp["train"])] = np.nan
            for side in ("ls", "lo"):
                out = {}
                for ck in COSTS:
                    df, W = pf.run_portfolio(comp, fwd["oo"], costs[ck], long_only=(side == "lo"), simple=True)
                    out[ck] = {p: pf.perf(df["net"].reindex(sp[p]), 252) for p in PERIODS}
                    if ck == "C3":
                        out["series_C3"] = [{"t": str(t.date()), "net": float(x), "gross": float(g)}
                                            for t, x, g in zip(df.index, df["net"], df["gross"])]
                        out["turnover"] = float(df["turnover"].mean())
                        out["last_weights"] = W.iloc[-1][W.iloc[-1] != 0].round(4).to_dict()
                        csim = contracts_sim(W, frames, idx, products, U["candidates"], CFG["common"]["capital_usd"], "C3")
                        out["contracts_C3"] = {p: pf.perf(csim.reindex(sp[p]), 252) for p in PERIODS}
                        n_last = {c: int(round(W.iloc[-2][c] * CFG["common"]["capital_usd"] /
                                               frames[c].set_index("start_utc")["notional_usd"].reindex([idx[-1]]).iloc[0]))
                                  for c in W.columns if W.iloc[-2][c] != 0 and
                                  np.isfinite(frames[c].set_index("start_utc")["notional_usd"].reindex([idx[-1]]).iloc[0])}
                        out["contracts_last"] = n_last
                multi[arm][f"{v}_{side}"] = out
    # IPCA with B0 characteristics
    chars = {f["factor_id"]: score(frames, idx, f["expr"]).rank(axis=1, pct=True) - 0.5 for f in paper_factors.b0_daily()}
    Z = {}
    for t in idx:
        z = pd.DataFrame({k: v.loc[t] for k, v in chars.items()})
        z["const"] = 1.0
        Z[t] = z
    ip = {"models": {}, "alphas": {}}
    rets_s = np.expm1(fwd["oo"])
    for K in range(1, 6):
        m = ipca.fit(Z, rets_s, sp["train"], K)
        if not m.get("ok"):
            ip["models"][f"IPCA-{K}"] = {"ok": False, "reason": m.get("reason")}
            continue
        ip["models"][f"IPCA-{K}"] = {"ok": True, "train_total_r2": m["train_total_r2"], "n_train_dates": m["n_train_dates"]}
        if K == 5:
            fac = ipca.factor_returns(m, Z, rets_s, idx[~idx.isin(sp["train"])])
            for arm in multi:
                for key in ("static_ls", "dynamic_ls_ls", "dynamic_lo_ls"):
                    s = pd.Series({pd.Timestamp(x["t"]).tz_localize("UTC"): x["net"] for x in multi[arm][key]["series_C3"]})
                    for p in PERIODS[1:]:
                        ip["alphas"][f"{arm}:{key}:{p}"] = ipca.alpha(s.reindex(sp[p]), fac, 252)
    valid = [r for r in factors if r["state"] == "VALID"]
    dsr = {}
    for arm in ("B0", "B1", "B2"):
        rows = [r for r in valid if r["arm"] == arm]
        if not rows:
            continue
        srs = [r["perf"]["ls_C3"]["validation"].get("daily_sr") for r in rows]
        best = max(rows, key=lambda r: r["perf"]["ls_C3"]["validation"].get("sharpe") or -9)
        v = best["perf"]["ls_C3"]["validation"]
        dsr[arm] = {"best_factor": best["factor_id"], **deflated(v.get("daily_sr") or 0, v["n"], v.get("skew") or 0,
                                                                v.get("kurt") or 3, srs)}
    summary = {"generated_at": now_kst_iso(), "runtime_s": round(time.time() - t0, 1), "universe": universe,
               "products": codes, "n_products": len(codes),
               "dates": {p: {"first": str(v[0].date()) if len(v) else None, "last": str(v[-1].date()) if len(v) else None,
                             "n": int(len(v))} for p, v in sp.items()},
               "states": pd.Series([(r["arm"], r["state"]) for r in factors]).astype(str).value_counts().to_dict(),
               "dsr_validation": dsr, "ipca": ip, "labels": book["labels"], "pit_rule": book["pit"],
               "data": book["data"], "pit_members_mean": float(PIT_MASK.sum(axis=1)[PIT_MASK.sum(axis=1) > 0].mean()),
               "llm_calls": 0, "nh_calls": 0}
    out_dir = ARTIFACTS / "track_a" / universe
    write_json(out_dir / "summary.json", summary)
    write_json(out_dir / "factors.json", factors)
    write_json(out_dir / "multi.json", multi)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", default="OV", choices=["OV", "KR"])
    a = ap.parse_args(argv)
    s = run(a.universe)
    print({k: s[k] for k in ("runtime_s", "n_products", "dates", "states")})
    print(s["dsr_validation"])


if __name__ == "__main__":
    main()
