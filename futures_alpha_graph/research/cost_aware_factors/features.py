"""Cost-aware factors — Korean futures feature panel (point in time).

  python -m futures_alpha_graph.research.cost_aware_factors.features

Reuses the KRX panel built in Track 1 (data.go.kr FSC derivative API, 2020-01-03 .. 2026-11-26; raw rows git-ignored,
KOGL type 4) through track1.kr_eval.load(), the corrected per-day cost matrix of the low-cost study
(artifacts/track1_dataset/lowcost/cost_daily.parquet) and the extra free official series of collect_extra.py.
Nothing is downloaded again.

New per-series columns (DSL accessors in cdsl.py)
  dte    calendar days to the contract's last trading day (actual date for expired contracts, exchange rule otherwise)
  term   second-contract close / main close - 1 (calendar spread; NaN when no second contract traded)
  carry  annualised futures premium = prem * 365 / dte (NaN when dte < 5)
  yld    KTB futures implied yield in % (KRX notional bond: 5% coupon, semi-annual, 3/5/10/30 years) - rates only
Global columns (same value in every frame, aligned to the KRX session date, point in time)
  kospi  KOSPI200 index close (spot of the KOSPI200 futures)      vkospi  VKOSPI index close
  usdkrw USD/KRW spot from the USD futures record                  ktb3y / ktb10y  implied yields of the 3Y / 10Y KTB futures
  us3m us2y us10y vix  FRED H.15 / CBOE, US observation t used from KRX date >= t + 2 calendar days
  dxy    FRED broad dollar index (H.10, weekly release), t + 10 calendar days
  bok    Bank of Korea base rate, effective from the decision date
  krwrate market-implied KRW short rate = us3m + 100 * annualised USD-futures premium (covered interest parity)
"""
from __future__ import annotations

import pickle
import time

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso, write_json
from futures_alpha_graph.track1 import kr_eval

OUT = ARTIFACTS / "cost_aware_factors"
RAW = OUT / "raw"
KR = ARTIFACTS / "track1_dataset" / "kr"
CORE = {"EQUITY_INDEX": "A", "RATES": "B", "FX": "C", "SINGLE_STOCK": "D"}
DEDUP = {"미니코스피200": "코스피200"}           # same underlying: research uses the standard contract, execution may use mini
KTB_YEARS = {"3년국채": 3, "5년국채": 5, "10년국채": 10, "30년국채": 30}
LIQ = {"window": 60, "min_obs": 60, "min_median_volume": 100, "min_median_amount_krw": 1e9}


def nth_weekday(y: int, m: int, weekday: int, n: int) -> pd.Timestamp:
    d = pd.Timestamp(y, m, 1)
    first = d + pd.Timedelta(days=(weekday - d.weekday()) % 7)
    return first + pd.Timedelta(weeks=n - 1)


def rule_expiry(cls: str, ym: str) -> pd.Timestamp:
    y, m = int(ym[:4]), int(ym[4:6])
    if cls == "RATES":
        return nth_weekday(y, m, 1, 3)        # 3rd Tuesday
    if cls == "FX":
        return nth_weekday(y, m, 0, 3)        # 3rd Monday
    if cls == "PRECIOUS_METALS":
        return pd.Timestamp(y, m, 1) + pd.offsets.BMonthEnd(0)
    return nth_weekday(y, m, 3, 2)            # 2nd Thursday (index, stock, ETF, VKOSPI approx.)


def ktb_yield(price: np.ndarray, years: int) -> np.ndarray:
    """Bisection on P(y) = sum c/2 (1+y/2)^-i + 100 (1+y/2)^-2n with c = 5 (KRX notional bond)."""
    n = 2 * years
    i = np.arange(1, n + 1)
    lo, hi = np.full(price.shape, -0.02), np.full(price.shape, 0.25)

    def P(y):
        disc = (1 + y[:, None] / 2) ** (-i[None, :])
        return 2.5 * disc.sum(axis=1) + 100 * disc[:, -1]
    ok = np.isfinite(price)
    p = np.where(ok, price, 100.0)
    for _ in range(60):
        mid = (lo + hi) / 2
        too_high = P(mid) > p                 # price above target -> yield too low
        lo = np.where(too_high, mid, lo)
        hi = np.where(too_high, hi, mid)
    return np.where(ok, (lo + hi) / 2 * 100, np.nan)


def fred_series(sid: str, lag_days: int, dates: pd.DatetimeIndex) -> pd.Series:
    f = pd.read_csv(RAW / "fred" / f"{sid}.csv")
    f.columns = ["date", "v"]
    f["date"] = pd.to_datetime(f.date)
    f["v"] = pd.to_numeric(f.v, errors="coerce")
    f = f.dropna().sort_values("date")
    f["usable"] = f.date + pd.Timedelta(days=lag_days)
    left = pd.DataFrame({"d": dates})
    m = pd.merge_asof(left, f[["usable", "v"]].rename(columns={"usable": "d"}), on="d", direction="backward")
    return pd.Series(m.v.to_numpy(), index=dates)


def build():
    t0 = time.time()
    frames, idx, R, Roo, CK, notional, U = kr_eval.load()
    panel = pd.read_parquet(KR / "kr_panel.parquet")
    p = panel[panel.quality_status == "OK"].copy()
    names = sorted(p["product"].unique())
    code = {n: f"K{i:03d}" for i, n in enumerate(names)}
    inv = {v: k for k, v in code.items()}
    cls_of = p.groupby("product").asset_class.first()
    dates = idx.tz_localize(None)
    end = panel.date.max()

    # ---- expiry / dte for MAIN rows
    m = p[p.contract_role == "MAIN"].copy()
    m["expiry"] = [lt if lt < end else rule_expiry(c, ym) for lt, c, ym in zip(m.last_trade_date, m.asset_class, m.expiry_ym)]
    m["dte"] = (m.expiry - m.date).dt.days.clip(lower=0)
    dte = m.pivot_table(index="date", columns="product", values="dte", aggfunc="first").reindex(dates)
    roll = m.pivot_table(index="date", columns="product", values="roll_day", aggfunc="first").reindex(dates).fillna(False).astype(bool)

    # ---- global series
    def main_col(prod, col):
        g = m[m["product"] == prod].set_index("date")[col]
        return g[~g.index.duplicated()].reindex(dates)
    G = pd.DataFrame(index=dates)
    G["kospi"] = main_col("코스피200", "spot_price")
    G["vkospi"] = main_col("변동성지수", "spot_price")
    G["usdkrw"] = main_col("미국달러", "spot_price")
    G["ktb3y"] = ktb_yield(main_col("3년국채", "close").to_numpy(float), 3)
    G["ktb10y"] = ktb_yield(main_col("10년국채", "close").to_numpy(float), 10)
    for sid, name in (("DGS3MO", "us3m"), ("DGS2", "us2y"), ("DGS10", "us10y"), ("VIXCLS", "vix")):
        G[name] = fred_series(sid, 2, dates)
    G["dxy"] = fred_series("DTWEXBGS", 10, dates)
    bok = pd.read_csv(RAW / "bok" / "bok_base_rate.csv", parse_dates=["date"]).sort_values("date")
    G["bok"] = pd.merge_asof(pd.DataFrame({"d": dates}), bok.rename(columns={"date": "d"}), on="d").base_rate_pct.to_numpy()
    usd_prem = main_col("미국달러", "futures_premium_discount")
    usd_dte = dte["미국달러"]
    G["krwrate"] = G.us3m + 100 * (usd_prem * 365 / usd_dte.where(usd_dte >= 5))
    G = G.ffill(limit=5)

    # ---- per-series columns
    for c, f in frames.items():
        if c.endswith("_M2"):
            continue
        prod = inv[c]
        d = f.start_utc.dt.tz_localize(None)
        f["dte"] = dte[prod].reindex(d).to_numpy() if prod in dte else np.nan
        f["term"] = f.close2 / f.close - 1
        f["carry"] = f.prem * 365 / pd.Series(f.dte).where(f.dte >= 5).to_numpy()
        f["yld"] = ktb_yield(f.close.to_numpy(float), KTB_YEARS[prod]) if prod in KTB_YEARS else np.nan
        g = G.reindex(d)
        for col in G.columns:
            f[col] = g[col].to_numpy()

    # ---- costs (corrected low-cost matrix), roll matrix, liquidity eligibility
    cd = pd.read_parquet(ARTIFACTS / "track1_dataset" / "lowcost" / "cost_daily.parquet")
    cd = cd[cd.contract_role == "MAIN"]
    cost = {}
    for k in ("C1", "C2", "C3", "C4", "C5"):
        piv = cd.pivot_table(index="date", columns="product", values=f"cost_{k}_bp", aggfunc="first").reindex(dates)
        piv.columns = [code.get(x) for x in piv.columns]
        piv = piv.loc[:, [x for x in piv.columns if x is not None]]
        cost[k] = piv.reindex(columns=R.columns).set_index(idx) / 1e4
    tick_bp = cd.pivot_table(index="date", columns="product", values="tick_bp", aggfunc="first").reindex(dates)
    tick_bp.columns = [code.get(x) for x in tick_bp.columns]
    roll.columns = [code[x] for x in roll.columns]
    roll = roll.reindex(columns=R.columns, fill_value=False).set_index(idx)
    vol = m.pivot_table(index="date", columns="product", values="volume", aggfunc="first").reindex(dates)
    amt = m.pivot_table(index="date", columns="product", values="amount", aggfunc="first").reindex(dates)
    w = LIQ["window"]
    liq = ((vol.rolling(w, min_periods=LIQ["min_obs"]).median() >= LIQ["min_median_volume"])
           & (amt.rolling(w, min_periods=LIQ["min_obs"]).median() >= LIQ["min_median_amount_krw"]) & vol.notna())
    liq.columns = [code[x] for x in liq.columns]
    liq = liq.reindex(columns=R.columns, fill_value=False).set_index(idx)
    groups = {}
    for cl, g in CORE.items():
        cols = [code[n] for n in names if cls_of[n] == cl and n not in DEDUP and code[n] in R.columns]
        groups[g] = cols
    elig = {g: liq[cols] for g, cols in groups.items()}
    meta = {"code": code, "class": {code[n]: cls_of[n] for n in names}, "groups": groups, "dedup": DEDUP, "liquidity_rule": LIQ}
    data = {"frames": frames, "idx": idx, "R": R, "Roo": Roo, "notional": notional, "cost": cost, "roll": roll,
            "elig": elig, "meta": meta, "globals": G, "tick_bp": tick_bp}
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "features.pkl", "wb") as fh:
        pickle.dump(data, fh, protocol=pickle.HIGHEST_PROTOCOL)
    summ = {"generated_at": now_kst_iso(), "dates": [str(dates[0].date()), str(dates[-1].date())], "sessions": len(dates),
            "series_main": int(sum(1 for c in frames if not c.endswith("_M2"))),
            "group_products": {g: len(c) for g, c in groups.items()},
            "eligible_median_per_day": {g: float(e.sum(axis=1)[e.sum(axis=1) > 0].median()) for g, e in elig.items()},
            "eligible_products_ever": {g: int(e.any().sum()) for g, e in elig.items()},
            "global_coverage": {c: float(G[c].notna().mean()) for c in G.columns},
            "global_last": {c: (None if pd.isna(G[c].iloc[-1]) else float(G[c].iloc[-1])) for c in G.columns},
            "seconds": round(time.time() - t0, 1)}
    write_json(OUT / "features_summary.json", summ)
    print(summ)


if __name__ == "__main__":
    build()
