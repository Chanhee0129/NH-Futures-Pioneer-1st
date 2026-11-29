"""Phase 3 (efl-phase3-explore-v1, configs/phase3_design.json) — research on data.go.kr ETF / stock-futures data.

  * H1-v2 extension arms E0..E4 (momentum, size, disclosed futures share, intraday liquidity, GPT operating rules)
    + incremental-information regressions + ex-post creation/redemption regression.
  * R0 extension to ACE / SOL funds that have both an official NAV (data.go.kr) and a disclosed futures exposure.
  * H3-v2: does the treated-stock reversal scale with reset intensity (AUM-sized)?
The registered H1-v2 / H2-v2 runs live in research/phase2_flow.py and are not changed here. Everything here is
EXPLORATORY (RETROSPECTIVE); no output can select a trading strategy. No LLM calls, no orders.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf

from etf_flow_lab.data.collectors.nh_controls import TREATED
from etf_flow_lab.quant.costs import MODELS, cost_per_side
from etf_flow_lab.research.stats import block_bootstrap_mean_ci, hac_ols, holm
from etf_flow_lab.settings import ARTIFACTS, CONFIGS, now_kst_iso, read_json, sha256_file, write_json

DATA = ARTIFACTS / "data"
OUT = ARTIFACTS / "research"
DESIGN = read_json(CONFIGS / "phase3_design.json")
SEED = {e["code"]: e for e in read_json(CONFIGS / "etf_universe_seed.json")["etfs"]}
ARMS = ("E0_momentum", "E1_size", "E2_disclosed", "E3_liquidity", "E4_gpt_rules")


# ------------------------------------------------------------------------------------------------ inputs
def _minutes(stock: str) -> pd.DataFrame:
    for folder in ("nh_controls", "nh"):
        p = DATA / folder / "minute" / f"{stock}_CONT.parquet"
        if p.exists():
            return pd.read_parquet(p)
    return pd.DataFrame()


def gpt_exec_share_rules() -> dict:
    """etf_code -> 'FUTURES' | 'MIXED' from the reused GPT-6 Luna D2 extraction (no new calls); seed fallback."""
    rules = {}
    p = ARTIFACTS / "disclosures" / "DISCLOSURE_EXTRACTIONS.jsonl"
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []
    for r in rows:
        if r.get("method") != "D2:gpt-6-luna":
            continue
        f = {k: (v.get("value") if isinstance(v, dict) else v) for k, v in r["fields"].items()}
        fut = f.get("futures_usage_type") == "FUTURES_MAIN" or f.get("benchmark_type") == "FUTURES"
        rules[r["etf_code"]] = {"rule": "FUTURES" if fut else "MIXED", "source": "GPT-6 Luna D2"}
    for c, s in SEED.items():
        rules.setdefault(c, {"rule": "FUTURES" if s.get("benchmark_type") == "FUTURES" else "MIXED",
                             "source": "seed benchmark_type (no GPT extraction)"})
    return rules


def _shares_for_day(ee: pd.DataFrame, rules: dict) -> dict[str, pd.Series]:
    disclosed = ee["fut_share"]
    same_dir = ee["leverage"].map({L: ee.loc[ee["leverage"] == L, "fut_share"].mean() for L in (2, -2)})
    s1 = disclosed.fillna(same_dir).fillna(0.0)
    gpt = pd.Series([1.0 if rules.get(c, {}).get("rule") == "FUTURES" else np.nan for c in ee["etf_code"]],
                    index=ee.index).fillna(s1)
    return {"E1_size": pd.Series(1.0, index=ee.index), "E2_disclosed": s1, "E4_gpt_rules": gpt}


def h1_ext_features(etf: pd.DataFrame, und: str, rules: dict) -> pd.DataFrame:
    m = _minutes(und)
    a, b = DESIGN["h1v2_ext"]["window"]
    m = m[(m["date"] >= a) & (m["date"] <= b)]
    exp = pd.read_parquet(DATA / "exposure_panel.parquet")
    exp = exp[exp["underlying"] == und][["etf_code", "pdf_date", "fut_share"]]
    e = etf[etf["underlying"] == und].sort_values(["etf_code", "date"]).copy()
    e["aum_prev"] = e.groupby("etf_code")["aum"].shift(1)                 # t-1 end-of-day, published t (before 13:00)
    e["shares_next"] = e.groupby("etf_code")["shares"].shift(-1)
    e["creation_krw_ex_post"] = (e["shares_next"] - e["shares"]) * e["nav"]  # ordered on t, listed t+1: EX POST
    e = e.merge(exp.rename(columns={"pdf_date": "date"}), on=["etf_code", "date"], how="left")
    e["fut_share"] = e.groupby("etf_code")["fut_share"].ffill()
    rows, prev_auction, vol_hist = [], None, []
    for d, g in m.groupby("date"):
        g = g.set_index("hhmm")
        last = g.index.max()
        auction = g.loc[last, "close"] if last in ("1545", "1645") else None
        shift = 1 if last == "1645" else 0
        k = lambda hm: f"{int(hm[:2]) + shift:02d}{hm[2:]}"
        day_vol = float(g["volume"].sum())
        if prev_auction and auction and all(k(x) in g.index for x in ("1459", "1501", "1533", "1519")):
            f_t = g.loc[k("1459"), "close"]
            r_t = f_t / prev_auction - 1
            vol_to_t = float(g[g.index <= k("1459")]["volume"].sum())
            ee = e[e["date"] == d]
            adv = np.mean(vol_hist[-20:]) if len(vol_hist) >= 10 else np.nan
            base = ee["leverage"] * (ee["leverage"] - 1) * ee["aum_prev"]
            rec = {"date": d, "underlying": und, "r_T": r_t, "price": f_t, "entry": g.loc[k("1501"), "open"],
                   "exit": g.loc[k("1533"), "close"], "fwd": g.loc[k("1533"), "close"] / g.loc[k("1501"), "open"] - 1,
                   "press": auction / g.loc[k("1519"), "close"] - 1, "adv20": adv, "vol_to_T": vol_to_t,
                   "funds_with_aum": int(ee["aum_prev"].notna().sum()), "aum_prev_total": float(ee["aum_prev"].sum())}
            for arm, share in _shares_for_day(ee, rules).items():
                rec[f"demand_{arm}"] = float((base * r_t * share).sum() / (f_t * 10))
            s1 = _shares_for_day(ee, rules)["E2_disclosed"]
            rec["creation_contracts_ex_post"] = float((ee["leverage"] * ee["creation_krw_ex_post"] * s1).sum()
                                                      / (f_t * 10))
            rec["p_E1_size"] = rec["demand_E1_size"] / adv if adv else np.nan
            rec["p_E2_disclosed"] = rec["demand_E2_disclosed"] / adv if adv else np.nan
            rec["p_E3_liquidity"] = rec["demand_E2_disclosed"] / vol_to_t if vol_to_t else np.nan
            rec["p_E4_gpt_rules"] = rec["demand_E4_gpt_rules"] / adv if adv else np.nan
            rec["creation_adv_ex_post"] = rec["creation_contracts_ex_post"] / adv if adv else np.nan
            rows.append(rec)
        vol_hist.append(day_vol)
        prev_auction = auction
    return pd.DataFrame(rows)


def _trades(f: pd.DataFrame, arm: str) -> pd.DataFrame:
    if arm == "E0_momentum":
        side = np.sign(f["r_T"]).where(f["r_T"].abs() > 0.02, 0.0)
    else:
        col = "p_" + arm
        thr = f[col].abs().rolling(60, min_periods=20).median().shift(1)   # past days only
        side = np.sign(f[col]).where(f[col].abs() > thr, 0.0)
    t = f.assign(side=side)
    t = t[t["side"] != 0].copy()
    t["gross"] = t["side"] * (t["exit"] - t["entry"]) * 10
    t["gross_bp"] = t["side"] * (t["exit"] / t["entry"] - 1) * 1e4
    for cm, mdl in MODELS.items():
        t[f"net_{cm}"] = t["gross"] - [cost_per_side(a, 1, mdl) + cost_per_side(b, 1, mdl)
                                       for a, b in zip(t["entry"], t["exit"])]
    t["net_C3_bp"] = t["net_C3"] / (t["entry"] * 10) * 1e4
    t["arm"] = arm
    return t


def _hac(d: pd.DataFrame, y: str, xs: list[str]) -> dict:
    d = d.dropna(subset=[y] + xs)
    if len(d) < 20:
        return {"n": int(len(d)), "note": "too few"}
    z = d[xs].astype(float)
    z = (z - z.mean()) / z.std(ddof=0)                     # standardized betas: comparable across arms
    m = sm.OLS(d[y].values * 1e4, sm.add_constant(z.values)).fit(cov_type="HAC", cov_kwds={"maxlags": 5})
    return {"n": int(len(d)), "unit": "bp per 1 sd of regressor",
            **{f"beta_{x}": float(m.params[i + 1]) for i, x in enumerate(xs)},
            **{f"t_{x}": float(m.tvalues[i + 1]) for i, x in enumerate(xs)},
            **{f"p_{x}": float(m.pvalues[i + 1]) for i, x in enumerate(xs)}, "r2": float(m.rsquared)}


def run_h1_ext(etf: pd.DataFrame) -> dict:
    rules = gpt_exec_share_rules()
    f = pd.concat([h1_ext_features(etf, u, rules) for u in TREATED], ignore_index=True)
    f.to_parquet(OUT / "h1v2_ext_features.parquet", index=False)
    res = {"status": "EXPLORATORY (RETROSPECTIVE)", "days": {u: int((f["underlying"] == u).sum()) for u in TREATED},
           "exec_share_rules": rules, "corr_with_r_T": {}, "incremental": {}, "ex_post_flow": {}, "arms": {},
           "vs_momentum": {}}
    for u, g in f.groupby("underlying"):
        for arm in ARMS[1:]:
            c = g[["r_T", f"p_{arm}"]].dropna()
            res["corr_with_r_T"][f"{u}:{arm}"] = float(c.corr().iloc[0, 1]) if len(c) > 5 else None
            for y in ("fwd", "press"):
                res["incremental"][f"{u}:{y}:{arm}"] = _hac(g, y, ["r_T", f"p_{arm}"])
        for y in ("fwd", "press"):
            res["ex_post_flow"][f"{u}:{y}"] = _hac(g, y, ["r_T", "p_E2_disclosed", "creation_adv_ex_post"])
        trades = {arm: _trades(g.sort_values("date").reset_index(drop=True), arm) for arm in ARMS}
        for arm, t in trades.items():
            res["arms"][f"{u}:{arm}"] = {
                "trades": int(len(t)), "hit_rate": float((t["gross"] > 0).mean()) if len(t) else None,
                "mean_gross_bp": float(t["gross_bp"].mean()) if len(t) else None,
                "mean_net_C3_bp": float(t["net_C3_bp"].mean()) if len(t) else None,
                "gross_krw": float(t["gross"].sum()),
                **{f"net_{c}_krw": float(t[f"net_{c}"].sum()) for c in ("C1", "C3", "C4")},
                "mean_net_C3_krw_ci95": block_bootstrap_mean_ci(t["net_C3"].values, 5, 2000, 5) if len(t) > 5 else None}
            if arm != "E0_momentum":
                both = t.set_index("date")[["net_C3_bp"]].join(
                    trades["E0_momentum"].set_index("date")[["net_C3_bp"]], rsuffix="_e0", how="outer").fillna(0.0)
                diff = (both["net_C3_bp"] - both["net_C3_bp_e0"]).values
                res["vs_momentum"][f"{u}:{arm}"] = {
                    "days_either_traded": int(len(both)), "mean_diff_net_C3_bp_per_day": float(diff.mean()),
                    "ci95": block_bootstrap_mean_ci(diff, 5, 2000, 11) if len(diff) > 5 else None,
                    "same_days_as_momentum": int(len(set(t["date"]) & set(trades["E0_momentum"]["date"])))}
        pd.concat(trades.values()).to_csv(OUT / f"h1v2_ext_trades_{u}.csv", index=False, encoding="utf-8-sig")
    pv = {k: v.get(f"p_p_{k.split(':')[-1]}") for k, v in res["incremental"].items() if v.get("n", 0) >= 20}
    pv = {k: (p / 2 if res["incremental"][k][f"beta_p_{k.split(':')[-1]}"] > 0 else 1 - p / 2)
          for k, p in pv.items() if p is not None}                      # one-sided, H1-v2 sign (beta > 0)
    res["one_sided_p"] = pv
    res["holm"] = holm(pv) if pv else {}
    # post-hoc diagnostic (not in the design; labelled as such): pressure_X = r_T x c_t with c_t a slowly moving
    # size/ADV factor, so the joint fit may only say "momentum changed over time". Re-fit with r_T x time trend.
    diag = {}
    for u, g in f.groupby("underlying"):
        g = g.sort_values("date").reset_index(drop=True).assign(trend=lambda x: np.arange(len(x)) / len(x))
        g["rT_x_trend"] = g["r_T"] * g["trend"]
        for y in ("fwd", "press"):
            diag[f"{u}:{y}:E2_disclosed+rT_x_trend"] = _hac(g, y, ["r_T", "p_E2_disclosed", "rT_x_trend"])
            diag[f"{u}:{y}:E3_liquidity+rT_x_trend"] = _hac(g, y, ["r_T", "p_E3_liquidity", "rT_x_trend"])
    res["posthoc_time_trend_diagnostic"] = diag
    sig = sorted(k for k, p in res["holm"].items() if p < 0.05)
    tradable = [k for k, v in res["arms"].items() if not k.endswith("E0_momentum") and v["mean_net_C3_krw_ci95"]
                and v["mean_net_C3_krw_ci95"][0] > 0]
    res["significant_after_holm"] = sig
    res["arms_net_C3_ci_above_zero"] = tradable
    # label rule (stricter than "beats momentum", which an arm can do just by trading fewer losing days):
    res["verdict"] = ("SUPPORTED — incremental AND tradable after C3 (exploratory)" if sig and tradable else
                      "PARTIAL — incremental information in " + ", ".join(sig) + "; no arm net-positive after C3"
                      if sig else "NOT SUPPORTED — AUM/flow-sized demand adds no information beyond r_T")
    return res


# ------------------------------------------------------------------------------------------------ R0 extension
def run_r0_ext(etf: pd.DataFrame) -> dict:
    from etf_flow_lab.research.r0_replication import post_close_returns
    exp = pd.read_parquet(DATA / "exposure_panel.parquet")[["etf_code", "pdf_date", "fe", "underlying"]]
    post = {u: post_close_returns(u)[["date", "r_post", "r_placebo"]] for u in TREATED}
    e = etf[etf["etf_code"].isin(exp["etf_code"].unique())].copy()
    e = e[(e["close"] > 0) & (e["nav"] > 0)]
    e["gap"] = e["close"] / e["nav"] - 1
    p = e.merge(exp.rename(columns={"pdf_date": "date"}).drop(columns="underlying"), on=["etf_code", "date"],
                how="left")
    p = pd.concat([p[p["underlying"] == u].merge(post[u], on="date", how="left") for u in TREATED])
    p["x"] = p["fe"] * p["r_post"]
    p["x_placebo"] = p["fe"] * p["r_placebo"]
    n_all = len(p)
    full = p.dropna(subset=["gap", "fe", "r_post"]).copy()
    res = {"status": "EXPLORATORY extension (efl-design-v1 R0 unchanged)",
           "complete_obs_by_fund": full.groupby("etf_code").size().to_dict(),
           "rows_incomplete": int(n_all - len(full)), "per_fund": {}}
    for c, g in full.groupby("etf_code"):
        g = g.sort_values("date")
        if len(g) < 10:
            res["per_fund"][c] = {"n": int(len(g)), "note": "too few complete observations"}
            continue
        res["per_fund"][c] = {"n": int(len(g)), "leverage": int(g["leverage"].iloc[0]),
                              "underlying": g["underlying"].iloc[0],
                              "main": hac_ols(g["gap"].values * 100, g["x"].values * 100, lags=5),
                              "placebo_pre_close": hac_ols(g["gap"].values * 100, g["x_placebo"].values * 100, lags=5),
                              "mean_abs_fe": float(g["fe"].abs().mean())}
    pooled = full.assign(gap100=full["gap"] * 100, x100=full["x"] * 100, xp100=full["x_placebo"] * 100)
    for name, col in (("pooled_fund_fe", "x100"), ("pooled_placebo", "xp100")):
        m = smf.ols(f"gap100 ~ {col} + C(etf_code)", data=pooled).fit(
            cov_type="cluster", cov_kwds={"groups": pd.factorize(pooled["date"])[0]})
        lo, hi = m.conf_int().loc[col]
        res[name] = {"n": int(m.nobs), "funds": int(pooled["etf_code"].nunique()), "slope": float(m.params[col]),
                     "ci95": [float(lo), float(hi)], "t": float(m.tvalues[col])}
    # NAV-source check: PLUS manager-page NAV (Phase 1) vs data.go.kr official NAV
    for u, g in pooled.groupby("underlying"):
        for name, col in (("main", "x100"), ("placebo", "xp100")):
            m = smf.ols(f"gap100 ~ {col} + C(etf_code)" if g["etf_code"].nunique() > 1 else f"gap100 ~ {col}",
                        data=g).fit(cov_type="cluster", cov_kwds={"groups": pd.factorize(g["date"])[0]})
            lo, hi = m.conf_int().loc[col]
            res[f"pooled_{u}_{name}"] = {"n": int(m.nobs), "funds": sorted(g["etf_code"].unique().tolist()),
                                         "slope": float(m.params[col]), "ci95": [float(lo), float(hi)]}
    plus = pd.read_parquet(DATA / "etf_nav_plus.parquet")[["etf_code", "date", "nav", "close"]]
    chk = plus.merge(etf[["etf_code", "date", "nav", "close"]], on=["etf_code", "date"], suffixes=("_mgr", "_dg"))
    res["nav_source_check_plus"] = {"pairs": int(len(chk)),
                                    "nav_max_abs_diff": float((chk["nav_mgr"] - chk["nav_dg"]).abs().max()),
                                    "nav_share_within_0.01": float(((chk["nav_mgr"] - chk["nav_dg"]).abs() <= 0.01).mean()),
                                    "close_share_equal": float((chk["close_mgr"] == chk["close_dg"]).mean())}
    s = res.get("pooled_fund_fe", {})
    pl = res.get("pooled_placebo", {})
    clean = not (pl and pl["ci95"][1] < 0 and pl["slope"] < s["slope"] / 2)       # same placebo rule as efl-design-v1
    res["verdict"] = ("SAME SIGN AS PAPER (slope < 0, CI excludes 0; placebo rule passed)" if s and s["ci95"][1] < 0
                      and clean else "SAME SIGN BUT PLACEBO FAILS" if s and s["ci95"][1] < 0
                      else "NOT CONFIRMED ON EXTENDED SAMPLE")
    full.to_parquet(OUT / "r0_ext_panel.parquet", index=False)
    return res


# ------------------------------------------------------------------------------------------------ H3-v2
def run_h3v2(etf: pd.DataFrame) -> dict:
    h = pd.read_parquet(OUT / "h3_panel.parquet")
    h = h[(h["treat"] == 1) & (h["post"] == 1) & ~h["excluded"] & ~h["missing"]].copy()
    rows = []
    for u in TREATED:
        m = _minutes(u)
        vol = m.groupby("date")["volume"].sum()
        adv = vol.rolling(20, min_periods=10).mean().shift(1)            # past days only
        e = etf[etf["underlying"] == u].sort_values(["etf_code", "date"]).copy()
        e["aum_prev"] = e.groupby("etf_code")["aum"].shift(1)
        notional = (e["leverage"] * (e["leverage"] - 1) * e["aum_prev"]).groupby(e["date"]).sum(min_count=1)
        g = h[h["stock"] == u].sort_values("date").copy()
        g["prev_auction"] = g["auction"].shift(1)
        g["intensity"] = g["date"].map(notional) / (g["prev_auction"] * 10 * g["date"].map(adv))
        rows.append(g)
    d = pd.concat(rows).dropna(subset=["intensity"])
    d["I"] = (d["intensity"] - d["intensity"].mean()) / d["intensity"].std(ddof=0)
    res = {"status": "EXPLORATORY (H3 verdict NOT SUPPORTED stays)", "n": int(len(d)),
           "intensity_mean": float(d["intensity"].mean()), "intensity_sd": float(d["intensity"].std()), "tests": {}}
    spec = {"press": ("press", "r_sig", +1), "rev_on": ("rev_on", "press", -1), "rev_am": ("rev_am", "press", -1)}
    pv = {}
    for name, (y, x, sign) in spec.items():
        dd = d.dropna(subset=[y, x])
        m = smf.ols(f"{y} ~ {x} * I + C(stock)", data=dd).fit(cov_type="cluster",
                                                              cov_kwds={"groups": pd.factorize(dd["date"])[0]})
        term = f"{x}:I"
        lo, hi = m.conf_int().loc[term]
        b, p2 = float(m.params[term]), float(m.pvalues[term])
        pv[name] = p2 / 2 if np.sign(b) == sign else 1 - p2 / 2
        res["tests"][name] = {"formula": f"{y} ~ {x} * I + stock FE", "h3_sign": sign, "beta_interaction": b,
                              "ci95": [float(lo), float(hi)], "n": int(m.nobs)}
    res["one_sided_p"], res["holm"] = pv, holm(pv)
    res["verdict"] = ("SCALES WITH INTENSITY (exploratory)" if any(p < 0.05 for p in res["holm"].values())
                      else "NOT SUPPORTED — no scaling with AUM-sized intensity")
    return res


def aum_alignment(etf: pd.DataFrame) -> dict:
    """Which listed-share date does 순자산총액 (AUM) of day t match? Share of rows with |shares x NAV / AUM - 1|
    below 0.5% / 2% for each alignment. (Found 2026-11-29: AUM_t ~ shares_{t+1} x NAV_t, i.e. AUM already includes
    creations/redemptions ordered on t, which are listed on t+1.)"""
    e = etf.sort_values(["etf_code", "date"])
    g = e.groupby("etf_code")
    out = {}
    for name, sh, nv in (("shares_t x nav_t", e["shares"], e["nav"]),
                         ("shares_t+1 x nav_t", g["shares"].shift(-1), e["nav"]),
                         ("shares_t-1 x nav_t", g["shares"].shift(1), e["nav"])):
        c = (sh * nv / e["aum"] - 1).abs().dropna()
        out[name] = {"n": int(len(c)), "within_0.5pct": float((c < 0.005).mean()), "within_2pct": float((c < 0.02).mean())}
    return out


def run() -> dict:
    etf = pd.read_parquet(DATA / "etf_daily.parquet")
    res = {"generated_at": now_kst_iso(), "version": DESIGN["version"],
           "design_sha256": sha256_file(CONFIGS / "phase3_design.json"),
           "etf_coverage": {"funds": int(etf["etf_code"].nunique()), "first": etf["date"].min(),
                            "last": etf["date"].max(), "rows": int(len(etf)),
                            "cu_seed_vs_observed": {c: {"seed": SEED[c].get("cu"), "observed": float(g["cu_observed"].iloc[0])
                                                        if pd.notna(g["cu_observed"].iloc[0]) else None,
                                                        "integer_share": float(g["cu_integer"].mean())}
                                                    for c, g in etf.groupby("etf_code")},
                            "net_creation_krw_total": {c: float(g["net_creation_krw"].sum()) for c, g in etf.groupby("etf_code")},
                            "aum_last_krw": {c: float(g.sort_values("date")["aum"].iloc[-1]) for c, g in etf.groupby("etf_code")},
                            "aum_alignment": aum_alignment(etf)},
           "h1v2_ext": run_h1_ext(etf), "r0_ext": run_r0_ext(etf), "h3v2": run_h3v2(etf)}
    write_json(OUT / "phase3_results.json", res)
    return res


if __name__ == "__main__":
    r = run()
    print(json.dumps({k: (v.get("verdict") if isinstance(v, dict) else v) for k, v in r.items()}, ensure_ascii=False,
                     indent=1, default=str))
