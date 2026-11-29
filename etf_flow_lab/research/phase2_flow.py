"""Phase 2 — H1-v2 (AUM-sized reset demand) and H2-v2 (roll history with both legs) per the registered designs
configs/h1v2_design.json and configs/h2v2_design.json. Each part runs only on data that was actually collected
from KRX Open API / data.go.kr; otherwise it records DATA PENDING (no number is produced without data).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf

from etf_flow_lab.data.collectors.nh_controls import ALL as FUT_STOCKS
from etf_flow_lab.data.collectors.nh_controls import TREATED
from etf_flow_lab.quant.costs import MODELS, cost_per_side
from etf_flow_lab.research.stats import block_bootstrap_mean_ci
from etf_flow_lab.settings import ARTIFACTS, CONFIGS, now_kst_iso, read_json, sha256_file, write_json

DATA = ARTIFACTS / "data"
OUT = ARTIFACTS / "research"
H1V2 = read_json(CONFIGS / "h1v2_design.json")
H2V2 = read_json(CONFIGS / "h2v2_design.json")
PREFIX_TO_STOCK = {pre: s for s, (pre, _) in FUT_STOCKS.items()}


# ----------------------------------------------------------------------------------------------- H1-v2
def _minutes(stock: str) -> pd.DataFrame:
    for folder in ("nh_controls", "nh"):
        p = DATA / folder / "minute" / f"{stock}_CONT.parquet"
        if p.exists():
            return pd.read_parquet(p)
    return pd.DataFrame()


def h1v2_features(etf: pd.DataFrame, und: str) -> pd.DataFrame:
    m = _minutes(und)
    if m.empty:
        return pd.DataFrame()
    a, b = H1V2["periods"]["historical_exploratory"]
    m = m[(m["date"] >= a) & (m["date"] <= b)]
    exp = pd.read_parquet(DATA / "exposure_panel.parquet")
    exp = exp[exp["underlying"] == und][["etf_code", "pdf_date", "fut_share"]]
    e = etf[etf["underlying"] == und].copy()
    e["aum_prev"] = e.groupby("etf_code")["aum"].shift(1)
    e = e.merge(exp.rename(columns={"pdf_date": "date"}), on=["etf_code", "date"], how="left")
    e["fut_share"] = e.groupby("etf_code")["fut_share"].ffill()
    rows, prev_auction = [], None
    vol_hist = []
    for d, g in m.groupby("date"):
        g = g.set_index("hhmm")
        last = g.index.max()
        auction = g.loc[last, "close"] if last in ("1545", "1645") else None
        shift = 1 if last == "1645" else 0
        k = lambda hm: f"{int(hm[:2]) + shift:02d}{hm[2:]}"
        day_vol = float(g["volume"].sum())
        if prev_auction and all(k(x) in g.index for x in ("1459", "1501", "1533", "1519")) and auction:
            f_t = g.loc[k("1459"), "close"]
            r_t = f_t / prev_auction - 1
            ee = e[e["date"] == d]
            adv = np.mean(vol_hist[-20:]) if len(vol_hist) >= 10 else np.nan
            dem = {}
            for scen in ("S0", "S1", "S2"):
                share = ee["fut_share"].copy()
                same_dir_mean = {L: ee[ee["leverage"] == L]["fut_share"].mean() for L in (2, -2)}
                if scen == "S0":
                    share = share.fillna(0.0)
                elif scen == "S1":
                    share = share.fillna(ee["leverage"].map(same_dir_mean)).fillna(0.0)
                else:
                    share = share.fillna(1.0)
                dem[scen] = float((ee["leverage"] * (ee["leverage"] - 1) * ee["aum_prev"] * r_t * share).sum()
                                  / (f_t * 10))
            rows.append({"date": d, "underlying": und, "r_T": r_t, "price": f_t,
                         "entry": g.loc[k("1501"), "open"], "exit": g.loc[k("1533"), "close"],
                         "fwd": g.loc[k("1533"), "close"] / g.loc[k("1501"), "open"] - 1,
                         "press": auction / g.loc[k("1519"), "close"] - 1, "adv20": adv,
                         "funds_with_aum": int(ee["aum_prev"].notna().sum()),
                         **{f"demand_{s}": v for s, v in dem.items()},
                         **{f"pressure_adv_{s}": v / adv if adv else np.nan for s, v in dem.items()}})
        vol_hist.append(day_vol)
        prev_auction = auction
    return pd.DataFrame(rows)


def _hac(df: pd.DataFrame, y: str, xs: list[str]) -> dict:
    d = df.dropna(subset=[y] + xs)
    if len(d) < 20:
        return {"n": int(len(d)), "note": "too few"}
    m = sm.OLS(d[y].values, sm.add_constant(d[xs].values)).fit(cov_type="HAC", cov_kwds={"maxlags": 5})
    return {"n": int(len(d)), **{f"beta_{x}": float(m.params[i + 1]) for i, x in enumerate(xs)},
            **{f"t_{x}": float(m.tvalues[i + 1]) for i, x in enumerate(xs)}, "r2": float(m.rsquared)}


def _arm_trades(f: pd.DataFrame, arm: str) -> pd.DataFrame:
    if arm == "B0":
        side = np.sign(f["r_T"]).where(f["r_T"].abs() > 0.02, 0.0)
    else:
        col = "pressure_adv_S1" if arm == "B3" else "pressure_adv_S2"
        thr = f[col].abs().rolling(60, min_periods=20).median().shift(1)
        side = np.sign(f[col]).where(f[col].abs() > thr, 0.0)
    t = f.assign(side=side)
    t = t[t["side"] != 0].copy()
    t["gross"] = t["side"] * (t["exit"] - t["entry"]) * 10
    for cm, mdl in MODELS.items():
        t[f"net_{cm}"] = t["gross"] - [cost_per_side(a, 1, mdl) + cost_per_side(b, 1, mdl)
                                       for a, b in zip(t["entry"], t["exit"])]
    return t


def run_h1v2() -> dict:
    p = DATA / "etf_daily.parquet"
    res = {"version": H1V2["version"], "design_sha256": sha256_file(CONFIGS / "h1v2_design.json")}
    if not p.exists():
        return {**res, "status": "DATA PENDING — no KRX/data.go.kr ETF daily data (AUTH_KEY not provided)"}
    etf = pd.read_parquet(p)
    res["etf_coverage"] = {"funds": int(etf["etf_code"].nunique()), "days": int(etf["date"].nunique()),
                           "first": etf["date"].min(), "last": etf["date"].max(),
                           "cu_integer_share": float(etf["cu_integer"].mean())}
    feats = [h1v2_features(etf, u) for u in TREATED]
    f = pd.concat([x for x in feats if not x.empty], ignore_index=True) if any(not x.empty for x in feats) else None
    if f is None or f.empty:
        return {**res, "status": "DATA LIMITED — no overlapping futures days"}
    f.to_parquet(OUT / "h1v2_features.parquet", index=False)
    res["status"] = "EXPLORATORY (historical window already used by efl-design-v1)"
    res["regressions"] = {f"{u}:{y}:{s}": _hac(g, y, ["r_T", f"pressure_adv_{s}"])
                          for u, g in f.groupby("underlying") for y in ("fwd", "press") for s in ("S0", "S1", "S2")}
    res["arms"] = {}
    for arm in ("B0", "B3", "B4"):
        for u, g in f.groupby("underlying"):
            t = _arm_trades(g.sort_values("date").reset_index(drop=True), arm)
            res["arms"][f"{arm}:{u}"] = {"trades": int(len(t)), "gross_krw": float(t["gross"].sum()),
                                         **{f"net_{c}_krw": float(t[f"net_{c}"].sum()) for c in ("C1", "C3", "C4")},
                                         "mean_net_C3_ci95": block_bootstrap_mean_ci(t["net_C3"].values, 5, 2000, 5)}
    res["forward"] = "PENDING — confirmatory window 2026-11-30..2027-01-29"
    return res


# ----------------------------------------------------------------------------------------------- H2-v2
def h2v2_events(fu: pd.DataFrame) -> pd.DataFrame:
    fu = fu.dropna(subset=["contract", "ym"]).copy()
    fu["stock"] = fu["contract"].str[:3].map(PREFIX_TO_STOCK)
    fu = fu.dropna(subset=["stock"])
    dates = sorted(fu["date"].unique())
    pos = {d: i for i, d in enumerate(dates)}
    post0 = H2V2["data"]["post"][0]
    rows = []
    for (stock, ym), g in fu.groupby(["stock", "ym"]):
        D = g["date"].max()                               # near month's last trading day (last row in KRX data)
        if pos[D] < 4 or D == dates[-1]:
            continue                                      # incomplete window / contract may still be live
        y, m = int(ym[:4]), int(ym[4:])
        nxt = f"{y + (m == 12)}{(m % 12) + 1:02d}"
        rec = {"stock": stock, "near_ym": ym, "D": D, "treat": int(stock in TREATED), "post": int(D >= post0)}
        ok = True
        for k in (4, 3, 2, 1):
            d = dates[pos[D] - k]
            a = fu[(fu["stock"] == stock) & (fu["date"] == d) & (fu["ym"] == ym)]
            b = fu[(fu["stock"] == stock) & (fu["date"] == d) & (fu["ym"] == nxt)]
            if a.empty or b.empty or not (a["close"].iloc[0] > 0 and b["close"].iloc[0] > 0):
                ok = False
                break
            rec[f"spread_D{k}"] = (b["close"].iloc[0] - a["close"].iloc[0]) / a["close"].iloc[0]
            rec[f"spread_settle_D{k}"] = ((b["settle"].iloc[0] - a["settle"].iloc[0]) / a["settle"].iloc[0]
                                          if a["settle"].iloc[0] > 0 and b["settle"].iloc[0] > 0 else np.nan)
            oi = a["open_interest"].iloc[0] + b["open_interest"].iloc[0]
            rec[f"oi_share_near_D{k}"] = a["open_interest"].iloc[0] / oi if oi > 0 else np.nan
            rec[f"near_D{k}"], rec[f"next_D{k}"] = a["close"].iloc[0], b["close"].iloc[0]
            rec[f"next_vol_D{k}"] = b["volume"].iloc[0]
        if ok:
            rec["d_spread_bp"] = (rec["spread_D1"] - rec["spread_D4"]) * 1e4
            rec["d_spread_settle_bp"] = (rec["spread_settle_D1"] - rec["spread_settle_D4"]) * 1e4
            rows.append(rec)
    return pd.DataFrame(rows)


def run_h2v2() -> dict:
    p = DATA / "krx_futures_daily.parquet"
    res = {"version": H2V2["version"], "design_sha256": sha256_file(CONFIGS / "h2v2_design.json")}
    if not p.exists():
        return {**res, "status": "DATA PENDING — no KRX stock-futures history (AUTH_KEY not provided)"}
    ev = h2v2_events(pd.read_parquet(p))
    if ev.empty:
        return {**res, "status": "DATA LIMITED — no complete roll windows"}
    ev.to_csv(OUT / "h2v2_events.csv", index=False, encoding="utf-8-sig")
    cells = ev.groupby(["treat", "post"]).agg(n=("d_spread_bp", "size"), mean=("d_spread_bp", "mean"),
                                              oi_D2=("oi_share_near_D2", "mean"))
    res["cells"] = {f"{'treated' if t else 'control'}_{'post' if q else 'pre'}": {k: float(v) for k, v in r.items()}
                    for (t, q), r in cells.iterrows()}
    n_tp = int(((ev["treat"] == 1) & (ev["post"] == 1)).sum())
    res["post_treated_events"] = n_tp
    if ev["post"].nunique() == 2 and ev["treat"].nunique() == 2:
        for y, name in (("d_spread_bp", "T1"), ("oi_share_near_D2", "T2"), ("d_spread_settle_bp", "T1_settle")):
            d = ev.dropna(subset=[y])
            m = smf.ols(f"{y} ~ treat * post", data=d).fit(cov_type="cluster",
                                                           cov_kwds={"groups": pd.factorize(d["near_ym"])[0]})
            lo, hi = m.conf_int().loc["treat:post"]
            res[name] = {"n": int(m.nobs), "beta_treat_post": float(m.params["treat:post"]),
                         "t": float(m.tvalues["treat:post"]), "ci95": [float(lo), float(hi)]}
    tp = ev[(ev["treat"] == 1) & (ev["post"] == 1)]
    gross = (tp["next_D1"] - tp["next_D4"] - (tp["near_D1"] - tp["near_D4"])) * 10
    costs = {cm: sum(cost_per_side(px, 1, mdl) for col in ("near_D4", "near_D1", "next_D4", "next_D1")
                     for px in tp[col]) for cm, mdl in MODELS.items()}
    res["spread_trade_post_treated"] = {"events": n_tp, "gross_krw": float(gross.sum()),
                                        **{f"net_{c}_krw": float(gross.sum() - costs[c]) for c in costs}}
    res["status"] = ("DATA LIMITED (post-treated events < 10)" if n_tp < 10
                     else "EVALUATED (exploratory post window)")
    return res


def run() -> dict:
    res = {"generated_at": now_kst_iso(), "h1v2": run_h1v2(), "h2v2": run_h2v2()}
    write_json(OUT / "phase2_flow_results.json", res)
    return res


if __name__ == "__main__":
    import json
    print(json.dumps(run(), ensure_ascii=False, indent=1, default=str)[:4000])
