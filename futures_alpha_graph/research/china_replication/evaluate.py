"""China replication — single- and multi-factor evaluation of the frozen 39 Paper-40 factors on the Chinese panel.

  python -m futures_alpha_graph.research.china_replication.evaluate

Refuses to run unless configs/china_replication.json and configs/track1_paper40.json match their SHA-256 files.
Outputs (reports/china_replication/): CHINA_FACTOR_VALIDATION.csv, CHINA_SINGLE_FACTOR_RESULTS.csv,
CHINA_MULTI_FACTOR_RESULTS.csv, CHINA_TIMING_SENSITIVITY.csv, CHINA_COST_SENSITIVITY.csv
Artifacts (git-ignored): artifacts/china_replication/scores/*.parquet, eval_cache.pkl, curves.json, summary.json
"""
from __future__ import annotations

import pickle
import time

import numpy as np
import pandas as pd
import statsmodels.api as sm

from futures_alpha_graph.factors import dsl, paper_factors
from futures_alpha_graph.research.china_replication import protocol
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json
from futures_alpha_graph.track1 import paper40

OUT = ARTIFACTS / "china_replication"
REP = PKG / "reports" / "china_replication"
PPY = 252
TIMINGS = ["T0", "T1", "T2", "T3", "T4_5", "T4_20"]
LAG = {"T0": 0, "T1": 1, "T2": 2, "T3": 2, "T4_5": 2, "T4_20": 2}
HAC = {"T4_5": 5, "T4_20": 20}
SIDE_COST = {"C0": None, "C1a": 2.5e-4, "C1b": 1.25e-4}
TICKS = {"C2": 0.0, "C3": 0.5, "C4": 1.0, "C5": 2.0}


# ------------------------------------------------------------------------------------------------ data
def load(amount_col: str = "amount"):
    p = pd.read_parquet(OUT / "cn_panel.parquet")
    p = p[p.date >= "2010-01-04"].copy()
    p["amount_use"] = p[amount_col]
    names = sorted(p.futuresname.unique())
    idx = pd.DatetimeIndex(sorted(p.date.unique())).tz_localize("UTC")
    frames = {}
    for c, g in p.groupby("futuresname"):
        g = g.sort_values("date")
        r = g["return"].fillna(0.0)
        idx_px = g.close.ffill().iloc[0] * np.exp(r.cumsum())       # same-contract return index (no roll gaps)
        frames[c] = pd.DataFrame({"start_utc": g.date.dt.tz_localize("UTC").to_numpy(), "open": g.open.to_numpy(), "high": g.high.to_numpy(),
                                  "low": g.low.to_numpy(), "close": g.close.to_numpy(), "volume": g.volume.to_numpy(), "amount": g.amount_use.to_numpy(),
                                  "spot": g.spot_price.to_numpy(), "basis": g.basis.to_numpy(), "prem": g.futures_premium_discount.to_numpy(),
                                  "open_interest": g.open_interest.to_numpy(), "adj_close": idx_px.to_numpy(), "ret": g["return"].to_numpy()})
    piv = lambda col: p.pivot_table(index="date", columns="futuresname", values=col, aggfunc="first").reindex(index=idx.tz_localize(None), columns=names).set_index(idx)
    O, C, NO = piv("open"), piv("close"), piv("next_open")
    ret = np.expm1(piv("return"))
    sym = p.pivot_table(index="date", columns="futuresname", values="symbol", aggfunc="first").reindex(index=idx.tz_localize(None), columns=names).set_index(idx)
    oo = NO / O - 1                                                     # row D: open D -> next open, same contract
    fwd = {"T0": ret, "T1": ret.shift(-1), "T2": oo.shift(-1), "T3": ret.shift(-2)}
    roll = (sym.shift(-1) != sym) & sym.shift(-1).notna() & sym.notna()  # role changes at the D close (D+1 contract differs)
    ok = piv("quality_status").eq("OK")
    meta = p.groupby("futuresname").agg(variety=("variety", "first"), role=("contract_role", "first"), exchange=("exchange", "first"),
                                        asset_class=("asset_class", "first"), product=("product", "first"))
    # cost inputs per side (fraction of notional)
    fee = (p.variety.map(_fees().open_rate).fillna(0) + p.variety.map(_fees().open_fee).fillna(0) / (p.close * p.multiplier))
    p["fee_side"] = fee
    p["tick_side"] = p.tick / p.close
    F, TK = piv("fee_side"), piv("tick_side")
    F, TK = F.ffill().fillna(F.stack().median()), TK.ffill().fillna(TK.stack().median())   # filled once (cost of a held contract on a gap day)
    amt_est = piv("amount_est")
    has_amt, has_spot = piv("amount").notna(), piv("spot_price").notna()
    liq = amt_est.rolling(20, min_periods=10).median().shift(1)
    U = {"CN-FULL": ok}
    U["CN-MAIN"] = ok & pd.DataFrame({c: meta.role[c] == "MAIN" for c in names}, index=idx)
    U["CN-SECOND"] = ok & pd.DataFrame({c: meta.role[c] == "SECOND" for c in names}, index=idx)
    U["CN-NODCE"] = ok & pd.DataFrame({c: meta.exchange[c] != "DCE" for c in names}, index=idx)
    third = liq.where(ok).rank(axis=1, pct=True)
    U["CN-LIQ"] = ok & (third > 1 / 3)
    U["CN-COMMON"] = ok & has_amt & has_spot
    return dict(p=p, frames=frames, idx=idx, fwd=fwd, roll=roll, U=U, meta=meta, fee=F, tick=TK, close=C)


_FEES = None


def _fees():
    global _FEES
    if _FEES is None:
        from futures_alpha_graph.research.china_replication.panel import fees
        _FEES = fees()
    return _FEES


def weights(sc: np.ndarray, long_only: bool, min_n: int) -> np.ndarray:
    W = np.zeros_like(sc)
    for i in range(sc.shape[0]):
        ok = np.where(np.isfinite(sc[i]))[0]
        n = len(ok)
        if n < min_n:
            continue
        k = max(1, int(np.floor(0.10 * n)))
        o = ok[np.argsort(sc[i, ok], kind="mergesort")]
        W[i, o[-k:]] = 1.0 / k
        if not long_only:
            W[i, o[:k]] = -1.0 / k
    return W


def stagger(W: pd.DataFrame, h: int) -> pd.DataFrame:
    """h staggered tranches: today's book = mean of the last h daily target books."""
    return W.rolling(h, min_periods=1).mean()


def returns(W: pd.DataFrame, D: dict, timing: str) -> dict:
    """Gross daily return, turnover (incl. rolls), gross exposure and per-cost net returns for a weight matrix decided at each D."""
    base = "T2" if timing.startswith("T4") else timing
    if timing.startswith("T4"):
        W = stagger(W, int(timing.split("_")[1]))
    fw = D["fwd"][base].reindex_like(W)
    gross = (W * fw.fillna(0)).sum(axis=1)
    dW = W.diff().abs()
    dW.iloc[0] = W.iloc[0].abs()
    rollw = (W.abs() * D["roll"].reindex_like(W).fillna(False)) * 2      # close the old contract + open the new one
    trade = dW + rollw
    turn = trade.sum(axis=1)
    gexp = W.abs().sum(axis=1)
    net = {"C0": gross}
    for k, c in SIDE_COST.items():
        if c is not None:
            net[k] = gross - turn * c
    net["C1P"] = gross - 0.0005 * (gexp > 0)
    fee = D["fee"].reindex_like(W)
    tk = D["tick"].reindex_like(W)
    for k, n in TICKS.items():
        net[k] = gross - (trade * (fee + n * tk)).sum(axis=1)
    return {"net": net, "turnover": turn, "gross_exposure": gexp, "trade_cost_weights": {"fee": float((trade * fee).sum().sum()), "tick": float((trade * tk).sum().sum())}}


def perf(r: pd.Series, hac: int = 5) -> dict:
    r = r.dropna()
    if len(r) < 40 or r.std() == 0:
        return {"n": int(len(r)), "sharpe": None, "ann_geo": None, "ann_arith": None, "mdd": None, "t_nw": None, "cum": None}
    eq = (1 + r.clip(lower=-0.999)).cumprod()
    yrs = len(r) / PPY
    try:
        t = float(sm.OLS(r.to_numpy(), np.ones(len(r))).fit(cov_type="HAC", cov_kwds={"maxlags": hac}).tvalues[0])
    except Exception:                                                   # noqa: BLE001
        t = None
    return {"n": int(len(r)), "sharpe": float(r.mean() / r.std() * np.sqrt(PPY)), "ann_geo": float(eq.iloc[-1] ** (1 / yrs) - 1) if eq.iloc[-1] > 0 else -1.0,
            "ann_arith": float(r.mean() * PPY), "mdd": float((eq / eq.cummax() - 1).min()), "t_nw": t, "cum": float(eq.iloc[-1] - 1)}


def window(idx, a, b):
    d = idx.tz_localize(None)
    return idx[(d >= pd.Timestamp(a)) & (d <= pd.Timestamp(b))]


def ic_series(s: pd.DataFrame, fw: pd.DataFrame, rank: bool, min_n: int) -> pd.Series:
    f = fw.where(s.notna())
    ok = (s.notna() & f.notna()).sum(axis=1) >= min_n
    a, b = (s.rank(axis=1), f.rank(axis=1)) if rank else (s, f)
    return a[ok].corrwith(b[ok], axis=1).dropna()


def cs_z(s: pd.DataFrame) -> pd.DataFrame:
    return s.sub(s.mean(axis=1), axis=0).div(s.std(axis=1).replace(0, np.nan), axis=0).clip(-3, 3)


# ------------------------------------------------------------------------------------------------ scores
def scores(D: dict, cfg40: dict, tag: str = "measured") -> dict:
    sd = OUT / "scores" / tag
    sd.mkdir(parents=True, exist_ok=True)
    ev = dsl.Evaluator(D["frames"], D["idx"])
    out = {}
    for f in cfg40["factors"]:
        if not f["expr"]:
            continue
        fp = sd / f"{f['factor_id']}.parquet"
        if fp.exists():
            out[f["factor_id"]] = pd.read_parquet(fp)
            continue
        sc = pd.DataFrame({c: ev.eval(paper40.parse(paper_factors.instantiate(f["expr"], c))) for c in D["frames"]})
        sc = sc.reindex(columns=sorted(D["frames"]))
        sc.to_parquet(fp)
        out[f["factor_id"]] = sc
    return out


# ------------------------------------------------------------------------------------------------ evaluation
def run(D: dict, cfg: dict, cfg40: dict, S: dict, universes=("CN-FULL",), tag="measured"):
    min_n = cfg["min_series_per_day"]
    idx = D["idx"]
    per = {k: {"pol": window(idx, *v["polarity"]), "eval": window(idx, *v["eval"])} for k, v in cfg["periods"].items()}
    facs = [f for f in cfg40["factors"] if f["expr"]]
    cls = {f["factor_id"]: f["class"] for f in facs}
    single, valid, multi, curves = [], [], [], {}
    gross_store = {}
    for uname in universes:
        M = D["U"][uname]
        for f in facs:
            fid = f["factor_id"]
            s = S[fid].where(M)
            if uname == universes[0]:
                n_valid = s.notna().sum(axis=1)
                valid.append({"factor_id": fid, "row": f["row"], "abbr": f["abbr"], "class": f["class"], "universe": uname,
                              "computable": bool(n_valid.max() >= min_n), "first_date_min_n": str(n_valid[n_valid >= min_n].index.min().date()) if (n_valid >= min_n).any() else None,
                              "median_cross_section": float(n_valid[n_valid > 0].median()) if (n_valid > 0).any() else 0,
                              "missing_rate_in_universe": float(1 - s.notna().sum().sum() / max(M.sum().sum(), 1)),
                              "share_inf_or_extreme": float((S[fid].abs() > 1e6).sum().sum() / max(S[fid].notna().sum().sum(), 1))})
            Wls = pd.DataFrame(weights(s.to_numpy(float), False, min_n), index=idx, columns=s.columns)
            Wlo = pd.DataFrame(weights(s.to_numpy(float), True, min_n), index=idx, columns=s.columns)
            Wlon = pd.DataFrame(weights((-s).to_numpy(float), True, min_n), index=idx, columns=s.columns)
            for tm in TIMINGS:
                rl, ro, ron = returns(Wls, D, tm), returns(Wlo, D, tm), returns(Wlon, D, tm)
                gross_store[(uname, fid, tm)] = {"LS": rl["net"]["C0"], "LO": ro["net"]["C0"]}
                if uname != universes[0]:
                    continue                                          # other universes: gross store only (needed for dynamic polarity)
                base = "T2" if tm.startswith("T4") else tm
                ics, rics = ic_series(s, D["fwd"][base], False, min_n), ic_series(s, D["fwd"][base], True, min_n)
                for pk, pw in per.items():
                    sign = float(np.sign(rl["net"]["C0"].reindex(pw["pol"]).mean())) or 1.0
                    rec = {"universe": uname, "factor_id": fid, "row": f["row"], "abbr": f["abbr"], "class": f["class"], "timing": tm, "period": pk,
                           "polarity_sign": int(sign), "turnover_ls": float(rl["turnover"].reindex(pw["eval"]).mean())}
                    hac = HAC.get(tm, 5)
                    for ck in ("C0", "C1P", "C1a", "C4"):
                        for side, r in (("LS", rl["net"][ck]), ("LO", ro["net"][ck])):
                            pr = perf(r.reindex(pw["eval"]).fillna(0), hac)
                            for mk in ("sharpe", "ann_geo", "mdd", "t_nw"):
                                rec[f"{side}_{ck}_{mk}"] = pr[mk]
                    lss = sign * rl["net"]["C0"]
                    los = ro["net"]["C0"] if sign > 0 else ron["net"]["C0"]
                    for side, r in (("LS_pol", lss), ("LO_pol", los)):
                        pr = perf(r.reindex(pw["eval"]).fillna(0), hac)
                        for mk in ("sharpe", "ann_geo", "t_nw"):
                            rec[f"{side}_C0_{mk}"] = pr[mk]
                    ii, rr = ics.reindex(pw["eval"]).dropna(), rics.reindex(pw["eval"]).dropna()
                    rec["IC"] = float(ii.mean()) if len(ii) else None
                    rec["IR"] = float(ii.mean() / ii.std()) if len(ii) > 3 and ii.std() > 0 else None
                    rec["RankIC"] = float(rr.mean()) if len(rr) else None
                    single.append(rec)
            print(uname, fid, flush=True)
    # ---------------------------------------------------------------- multi-factor
    groups = {"F-A": [f["factor_id"] for f in facs if cls[f["factor_id"]] == "A"],
              "F-AB": [f["factor_id"] for f in facs if cls[f["factor_id"]] in ("A", "B")],
              "F-ABC": [f["factor_id"] for f in facs]}
    for uname in universes:
        M = D["U"][uname]
        zs = {k: cs_z(S[k].where(M)) for k in S}
        for gname, fids in groups.items():
            for tm in TIMINGS[1:]:
                dyn = {ref: {k: np.sign(gross_store[(uname, k, tm)][ref].fillna(0).cumsum().shift(LAG[tm])) for k in fids} for ref in ("LS", "LO")}

                def composite(pol: dict) -> pd.DataFrame:
                    tot = cnt = None
                    for k in fids:
                        pk_ = pol[k]
                        pk_ = pd.Series(pk_, index=idx) if np.isscalar(pk_) else pk_.reindex(idx).fillna(0)
                        term = zs[k].mul(pk_, axis=0).fillna(0)
                        used = zs[k].notna().mul((pk_ != 0).astype(float), axis=0)
                        tot = term if tot is None else tot + term
                        cnt = used if cnt is None else cnt + used
                    return (tot / cnt.replace(0, np.nan)).where(M)
                comp_dyn = {"LS": composite(dyn["LS"]), "LO": composite(dyn["LO"])}
                for pk, pw in cfg["periods"].items():
                    stat = {k: float(np.sign(gross_store[(uname, k, tm)]["LS"].reindex(per[pk]["pol"]).mean())) or 1.0 for k in fids}
                    comps = {"static": composite(stat), "dyn_refLS": comp_dyn["LS"], "dyn_refLO": comp_dyn["LO"]}
                    ports = {"static_LS": ("static", False), "static_LO": ("static", True), "dynamic_LS_refLS": ("dyn_refLS", False),
                             "dynamic_LS_refLO": ("dyn_refLO", False), "dynamic_LO_refLO": ("dyn_refLO", True), "dynamic_LO_refLS": ("dyn_refLS", True)}
                    for pname, (ckey, lo) in ports.items():
                        W = pd.DataFrame(weights(comps[ckey].to_numpy(float), lo, min_n), index=idx, columns=comps[ckey].columns)
                        R = returns(W, D, tm)
                        ev_idx = per[pk]["eval"]
                        g = R["net"]["C0"].reindex(ev_idx).fillna(0)
                        tr = R["turnover"].reindex(ev_idx)
                        rec = {"universe": uname, "group": gname, "n_factors": len(fids), "portfolio": pname, "timing": tm, "period": pk,
                               "static_positive": int(sum(v > 0 for v in stat.values())), "turnover": float(tr.mean()),
                               "gross_exposure": float(R["gross_exposure"].reindex(ev_idx).mean()),
                               "breakeven_bp_per_side": float(g.mean() / tr.mean() * 1e4) if tr.mean() > 0 else None}
                        for ck, r in R["net"].items():
                            pr = perf(r.reindex(ev_idx).fillna(0), HAC.get(tm, 5))
                            for mk in ("sharpe", "ann_geo", "ann_arith", "mdd", "t_nw", "cum"):
                                rec[f"{ck}_{mk}"] = pr[mk]
                        multi.append(rec)
                        if pname in ("static_LS", "dynamic_LS_refLS") and uname == "CN-FULL":
                            for ck in ("C0", "C1a", "C3"):
                                eq = (1 + R["net"][ck].reindex(ev_idx).fillna(0)).cumprod()
                                curves[f"{tag}|{gname}|{pname}|{tm}|{pk}|{ck}"] = [{"t": str(t.date()), "v": round(float(v), 5)} for t, v in eq.iloc[::5].items()]
                        if gname == "F-AB" and uname == "CN-FULL":
                            keepW = pname in ("static_LS", "dynamic_LS_refLS") and tm in ("T1", "T2")
                            gross_store[("PORT", pname, tm, pk)] = {"net": R["net"], "turnover": R["turnover"], "W": W if keepW else None}
                print(uname, gname, tm, flush=True)
    return pd.DataFrame(single), pd.DataFrame(valid), pd.DataFrame(multi), curves, gross_store


def main():
    t0 = time.time()
    cfg = protocol.check()
    from futures_alpha_graph.track1.paper40_eval import check_freeze
    cfg40 = check_freeze()
    D = load("amount")
    S = scores(D, cfg40, "measured")
    unis = ("CN-FULL", "CN-MAIN", "CN-SECOND", "CN-NODCE", "CN-LIQ", "CN-COMMON")
    single, valid, multi, curves, store = run(D, cfg, cfg40, S, universes=unis, tag="measured")
    REP.mkdir(parents=True, exist_ok=True)
    valid.to_csv(REP / "CHINA_FACTOR_VALIDATION.csv", index=False, encoding="utf-8")
    single.to_csv(REP / "CHINA_SINGLE_FACTOR_RESULTS.csv", index=False, encoding="utf-8")
    multi.to_csv(REP / "CHINA_MULTI_FACTOR_RESULTS.csv", index=False, encoding="utf-8")
    write_json(OUT / "curves.json", curves)
    with open(OUT / "eval_cache.pkl", "wb") as fh:
        pickle.dump({k: v for k, v in store.items() if k[0] == "PORT"}, fh)
    write_json(OUT / "eval_meta.json", {"generated_at": now_kst_iso(), "runtime_s": round(time.time() - t0, 1), "config_version": cfg["version"],
                                        "llm_calls": 0, "nh_orders": 0})
    print("done", round(time.time() - t0), "s")


if __name__ == "__main__":
    main()
