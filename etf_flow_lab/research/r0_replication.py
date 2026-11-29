"""R0 — abstract-level replication of the closing-gap result (protocol: reports/PAPER_REPLICATION_PROTOCOL.md).

gap_{i,t} = ETF close / official NAV − 1 ; predicted gap = −FE_{i,t} × r_post_t ,
r_post = front-month futures 15:45 auction print / 15:29 bar close − 1 (NH continuous 1-min, unadjusted).
All inputs at or after 15:30 are EX-POST: R0 explains a valuation gap, it is not a trading signal.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import statsmodels.api as sm

from etf_flow_lab.quant.contracts import HOLIDAYS, last_trading_day, trading_days_between
from etf_flow_lab.research.stats import block_bootstrap_ci, hac_ols
from etf_flow_lab.settings import ARTIFACTS, REPORTS, now_kst_iso, write_json

DATA = ARTIFACTS / "data"
SPECIAL_SHIFT_1H = {"20261119"}   # KRX CSAT day (see reports/MARKET_SESSION_RULES.json special_sessions)
OUT = ARTIFACTS / "research"


def post_close_returns(und: str) -> pd.DataFrame:
    m = pd.read_parquet(DATA / "nh" / "minute" / f"{und}_CONT.parquet")
    rows = []
    special = SPECIAL_SHIFT_1H
    for d, g in m.groupby("date"):
        g = g.set_index("hhmm")
        h = "16" if d in special else "15"          # CSAT day: cash close 16:30, futures auction 16:45
        pre = g.loc[f"{h}29", "close"] if f"{h}29" in g.index else None
        auc = g.loc[f"{h}45", "close"] if f"{h}45" in g.index else None
        p1515 = g.loc[f"{h}14", "close"] if f"{h}14" in g.index else None
        last_cont = g[g.index <= "1534"]["close"].iloc[-1] if (g.index <= "1534").any() else None
        rows.append({"date": d, "f_1529": pre, "f_1545": auc, "f_1514": p1515, "f_last_cont": last_cont,
                     "auction_volume": g.loc["1545", "volume"] if "1545" in g.index else None})
    df = pd.DataFrame(rows)
    df["r_post"] = df["f_1545"] / df["f_1529"] - 1
    df["r_placebo"] = df["f_1529"] / df["f_1514"] - 1
    return df


def roll_window_dates() -> set:
    out = set()
    for y, mth in [(2026, k) for k in range(5, 13)]:
        ltd = last_trading_day(y, mth)
        days = trading_days_between(pd.Timestamp(ltd) - pd.Timedelta(days=8), pd.Timestamp(ltd))
        out |= {d.strftime("%Y%m%d") for d in days[-4:]}
    return out


def build_panel() -> pd.DataFrame:
    nav = pd.read_parquet(DATA / "etf_nav_plus.parquet")
    nav = nav[nav["close"].notna() & (nav["close"] > 0) & nav["nav"].notna() & (nav["nav"] > 0)].copy()
    exp = pd.read_parquet(DATA / "exposure_panel.parquet")[["etf_code", "pdf_date", "fe", "fut_share", "leverage"]]
    post = post_close_returns("005930")
    nav["gap"] = nav["close"] / nav["nav"] - 1
    p = nav.merge(exp.rename(columns={"pdf_date": "date"}), on=["etf_code", "date"], how="left")
    # robustness: basket published the NEXT trading day (= holdings at the close of t)
    exp_next = exp.copy()
    dates = sorted(exp["pdf_date"].unique())
    prev_map = {dates[i]: dates[i - 1] for i in range(1, len(dates))}
    exp_next["date"] = exp_next["pdf_date"].map(prev_map)
    p = p.merge(exp_next[["etf_code", "date", "fe"]].rename(columns={"fe": "fe_next"}), on=["etf_code", "date"],
                how="left")
    p = p.merge(post, on="date", how="left")
    p["x"] = p["fe"] * p["r_post"]
    p["x_next"] = p["fe_next"] * p["r_post"]
    p["x_placebo"] = p["fe"] * p["r_placebo"]
    p["roll_window"] = p["date"].isin(roll_window_dates())
    return p


def run() -> dict:
    p = build_panel()
    n_all = len(p)
    p = p.dropna(subset=["gap", "fe", "r_post"]).copy()
    res = {"generated_at": now_kst_iso(), "sample": {"etfs": sorted(p["etf_code"].unique().tolist()),
           "first": p["date"].min(), "last": p["date"].max(), "rows_with_all_inputs": len(p),
           "rows_dropped_missing": n_all - len(p)}, "tests": {}}
    for etf, g in p.groupby("etf_code"):
        g = g.sort_values("date")
        r = hac_ols(g["gap"].values * 100, g["x"].values * 100, lags=5)
        r_pl = hac_ols(g["gap"].values * 100, g["x_placebo"].values * 100, lags=5)
        gg = g.dropna(subset=["x_next"])
        r_nx = hac_ols(gg["gap"].values * 100, gg["x_next"].values * 100, lags=5)
        ng = g[~g["roll_window"]]
        r_nr = hac_ols(ng["gap"].values * 100, ng["x"].values * 100, lags=5)
        res["tests"][f"ts_{etf}"] = {"main": r, "placebo_pre_close": r_pl, "fe_from_next_pdf": r_nx,
                                     "ex_roll_window": r_nr,
                                     "mean_gap_pct": float(g["gap"].mean() * 100), "sd_gap_pct": float(g["gap"].std() * 100),
                                     "corr_gap_pred": float(np.corrcoef(g["gap"], -g["x"])[0, 1])}
    # within stock-date: +2x minus -2x on the same date (stock x date FE with two products)
    w = p.pivot_table(index="date", columns="etf_code", values=["gap", "x", "x_placebo"])
    w = w.dropna()
    if len(w) > 10:
        dg = (w["gap"]["0193K0"] - w["gap"]["0193L0"]).values * 100
        dx = (w["x"]["0193K0"] - w["x"]["0193L0"]).values * 100
        dpl = (w["x_placebo"]["0193K0"] - w["x_placebo"]["0193L0"]).values * 100
        r = hac_ols(dg, dx, lags=5)
        r["block_bootstrap_slope_ci95"] = block_bootstrap_ci(dg, dx, block=5, draws=2000, seed=7)
        res["tests"]["within_stock_date"] = {"main": r, "placebo_pre_close": hac_ols(dg, dpl, lags=5),
                                             "n_dates": int(len(w))}
    main = res["tests"].get("within_stock_date", {}).get("main", {})
    ok = main and main["slope"] < 0 and main["ci95"][1] < 0
    pl = res["tests"].get("within_stock_date", {}).get("placebo_pre_close", {})
    res["verdict"] = ("REPLICATED_ABSTRACT_LEVEL" if ok and not (pl and pl["ci95"][1] < 0 and pl["slope"] < main["slope"] / 2)
                      else "NOT_REPLICATED_ON_THIS_SAMPLE")
    OUT.mkdir(parents=True, exist_ok=True)
    p.to_parquet(OUT / "r0_panel.parquet", index=False)
    write_json(OUT / "r0_results.json", res)
    return res


if __name__ == "__main__":
    print(json.dumps(run(), indent=1, ensure_ascii=False, default=str)[:4000])
