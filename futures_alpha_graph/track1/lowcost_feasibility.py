"""Track 1 low-cost — can every input of the Paper-40 factors be obtained from NH before the next open? (no orders)

  python -m futures_alpha_graph.track1.lowcost_feasibility

Evidence (all read-only):
  * NH domestic chart-daily: columns date, open, high, low, close, volume, open_interest (cached collection)
  * NH domestic price-all-futures snapshot: last/bid/ask, spt_pric (spot), theo_pric, opint, trd_qty -- current values
    only (no history); verified for index/sector/FX/rate groups (22 cached snapshots, 2026-11-29 01:55) and for
    single-stock futures (one live read 2026-11-29, Samsung: spt_pric present)
  * No NH domestic endpoint in the allowlist returns traded value (amount)
"""
from __future__ import annotations

import re

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

NH_SOURCE = {"cl": "chart-daily close", "op": "chart-daily open", "hi": "chart-daily high", "lo": "chart-daily low",
             "vol": "chart-daily volume", "ret": "derived from chart-daily closes of the same contract", "cumret": "derived from chart-daily closes",
             "oi": "chart-daily open_interest", "spot": "price-all-futures spt_pric (snapshot after the close, current only)",
             "basis": "spot - close (snapshot spot)", "prem": "close / spot - 1 (snapshot spot)", "amt": None}


def main():
    cfg = read_json(PKG / "configs" / "track1_paper40.json")
    rows = []
    for f in cfg["factors"]:
        if not f["expr"]:
            continue
        used = sorted(set(re.findall(r"\b(cl|op|hi|lo|vol|amt|ret|spot|basis|prem|oi|cumret)\(", f["expr"])))
        missing = [u for u in used if NH_SOURCE.get(u) is None]
        needs_snapshot = any(u in ("spot", "basis", "prem") for u in used)
        rows.append({"factor_id": f["factor_id"], "class": f["class"], "inputs": used, "nh_missing": missing,
                     "needs_daily_post_close_snapshot": needs_snapshot,
                     "e2_feasible_with_nh": not missing})
    feas = [r for r in rows if r["e2_feasible_with_nh"]]
    out = {"generated_at": now_kst_iso(), "nh_sources": NH_SOURCE, "factors": rows,
           "summary": {"factors": len(rows), "e2_feasible": len(feas),
                       "infeasible": [r["factor_id"] for r in rows if not r["e2_feasible_with_nh"]],
                       "need_snapshot_capture": sum(r["needs_daily_post_close_snapshot"] for r in feas)},
           "historical_backfill": "NH snapshots have no history: a live E2 run needs the daily post-close snapshot from day 1; history for warm-up comes from data.go.kr (NH close = data.go.kr close on 99.998% of days)",
           "timing": "NH data of D is complete after the 15:45 close; signals can be computed before the D+1 08:30-09:00 opening call auction",
           "demo_capital": {"orderable_krw_observed": 100_000_000, "source": "NH DEMO read-only prechecks 2026-11-18/19 (project memory): account flat, about 100M KRW orderable",
                            "assumed_capital_krw": 1_000_000_000, "note": "the backtests assume 1bn KRW; the DEMO account is about 10x smaller"},
           "orders": 0, "nh_live_reads_this_study": 1}
    write_json(ARTIFACTS / "track1_dataset" / "lowcost" / "nh_feasibility.json", out)
    print(out["summary"])


if __name__ == "__main__":
    main()
