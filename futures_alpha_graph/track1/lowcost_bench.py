"""Track 1 low-cost — controls for the backtest table (exploratory):
  * equal-weight long benchmark of every universe (all members, daily rebalanced) at E2 / E3, gross and net C3
  * multiple-testing view: how many of the 4 methods x 4 portfolios x 9 universes (MULTI_AB, E2, net C3) are positive,
    and the largest |t| expected from noise alone
  python -m futures_alpha_graph.track1.lowcost_bench
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json
from futures_alpha_graph.track1 import kr_eval
from futures_alpha_graph.track1.lowcost_eval import OUT, REP, sharpe
from futures_alpha_graph.track1.paper40_eval import forwards


def main():
    frames, idx, R, Roo, CK, notional, U = kr_eval.load()
    d = idx.tz_localize(None)
    evl = idx[(d >= pd.Timestamp("2023-01-02")) & (d <= pd.Timestamp("2026-11-26"))]
    fwd = forwards(R, Roo)
    panel = pd.read_parquet(kr_eval.KR / "kr_panel.parquet", columns=["futuresname", "product", "contract_role", "quality_status"])
    names = sorted(panel[panel.quality_status == "OK"]["product"].unique())
    code = {n: f"K{i:03d}" for i, n in enumerate(names)}
    fn2code = {fn: code[pr] + ("_M2" if role == "SECOND" else "") for fn, pr, role in
               panel.drop_duplicates("futuresname")[["futuresname", "product", "contract_role"]].itertuples(index=False) if pr in code}
    um = pd.read_parquet(OUT / "universe_masks.parquet")
    um["code"] = um.futuresname.map(fn2code)
    cd = pd.read_parquet(OUT / "cost_daily.parquet", columns=["futuresname", "date", "cost_C3_bp"])
    cd["code"] = cd.futuresname.map(fn2code)
    c3 = cd.pivot_table(index="date", columns="code", values="cost_C3_bp", aggfunc="first").reindex(index=d, columns=R.columns).set_index(idx) / 1e4
    c3 = c3.fillna(c3.stack().median())
    rows = []
    for u, g in um.groupby("u"):
        M = pd.DataFrame(False, index=d, columns=R.columns)
        g = g[g.code.isin(R.columns) & g.date.isin(d)]
        for c, gg in g.groupby("code"):
            M.loc[gg.date.values, c] = True
        M = M.set_index(idx)
        n = M.sum(axis=1)
        W = M.div(n.replace(0, np.nan), axis=0).fillna(0)
        tw = W.diff().abs()
        tw.iloc[0] = W.iloc[0].abs()
        cost = (tw * c3).sum(axis=1)
        act = n > 0
        rec = {"universe": u, "members_median": float(n[act].median())}
        for cond in ("E2", "E3"):
            gross = (W * np.expm1(fwd[cond].fillna(0))).sum(axis=1)
            rec[f"EW_long_{cond}_gross_sharpe"] = sharpe(gross[act].reindex(evl))
            rec[f"EW_long_{cond}_net_C3_sharpe"] = sharpe((gross - cost)[act].reindex(evl))
        rec["EW_turnover"] = float(tw.sum(axis=1)[act].mean())
        rows.append(rec)
    bench = pd.DataFrame(rows)
    bench.to_csv(REP / "LOW_COST_BENCHMARK_EW_LONG.csv", index=False, encoding="utf-8")
    bt = pd.read_csv(REP / "LOW_COST_UNIVERSE_BACKTEST.csv")
    x = bt[(bt.group == "MULTI_AB") & (bt.timing == "E2")]
    yrs = len(evl) / 252
    mt = {"tests": int(len(x)), "positive_net_C3": int((x.net_sharpe_C3 > 0).sum()), "net_C3_sharpe_gt_1": int((x.net_sharpe_C3 > 1).sum()),
          "max_net_C3_sharpe": float(x.net_sharpe_C3.max()), "max_t_approx": float(x.net_sharpe_C3.max() * np.sqrt(yrs)),
          "expected_max_t_under_null_for_n_tests": float(np.sqrt(2 * np.log(len(x)))), "years": round(yrs, 2),
          "note": "tests are correlated (shared factors and universes); the null maximum is a rough guide"}
    write_json(OUT / "controls.json", {"generated_at": now_kst_iso(), "benchmark": bench.to_dict(orient="records"), "multiple_testing": mt})
    print(bench.round(2).to_string(), "\n", mt)


if __name__ == "__main__":
    main()
