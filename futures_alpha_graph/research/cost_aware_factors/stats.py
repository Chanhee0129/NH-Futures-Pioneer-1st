"""Cost-aware factors — pre-registered hypothesis tests H1-H5 and multiple-testing control.

  python -m futures_alpha_graph.research.cost_aware_factors.stats
Outputs: EXPERIMENT_GROUP_COMPARISON.csv, ASSET_CLASS_COMPARISON.csv, HYPOTHESIS_TESTS.json (artifacts + reports),
         STATISTICAL_TEST_REPORT.md is written by report.py from HYPOTHESIS_TESTS.json.
Conventions: intention-to-treat (ITT) for Sharpe metrics = every generated factor counts, an invalid one as 0
(no trade); turnover and break-even cost are only defined for evaluated factors (an invalid factor does not trade,
so counting it as zero turnover would reward invalid output) and use valid factors.
"""
from __future__ import annotations

import json
import math
import pickle

import numpy as np
import pandas as pd
from scipy import stats as sps

from futures_alpha_graph.research.cost_aware_factors import protocol
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json

OUT = ARTIFACTS / "cost_aware_factors"
REP = PKG / "reports" / "cost_aware_factors"
RNG = np.random.default_rng(20261130)
GROUPS = ["B0", "B1", "B2", "B3", "B4", "R0"]


def load():
    V = pd.read_csv(REP / "FACTOR_VALIDATION_RESULTS.csv")
    BT = pd.read_csv(REP / "FACTOR_BACKTEST_RESULTS.csv")
    IC = pd.read_csv(REP / "FACTOR_IC_RESULTS.csv")
    WF = pd.read_csv(REP / "WALK_FORWARD_RESULTS.csv")
    return V, BT, IC, WF


def metric_table(V, BT, IC, policy="P0") -> pd.DataFrame:
    e4 = BT[BT.is_E4 & (BT.policy == policy)].set_index("factor_id")
    t = V[["factor_id", "experiment_group", "class", "valid", "evaluated"]].copy().set_index("factor_id")
    for c in ["sharpe_gross", "sharpe_C3", "sharpe_C4", "ann_C3", "turnover", "holding_days", "breakeven_bp", "mdd_C3",
              "folds_positive_C3", "gross_exposure", "nw_t_C3", "nw_t_gross", "max_instrument_pnl_share"]:
        t[c] = e4[c].reindex(t.index)
    ic = IC.set_index("factor_id")
    for c in ["hist_rank_ic", "hist_ic", "hist_icir", "direction_agreement_share", "signal_autocorr_lag1"]:
        t[c] = ic[c].reindex(t.index)
    return t.reset_index()


def itt(t: pd.DataFrame, col: str) -> pd.Series:
    """Invalid or unevaluated factor = 0 (no trade)."""
    return t[col].where(t.valid.astype(bool), 0.0).fillna(0.0)


def perm_test(t: pd.DataFrame, a: str, b: str, values: pd.Series, n: int = 10000, greater: bool = True) -> dict:
    """One-sided permutation test of median(a) - median(b), labels permuted within class."""
    sub = t[t.experiment_group.isin([a, b])].copy()
    sub["v"] = values.reindex(sub.index)
    sub = sub.dropna(subset=["v"])
    if sub.experiment_group.nunique() < 2:
        return {"n_a": 0, "n_b": 0, "p": None}
    obs = sub[sub.experiment_group == a].v.median() - sub[sub.experiment_group == b].v.median()
    labels = sub.experiment_group.to_numpy()
    classes = sub["class"].to_numpy()
    v = sub.v.to_numpy()
    cnt = 0
    for _ in range(n):
        lab = labels.copy()
        for c in np.unique(classes):
            m = classes == c
            lab[m] = RNG.permutation(lab[m])
        d = np.median(v[lab == a]) - np.median(v[lab == b])
        cnt += d >= obs if greater else d <= obs
    return {"n_a": int((labels == a).sum()), "n_b": int((labels == b).sum()), "median_a": float(sub[sub.experiment_group == a].v.median()),
            "median_b": float(sub[sub.experiment_group == b].v.median()), "diff": float(obs), "p_one_sided": float((cnt + 1) / (n + 1))}


def bh(p: np.ndarray, q: float = 0.10) -> np.ndarray:
    p = np.asarray(p, float)
    o = np.argsort(p)
    m = len(p)
    thr = q * (np.arange(1, m + 1)) / m
    ok = p[o] <= thr
    k = np.max(np.where(ok)[0]) + 1 if ok.any() else 0
    res = np.zeros(m, bool)
    res[o[:k]] = True
    return res


def stationary_bootstrap_idx(T: int, mean_block: int = 10) -> np.ndarray:
    idx = np.empty(T, int)
    idx[0] = RNG.integers(T)
    p = 1.0 / mean_block
    for t in range(1, T):
        idx[t] = RNG.integers(T) if RNG.random() < p else (idx[t - 1] + 1) % T
    return idx


def reality_check(M: np.ndarray, reps: int = 2000) -> dict:
    """White (2000) reality check: H0 best strategy has mean <= 0. M is T x K of daily net returns."""
    T, K = M.shape
    mu = M.mean(axis=0)
    stat = math.sqrt(T) * mu.max()
    D = M - mu
    cnt = 0
    for _ in range(reps):
        i = stationary_bootstrap_idx(T)
        cnt += math.sqrt(T) * D[i].mean(axis=0).max() >= stat
    return {"K": int(K), "T": int(T), "best_mean_daily": float(mu.max()), "best_ann_sharpe": float(mu.max() / M[:, mu.argmax()].std() * math.sqrt(252)),
            "p_value": float((cnt + 1) / (reps + 1))}


def deflated_sharpe(sr_ann: float, n_obs: int, n_trials: int, skew: float = 0.0, kurt: float = 3.0, sr_var_trials: float | None = None) -> float:
    """Bailey & Lopez de Prado (2014). SR in annual units, converted to per-period."""
    sr = sr_ann / math.sqrt(252)
    v = sr_var_trials if sr_var_trials is not None else (1.0 / 252)
    em = 0.5772156649
    z = lambda x: sps.norm.ppf(x)
    sr0 = math.sqrt(v) * ((1 - em) * z(1 - 1 / n_trials) + em * z(1 - 1 / (n_trials * math.e))) if n_trials > 1 else 0.0
    den = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr ** 2))
    return float(sps.norm.cdf((sr - sr0) * math.sqrt(n_obs - 1) / den))


def summarise(t: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    rows = []
    for key, g in t.groupby(by):
        key = key if isinstance(key, tuple) else (key,)
        ev = g[g.valid.astype(bool)]
        rows.append(dict(zip(by, key)) | {
            "factors": len(g), "valid": int(g.valid.sum()), "valid_rate": round(float(g.valid.mean()), 3),
            "mean_rank_ic_valid": ev.hist_rank_ic.mean(), "median_gross_sharpe_ITT": float(itt(g, "sharpe_gross").median()),
            "median_net_sharpe_C3_ITT": float(itt(g, "sharpe_C3").median()), "mean_net_sharpe_C3_valid": ev.sharpe_C3.mean(),
            "median_gross_sharpe_valid": ev.sharpe_gross.median(), "median_net_sharpe_C3_valid": ev.sharpe_C3.median(),
            "median_net_ann_return_C3_valid": ev.ann_C3.median(), "median_turnover_valid": ev.turnover.median(),
            "median_holding_days_valid": ev.holding_days.median(), "median_breakeven_bp_valid": ev.breakeven_bp.median(),
            "median_mdd_C3_valid": ev.mdd_C3.median(), "share_positive_net_C3_ITT": float((itt(g, "sharpe_C3") > 0).mean()),
            "share_pass_C4_ITT": float((itt(g, "sharpe_C4") > 0).mean()),
            "direction_agreement_valid": ev.direction_agreement_share.mean(),
            "nh_computable_valid": int(ev.get("nh_ok", pd.Series(False, index=ev.index)).sum())})
    return pd.DataFrame(rows)


def run():
    cfg = protocol.load(require_frozen=True)
    V, BT, IC, WF = load()
    V["nh_ok"] = ~V.nh_computability.fillna("").str.startswith("NOT_NH") & V.valid.astype(bool)
    t0 = metric_table(V, BT, IC, "P0")
    t0["nh_ok"] = V.set_index("factor_id").nh_ok.reindex(t0.factor_id).to_numpy()
    t2 = metric_table(V, BT, IC, "P2")
    t2["nh_ok"] = t0["nh_ok"].to_numpy()
    res = {"generated_at": now_kst_iso(), "conventions": __doc__.split("Conventions:")[1].strip()}
    llm = t0[t0.experiment_group.isin(["B2", "B3", "B4"])]
    # H1
    res["H1"] = {"primary_gross_sharpe_ITT": perm_test(t0, "B3", "B2", itt(t0, "sharpe_gross")),
                 "validity_rate": {a: float(llm[llm.experiment_group == a].valid.mean()) for a in ("B2", "B3", "B4")},
                 "validity_fisher_B3_vs_B2": None,
                 "abs_rank_ic_valid": perm_test(t0, "B3", "B2", t0.hist_rank_ic.abs().where(t0.valid.astype(bool))),
                 "direction_agreement_valid": perm_test(t0, "B3", "B2", t0.direction_agreement_share.where(t0.valid.astype(bool)))}
    a = llm[llm.experiment_group == "B3"].valid.astype(bool)
    b = llm[llm.experiment_group == "B2"].valid.astype(bool)
    res["H1"]["validity_fisher_B3_vs_B2"] = float(sps.fisher_exact([[a.sum(), (~a).sum()], [b.sum(), (~b).sum()]], alternative="greater")[1])
    # H2 (primary)
    res["H2"] = {"primary_net_sharpe_C3_P0_ITT": perm_test(t0, "B4", "B3", itt(t0, "sharpe_C3")),
                 "turnover_P0_valid_lower": perm_test(t0, "B4", "B3", t0.turnover.where(t0.valid.astype(bool)), greater=False),
                 "breakeven_P0_valid_higher": perm_test(t0, "B4", "B3", t0.breakeven_bp.where(t0.valid.astype(bool))),
                 "net_sharpe_C3_P2_ITT": perm_test(t2, "B4", "B3", itt(t2, "sharpe_C3")),
                 "net_sharpe_C3_P0_valid_only": perm_test(t0, "B4", "B3", t0.sharpe_C3.where(t0.valid.astype(bool))),
                 "declared_holding_days_median": {a: float(pd.to_numeric(pd.read_csv(REP / "ALL_FACTORS.csv").query("experiment_group == @a").suggested_holding_days, errors="coerce").median()) for a in ("B2", "B3", "B4")},
                 "B4_vs_B2_net_sharpe_C3_P0_ITT": perm_test(t0, "B4", "B2", itt(t0, "sharpe_C3"))}
    # H3: class-specific vs generic B1 on the same class (P2, valid)
    t3 = t2.copy()
    meta = pd.read_csv(REP / "ALL_FACTORS.csv").set_index("factor_id")
    spec = t3.experiment_group.isin(["B3", "B4"]) | ((t3.experiment_group == "B0") & ~t3.factor_id.str.contains("@"))
    t3["experiment_group"] = np.where(spec, "SPEC", np.where(t3.experiment_group == "B1", "GEN", "OTHER"))
    res["H3"] = {"net_sharpe_C3_P2_valid": perm_test(t3, "SPEC", "GEN", t3.sharpe_C3.where(t3.valid.astype(bool))),
                 "by_class": {c: perm_test(t3[t3["class"] == c], "SPEC", "GEN", t3[t3["class"] == c].sharpe_C3.where(t3[t3["class"] == c].valid.astype(bool)), n=4000)
                              for c in "ABCD"}}
    # H4: single stocks
    d0 = t0[(t0["class"] == "D") & t0.valid.astype(bool) & t0.sharpe_C3.notna()]
    rho = sps.spearmanr(d0.signal_autocorr_lag1, d0.sharpe_C3, nan_policy="omit") if len(d0) > 5 else None
    pv = BT[BT.is_E4 & (BT["class"] == "D")].pivot_table(index="factor_id", columns="policy", values="sharpe_C3")
    pv = pv.loc[pv.index.isin(d0.factor_id)]
    def wil(x, y):
        dd = (pv[x] - pv[y]).dropna()
        return {"n": int(len(dd)), "median_diff": float(dd.median()) if len(dd) else None,
                "p_one_sided": float(sps.wilcoxon(dd, alternative="greater").pvalue) if len(dd) > 5 and (dd != 0).any() else None}
    res["H4"] = {"spearman_autocorr_vs_net_sharpe": None if rho is None else {"rho": float(rho.statistic), "p": float(rho.pvalue), "n": int(len(d0))},
                 "P1_20_vs_P0": wil("P1_20", "P0"), "P2_vs_P0": wil("P2", "P0"), "P3_vs_P0": wil("P3", "P0"),
                 "median_net_sharpe_by_policy_D_valid": pv.median().round(3).to_dict()}
    # H5: sign stability across test folds (P0, E4, C3)
    w = WF[WF.is_E4 & (WF.policy == "P0")].pivot_table(index="factor_id", columns="fold", values="test_sharpe_C3")
    stab = w.apply(lambda r: max((r.dropna() > 0).sum(), (r.dropna() < 0).sum()) >= 3 if r.notna().sum() == 4 else np.nan, axis=1)
    grp = V.set_index("factor_id").experiment_group
    sv = pd.DataFrame({"stable": stab, "g": grp.reindex(stab.index)}).dropna()
    econ = sv[sv.g.isin(["B0", "B2", "B3", "B4"])].stable.astype(bool)
    rnd = sv[sv.g == "R0"].stable.astype(bool)
    res["H5"] = {"share_stable_economic": float(econ.mean()) if len(econ) else None, "share_stable_random": float(rnd.mean()) if len(rnd) else None,
                 "n_economic": int(len(econ)), "n_random": int(len(rnd)),
                 "fisher_p_one_sided": float(sps.fisher_exact([[econ.sum(), (~econ).sum()], [rnd.sum(), (~rnd).sum()]], alternative="greater")[1]) if len(rnd) and len(econ) else None,
                 "share_stable_by_group": sv.groupby("g").stable.mean().round(3).to_dict()}
    # multiple testing: BH over factor-level HAC t of net returns (E4, C3, P0)
    ev = t0[t0.valid.astype(bool) & t0.nw_t_C3.notna()].copy()
    ev["p_two_sided"] = 2 * (1 - sps.norm.cdf(ev.nw_t_C3.abs()))
    ev["p_one_sided_pos"] = 1 - sps.norm.cdf(ev.nw_t_C3)
    ev["bh_sig_pos"] = bh(ev.p_one_sided_pos.to_numpy(), 0.10)
    res["multiple_testing"] = {"tests": int(len(ev)), "nominal_p05_positive": int((ev.p_one_sided_pos < 0.05).sum()),
                               "bh_q10_positive": int(ev.bh_sig_pos.sum()),
                               "bh_significant": ev[ev.bh_sig_pos][["factor_id", "experiment_group", "class", "sharpe_C3", "nw_t_C3"]].to_dict("records")}
    ev[["factor_id", "experiment_group", "class", "sharpe_C3", "nw_t_C3", "p_one_sided_pos", "bh_sig_pos"]].to_csv(REP / "FACTOR_MULTIPLE_TESTING.csv", index=False)
    # reality check over all P0 E4 net series (valid factors)
    with open(OUT / "eval_daily.pkl", "rb") as fh:
        daily = pickle.load(fh)["daily"]
    keys = [k for k in daily if k[1] == "P0" and k[0] in set(ev.factor_id)]
    if keys:
        M = pd.concat({k[0]: daily[k]["hist"]["C3"] for k in keys}, axis=1).fillna(0.0).to_numpy(float)
        res["reality_check_P0_C3"] = reality_check(M)
    keys2 = [k for k in daily if k[0] in set(ev.factor_id)]
    if keys2:
        M2 = pd.concat({f"{k[0]}|{k[1]}": daily[k]["hist"]["C3"] for k in keys2}, axis=1).fillna(0.0).to_numpy(float)
        res["reality_check_all_policies_C3"] = reality_check(M2, reps=1000)
    write_json(OUT / "hypothesis_tests.json", res)
    (REP / "HYPOTHESIS_TESTS.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    # comparison tables
    for t, pol in ((t0, "P0"), (t2, "P2")):
        t["policy"] = pol
    G = pd.concat([summarise(t0, ["experiment_group"]).assign(policy="P0"), summarise(t2, ["experiment_group"]).assign(policy="P2")])
    G.to_csv(REP / "EXPERIMENT_GROUP_COMPARISON.csv", index=False)
    C = pd.concat([summarise(t0, ["class", "experiment_group"]).assign(policy="P0"), summarise(t2, ["class", "experiment_group"]).assign(policy="P2")])
    C.to_csv(REP / "ASSET_CLASS_COMPARISON.csv", index=False)
    print(json.dumps({k: res[k] for k in ("H1", "H2")}, indent=1, default=str)[:3000])
    print(json.dumps(res.get("multiple_testing", {}), default=str)[:800], res.get("reality_check_P0_C3"))


if __name__ == "__main__":
    run()
