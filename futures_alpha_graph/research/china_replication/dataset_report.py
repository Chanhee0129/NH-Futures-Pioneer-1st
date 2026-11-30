"""China replication — dataset sufficiency, quality, schema mapping and independent-source cross-check (aggregates only).

  python -m futures_alpha_graph.research.china_replication.dataset_report      (after panel.py)

Outputs: reports/china_replication/CHINA_UNIVERSE.csv, CHINA_SCHEMA_MAPPING.csv, CHINA_DATA_QUALITY.csv,
CHINA_CROSS_SECTION_COUNTS.csv, CHINA_SOURCE_CROSSCHECK.csv, artifacts/china_replication/dataset_summary.json
"""
from __future__ import annotations

import glob

import numpy as np
import pandas as pd

from futures_alpha_graph.research.china_replication.panel import A1, INE_VARIETIES, RAW, fees
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json

OUT = ARTIFACTS / "china_replication"
REP = PKG / "reports" / "china_replication"
WIN = {"init": ("2010-01-04", "2017-12-29"), "paper_is": ("2018-01-02", "2023-04-07"), "strict_oos": ("2023-05-04", "2024-10-31"), "post": ("2024-11-01", "2026-11-27")}

SCHEMA = [
    ("futuresname", "futuresname", "variety code + role (e.g. RB, RB_M2)", "derived", "OK"),
    ("date", "date", "exchange trading day (night session belongs to the next trading day, as published by the exchanges)", "exchange", "OK"),
    ("open/high/low/close", "open/high/low/close", "contract OHLC of the selected MAIN/SECOND contract", "SHFE/CZCE/CFFEX/INE official; DCE Sina", "OK (DCE from 2018-09 only)"),
    ("volume", "volume", "contracts, one-sided (pre-2020 two-sided counts halved where detected)", "same", "OK"),
    ("amount", "amount", "exchange-reported traded value in CNY (10k CNY x 1e4)", "CFFEX all; CZCE 2010-08+; SHFE/INE 2022+; DCE none", "PARTIAL"),
    ("amount (estimate)", "amount_est", "volume x settle x multiplier (ESTIMATE, sensitivity only)", "derived", "ESTIMATE"),
    ("return", "return", "same-contract log close-to-close (paper/Wind definition UNKNOWN; Wind pct_chg uses previous settle)", "derived", "ASSUMED"),
    ("spot", "spot_price", "100ppi spot (commodities, 2013+) / CSI index close (index futures)", "akshare.futures_spot_price / Sina index", "PARTIAL"),
    ("basis", "basis", "spot - close of the SAME contract (paper wording 'basis'; sign as in configs/track1_paper40.json G6)", "derived", "PARTIAL"),
    ("futures premium/discount", "futures_premium_discount", "(close - spot) / spot of the same contract", "derived", "PARTIAL"),
    ("settlement price", "settlement_price", "official settle (Sina for DCE)", "exchange / Sina", "OK"),
    ("open interest", "open_interest", "contracts, one-sided", "exchange / Sina", "OK"),
    ("contract multiplier / tick", "contract_multiplier / tick_size", "futures_rule snapshot 2021-01-04 (earliest available) applied to all history", "akshare.futures_rule", "ASSUMED pre-2021"),
    ("expiry", "contract_month", "delivery month from the contract code (exact last trading day not used)", "derived", "OK"),
]


def coverage(p: pd.DataFrame) -> pd.DataFrame:
    a1 = A1.set_index("variety")
    rows = []
    days = pd.DatetimeIndex(sorted(p.date.unique()))
    fee = fees()
    for v in a1.index:
        g = p[p.variety == v]
        main = g[(g.contract_role == "MAIN") & (g.quality_status == "OK")]
        sec = g[(g.contract_role == "SECOND") & (g.quality_status == "OK")]
        lst = pd.Timestamp(a1.loc[v, "listing_date"])
        rec = {"product": a1.loc[v, "product"], "variety": v, "exchange": "INE" if v in INE_VARIETIES else a1.loc[v, "exch"], "asset_class": a1.loc[v, "asset_class"],
               "a1_listing_date": str(lst.date()), "first_date": str(main.date.min().date()) if len(main) else None,
               "last_date": str(main.date.max().date()) if len(main) else None, "main_days": int(len(main)), "second_days": int(len(sec))}
        for k, (a, b) in WIN.items():
            d = days[(days >= max(pd.Timestamp(a), lst)) & (days <= pd.Timestamp(b))]
            rec[f"share_days_{k}"] = float(main.date.isin(d).sum() / len(d)) if len(d) else None
        ok = g[g.quality_status == "OK"]
        rec["spot_share"] = float(ok.spot_price.notna().mean()) if len(ok) else 0
        rec["amount_measured_share"] = float(ok.amount.notna().mean()) if len(ok) else 0
        rec["spot_first_date"] = str(ok[ok.spot_price.notna()].date.min().date()) if ok.spot_price.notna().any() else None
        rec["amount_first_date"] = str(ok[ok.amount.notna()].date.min().date()) if ok.amount.notna().any() else None
        rec["multiplier"] = g.multiplier.iloc[0] if len(g) else None
        rec["tick"] = g.tick.iloc[0] if len(g) else None
        px = main.close.median() if len(main) else np.nan
        if v in fee.index and px == px:
            fr = fee.loc[v, "open_rate"] + fee.loc[v, "open_fee"] / (px * rec["multiplier"])
            rec["fee_bp_per_side_C2"] = round(float(fr * 1e4), 3)
            rec["tick_bp"] = round(float(rec["tick"] / px * 1e4), 3)
            rec["C4_bp_per_side"] = round(rec["fee_bp_per_side_C2"] + rec["tick_bp"], 3)
        rec["data_source"] = ";".join(sorted(g.data_source.dropna().unique()))[:200]
        rec["nh_tradable"] = "NO - research only (China market, not on NH)"
        rows.append(rec)
    return pd.DataFrame(rows)


def quality(c: pd.DataFrame) -> pd.DataFrame:
    c = c.copy()
    c["year"] = c.date.dt.year
    bad_ohlc = (c.high < c.low) | (c.high < c[["open", "close"]].max(axis=1) - 1e-9) | (c.low > c[["open", "close"]].min(axis=1) + 1e-9)
    c["bad_ohlc"] = bad_ohlc & c.traded
    c["zero_vol"] = c.volume.fillna(0) <= 0
    c["close_ne_settle"] = (c.close - c.settle).abs() > 1e-9
    c["dup"] = c.duplicated(["symbol", "date"], keep=False)
    c["jump"] = (np.log(c.close / c.prev_close).abs() > np.log(1 + c.limit_pct.fillna(10) / 100 * 1.5)) & c.traded
    g = c.groupby(["exchange", "year"])
    return pd.DataFrame({"rows": g.size(), "contracts": g.symbol.nunique(), "varieties": g.variety.nunique(), "share_zero_volume": g.zero_vol.mean(),
                         "bad_ohlc_rows": g.bad_ohlc.sum(), "duplicate_rows": g.dup.sum(), "close_ne_settle_share": g.close_ne_settle.mean(),
                         "moves_beyond_1p5x_limit": g.jump.sum(), "turnover_published_share": g.turnover.apply(lambda x: x.notna().mean()),
                         "turnover_ratio_median": g.turnover_ratio.median()}).reset_index()


def counts(p: pd.DataFrame) -> pd.DataFrame:
    ok = p[p.quality_status == "OK"]
    d = ok.groupby("date").agg(series=("futuresname", "nunique"), products=("variety", "nunique"),
                               main=("contract_role", lambda x: int((x == "MAIN").sum())), second=("contract_role", lambda x: int((x == "SECOND").sum())),
                               with_spot=("spot_price", lambda x: int(x.notna().sum())), with_amount=("amount", lambda x: int(x.notna().sum())))
    d["year"] = d.index.year
    y = d.groupby("year").agg(days=("series", "size"), series_median=("series", "median"), series_min=("series", "min"), series_max=("series", "max"),
                              products_median=("products", "median"), with_spot_median=("with_spot", "median"), with_amount_median=("with_amount", "median"))
    return y.reset_index()


def crosscheck(c: pd.DataFrame) -> pd.DataFrame:
    rows = []
    ex = c.set_index(["symbol", "date"])
    for f in glob.glob(str(RAW / "dce_sina" / "xcheck" / "*.csv")):
        sym = f.replace("\\", "/").rsplit("/", 1)[1][:-4]
        try:
            s = pd.read_csv(f)
        except pd.errors.EmptyDataError:
            continue
        if s.empty:
            continue
        s["date"] = pd.to_datetime(s.date)
        s = s.set_index("date")
        if sym not in ex.index.get_level_values(0):
            continue
        e = ex.loc[sym]
        j = s.join(e[["close", "settle", "volume", "open_interest", "open"]], rsuffix="_ex", how="inner")
        if j.empty:
            continue
        rows.append({"contract": sym, "days": len(j), "close_match_share": float(np.isclose(j.close, j.close_ex, rtol=1e-6).mean()),
                     "open_match_share": float(np.isclose(j.open, j.open_ex, rtol=1e-6).mean()),
                     "settle_match_share": float(np.isclose(j.settle, j.settle_ex, rtol=1e-6).mean()),
                     "volume_ratio_median": float((j.volume / j.volume_ex).replace([np.inf, -np.inf], np.nan).median()),
                     "oi_ratio_median": float((j.hold / j.open_interest).replace([np.inf, -np.inf], np.nan).median())})
    return pd.DataFrame(rows)


def main():
    p = pd.read_parquet(OUT / "cn_panel.parquet")
    c = pd.read_parquet(OUT / "cn_contracts.parquet")
    REP.mkdir(parents=True, exist_ok=True)
    cov = coverage(p)
    cov.to_csv(REP / "CHINA_UNIVERSE.csv", index=False, encoding="utf-8")
    pd.DataFrame(SCHEMA, columns=["paper_variable", "panel_field", "definition", "source", "status"]).to_csv(REP / "CHINA_SCHEMA_MAPPING.csv", index=False, encoding="utf-8")
    q = quality(c)
    q.to_csv(REP / "CHINA_DATA_QUALITY.csv", index=False, encoding="utf-8")
    cs = counts(p)
    cs.to_csv(REP / "CHINA_CROSS_SECTION_COUNTS.csv", index=False, encoding="utf-8")
    xc = crosscheck(c)
    xc.to_csv(REP / "CHINA_SOURCE_CROSSCHECK.csv", index=False, encoding="utf-8")
    ok = p[p.quality_status == "OK"]
    summ = {"generated_at": now_kst_iso(), "products_in_table_a1": int(len(A1)), "products_with_data": int(cov.main_days.gt(0).sum()),
            "series_with_data": int(ok.futuresname.nunique()), "observations_ok": int(len(ok)),
            "products_ge80pct_paper_is_days": int((cov.share_days_paper_is >= 0.8).sum()), "products_ge90pct_strict_oos_days": int((cov.share_days_strict_oos >= 0.9).sum()),
            "missing_rates": {k: float(ok[k].isna().mean()) for k in ("open", "high", "low", "close", "volume", "amount", "spot_price", "basis", "open_interest")},
            "spot_and_amount_jointly": float((ok.spot_price.notna() & ok.amount.notna()).mean()),
            "daily_series_median_by_window": {k: float(ok[(ok.date >= a) & (ok.date <= b)].groupby("date").futuresname.nunique().median()) for k, (a, b) in WIN.items()},
            "crosscheck": xc.to_dict(orient="records")}
    write_json(OUT / "dataset_summary.json", summ)
    print({k: v for k, v in summ.items() if k != "crosscheck"})
    print(xc.round(3).to_string())


if __name__ == "__main__":
    main()
