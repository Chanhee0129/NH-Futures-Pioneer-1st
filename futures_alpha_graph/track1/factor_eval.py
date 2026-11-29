"""Track 1 Phase 2 — re-evaluate the 43 existing factors on the NH connected panel (pre-registered in
configs/track1_phase2.json), separately for the full overseas universe and a commodity-only universe, plus an
old-vs-new comparison on common products and dates.

  python -m futures_alpha_graph.track1.factor_eval

Runs only when the integrity audit (track1/roll_audit.py) passes I1, I4, I5 and only on products whose roll sessions
are VERIFIED (I2). Roll sessions are set to missing returns; price levels fed to the factors are a point-in-time
return index (first price x cumulative roll-free returns), so no future roll gap leaks into past levels.
No LLM calls (B2 factors are read from the existing cache), no NH calls, no new factors, no selection.
"""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest.dsr import deflated
from futures_alpha_graph.factors import dsl, paper_factors
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json
from futures_alpha_graph.track1 import dataset as ds

T1 = ARTIFACTS / "track1_dataset"
OUT = T1 / "factor_eval"
REP = PKG / "reports" / "track1_dataset_audit"
CFG2 = read_json(PKG / "configs" / "track1_phase2.json")
EV = CFG2["evaluation"]
COMMODITY = {"ENERGY", "PRECIOUS_METALS", "INDUSTRIAL_METALS", "AGRICULTURE", "LIVESTOCK"}
MIN_N = 5
PPY = 252


def factors() -> list[tuple[str, dict]]:
    pilot = pd.read_csv(T1 / "quality" / "factor_pilot.csv")
    ok = set(pilot.loc[pilot.pilot_status == "COMPUTED", "factor_id"])
    b2 = read_json(ARTIFACTS / "paper" / "llm_factors_B2_daily.json", {}).get("factors", [])
    allf = [("B0", f) for f in paper_factors.b0_daily()] + [("B1", f) for f in paper_factors.b1_audit()] + [("B2", f) for f in b2]
    return [(g, f) for g, f in allf if f["factor_id"] in ok and f.get("expr")]


def close_only(expr: str) -> bool:
    e = expr.replace("adj_close", "CLOSEX")
    return not any(tok in e for tok in ("open", "high", "low", "amt(", "amount", "vwap"))


def integrity_gate() -> dict:
    ra = read_json(T1 / "quality" / "roll_audit.json", {})
    pilot = pd.read_csv(T1 / "quality" / "factor_pilot.csv")
    i5 = bool((pilot.loc[pilot.pilot_status == "COMPUTED", "lookahead_prefix_test"] == "PASS").all())
    g = {"I1": bool(ra.get("I1_settlement", {}).get("pass")), "I4": bool(ra.get("I4_cross_endpoint", {}).get("pass")),
         "I5": i5, "I4_excluded_products": ra.get("I4_cross_endpoint", {}).get("products_below_0_99", [])}
    g["I2_verified_products"] = [p for p in ra.get("I2_roll", {}).get("verified_products", []) if p not in set(g["I4_excluded_products"])]
    g["pass"] = g["I1"] and g["I4"] and g["I5"] and len(g["I2_verified_products"]) >= MIN_N
    return g


def build(regime: str, verified: list[str]):
    panel = pd.read_parquet(T1 / "panel" / "track1_panel_nh_d1d2.parquet")
    cat = pd.read_parquet(T1 / "contract_master" / "nh_product_catalog.parquet")
    fam = dict(zip(cat.market + ":" + cat.code, cat.underlying_id))
    cls = dict(zip(cat.market + ":" + cat.code, cat.asset_class))
    variant = "D1_OV_FULL" if regime == "FULL" else "D1_OV_CLOSE"
    base, nprior, notion = ds.pit_masks(panel, variant)
    lo, hi = pd.Timestamp(EV["regimes"][regime]["start"]), pd.Timestamp(EV["regimes"][regime]["end"])
    keep = [c for c in base.columns if c.split(":")[1] in set(verified)]
    elig = (base & (nprior >= 60))[keep]
    elig = elig[(elig.index >= lo) & (elig.index <= hi)]
    nt = notion.reindex(index=elig.index, columns=keep)
    # one member per exposure family: the eligible series with the largest trailing notional (information < t)
    member = pd.DataFrame(False, index=elig.index, columns=keep)
    for f, cols in pd.Series({c: fam.get(c) for c in keep}).groupby(lambda c: fam.get(c)).groups.items():
        cols = list(cols)
        if len(cols) == 1:
            member[cols[0]] = elig[cols[0]]
            continue
        sc = nt[cols].where(elig[cols])
        best = sc.idxmax(axis=1, skipna=True)
        for c in cols:
            member[c] = elig[c] & (best == c)
    roll = pd.read_parquet(T1 / "quality" / "roll_sessions.parquet")
    roll = roll[roll.status == "VERIFIED"]
    rolls = {p: set(pd.to_datetime(g.date)) for p, g in roll.groupby("product")}
    p = panel[(panel.market == "overseas") & panel.futuresname.isin([c.split(":")[1] for c in keep])].copy()
    p = p[(p.date >= lo - pd.Timedelta(days=500)) & (p.date <= hi) & (p.quality_status == "OK") & (p.close > 0)]
    frames, rets = {}, {}
    for code, g in p.groupby("futuresname"):
        g = g.sort_values("date").set_index("date")
        if regime == "CLOSE":
            g = g[g.index >= ds.CLOSE_ONLY_START - pd.Timedelta(days=0)]
        else:
            g = g[g.ohlc_regime == "FULL"]
        if len(g) < 80:
            continue
        r = np.log(g.close / g.close.shift())
        r[g.index.isin(rolls.get(code, set()))] = np.nan           # roll session: contract change, true return unknown
        idx_px = g.close.iloc[0] * np.exp(r.fillna(0).cumsum())     # point-in-time return index
        k = idx_px / g.close
        f = pd.DataFrame({"start_utc": g.index.tz_localize("UTC"), "open": g.open.to_numpy(), "high": g.high.to_numpy(),
                          "low": g.low.to_numpy(), "close": g.close.to_numpy(), "volume": g.volume.to_numpy(),
                          "amount": g.amount_proxy.to_numpy()})
        f["adj_close"] = idx_px.to_numpy()
        f["adj_open"], f["adj_high"], f["adj_low"] = (g.open * k).to_numpy(), (g.high * k).to_numpy(), (g.low * k).to_numpy()
        f["ret"] = r.to_numpy()
        frames[code] = f
        rets[code] = r
    codes = sorted(frames)
    idx = pd.DatetimeIndex(sorted(set().union(*[set(f.start_utc) for f in frames.values()])))
    R = pd.DataFrame({c: rets[c] for c in codes}).reindex(idx.tz_localize(None)).set_index(idx)
    M = member.rename(columns=lambda c: c.split(":")[1]).reindex(index=idx.tz_localize(None), columns=codes).fillna(False).set_index(idx)
    cost = {}
    nus = p.pivot_table(index="date", columns="futuresname", values="notional_usd_proxy").reindex(index=idx.tz_localize(None), columns=codes).ffill()
    px = p.pivot_table(index="date", columns="futuresname", values="close").reindex(index=idx.tz_localize(None), columns=codes).ffill()
    mult = pd.Series({c: float(cat.set_index("code").loc[c, "multiplier"]) for c in codes if c in set(cat.code)})
    tickv = pd.Series({c: float(cat.set_index("code").loc[c, "tick_value"]) if pd.notna(cat.set_index("code").loc[c, "tick_value"]) else np.nan
                       for c in codes if c in set(cat.code)})
    fxr = nus / (px * mult)                                          # USD per unit of quote currency
    c3 = (2.5 + tickv * fxr) / nus
    cost["C0"] = pd.DataFrame(0.0, index=idx, columns=codes)
    cost["C1a"] = pd.DataFrame(0.00025, index=idx, columns=codes)
    cost["C3"] = c3.set_index(idx).clip(upper=0.01)
    classes = pd.Series({c: cls.get("overseas:" + c) for c in codes})
    return frames, idx, R, M, cost, classes


def weights(sc: pd.DataFrame, long_only: bool) -> pd.DataFrame:
    a = sc.to_numpy(float)
    W = np.zeros_like(a)
    for i in range(a.shape[0]):
        ok = np.where(np.isfinite(a[i]))[0]
        n = len(ok)
        if n < MIN_N:
            continue
        k = max(1, int(np.floor(0.10 * n)))
        o = ok[np.argsort(a[i, ok], kind="mergesort")]
        W[i, o[-k:]] = 1.0 / k
        if not long_only:
            W[i, o[:k]] = -1.0 / k
    return pd.DataFrame(W, index=sc.index, columns=sc.columns)


def perf(r: pd.Series) -> dict:
    r = r.dropna()
    if len(r) < 20 or r.std() == 0:
        return {"n": int(len(r)), "ann_return": None, "sharpe": None, "t": None}
    eq = (1 + r.clip(lower=-0.999)).cumprod()
    return {"n": int(len(r)), "ann_return": float(r.mean() * PPY), "ann_vol": float(r.std() * np.sqrt(PPY)),
            "sharpe": float(r.mean() / r.std() * np.sqrt(PPY)), "t": float(r.mean() / r.std() * np.sqrt(len(r))),
            "max_drawdown": float((eq / eq.cummax() - 1).min()), "daily_sr": float(r.mean() / r.std()),
            "skew": float(r.skew()), "kurt": float(r.kurt() + 3)}


def rank_ic(sc: pd.DataFrame, fwd: pd.DataFrame) -> dict:
    a, b = sc.rank(axis=1), fwd.where(sc.notna()).rank(axis=1)
    ok = (sc.notna() & fwd.notna()).sum(axis=1) >= MIN_N
    ic = a[ok].corrwith(b[ok], axis=1).dropna()
    return {"mean": float(ic.mean()) if len(ic) else None, "n": int(len(ic)),
            "t": float(ic.mean() / ic.std() * np.sqrt(len(ic))) if len(ic) > 3 and ic.std() > 0 else None}


def evaluate(regime: str, verified: list[str], facs) -> tuple[list[dict], dict]:
    frames, idx, R, M, cost, classes = build(regime, verified)
    fwd = {"lag1": R.shift(-2), "lag0": R.shift(-1)}
    per = EV["periods"][regime]
    periods = {k: idx[(idx.tz_localize(None) >= pd.Timestamp(a)) & (idx.tz_localize(None) <= pd.Timestamp(b))] for k, (a, b) in per.items()}
    periods["all"] = idx[(idx.tz_localize(None) >= pd.Timestamp(EV["regimes"][regime]["start"]))]
    unis = {"ALL": M, "COMMODITY": M & pd.DataFrame({c: classes[c] in COMMODITY for c in M.columns}, index=M.index)}
    meta = {"regime": regime, "products": sorted(frames), "first": str(periods["all"][0].date()), "last": str(idx[-1].date()),
            "members_per_day": {u: {"median": float(m.sum(axis=1)[m.sum(axis=1) > 0].median()),
                                    "p10": float(m.sum(axis=1)[m.sum(axis=1) > 0].quantile(0.1)),
                                    "days_ge_min": int((m.sum(axis=1) >= MIN_N).sum())} for u, m in unis.items()},
            "commodity_products": sorted([c for c in frames if classes[c] in COMMODITY])}
    rows = []
    ev = dsl.Evaluator(frames, idx)
    for grp, f in facs:
        expr = f["expr"]
        if regime == "CLOSE" and not close_only(expr):
            rows += [{"regime": regime, "universe": u, "arm": grp, "factor_id": f["factor_id"], "state": "SKIPPED_NEEDS_OHLC_OR_AMOUNT"} for u in unis]
            continue
        try:
            sc_all = pd.DataFrame({c: ev.eval(dsl.parse(paper_factors.instantiate(expr, c))) for c in frames})
        except Exception as e:
            rows += [{"regime": regime, "universe": u, "arm": grp, "factor_id": f["factor_id"], "state": "EVALUATION_ERROR", "error": str(e)[:100]} for u in unis]
            continue
        for u, m in unis.items():
            sc = sc_all.where(m)
            rec = {"regime": regime, "universe": u, "arm": grp, "factor_id": f["factor_id"], "state": "EVALUATED",
                   "uses_volume": "volume" in expr or "vol(" in expr, "uses_amount_proxy": "amt(" in expr or "amount" in expr,
                   "n_products_mean": float(sc.notna().sum(axis=1)[sc.notna().sum(axis=1) > 0].mean()) if sc.notna().any().any() else 0.0}
            for side in ("ls", "lo"):
                W = weights(sc, long_only=(side == "lo"))
                turn = W.diff().abs()
                turn.iloc[0] = W.iloc[0].abs()
                for lag, fw in fwd.items():
                    gross = (W * np.expm1(fw.fillna(0))).sum(axis=1)
                    for ck in (("C0", "C1a", "C3") if lag == "lag1" else ("C0",)):
                        cr = cost[ck].reindex_like(W)
                        net = gross - (turn * cr.fillna(cr.stack().median())).sum(axis=1)
                        active = (W != 0).any(axis=1)
                        for pk, pidx in periods.items():
                            pr = perf(net[active].reindex(pidx).dropna())
                            for mk in ("ann_return", "sharpe", "t", "max_drawdown", "n", "daily_sr", "skew", "kurt"):
                                rec[f"{side}_{lag}_{ck}_{pk}_{mk}"] = pr.get(mk)
                rec[f"{side}_turnover"] = float(turn.sum(axis=1)[(W != 0).any(axis=1)].mean()) if (W != 0).any().any() else None
            ic = rank_ic(sc, fwd["lag1"])
            rec["rank_ic_lag1_mean"], rec["rank_ic_lag1_t"], rec["rank_ic_n"] = ic["mean"], ic["t"], ic["n"]
            rows.append(rec)
    return rows, meta


def bh(p: pd.Series) -> pd.Series:
    p = p.dropna().sort_values()
    m = len(p)
    q = (p * m / np.arange(1, m + 1)).iloc[::-1].cummin().iloc[::-1].clip(upper=1)
    return q


def old_vs_new(verified: list[str], facs) -> tuple[list[dict], dict]:
    from futures_alpha_graph.research.track_a import build_frames
    old, _, _ = build_frames("OV")
    frames, idx, R, M, cost, classes = build("FULL", verified)
    common = sorted(set(old) & set(frames))
    if len(common) < MIN_N:
        return [], {"common_products": common, "status": "TOO_FEW_COMMON_PRODUCTS"}
    o_idx = pd.DatetimeIndex(sorted(set().union(*[set(old[c].start_utc) for c in common])))
    dates = o_idx.intersection(idx)
    fo = {c: old[c] for c in common}
    fn = {c: frames[c] for c in common}
    # old returns: close-to-close on the same contract (stitched symbol), new: roll-masked connected
    ro = {}
    for c in common:
        s = old[c].set_index("start_utc").reindex(o_idx)
        ro[c] = np.log(s.close / s.close.shift()).where(s.symbol == s.symbol.shift())
    RO = pd.DataFrame(ro).reindex(dates)
    RN = R[common].reindex(dates)
    corr = {c: float(RO[c].corr(RN[c])) for c in common if RO[c].notna().sum() > 20 and RN[c].notna().sum() > 20}
    eo, en = dsl.Evaluator(fo, o_idx), dsl.Evaluator(fn, idx)
    rows = []
    for grp, f in facs:
        try:
            so = pd.DataFrame({c: eo.eval(dsl.parse(paper_factors.instantiate(f["expr"], c))) for c in common}).reindex(dates)
            sn = pd.DataFrame({c: en.eval(dsl.parse(paper_factors.instantiate(f["expr"], c))) for c in common}).reindex(dates)
        except Exception as e:
            rows.append({"factor_id": f["factor_id"], "arm": grp, "state": "EVALUATION_ERROR", "error": str(e)[:100]})
            continue
        both = so.notna() & sn.notna()
        so, sn = so.where(both), sn.where(both)
        ok = both.sum(axis=1) >= MIN_N
        rc_ = so[ok].rank(axis=1).corrwith(sn[ok].rank(axis=1), axis=1).dropna()
        rec = {"factor_id": f["factor_id"], "arm": grp, "state": "COMPARED", "dates": int(ok.sum()),
               "score_rank_corr_mean": float(rc_.mean()) if len(rc_) else None}
        for name, sc, rr in (("old", so, RO), ("new", sn, RN)):
            W = weights(sc, long_only=False)
            net = (W * np.expm1(rr.shift(-2).fillna(0))).sum(axis=1)[(W != 0).any(axis=1)]
            pr = perf(net)
            rec[f"{name}_ls_lag1_C0_ann_return"], rec[f"{name}_ls_lag1_C0_sharpe"], rec[f"{name}_ls_lag1_C0_n"] = pr["ann_return"], pr["sharpe"], pr["n"]
        rows.append(rec)
    meta = {"common_products": common, "common_dates": int(len(dates)), "first": str(dates[0].date()) if len(dates) else None,
            "last": str(dates[-1].date()) if len(dates) else None, "daily_return_corr": corr,
            "daily_return_corr_median": float(np.median(list(corr.values()))) if corr else None,
            "note": "old = Track A OV data (NH per-contract chart-daily stitched by volume, returns only within one contract); new = NH connected with verified roll sessions masked"}
    return rows, meta


def main():
    t0 = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    gate = integrity_gate()
    summary = {"generated_at": now_kst_iso(), "integrity_gate": gate, "llm_calls": 0, "nh_calls": 0,
               "design": "configs/track1_phase2.json (pre-registered)"}
    if not gate["pass"]:
        summary["status"] = "NOT_RUN_INTEGRITY_FAILED"
        write_json(OUT / "summary.json", summary)
        print("integrity gate failed:", gate)
        return
    facs = factors()
    rows, metas = [], {}
    for regime in ("FULL", "CLOSE"):
        r, m = evaluate(regime, gate["I2_verified_products"], facs)
        rows += r
        metas[regime] = m
        print(regime, len(r), m["members_per_day"], round(time.time() - t0), "s", flush=True)
    df = pd.DataFrame(rows)
    ev_ = df[df.state == "EVALUATED"].copy()
    tcol = "ls_lag1_C3_all_t"
    from scipy.stats import norm
    ev_["p_two_sided"] = 2 * (1 - norm.cdf(ev_[tcol].abs()))
    ev_["bh_q"] = bh(ev_["p_two_sided"]).reindex(ev_.index)
    df.loc[ev_.index, "p_two_sided"], df.loc[ev_.index, "bh_q"] = ev_["p_two_sided"], ev_["bh_q"]
    df.to_csv(REP / "TRACK1_FACTOR_REEVALUATION.csv", index=False, encoding="utf-8")
    agg = {}
    for (regime, u), g in ev_.groupby(["regime", "universe"]):
        s = g["ls_lag1_C3_all_sharpe"]
        best = g.loc[s.idxmax()] if s.notna().any() else None
        dsr = None
        if best is not None:
            dsr = deflated(best["ls_lag1_C3_all_daily_sr"] or 0, int(best["ls_lag1_C3_all_n"] or 0), best["ls_lag1_C3_all_skew"] or 0,
                           best["ls_lag1_C3_all_kurt"] or 3, g["ls_lag1_C3_all_daily_sr"].dropna().tolist())
        agg[f"{regime}:{u}"] = {
            "factors_evaluated": int(len(g)),
            "median_sharpe_ls_C3": float(s.median()) if s.notna().any() else None,
            "share_abs_t_gt_2_ls_C3": float((g[tcol].abs() > 2).mean()),
            "n_positive_t_gt_2_ls_C3": int((g[tcol] > 2).sum()), "n_negative_t_lt_minus2_ls_C3": int((g[tcol] < -2).sum()),
            "n_bh_q_lt_0_10": int((g["bh_q"] < 0.10).sum()),
            "best_factor": best["factor_id"] if best is not None else None,
            "best_sharpe_ls_C3": float(s.max()) if s.notna().any() else None, "best_dsr": dsr,
            "median_sharpe_ls_C0": float(g["ls_lag1_C0_all_sharpe"].median()),
            "median_sharpe_ls_lag0_C0": float(g["ls_lag0_C0_all_sharpe"].median()),
            "median_rank_ic": float(g["rank_ic_lag1_mean"].median()) if g["rank_ic_lag1_mean"].notna().any() else None}
    ovn, ovn_meta = old_vs_new(gate["I2_verified_products"], facs)
    pd.DataFrame(ovn).to_csv(REP / "TRACK1_OLD_VS_NEW_COMPARISON.csv", index=False, encoding="utf-8")
    summary |= {"status": "EVALUATED", "regimes": metas, "aggregate": agg, "old_vs_new": ovn_meta,
                "tests_total": int(len(ev_)), "runtime_s": round(time.time() - t0, 1),
                "verdict_note": EV["verdict_note"]}
    write_json(OUT / "summary.json", summary)
    print(json.dumps(agg, default=str)[:3000])


if __name__ == "__main__":
    main()
