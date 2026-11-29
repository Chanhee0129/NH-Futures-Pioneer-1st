"""Track 1 Phases 4-6 — build the Track 1 pilot dataset from NH connected series (+ free spot), with point-in-time
membership, regime detection, family de-duplication, cross-section counts and lookback coverage.

  python -m futures_alpha_graph.track1.dataset

Inputs : artifacts/track1_dataset/raw/nh_connected/*, raw/external/fred/*, configs/track1_dataset.json
Outputs: artifacts/track1_dataset/{contract_master,continuous,spot,panel,quality,manifests}/...  (data files git-ignored)
         reports/track1_dataset_audit/{DAILY_CROSS_SECTION_COUNTS.csv, LOOKBACK_COVERAGE.csv, ...}
No LLM calls, no NH calls (reads the cached collection only).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, PKG, now_kst_iso, read_json

T1 = ARTIFACTS / "track1_dataset"
RAWC = T1 / "raw" / "nh_connected"
FRED_DIR = T1 / "raw" / "external" / "fred"
REP = PKG / "reports" / "track1_dataset_audit"
CFG = read_json(CONFIGS / "track1_dataset.json")
CLOSE_ONLY_START = pd.Timestamp("2011-01-03")
DATA_CUTOFF = pd.Timestamp("2026-11-27")    # last completed session at collection time (2026-11-29 KST); later rows are in-progress sessions

KR_FAMILY = {"KOSPI": "KOSPI200", "MKOSPI": "KOSPI200", "XI3": "KOSPI200", "KOSDAQ150": "KOSDAQ", "KOSDAQGL": "KOSDAQ",
             "USD": "USDKRW", "EUR": "EURKRW", "JPY": "JPYKRW", "CNH": "CNHKRW"}
OV_FAMILY_FIX = {"KRWUSD": "USDKRW"}          # CME KRW/USD and KRX USD/KRW are the same economic exposure
CLASS_MAP = {"ENERGY": "에너지", "PRECIOUS_METALS": "귀금속", "INDUSTRIAL_METALS": "산업금속", "AGRICULTURE": "농산물",
             "LIVESTOCK": "축산물", "EQUITY_INDEX": "주가지수", "SINGLE_STOCK": "개별주식", "RATES": "국채·금리", "FX": "외환",
             "VOLATILITY": "기타", "OTHER": "기타"}
# family -> (FRED series, transform, meaning). transform: "x" as-is, "inv" = 1/x. Price scale is estimated, not assumed.
SPOT = {"WTI": ("DCOILWTICO", "x", "EIA WTI Cushing spot"), "NATGAS": ("DHHNGSP", "x", "EIA Henry Hub spot"),
        "BRENT": ("DCOILBRENTEU", "x", "EIA Brent spot"), "EUR": ("DEXUSEU", "x", "H.10 USD per EUR"),
        "JPY": ("DEXJPUS", "inv", "H.10 1 / (JPY per USD)"), "AUD": ("DEXUSAL", "x", "H.10 USD per AUD"),
        "CAD": ("DEXCAUS", "inv", "H.10 1 / (CAD per USD)"), "GBP": ("DEXUSUK", "x", "H.10 USD per GBP"),
        "CHF": ("DEXSZUS", "inv", "H.10 1 / (CHF per USD)"), "NZD": ("DEXUSNZ", "x", "H.10 USD per NZD"),
        "MXN": ("DEXMXUS", "inv", "H.10 1 / (MXN per USD)"), "USDKRW": ("DEXKOUS", "x", "H.10 KRW per USD"),
        "NASDAQ100": ("NASDAQ100", "x", "NASDAQ-100 index level (FRED)"), "SP500": ("SP500", "x", "S&P 500 index level (FRED, ~10y window)")}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def fred_series(sid: str) -> pd.Series:
    f = FRED_DIR / f"{sid}.csv"
    if not f.exists():
        import requests
        import urllib3.util.connection as uc
        uc.HAS_IPV6 = False
        r = requests.get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}", timeout=60)
        if r.status_code != 200:
            return pd.Series(dtype=float)
        FRED_DIR.mkdir(parents=True, exist_ok=True)
        f.write_text(r.text, encoding="utf-8")
    d = pd.read_csv(f)
    d.columns = ["date", "v"]
    return pd.Series(pd.to_numeric(d["v"], errors="coerce").to_numpy(), index=pd.to_datetime(d["date"])).dropna()


# ----------------------------------------------------------------------------------------------- catalog
def catalog() -> pd.DataFrame:
    prods = {(p["market"], p["code"]): p for p in read_json(ARTIFACTS / "universe" / "products.json")}
    st = {s["code"]: s for s in read_json(ARTIFACTS / "universe" / "audit" / "universe_status.json")["products"]}
    log = {(r["market"], r["code"]): r for r in read_json(RAWC / "collect_log.json")["results"] if r["variant"] == "base"}
    rows = []
    for (mk, code), p in prods.items():
        s = st.get(code, {}) if mk == "overseas" or code in st else {}
        cls = p["asset_class"]
        if cls == "SINGLE_STOCK":
            fam = f"STK:{mk}:{code}"
        elif mk == "domestic":
            fam = KR_FAMILY.get(code, f"KR:{code}")
        else:
            fam = OV_FAMILY_FIX.get(s.get("exposure_family") or code, s.get("exposure_family") or code)
        lg = log.get((mk, code), {})
        rows.append({"market": mk, "code": code, "name": p.get("name"), "exchange": p.get("exchange"),
                     "asset_class": cls, "asset_class_ko": CLASS_MAP.get(cls, "기타"), "underlying_id": fam,
                     "currency": p.get("currency"), "multiplier": p.get("multiplier_quote") or p.get("multiplier"),
                     "tick_size": p.get("tick_size_quote") or p.get("tick_size"), "tick_value": p.get("tick_value_quote") or p.get("tick_value"),
                     "price_adj_master": p.get("price_adj"), "front_contract": p.get("front_contract"),
                     "nh_connected_status": lg.get("status", "NOT_REQUESTED"), "nh_connected_rows": lg.get("rows", 0),
                     "nh_first": lg.get("first"), "nh_last": lg.get("last"), "nh_error": lg.get("error"),
                     "orderable_qty_read": bool(s.get("orderable_ok")) if s else None,
                     "status_level": s.get("status") if s else None})
    df = pd.DataFrame(rows)
    # size class inside a family by contract notional (multiplier x last close), largest = STANDARD
    df["size_class"] = "STANDARD"
    for fam, g in df[df.asset_class != "SINGLE_STOCK"].groupby("underlying_id"):
        if len(g) < 2:
            continue
        notion = {}
        for i, r in g.iterrows():
            f = RAWC / r["market"] / f"{r['code']}.parquet"
            if f.exists():
                c = pd.read_parquet(f)["close"].dropna()
                notion[i] = (r["multiplier"] or np.nan) * (c.iloc[-1] if len(c) else np.nan)
        if notion:
            mx = np.nanmax(list(notion.values()))
            for i, v in notion.items():
                ratio = mx / v if v and np.isfinite(v) and v > 0 else np.nan
                df.loc[i, "size_class"] = "STANDARD" if ratio < 1.5 else ("MINI" if ratio < 6 else "MICRO") if np.isfinite(ratio) else "UNKNOWN"
    return df


# ----------------------------------------------------------------------------------------------- regimes
def regimes(df: pd.DataFrame) -> dict:
    d = df.set_index("date")
    deg = ((d["open"] == d["high"]) | (d["open"] == d["low"])).astype(float)
    roll = deg.rolling(40, min_periods=20).mean()
    ok = (roll < 0.3)
    later = ok[::-1].cummin()[::-1]
    ohlc_from = later[later].index[0] if later.any() else None
    outside = ((d["close"] > d["high"] + 1e-12) | (d["close"] < d["low"] - 1e-12))
    return {"ohlc_valid_from": None if ohlc_from is None else str(ohlc_from.date()),
            "degenerate_share_before": float(deg[:ohlc_from].mean()) if ohlc_from is not None else float(deg.mean()),
            "close_outside_hl_before": float(outside[:ohlc_from].mean()) if ohlc_from is not None else float(outside.mean()),
            "close_outside_hl_after": float(outside[ohlc_from:].mean()) if ohlc_from is not None else None}


def spot_check(code: str, fam: str, close: pd.Series) -> dict:
    if fam not in SPOT:
        return {"spot_series": None}
    sid, tr, meaning = SPOT[fam]
    s = fred_series(sid)
    if s.empty:
        return {"spot_series": sid, "spot_status": "UNAVAILABLE"}
    s = 1 / s if tr == "inv" else s
    j = pd.concat([close, s], axis=1, join="inner").dropna()
    j.columns = ["f", "s"]
    j = j[(j.s > 0) & (j.f > 0)]
    if len(j) < 200:
        return {"spot_series": sid, "spot_status": "TOO_FEW_OVERLAP", "n_overlap": int(len(j))}
    # orientation and scale are estimated from 2015+ data: futures may be quoted against spot or its inverse
    best = None
    for orient, rr in (("same", j.f / j.s), ("inverse", j.f * j.s)):
        med = rr["2015":].median() if len(rr["2015":]) else rr.median()
        if not np.isfinite(med) or med <= 0:
            continue
        err = abs(np.log10(med) - np.round(np.log10(med)))
        if best is None or err < best[0]:
            best = (err, orient, rr, float(10 ** np.round(np.log10(med))))
    _, orient, ratio, scale = best
    yr = (ratio / scale).groupby(ratio.index.year).median()
    good = (yr - 1).abs() < 0.05
    later = good[::-1].cummin()[::-1]
    trusted = int(later[later].index[0]) if later.any() else None
    return {"spot_series": sid, "spot_meaning": meaning, "spot_status": "OK", "n_overlap": int(len(j)),
            "price_scale_vs_spot": scale, "spot_orientation": orient, "close_raw_from_year": trusted,
            "ratio_by_year": {int(k): round(float(v), 4) for k, v in yr.items()}}


# ----------------------------------------------------------------------------------------------- panel
def product_frame(mk: str, code: str, fam: str, cat_row: dict, reg: dict, fx: dict) -> pd.DataFrame:
    d = pd.read_parquet(RAWC / mk / f"{code}.parquet").sort_values("date").reset_index(drop=True)
    d = d[d["date"] <= DATA_CUTOFF].reset_index(drop=True)
    d["futuresname"] = code
    d["underlying_id"] = fam
    d["contract_role"] = "LEADING_NH_CONNECTED"
    d["contract_id"] = None                              # NH connected rows do not name the underlying contract
    d["market"], d["exchange"], d["asset_class"] = mk, cat_row["exchange"], cat_row["asset_class"]
    d["currency"], d["contract_multiplier"] = cat_row["currency"], cat_row["multiplier"]
    d["tick_size"], d["tick_value"] = cat_row["tick_size"], cat_row["tick_value"]
    d["business_date"] = d["date"]
    d["available_at"] = (d["date"] + pd.Timedelta(days=1, hours=8)) if mk == "overseas" else (d["date"] + pd.Timedelta(hours=16))
    lr = np.log(d["close"] / d["close"].shift())
    bad = lr.abs() > 1.0
    bad_next = bad.shift(-1, fill_value=False) & bad          # a single spike creates two huge moves; drop the spike row
    d["quality_status"] = "OK"
    d.loc[bad_next, "quality_status"] = "BAD_PRINT"
    d.loc[d["close"] <= 0, "quality_status"] = "NON_POSITIVE_PRICE"
    stale = (d["volume"].fillna(0) <= 0) & (d["close"] == d["close"].shift())
    d.loc[stale & (d["quality_status"] == "OK"), "quality_status"] = "STALE_CARRY"      # no trade, price carried forward
    d.loc[d["quality_status"] != "OK", ["open", "high", "low", "close"]] = np.nan
    ohlc_from = pd.Timestamp(reg["ohlc_valid_from"]) if reg.get("ohlc_valid_from") else None
    d["ohlc_regime"] = "FULL" if ohlc_from is None else np.where(d["date"] >= ohlc_from, "FULL", "DEGENERATE_OHLC")
    if ohlc_from is None and mk == "overseas":
        d["ohlc_regime"] = "DEGENERATE_OHLC"
    d["close_regime"] = np.where(d["date"] >= CLOSE_ONLY_START, "RAW_SETTLEMENT", "DISTORTED_LEGACY")
    d["return"] = d["close"] / d["close"].groupby(d["close"].notna().cumsum()).transform("first").shift() - 1
    d["return"] = d["close"].pct_change(fill_method=None)
    d["roll_contaminated"] = "UNKNOWN"                   # contract identity per row is not provided by NH
    cur = cat_row["currency"] or "USD"
    fxs = fx.get(cur)
    d["usd_rate"] = 1.0 if cur in ("USD", None) else (fxs.reindex(d["date"]).ffill().to_numpy() if fxs is not None else np.nan)
    d["notional_usd_proxy"] = d["close"] * (cat_row["multiplier"] or np.nan) * d["usd_rate"]
    d["amount"] = np.nan                                 # UNAVAILABLE in NH daily (no traded-value field)
    d["amount_proxy"] = d["volume"] * d["notional_usd_proxy"]
    if "open_interest" not in d:
        d["open_interest"] = np.nan
    d["settlement_price"] = d["close"] if mk == "overseas" else np.nan   # overseas close == official settlement (verified vs Massive)
    d["data_source"] = f"NH REST chart-daily cidx_yn=1 ({mk})"
    return d


def attach_spot(d: pd.DataFrame, fam: str, scale: float | None, orient: str = "same") -> pd.DataFrame:
    d["spot_price"], d["spot_available_at"], d["basis"], d["futures_premium_discount"] = np.nan, pd.NaT, np.nan, np.nan
    if fam not in SPOT or not scale:
        return d
    sid, tr, _ = SPOT[fam]
    s = fred_series(sid)
    s = (1 / s if tr == "inv" else s)
    s = (s if orient == "same" else 1 / s) * scale          # spot expressed in the futures' own quote units
    d["spot_price"] = s.reindex(d["date"]).to_numpy()
    d["spot_available_at"] = d["date"] + pd.Timedelta(days=1)
    d["basis"] = d["spot_price"] - d["close"]                         # candidate definition; Wind definition unverified
    d["futures_premium_discount"] = (d["close"] - d["spot_price"]) / d["spot_price"]
    return d


# ----------------------------------------------------------------------------------------------- PIT counts
def pit_masks(panel: pd.DataFrame, variant: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    p = panel.copy()
    if variant == "D1_OV_FULL":
        p = p[(p.market == "overseas") & (p.asset_class != "SINGLE_STOCK") & (p.ohlc_regime == "FULL")]
    elif variant == "D1_OVKR_FULL":
        p = p[(p.asset_class != "SINGLE_STOCK") & ((p.market == "domestic") | (p.ohlc_regime == "FULL"))]
    elif variant == "D1_KR_STOCK":
        p = p[(p.market == "domestic") & (p.asset_class == "SINGLE_STOCK")]
    elif variant == "D1_OV_CLOSE":
        p = p[(p.market == "overseas") & (p.asset_class != "SINGLE_STOCK") & (p.date >= CLOSE_ONLY_START)]
    full = variant != "D1_OV_CLOSE"
    valid = (p.close > 0) & (p.volume > 0) & (p.quality_status == "OK")
    if full:
        valid &= (p.low <= p[["open", "close"]].min(axis=1)) & (p.high >= p[["open", "close"]].max(axis=1))
    p = p.assign(valid=valid)
    key = p.market + ":" + p.futuresname
    V = p.pivot_table(index="date", columns=key, values="valid", aggfunc="first").astype(float).fillna(0).astype(bool)
    vol = p.assign(v=p.volume.where(p.valid)).pivot_table(index="date", columns=key, values="v", aggfunc="first").reindex(V.index)
    notion = p.assign(n=p.amount_proxy.where(p.valid)).pivot_table(index="date", columns=key, values="n", aggfunc="first").reindex(V.index)
    nprior = V.astype(int).cumsum().shift(1).fillna(0)
    med = vol.rolling(60, min_periods=40).median().shift(1)
    base = V & (med >= 100)                      # valid today + liquid on information before t
    notion = notion.reindex(columns=V.columns).rolling(60, min_periods=40).median().shift(1)
    return base, nprior, notion


def counts(panel: pd.DataFrame, fams: dict, variant: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    base, nprior, notion = pit_masks(panel, variant)
    fam_of = pd.Series({c: fams.get(c) for c in base.columns})
    groups = {fam: list(cols) for fam, cols in fam_of.groupby(fam_of).groups.items()}

    def fam_count(mask: pd.DataFrame) -> pd.Series:
        return pd.DataFrame({fam: mask[cols].any(axis=1) for fam, cols in groups.items()}).sum(axis=1)

    elig = base & (nprior >= 60)
    n_series = elig.sum(axis=1)
    n_und = fam_count(elig)
    out = pd.DataFrame({"variant": variant, "n_series_eligible": n_series, "n_underlyings_eligible": n_und,
                        "decile_k": np.maximum(1, np.floor(0.1 * n_und)).where(n_und >= 4, 0)})
    out.index.name = "date"
    lb = []
    for L in (20, 60, 120, 252):
        s = fam_count(base & (nprior >= L))
        lb.append({"variant": variant, "lookback_sessions": L, "median_underlyings_with_lookback": float(s.median()),
                   "p10": float(s.quantile(0.1)), "max": float(s.max()),
                   "first_date_with_40_underlyings": str(s[s >= 40].index[0].date()) if (s >= 40).any() else None,
                   "first_date": str(s.index[0].date()), "last_date": str(s.index[-1].date())})
    return out, pd.DataFrame(lb)


def paper_reference_counts() -> pd.DataFrame:
    import csv
    a1 = list(csv.DictReader(open(REP / "PAPER_UNIVERSE_REFERENCE.csv", encoding="utf-8")))
    days = pd.bdate_range("2010-01-04", "2024-10-31")
    lst = pd.to_datetime([r["listing_date"] for r in a1])
    n = np.array([(lst <= d).sum() for d in days])
    return pd.DataFrame({"date": days, "variant": "PAPER_LISTING_UPPER_BOUND", "n_series_eligible": 2 * n,
                         "n_underlyings_eligible": n, "decile_k": np.maximum(1, np.floor(0.2 * n))}).set_index("date")


def main():
    for sub in ("contract_master", "continuous", "spot", "panel", "quality", "manifests", "normalized"):
        (T1 / sub).mkdir(parents=True, exist_ok=True)
    REP.mkdir(parents=True, exist_ok=True)
    cat = catalog()
    fx = {"EUR": None, "JPY": None}
    e6 = fred_series("DEXUSEU")
    j6 = fred_series("DEXJPUS")
    fx = {"EUR": e6, "JPY": 1 / j6, "KRW": 1 / fred_series("DEXKOUS"), "GBP": fred_series("DEXUSUK"),
          "HKD": 1 / fred_series("DEXHKUS"), "SGD": 1 / fred_series("DEXSIUS"), "CNH": 1 / fred_series("DEXCHUS"),
          "AUD": fred_series("DEXUSAL"), "CHF": 1 / fred_series("DEXSZUS"), "CAD": 1 / fred_series("DEXCAUS")}
    reg_rows, frames, spots = [], [], []
    for _, r in cat[cat.nh_connected_status == "OK"].iterrows():
        f = RAWC / r["market"] / f"{r['code']}.parquet"
        raw = pd.read_parquet(f)
        reg = regimes(raw) if r["market"] == "overseas" else {"ohlc_valid_from": str(raw["date"].min().date()),
                                                              "degenerate_share_before": None, "close_outside_hl_before": None,
                                                              "close_outside_hl_after": float(((raw.close > raw.high) | (raw.close < raw.low)).mean())}
        sp = spot_check(r["code"], r["underlying_id"], raw.set_index("date")["close"]) if r["asset_class"] != "SINGLE_STOCK" else {"spot_series": None}
        d = product_frame(r["market"], r["code"], r["underlying_id"], r.to_dict(), reg, fx)
        d = attach_spot(d, r["underlying_id"], sp.get("price_scale_vs_spot") if sp.get("spot_status") == "OK" else None,
                        sp.get("spot_orientation", "same"))
        frames.append(d)
        reg_rows.append({"market": r["market"], "code": r["code"], "underlying_id": r["underlying_id"], "rows": int(len(raw)),
                         "first": str(raw["date"].min().date()), "last": str(raw["date"].max().date()),
                         "bad_prints": int((d.quality_status == "BAD_PRINT").sum()),
                         "stale_carry_rows": int((d.quality_status == "STALE_CARRY").sum()),
                         "last_stale_run_start": (str(d.loc[d.quality_status == "STALE_CARRY", "date"].min().date())
                                                  if (d.quality_status == "STALE_CARRY").any() else None), **reg,
                         **{k: v for k, v in sp.items() if k != "ratio_by_year"}})
        if sp.get("ratio_by_year"):
            spots.append({"code": r["code"], "underlying_id": r["underlying_id"], **{k: v for k, v in sp.items()}})
    panel = pd.concat(frames, ignore_index=True)
    cols = ["futuresname", "date", "basis", "spot_price", "futures_premium_discount", "open", "high", "low", "close", "volume",
            "amount", "return", "instrument_id", "underlying_id", "contract_id", "contract_role", "asset_class", "exchange",
            "expiry_date", "business_date", "session_end_timestamp", "available_at", "settlement_price", "open_interest", "currency",
            "price_scale", "contract_multiplier", "tick_size", "tick_value", "data_source", "quality_status", "market",
            "ohlc_regime", "close_regime", "roll_contaminated", "amount_proxy", "notional_usd_proxy", "spot_available_at"]
    panel["instrument_id"] = panel["market"] + ":" + panel["futuresname"]
    panel["expiry_date"], panel["session_end_timestamp"], panel["price_scale"] = pd.NaT, pd.NaT, np.nan
    panel = panel[cols]
    panel.to_parquet(T1 / "panel" / "track1_panel_nh_d1d2.parquet", index=False)
    cat.to_parquet(T1 / "contract_master" / "nh_product_catalog.parquet", index=False)
    cat.to_parquet(REP / "NH_UNIVERSE_CATALOG.parquet", index=False)        # derived from NH's public master file
    regdf = pd.DataFrame(reg_rows)
    regdf.to_csv(REP / "NH_HISTORY_COVERAGE.csv", index=False)
    (T1 / "quality" / "nh_regimes.json").write_text(json.dumps({"generated_at": now_kst_iso(), "products": reg_rows,
                                                                 "spot_ratio_by_year": spots}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    fams = dict(zip(cat.market + ":" + cat.code, cat.underlying_id))
    allc, alll = [], []
    for v in ("D1_OV_FULL", "D1_OVKR_FULL", "D1_KR_STOCK", "D1_OV_CLOSE"):
        c, lb = counts(panel, fams, v)
        allc.append(c)
        alll.append(lb)
    allc.append(paper_reference_counts())
    cc = pd.concat(allc).reset_index()
    cc.to_csv(REP / "DAILY_CROSS_SECTION_COUNTS.csv", index=False)
    pd.concat(alll).to_csv(REP / "LOOKBACK_COVERAGE.csv", index=False)
    yearly = cc.assign(year=pd.to_datetime(cc.date).dt.year).groupby(["variant", "year"]).agg(
        series_mean=("n_series_eligible", "mean"), und_mean=("n_underlyings_eligible", "mean"),
        und_median=("n_underlyings_eligible", "median"), und_min=("n_underlyings_eligible", "min"),
        decile_k_median=("decile_k", "median")).round(1).reset_index()
    yearly.to_csv(T1 / "quality" / "cross_section_by_year.csv", index=False)
    man = {"generated_at": now_kst_iso(), "config": "configs/track1_dataset.json", "config_sha256": sha(CONFIGS / "track1_dataset.json"),
           "files": {}}
    for f in sorted(T1.rglob("*")):
        if f.is_file() and "raw" not in f.parts and f.suffix in (".parquet", ".csv", ".json"):
            man["files"][f.relative_to(PKG).as_posix()] = {"bytes": f.stat().st_size, "sha256": sha(f)}
    (T1 / "manifests" / "track1_build_manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    print(yearly[yearly.year.isin([2011, 2015, 2018, 2021, 2022, 2023, 2024, 2025, 2026])].to_string())
    print(pd.concat(alll).to_string())


if __name__ == "__main__":
    main()
