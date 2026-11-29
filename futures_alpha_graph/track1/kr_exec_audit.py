"""Track 1 domestic — execution audit of the frozen KRX panel (configs/track1_kr_protocol.json).

  python -m futures_alpha_graph.track1.kr_exec_audit

  E1 signal timing: data.go.kr publication (D+1 13:00 KST) vs NH availability (after the D close), measured on the
     cached data (latest date in each source on the collection day)
  E2 rolls: roll frequency and timing before the last trading day; roll-day returns are the new contract's own return
  E3 costs: empirical tick per product-month (smallest price step seen), per-side cost of the C_KR model
  E4 multipliers: multiplier written in the KRX item name '(  10)' vs the value implied by trPrc / (volume x price)
  E5 corporate actions: days where the futures return and the spot return differ by > 15% or the item-name multiplier
     changes inside a contract -> returns set to missing in the evaluation (mask file)
  E6 dividends: futures prices do not drop on ex-dividend dates, spot prices do -> basis / premium jumps; measured by the
     concentration of large premium changes in the last 3 sessions of each quarter
  E7 integer contracts: contract notional (close x multiplier) against the per-position budget at 1bn / 10bn KRW
Outputs: reports/track1_dataset_audit/KR_EXECUTION_AUDIT.md data in artifacts/track1_dataset/kr/kr_exec_audit.json,
         masks in artifacts/track1_dataset/kr/kr_return_masks.parquet (git-ignored), ticks kr_ticks.parquet (git-ignored)
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

KR = ARTIFACTS / "track1_dataset" / "kr"
T1 = ARTIFACTS / "track1_dataset"
REP = PKG / "reports" / "track1_dataset_audit"
P = read_json(PKG / "configs" / "track1_kr_protocol.json")


def empirical_ticks(rows: pd.DataFrame) -> pd.DataFrame:
    """Smallest positive step between distinct prices of one product in one month (open/high/low/close/settlement)."""
    r = rows[rows.trqu > 0]
    px = pd.concat([r[["product", "date", c]].rename(columns={c: "p"}) for c in ("mkp", "hipr", "lopr", "clpr", "stmPrc")])
    px = px[px.p > 0]
    px["ym"] = px.date.dt.to_period("M")
    out = []
    for (prod, ym), g in px.groupby(["product", "ym"]):
        u = np.unique(np.round(g.p.to_numpy(), 6))
        if len(u) < 3:
            continue
        d = np.diff(u)
        d = d[d > 1e-9]
        if len(d):
            out.append({"product": prod, "ym": str(ym), "tick": float(np.round(d.min(), 6)), "median_price": float(np.median(u))})
    return pd.DataFrame(out)


def main():
    from futures_alpha_graph.track1 import kr_dataset as kd
    rows = kd.load_rows()
    panel = pd.read_parquet(KR / "kr_panel.parquet")
    elig = pd.read_parquet(KR / "kr_pit_eligibility.parquet")
    out = {"generated_at": now_kst_iso(), "protocol": P["version"]}
    # ---------------- E1 timing
    nh_last = []
    for code in ("KOSPI", "USD", "NKTB"):
        f = T1 / "raw" / "nh_connected" / "domestic" / f"{code}.parquet"
        if f.exists():
            nh_last.append(str(pd.to_datetime(pd.read_parquet(f).date).max().date()))
    log = read_json(KR / "collect_log.json", {})
    out["E1_timing"] = {"data_go_kr_last_date": log.get("last_date"), "data_go_kr_collected_at": log.get("finished_at"),
                        "nh_domestic_last_date": max(nh_last) if nh_last else None,
                        "reading": "collected Sunday 2026-11-29: data.go.kr ends 2026-11-26 (Friday 11-27 not yet published, consistent with D+1 13:00 business-day release), NH already has 2026-11-27 -> NH data is usable after the D close, data.go.kr only from D+1 13:00",
                        "primary_rule": P["signal_timing"]["primary"]}
    # ---------------- E2 rolls
    m = panel[panel.contract_role == "MAIN"].copy()
    rd = m[m.roll_day]
    lt = pd.to_datetime(rd.last_trade_date)
    prev = m.sort_values("date").groupby("futuresname").contract_id.shift()
    # sessions between the roll day and the expiring contract's last trade
    cts = pd.read_parquet(KR / "kr_contracts.parquet").set_index("srtnCd")
    gap = []
    for _, r in rd.iterrows():
        old = prev.loc[r.name] if r.name in prev.index else None
        if old is not None and old in cts.index and pd.notna(cts.loc[old, "last_trade"]):
            gap.append(np.busday_count(r.date.date(), pd.Timestamp(cts.loc[old, "last_trade"]).date()))
    gap = pd.Series(gap, dtype=float)
    out["E2_rolls"] = {"main_roll_days": int(len(rd)), "rolls_per_series_year": round(len(rd) / max(m.futuresname.nunique(), 1) / 6.9, 2),
                       "business_days_before_old_contract_last_trade": {"median": float(gap.median()), "p10": float(gap.quantile(.1)),
                                                                        "p90": float(gap.quantile(.9)), "share_rolled_after_last_trade": float((gap < 0).mean())},
                       "roll_return_rule": "new contract's own close-to-close return (kr_audit K3)"}
    # ---------------- E3 ticks / costs
    ticks = empirical_ticks(rows)
    ticks.to_parquet(KR / "kr_ticks.parquet", index=False)
    tk = ticks.set_index(["product", "ym"]).tick
    pm = panel[panel.quality_status == "OK"].copy()
    pm["ym"] = pm.date.dt.to_period("M").astype(str)
    pm["tick"] = [tk.get((p, y), np.nan) for p, y in zip(pm["product"], pm.ym)]
    pm["cost_side"] = 0.000025 + pm.tick / pm.close
    cs = pm.groupby("asset_class").cost_side.median()
    out["E3_costs"] = {"per_side_median_by_class": cs.round(6).to_dict(),
                       "per_side_median_all": float(pm.cost_side.median()), "rows_without_tick": float(pm.tick.isna().mean()),
                       "model": P["costs"]["C_KR"]}
    # ---------------- E4 multipliers (item-name multiplier vs implied)
    nm = rows.itmsNm.str.extract(r"\(\s*([\d,]+)\s*\)")[0].str.replace(",", "")
    rows["name_mult"] = pd.to_numeric(nm, errors="coerce")
    stock = rows[rows.asset_class == "SINGLE_STOCK"]
    ct_mult = stock.groupby("srtnCd").name_mult.agg(lambda s: sorted(set(s.dropna().astype(int))))
    non10 = ct_mult[ct_mult.apply(lambda v: any(x != 10 for x in v))]
    changed = ct_mult[ct_mult.str.len() > 1]
    out["E4_multipliers"] = {"stock_contracts": int(len(ct_mult)), "contracts_with_non_10_multiplier": int(len(non10)),
                             "contracts_whose_multiplier_changes": int(len(changed)),
                             "examples_non10": [f"{k}:{v}" for k, v in non10.head(8).items()],
                             "implied_multiplier_by_class_median": pm.groupby("asset_class").contract_multiplier_est.median().round(1).to_dict()}
    # ---------------- E5 corporate actions: futures vs spot return gap, multiplier changes
    p = panel.sort_values(["futuresname", "date"]).copy()
    p["spot_ret"] = p.groupby(["futuresname", "contract_id"]).spot_price.transform(lambda s: np.log(s / s.shift()))
    gapr = (p["return"] - p.spot_ret).abs()
    rmap = rows.drop_duplicates(["srtnCd", "date"]).set_index(["srtnCd", "date"]).name_mult
    p["name_mult"] = rmap.reindex(list(zip(p.contract_id, p.date))).to_numpy()
    p["mult_change"] = p.groupby("contract_id").name_mult.transform(lambda s: s.ne(s.shift()) & s.shift().notna())
    mask = p[(gapr > 0.15) | p.mult_change][["futuresname", "date", "contract_id", "return", "spot_ret", "name_mult", "mult_change"]]
    mask.to_parquet(KR / "kr_return_masks.parquet", index=False)
    out["E5_corporate_actions"] = {"masked_series_days": int(len(mask)), "share_of_rows": float(len(mask) / len(p)),
                                   "by_reason": {"futures_spot_gap_gt_15pct": int((gapr > 0.15).sum()), "multiplier_change": int(p.mult_change.sum())},
                                   "by_class": mask.merge(p[["futuresname", "asset_class"]].drop_duplicates(), on="futuresname").asset_class.value_counts().to_dict()}
    # ---------------- E6 dividends: premium jumps near quarter ends
    q = p[(p.asset_class == "SINGLE_STOCK") & (p.contract_role == "MAIN")].copy()
    q["dprem"] = q.groupby(["futuresname", "contract_id"]).futures_premium_discount.diff()
    dates = np.sort(q.date.unique())
    qe = set()
    for per, g in pd.Series(dates, index=dates).groupby(pd.PeriodIndex(dates, freq="Q")):
        qe |= set(g.index[-3:])
    q["qend"] = q.date.isin(qe)
    big = q.dprem.abs() > q.dprem.abs().quantile(0.99)
    dec = q.date.dt.month == 12
    out["E6_dividends"] = {"share_of_days_in_last3_sessions_of_quarter": float(q.qend.mean()),
                           "share_of_top1pct_premium_jumps_in_last3_sessions_of_quarter": float(q.loc[big, "qend"].mean()),
                           "share_of_top1pct_jumps_in_december_last3": float(q.loc[big, "qend"][dec[big]].mean()) if (big & dec).any() else None,
                           "median_premium_change_on_december_last_session": float(q[q.qend & dec].groupby("date").dprem.median().iloc[-1::-3].median()) if (q.qend & dec).any() else None,
                           "reading": "futures already price expected dividends; the spot drops on the ex-date, so basis/premium jump there. Basis-based factors see these jumps; returns are unaffected because they are futures-only"}
    # ---------------- E7 integer contracts
    e = elig.stack()
    e = e[e]
    keys = set(e.index)
    pe = pm[[ (d, f) in keys for d, f in zip(pm.date, pm.futuresname)]]
    notional = pe.close * pe.contract_multiplier_est
    k_med = max(1, int(np.floor(0.1 * elig.sum(axis=1)[elig.sum(axis=1) > 0].median())))
    res = {}
    for cap in P["integer_contracts"]["capitals_krw"]:
        budget = cap / k_med
        n = budget / notional
        res[str(cap)] = {"per_position_budget_krw": round(budget), "share_positions_rounding_to_zero": float((n < 0.5).mean()),
                         "median_abs_weight_error": float((np.abs(np.round(n) - n) / n.clip(lower=1e-9)).median()),
                         "by_class_share_zero": pe.assign(z=(n < 0.5)).groupby("asset_class").z.mean().round(3).to_dict()}
    out["E7_integer_contracts"] = {"k_per_side_median": k_med, "contract_notional_median_by_class_krw": pe.assign(n=notional).groupby("asset_class").n.median().round(0).to_dict(),
                                   "capitals": res}
    write_json(KR / "kr_exec_audit.json", out)
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str)[:6000])


if __name__ == "__main__":
    main()
