"""China replication — validation and robustness of the two pre-specified primary portfolios (F-AB static_LS, dynamic_LS_refLS).

  python -m futures_alpha_graph.research.china_replication.robustness      (after evaluate.py)

  1. future-data perturbation test of all 39 factor expressions (values before a cut date must not change)
  2. synthetic known-answer test (planted signal must be recovered; inverse signal must lose)
  3. placebo: random scores and date-shuffled forward returns through the same portfolio code
  4. leave-one-asset-class-out, top-1% |return| days removed, year-by-year, asset-class and series PnL shares
  5. stationary block bootstrap of the primary Sharpe and the deflated Sharpe ratio (number of trials = all multi-factor configurations)
  6. Benjamini-Hochberg FDR over the single-factor tests
Outputs: reports/china_replication/CHINA_ROBUSTNESS.csv, CHINA_YEARLY.csv, artifacts/china_replication/robustness.json
"""
from __future__ import annotations

import math
import pickle

import numpy as np
import pandas as pd
from scipy import stats

from futures_alpha_graph.factors import dsl, paper_factors
from futures_alpha_graph.research.china_replication import evaluate, protocol
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json
from futures_alpha_graph.track1 import paper40

OUT = ARTIFACTS / "china_replication"
REP = PKG / "reports" / "china_replication"
RNG = np.random.default_rng(20261130)


def leak_test(D: dict, cfg40: dict, n_series: int = 4) -> dict:
    cut = D["idx"][len(D["idx"]) // 2]
    names = sorted(D["frames"], key=lambda c: -D["frames"][c].close.notna().sum())[:n_series]
    pert = {}
    for c in names:
        f = D["frames"][c].copy()
        later = f.start_utc > cut
        for col in ("open", "high", "low", "close", "volume", "amount", "spot", "basis", "prem", "open_interest", "adj_close", "ret"):
            f.loc[later, col] = f.loc[later, col] * RNG.uniform(0.5, 1.5, later.sum())
        pert[c] = f
    ev0, ev1 = dsl.Evaluator({c: D["frames"][c] for c in names}, D["idx"]), dsl.Evaluator(pert, D["idx"])
    bad = []
    for fac in cfg40["factors"]:
        if not fac["expr"]:
            continue
        for c in names:
            e = paper40.parse(paper_factors.instantiate(fac["expr"], c))
            a, b = ev0.eval(e), ev1.eval(e)
            a, b = a[a.index <= cut], b[b.index <= cut]
            if not np.allclose(a.fillna(0), b.fillna(0), rtol=1e-9, atol=1e-12):
                bad.append(f"{fac['factor_id']}:{c}")
    return {"cut": str(cut.date()), "series": names, "factors_tested": sum(1 for f in cfg40["factors"] if f["expr"]), "violations": bad, "pass": not bad}


def known_answer(D: dict) -> dict:
    idx = D["idx"]
    fw = D["fwd"]["T2"]
    M = D["U"]["CN-FULL"]
    noise = pd.DataFrame(RNG.standard_normal(fw.shape), index=fw.index, columns=fw.columns)
    planted = (fw.rank(axis=1, pct=True) + 3 * noise.rank(axis=1, pct=True)).where(M)   # weak positive signal
    out = {}
    for name, sc in (("planted", planted), ("inverse", -planted), ("random", noise.where(M))):
        W = pd.DataFrame(evaluate.weights(sc.to_numpy(float), False, 10), index=idx, columns=sc.columns)
        r = evaluate.returns(W, D, "T2")["net"]["C0"]
        out[name] = evaluate.perf(r.fillna(0))["sharpe"]
    out["pass"] = bool(out["planted"] > 1 and out["inverse"] < -1 and abs(out["random"]) < 1.5)
    return out


def placebo(D: dict, comp_static: pd.DataFrame, n: int = 100) -> dict:
    idx = D["idx"]
    M = D["U"]["CN-FULL"]
    rand_sr, shuf_sr = [], []
    W = pd.DataFrame(evaluate.weights(comp_static.to_numpy(float), False, 10), index=idx, columns=comp_static.columns)
    fw = D["fwd"]["T2"]
    for _ in range(n):
        sc = pd.DataFrame(RNG.standard_normal(fw.shape), index=idx, columns=fw.columns).where(M)
        Wr = pd.DataFrame(evaluate.weights(sc.to_numpy(float), False, 10), index=idx, columns=sc.columns)
        rand_sr.append(evaluate.perf((Wr * fw.fillna(0)).sum(axis=1))["sharpe"])
        perm = fw.iloc[RNG.permutation(len(fw))].set_index(fw.index)
        shuf_sr.append(evaluate.perf((W * perm.fillna(0)).sum(axis=1))["sharpe"])
    q = lambda x: {"p05": float(np.nanpercentile(x, 5)), "p50": float(np.nanmedian(x)), "p95": float(np.nanpercentile(x, 95)), "n": len(x)}
    return {"random_scores_T2_C0_full": q(rand_sr), "date_shuffled_returns_static_T2_C0_full": q(shuf_sr)}


def block_bootstrap_sharpe(r: pd.Series, block: int = 20, reps: int = 2000) -> dict:
    x = r.fillna(0).to_numpy()
    n = len(x)
    if n < 100 or x.std() == 0:
        return {"p05": None, "p50": None, "p95": None, "prob_le_0": None}
    srs = []
    for _ in range(reps):
        starts = RNG.integers(0, n, int(math.ceil(n / block)))
        s = np.concatenate([x[(a + np.arange(block)) % n] for a in starts])[:n]
        srs.append(s.mean() / s.std() * np.sqrt(252) if s.std() > 0 else 0)
    srs = np.array(srs)
    return {"p05": float(np.percentile(srs, 5)), "p50": float(np.median(srs)), "p95": float(np.percentile(srs, 95)), "prob_le_0": float((srs <= 0).mean())}


def deflated_sharpe(r: pd.Series, n_trials: int, sr_var_trials: float) -> float | None:
    """Bailey & Lopez de Prado (2014): P(true SR > max expected SR of n_trials noise strategies)."""
    x = r.dropna().to_numpy()
    if len(x) < 100 or x.std() == 0:
        return None
    sr = x.mean() / x.std()
    g3, g4 = stats.skew(x), stats.kurtosis(x, fisher=False)
    emax = np.sqrt(sr_var_trials) * ((1 - np.euler_gamma) * stats.norm.ppf(1 - 1 / n_trials) + np.euler_gamma * stats.norm.ppf(1 - 1 / (n_trials * np.e)))
    z = (sr - emax) * np.sqrt(len(x) - 1) / np.sqrt(1 - g3 * sr + (g4 - 1) / 4 * sr ** 2)
    return float(stats.norm.cdf(z))


def primary(D: dict, S: dict, cfg: dict, cfg40: dict, M: pd.DataFrame, tm: str, pk: str) -> dict:
    """Recompute the two primary portfolios inside a restricted universe M (polarity and dynamic signs re-derived there)."""
    idx = D["idx"]
    fids = [f["factor_id"] for f in cfg40["factors"] if f["expr"] and f["class"] in ("A", "B")]
    pol_w = evaluate.window(idx, *cfg["periods"][pk]["polarity"])
    zs, stat, dyn = {}, {}, {}
    for k in fids:
        s = S[k].where(M)
        W = pd.DataFrame(evaluate.weights(s.to_numpy(float), False, 10), index=idx, columns=s.columns)
        g = evaluate.returns(W, D, tm)["net"]["C0"]
        stat[k] = float(np.sign(g.reindex(pol_w).mean())) or 1.0
        dyn[k] = np.sign(g.fillna(0).cumsum().shift(evaluate.LAG[tm])).reindex(idx).fillna(0)
        zs[k] = evaluate.cs_z(s)
    out = {}
    for name, pol in (("static_LS", stat), ("dynamic_LS_refLS", dyn)):
        tot = cnt = None
        for k in fids:
            p = pd.Series(pol[k], index=idx) if np.isscalar(pol[k]) else pol[k]
            term, used = zs[k].mul(p, axis=0).fillna(0), zs[k].notna().mul((p != 0).astype(float), axis=0)
            tot = term if tot is None else tot + term
            cnt = used if cnt is None else cnt + used
        comp = (tot / cnt.replace(0, np.nan)).where(M)
        W = pd.DataFrame(evaluate.weights(comp.to_numpy(float), False, 10), index=idx, columns=comp.columns)
        out[name] = evaluate.returns(W, D, tm)
        out[name + "_W"] = W
        out[name + "_comp"] = comp
    return out


def main():
    cfg = protocol.check()
    from futures_alpha_graph.track1.paper40_eval import check_freeze
    cfg40 = check_freeze()
    D = evaluate.load("amount")
    S = evaluate.scores(D, cfg40, "measured")
    with open(OUT / "eval_cache.pkl", "rb") as fh:
        store = pickle.load(fh)
    res = {"generated_at": now_kst_iso(), "leak_test": leak_test(D, cfg40), "known_answer": known_answer(D)}
    print(res, flush=True)
    rows, yearly = [], []
    c3_parts = {}
    meta = D["meta"]
    full = D["U"]["CN-FULL"]
    for tm in ("T1", "T2"):
        for pk in ("PAPER_IS", "STRICT_OOS", "POST"):
            ev = evaluate.window(D["idx"], *cfg["periods"][pk]["eval"])
            base = primary(D, S, cfg, cfg40, full, tm, pk)
            if tm == "T2" and pk == "PAPER_IS":
                res["placebo"] = placebo(D, base["static_LS_comp"])
            for pname in ("static_LS", "dynamic_LS_refLS"):
                R = base[pname]
                W = base[pname + "_W"]
                fw = D["fwd"][tm].reindex_like(W).fillna(0)
                contrib = (W * fw).reindex(ev)
                by_cls = contrib.T.groupby(meta.asset_class.reindex(contrib.columns)).sum().T.sum()
                by_ser = contrib.sum().sort_values(ascending=False)
                tot = contrib.sum().sum()
                if tm == "T2" and pk in ("STRICT_OOS", "POST"):
                    c3_parts.setdefault(pname, []).append(R["net"]["C3"].reindex(ev).fillna(0))
                for ck in ("C0", "C1a", "C3"):
                    r = R["net"][ck].reindex(ev).fillna(0)
                    pr = evaluate.perf(r)
                    rec = {"timing": tm, "period": pk, "portfolio": pname, "cost": ck, "variant": "base", **{k: pr[k] for k in ("sharpe", "ann_geo", "t_nw", "mdd")}}
                    rows.append(rec)
                    cut = r.abs().quantile(0.99)
                    pr2 = evaluate.perf(r[r.abs() < cut])
                    rows.append({**rec, "variant": "drop_top1pct_abs_days", **{k: pr2[k] for k in ("sharpe", "ann_geo", "t_nw", "mdd")}})
                    if ck == "C0":
                        rows[-2]["max_asset_class_pnl_share"] = float(by_cls.abs().max() / by_cls.abs().sum()) if by_cls.abs().sum() > 0 else None
                        rows[-2]["top_asset_class"] = str(by_cls.abs().idxmax()) if len(by_cls) else None
                        rows[-2]["top5_series_pnl_share"] = float(by_ser.head(5).sum() / tot) if tot != 0 else None
                        rows[-2]["bootstrap"] = str(block_bootstrap_sharpe(r))
                for y, g in R["net"]["C0"].reindex(ev).fillna(0).groupby(ev.year):
                    pr = evaluate.perf(g)
                    yearly.append({"timing": tm, "period": pk, "portfolio": pname, "year": int(y), "sharpe": pr["sharpe"], "ann_arith": pr["ann_arith"],
                                   "net_C1a_sharpe": evaluate.perf(R["net"]["C1a"].reindex(g.index).fillna(0))["sharpe"]})
            if tm == "T2":
                for cls in sorted(meta.asset_class.dropna().unique()):
                    Mx = full & pd.DataFrame({c: meta.asset_class[c] != cls for c in full.columns}, index=full.index)
                    alt = primary(D, S, cfg, cfg40, Mx, tm, pk)
                    for pname in ("static_LS", "dynamic_LS_refLS"):
                        for ck in ("C0", "C1a"):
                            pr = evaluate.perf(alt[pname]["net"][ck].reindex(ev).fillna(0))
                            rows.append({"timing": tm, "period": pk, "portfolio": pname, "cost": ck, "variant": f"drop_{cls}",
                                         **{k: pr[k] for k in ("sharpe", "ann_geo", "t_nw", "mdd")}})
            print(tm, pk, flush=True)
    for pname, parts in c3_parts.items():
        pr = evaluate.perf(pd.concat(parts))
        rows.append({"timing": "T2", "period": "STRICT_OOS+POST", "portfolio": pname, "cost": "C3", "variant": "base",
                     **{k: pr[k] for k in ("sharpe", "ann_geo", "t_nw", "mdd")}})
    rob = pd.DataFrame(rows)
    # multiple testing: deflated Sharpe with all multi-factor configurations as trials; BH over single-factor tests
    multi = pd.read_csv(REP / "CHINA_MULTI_FACTOR_RESULTS.csv")
    srs = multi.C0_sharpe.dropna() / np.sqrt(252)
    n_trials = int(len(srs))
    for pname in ("static_LS", "dynamic_LS_refLS"):
        for tm in ("T1", "T2"):
            for pk in ("PAPER_IS", "STRICT_OOS", "POST"):
                key = ("PORT", pname, tm, pk)
                if key in store:
                    r = store[key]["net"]["C0"].reindex(evaluate.window(D["idx"], *cfg["periods"][pk]["eval"])).fillna(0)
                    res.setdefault("deflated_sharpe", {})[f"{pname}:{tm}:{pk}"] = deflated_sharpe(r, n_trials, float(srs.var()))
    res["n_trials_multi"] = n_trials
    single = pd.read_csv(REP / "CHINA_SINGLE_FACTOR_RESULTS.csv")
    bh = {}
    for (tm, pk), g in single.groupby(["timing", "period"]):
        t = g.LS_C0_t_nw.dropna()
        pv = 2 * (1 - stats.norm.cdf(t.abs()))
        o = np.sort(pv)
        m = len(o)
        thr = [o[i] for i in range(m) if o[i] <= 0.05 * (i + 1) / m]
        bh[f"{tm}:{pk}"] = {"tests": m, "bh_rejections_5pct": int(sum(pv <= (max(thr) if thr else -1))), "nominal_t_gt_2": int((t.abs() > 2).sum())}
    res["bh_single"] = bh
    REP.mkdir(parents=True, exist_ok=True)
    rob.to_csv(REP / "CHINA_ROBUSTNESS.csv", index=False, encoding="utf-8")
    pd.DataFrame(yearly).to_csv(REP / "CHINA_YEARLY.csv", index=False, encoding="utf-8")
    write_json(OUT / "robustness.json", res)
    print({k: v for k, v in res.items() if k not in ("bh_single",)})


if __name__ == "__main__":
    main()
