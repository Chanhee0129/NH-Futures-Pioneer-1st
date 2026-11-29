"""H3 (EXPLORATORY, efl-h3-explore-v1) — does ETF reset pressure into the close reverse afterwards?

Difference-in-differences on continuous front-month 1-minute futures bars: treated (Samsung, SK hynix) vs eight
control stock futures, pre vs post the 2026-05-27 listing of single-stock leveraged/inverse ETFs. Definitions are in
configs/h3_design.json (frozen by SHA-256 before the control/pre data were examined). Separate from efl-design-v1.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.formula.api as smf

from etf_flow_lab.quant.contracts import add_trading_days, last_trading_day
from etf_flow_lab.quant.costs import MODELS, cost_per_side
from etf_flow_lab.research.stats import _circ_blocks, block_bootstrap_mean_ci, holm
from etf_flow_lab.settings import ARTIFACTS, CONFIGS, now_kst_iso, read_json, sha256_file, write_json

DATA = ARTIFACTS / "data" / "nh_controls"
OUT = ARTIFACTS / "research"
DESIGN = read_json(CONFIGS / "h3_design.json")
AUCTION_STARTS = ("1545", "1645")      # 16:45 = 2026-11-19 CSAT (+1h session)
MAX_ABS_RET = 0.30


def switch_days() -> set:
    out = set()
    for y, m in [(2025, 12)] + [(2026, k) for k in range(1, 13)]:
        ltd = last_trading_day(y, m)
        out |= {ltd.strftime("%Y%m%d"), add_trading_days(ltd, 1).strftime("%Y%m%d")}
    return out


def _bar(g: pd.DataFrame, hhmm: str, shift_h: int = 0):
    key = f"{int(hhmm[:2]) + shift_h:02d}{hhmm[2:]}"
    return g.loc[key, "close"] if key in g.index else None


def day_panel(stock: str) -> pd.DataFrame:
    p = DATA / "minute" / f"{stock}_CONT.parquet"
    if not p.exists():
        return pd.DataFrame()
    m = pd.read_parquet(p)
    pre, post = DESIGN["data"]["pre"], DESIGN["data"]["post"]
    m = m[(m["date"] >= pre[0]) & (m["date"] <= post[1])]
    days = {}
    for d, g in m.groupby("date"):
        g = g.set_index("hhmm").sort_index()
        last = g.index.max()
        shift = 1 if last == "1645" else 0
        first = g.index.min()
        first_i = 0
        am_key = g.index[min(first_i + 60, len(g) - 1)]
        days[d] = {"auction": g.loc[last, "close"] if last in AUCTION_STARTS else None,
                   "f1519": _bar(g, "1519", shift), "open": g.loc[first, "open"], "am": g.loc[am_key, "close"],
                   "first": first}
    dates = sorted(days)
    sw = switch_days()
    rows = []
    for i in range(1, len(dates) - 1):
        d0, d, d1 = dates[i - 1], dates[i], dates[i + 1]
        a0, x, n = days[d0], days[d], days[d1]
        rec = {"date": d, "stock": stock, "treat": int(stock in DESIGN["data"]["treated"]),
               "post": int(d >= post[0]), "excluded": d in sw or d1 in sw}
        if None in (a0["auction"], x["auction"], x["f1519"], n["f1519"]):
            rec["missing"] = True
            rows.append(rec)
            continue
        rec.update(f1519=x["f1519"], auction=x["auction"], next_open=n["open"], next_am=n["am"],
                   r_sig=x["f1519"] / a0["auction"] - 1, press=x["auction"] / x["f1519"] - 1,
                   rev_on=n["open"] / x["auction"] - 1, rev_am=n["am"] / x["auction"] - 1,
                   rev_1d=n["f1519"] / x["auction"] - 1, missing=False)
        rows.append(rec)
    return pd.DataFrame(rows)


def build_panel() -> tuple[pd.DataFrame, dict]:
    stocks = DESIGN["data"]["treated"] + DESIGN["data"]["controls"]
    parts = [day_panel(s) for s in stocks]
    raw = pd.concat([p for p in parts if not p.empty], ignore_index=True)
    audit = {"rows_raw": int(len(raw)), "missing": int(raw["missing"].fillna(True).sum()),
             "excluded_switch": int(raw["excluded"].sum())}
    df = raw[(~raw["missing"].fillna(True).astype(bool)) & (~raw["excluded"])].copy()
    big = (df[["r_sig", "press", "rev_on", "rev_am", "rev_1d"]].abs() > MAX_ABS_RET).any(axis=1)
    audit["dropped_abs_ret_gt_30pct"] = int(big.sum())
    df = df[~big].reset_index(drop=True)
    audit["rows_used"] = int(len(df))
    audit["by_cell"] = {f"{'treated' if t else 'control'}_{'post' if p else 'pre'}": int(n)
                        for (t, p), n in df.groupby(["treat", "post"]).size().items()}
    audit["stocks"] = {s: int(n) for s, n in df.groupby("stock").size().items()}
    audit["date_range"] = [df["date"].min(), df["date"].max()] if len(df) else None
    return df, audit


def did(df: pd.DataFrame, y: str, x: str, extra: str = "") -> dict:
    f = f"{y} ~ {x} + {x}:post + {x}:treat + {x}:treat:post + treat + post + treat:post{extra}"
    m = smf.ols(f, data=df).fit(cov_type="cluster", cov_kwds={"groups": pd.factorize(df["date"])[0]})
    key = f"{x}:treat:post"
    lo, hi = m.conf_int().loc[key]
    return {"formula": f, "n": int(m.nobs), "dates": int(df["date"].nunique()),
            "beta_did": float(m.params[key]), "se": float(m.bse[key]), "t": float(m.tvalues[key]),
            "p_two_sided": float(m.pvalues[key]), "ci95": [float(lo), float(hi)],
            "beta_base": float(m.params[x]), "beta_post": float(m.params[f"{x}:post"]),
            "beta_treat": float(m.params[f"{x}:treat"]), "r2": float(m.rsquared)}


def did_bootstrap(df: pd.DataFrame, y: str, x: str, draws: int = 2000, block: int = 5, seed: int = 7) -> list:
    """Date-block bootstrap of the DiD slope from cell-wise OLS slopes (resampling whole dates)."""
    dates = np.array(sorted(df["date"].unique()))
    by_date = {d: g for d, g in df.groupby("date")}
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(draws):
        idx = _circ_blocks(len(dates), block, rng)
        s = pd.concat([by_date[dates[i]] for i in idx], ignore_index=True)
        sl = {}
        for (t, p), g in s.groupby(["treat", "post"]):
            v = np.var(g[x])
            sl[(t, p)] = np.cov(g[x], g[y], bias=True)[0, 1] / v if v > 0 else np.nan
        if len(sl) == 4:
            out.append((sl[(1, 1)] - sl[(1, 0)]) - (sl[(0, 1)] - sl[(0, 0)]))
    out = np.array(out)
    out = out[np.isfinite(out)]
    return [float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5))] if len(out) > 100 else [None, None]


def cell_slopes(df: pd.DataFrame, y: str, x: str) -> dict:
    res = {}
    for (t, p), g in df.groupby(["treat", "post"]):
        v = np.var(g[x])
        res[f"{'treated' if t else 'control'}_{'post' if p else 'pre'}"] = {
            "n": int(len(g)), "slope": float(np.cov(g[x], g[y], bias=True)[0, 1] / v) if v > 0 else None,
            "corr": float(np.corrcoef(g[x], g[y])[0, 1])}
    return res


def strategy_trades(df: pd.DataFrame, name: str, theta: float = 0.0, exit_col: str = "next_open") -> pd.DataFrame:
    d = df.copy()
    if name == "S_MOM":
        side, entry, exit_ = np.sign(d["r_sig"]), d["f1519"], d["auction"]
    elif name == "S_REV":
        side, entry, exit_ = -np.sign(d["press"]), d["auction"], d[exit_col]
    elif name == "S_H3":
        side = -np.sign(d["r_sig"]).where(d["r_sig"].abs() > theta, 0.0)
        entry, exit_ = d["auction"], d[exit_col]
    else:
        raise ValueError(name)
    d = d.assign(side=side, entry=entry, exit=exit_)
    d = d[d["side"] != 0]
    d["gross"] = d["side"] * (d["exit"] - d["entry"]) * 10
    for cm, model in MODELS.items():
        d[f"net_{cm}"] = d["gross"] - [cost_per_side(a, 1, model) + cost_per_side(b, 1, model)
                                       for a, b in zip(d["entry"], d["exit"])]
    return d


def summarize_trades(t: pd.DataFrame) -> dict:
    out = {}
    for (tr, po), g in t.groupby(["treat", "post"]):
        key = f"{'treated' if tr else 'control'}_{'post' if po else 'pre'}"
        g = g.sort_values("date")
        # bp of entry notional, so stocks with different price levels are comparable
        bp = (g["gross"] / (g["entry"] * 10) * 1e4).values
        bp_c3 = (g["net_C3"] / (g["entry"] * 10) * 1e4).values
        daily = g.groupby("date")["net_C3"].sum().values
        out[key] = {"trades": int(len(g)), "gross_krw": float(g["gross"].sum()), "net_C1_krw": float(g["net_C1"].sum()),
                    "net_C3_krw": float(g["net_C3"].sum()), "net_C4_krw": float(g["net_C4"].sum()),
                    "mean_gross_bp": float(bp.mean()), "mean_net_C3_bp": float(bp_c3.mean()),
                    "mean_gross_bp_ci95": block_bootstrap_mean_ci(bp, block=5, draws=2000, seed=3),
                    "win_rate_gross": float((g["gross"] > 0).mean()),
                    "daily_sharpe_ann_C3": float(daily.mean() / daily.std(ddof=1) * np.sqrt(252))
                    if len(daily) > 2 and daily.std(ddof=1) > 0 else None}
    return out


def run() -> dict:
    df, audit = build_panel()
    res = {"generated_at": now_kst_iso(), "version": DESIGN["version"], "status": DESIGN["status"],
           "design_sha256": sha256_file(CONFIGS / "h3_design.json"), "audit": audit, "tests": {}, "cells": {},
           "strategies": {}}
    if df.empty or audit["by_cell"].keys() != {"treated_pre", "treated_post", "control_pre", "control_post"}:
        res["verdict"] = "DATA LIMITED"
        write_json(OUT / "h3_results.json", res)
        return res
    df.to_parquet(OUT / "h3_panel.parquet", index=False)
    res["tests"]["T1_pressure"] = did(df, "press", "r_sig")
    res["tests"]["T1_pressure"]["bootstrap_ci95"] = did_bootstrap(df, "press", "r_sig")
    res["cells"]["press_on_r_sig"] = cell_slopes(df, "press", "r_sig")
    pvals = {}
    for h in DESIGN["tests"]["rev_horizons"]:
        t2 = did(df, h, "press", " + r_sig")
        t2["bootstrap_ci95"] = did_bootstrap(df, h, "press")
        t3 = did(df, h, "r_sig")
        t3["bootstrap_ci95"] = did_bootstrap(df, h, "r_sig")
        res["tests"][f"T2_{h}"], res["tests"][f"T3_{h}"] = t2, t3
        res["cells"][f"{h}_on_press"] = cell_slopes(df, h, "press")
        res["cells"][f"{h}_on_r_sig"] = cell_slopes(df, h, "r_sig")
        # H3 predicts a NEGATIVE DiD slope -> one-sided p
        for k, t in ((f"T2_{h}", t2), (f"T3_{h}", t3)):
            p2 = t["p_two_sided"]
            pvals[k] = p2 / 2 if t["beta_did"] < 0 else 1 - p2 / 2
    res["one_sided_p_negative"] = pvals
    res["holm"] = holm(pvals)
    trades = []
    for name, theta, ex in [("S_MOM", 0.0, "next_open"), ("S_REV", 0.0, "next_open"), ("S_REV", 0.0, "next_am")] + \
            [("S_H3", th, ex) for th in DESIGN["strategies"]["theta_reported"] for ex in ("next_open", "next_am")]:
        t = strategy_trades(df, name, theta, ex)
        key = f"{name}|theta={theta}|exit={ex}" if name != "S_MOM" else "S_MOM|15:19->auction"
        res["strategies"][key] = summarize_trades(t)
        trades.append(t.assign(strategy=key))
    pd.concat(trades, ignore_index=True)[["date", "stock", "treat", "post", "strategy", "side", "entry", "exit",
                                          "gross", "net_C1", "net_C3", "net_C4"]] \
        .to_csv(OUT / "h3_trades.csv", index=False, encoding="utf-8-sig")
    res["verdict"] = verdict(res)
    write_json(OUT / "h3_results.json", res)
    return res


def verdict(res: dict) -> dict:
    t1 = res["tests"]["T1_pressure"]
    pressure = t1["beta_did"] > 0 and t1["ci95"][0] > 0
    rev_sig = [k for k, p in res["holm"].items() if p is not None and p < 0.05]
    h3 = res["strategies"]
    best = []
    for k, v in h3.items():
        if k.startswith("S_H3"):
            tp = v.get("treated_post", {})
            if tp.get("net_C3_krw", 0) > 0 and (tp.get("mean_gross_bp_ci95") or [None])[0] not in (None,) and \
                    tp["mean_gross_bp_ci95"][0] > 0:
                best.append(k)
    return {"pressure_did_positive_ci_excludes_0": pressure, "reversal_tests_holm_lt_0.05": rev_sig,
            "s_h3_cells_net_C3_positive_with_ci_gt_0": best,
            "label": "EXPLORATORY — " + ("SUPPORTED" if pressure and rev_sig else
                                        "PRESSURE ONLY" if pressure else "NOT SUPPORTED"),
            "trading_candidate": False}


if __name__ == "__main__":
    import json
    r = run()
    print(json.dumps({"audit": r["audit"], "verdict": r.get("verdict")}, ensure_ascii=False, indent=1))
