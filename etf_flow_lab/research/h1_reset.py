"""H1 — daily-reset flow vs late-afternoon futures returns (design: configs/research_design.json efl-design-v1).

Per day and underlying (front-month continuous 1-min, unadjusted, actual contract prices):
  r_day   = F(close of bar T-1) / previous day 15:45 auction print − 1          (known at T)
  vol_to_T = cumulative volume of bars starting before T                        (known at T)
  pressure = Σ_f L_f(L_f−1) × r_day / vol_to_T  with UNIT assets per fund (AUM history unavailable), expressed
             relative to its trailing-20-day median (only past days) — B1 proxy
  fut_share_t = mean disclosed futures share of the available fund baskets in force on day t (B2)
  fwd     = F(close of 15:33 bar) / F(open of bar T+1) − 1                       (entry T+1 open, exit 15:33 close)
Days excluded: front-month LTD and the next trading day (contract switch); days missing any required bar.
Fills: continuous session only, next-bar open; integer 1 contract; KRW P&L uses actual contract prices.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from etf_flow_lab.quant.contracts import add_trading_days, last_trading_day, tick_size
from etf_flow_lab.quant.costs import MODELS, cost_per_side
from etf_flow_lab.research.stats import block_bootstrap_mean_ci, hac_ols, holm, ic
from etf_flow_lab.settings import ARTIFACTS, CONFIGS, REPORTS, now_kst_iso, read_json, write_json

DATA = ARTIFACTS / "data"
OUT = ARTIFACTS / "research"
DESIGN = read_json(CONFIGS / "research_design.json")
LEVERAGES = [2] * 14 + [-2] * 2          # the 16 listed funds (14 x +2x, 2 x -2x): sum L(L-1) = 14*2 + 2*6 = 40


def excluded_days() -> set:
    out = set()
    for m in range(5, 13):
        ltd = last_trading_day(2026, m)
        out |= {ltd.strftime("%Y%m%d"), add_trading_days(ltd, 1).strftime("%Y%m%d")}
    return out


def split_of(d: str) -> str:
    for k, (a, b) in DESIGN["splits"].items():
        if k == "note":
            continue
        if a <= d <= b:
            return k
    return "out"


def daily_features(und: str, T: str) -> pd.DataFrame:
    m = pd.read_parquet(DATA / "nh" / "minute" / f"{und}_CONT.parquet")
    m = m[(m["date"] >= DESIGN["data"]["start"]) & (m["date"] <= DESIGN["data"]["end"])]
    exp = pd.read_parquet(DATA / "exposure_panel.parquet")
    exp = exp[exp["underlying"] == und].groupby("pdf_date")["fut_share"].mean()
    excl = excluded_days()
    t_prev = f"{int(T[:2]) * 60 + int(T[2:]) - 1:04d}"
    t_prev = f"{int(t_prev) // 60:02d}{int(t_prev) % 60:02d}"
    t_next = f"{(int(T[:2]) * 60 + int(T[2:]) + 1) // 60:02d}{(int(T[:2]) * 60 + int(T[2:]) + 1) % 60:02d}"
    days = sorted(m["date"].unique())
    rows, prev_auction = [], None
    for d in days:
        g = m[m["date"] == d].set_index("hhmm")
        last = g.index.max()                                  # 1545 normally, 1645 on the CSAT day
        auction = g.loc[last, "close"] if last in ("1545", "1645") else None
        rec = {"date": d, "underlying": und, "split": split_of(d), "excluded": d in excl}
        ok = (prev_auction is not None and t_prev in g.index and t_next in g.index and "1533" in g.index)
        if ok:
            f_sig = g.loc[t_prev, "close"]
            rec.update(r_day=f_sig / prev_auction - 1, vol_to_T=float(g[g.index < T]["volume"].sum()),
                       entry=g.loc[t_next, "open"], exit=g.loc["1533", "close"],
                       fwd=g.loc["1533", "close"] / g.loc[t_next, "open"] - 1,
                       fut_share=exp.get(d, np.nan), price=f_sig)
        rows.append(rec)
        prev_auction = auction
    df = pd.DataFrame(rows)
    df = df[~df["excluded"]].dropna(subset=["r_day", "fwd"]).reset_index(drop=True)
    sum_ll = sum(L * (L - 1) for L in LEVERAGES)
    df["pressure_raw"] = sum_ll * df["r_day"] / df["vol_to_T"]
    med = df["pressure_raw"].abs().rolling(20, min_periods=10).median().shift(1)   # past days only
    df["pressure_ratio"] = df["pressure_raw"].abs() / med
    df["fut_share"] = df["fut_share"].ffill()
    df["pressure_b2"] = df["pressure_ratio"] * df["fut_share"] / df["fut_share"].expanding().mean().shift(1)
    return df


def trades_for(df: pd.DataFrame, arm: str, theta: float, kappa: float) -> pd.DataFrame:
    sig = np.sign(df["r_day"]).where(df["r_day"].abs() > theta, 0.0)
    if arm == "B1":
        sig = sig.where(df["pressure_ratio"] > kappa, 0.0)
    elif arm == "B2":
        sig = sig.where(df["pressure_b2"] > kappa, 0.0)
    t = df[sig != 0].copy()
    t["side"] = sig[sig != 0]
    t["gross"] = t["side"] * (t["exit"] - t["entry"]) * 10
    for cm in MODELS:
        t[f"cost_{cm}"] = [cost_per_side(a, 1, MODELS[cm]) + cost_per_side(b, 1, MODELS[cm])
                           for a, b in zip(t["entry"], t["exit"])]
        t[f"net_{cm}"] = t["gross"] - t[f"cost_{cm}"]
    return t


def perf(t: pd.DataFrame, cm: str) -> dict:
    if t.empty:
        return {"trades": 0}
    pnl = t[f"net_{cm}"].values
    cum = np.cumsum(pnl)
    dd = float((cum - np.maximum.accumulate(cum)).min())
    wins, losses = pnl[pnl > 0], pnl[pnl <= 0]
    sh = float(pnl.mean() / pnl.std(ddof=1) * np.sqrt(252)) if len(pnl) > 2 and pnl.std(ddof=1) > 0 else None
    return {"trades": int(len(pnl)), "gross_krw": float(t["gross"].sum()), "net_krw": float(pnl.sum()),
            "cost_krw": float(t[f"cost_{cm}"].sum()), "cost_per_trade": float(t[f"cost_{cm}"].mean()),
            "win_rate": float((pnl > 0).mean()), "avg_win": float(wins.mean()) if len(wins) else None,
            "avg_loss": float(losses.mean()) if len(losses) else None, "sharpe_daily_ann": sh, "max_dd_krw": dd,
            "breakeven_cost_per_trade": float(t["gross"].mean()),
            "mean_net_ci95": block_bootstrap_mean_ci(pnl, block=5, draws=2000, seed=11)}


def run() -> dict:
    res = {"generated_at": now_kst_iso(), "design_version": DESIGN["version"], "underlyings": {}, "selection": {},
           "test": {}, "robustness": {}}
    all_trades = []
    feats = {}
    for und in ("005930", "000660"):
        p = DATA / "nh" / "minute" / f"{und}_CONT.parquet"
        if not p.exists():
            res["underlyings"][und] = "NO_DATA"
            continue
        df = daily_features(und, DESIGN["h1"]["signal_times"][0])
        feats[und] = df
        res["underlyings"][und] = {"days": int(len(df)), "by_split": df["split"].value_counts().to_dict(),
                                   "ic_r_day_fwd": {s: ic(g["r_day"], g["fwd"]) for s, g in df.groupby("split")},
                                   "ic_pressure_fwd": {s: ic(np.sign(g["r_day"]) * g["pressure_ratio"], g["fwd"])
                                                       for s, g in df.groupby("split")},
                                   "incremental_regression_train": _incr(df[df["split"] == "train"]),
                                   "incremental_regression_all": _incr(df)}
    if not feats:
        write_json(OUT / "h1_results.json", res)
        return res
    pd.concat(feats.values()).to_parquet(OUT / "h1_features.parquet", index=False)
    pvals = {}
    for arm in ("B0", "B1", "B2"):
        grid = [(th, 0.0) for th in DESIGN["h1"]["theta_grid"]] if arm == "B0" else \
            [(th, k) for th in DESIGN["h1"]["theta_grid"] for k in DESIGN["h1"]["kappa_grid"]]
        best, best_sh = None, -np.inf
        for th, k in grid:
            tr = pd.concat([trades_for(df[df["split"] == "train"], arm, th, k) for df in feats.values()])
            pf = perf(tr.sort_values("date"), "C3") if len(tr) else {"trades": 0}
            sh = pf.get("sharpe_daily_ann") if pf.get("trades", 0) >= 10 else None
            if sh is not None and sh > best_sh + 1e-12:
                best, best_sh = (th, k), sh
        if best is None:
            best = (DESIGN["h1"]["theta_grid"][0], 0.0)
        res["selection"][arm] = {"theta": best[0], "kappa": best[1], "train_sharpe_C3": None if best_sh == -np.inf else best_sh}
        for split in ("train", "validation", "test"):
            for und, df in feats.items():
                t = trades_for(df[df["split"] == split], arm, *best)
                t = t.assign(arm=arm, split_name=split)
                all_trades.append(t)
                key = f"{arm}:{und}:{split}"
                res["test"][key] = {cm: perf(t, cm) for cm in ("C0", "C1", "C2", "C3", "C4")}
                if split == "test" and len(t) >= 3:
                    pnl = t["net_C3"].values
                    from scipy import stats
                    pvals[f"{arm}:{und}"] = float(stats.ttest_1samp(pnl, 0.0, alternative="greater").pvalue)
    res["holm_test_split_C3"] = holm(pvals)
    res["raw_p_test_split_C3"] = pvals
    tr = pd.concat(all_trades, ignore_index=True) if all_trades else pd.DataFrame()
    if not tr.empty:
        tr.to_csv(OUT / "h1_trades.csv", index=False, encoding="utf-8-sig")
    # robustness signal times (reported, not selected on)
    for T in DESIGN["h1"]["robustness_signal_times"]:
        for und in feats:
            d = daily_features(und, T)
            res["robustness"][f"{und}:{T}"] = {s: ic(g["r_day"], g["fwd"]) for s, g in d.groupby("split")}
    res["gate4"] = gate4(res)
    write_json(OUT / "h1_results.json", res)
    return res


def _incr(df: pd.DataFrame) -> dict:
    """fwd ~ r_day + signed pressure ratio (incremental value of the flow proxy beyond momentum)."""
    import statsmodels.api as sm
    d = df.dropna(subset=["pressure_ratio"])
    if len(d) < 20:
        return {"n": int(len(d)), "note": "too few"}
    X = sm.add_constant(np.column_stack([d["r_day"], np.sign(d["r_day"]) * d["pressure_ratio"] * d["r_day"].abs().mean()]))
    m = sm.OLS(d["fwd"].values, X).fit(cov_type="HAC", cov_kwds={"maxlags": 5})
    return {"n": int(len(d)), "beta_r_day": float(m.params[1]), "t_r_day": float(m.tvalues[1]),
            "beta_pressure": float(m.params[2]), "t_pressure": float(m.tvalues[2]), "r2": float(m.rsquared)}


def gate4(res: dict) -> dict:
    out = {}
    for arm in ("B0", "B1", "B2"):
        checks = {}
        for und in ("005930", "000660"):
            t = res["test"].get(f"{arm}:{und}:test", {}).get("C3", {})
            v = res["test"].get(f"{arm}:{und}:validation", {}).get("C3", {})
            checks[und] = {"test_trades": t.get("trades", 0), "test_net": t.get("net_krw"),
                           "test_ci_lo": (t.get("mean_net_ci95") or [None])[0], "val_net": v.get("net_krw")}
        p = res["holm_test_split_C3"]
        passed = all(c["test_trades"] >= 30 and (c["test_net"] or 0) > 0 and (c["test_ci_lo"] or -1) > 0 and
                     (c["val_net"] or 0) > 0 for c in checks.values()) and \
            all((p.get(f"{arm}:{u}") or 1) < 0.05 for u in ("005930", "000660"))
        out[arm] = {"passed": bool(passed), "checks": checks}
    return out


if __name__ == "__main__":
    r = run()
    print(json.dumps({k: r[k] for k in ("selection", "holm_test_split_C3", "gate4")}, indent=1, default=str))
    for k, v in r["test"].items():
        c = v.get("C3", {})
        print(k, "trades", c.get("trades"), "gross", round(c.get("gross_krw", 0) or 0), "netC3", round(c.get("net_krw", 0) or 0))
