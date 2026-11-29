"""Track 1 Paper-40 — E1..E4 evaluation of the frozen Table B1 reconstructions (configs/track1_paper40.json).

  python -m futures_alpha_graph.track1.paper40_eval

Refuses to run if the frozen config does not match its SHA-256. Single-factor (as published, and with the
polarity-segment sign) and the paper's static / dynamic polarity multi-factor portfolios, under
  E1 same-close diagnostic, E2 NH next open, E3 data.go.kr next close, E4 E3 + C_KR cost (+ E4_NH, E4_PAPER).
Outputs: reports/track1_dataset_audit/PAPER40_SINGLE_FACTOR_E1_E4.csv, PAPER40_MULTI_FACTOR_E1_E4.csv,
         artifacts/track1_dataset/paper40/summary.json (+ multi-factor equity curves)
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

CFGP = PKG / "configs" / "track1_paper40.json"
OUT = ARTIFACTS / "track1_dataset" / "paper40"
REP = PKG / "reports" / "track1_dataset_audit"
PPY = 252
PAPER_COST = 0.00025
LAG = {"E1": 1, "E2": 2, "E3": 2}


def forwards(R: pd.DataFrame, Roo: pd.DataFrame) -> dict:
    """Forward return earned by a position decided on the close of D (rows are decision dates).
    E1: D close -> D+1 close (same-close fill, diagnostic); E2: D+1 open -> D+2 open; E3: D+1 close -> D+2 close."""
    return {"E1": R.shift(-1), "E2": Roo.shift(-2), "E3": R.shift(-2)}


def check_freeze() -> dict:
    want = (PKG / "configs" / "track1_paper40.sha256").read_text().strip()
    got = hashlib.sha256(CFGP.read_bytes()).hexdigest()
    if want != got:
        raise SystemExit(f"frozen config changed: {got} != {want}")
    return read_json(CFGP)


def perf(r: pd.Series) -> dict:
    r = r.dropna()
    if len(r) < 20 or r.std() == 0:
        return {"n": int(len(r)), "sharpe": None, "ann_return": None, "cum_return": None, "max_drawdown": None, "t": None}
    eq = (1 + r.clip(lower=-0.999)).cumprod()
    return {"n": int(len(r)), "sharpe": float(r.mean() / r.std() * np.sqrt(PPY)), "ann_return": float(r.mean() * PPY),
            "cum_return": float(eq.iloc[-1] - 1), "max_drawdown": float((eq / eq.cummax() - 1).min()),
            "t": float(r.mean() / r.std() * np.sqrt(len(r)))}


def ic(s: pd.DataFrame, fw: pd.DataFrame, rank: bool) -> pd.Series:
    a, b = (s.rank(axis=1), fw.where(s.notna()).rank(axis=1)) if rank else (s, fw.where(s.notna()))
    ok = (s.notna() & fw.notna()).sum(axis=1) >= kr_eval.MIN_N
    return a[ok].corrwith(b[ok], axis=1).dropna()


def cs_z(s: pd.DataFrame) -> pd.DataFrame:
    return s.sub(s.mean(axis=1), axis=0).div(s.std(axis=1).replace(0, np.nan), axis=0).clip(-3, 3)


def run():
    t0 = time.time()
    cfg = check_freeze()
    data = kr_eval.load()
    frames, idx, R, Roo, CK, notional, U = data
    M = U["KR_PAPER"]
    ck = CK.fillna(CK.stack().median())
    fwd = forwards(R, Roo)
    d = idx.tz_localize(None)
    per = {k: idx[(d >= pd.Timestamp(v[0])) & (d <= pd.Timestamp(v[1]))] for k, v in cfg["periods"].items() if isinstance(v, list)}
    seg = per["polarity_segment"]
    ev = dsl.Evaluator(frames, idx)
    facs = [f for f in cfg["factors"] if f["expr"]]
    single_rows, gross, scores = [], {}, {}

    def series_for(W, cond):
        g = (W * np.expm1(fwd[cond].fillna(0))).sum(axis=1)
        turn = W.diff().abs()
        turn.iloc[0] = W.iloc[0].abs()
        return g, (turn * ck).sum(axis=1), turn.sum(axis=1) * PAPER_COST, turn.sum(axis=1)

    for f in facs:
        sc = pd.DataFrame({c: ev.eval(paper40.parse(paper_factors.instantiate(f["expr"], c))) for c in frames})
        s = sc.reindex(columns=R.columns).where(M)
        scores[f["factor_id"]] = s
        Wls = pd.DataFrame(kr_eval.weights(s.to_numpy(float), False), index=idx, columns=s.columns)
        Wlo = pd.DataFrame(kr_eval.weights(s.to_numpy(float), True), index=idx, columns=s.columns)
        Wlo_neg = pd.DataFrame(kr_eval.weights((-s).to_numpy(float), True), index=idx, columns=s.columns)
        act = (Wls != 0).any(axis=1)
        gross[f["factor_id"]] = {}
        for cond in ("E1", "E2", "E3"):
            gls, cls_kr, cls_p, turn = series_for(Wls, cond)
            glo, clo_kr, clo_p, _ = series_for(Wlo, cond)
            glon, clon_kr, clon_p, _ = series_for(Wlo_neg, cond)
            gross[f["factor_id"]][cond] = {"LS": gls.where(act), "LO": glo.where(act)}
            sign = float(np.sign(gls[act].reindex(seg).mean())) or 1.0
            zero = gls * 0
            variants = {cond: (zero, zero, zero)}                      # (cost LS, cost LO, cost LO on the bottom decile)
            if cond == "E3":
                variants["E4"] = (cls_kr, clo_kr, clon_kr)
                variants["E4_PAPER"] = (cls_p, clo_p, clon_p)
            if cond == "E2":
                variants["E4_NH"] = (cls_kr, clo_kr, clon_kr)
            ics, rics = ic(s, fwd[cond], False), ic(s, fwd[cond], True)
            for vname, (c_ls, c_lo, c_lon) in variants.items():
                ls_r, lo_r = gls - c_ls, glo - c_lo
                ls_signed = sign * gls - c_ls
                lo_signed = (glo - c_lo) if sign > 0 else (glon - c_lon)
                rec = {"factor_id": f["factor_id"], "row": f["row"], "abbr": f["abbr"], "class": f["class"], "condition": vname,
                       "executable": vname not in ("E1",), "training_sign": int(sign), "turnover_ls": float(turn[act].mean())}
                for pk, pidx in per.items():
                    for side, r in (("LS", ls_r), ("LO", lo_r), ("LS_trainsign", ls_signed), ("LO_trainsign", lo_signed)):
                        pr = perf(r[act].reindex(pidx))
                        for mk in ("sharpe", "ann_return", "cum_return", "max_drawdown", "t"):
                            rec[f"{side}_{pk}_{mk}"] = pr[mk]
                    ii, rr = ics.reindex(pidx).dropna(), rics.reindex(pidx).dropna()
                    rec[f"IC_{pk}"] = float(ii.mean()) if len(ii) else None
                    rec[f"RankIC_{pk}"] = float(rr.mean()) if len(rr) else None
                    rec[f"RankIC_t_{pk}"] = float(rr.mean() / rr.std() * np.sqrt(len(rr))) if len(rr) > 3 and rr.std() > 0 else None
                single_rows.append(rec)
        print(f["factor_id"], round(time.time() - t0), "s", flush=True)
    single = pd.DataFrame(single_rows)
    # --------------------------------------------------------------------------- multi-factor (paper Sec. 3.2)
    groups = {"MULTI_AB": [f["factor_id"] for f in facs if f["class"] in ("A", "B")],
              "MULTI_ALL": [f["factor_id"] for f in facs]}
    zs = {k: cs_z(v) for k, v in scores.items()}
    multi_rows, curves = [], {}
    for gname, fids in groups.items():
        for cond in ("E1", "E2", "E3"):
            stat = {k: float(np.sign(gross[k][cond]["LS"].reindex(seg).mean())) for k in fids}
            dyn = {ref: {k: np.sign(gross[k][cond][ref].fillna(0).cumsum().shift(LAG[cond])) for k in fids} for ref in ("LS", "LO")}

            def composite(pol: dict) -> pd.DataFrame:
                tot, cnt = None, None
                for k in fids:
                    p = pol[k]
                    p = pd.Series(p, index=idx) if np.isscalar(p) else p.reindex(idx).fillna(0)
                    term = zs[k].mul(p, axis=0)
                    used = zs[k].notna().mul((p != 0).astype(float), axis=0)
                    tot = term.fillna(0) if tot is None else tot + term.fillna(0)
                    cnt = used if cnt is None else cnt + used
                return (tot / cnt.replace(0, np.nan)).where(M)
            comps = {"static": composite(stat), "dyn_refLS": composite(dyn["LS"]), "dyn_refLO": composite(dyn["LO"])}
            ports = {"static_LS": ("static", False), "static_LO": ("static", True), "dynamic_LS_refLS": ("dyn_refLS", False),
                     "dynamic_LS_refLO": ("dyn_refLO", False), "dynamic_LO_refLO": ("dyn_refLO", True), "dynamic_LO_refLS": ("dyn_refLS", True)}
            for pname, (ck_name, lo) in ports.items():
                comp = comps[ck_name]
                W = pd.DataFrame(kr_eval.weights(comp.to_numpy(float), lo), index=idx, columns=comp.columns)
                act = (W != 0).any(axis=1)
                g, c_kr, c_p, turn = series_for(W, cond)
                vs = {cond: g}
                if cond == "E3":
                    vs["E4"], vs["E4_PAPER"] = g - c_kr, g - c_p
                if cond == "E2":
                    vs["E4_NH"] = g - c_kr
                for vname, r in vs.items():
                    rec = {"group": gname, "n_factors": len(fids), "portfolio": pname, "condition": vname, "executable": vname != "E1",
                           "turnover": float(turn[act].mean()) if act.any() else None,
                           "static_polarity_positive": int(sum(1 for v in stat.values() if v > 0))}
                    for pk, pidx in per.items():
                        pr = perf(r[act].reindex(pidx))
                        for mk in ("sharpe", "ann_return", "cum_return", "max_drawdown", "t"):
                            rec[f"{pk}_{mk}"] = pr[mk]
                    multi_rows.append(rec)
                    if pname in ("static_LS", "dynamic_LS_refLS"):
                        eq = (1 + r[act].reindex(per["evaluation"]).fillna(0)).cumprod()
                        curves[f"{gname}:{pname}:{vname}"] = [{"t": str(t.date()), "v": round(float(v), 5)} for t, v in eq.iloc[::5].items()]
    multi = pd.DataFrame(multi_rows)
    # consistency with the frozen engine: P40-03 CMDI == B1-03 CMDI (same expression)
    ke = pd.read_csv(REP / "KR_FACTOR_EVALUATION.csv")
    k = ke[(ke.factor_id == "B1-03-CMDI") & (ke.universe == "KR_PAPER")]
    mine = single[(single.factor_id == "P40-03-CMDI") & (single.condition == "E3")]
    consistency = {"kr_eval_B1-03_primary_C0_full_sharpe": float(k["ls_primary_C0_full_sharpe"].iloc[0]) if len(k) else None,
                   "paper40_P40-03_E3_full_sharpe": float(mine["LS_full_sharpe"].iloc[0]) if len(mine) else None}
    return single, multi, curves, consistency, cfg, round(time.time() - t0, 1)


def main():
    single, multi, curves, consistency, cfg, rt = run()
    REP.mkdir(parents=True, exist_ok=True)
    single.to_csv(REP / "PAPER40_SINGLE_FACTOR_E1_E4.csv", index=False, encoding="utf-8")
    multi.to_csv(REP / "PAPER40_MULTI_FACTOR_E1_E4.csv", index=False, encoding="utf-8")
    agg = {}
    for (cond, cls), g in single.groupby(["condition", "class"]):
        agg[f"{cond}:{cls}"] = {"factors": int(len(g)), "median_sharpe_LS_eval": float(g.LS_evaluation_sharpe.median()),
                                "median_sharpe_LS_full": float(g.LS_full_sharpe.median()),
                                "n_t_gt_2_LS_eval": int((g.LS_evaluation_t > 2).sum()), "n_t_lt_minus2_LS_eval": int((g.LS_evaluation_t < -2).sum()),
                                "median_sharpe_LS_trainsign_eval": float(g.LS_trainsign_evaluation_sharpe.median()),
                                "n_t_gt_2_LS_trainsign_eval": int((g.LS_trainsign_evaluation_t > 2).sum()),
                                "median_rank_ic_eval": float(g.RankIC_evaluation.median()), "median_abs_rank_ic_eval": float(g.RankIC_evaluation.abs().median()),
                                "median_cum_return_LS_eval": float(g.LS_evaluation_cum_return.median()), "median_turnover": float(g.turnover_ls.median())}
    allc = {}
    for cond, g in single.groupby("condition"):
        allc[cond] = {"median_sharpe_LS_eval": float(g.LS_evaluation_sharpe.median()), "median_abs_sharpe_LS_eval": float(g.LS_evaluation_sharpe.abs().median()),
                      "n_t_gt_2": int((g.LS_evaluation_t > 2).sum()), "n_t_lt_minus2": int((g.LS_evaluation_t < -2).sum()),
                      "median_sharpe_trainsign_eval": float(g.LS_trainsign_evaluation_sharpe.median()),
                      "n_trainsign_t_gt_2": int((g.LS_trainsign_evaluation_t > 2).sum()), "median_rank_ic_eval": float(g.RankIC_evaluation.median())}
    summ = {"generated_at": now_kst_iso(), "config_version": cfg["version"], "config_sha256": (PKG / "configs" / "track1_paper40.sha256").read_text().strip(),
            "by_condition": allc, "by_condition_class": agg, "multi": multi.to_dict(orient="records"), "consistency_check": consistency,
            "runtime_s": rt, "llm_calls": 0, "nh_orders": 0}
    OUT.mkdir(parents=True, exist_ok=True)
    write_json(OUT / "summary.json", summ)
    write_json(OUT / "multi_curves.json", curves)
    print(json.dumps({"by_condition": allc, "consistency": consistency}, indent=1, default=str))


if __name__ == "__main__":
    main()
