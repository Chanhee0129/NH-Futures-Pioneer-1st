"""Cross-track comparison (Overnight phase, §8): reads the stored Track A/B/C artifacts only — no re-optimisation,
no LLM, no NH calls — and writes

  artifacts/overnight/cross_track.json
  reports/FACTOR_PERFORMANCE.csv
  reports/TRANSACTION_COST_COMPARISON.csv

  python -m futures_alpha_graph.research.cross_track
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from futures_alpha_graph.research import llm
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

REPORTS = PKG / "reports"
COSTS = ("C0", "C1a", "C1b", "C2", "C3", "C4")


def _r(x, n=4):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) else round(float(x), n)


def track_a_rows():
    """Per-factor rows for both Track A universes (single-factor top/bottom-decile LS and LO)."""
    rows = []
    for uni in ("OV", "KR"):
        summ = read_json(ARTIFACTS / "track_a" / uni / "summary.json")
        periods = list(summ["dates"])
        for f in read_json(ARTIFACTS / "track_a" / uni / "factors.json"):
            for book in ("ls", "lo"):
                for c in COSTS:
                    p = (f.get("perf") or {}).get(f"{book}_{c}") or {}
                    for per in periods:
                        q = p.get(per) or {}
                        ic = (f.get("rank_ic_oo") or {}).get(per) or {}
                        rows.append({"track": "A", "universe": uni, "factor_id": f["factor_id"], "group": f["group"],
                                     "origin": f.get("origin"), "state": f["state"], "book": book.upper(), "cost": c,
                                     "period": per, "period_label": "RETROSPECTIVE" if per == "retrospective" else
                                     ("FIRST_EVAL" if per == "test" else per.upper()),
                                     "n_days": q.get("n"), "total_simple": _r(q.get("total")), "total_compound": _r(q.get("total_compound")),
                                     "cagr": _r(q.get("cagr")), "sharpe": _r(q.get("sharpe")), "max_drawdown": _r(q.get("max_drawdown")),
                                     "turnover": _r(f.get("turnover_ls")) if book == "ls" else None,
                                     "rank_ic": _r(ic.get("mean")), "rank_ic_t": _r(ic.get("t"), 2), "units": "fraction of gross notional"})
    return rows


def track_b_rows():
    rows = []
    for f in read_json(ARTIFACTS / "factors" / "registry.json", []):
        for per in ("train", "validation", "oos"):
            blk = f.get(per) or {}
            for mode in ("base", "stressed"):
                q = blk.get(mode) or {}
                if not q:
                    continue
                ic = (f.get("ic_validation") if per == "validation" else f.get("ic_oos") if per == "oos" else None) or {}
                rows.append({"track": "B", "universe": "OV_INTRADAY_v2", "factor_id": f["factor_id"], "group": f["group"],
                             "origin": f.get("origin"), "state": f["state"], "book": "PAIR" if (f.get("target") or {}).get("type") == "pair" else "SINGLE",
                             "cost": "C3" if mode == "base" else "C4", "period": per,
                             "period_label": "RETROSPECTIVE" if per == "oos" else per.upper(),
                             "n_days": q.get("n_days"), "n_trades": q.get("n_trades"), "gross_usd": _r(q.get("gross_pnl"), 1),
                             "net_usd": _r(q.get("net_pnl"), 1), "sharpe": _r(q.get("sharpe")), "max_drawdown_usd": _r(q.get("max_drawdown_usd"), 1),
                             "avg_hold_min": _r(q.get("avg_hold_min"), 1),
                             "rank_ic": _r(ic.get("rank_ic") if isinstance(ic, dict) else None), "units": "USD, integer contracts"})
    return rows


def track_c_rows(c):
    rows = []
    for arm, a in c["arms"].items():
        for flt, s in a["filters"].items():
            for per in ("dev", "retro"):
                for cm in ("C0", "C1a", "C1b", "C2", "C3", "C3L", "C4", "C4L"):
                    q = s.get(f"{per}_{cm}") or {}
                    rows.append({"track": "C", "universe": "TRACK_C_v2", "factor_id": arm, "group": arm, "filter": flt,
                                 "selected_filter": flt == a["filter_selected_on_dev"], "cost": cm, "period": per,
                                 "period_label": "RETROSPECTIVE" if per == "retro" else "DEVELOPMENT",
                                 "n_days": q.get("n"), "n_trades": s.get("n_trades"), "total_simple": _r(q.get("total")),
                                 "cagr": _r(q.get("cagr")), "sharpe": _r(q.get("sharpe")), "max_drawdown": _r(q.get("max_drawdown")),
                                 "contract_usd": _r(s.get(f"{per}_{cm}_contract_usd"), 1), "avg_hold_min": s.get("avg_hold_min"),
                                 "units": "research return (1/k weights) + USD with 1 contract per name"})
    return rows


def write_csv(path: Path, rows):
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def cost_rows(a_multi, b, c):
    """One row per (track, arm, period, cost model): gross vs net and the cost drag."""
    rows = []
    for uni, multi in a_multi.items():
        for grp, g in multi.items():
            for arm in ("static_ls", "static_lo", "dynamic_ls_ls", "dynamic_lo_ls"):
                blk = g.get(arm) or {}
                for per in ("validation", "retrospective", "test"):
                    base = ((blk.get("C0") or {}).get(per) or {}).get("total")
                    if base is None:
                        continue
                    for cm in COSTS:
                        q = (blk.get(cm) or {}).get(per) or {}
                        rows.append({"track": "A", "universe": uni, "arm": f"{grp}:{arm}", "period": per,
                                     "cost_model": cm, "gross_total": _r(base), "net_total": _r(q.get("total")),
                                     "cost_drag": _r(base - q["total"]) if q.get("total") is not None else None,
                                     "sharpe_net": _r(q.get("sharpe")), "turnover": _r(blk.get("turnover")),
                                     "units": "fraction of gross notional (sum of daily returns)"})
    for r in b["recost_v2"]["by_group_book_period"]:
        n = None
        for cm in ("C3", "C3L"):
            rows.append({"track": "B", "universe": "OV_INTRADAY_v2", "arm": f"{r['group']}|{r['book']} (v2 selected)",
                         "period": r["period"], "cost_model": cm, "gross_total": r["gross"], "net_total": r[f"net_{cm}"],
                         "cost_drag": r[f"cost_{cm}"], "units": "USD, integer contracts", "n_trades": n})
    for key, a in b["lowturn"]["by_group_book"].items():
        for per in ("train", "validation", "oos"):
            for cm in ("C3", "C3L"):
                rows.append({"track": "B", "universe": "OV_INTRADAY_v2", "arm": f"{key} (B-LT v1)", "period": per,
                             "cost_model": cm, "gross_total": _r(a[f"{per}_gross"], 1), "net_total": _r(a[f"{per}_net_{cm}"], 1),
                             "cost_drag": _r(a[f"{per}_gross"] - a[f"{per}_net_{cm}"], 1), "n_trades": int(a[f"{per}_n"]),
                             "units": "USD, integer contracts"})
    for arm, a in c["arms"].items():
        s = a["filters"][a["filter_selected_on_dev"]]
        for per in ("dev", "retro"):
            g = (s.get(f"{per}_C0") or {}).get("total")
            gu = s.get(f"{per}_C0_contract_usd")
            for cm in ("C0", "C1a", "C1b", "C2", "C3", "C3L", "C4", "C4L"):
                q = s.get(f"{per}_{cm}") or {}
                rows.append({"track": "C", "universe": "TRACK_C_v2", "arm": f"{arm} (filter {a['filter_selected_on_dev']})",
                             "period": per, "cost_model": cm, "gross_total": _r(g), "net_total": _r(q.get("total")),
                             "cost_drag": _r(g - q["total"]) if q.get("total") is not None and g is not None else None,
                             "sharpe_net": _r(q.get("sharpe")), "gross_usd_1lot": _r(gu, 1),
                             "net_usd_1lot": _r(s.get(f"{per}_{cm}_contract_usd"), 1), "n_trades": s.get("n_trades"),
                             "units": "research return + USD (1 contract per name)"})
    return rows


def summary(a_sum, a_multi, b, c, exp):
    def a_best(uni, per):
        out = {}
        for grp, g in a_multi[uni].items():
            for arm in ("static_ls", "static_lo", "dynamic_ls_ls", "dynamic_lo_ls"):
                q = ((g.get(arm) or {}).get("C3") or {}).get(per) or {}
                if q:
                    out[f"{grp}:{arm}"] = {"cagr": _r(q.get("cagr")), "sharpe": _r(q.get("sharpe"), 2),
                                           "mdd": _r(q.get("max_drawdown")), "total": _r(q.get("total"))}
        return out

    states = {u: {} for u in a_sum}
    for u in a_sum:
        for f in read_json(ARTIFACTS / "track_a" / u / "factors.json"):
            states[u].setdefault(f["group"], {}).setdefault(f["state"], 0)
            states[u][f["group"]][f["state"]] += 1
    groups_v2 = {g: {k: x[k] for k in ("by_state", "validation_pass", "oos_pass", "n_trials")} for g, x in exp["groups"].items()}
    return {
        "generated_at": now_kst_iso(),
        "inputs": {"track_a": ["artifacts/track_a/OV", "artifacts/track_a/KR"], "track_b": "artifacts/track_b/summary.json",
                   "track_c": "artifacts/track_c/summary.json", "v2": "artifacts/backtest/experiment_summary.json"},
        "llm": {"spent_usd": round(llm.spent_usd(), 4), "new_calls_this_phase": 0, "policy": "configs/llm_policy.json"},
        "nh_orders": {"real": 0, "demo": 0},
        "track_a": {"dates": {u: a_sum[u]["dates"] for u in a_sum}, "states": states,
                    "dsr_validation": {u: a_sum[u]["dsr_validation"] for u in a_sum},
                    "pit_members_mean": {u: _r(a_sum[u]["pit_members_mean"], 1) for u in a_sum},
                    "multi_C3": {"OV": {"validation": a_best("OV", "validation"), "retrospective": a_best("OV", "retrospective")},
                                 "KR": {"validation": a_best("KR", "validation"), "test": a_best("KR", "test")}}},
        "track_b": {"v2_groups": groups_v2, "lowturn": b["lowturn"]["by_group_book"],
                    "ticks_by_month": b["recost_v2"]["mean_ticks_per_side_by_month"], "n_trades_v2_stored": b["recost_v2"]["n_trades"]},
        "track_c": {"universe": c["universe"], "dev": c["dev"], "retro": c["retro"], "ic_dev": c["ic_dev"],
                    "arms": {k: {"filter": a["filter_selected_on_dev"], "dsr_dev": a["dsr_dev"],
                                 **{f"{per}_{cm}": {m: _r((a["filters"][a["filter_selected_on_dev"]].get(f"{per}_{cm}") or {}).get(m))
                                                    for m in ("total", "sharpe", "max_drawdown", "cagr")}
                                    for per in ("dev", "retro") for cm in ("C0", "C3L", "C4L")},
                                 "n_trades": a["filters"][a["filter_selected_on_dev"]]["n_trades"],
                                 "gross_ret_mean_bp": a["filters"][a["filter_selected_on_dev"]].get("gross_ret_mean_bp"),
                                 "cost_C3L_mean_bp": a["filters"][a["filter_selected_on_dev"]].get("cost_C3L_mean_bp")}
                             for k, a in c["arms"].items()}},
        "verdict": "NO_TRACK_VALIDATED",
        "verdict_text": "어느 트랙도 거래비용·다중검정(DSR)·기간 안정성을 통과한 증거를 보이지 못했다. 모든 결과는 탐색적이며 "
                        "정수 계약 C3 행은 $1M 자본 기준이다.",
    }


def main():
    a_sum = {u: read_json(ARTIFACTS / "track_a" / u / "summary.json") for u in ("OV", "KR")}
    a_multi = {u: read_json(ARTIFACTS / "track_a" / u / "multi.json") for u in ("OV", "KR")}
    b = read_json(ARTIFACTS / "track_b" / "summary.json")
    c = read_json(ARTIFACTS / "track_c" / "summary.json")
    exp = read_json(ARTIFACTS / "backtest" / "experiment_summary.json")
    write_csv(REPORTS / "FACTOR_PERFORMANCE.csv", track_a_rows() + track_b_rows() + track_c_rows(c))
    write_csv(REPORTS / "TRANSACTION_COST_COMPARISON.csv", cost_rows(a_multi, b, c))
    out = summary(a_sum, a_multi, b, c, exp)
    write_json(ARTIFACTS / "overnight" / "cross_track.json", out)
    print(json.dumps(out["track_a"]["multi_C3"], indent=0)[:3000])
    print(json.dumps(out["track_c"]["arms"], indent=0)[:3000])


if __name__ == "__main__":
    main()
