"""H2 — contract-roll flow and the calendar spread (design: configs/research_design.json, version efl-design-v1).

Data facts used:
* A basket published on day t is valued at the close of the previous trading day (verified: ACE-implied Dec-26
  price on PDF 11-27 = NH Dec-26 close on 11-26). So `trade_date` = previous trading day of `pdf_date`.
* While a fund holds both months, the basket gives BOTH contract closes on that trade date -> actual spread.
* NH serves only live contracts; the Nov-26 roll is the only past roll with an NH far leg (Dec-26).

Outputs: artifacts/research/h2_roll_schedule.csv, h2_events.csv, h2_results.json
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from etf_flow_lab.data.normalizers.exposure_panel import contract_expiry
from etf_flow_lab.quant.contracts import add_trading_days, is_trading_day
from etf_flow_lab.quant.costs import MODELS, cost_per_side
from etf_flow_lab.research.stats import block_bootstrap_mean_ci
from etf_flow_lab.settings import ARTIFACTS, now_kst_iso, write_json

DATA = ARTIFACTS / "data"
OUT = ARTIFACTS / "research"


def _prev_td(d: pd.Timestamp) -> pd.Timestamp:
    return pd.Timestamp(add_trading_days(d.date(), -1))


def _td_offset(d, ltd) -> int:
    """Trading-day offset of d relative to ltd (negative before)."""
    d, ltd = pd.Timestamp(d).date(), pd.Timestamp(ltd).date()
    if d == ltd:
        return 0
    step = 1 if d > ltd else -1
    k, cur = 0, ltd
    while cur != d:
        cur = add_trading_days(cur, step)
        k += step
        if abs(k) > 60:
            break
    return k


def contract_prices() -> pd.DataFrame:
    """Daily contract closes implied by fund baskets (+ NH live contracts)."""
    h = pd.read_parquet(DATA / "pdf_holdings.parquet")
    f = h[(h["kind"] == "FUTURES") & h["contract"].notna()].copy()
    exp = pd.read_parquet(DATA / "exposure_panel.parquet")[["etf_code", "pdf_date", "cu_value"]]
    f = f.merge(exp, on=["etf_code", "pdf_date"], how="left")
    val = f["value_krw"].where(f["value_krw"].notna(), f["weight_pct"] / 100 * f["cu_value"])
    f["px"] = (val / f["qty_per_cu"] / 10).abs()
    f["trade_date"] = pd.to_datetime(f["pdf_date"]).map(_prev_td)
    # ACE/SOL give exact KRW values; PLUS value is weight x CU value (rounded) -> prefer exact sources
    f["src_rank"] = f["etf_code"].map(lambda e: 0 if e.startswith(("0194", "0197")) else 1)
    f = f.sort_values("src_rank").drop_duplicates(["trade_date", "contract"])
    out = f[["trade_date", "contract", "px", "etf_code"]].rename(columns={"etf_code": "price_source"})
    nh = []
    for c in ("A116C000", "A1171000", "A506C000", "A5071000"):
        p = DATA / "nh" / "daily" / f"{c}.parquet"
        if p.exists():
            d = pd.read_parquet(p)
            d = d[d["volume"] > 0]
            nh.append(pd.DataFrame({"trade_date": pd.to_datetime(d["date"]), "contract": c, "px": d["close"],
                                    "price_source": "NH"}))
    out = pd.concat([out] + nh, ignore_index=True)
    out["tick_check"] = out["px"] % 100
    return out.sort_values(["contract", "trade_date", "price_source"]).drop_duplicates(["contract", "trade_date"],
                                                                                        keep="last")


def roll_schedule() -> pd.DataFrame:
    """Per fund and expiry: the share of futures notional still in the near month on each trade date."""
    e = pd.read_parquet(DATA / "exposure_panel.parquet")
    rows = []
    for etf, g in e.groupby("etf_code"):
        g = g.sort_values("pdf_date")
        for _, r in g.iterrows():
            if pd.isna(r.get("c0_contract")):
                continue
            near = r["c0_contract"]
            ltd = contract_expiry(near)
            td = _prev_td(pd.Timestamp(r["pdf_date"]))
            off = _td_offset(td, ltd)
            if off < -6 or off > 0:
                continue
            w0 = abs(r.get("c0_w") or 0)
            w1 = abs(r.get("c1_w") or 0) if not pd.isna(r.get("c1_contract")) else 0.0
            rows.append({"etf_code": etf, "leverage": r["leverage"], "near": near, "ltd": str(ltd),
                         "trade_date": td.date().isoformat(), "offset": off, "near_share": w0 / (w0 + w1) if (w0 + w1) else None,
                         "near_qty_per_cu": r.get("c0_qty_per_cu"), "far_qty_per_cu": r.get("c1_qty_per_cu")})
    return pd.DataFrame(rows).sort_values(["etf_code", "near", "offset"])


def events(px: pd.DataFrame) -> pd.DataFrame:
    piv = px.pivot_table(index="trade_date", columns="contract", values="px")
    rows = []
    for und, pre in (("005930", "A11"), ("000660", "A50")):
        for ym in ["66", "67", "68", "69", "6A", "6B", "6C"]:
            near = f"{pre}{ym}000"
            mi = "123456789ABC".index(ym[1])
            fy, fm = (6, mi + 1) if mi < 11 else (7, 0)
            far = f"{pre}{fy}{'123456789ABC'[fm]}000"
            ltd = pd.Timestamp(contract_expiry(near))
            rec = {"underlying": und, "near": near, "far": far, "ltd": ltd.date().isoformat()}
            for off in (-4, -3, -2, -1, 0):
                d = pd.Timestamp(add_trading_days(ltd.date(), off)) if off else ltd
                n = piv.at[d, near] if (d in piv.index and near in piv.columns) else np.nan
                f_ = piv.at[d, far] if (d in piv.index and far in piv.columns) else np.nan
                rec[f"near_{off}"], rec[f"far_{off}"] = n, f_
                rec[f"spread_{off}"] = f_ - n if np.isfinite(n) and np.isfinite(f_) else np.nan
            rows.append(rec)
    ev = pd.DataFrame(rows)
    ev["start_off"] = np.where(ev["spread_-4"].notna(), -4, np.where(ev["spread_-3"].notna(), -3, np.nan))
    ev["d_spread"] = np.where(ev["start_off"] == -4, ev["spread_-1"] - ev["spread_-4"],
                              np.where(ev["start_off"] == -3, ev["spread_-1"] - ev["spread_-3"], np.nan))
    ev["d_spread_bps"] = ev["d_spread"] / ev["near_-1"] * 1e4
    return ev


def run() -> dict:
    px = contract_prices()
    sched = roll_schedule()
    ev = events(px)
    OUT.mkdir(parents=True, exist_ok=True)
    sched.to_csv(OUT / "h2_roll_schedule.csv", index=False, encoding="utf-8-sig")
    ev.to_csv(OUT / "h2_events.csv", index=False, encoding="utf-8-sig")
    px.to_parquet(OUT / "contract_prices_from_baskets.parquet", index=False)
    # disclosed roll timing summary: first offset at which near_share < 1 for each fund/expiry
    timing = (sched[sched["near_share"] < 0.999].groupby(["etf_code", "near"])["offset"].min()
              .groupby("etf_code").agg(lambda s: sorted(s.value_counts().to_dict().items())))
    valid = ev.dropna(subset=["d_spread"])
    trades = []
    for _, r in valid.iterrows():
        q = 1
        so = int(r["start_off"])
        gross = q * 10 * r["d_spread"]          # long far / short near
        for cm in ("C0", "C1", "C2", "C3", "C4"):
            c = sum(cost_per_side(r[f"{leg}_{o}"], q, MODELS[cm]) for leg in ("near", "far") for o in (so, -1))
            trades.append({"underlying": r["underlying"], "near": r["near"], "cost_model": cm, "gross": gross,
                           "net": gross - c, "cost": c})
    tr = pd.DataFrame(trades)
    res = {"generated_at": now_kst_iso(), "design_version": "efl-design-v1",
           "n_roll_events_total": int(len(ev)), "n_events_with_spread": int(len(valid)),
           "min_events_for_inference": 20,
           "status": "DATA_LIMITED" if len(valid) < 20 else "OK",
           "disclosed_roll_timing_first_offset": {k: [list(x) for x in v] for k, v in timing.items()},
           "d_spread_bps": {"mean": float(valid["d_spread_bps"].mean()) if len(valid) else None,
                            "median": float(valid["d_spread_bps"].median()) if len(valid) else None,
                            "positive": int((valid["d_spread"] > 0).sum()), "n": int(len(valid)),
                            "block_ci95_mean": block_bootstrap_mean_ci(valid["d_spread_bps"].values, block=2, draws=2000)
                            if len(valid) >= 3 else None},
           "R0_calendar_spread_research_only": {
               cm: {"n": int((tr["cost_model"] == cm).sum()), "gross_krw": float(tr[tr["cost_model"] == cm]["gross"].sum()),
                    "net_krw": float(tr[tr["cost_model"] == cm]["net"].sum()),
                    "mean_net_krw": float(tr[tr["cost_model"] == cm]["net"].mean())} for cm in ("C0", "C1", "C2", "C3", "C4")}
           if len(tr) else {},
           "fills": "closing-auction prices; fill model UNVERIFIED -> not tradable evidence",
           "R1": "not separately evaluable: net long/short roll demand sign cannot be computed without shares outstanding",
           "R2": "NOT EVALUATED (AUM)", "PROPOSED": "NOT EVALUATED"}
    write_json(OUT / "h2_results.json", res)
    return res


if __name__ == "__main__":
    r = run()
    print(json.dumps(r, indent=1, ensure_ascii=False, default=str)[:3500])
