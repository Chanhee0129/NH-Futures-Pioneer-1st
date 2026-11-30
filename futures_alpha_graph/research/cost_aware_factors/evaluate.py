"""Cost-aware factors — validation, predictive power, walk-forward backtests of every factor set (B0, B1, B2-B4, R0).

  python -m futures_alpha_graph.research.cost_aware_factors.evaluate

Refuses to run unless the protocol is frozen. Per factor x class and fold: direction (sign of train IC at the factor's
horizon, embargo 20 sessions) and the P3 slope are estimated on train only; validation and test slices are taken
from the same fold's daily series; the historical evaluation is the concatenation of the four test slices.
Outputs (reports/cost_aware_factors/): FACTOR_VALIDATION_RESULTS.csv, FACTOR_IC_RESULTS.csv, FACTOR_SIGNAL_DECAY.csv,
FACTOR_BACKTEST_RESULTS.csv, WALK_FORWARD_RESULTS.csv, TURNOVER_ANALYSIS.csv, TRANSACTION_COST_SENSITIVITY.csv;
artifacts/cost_aware_factors/eval_daily.pkl (daily E4 series, git-ignored).
"""
from __future__ import annotations

import json
import pickle
import time

import numpy as np
import pandas as pd

from futures_alpha_graph.research.cost_aware_factors import engine, prompts, protocol, random_control, validate
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json

OUT = ARTIFACTS / "cost_aware_factors"
REP = PKG / "reports" / "cost_aware_factors"
GMAP = {"EQUITY_INDEX": "A", "TREASURY_BOND": "B", "CURRENCY": "C", "SINGLE_STOCK": "D"}


def factor_sets(cfg: dict) -> list[dict]:
    facs = []
    for b in cfg["factor_sets"]["B0"]:
        for g in b["classes"]:
            facs.append({"factor_id": f"{b['factor_id']}@{g}" if len(b["classes"]) > 1 else b["factor_id"], "base_id": b["factor_id"],
                         "experiment_group": "B0", "g": g, "formula_dsl": b["expr"], "factor_direction": b["direction"],
                         "prediction_horizon_days": b["horizon"], "factor_name": b["factor_id"], "economic_hypothesis": b["rationale"],
                         "class_specific": len(b["classes"]) == 1})
    p40 = json.loads((PKG / "configs" / "track1_paper40.json").read_text(encoding="utf-8"))
    for f in p40["factors"]:
        if not f.get("expr"):
            continue
        for g in "ABCD":
            facs.append({"factor_id": f"B1-{f['factor_id']}@{g}", "base_id": f["factor_id"], "experiment_group": "B1", "g": g,
                         "formula_dsl": f["expr"], "factor_direction": "positive", "prediction_horizon_days": 1,
                         "factor_name": f["abbr"], "economic_hypothesis": f.get("assumptions", ""), "class_specific": False})
    llm = json.loads((OUT / "llm" / "main" / "factors.json").read_text(encoding="utf-8"))["factors"]
    for arm, lst in llm.items():
        for f in lst:
            facs.append(f | {"g": GMAP[f["asset_class"]], "base_id": f["factor_id"], "class_specific": True,
                             "formula_raw": str(f.get("formula_dsl") or ""), "formula_dsl": prompts.to_dsl(f.get("formula_dsl"))})
    for f in random_control.sample(cfg["factor_sets"]["R0"]["seed"]):
        facs.append(f | {"g": f["asset_class"], "base_id": f["factor_id"], "class_specific": True})
    return facs


def slice_rows(D, a, b, drop_tail=0):
    rows = D.idx[(D.dates >= pd.Timestamp(a)) & (D.dates <= pd.Timestamp(b))]
    return rows[:-drop_tail] if drop_tail else rows


def seg_metrics(o: dict, rows, prefix="") -> dict:
    g = o["gross"].loc[rows]
    m = {}
    for k in ("gross",) + tuple(engine.COSTS):
        p = engine.perf(o[k].loc[rows] if k != "gross" else g)
        m[f"{prefix}sharpe_{k}"] = p["sharpe"]
        m[f"{prefix}ann_{k}"] = p["ann_return"]
    p3 = engine.perf(o["C3"].loc[rows])
    turn, gx, tu = o["turnover"].loc[rows].mean(), o["gross_exposure"].loc[rows].mean(), o["trade_units"].loc[rows].mean()
    m |= {f"{prefix}mdd_C3": p3["mdd"], f"{prefix}sortino_C3": p3["sortino"], f"{prefix}calmar_C3": p3["calmar"],
          f"{prefix}profit_factor_C3": p3["profit_factor"], f"{prefix}vol_C3": p3["ann_vol"],
          f"{prefix}nw_t_C3": engine.nw_t(o["C3"].loc[rows]), f"{prefix}nw_t_gross": engine.nw_t(g),
          f"{prefix}turnover": float(turn), f"{prefix}gross_exposure": float(gx),
          f"{prefix}holding_days": float(2 * gx / turn) if turn > 1e-9 else None,
          f"{prefix}breakeven_bp": float(g.mean() / tu * 1e4) if tu > 1e-9 else None,
          f"{prefix}trades": int(o["sign_changes"].loc[rows].sum()), f"{prefix}active_share": float((o["gross_exposure"].loc[rows] > 0).mean())}
    return m


_W = {}


def _init(cfg):
    _W["D"] = engine.Data()
    _W["meta"] = {f["factor_id"]: f for f in factor_sets(cfg)}
    _W["folds"], _W["emb"] = cfg["folds"], cfg["embargo_sessions"]


def eval_one(fid):
    D, meta, folds, emb = _W["D"], _W["meta"], _W["folds"], _W["emb"]
    ic_rows, decay_rows, bt_rows, wf_rows, daily = [], [], [], [], {}
    hist_rows = [r for fo in folds for r in slice_rows(D, *fo["test"])]
    f = meta[fid]
    g = f["g"]
    sc = D.score(f["formula_dsl"], g)
    E0 = D.elig[g].reindex(columns=sc.columns).fillna(False)
    z = engine.ts_z(sc) if g in engine.TS_GROUPS else engine.cs_z(sc, E0)
    E = D.elig[g].reindex(columns=z.columns).fillna(False)
    h = engine.snap_h(f.get("prediction_horizon_days"))
    T = engine.timing_of(f["formula_dsl"])
    dec = 1.0 if str(f.get("factor_direction", "positive")).lower() == "positive" else -1.0
    fwdh = {hh: engine.fwd_h(D, T, hh) for hh in engine.HORIZONS}
    per_fold = []
    series = {p: {"E0": [], "E1": [], "E2": [], "E3": []} for p in engine.POLICIES}
    for fo in folds:
        trr = slice_rows(D, *fo["train"], drop_tail=emb)
        st = engine.ic_stats(z, fwdh[h], E, trr, g)
        d = float(np.sign(st["ic"])) if st["ic"] else 1.0
        d = d or 1.0
        s = z * d
        a = s.where(E).loc[trr].stack()
        b = fwdh[h].where(E).loc[trr].stack()
        j = pd.concat([a, b], axis=1, join="inner").dropna()
        beta = float((j.iloc[:, 0] * j.iloc[:, 1]).sum() / (j.iloc[:, 0] ** 2).sum()) if len(j) > 50 else 0.0
        vrows, trows = slice_rows(D, *fo["val"]), slice_rows(D, *fo["test"])
        per_fold.append({"fold": fo["fold"], "train_ic": st["ic"], "direction": d, "agrees_with_declared": d == dec, "beta": beta})
        for pol in engine.POLICIES:
            W = engine.positions(D, g, s, pol, beta=beta, h=h, ts_signal=(engine.ts_z(sc) * d) if g == "D" else None)
            for tm in ("E0", "E1", "E2", "E3"):
                o = engine.pnl(D, W, tm)
                sgn = np.sign(W)
                o["sign_changes"] = (sgn.diff().abs() > 0).sum(axis=1)
                vm = seg_metrics(o, vrows, "val_")
                tmm = seg_metrics(o, trows, "test_")
                wf_rows.append({"factor_id": fid, "group": f["experiment_group"], "class": g, "fold": fo["fold"], "policy": pol,
                                "timing": tm, "is_E4": tm == T} | vm | tmm)
                keep = {k: o[k].loc[trows] for k in ("gross", "C0", "C1", "C2", "C3", "C4", "turnover", "gross_exposure", "trade_units", "sign_changes")}
                keep["pnl_inst"] = (W.loc[trows] * D.fwd[tm].reindex(columns=W.columns).fillna(0).loc[trows]).sum(axis=0)
                series[pol][tm].append(keep)
                if tm == T:
                    daily.setdefault((fid, pol), {})[fo["fold"]] = {"val": o["C3"].loc[vrows].astype("float32"),
                                                                   "val_gross": o["gross"].loc[vrows].astype("float32")}
        # IC by horizon on this fold's test slice (direction applied)
        for hh in engine.HORIZONS:
            st2 = engine.ic_stats(s, fwdh[hh], E, trows, g)
            decay_rows.append({"factor_id": fid, "group": f["experiment_group"], "class": g, "fold": fo["fold"], "horizon": hh,
                               "primary_horizon": hh == h} | {k: st2.get(k) for k in ("ic", "rank_ic", "icir", "hit", "n")})
        if fo is folds[-1]:
            last_s = s
    # concatenated historical evaluation
    for pol in engine.POLICIES:
        for tm in ("E0", "E1", "E2", "E3"):
            cat = {k: pd.concat([x[k] for x in series[pol][tm]]) for k in series[pol][tm][0] if k != "pnl_inst"}
            pinst = sum(x["pnl_inst"] for x in series[pol][tm])
            rows = cat["gross"].index
            m = seg_metrics(cat, rows, "")
            folds_pos = [float(x["C3"].sum() > 0) for x in series[pol][tm]]
            tot = pinst.abs().sum()
            bt_rows.append({"factor_id": fid, "group": f["experiment_group"], "class": g, "policy": pol, "timing": tm,
                            "is_E4": tm == T, "E4_timing": T, "horizon": h, "folds_positive_C3": int(sum(folds_pos[:3])),
                            "folds_positive_C3_all4": int(sum(folds_pos)),
                            "max_instrument_pnl_share": float(pinst.abs().max() / tot) if tot > 0 else None} | m)
            if tm == T:
                daily.setdefault((fid, pol), {})["hist"] = {k: v.astype("float32") for k, v in cat.items()}
    # signal persistence (hist): lag-1 autocorrelation of the signal
    sh = last_s.where(E).loc[hist_rows]
    if g in engine.TS_GROUPS:
        ac = np.nanmean([sh[c].autocorr(1) for c in sh.columns if sh[c].notna().sum() > 30]) if sh.notna().any().any() else np.nan
    else:
        rk = sh.rank(axis=1)
        ac = rk.corrwith(rk.shift(1), axis=1).mean()
    ic_rows.append({"factor_id": fid, "group": f["experiment_group"], "class": g, "horizon": h, "E4_timing": T,
                    "declared_direction": f.get("factor_direction"),
                    "direction_agreement_share": float(np.mean([p["agrees_with_declared"] for p in per_fold])),
                    "train_ic_F4": per_fold[-1]["train_ic"], "signal_autocorr_lag1": float(ac) if np.isfinite(ac) else None}
                   | {f"hist_{k}": v for k, v in engine.ic_stats(last_s * 0 + last_s, fwdh[h], E, hist_rows, g).items()})
    return ic_rows, decay_rows, bt_rows, wf_rows, daily


WF_KEEP = ["factor_id", "group", "class", "fold", "policy", "timing", "is_E4"] + [f"{p}{k}" for p in ("val_", "test_") for k in (
    "sharpe_gross", "sharpe_C1", "sharpe_C3", "sharpe_C4", "ann_C3", "mdd_C3", "nw_t_C3", "turnover", "holding_days", "breakeven_bp", "trades")]


def write_wf(WF: pd.DataFrame):
    """Full table (all timings, all metrics, ~35 MB) -> git-ignored gzip; E4 rows with key metrics -> reports."""
    WF.to_csv(OUT / "walk_forward_full.csv.gz", index=False, encoding="utf-8", compression="gzip")
    WF[WF.is_E4.astype(bool)][WF_KEEP].round(5).to_csv(REP / "WALK_FORWARD_RESULTS.csv", index=False, encoding="utf-8")


def run():
    t0 = time.time()
    cfg = protocol.load(require_frozen=True)
    D = engine.Data()
    facs = factor_sets(cfg)
    folds = cfg["folds"]
    emb = cfg["embargo_sessions"]
    # ---- validation (B1 first so LLM factors can be compared with it)
    b1 = [f for f in facs if f["experiment_group"] == "B1"]
    rest = [f for f in facs if f["experiment_group"] != "B1"]
    vb1, sb1 = validate.validate(D, b1, llm_limits=False)
    b1z = {}
    tr = slice_rows(D, *folds[-1]["train"])
    for fid, (sc, z) in sb1.items():
        g = fid[-1]
        b1z.setdefault(g, {})[fid] = z.where(D.elig[g].reindex(columns=z.columns).fillna(False)).loc[tr].stack()
    vr = []
    srest = {}
    for grp in ("B0", "B2", "B3", "B4", "R0"):
        sub = [f for f in rest if f["experiment_group"] == grp]
        v, s = validate.validate(D, sub, llm_limits=grp in ("B2", "B3", "B4", "R0"), b1_scores=b1z)
        vr.append(v)
        srest |= s
    V = pd.concat([vb1] + vr, ignore_index=True)
    scores = sb1 | srest
    meta = {f["factor_id"]: f for f in facs}
    V["declared_direction"] = V.factor_id.map(lambda i: meta[i].get("factor_direction"))
    V["declared_horizon"] = V.factor_id.map(lambda i: meta[i].get("prediction_horizon_days"))
    V["evaluated"] = V.factor_id.isin(scores.keys()) & (V.V1 == "PASS") & (V.get("V3") == "PASS") & (V.get("V6") == "PASS")
    V.to_csv(REP / "FACTOR_VALIDATION_RESULTS.csv", index=False, encoding="utf-8")
    print("validated", len(V), "valid", int(V.valid.sum()), round(time.time() - t0), "s", flush=True)

    # ---- per factor x class evaluation
    ic_rows, decay_rows, bt_rows, wf_rows, daily = [], [], [], [], {}
    hist_rows = [r for fo in folds for r in slice_rows(D, *fo["test"])]
    from multiprocessing import Pool
    todo = list(V.loc[V.evaluated, "factor_id"])
    del scores
    with Pool(6, initializer=_init, initargs=(cfg,)) as pool:
        for n_done, res in enumerate(pool.imap_unordered(eval_one, todo, chunksize=2)):
            a, b, c, d_, e = res
            ic_rows += a; decay_rows += b; bt_rows += c; wf_rows += d_; daily |= e
            if n_done % 10 == 0:
                print(n_done, "/", len(todo), round(time.time() - t0), "s", flush=True)
    IC, DEC, BT, WF = map(pd.DataFrame, (ic_rows, decay_rows, bt_rows, wf_rows))
    IC.to_csv(REP / "FACTOR_IC_RESULTS.csv", index=False, encoding="utf-8")
    DEC.to_csv(REP / "FACTOR_SIGNAL_DECAY.csv", index=False, encoding="utf-8")
    BT.to_csv(REP / "FACTOR_BACKTEST_RESULTS.csv", index=False, encoding="utf-8")
    write_wf(WF)
    e4 = BT[BT.is_E4]
    e4[["factor_id", "group", "class", "policy", "turnover", "gross_exposure", "holding_days", "trades", "breakeven_bp",
        "sharpe_gross", "sharpe_C3"]].to_csv(REP / "TURNOVER_ANALYSIS.csv", index=False, encoding="utf-8")
    e4[["factor_id", "group", "class", "policy"] + [f"sharpe_{k}" for k in ("gross",) + tuple(engine.COSTS)] + ["breakeven_bp"]].to_csv(
        REP / "TRANSACTION_COST_SENSITIVITY.csv", index=False, encoding="utf-8")
    with open(OUT / "eval_daily.pkl", "wb") as fh:
        pickle.dump({"daily": daily, "meta": {k: {kk: vv for kk, vv in v.items() if isinstance(vv, (str, int, float, bool, type(None)))}
                                               for k, v in meta.items()}}, fh, protocol=pickle.HIGHEST_PROTOCOL)
    write_json(OUT / "evaluate_summary.json", {"generated_at": now_kst_iso(), "factors": len(V), "valid": int(V.valid.sum()),
                                               "evaluated": int(V.evaluated.sum()), "seconds": round(time.time() - t0)})
    print("done", round(time.time() - t0), "s")


if __name__ == "__main__":
    run()
