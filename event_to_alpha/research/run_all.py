"""Run every pre-registered experiment and write committed aggregate outputs (outputs/*.csv|json).

python -m event_to_alpha.research.run_all
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from event_to_alpha import config as C
from event_to_alpha.graph import cross_market as G
from event_to_alpha.graph import stats as GS
from event_to_alpha.research import attribution as A
from event_to_alpha.research import engine as E
from event_to_alpha.research import event_study as ES
from event_to_alpha.research import features as F

OUT = C.OUT
RES = C.DATA / "results"   # per-day series (contain derived prices -> local only)


def _events() -> dict:
    p = C.DATA / "events.jsonl"
    ev = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            ev[pd.Timestamp(r["kr_date"])] = r
    return ev


def row(sample, arm, scen, cap, fc, daily, extra=None):
    m = E.metrics(daily, cap)
    lo, hi = E.sharpe_ci(daily.ret)
    st = E.forecast_stats(fc) if fc is not None and len(fc) else {}
    r = {"sample": sample, "arm": arm, "cost": scen, "capital_krw": cap, **m, "sharpe_ci90_lo": lo, "sharpe_ci90_hi": hi,
         "oos_r2": st.get("oos_r2_vs_zero"), "hit_rate": st.get("hit_rate"), "forecast_corr": st.get("corr"),
         "eval_start": str(daily.index.min().date()) if len(daily) else None, "eval_end": str(daily.index.max().date()) if len(daily) else None}
    if len(daily) > 20:
        h = len(daily) // 2
        r["sharpe_first_half"] = E.metrics(daily.iloc[:h], cap)["net_sharpe"]
        r["sharpe_second_half"] = E.metrics(daily.iloc[h:], cap)["net_sharpe"]
    r.update(extra or {})
    return r


def gate_label(r) -> str:
    ok = (r.get("net_sharpe", -1) > 0 and (r.get("sharpe_ci90_lo") or -1) > 0 and (r.get("sharpe_first_half") or -1) > 0
          and (r.get("sharpe_second_half") or -1) > 0)
    return "TRADEABLE_CANDIDATE" if ok else "RESEARCH_ONLY"


def main() -> dict:
    RES.mkdir(parents=True, exist_ok=True)
    d = F.design()
    d.to_parquet(C.DATA / "design.parquet", index=False)
    events = _events()
    news_days = F.news_common_days(d)
    summary = {"generated_at": datetime.now(timezone.utc).isoformat(), "protocol": C.PROTOCOL_VERSION,
               "amendments": ["A1", "A2"], "news_common_days": len(news_days)}

    # ---------------------------------------------------------------- event studies
    es = ES.run(d)
    es.to_csv(OUT / "EVENT_STUDY_RESULTS.csv", index=False)
    rs = ES.regime_split(d, C.KRX_NIGHT_MARKET_START)
    rs.to_csv(OUT / "EVENT_STUDY_NIGHT_MARKET_SPLIT.csv", index=False)

    # ---------------------------------------------------------------- forecasts
    fcs = {}
    fcs[("FULL_QUANT", "B0")] = E.walk_forward(d, F.B0, min_train=250)
    fcs[("FULL_QUANT", "B1")] = E.walk_forward(d, F.B1, min_train=250)
    if len(news_days) >= 80:
        for arm in ["B0", "B1", "B2", "B3"]:
            fcs[("NEWS_COMMON", arm)] = E.walk_forward(d, F.ARMS[arm], min_train=60, refit=10, days=news_days)
        fcs[("NEWS_COMMON", "B4")] = fcs[("NEWS_COMMON", "B3")]
    for (s, a), fc in fcs.items():
        fc.to_parquet(RES / f"fc_{s}_{a}.parquet", index=False)

    # common evaluation dates per sample (intersection of arms)
    def common(sample):
        ks = [k for k in fcs if k[0] == sample]
        ds = None
        for k in ks:
            s = set(fcs[k].date)
            ds = s if ds is None else ds & s
        return sorted(ds or [])

    rows, cost_rows, cap_rows, regime_rows = [], [], [], []
    dailies = {}
    gate_series = d.set_index(["date", "asset"]).graph_candidate
    for sample in ["FULL_QUANT", "NEWS_COMMON"]:
        cd = common(sample)
        if not cd:
            continue
        for arm in ["B0", "B1", "B2", "B3", "B4"]:
            if (sample, arm) not in fcs:
                continue
            fc = fcs[(sample, arm)]
            fc = fc[fc.date.isin(cd)].reset_index(drop=True)
            gate = gate_series.reindex(list(zip(fc.date, fc.asset))).fillna(False).astype(bool).reset_index(drop=True) if arm == "B4" else None
            for scen in ["C0", "C1", "C2", "C3", "C4"]:
                tr, dl = E.backtest(fc, d, scen, C.BASE_CAPITAL, gate=gate)
                r = row(sample, arm, scen, C.BASE_CAPITAL, fc, dl)
                cost_rows.append(r)
                if scen == "C3":
                    r["gate"] = gate_label(r)
                    rows.append(r)
                    dailies[(sample, arm)] = (tr, dl, fc)
                    tr.to_parquet(RES / f"trades_{sample}_{arm}.parquet", index=False)
                    dl.to_parquet(RES / f"daily_{sample}_{arm}.parquet")
                    for lab, mask in [("pre_night_market", dl.index < C.KRX_NIGHT_MARKET_START),
                                      ("post_night_market", dl.index >= C.KRX_NIGHT_MARKET_START)]:
                        if mask.sum() > 5:
                            regime_rows.append({"sample": sample, "arm": arm, "period": lab, **E.metrics(dl[mask])})
            for cap in C.CAPITAL_LEVELS:
                tr, dl = E.backtest(fc, d, "C3", cap, gate=gate)
                m = E.metrics(dl, cap)
                sig = int((np.abs(fc.forecast) > 0).sum())
                cap_rows.append({"sample": sample, "arm": arm, "capital_krw": cap, **{k: m[k] for k in ("trades", "net_sharpe", "net_return", "avg_margin_util")},
                                 "signals_c3": int(E.backtest(fc, d, "C3", 1e15, gate=gate)[0].shape[0]),
                                 "zero_contract_signals": int(E.backtest(fc, d, "C3", 1e15, gate=gate)[0].shape[0] - m["trades"]),
                                 **{f"avg_contracts_{a}": float(tr[tr.asset == a].contracts.mean()) if (tr.asset == a).any() else 0.0 for a in C.ASSETS}})
        # no-trade benchmark
        nt = pd.DataFrame({"gross_pnl": 0.0, "cost": 0.0, "net_pnl": 0.0, "traded_notional": 0.0, "n_trades": 0, "margin_used": 0.0,
                           "signals": 0, "ret": 0.0, "gross_ret": 0.0}, index=pd.DatetimeIndex(cd))
        rr = row(sample, "NO_TRADE", "C3", C.BASE_CAPITAL, None, nt)
        rr["gate"] = "BENCHMARK"
        rows.append(rr)
    base = pd.DataFrame(rows)
    base.to_csv(OUT / "BASELINE_COMPARISON.csv", index=False)
    pd.DataFrame(cost_rows).to_csv(OUT / "TRANSACTION_COST_SENSITIVITY.csv", index=False)
    pd.DataFrame(cap_rows).to_csv(OUT / "CAPITAL_FEASIBILITY.csv", index=False)
    pd.DataFrame(regime_rows).to_csv(OUT / "NIGHT_MARKET_REGIME_RESULTS.csv", index=False)

    # ---------------------------------------------------------------- walk-forward detail (asset x year)
    wf = []
    for (s, a), fc in fcs.items():
        f2 = fc.assign(year=fc.date.dt.year)
        for (asset, yr), g in f2.groupby(["asset", "year"]):
            st = E.forecast_stats(g)
            wf.append({"sample": s, "arm": a, "asset": asset, "year": yr, **st})
        for asset, g in f2.groupby("asset"):
            wf.append({"sample": s, "arm": a, "asset": asset, "year": "ALL", **E.forecast_stats(g)})
    pd.DataFrame(wf).to_csv(OUT / "WALK_FORWARD_RESULTS.csv", index=False)

    # ---------------------------------------------------------------- nested comparisons
    comps = []
    pairs = [("FULL_QUANT", "B0", "B1"), ("NEWS_COMMON", "B0", "B1"), ("NEWS_COMMON", "B1", "B2"), ("NEWS_COMMON", "B1", "B3"),
             ("NEWS_COMMON", "B3", "B4")]
    for s, small, big in pairs:
        if (s, small) not in fcs or (s, big) not in dailies or (s, small) not in dailies:
            continue
        cw = E.clark_west(fcs[(s, small)], fcs[(s, big)]) if big != "B4" else {"n": None, "cw_t": None, "p_one_sided": None}
        da, db = dailies[(s, big)][1], dailies[(s, small)][1]
        diff, lo, hi = E.sharpe_diff_ci(da.ret, db.ret)
        comps.append({"sample": s, "base": small, "candidate": big, "question": {
            ("B0", "B1"): "official events add value?", ("B1", "B2"): "conventional text adds value?",
            ("B1", "B3"): "LLM event intelligence adds value?", ("B3", "B4"): "graph-based candidate selection adds value?"}[(small, big)],
            "clark_west_t": cw["cw_t"], "clark_west_p": cw["p_one_sided"], "sharpe_diff_c3": diff, "sharpe_diff_ci90_lo": lo,
            "sharpe_diff_ci90_hi": hi, "trades_base": int(db.n_trades.sum()), "trades_candidate": int(da.n_trades.sum())})
    comp = pd.DataFrame(comps)
    comp.to_csv(OUT / "NESTED_COMPARISONS.csv", index=False)
    g = comp[comp.candidate == "B4"].copy()
    if ("NEWS_COMMON", "B3") in dailies:
        t3, t4 = dailies[("NEWS_COMMON", "B3")][0], dailies[("NEWS_COMMON", "B4")][0]
        k3 = set(zip(t3.date, t3.asset))
        k4 = set(zip(t4.date, t4.asset))
        excl = t3[[k not in k4 for k in zip(t3.date, t3.asset)]]
        g["trades_removed_by_graph"] = len(k3 - k4)
        g["net_pnl_of_removed_trades_krw"] = float(excl.net_pnl.sum())
        g["removed_by_asset"] = json.dumps(excl.asset.value_counts().to_dict())
    g.to_csv(OUT / "GRAPH_ABLATION_RESULTS.csv", index=False)

    # ---------------------------------------------------------------- graph quantitative edges
    first_test = min(fcs[("FULL_QUANT", "B0")].date)
    gst = GS.estimate(d, str(pd.Timestamp(first_test).date()))
    C.write_json(OUT / "GRAPH_EDGE_STATS.json", gst)
    C.write_json(OUT / "GRAPH_NODES.json", G.NODES)
    C.write_json(OUT / "GRAPH_EDGES.json", G.EDGES + gst)

    # ---------------------------------------------------------------- attribution (primary arms)
    att_rows, att_json = [], {}
    for key in [("FULL_QUANT", "B1"), ("NEWS_COMMON", "B3"), ("NEWS_COMMON", "B4")]:
        if key not in dailies:
            continue
        tr, dl, _ = dailies[key]
        if tr.empty:
            att_json["/".join(key)] = {"status": "NO_TRADES"}
            continue
        pa = A.pnl_attribution(tr, events)
        ra = A.risk_attribution(tr, dl, C.BASE_CAPITAL)
        att_json["/".join(key)] = {"pnl": pa, "risk": ra}
        for dim in ["asset", "side", "primary_shock"]:
            for r_ in pa[f"by_{dim}"]:
                att_rows.append({"sample": key[0], "arm": key[1], "dimension": dim, "bucket": r_[dim], "net_pnl_krw": r_["net_pnl"],
                                 "gross_pnl_krw": r_["gross_pnl"], "cost_krw": r_["cost"], "trades": r_["trades"],
                                 "sums_to_total": pa[f"check_{dim}_sums_to_total"]})
        for a_, v in ra.get("vol_contribution_share", {}).items():
            att_rows.append({"sample": key[0], "arm": key[1], "dimension": "risk_vol_contribution", "bucket": a_, "net_pnl_krw": None,
                             "gross_pnl_krw": None, "cost_krw": None, "trades": None, "share": v})
    pd.DataFrame(att_rows).to_csv(OUT / "ATTRIBUTION_RESULTS.csv", index=False)
    C.write_json(OUT / "ATTRIBUTION_DETAIL.json", att_json)

    # ---------------------------------------------------------------- EXPLORATORY (not pre-registered): cause-conditional reaction
    # On US equity down days in the news sample: is the KTB/USD/mini reaction different when the LLM attributes the day to
    # inflation/hawkish news vs a growth scare? (H2 conditionality.) Gap = already priced; oc = tradeable part.
    from scipy import stats as _st
    ex_rows = []
    nd = d[d.date.isin(news_days) & (d.us_spx_ret < 0)].copy()
    cause = {}
    for t, r in events.items():
        sh = {s["shock_type"]: s.get("direction") for s in r.get("shocks", []) if s.get("evidence_ids")}
        infl = sh.get("INFLATION") == "UP" or sh.get("MONETARY_POLICY") == "UP"
        grow = sh.get("GROWTH") == "DOWN"
        cause[t] = "INFLATION_OR_HAWKISH_ONLY" if infl and not grow else ("GROWTH_SCARE_ONLY" if grow and not infl else ("BOTH" if infl and grow else "NEITHER"))
    nd["llm_cause"] = nd.date.map(cause)
    for a in C.ASSETS:
        for tgt in ["gap_ret", "oc_ret"]:
            g = nd[nd.asset == a]
            x = g[g.llm_cause == "INFLATION_OR_HAWKISH_ONLY"][tgt].dropna() * 1e4
            y = g[g.llm_cause == "GROWTH_SCARE_ONLY"][tgt].dropna() * 1e4
            if len(x) >= 3 and len(y) >= 3:
                tt = _st.ttest_ind(x, y, equal_var=False)
                ex_rows.append({"asset": a, "target": tgt, "n_inflation_hawkish": len(x), "mean_bp_inflation_hawkish": x.mean(),
                                "n_growth_scare": len(y), "mean_bp_growth_scare": y.mean(), "diff_bp": x.mean() - y.mean(),
                                "welch_t": tt.statistic, "p": tt.pvalue, "label": "EXPLORATORY_NOT_PREREGISTERED"})
    pd.DataFrame(ex_rows).to_csv(OUT / "EXPLORATORY_LLM_CAUSE_CONDITIONAL.csv", index=False)

    summary["arms"] = base[["sample", "arm", "gate", "net_sharpe", "sharpe_ci90_lo", "sharpe_ci90_hi", "trades", "net_return",
                            "break_even_bp_per_side", "oos_r2"]].to_dict("records")
    summary["any_tradeable_candidate"] = bool((base.gate == "TRADEABLE_CANDIDATE").any())
    summary["event_study_significant_holm"] = es[es.significant_holm_5pct][["hypothesis", "asset", "target", "slope_event_bp_per_unit", "p_holm"]].to_dict("records")
    C.write_json(OUT / "RESULTS_SUMMARY.json", summary)
    return summary


if __name__ == "__main__":
    print(json.dumps(main(), indent=1, default=str)[:6000])
