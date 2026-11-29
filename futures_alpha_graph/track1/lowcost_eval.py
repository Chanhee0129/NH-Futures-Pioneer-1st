"""Track 1 low-cost universe — Paper-40 multi-factor backtests on U0..U8 (configs/track1_lowcost.json, frozen).

  python -m futures_alpha_graph.track1.lowcost_eval

Uses the frozen paper40-1.0 factor definitions unchanged. P0 is the paper's decile portfolio; P1-P3 are pre-registered
domestic extensions (not a reproduction of the paper). Every cost model is applied to the same positions.
Outputs: reports/track1_lowcost/LOW_COST_UNIVERSE_BACKTEST.csv, TRANSACTION_COST_SENSITIVITY.csv,
         LOW_COST_SINGLE_FACTOR.csv, artifacts/track1_dataset/lowcost/backtest_summary.json
"""
from __future__ import annotations

import hashlib
import json
import time

import numpy as np
import pandas as pd

from futures_alpha_graph.factors import dsl, paper_factors
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json
from futures_alpha_graph.track1 import kr_eval, paper40
from futures_alpha_graph.track1.paper40_eval import LAG, check_freeze, cs_z, forwards

OUT = ARTIFACTS / "track1_dataset" / "lowcost"
REP = PKG / "reports" / "track1_lowcost"
CFGP = PKG / "configs" / "track1_lowcost.json"
PPY = 252
SENS_BP = [0, 0.5, 1, 1.25, 2, 2.5, 3, 4, 5, 6, 8.7, 10, 12.5, 15]


def check_lowcost() -> dict:
    if hashlib.sha256(CFGP.read_bytes()).hexdigest() != (PKG / "configs" / "track1_lowcost.sha256").read_text().strip():
        raise SystemExit("track1_lowcost.json changed after pre-registration")
    return read_json(CFGP)


def sharpe(r: pd.Series):
    r = r.dropna()
    return float(r.mean() / r.std() * np.sqrt(PPY)) if len(r) > 20 and r.std() > 0 else None


def decile(sc: np.ndarray, q: float, min_n: int, long_only: bool) -> np.ndarray:
    W = np.zeros_like(sc)
    for i in range(sc.shape[0]):
        ok = np.where(np.isfinite(sc[i]))[0]
        if len(ok) < min_n:
            continue
        k = max(1, int(np.floor(q * len(ok))))
        o = ok[np.argsort(sc[i, ok], kind="mergesort")]
        W[i, o[-k:]] = 1.0 / k
        if not long_only:
            W[i, o[:k]] = -1.0 / k
    return W


def ts_positions(comp: np.ndarray, long_only: bool) -> np.ndarray:
    W = np.zeros_like(comp)
    for i in range(comp.shape[0]):
        row = comp[i]
        L = np.where(row > 0.5)[0]
        S = np.where(row < -0.5)[0] if not long_only else np.array([], int)
        if len(L):
            W[i, L] = 1.0 / len(L)
        if len(S):
            W[i, S] = -1.0 / len(S)
    return W


def band(sc: np.ndarray, min_n: int, long_only: bool) -> np.ndarray:
    W = np.zeros_like(sc)
    hl, hs = set(), set()
    for i in range(sc.shape[0]):
        ok = np.where(np.isfinite(sc[i]))[0]
        if len(ok) < min_n:
            hl, hs = set(), set()
            continue
        r = pd.Series(sc[i, ok]).rank(pct=True).to_numpy()
        pos = dict(zip(ok, r))
        L = {j for j in ok if pos[j] >= 0.9} | {j for j in hl if j in pos and pos[j] >= 0.7}
        S = set() if long_only else ({j for j in ok if pos[j] <= 0.1} | {j for j in hs if j in pos and pos[j] <= 0.3})
        S -= L
        if L:
            W[i, list(L)] = 1.0 / len(L)
        if S:
            W[i, list(S)] = -1.0 / len(S)
        hl, hs = L, S
    return W


def main():
    t0 = time.time()
    cfg40 = check_freeze()
    cfg = check_lowcost()
    frames, idx, R, Roo, CK, notional, U = kr_eval.load()
    d = idx.tz_localize(None)
    per = {k: idx[(d >= pd.Timestamp(v[0])) & (d <= pd.Timestamp(v[1]))] for k, v in cfg["periods"].items()}
    seg, evl = per["polarity_segment"], per["evaluation"]
    fwd = forwards(R, Roo)
    # code mapping identical to kr_eval.load()
    panel = pd.read_parquet(kr_eval.KR / "kr_panel.parquet", columns=["futuresname", "product", "contract_role", "quality_status"])
    names = sorted(panel[panel.quality_status == "OK"]["product"].unique())
    code = {n: f"K{i:03d}" for i, n in enumerate(names)}
    fn2code = {fn: code[pr] + ("_M2" if role == "SECOND" else "") for fn, pr, role in
               panel.drop_duplicates("futuresname")[["futuresname", "product", "contract_role"]].itertuples(index=False) if pr in code}
    um = pd.read_parquet(OUT / "universe_masks.parquet")
    um["code"] = um.futuresname.map(fn2code)
    masks = {}
    for u, g in um.groupby("u"):
        m = pd.DataFrame(False, index=d, columns=R.columns)
        g = g[g.code.isin(R.columns) & g.date.isin(d)]
        for c, gg in g.groupby("code"):
            m.loc[gg.date.values, c] = True
        masks[u] = m.set_index(idx)
    cd = pd.read_parquet(OUT / "cost_daily.parquet", columns=["futuresname", "date", "cost_C1_bp", "cost_C2_bp", "cost_C3_bp", "cost_C4_bp"])
    cd["code"] = cd.futuresname.map(fn2code)
    costs = {k: cd.pivot_table(index="date", columns="code", values=f"cost_{k}_bp", aggfunc="first").reindex(index=d, columns=R.columns).set_index(idx) / 1e4
             for k in ("C1", "C2", "C3", "C4")}
    costs = {k: v.fillna(v.stack().median()) for k, v in costs.items()}
    ev = dsl.Evaluator(frames, idx)
    facs = [f for f in cfg40["factors"] if f["expr"]]
    raw = {}
    for f in facs:
        raw[f["factor_id"]] = pd.DataFrame({c: ev.eval(paper40.parse(paper_factors.instantiate(f["expr"], c))) for c in frames}).reindex(columns=R.columns)
    tsz = {k: ((v - v.rolling(252, min_periods=60).mean()) / v.rolling(252, min_periods=60).std()).clip(-3, 3) for k, v in raw.items()}
    groups = {"MULTI_AB": [f["factor_id"] for f in facs if f["class"] in ("A", "B")],
              "MULTI_AB_NH": [f["factor_id"] for f in facs if f["class"] in ("A", "B") and "amt(" not in f["expr"]],
              "MULTI_ALL": [f["factor_id"] for f in facs]}
    minn = cfg["min_series_per_day"]
    rows, sens, single = [], [], []
    for u in sorted(masks):
        M = masks[u]
        # single-factor P0 inside the universe (polarity source + single-factor statistics)
        sf = {}
        for k, sc in raw.items():
            s = sc.where(M)
            Wl = pd.DataFrame(decile(s.to_numpy(float), 0.10, minn["P0"], False), index=idx, columns=R.columns)
            Wo = pd.DataFrame(decile(s.to_numpy(float), 0.10, minn["P0"], True), index=idx, columns=R.columns)
            act = (Wl != 0).any(axis=1)
            sf[k] = {}
            for cond in ("E1", "E2", "E3"):
                gl = (Wl * np.expm1(fwd[cond].fillna(0))).sum(axis=1).where(act)
                go = (Wo * np.expm1(fwd[cond].fillna(0))).sum(axis=1).where(act)
                sf[k][cond] = {"LS": gl, "LO": go}
            turn = Wl.diff().abs()
            c3 = (turn * costs["C3"]).sum(axis=1)
            single.append({"universe": u, "factor_id": k, "days_with_portfolio": int(act.sum()),
                           "E1_gross_sharpe_eval": sharpe(sf[k]["E1"]["LS"].reindex(evl)), "E2_gross_sharpe_eval": sharpe(sf[k]["E2"]["LS"].reindex(evl)),
                           "E2_C3_sharpe_eval": sharpe((sf[k]["E2"]["LS"] - (turn * costs["C3"]).sum(axis=1)).where(act).reindex(evl)),
                           "E3_gross_sharpe_eval": sharpe(sf[k]["E3"]["LS"].reindex(evl)),
                           "E4_sharpe_eval": sharpe((sf[k]["E3"]["LS"] - c3).where(act).reindex(evl)),
                           "turnover": float(turn.sum(axis=1)[act].mean()) if act.any() else None})
        for gname, fids in groups.items():
            zcs = {k: cs_z(raw[k].where(M)) for k in fids}
            for cond in ("E1", "E2", "E3"):
                stat = {k: float(np.sign(sf[k][cond]["LS"].reindex(seg).mean())) if sf[k][cond]["LS"].reindex(seg).notna().any() else 0.0 for k in fids}
                dyn = {ref: {k: np.sign(sf[k][cond][ref].fillna(0).cumsum().shift(LAG[cond])) for k in fids} for ref in ("LS", "LO")}

                def comp(pol, zsrc):
                    tot, cnt = None, None
                    for k in fids:
                        p = pol[k]
                        p = pd.Series(p, index=idx) if np.isscalar(p) else p.reindex(idx).fillna(0)
                        z = zsrc[k].where(M)
                        tot = z.mul(p, axis=0).fillna(0) if tot is None else tot + z.mul(p, axis=0).fillna(0)
                        used = z.notna().mul((p != 0).astype(float), axis=0)
                        cnt = used if cnt is None else cnt + used
                    return (tot / cnt.replace(0, np.nan)).where(M)
                comps = {("static", "cs"): comp(stat, zcs), ("dynLS", "cs"): comp(dyn["LS"], zcs), ("dynLO", "cs"): comp(dyn["LO"], zcs),
                         ("static", "ts"): comp(stat, tsz), ("dynLS", "ts"): comp(dyn["LS"], tsz), ("dynLO", "ts"): comp(dyn["LO"], tsz)}
                for method in ("P0", "P1", "P2", "P3"):
                    for pname, (pol, lo) in {"static_LS": ("static", False), "dynamic_LS": ("dynLS", False),
                                             "static_LO": ("static", True), "dynamic_LO": ("dynLO", True)}.items():
                        cmat = comps[(pol, "ts" if method == "P2" else "cs")].to_numpy(float)
                        if method == "P0":
                            Wa = decile(cmat, 0.10, minn["P0"], lo)
                        elif method == "P1":
                            Wa = decile(cmat, 0.20, minn["P1"], lo)
                        elif method == "P2":
                            Wa = ts_positions(cmat, lo)
                        else:
                            Wa = band(cmat, minn["P3"], lo)
                        W = pd.DataFrame(Wa, index=idx, columns=R.columns)
                        act = (W != 0).any(axis=1)
                        if not act.any():
                            continue
                        g = (W * np.expm1(fwd[cond].fillna(0))).sum(axis=1)
                        tw = W.diff().abs()
                        tw.iloc[0] = W.iloc[0].abs()
                        turn = tw.sum(axis=1)
                        cs_ = {k: (tw * v).sum(axis=1) for k, v in costs.items()}
                        ge, te = g[act].reindex(evl).dropna(), turn[act].reindex(evl).dropna()
                        rec = {"universe": u, "group": gname, "n_factors": len(fids), "method": method, "portfolio": pname, "timing": cond,
                               "paper_reproduction": method == "P0", "executable": cond != "E1",
                               "days_with_portfolio_eval": int(act.reindex(evl).sum()), "positions_mean": float((W != 0).sum(axis=1)[act].mean()),
                               "gross_sharpe_eval": sharpe(ge), "gross_mean_daily_bp": float(ge.mean() * 1e4) if len(ge) else None,
                               "turnover_daily": float(te.mean()) if len(te) else None,
                               "breakeven_cost_per_side_bp": float(ge.mean() / te.mean() * 1e4) if len(te) and te.mean() > 0 else None,
                               "avg_C3_per_side_bp_traded": float((cs_["C3"][act].reindex(evl) .sum() / te.sum()) * 1e4) if len(te) and te.sum() > 0 else None,
                               "gross_sharpe_recent_1y": sharpe(g[act].reindex(per["recent_1y"]))}
                        nets = {"PAPER_OW": g - turn * 0.00025, "PAPER_RT": g - turn * 0.000125, **{k: g - v for k, v in cs_.items()}}
                        for k, r in nets.items():
                            re = r[act].reindex(evl)
                            rec[f"net_sharpe_{k}"] = sharpe(re)
                            rec[f"net_cum_{k}"] = float((1 + re.dropna().clip(lower=-0.999)).prod() - 1) if re.notna().any() else None
                            rec[f"net_pnl_krw_per_year_{k}"] = float(re.mean() * PPY * cfg["capital_krw"]) if re.notna().any() else None
                        rows.append(rec)
                        if gname == "MULTI_AB" and pname in ("static_LS", "static_LO") and cond in ("E2", "E3"):
                            for bp in SENS_BP:
                                sens.append({"universe": u, "method": method, "portfolio": pname, "timing": cond, "cost_per_side_bp": bp,
                                             "net_sharpe_eval": sharpe((g - turn * bp / 1e4)[act].reindex(evl))})
            print(u, gname, round(time.time() - t0), "s", flush=True)
    REP.mkdir(parents=True, exist_ok=True)
    bt = pd.DataFrame(rows)
    bt.to_csv(REP / "LOW_COST_UNIVERSE_BACKTEST.csv", index=False, encoding="utf-8")
    pd.DataFrame(sens).to_csv(REP / "TRANSACTION_COST_SENSITIVITY.csv", index=False, encoding="utf-8")
    pd.DataFrame(single).to_csv(REP / "LOW_COST_SINGLE_FACTOR.csv", index=False, encoding="utf-8")
    write_json(OUT / "backtest_summary.json", {"generated_at": now_kst_iso(), "config": cfg["version"], "paper40": cfg40["version"],
                                               "rows": int(len(bt)), "runtime_s": round(time.time() - t0, 1), "llm_calls": 0, "nh_orders": 0})
    print("done", len(bt), round(time.time() - t0), "s")


if __name__ == "__main__":
    main()
