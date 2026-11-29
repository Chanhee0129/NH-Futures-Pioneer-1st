"""Track 1 domestic — evaluate factors on the frozen KRX panel with the frozen protocol (configs/track1_kr_protocol.json).

  python -m futures_alpha_graph.track1.kr_eval [--arms B0,B1,B1R,B2,G1]

Every factor gets exactly the same universe, timing, portfolio, costs and periods. No selection, no sign flipping.
Outputs: reports/track1_dataset_audit/KR_FACTOR_EVALUATION.csv, artifacts/track1_dataset/kr_eval/summary.json
"""
from __future__ import annotations

import argparse
import json
import time

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest.dsr import deflated
from futures_alpha_graph.factors import dsl, paper_factors
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

KR = ARTIFACTS / "track1_dataset" / "kr"
OUT = ARTIFACTS / "track1_dataset" / "kr_eval"
REP = PKG / "reports" / "track1_dataset_audit"
P = read_json(PKG / "configs" / "track1_kr_protocol.json")
PPY = 252
MIN_N = P["universe"]["min_series_per_day"]


# ------------------------------------------------------------------------------------------------ data
def load():
    panel = pd.read_parquet(KR / "kr_panel.parquet")
    elig = pd.read_parquet(KR / "kr_pit_eligibility.parquet")
    masks = pd.read_parquet(KR / "kr_return_masks.parquet")
    ticks = pd.read_parquet(KR / "kr_ticks.parquet").set_index(["product", "ym"]).tick
    rows = pd.read_parquet(KR / "kr_futures_all_rows.parquet", columns=["date", "session", "srtnCd", "mkp"])
    rows = rows[(rows.session == "DAY") & (rows.mkp > 0)].drop_duplicates(["srtnCd", "date"]).sort_values(["srtnCd", "date"])
    rows["prev_open"] = rows.groupby("srtnCd").mkp.shift()
    oo = rows.set_index(["srtnCd", "date"])
    p = panel[panel.quality_status == "OK"].copy()
    bad = set(zip(masks.futuresname, masks.date))
    p.loc[[(f, d) in bad for f, d in zip(p.futuresname, p.date)], "return"] = np.nan
    key = list(zip(p.contract_id, p.date))
    p["ret_oo"] = np.log(oo.mkp.reindex(key).to_numpy() / oo.prev_open.reindex(key).to_numpy())
    p.loc[[(f, d) in bad for f, d in zip(p.futuresname, p.date)], "ret_oo"] = np.nan
    p["ym"] = p.date.dt.to_period("M").astype(str)
    p["cost_kr"] = 0.000025 + np.array([ticks.get((a, b), np.nan) for a, b in zip(p["product"], p.ym)]) / p.close
    names = sorted(p["product"].unique())
    code = {n: f"K{i:03d}" for i, n in enumerate(names)}
    p["code"] = p["product"].map(code) + np.where(p.contract_role == "SECOND", "_M2", "")
    second_close = p[p.contract_role == "SECOND"].set_index(["product", "date"]).close
    frames = {}
    for c, g in p.groupby("code"):
        g = g.sort_values("date")
        r = g["return"].fillna(0.0)
        idx_px = g.close.iloc[0] * np.exp(r.cumsum())           # point-in-time same-contract return index
        k = (idx_px / g.close).to_numpy()
        f = pd.DataFrame({"start_utc": g.date.dt.tz_localize("UTC").to_numpy(), "open": g.open.to_numpy(), "high": g.high.to_numpy(),
                          "low": g.low.to_numpy(), "close": g.close.to_numpy(), "volume": g.volume.to_numpy(),
                          "amount": g.amount.to_numpy(), "spot": g.spot_price.to_numpy(), "basis": g.basis.to_numpy(),
                          "prem": g.futures_premium_discount.to_numpy(), "open_interest": g.open_interest.to_numpy()})
        f["close2"] = second_close.reindex(list(zip(g["product"], g.date))).to_numpy() if not c.endswith("_M2") else np.nan
        f["adj_close"] = idx_px.to_numpy()
        f["adj_open"], f["adj_high"], f["adj_low"] = f.open * k, f.high * k, f.low * k
        f["ret"] = g["return"].to_numpy()
        frames[c] = f
    idx = pd.DatetimeIndex(sorted(p.date.unique())).tz_localize("UTC")
    piv = lambda col: p.pivot_table(index="date", columns="code", values=col, aggfunc="first").reindex(idx.tz_localize(None)).set_index(idx)
    R, Roo, CK = piv("return"), piv("ret_oo"), piv("cost_kr")
    notional = piv("close") * piv("contract_multiplier_est")
    fn2code = dict(zip(p.futuresname, p.code))
    E = elig.rename(columns=fn2code)
    E = E[[c for c in E.columns if c in R.columns]].reindex(index=idx.tz_localize(None)).fillna(False).astype(bool).set_index(idx)
    E = E.reindex(columns=R.columns, fill_value=False)
    cls = p.groupby("code").asset_class.first()
    role = p.groupby("code").contract_role.first()
    U = {"KR_PAPER": E, "KR_MAIN": E & pd.DataFrame({c: role[c] == "MAIN" for c in E.columns}, index=E.index),
         "KR_NON_STOCK": E & pd.DataFrame({c: role[c] == "MAIN" and cls[c] != "SINGLE_STOCK" for c in E.columns}, index=E.index)}
    return frames, idx, R, Roo, CK, notional, U


# ------------------------------------------------------------------------------------------------ portfolio
def weights(sc: np.ndarray, long_only: bool) -> np.ndarray:
    W = np.zeros_like(sc)
    for i in range(sc.shape[0]):
        ok = np.where(np.isfinite(sc[i]))[0]
        n = len(ok)
        if n < MIN_N:
            continue
        k = max(1, int(np.floor(0.10 * n)))
        o = ok[np.argsort(sc[i, ok], kind="mergesort")]
        W[i, o[-k:]] = 1.0 / k
        if not long_only:
            W[i, o[:k]] = -1.0 / k
    return W


def perf(r: pd.Series) -> dict:
    r = r.dropna()
    if len(r) < 20 or r.std() == 0:
        return {"n": int(len(r)), "ann_return": None, "sharpe": None, "t": None, "max_drawdown": None, "daily_sr": None, "skew": None, "kurt": None}
    eq = (1 + r.clip(lower=-0.999)).cumprod()
    return {"n": int(len(r)), "ann_return": float(r.mean() * PPY), "sharpe": float(r.mean() / r.std() * np.sqrt(PPY)),
            "t": float(r.mean() / r.std() * np.sqrt(len(r))), "max_drawdown": float((eq / eq.cummax() - 1).min()),
            "daily_sr": float(r.mean() / r.std()), "skew": float(r.skew()), "kurt": float(r.kurt() + 3)}


def periods(idx) -> dict:
    d = idx.tz_localize(None)
    pr = P["periods"]
    out = {}
    for k in ("historical_pre_gpt4o_cutoff", "post_gpt4o_cutoff", "post_claude_cutoff", "full"):
        a, b = pr[k]
        out[k] = idx[(d >= pd.Timestamp(a)) & (d <= pd.Timestamp(b))]
    fwd = idx[d > pd.Timestamp(pr["full"][1])]          # forward test: data published after the freeze (empty until then)
    if len(fwd):
        out["forward_test"] = fwd
    return out


def evaluate_factor(sc: pd.DataFrame, data, per) -> dict:
    frames, idx, R, Roo, CK, notional, U = data
    fwd = {"primary": R.shift(-2), "nh_open": Roo.shift(-2), "lag0_reference": R.shift(-1)}
    out = {}
    for u, M in U.items():
        s = sc.reindex(columns=R.columns).where(M)
        cover = s.notna().sum(axis=1)
        rec = {"coverage_median": float(cover[cover > 0].median()) if (cover > 0).any() else 0.0,
               "days_with_portfolio": int((cover >= MIN_N).sum())}
        if u == "KR_NON_STOCK":
            out[u] = rec | {"note": "non-stock MAIN series: median below the 10-series minimum on most days; coverage only"}
            continue
        for side in ("ls", "lo"):
            W = pd.DataFrame(weights(s.to_numpy(float), side == "lo"), index=s.index, columns=s.columns)
            act = (W != 0).any(axis=1)
            turn = W.diff().abs()
            turn.iloc[0] = W.iloc[0].abs()
            series = {}
            for tk, fw in fwd.items():
                g = (W * np.expm1(fw.fillna(0))).sum(axis=1)
                series[f"{tk}_C0"] = g
                if tk == "primary":
                    series["primary_C1a"] = g - turn.sum(axis=1) * 0.00025
                    series["primary_CKR"] = g - (turn * CK.fillna(CK.stack().median())).sum(axis=1)
                if tk == "nh_open":
                    series["nh_open_CKR"] = g - (turn * CK.fillna(CK.stack().median())).sum(axis=1)
            # integer contracts at 1bn KRW, primary timing, C_KR
            cap = P["integer_contracts"]["capitals_krw"][0]
            n = (W * cap / notional).round()
            wr = (n * notional / cap).fillna(0)
            tr = wr.diff().abs()
            tr.iloc[0] = wr.iloc[0].abs()
            series["int1bn_CKR"] = (wr * np.expm1(fwd["primary"].fillna(0))).sum(axis=1) - (tr * CK.fillna(CK.stack().median())).sum(axis=1)
            for sk, sr in series.items():
                for pk, pidx in per.items():
                    pr = perf(sr[act].reindex(pidx).dropna())
                    for mk in ("ann_return", "sharpe", "t", "max_drawdown", "n", "daily_sr", "skew", "kurt"):
                        rec[f"{side}_{sk}_{pk}_{mk}"] = pr[mk]
            rec[f"{side}_turnover"] = float(turn.sum(axis=1)[act].mean()) if act.any() else None
        a = s.rank(axis=1)
        b = fwd["primary"].where(s.notna()).rank(axis=1)
        ok = (s.notna() & fwd["primary"].notna()).sum(axis=1) >= MIN_N
        ic = a[ok].corrwith(b[ok], axis=1).dropna()
        rec["rank_ic_mean"] = float(ic.mean()) if len(ic) else None
        rec["rank_ic_t"] = float(ic.mean() / ic.std() * np.sqrt(len(ic))) if len(ic) > 3 and ic.std() > 0 else None
        out[u] = rec
    return out


def factor_sets(arms: list[str]) -> list[tuple[str, dict]]:
    from futures_alpha_graph.track1 import kr_factorsets
    pilot = pd.read_csv(ARTIFACTS / "track1_dataset" / "quality" / "factor_pilot.csv")
    ok43 = set(pilot.loc[pilot.pilot_status == "COMPUTED", "factor_id"])
    b2 = read_json(ARTIFACTS / "paper" / "llm_factors_B2_daily.json", {}).get("factors", [])
    sets = {"B0": paper_factors.b0_daily(), "B1": [f for f in paper_factors.b1_audit() if f.get("expr")],
            "B1R": kr_factorsets.b1r(), "B2": b2}
    g = read_json(ARTIFACTS / "track1_dataset" / "kr_llm" / "pilot_factors.json", {})
    sets["G1"] = [f for f in g.get("factors", []) if f.get("dsl_valid")]
    out = []
    for arm in arms:
        for f in sets.get(arm, []):
            if arm in ("B0", "B1", "B2") and f["factor_id"] not in ok43:
                continue
            out.append((arm, f))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--arms", default="B0,B1,B1R,B2,G1")
    a = ap.parse_args(argv)
    t0 = time.time()
    data = load()
    frames, idx = data[0], data[1]
    per = periods(idx)
    ev = dsl.Evaluator(frames, idx)
    rows = []
    for arm, f in factor_sets(a.arms.split(",")):
        expr = f.get("expr") or f.get("factor_calculation")
        try:
            sc = pd.DataFrame({c: ev.eval(dsl.parse(paper_factors.instantiate(expr, c))) for c in frames})
        except Exception as e:
            rows.append({"arm": arm, "factor_id": f["factor_id"], "universe": "KR_PAPER", "state": "EVALUATION_ERROR", "error": str(e)[:150]})
            continue
        res = evaluate_factor(sc, data, per)
        for u, rec in res.items():
            rows.append({"arm": arm, "factor_id": f["factor_id"], "universe": u, "state": "EVALUATED", **rec})
        print(arm, f["factor_id"], round(time.time() - t0), "s", flush=True)
    df = pd.DataFrame(rows)
    from scipy.stats import norm
    tcol = "ls_primary_CKR_full_t"
    df["p_two_sided"] = np.nan
    df["bh_q_within_arm"] = np.nan
    for (arm, u), g in df[(df.state == "EVALUATED") & df[tcol].notna()].groupby(["arm", "universe"]):
        pv = pd.Series(2 * (1 - norm.cdf(g[tcol].abs())), index=g.index)
        o = pv.sort_values()
        q = (o * len(o) / np.arange(1, len(o) + 1)).iloc[::-1].cummin().iloc[::-1].clip(upper=1)
        df.loc[g.index, "p_two_sided"], df.loc[q.index, "bh_q_within_arm"] = pv, q
    REP.mkdir(parents=True, exist_ok=True)
    name = "KR_FACTOR_EVALUATION.csv" if set(a.arms.split(",")) != {"G1"} else "KR_PILOT_FACTOR_EVALUATION.csv"
    df.to_csv(REP / name, index=False, encoding="utf-8")
    agg = {}
    e = df[(df.state == "EVALUATED") & (df.universe != "KR_NON_STOCK")]
    for (arm, u), g in e.groupby(["arm", "universe"]):
        rec = {"factors": int(len(g))}
        for pk in per:
            s = g[f"ls_primary_CKR_{pk}_sharpe"]
            rec[pk] = {"median_sharpe_ls_CKR": float(s.median()) if s.notna().any() else None,
                       "median_sharpe_ls_C0": float(g[f"ls_primary_C0_{pk}_sharpe"].median()) if g[f"ls_primary_C0_{pk}_sharpe"].notna().any() else None,
                       "n_t_gt_2_CKR": int((g[f"ls_primary_CKR_{pk}_t"] > 2).sum()), "n_t_lt_minus2_CKR": int((g[f"ls_primary_CKR_{pk}_t"] < -2).sum()),
                       "n_t_gt_2_C0": int((g[f"ls_primary_C0_{pk}_t"] > 2).sum())}
        best = g.loc[g["ls_primary_CKR_full_sharpe"].idxmax()] if g["ls_primary_CKR_full_sharpe"].notna().any() else None
        if best is not None:
            rec["best_full_CKR"] = {"factor_id": best.factor_id, "sharpe": float(best["ls_primary_CKR_full_sharpe"]),
                                    "dsr": deflated(best["ls_primary_CKR_full_daily_sr"] or 0, int(best["ls_primary_CKR_full_n"] or 0),
                                                    best["ls_primary_CKR_full_skew"] or 0, best["ls_primary_CKR_full_kurt"] or 3,
                                                    g["ls_primary_CKR_full_daily_sr"].dropna().tolist())["dsr"]}
        rec["n_bh_q_lt_0_10"] = int((g["bh_q_within_arm"] < 0.10).sum())
        rec["median_turnover_ls"] = float(g["ls_turnover"].median())
        agg[f"{arm}:{u}"] = rec
    summ = {"generated_at": now_kst_iso(), "protocol": P["version"], "arms": a.arms, "aggregate": agg,
            "periods": {k: [str(v[0].date()), str(v[-1].date()), int(len(v))] for k, v in per.items()},
            "runtime_s": round(time.time() - t0, 1), "llm_calls": 0, "nh_calls": 0}
    OUT.mkdir(parents=True, exist_ok=True)
    write_json(OUT / ("summary.json" if name == "KR_FACTOR_EVALUATION.csv" else "pilot_summary.json"), summ)
    print(json.dumps(agg, default=str)[:4000])


if __name__ == "__main__":
    main()
