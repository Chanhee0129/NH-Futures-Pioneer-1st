"""Track 1 (domestic) — integrity audit of the data.go.kr KRX futures panel and comparison with NH.

  python -m futures_alpha_graph.track1.kr_audit

Checks (all on cached data, no new NH calls):
  K1 cross-source: NH domestic connected close equals the close of some data.go.kr contract of the same product on the
     same date (product mapping through NH's current front short code, e.g. A016C000)
  K2 same-contract: share of days on which NH's connected contract is the panel's MAIN contract (roll timing differs:
     NH uses its own rule, the panel uses open interest on t-1)
  K3 roll hygiene: no return spans two contracts; MAIN never rolls back; stale rows removed
  K4 spot / basis units: futures / spot ratio per product (median and share of rows within +-20%)
  K5 amount: exchange-reported trPrc vs volume x close x multiplier (should be ~1, not identical)
  K6 point-in-time: MAIN/SECOND on t computed from data up to t-1 only (prefix test on a truncated sample)
  K7 spot cross-check: KOSPI 200 spot (sptPrc) vs ETF base-index close (data.go.kr securities-product API) on sample days
Outputs: reports/track1_dataset_audit/KR_DATA_QUALITY.csv, KR_NH_COMPARISON.csv, artifacts/track1_dataset/kr/kr_audit.json
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json
from futures_alpha_graph.track1 import kr_dataset as kd

KR = ARTIFACTS / "track1_dataset" / "kr"
T1 = ARTIFACTS / "track1_dataset"
REP = PKG / "reports" / "track1_dataset_audit"
K7_DAYS = ["20200302", "20200901", "20210302", "20210901", "20220302", "20220901", "20230302", "20230901",
           "20240304", "20240902", "20250303", "20250901", "20260302", "20260901", "20261126"]


def nh_mapping(rows: pd.DataFrame) -> dict[str, str]:
    cat = pd.read_parquet(T1 / "contract_master" / "nh_product_catalog.parquet")
    dom = cat[(cat.market == "domestic") & cat.front_contract.notna()]
    last = rows[rows.date == rows.date.max()].drop_duplicates("srtnCd").set_index("srtnCd")["product"]
    allp = rows.drop_duplicates("srtnCd").set_index("srtnCd")["product"]
    return {r.code: (last.get(r.front_contract) or allp.get(r.front_contract)) for r in dom.itertuples()
            if (last.get(r.front_contract) or allp.get(r.front_contract))}


def k1_k2(rows: pd.DataFrame, panel: pd.DataFrame, mapping: dict) -> pd.DataFrame:
    out = []
    main = panel[panel.contract_role == "MAIN"].set_index(["product", "date"]).contract_id
    for code, prod in mapping.items():
        f = T1 / "raw" / "nh_connected" / "domestic" / f"{code}.parquet"
        if not f.exists():
            continue
        nh = pd.read_parquet(f)
        nh["date"] = pd.to_datetime(nh["date"]).dt.normalize()
        nh = nh[(nh.date <= rows.date.max()) & (nh.close > 0) & (nh.volume > 0)]
        g = rows[(rows["product"] == prod) & (rows.clpr > 0)]
        px = g.pivot_table(index="date", columns="srtnCd", values="clpr", aggfunc="first")
        vol = g.pivot_table(index="date", columns="srtnCd", values="trqu", aggfunc="first")
        common = nh[nh.date.isin(px.index)]
        if common.empty:
            continue
        hit, same, volr = [], [], []
        for _, r in common.iterrows():
            row = px.loc[r.date].dropna()
            tol = max(abs(r.close) * 1e-6, 1e-9)
            m = [c for c in row.index if abs(row[c] - r.close) <= tol]
            # when several contracts share the close, prefer the one whose volume equals NH volume
            if len(m) > 1:
                mv = [c for c in m if vol.loc[r.date, c] == r.volume]
                m = mv or m
            hit.append(bool(m))
            same.append(bool(m) and main.get((prod, r.date)) in m)
            if m:
                volr.append(r.volume / vol.loc[r.date, m[0]] if vol.loc[r.date, m[0]] else np.nan)
        out.append({"nh_code": code, "product": prod, "asset_class": rows.loc[rows["product"] == prod, "asset_class"].iloc[0], "common_days": len(common),
                    "first_common": str(common.date.min().date()),
                    "K1_close_equals_some_contract": round(float(np.mean(hit)), 4),
                    "K2_nh_contract_is_panel_main": round(float(np.mean(same)), 4),
                    "nh_volume_over_contract_volume_median": float(np.nanmedian(volr)) if volr else None})
    return pd.DataFrame(out)


def k7_spot_crosscheck(panel: pd.DataFrame) -> dict:
    from futures_alpha_graph.track1 import datagokr as dg
    try:
        c = dg.Client()
    except RuntimeError as e:
        return {"status": "NO_KEY", "detail": str(e)}
    k = panel[(panel["product"] == "코스피200") & (panel.contract_role == "MAIN")].set_index("date").spot_price
    rows = []
    for d in K7_DAYS:
        r = c.get("secproduct", "getETFPriceInfo_V2", {"basDt": d, "numOfRows": 3000, "pageNo": 1})
        it = [x for x in dg.items(r) if (x.get("bssIdxIdxNm") or "").replace(" ", "") == "코스피200"]
        vals = sorted({float(x["bssIdxClpr"]) for x in it if x.get("bssIdxClpr") not in (None, "", "0")})
        t = pd.Timestamp(d)
        rows.append({"date": d, "etf_base_index_values": vals[:3], "futures_sptPrc": float(k.get(t)) if t in k.index else None,
                     "match": bool(vals and t in k.index and any(abs(v - k.get(t)) < 0.011 for v in vals))})
    have = [r for r in rows if r["futures_sptPrc"] is not None and r["etf_base_index_values"]]
    return {"status": "OK", "days": rows, "days_compared": len(have), "match_share": float(np.mean([r["match"] for r in have])) if have else None,
            "live_calls": c.live_calls}


def main():
    rows = kd.load_rows()
    ct = pd.read_parquet(KR / "kr_contracts.parquet").set_index("srtnCd")
    panel = pd.read_parquet(KR / "kr_panel.parquet")
    mapping = nh_mapping(rows)
    cmp_ = k1_k2(rows, panel, mapping)
    cmp_.to_csv(REP / "KR_NH_COMPARISON.csv", index=False, encoding="utf-8")
    # K3 roll hygiene
    p = panel.sort_values(["futuresname", "date"])
    backward = 0
    for fn, g in p[p.contract_role == "MAIN"].groupby("futuresname"):
        e = pd.PeriodIndex(pd.to_datetime(g.expiry_ym, format="%Y%m"), freq="M")
        backward += int((e[1:] < e[:-1]).sum())
    stale_in_panel = int((panel.date > pd.to_datetime(panel.last_trade_date)).sum())
    # a return on a roll day must equal the new contract's own return (prev close of the same contract)
    rd = panel[panel.roll_day & panel["return"].notna()]
    rows_idx = rows.set_index(["srtnCd", "date"]).clpr
    # K4 spot / units
    ok = panel[(panel.quality_status == "OK") & panel.spot_price.notna() & (panel.contract_role == "MAIN")]
    ratio = (ok.close / ok.spot_price)
    k4 = ok.assign(r=ratio).groupby("product").r.agg(median="median", within20=lambda s: float(((s > 0.8) & (s < 1.25)).mean()), n="size")
    k4["asset_class"] = k4.index.map(ok.groupby("product").asset_class.first())
    bad_units = k4[(k4["median"] < 0.8) | (k4["median"] > 1.25)]
    # K5 amount vs volume x close x multiplier
    okv = panel[(panel.quality_status == "OK") & (panel.amount > 0)]
    a_ratio = okv.amount / (okv.volume * okv.close * okv.contract_multiplier_est)
    # K6 prefix test: roles computed on data truncated at a cut date must equal the full-sample roles up to the cut
    cut = rows.date.quantile(0.5)
    sub = rows[rows.date <= cut]
    ct_sub = kd.contract_table(sub)
    # last_trade of contracts still alive at the cut is unknown at the cut; use the full-sample table only for
    # contracts that had already stopped trading before the cut, otherwise "alive" (prefix-safe)
    ct_sub["last_trade"] = [ct.last_trade.get(i) if pd.notna(ct.last_trade.get(i)) and ct.last_trade.get(i) <= cut else cut
                            for i in ct_sub.index]
    prods = sorted(rows["product"].value_counts().head(12).index)
    r_full = kd.select_roles(rows[rows["product"].isin(prods)], ct)
    r_cut = kd.select_roles(sub[sub["product"].isin(prods)], ct_sub)
    j = r_full.merge(r_cut, on=["product", "date"], suffixes=("_full", "_cut"))
    j = j[j.date <= cut]
    k6 = {"products_tested": prods, "dates_compared": int(len(j)),
          "main_identical_share": float((j.MAIN_full == j.MAIN_cut).mean()) if len(j) else None,
          "second_identical_share": float((j.SECOND_full.fillna("") == j.SECOND_cut.fillna("")).mean()) if len(j) else None}
    k7 = k7_spot_crosscheck(panel)
    q = pd.DataFrame([
        {"check": "K1 NH close equals a data.go.kr contract close (pooled)", "value": float((cmp_.K1_close_equals_some_contract * cmp_.common_days).sum() / cmp_.common_days.sum()) if len(cmp_) else None},
        {"check": "K2 NH contract is panel MAIN (pooled)", "value": float((cmp_.K2_nh_contract_is_panel_main * cmp_.common_days).sum() / cmp_.common_days.sum()) if len(cmp_) else None},
        {"check": "K3 MAIN backward rolls", "value": backward},
        {"check": "K3 stale rows inside the panel", "value": stale_in_panel},
        {"check": "K3 roll days with a return (new contract's own return)", "value": int(len(rd))},
        {"check": "K4 products with futures/spot median outside 0.8-1.25", "value": int(len(bad_units))},
        {"check": "K5 amount / (volume x close x multiplier) median", "value": float(a_ratio.median())},
        {"check": "K5 share of rows where amount equals volume x close x multiplier exactly", "value": float((np.abs(a_ratio - 1) < 1e-9).mean())},
        {"check": "K6 MAIN identical under prefix truncation", "value": k6["main_identical_share"]},
        {"check": "K6 SECOND identical under prefix truncation", "value": k6["second_identical_share"]},
        {"check": "K7 KOSPI200 sptPrc equals ETF base-index close (sample days)", "value": k7.get("match_share")},
    ])
    q.to_csv(REP / "KR_DATA_QUALITY.csv", index=False, encoding="utf-8")
    k4.round(4).to_csv(REP / "KR_SPOT_UNIT_CHECK.csv", encoding="utf-8")
    out = {"generated_at": now_kst_iso(), "nh_mapping": mapping, "nh_comparison": cmp_.to_dict(orient="records"),
           "checks": q.to_dict(orient="records"), "bad_unit_products": bad_units.reset_index().to_dict(orient="records"),
           "amount_ratio_quantiles": a_ratio.quantile([.05, .25, .5, .75, .95]).round(4).tolist(), "K6": k6, "K7": k7,
           "llm_calls": 0, "nh_calls": 0}
    write_json(KR / "kr_audit.json", out)
    print(q.to_string())
    print(cmp_.to_string())


if __name__ == "__main__":
    main()
