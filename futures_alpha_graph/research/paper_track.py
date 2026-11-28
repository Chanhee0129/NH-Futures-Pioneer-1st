"""Paper-based research track: cross-sectional factor portfolios on the NH research universe.

  python -m futures_alpha_graph.research.paper_track [--force-llm]

Daily book    : daily bars aggregated from the same 5-minute NH panel (session = KST time - 7h), 37 products,
                2026-07-01 .. 2026-11-27, the SAME split dates as the intraday graph track.
Intraday book : 5-minute bars, decisions every 6 bars (30 min) inside 15:00-18:00 KST, flat by the window end.
Arms          : B0 conventional factors, B1 P01-reproducible factors, B2 zero-shot schema-only LLM factors
                (B0i / B2i in the intraday book). No factor is selected on performance: every valid factor of an arm
                enters its multi-factor portfolios; polarity is fixed on the training split (static) or updated from
                realised returns only (dynamic).
Execution     : primary = implementable open-to-open (decide at session close t, enter next session open, hold one
                session); the paper-style close-to-close return (assumes trading at the signal close) is reported
                separately as optimistic.
"""
from __future__ import annotations

import argparse
import os
import json
import time

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest import portfolio as pf
from futures_alpha_graph.backtest.engine import window_mask
from futures_alpha_graph.backtest.dsr import deflated
from futures_alpha_graph.factors import dsl, paper_factors
from futures_alpha_graph.research import ipca
from futures_alpha_graph.research.pipeline import CFG, build_context, fx_series
from futures_alpha_graph.settings import ARTIFACTS, KST, now_kst_iso, read_json, write_json

OUT = ARTIFACTS / (os.environ.get("FAG_PAPER_OUT") or "paper")
PERIODS = ("train", "validation", "oos")


# ============================================================================================== data
def daily_frames(ctx) -> dict[str, pd.DataFrame]:
    out = {}
    for c in ctx["rep_codes"]:
        f = ctx["frames"][c].copy()
        p = ctx["products"][c]
        f["sess"] = (f["start_utc"].dt.tz_convert(KST) - pd.Timedelta(hours=7)).dt.normalize().dt.tz_localize(None)
        f["adjf"] = f["adj_close"] / f["close"]
        fx = fx_series(ctx, p.get("currency") or "USD")
        usd = 1.0 if fx is None else fx.reindex(f["start_utc"], method="ffill").to_numpy()
        f["notional_usd"] = f["close"] * p["multiplier_quote"] * usd
        f["amt_bar"] = f["volume"] * f["notional_usd"]
        g = f.groupby("sess")
        d = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                          "close": g["close"].last(), "volume": g["volume"].sum(), "amount": g["amt_bar"].sum(),
                          "symbol": g["symbol"].last(), "first_symbol": g["symbol"].first(),
                          "adjf": g["adjf"].last(), "notional_usd": g["notional_usd"].last(), "n_bars": g.size()})
        d = d[d["n_bars"] >= 12]                                 # at least one hour of trading in the session
        d["adj_close"] = d["close"] * d["adjf"]
        d["roll"] = d["symbol"].ne(d["symbol"].shift()) | d["first_symbol"].ne(d["symbol"])
        r = np.log(d["close"] / d["close"].shift())
        r[d["roll"]] = np.nan
        d["ret"] = r
        d = d.reset_index().rename(columns={"sess": "date"})
        d["start_utc"] = pd.to_datetime(d["date"]).dt.tz_localize("UTC")
        out[c] = d
    return out


def forward_returns(frames: dict, idx: pd.DatetimeIndex, mode: str) -> pd.DataFrame:
    cols = {}
    for c, d in frames.items():
        s = d.set_index("start_utc").reindex(idx)
        o, cl, sym = s["open"], s["close"], s["symbol"]
        if mode == "cc":                 # close t -> close t+1, same contract
            r = np.log(cl.shift(-1) / cl).where(sym.shift(-1) == sym)
        else:                            # open t+1 -> open t+2, same contract
            r = np.log(o.shift(-2) / o.shift(-1)).where(sym.shift(-2) == sym.shift(-1))
        cols[c] = r
    return pd.DataFrame(cols)


def cost_rates(ctx, frames: dict, idx, kind: str) -> pd.DataFrame:
    c_cfg = CFG["costs"][kind]
    cols = {}
    for c, d in frames.items():
        p = ctx["products"][c]
        s = d.set_index("start_utc").reindex(idx)
        fx = (s["notional_usd"] / (s["close"] * p["multiplier_quote"])).ffill()
        one_way_usd = c_cfg["commission_usd_per_contract_side"] + (c_cfg["half_spread_ticks"] + c_cfg[
            "slippage_ticks_per_side"]) * p["tick_value_quote"] * fx
        cols[c] = (one_way_usd / s["notional_usd"]).ffill()
    return pd.DataFrame(cols)


# ============================================================================================== factors
def score_panel(frames, idx, expr) -> pd.DataFrame:
    ev = dsl.Evaluator(frames, idx)
    cols = {}
    for c in frames:
        cols[c] = ev.eval(dsl.parse(paper_factors.instantiate(expr, c)))
    return pd.DataFrame(cols)


def validate_xs(f, frames, idx, train_idx, existing: dict, *, intraday: bool) -> tuple[str, list, pd.DataFrame | None]:
    expr = f.get("expr")
    if not expr:
        return f.get("status", "NOT_REPRODUCIBLE"), [f.get("implementation_note", "no expression")], None
    try:
        p = dsl.parse(paper_factors.instantiate(expr, "AAA"))
    except dsl.DSLError as e:
        return "FORMULA_INVALID", [f"DSL: {e}"], None
    if set(p.products) != {"AAA"}:
        return "FORMULA_INVALID", ["must reference only the placeholder product X"], None
    if intraday and "amt" in p.accessors:
        return "DATA_UNAVAILABLE", ["amount is not available intraday"], None
    colmap = {"px": {"close"}, "cl": {"close"}, "ret": {"close"}, "op": {"open"}, "hi": {"high"}, "lo": {"low"},
              "vol": {"volume"}, "rng": {"high", "low"}, "amt": {"amount"}}
    used_cols = set().union(*[colmap.get(acc, {acc}) for acc in p.accessors])
    if f.get("origin") == "LLM_SCHEMA_ONLY" and len(used_cols) < 2:
        return "FORMULA_INVALID", [f"uses fewer than two data columns (paper rule): {sorted(used_cols)}"], None
    try:
        sc = score_panel(frames, idx, expr)
    except (dsl.DSLError, ValueError, ZeroDivisionError) as e:
        return "FORMULA_INVALID", [f"evaluation failed: {e}"], None
    tr = sc.loc[sc.index.isin(train_idx)]
    if tr.notna().mean().mean() < 0.3:
        return "FORMULA_INVALID", [f"{1 - tr.notna().mean().mean():.0%} missing on training dates"], None
    rk = tr.rank(axis=1)
    for fid, other in existing.items():
        o = other.loc[other.index.isin(train_idx)].rank(axis=1)
        a, b = rk.stack(), o.stack()
        j = pd.concat([a, b], axis=1).dropna()
        if len(j) > 100 and abs(j.iloc[:, 0].corr(j.iloc[:, 1])) > 0.95:
            return "DUPLICATE", [f"cross-sectional rank correlation > 0.95 with {fid}"], sc
    return "VALID", [], sc


# ============================================================================================== evaluation
def evaluate_book(ctx, arms: dict, frames, idx, splits: dict, fwd, costs, *, ppy: float, realised_lag: int,
                  intraday: bool) -> dict:
    period_idx = {k: idx[idx.isin(v)] for k, v in splits.items()}
    factors_out, single, zs, by_arm = [], {}, {}, {}
    existing = {}
    for arm, fs in arms.items():
        by_arm[arm] = []
        for f in fs:
            st, reasons, sc = validate_xs(f, frames, idx, period_idx["train"], existing, intraday=intraday)
            rec = {k: v for k, v in f.items() if k not in ("expr",)} | {"expr": f.get("expr"), "arm": arm,
                                                                         "state": st, "reasons": reasons}
            if st != "VALID":
                factors_out.append(rec)
                continue
            existing[f["factor_id"]] = sc
            res = {}
            for side in ("ls", "lo"):
                for ck in ("base", "stressed"):
                    df, W = pf.run_portfolio(sc, fwd, costs[ck], long_only=(side == "lo"))
                    res[f"{side}_{ck}"] = df
                    if ck == "base":
                        res[f"{side}_weights_last"] = W.iloc[-1][W.iloc[-1] != 0].to_dict()
            single[f["factor_id"]] = {"ls": res["ls_base"], "lo": res["lo_base"]}
            zs[f["factor_id"]] = pf.cs_zscore(sc)
            rec["perf"] = {f"{side}_{ck}": {per: pf.perf(res[f"{side}_{ck}"]["net"].reindex(pi), ppy)
                                            for per, pi in period_idx.items()}
                           for side in ("ls", "lo") for ck in ("base", "stressed")}
            rec["gross_ls"] = {per: pf.perf(res["ls_base"]["gross"].reindex(pi), ppy) for per, pi in period_idx.items()}
            rec["turnover_ls"] = float(res["ls_base"]["turnover"].mean())
            rec["daily_ls"] = [{"t": str(t), "net": float(v)} for t, v in res["ls_base"]["net"].items()]
            rec["last_weights"] = {"ls": res["ls_weights_last"], "lo": res["lo_weights_last"]}
            ic = []
            for t in idx:
                s, r = sc.loc[t], fwd.loc[t]
                j = pd.concat([s, r], axis=1).dropna()
                if len(j) >= 8:
                    ic.append((t, j.iloc[:, 0].rank().corr(j.iloc[:, 1].rank())))
            ics = pd.Series(dict(ic))
            rec["rank_ic"] = {per: {"mean": float(ics.reindex(pi).mean()) if len(ics.reindex(pi).dropna()) else None,
                                    "t": float(ics.reindex(pi).mean() / ics.reindex(pi).std() * np.sqrt(ics.reindex(pi).notna().sum()))
                                    if ics.reindex(pi).notna().sum() > 3 and ics.reindex(pi).std() > 0 else None}
                              for per, pi in period_idx.items()}
            by_arm[arm].append(f["factor_id"])
            factors_out.append(rec)
    # ----- multi-factor portfolios per arm (all valid factors; no performance-based selection)
    multi = {}
    arm_sets = dict(by_arm)
    if "B1" in by_arm and "B2" in by_arm:
        arm_sets["B1+B2"] = by_arm["B1"] + by_arm["B2"]
    for arm, fids in arm_sets.items():
        if len(fids) < 2:
            continue
        sub_single = {f: single[f] for f in fids}
        sub_z = {f: zs[f] for f in fids}
        pol_static = pf.static_polarity(sub_single, period_idx["train"], "ls")
        variants = {
            "static": pd.DataFrame({f: pd.Series(pol_static[f], index=idx) for f in fids}),
            "dynamic_ls": pf.dynamic_polarity(sub_single, "ls", realised_lag),
            "dynamic_lo": pf.dynamic_polarity(sub_single, "lo", realised_lag),
        }
        multi[arm] = {"factors": fids, "static_polarity": pol_static}
        for vname, pol in variants.items():
            comp = pf.composite(sub_z, pol)
            if vname == "static":
                comp.loc[comp.index.isin(period_idx["train"])] = np.nan   # static uses train only to set signs
            for side in ("ls", "lo"):
                for ck in ("base", "stressed"):
                    df, W = pf.run_portfolio(comp, fwd, costs[ck], long_only=(side == "lo"))
                    key = f"{vname}_{side}_{ck}"
                    multi[arm][key] = {per: pf.perf(df["net"].reindex(pi), ppy) for per, pi in period_idx.items()}
                    if ck == "base":
                        multi[arm][key]["series"] = [{"t": str(t), "net": float(v)} for t, v in df["net"].items()]
                        multi[arm][key + "_contrib"] = _contrib(sub_z, pol, W)
                        multi[arm][key + "_last_weights"] = W.iloc[-1][W.iloc[-1] != 0].to_dict()
                        multi[arm][key + "_net_series"] = df["net"]
    return {"factors": factors_out, "multi": multi, "single": single}


def _contrib(zs: dict, pol: pd.DataFrame, W: pd.DataFrame) -> dict:
    """Average |weight-aligned z| contribution of each factor to the composite positions (descriptive)."""
    out = {}
    for f, z in zs.items():
        p = pol[f].reindex(z.index).fillna(0)
        term = z.mul(p, axis=0)
        out[f] = float((term * np.sign(W)).sum(axis=1).mean())
    return out


def ipca_benchmark(frames, idx, splits, fwd, multi: dict, ppy: float) -> dict:
    """IPCA-K (K=1..5) with B0 characteristics (cross-sectional rank to [-0.5, 0.5] + constant), Gamma on train."""
    chars = {}
    for f in paper_factors.b0_daily():
        chars[f["factor_id"]] = score_panel(frames, idx, f["expr"]).rank(axis=1, pct=True) - 0.5
    Z = {}
    for t in idx:
        z = pd.DataFrame({k: v.loc[t] for k, v in chars.items()})
        z["const"] = 1.0
        Z[t] = z
    tr = idx[idx.isin(splits["train"])]
    test = idx[~idx.isin(splits["train"])]
    out = {"characteristics": list(chars) + ["const"], "models": {}, "alphas": {}}
    for K in range(1, 6):
        m = ipca.fit(Z, fwd, tr, K)
        if not m.get("ok"):
            out["models"][f"IPCA-{K}"] = {"ok": False, "reason": m.get("reason")}
            continue
        fac = ipca.factor_returns(m, Z, fwd, test)
        out["models"][f"IPCA-{K}"] = {"ok": True, "train_total_r2": m["train_total_r2"], "iterations": m["iterations"],
                                      "n_train_dates": m["n_train_dates"]}
        if K == 5:
            for arm, mm in multi.items():
                for key in ("static_ls_base", "dynamic_ls_ls_base", "dynamic_lo_ls_base"):
                    s = mm.get(key + "_net_series")
                    if s is not None:
                        for per in ("validation", "oos"):
                            out["alphas"][f"{arm}:{key}:{per}"] = ipca.alpha(s.reindex(idx[idx.isin(splits[per])]),
                                                                             fac, ppy)
    return out


def feasibility(ctx, frames, idx, multi) -> dict:
    out = {}
    # last available values per product (a product may have no session on the final date)
    lastrow = {c: frames[c].dropna(subset=["notional_usd", "close"]).iloc[-1] for c in frames}
    notional = pd.Series({c: float(r["notional_usd"]) for c, r in lastrow.items()})
    margin = pd.Series({c: (ctx["products"][c].get("margin_per_contract") or np.nan) *
                        (1.0 if (ctx["products"][c].get("currency") or "USD") == "USD" else
                         float(r["notional_usd"] / (r["close"] * ctx["products"][c]["multiplier_quote"])))
                        for c, r in lastrow.items()})
    for arm, mm in multi.items():
        w = pd.Series(mm.get("static_ls_base_last_weights", {}))
        if w.empty:
            continue
        w = w.reindex(frames.keys()).fillna(0)
        out[arm] = {cap: pf.contract_feasibility(w, notional, margin, cap) for cap in (100_000, 1_000_000)}
    return out


# ============================================================================================== main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--force-llm", action="store_true")
    a = ap.parse_args(argv)
    t0 = time.time()
    ctx = build_context()
    splits = {k: [pd.Timestamp(d) for d in v] for k, v in ctx["days"].items()}
    OUT.mkdir(parents=True, exist_ok=True)
    # ------------------------------------------------------------ factor sets (LLM cached)
    b2p = OUT / "llm_factors_B2_daily.json"
    if b2p.exists() and not a.force_llm:
        b2 = read_json(b2p)
    else:
        b2 = paper_factors.b2_generate(intraday=False, group="B2")
        write_json(b2p, b2)
    b2ip = OUT / "llm_factors_B2_intraday.json"
    if b2ip.exists() and not a.force_llm:
        b2i = read_json(b2ip)
    else:
        b2i = paper_factors.b2_generate(intraday=True, group="B2i")
        write_json(b2ip, b2i)
    b1 = paper_factors.b1_audit()
    # ------------------------------------------------------------ daily book
    frames = daily_frames(ctx)
    idx = pd.DatetimeIndex(sorted(set().union(*[set(d["start_utc"]) for d in frames.values()])))
    dsplits = {k: [pd.Timestamp(d).tz_localize("UTC") for d in v] for k, v in splits.items()}
    daily = {}
    for mode, lag in (("oo", 2), ("cc", 1)):
        fwd = forward_returns(frames, idx, mode)
        costs = {k: cost_rates(ctx, frames, idx, k) for k in ("base", "stressed")}
        arms = {"B0": paper_factors.b0_daily(), "B1": b1, "B2": b2["factors"]}
        daily[mode] = evaluate_book(ctx, arms, frames, idx, dsplits, fwd, costs, ppy=252, realised_lag=lag,
                                    intraday=False)
        if mode == "oo":
            daily[mode]["ipca"] = ipca_benchmark(frames, idx, dsplits, fwd, daily[mode]["multi"], 252)
            daily[mode]["feasibility"] = feasibility(ctx, frames, idx, daily[mode]["multi"])
            last = idx[-1]
            daily[mode]["ranking_last"] = {
                r["factor_id"]: score_panel(frames, idx, r["expr"]).loc[last].dropna().sort_values(ascending=False).to_dict()
                for r in daily[mode]["factors"] if r["state"] == "VALID"}
    # ------------------------------------------------------------ intraday book (fixed 30-minute rebalance)
    ifr = {c: ctx["frames"][c] for c in ctx["rep_codes"]}
    full_idx = ctx["index"]
    win = window_mask(full_idx, CFG["trade_window_kst"])
    kd = pd.Series(full_idx.tz_convert(KST).normalize().tz_localize(None), index=full_idx)
    # decision bars: window bars at 15:00, 15:30, ..., 17:00 (exit 6 bars later, still inside the window)
    kst = full_idx.tz_convert(KST)
    mins = (kst.hour * 60 + kst.minute).to_numpy()
    h = 6
    w0 = int(CFG["trade_window_kst"][0][:2]) * 60
    w1 = int(CFG["trade_window_kst"][1][:2]) * 60
    dec = win & (((mins - w0) % (5 * h)) == 0) & (mins + 5 * (h + 1) <= w1)
    didx = full_idx[dec]
    opens = pd.DataFrame({c: f.drop_duplicates("start_utc").set_index("start_utc")["open"].reindex(full_idx)
                          for c, f in ifr.items()})
    syms = pd.DataFrame({c: f.drop_duplicates("start_utc").set_index("start_utc")["symbol"].reindex(full_idx)
                         for c, f in ifr.items()})
    fwd_i = np.log(opens.shift(-(1 + h)) / opens.shift(-1)).where(syms.shift(-(1 + h)) == syms.shift(-1)).loc[didx]
    isplits = {k: list(didx[kd.loc[didx].isin(v).to_numpy()]) for k, v in splits.items()}
    icosts = {}
    for ck in ("base", "stressed"):
        cc = CFG["costs"][ck]
        cols = {}
        for c in ifr:
            p = ctx["products"][c]
            fx = fx_series(ctx, p.get("currency") or "USD")
            usd = 1.0 if fx is None else fx.reindex(didx, method="ffill")
            px = opens[c].shift(-1).loc[didx]
            notional = px * p["multiplier_quote"] * usd
            cols[c] = (cc["commission_usd_per_contract_side"] + (cc["half_spread_ticks"] + cc["slippage_ticks_per_side"])
                       * p["tick_value_quote"] * usd) / notional
        icosts[ck] = pd.DataFrame(cols).ffill()

    # intraday scores are computed on the full 5-minute grid (rolling windows need every bar), then sampled at
    # the decision bars; evaluate_book's score lookups are redirected to this sampler
    full_scores_cache = {}
    orig = globals()["score_panel"]

    def sp_intraday(expr):
        if expr not in full_scores_cache:
            full_scores_cache[expr] = orig(ifr, full_idx, expr).loc[didx]
        return full_scores_cache[expr]
    arms_i = {"B0i": paper_factors.b0_intraday(), "B2i": b2i["factors"]}
    globals()["score_panel"] = lambda frames_, idx_, expr: sp_intraday(expr)
    try:
        intraday = evaluate_book(ctx, arms_i, ifr, didx, isplits, fwd_i, icosts,
                                 ppy=252 * (dec.sum() / max(len(set(kd[dec])), 1)), realised_lag=1, intraday=True)
    finally:
        globals()["score_panel"] = orig
    # ------------------------------------------------------------ summary + DSR per arm (single factors = trials)
    summary = {"generated_at": now_kst_iso(), "runtime_s": round(time.time() - t0, 1),
               "assumptions": pf.ASSUMPTIONS + [
                   "daily session = KST time minus 7 hours (CME/Eurex sessions map to one date); sessions with < 12 "
                   "five-minute bars dropped",
                   "amount = sum over bars of volume x close x multiplier x USD rate (NH overseas daily has no amount)",
                   "where the paper says 'normalize' we use a 60-day time-series z-score; cross-sectional z-scores are "
                   "used to combine factors",
                   "static polarity = sign of the factor's mean net long-short return on the training split",
                   "dynamic polarity = sign of cumulative realised net return up to the last fully known period "
                   "(2 sessions back for open-to-open, 1 for close-to-close)",
                   "intraday book: decisions every 30 minutes 15:00-17:00 KST, hold 30 minutes, fixed (no tuning)"],
               "b1_status_counts": pd.Series([r["status"] for r in b1]).value_counts().to_dict(),
               "llm": {"B2_daily_cost_usd": b2.get("cost_usd"), "B2_intraday_cost_usd": b2i.get("cost_usd"),
                       "B2_calls": b2.get("calls"), "B2i_calls": b2i.get("calls")},
               "splits": {k: {"first": str(v[0].date()), "last": str(v[-1].date()), "n": len(v)} for k, v in splits.items()},
               "universe": ctx["rep_codes"]}
    for book_name, book in (("daily_oo", daily["oo"]), ("intraday", intraday)):
        arms_dsr = {}
        for arm in sorted({r["arm"] for r in book["factors"]}):
            rows = [r for r in book["factors"] if r["arm"] == arm and r["state"] == "VALID"]
            srs = [r["perf"]["ls_base"]["validation"].get("daily_sr") for r in rows]
            best = max(rows, key=lambda r: r["perf"]["ls_base"]["validation"].get("sharpe") or -9, default=None)
            if best:
                v = best["perf"]["ls_base"]["validation"]
                arms_dsr[arm] = {"best_factor": best["factor_id"], **deflated(v.get("daily_sr") or 0, v["n"],
                                                                                v.get("skew") or 0, v.get("kurt") or 3, srs)}
        summary[f"dsr_{book_name}"] = arms_dsr
    for book in (daily["oo"], daily["cc"], intraday):
        for mm in book["multi"].values():
            for k in [k for k in mm if k.endswith("_net_series")]:
                mm.pop(k)
        book.pop("single", None)
    write_json(OUT / "paper_daily_oo.json", daily["oo"])
    write_json(OUT / "paper_daily_cc.json", daily["cc"])
    write_json(OUT / "paper_intraday.json", intraday)
    write_json(OUT / "paper_summary.json", summary)
    write_json(OUT / "b1_audit.json", b1)
    print(json.dumps({k: summary[k] for k in ("runtime_s", "b1_status_counts", "splits")}, default=str))


if __name__ == "__main__":
    main()
