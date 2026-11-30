"""China replication — machine extraction of the paper's Tables 1-11 (arXiv:2509.23609v1 HTML) and the implied cost rule.

  python -m futures_alpha_graph.research.china_replication.paper_tables

Writes reports/china_replication/PAPER_REFERENCE_TABLES.csv (long format, one row per reported number) and
PAPER_IMPLIED_COST.csv / artifacts/china_replication/paper_reference.json. Only numbers are stored (no prose).
The cached HTML (artifacts/track1_dataset/raw/paper/, git-ignored) is reused; no new download if it exists.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, PKG, write_json
from futures_alpha_graph.track1.paper_spec import fetch, text_of

REP = PKG / "reports" / "china_replication"
OUT = ARTIFACTS / "china_replication"
NUM = re.compile(r"^-?\d+\.\d+(\*{0,3})$")
CAPS = {1: "Table 1: IC Mean and IR", 2: "Table 2: In-Sample Performance of Factors: Long-Short", 3: "Table 3: In-Sample Performance of Factors: Long-Only",
        4: "Table 4: In-Sample Alphas of Single", 5: "Table 5: In-Sample Performance of Factors: Multi", 6: "Table 6: In-Sample Alphas of Multi",
        7: "Table 7: Out-of-Sample Performance of Factors: Long-Short", 8: "Table 8: Out-of-Sample Performance of Factors: Long-Only",
        9: "Table 9: Out-of-Sample Alphas of Single", 10: "Table 10: Out-of-Sample Performance of Factors: Multi", 11: "Table 11: Out-of-Sample Alphas of Multi"}
PERF_COLS = ["ann_return", "sharpe", "max_drawdown", "ann_return_net", "sharpe_net", "max_drawdown_net"]
PERIOD = {**{k: "IS" for k in (1, 2, 3, 4, 5, 6)}, **{k: "OOS" for k in (7, 8, 9, 10, 11)}}


def segment(t: str, k: int) -> list[str]:
    a = t.index(CAPS[k])
    b = t.index("Notes:", a)
    tok = [x.strip().rstrip("•").strip() for x in t[a:b].split("|")]
    return [x for x in tok if x][1:]


def val(x: str) -> tuple[float, int]:
    return float(x.rstrip("*")), len(x) - len(x.rstrip("*"))


def factor_rows(tok: list[str], width: int) -> list[tuple[int, list[str]]]:
    out = []
    for i, x in enumerate(tok):
        m = re.fullmatch(r"[Ff]actor\s?(\d+)", x)
        if m and i + width < len(tok) + 1 and all(NUM.match(y) for y in tok[i + 1:i + 1 + width]):
            out.append((int(m.group(1)), tok[i + 1:i + 1 + width]))
    return out


def extract() -> pd.DataFrame:
    t = text_of(fetch())
    rows = []
    for k in CAPS:
        tok = segment(t, k)
        if k == 1:
            for f, v in factor_rows(tok, 2):
                rows += [dict(table=k, period="IS", portfolio="single", factor=f, metric=m, value=val(x)[0]) for m, x in zip(("ic_mean", "ir"), v)]
        elif k in (2, 3, 7, 8):
            side = "long_short" if k in (2, 7) else "long_only"
            for f, v in factor_rows(tok, 6):
                rows += [dict(table=k, period=PERIOD[k], portfolio=f"single_{side}", factor=f, metric=m, value=val(x)[0]) for m, x in zip(PERF_COLS, v)]
        elif k in (4, 9):
            for f, v in factor_rows(tok, 2):
                for m, x in zip(("alpha_long_short", "alpha_long_only"), v):
                    a, s = val(x)
                    rows.append(dict(table=k, period=PERIOD[k], portfolio="single_alpha", factor=f, metric=m, value=a, stars=s))
        elif k in (5, 10):
            sect = None
            for i, x in enumerate(tok):
                if x.startswith("Static Multi"):
                    sect = "static"
                elif "Referenced by Long-Short" in x:
                    sect = "dynamic_refLS"
                elif "Referenced by Long-Only" in x:
                    sect = "dynamic_refLO"
                elif x in ("long-only", "long-short"):
                    v = tok[i + 1:i + 7]
                    rows += [dict(table=k, period=PERIOD[k], portfolio=f"multi_{sect}_{x.replace('-', '_')}", factor=None, metric=m, value=val(y)[0])
                             for m, y in zip(PERF_COLS, v)]
        else:
            for i, x in enumerate(tok):
                name = "static" if x == "Static" else "dynamic_refLO" if x.startswith("Dynamiclong-only") else "dynamic_refLS" if x.startswith("Dynamiclong-short") else None
                if name:
                    for m, y in zip(("alpha_long_only", "alpha_long_short"), tok[i + 1:i + 3]):
                        a, s = val(y)
                        rows.append(dict(table=k, period=PERIOD[k], portfolio=f"multi_alpha_{name}", factor=None, metric=m, value=a, stars=s))
    df = pd.DataFrame(rows)
    df["stars"] = df.get("stars")
    return df


def implied_cost(df: pd.DataFrame) -> pd.DataFrame:
    """The paper says fees are 0.025%. Back out the daily drag from (gross, net) annual returns for every portfolio."""
    perf = df[df.metric.isin(["ann_return", "ann_return_net"])].pivot_table(index=["table", "period", "portfolio", "factor"], columns="metric",
                                                                             values="value", dropna=False).dropna().reset_index()
    multi = df[df.metric.isin(["ann_return", "ann_return_net"]) & df.factor.isna()].pivot_table(index=["table", "period", "portfolio"], columns="metric", values="value").reset_index()
    multi["factor"] = np.nan
    perf = pd.concat([perf[perf.factor.notna()], multi], ignore_index=True)
    perf["drag_arith_bp_per_day"] = (perf.ann_return - perf.ann_return_net) / 252 * 1e4
    ok = (perf.ann_return > -1) & (perf.ann_return_net > -1)
    perf["drag_geom_bp_per_day"] = np.where(ok, (np.log1p(perf.ann_return.where(ok)) - np.log1p(perf.ann_return_net.where(ok))) / 252 * 1e4, np.nan)
    return perf


def main():
    REP.mkdir(parents=True, exist_ok=True)
    df = extract()
    df.to_csv(REP / "PAPER_REFERENCE_TABLES.csv", index=False, encoding="utf-8")
    ic = implied_cost(df)
    ic.to_csv(REP / "PAPER_IMPLIED_COST.csv", index=False, encoding="utf-8")
    counts = df.groupby("table").size().to_dict()
    singles = ic[ic.portfolio.str.startswith("single")]
    summ = {"rows_per_table": {int(k): int(v) for k, v in counts.items()},
            "factors_per_single_table": {int(k): int(g.factor.nunique()) for k, g in df[df.portfolio.str.startswith("single")].groupby("table")},
            "implied_daily_drag_bp": {"single_geom_median": float(singles.drag_geom_bp_per_day.median()), "single_geom_p10": float(singles.drag_geom_bp_per_day.quantile(0.1)),
                                      "single_geom_p90": float(singles.drag_geom_bp_per_day.quantile(0.9)), "single_arith_median": float(singles.drag_arith_bp_per_day.median()),
                                      "multi_geom": ic[ic.portfolio.str.startswith("multi")].set_index(["period", "portfolio"]).drag_geom_bp_per_day.round(3).to_dict()},
            "reading": "a near-constant ~5bp/day geometric drag across factors with very different signals means the fee was charged as 0.025% x 2 "
                       "(in + out) on full capital every day, independent of actual turnover"}
    summ["implied_daily_drag_bp"]["multi_geom"] = {f"{a}:{b}": v for (a, b), v in summ["implied_daily_drag_bp"]["multi_geom"].items()}
    OUT.mkdir(parents=True, exist_ok=True)
    write_json(OUT / "paper_reference.json", summ)
    print(summ)


if __name__ == "__main__":
    main()
