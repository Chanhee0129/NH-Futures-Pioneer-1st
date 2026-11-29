"""Track 1 (domestic) — build the paper-style KRX futures daily panel from data.go.kr rows.

  python -m futures_alpha_graph.track1.kr_dataset

Rules (written before the panel statistics were looked at; see configs/track1_kr.json):
  * day-session outright rows only (night-session rows, calendar spreads 'SP' and USD FLEX daily-expiry futures are
    kept out of the panel)
  * a contract's last trade date = last date with volume > 0 in or before its expiry month; later rows are STALE
    (the API keeps repeating some expired contracts with frozen values) and are dropped
  * MAIN on date t = the contract with the largest open interest on t-1 (information before t); SECOND = the largest
    open interest on t-1 among contracts expiring after MAIN. Rolls only move forward in expiry.
  * return_t = ln(close_t / close_{t-1}) of the SAME contract; on a roll day the return of the new contract is used
    (its own previous close), never the price gap between two contracts
  * close = last regular-session trade (clpr); settlement = stmPrc; spot = sptPrc (underlying close of the same day,
    same unit as the futures quote); basis = spot - futures; futures_premium_discount = (futures - spot) / spot
  * amount = trPrc (exchange-reported cumulative price x quantity, KRW) -- measured, not volume x close
  * available_at = date 18:00 KST (KRX end-of-day); the data.go.kr API itself publishes D+1 13:00 KST
Outputs (git-ignored data): artifacts/track1_dataset/kr/{kr_contracts.parquet, kr_panel.parquet}
Reports: reports/track1_dataset_audit/KR_* (aggregate statistics only, no raw rows)
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

KR = ARTIFACTS / "track1_dataset" / "kr"
REP = PKG / "reports" / "track1_dataset_audit"
CFG = read_json(PKG / "configs" / "track1_kr.json")

INDEX = {"코스피200", "미니코스피200", "코스닥150", "KRX300", "코스피200 위클리", "코스닥150 위클리"}
RATES_KW = ("국채",)
FX_KW = ("미국달러", "엔", "유로", "위안", "달러")
COMMOD = {"금": "PRECIOUS_METALS", "미니금": "PRECIOUS_METALS", "돈육": "LIVESTOCK"}


def classify(product: str, mult: float | None = None) -> str:
    """Asset class from the product name and the exchange contract multiplier (estimated from trPrc / (volume x close)):
    single-stock futures have a 10-share multiplier, ETF futures 100 units; everything else is named explicitly."""
    p = product.replace(" ", "")
    if "국채" in p or "무위험금리" in p:
        return "RATES"
    if p in ("미국달러", "엔", "유로", "위안"):
        return "FX"
    if p in COMMOD:
        return COMMOD[p]
    if "변동성" in p:
        return "VOLATILITY"
    if mult is not None and np.isfinite(mult):
        if 5 <= mult <= 20:
            return "SINGLE_STOCK"
        if p.startswith("ETF"):
            return "ETF"
        return "EQUITY_INDEX"
    if p.startswith("ETF"):
        return "ETF"
    if p in {x.replace(" ", "") for x in INDEX} or p.startswith("코스피200") or p.startswith("코스닥150") or "KRX" in p:
        return "EQUITY_INDEX"
    return "SINGLE_STOCK"


def load_rows() -> pd.DataFrame:
    d = pd.read_parquet(KR / "kr_futures_all_rows.parquet")
    d = d[(d.session == "DAY") & (~d.is_spread) & d.expiry_ym.notna()].copy()
    d = d[~d["product"].str.contains("플렉스") & d.expiry_ym.str.fullmatch(r"20\d{2}(0[1-9]|1[0-2])")]   # FLEX (daily expiry) out
    d["product"] = d["product"].str.replace(r"\s+", " ", regex=True).str.strip()
    # one underlying = short-code characters 2-3 (old '101' / new 'A01' = KOSPI200); renamed underlyings
    # (e.g. 기아차 -> 기아) keep one series under the latest name
    d["product_id"] = d.srtnCd.str[1:3]
    latest = d.sort_values("date").groupby("product_id")["product"].last()
    d["product_name_raw"] = d["product"]
    d["product"] = d.product_id.map(latest)
    t = d[(d.trqu > 0) & (d.clpr > 0)]
    mult = (t.trPrc / (t.trqu * t.clpr)).groupby(t["product"]).median()
    cls = {pname: classify(pname, mult.get(pname)) for pname in d["product"].unique()}
    d["asset_class"] = d["product"].map(cls)
    d["exp_period"] = pd.PeriodIndex(pd.to_datetime(d.expiry_ym, format="%Y%m"), freq="M")
    return d


def contract_table(d: pd.DataFrame) -> pd.DataFrame:
    traded = d[d.trqu > 0]
    last = traded[traded.date.dt.to_period("M") <= traded.exp_period].groupby("srtnCd").date.max()
    g = d.groupby("srtnCd")
    ct = pd.DataFrame({"product": g["product"].first(), "asset_class": g["asset_class"].first(), "expiry_ym": g.expiry_ym.first(),
                       "first_row": g.date.min(), "last_row": g.date.max(), "last_trade": last, "rows": g.size(),
                       "traded_days": traded.groupby("srtnCd").size()})
    ct["traded_days"] = ct.traded_days.fillna(0).astype(int)
    ct["stale_rows_after_last_trade"] = (d.merge(ct[["last_trade"]], left_on="srtnCd", right_index=True)
                                         .pipe(lambda x: x[x.date > x.last_trade]).groupby("srtnCd").size()).reindex(ct.index).fillna(0).astype(int)
    # multiplier estimated from exchange-reported value / (quantity x close) on traded days
    t = traded[(traded.clpr > 0)]
    mult = (t.trPrc / (t.trqu * t.clpr)).groupby(t["product"]).median()
    ct["multiplier_est"] = ct["product"].map(mult)
    return ct


def select_roles(d: pd.DataFrame, ct: pd.DataFrame) -> pd.DataFrame:
    d = d.merge(ct[["last_trade"]], left_on="srtnCd", right_index=True, how="left")
    d = d[d.last_trade.notna() & (d.date <= d.last_trade)].copy()           # drop stale and never-traded contracts
    out = []
    for prod, g in d.groupby("product"):
        dates = np.sort(g.date.unique())
        oi = g.pivot_table(index="date", columns="srtnCd", values="opnint", aggfunc="first").reindex(dates)
        exp = g.groupby("srtnCd").exp_period.first()
        lt = g.groupby("srtnCd").last_trade.first()
        oi_prev = oi.shift(1)
        main_prev = None
        for i, t in enumerate(dates):
            if i == 0:
                continue
            alive = [c for c in oi.columns if pd.notna(oi.loc[t, c]) and lt[c] >= t]   # contract still trades on t
            if not alive:
                continue
            cand = oi_prev.loc[t, alive].dropna()
            if main_prev is not None:
                cand = cand[[c for c in cand.index if exp[c] >= exp[main_prev]]]        # never roll backwards
            if cand.empty:
                continue
            m = cand.idxmax()
            sec = cand[[c for c in cand.index if exp[c] > exp[m]]]
            s = sec.idxmax() if not sec.empty and sec.max() > 0 else None
            out.append({"product": prod, "date": t, "MAIN": m, "SECOND": s})
            main_prev = m
    return pd.DataFrame(out)


def build_panel(d: pd.DataFrame, roles: pd.DataFrame, ct: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for role in ("MAIN", "SECOND"):
        r = roles[["product", "date", role]].dropna().rename(columns={role: "srtnCd"})
        r["contract_role"] = role
        rows.append(r)
    r = pd.concat(rows, ignore_index=True)
    p = r.merge(d, on=["product", "date", "srtnCd"], how="left")
    pc = d.sort_values(["srtnCd", "date"]).copy()
    pc["prev_close"] = pc.groupby("srtnCd").clpr.transform(lambda s: s.where(s > 0).ffill().shift(1))
    p = p.merge(pc[["srtnCd", "date", "prev_close"]], on=["srtnCd", "date"], how="left")
    close = p.clpr.where(p.clpr > 0)
    panel = pd.DataFrame({
        "futuresname": p["product"] + ":" + p.contract_role, "product": p["product"], "date": p.date,
        "open": p.mkp.where(p.mkp > 0), "high": p.hipr.where(p.hipr > 0), "low": p.lopr.where(p.lopr > 0), "close": close,
        "volume": p.trqu, "amount": p.trPrc, "spot_price": p.sptPrc.where(p.sptPrc > 0),
        "settlement_price": p.stmPrc.where(p.stmPrc > 0), "open_interest": p.opnint,
        "contract_id": p.srtnCd, "isin": p.isinCd, "contract_role": p.contract_role, "expiry_ym": p.expiry_ym,
        "last_trade_date": p.srtnCd.map(ct.last_trade), "asset_class": p.asset_class,
        "contract_multiplier_est": p["product"].map(ct.groupby("product").multiplier_est.first()),
        "business_date": p.date, "available_at": (p.date + pd.Timedelta(hours=18)).dt.tz_localize("Asia/Seoul"),
        "data_source": "data.go.kr FSC GetDerivativeProductInfoService_V2 (KRX)"})
    panel["return"] = np.log(panel.close / p.prev_close.where(p.prev_close > 0))
    panel["basis"] = panel.spot_price - panel.close
    panel["futures_premium_discount"] = (panel.close - panel.spot_price) / panel.spot_price
    ok = panel.close.notna() & (panel.volume > 0)
    ok &= panel.low.isna() | ((panel.low <= panel[["open", "close"]].min(axis=1) + 1e-9) & (panel.high >= panel[["open", "close"]].max(axis=1) - 1e-9))
    panel["quality_status"] = np.where(ok, "OK", np.where(panel.volume.fillna(0) <= 0, "NO_TRADE", "BAD_OHLC_OR_PRICE"))
    panel["roll_day"] = panel.sort_values("date").groupby("futuresname").contract_id.transform(lambda s: s.ne(s.shift()) & s.shift().notna())
    return panel.sort_values(["futuresname", "date"]).reset_index(drop=True)


def pit_counts(panel: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Effective series per day under the Phase 1 point-in-time rules (configs/track1_dataset.json):
    valid today, 60-session median volume (information < t) >= 100, >= 60 prior valid sessions."""
    v = panel.assign(valid=panel.quality_status == "OK")
    V = v.pivot_table(index="date", columns="futuresname", values="valid", aggfunc="first").astype(float).fillna(0).astype(bool)
    vol = v.assign(x=v.volume.where(v.valid)).pivot_table(index="date", columns="futuresname", values="x", aggfunc="first").reindex(V.index)
    med = vol.rolling(60, min_periods=40).median().shift(1)
    nprior = V.astype(int).cumsum().shift(1).fillna(0)
    elig = V & (med >= CFG["pit"]["min_median_volume_60"]) & (nprior >= CFG["pit"]["min_prior_sessions"])
    cls = panel.groupby("futuresname").asset_class.first()
    role = panel.groupby("futuresname").contract_role.first()
    out = pd.DataFrame({"n_series": elig.sum(axis=1),
                        "n_main": elig[[c for c in elig.columns if role[c] == "MAIN"]].sum(axis=1),
                        "n_second": elig[[c for c in elig.columns if role[c] == "SECOND"]].sum(axis=1),
                        "n_products_main_and_second": pd.DataFrame({p: elig.get(f"{p}:MAIN", False) & elig.get(f"{p}:SECOND", False)
                                                                     for p in panel["product"].unique()}).sum(axis=1),
                        "n_main_non_stock": elig[[c for c in elig.columns if role[c] == "MAIN" and cls[c] != "SINGLE_STOCK"]].sum(axis=1)})
    ever = elig.any()
    return out, {"series_ever_eligible": int(ever.sum()), "series_nominal": int(elig.shape[1]),
                 "main_ever_eligible": int(sum(ever[c] for c in ever.index if role[c] == "MAIN")),
                 "second_ever_eligible": int(sum(ever[c] for c in ever.index if role[c] == "SECOND")),
                 "elig_mask": elig}


def main():
    t0 = pd.Timestamp.now()
    d = load_rows()
    ct = contract_table(d)
    roles = select_roles(d, ct)
    panel = build_panel(d, roles, ct)
    KR.mkdir(parents=True, exist_ok=True)
    ct.reset_index().to_parquet(KR / "kr_contracts.parquet", index=False)
    panel.to_parquet(KR / "kr_panel.parquet", index=False)
    counts, cmeta = pit_counts(panel)
    elig = cmeta.pop("elig_mask")
    elig.to_parquet(KR / "kr_pit_eligibility.parquet")
    counts.to_csv(REP / "KR_DAILY_CROSS_SECTION_COUNTS.csv", encoding="utf-8")
    yearly = counts.groupby(counts.index.year).median().round(1)
    yearly.to_csv(REP / "KR_CROSS_SECTION_BY_YEAR.csv", encoding="utf-8")
    ok = panel[panel.quality_status == "OK"]
    summary = {
        "generated_at": now_kst_iso(), "source": "data.go.kr FSC derivative price API (KRX), KOGL type 4",
        "first_date": str(panel.date.min().date()), "last_date": str(panel.date.max().date()),
        "years": round((panel.date.max() - panel.date.min()).days / 365.25, 2),
        "products_nominal": int(panel["product"].nunique()), "contracts_used": int(panel.contract_id.nunique()),
        "contracts_in_api": int(len(ct)), "stale_rows_dropped": int(ct.stale_rows_after_last_trade.sum()),
        "products_by_class": panel.groupby("asset_class")["product"].nunique().to_dict(),
        **cmeta,
        "median_daily_series_eligible": float(counts.n_series[counts.n_series > 0].median()),
        "median_daily_main_eligible": float(counts.n_main[counts.n_main > 0].median()),
        "median_daily_second_eligible": float(counts.n_second[counts.n_second > 0].median()),
        "median_daily_products_with_main_and_second": float(counts.n_products_main_and_second[counts.n_products_main_and_second > 0].median()),
        "median_daily_main_non_stock": float(counts.n_main_non_stock[counts.n_main_non_stock > 0].median()),
        "coverage_ok_rows": {"spot_price": float(ok.spot_price.notna().mean()), "amount_gt0": float((ok.amount > 0).mean()),
                             "open_interest": float(ok.open_interest.notna().mean()), "settlement": float(ok.settlement_price.notna().mean()),
                             "ohlc": float(ok[["open", "high", "low"]].notna().all(axis=1).mean())},
        "roll_days": int(panel.roll_day.sum()), "rows_ok": int(len(ok)), "rows_total": int(len(panel)),
        "runtime_s": (pd.Timestamp.now() - t0).total_seconds(), "llm_calls": 0, "nh_calls": 0}
    write_json(KR / "kr_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, default=str, indent=1))


if __name__ == "__main__":
    main()
