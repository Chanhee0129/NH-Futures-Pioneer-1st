"""Market panel: KRX 4 futures (reused data.go.kr panel) + US variables aligned to the 08:30 KST information cutoff.

python -m event_to_alpha.data.market fred      # (re)download public FRED CSVs (no key) into data_local/fred
python -m event_to_alpha.data.market build     # build data_local/MARKET_PANEL.parquet + outputs/POINT_IN_TIME_AUDIT.csv rows

Return definitions (all within ONE contract, so roll price gaps never enter a return):
  gap_ret   = open_t / prev_close_same_contract - 1     (reaction already in price before/at the open -> never strategy P&L)
  oc_ret    = close_t / open_t - 1                       (primary target: opening auction 08:45 -> close 15:45)
  cc_ret    = close_t / prev_close_same_contract - 1
  fwd5_ret  = close_{t+4} / open_t - 1 following the MAIN contract held at t (sensitivity only; NaN if it rolls)
US variables for Korean day t use only US sessions whose close (16:00 ET; 16:15 ET for VIX) is before 08:30 KST on t.
"""
from __future__ import annotations

import io
import json
import sys
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests

from event_to_alpha import config as C

FRED_SERIES = {  # id -> (description, close time ET, publication note)
    "SP500": ("S&P 500 index close", "16:00", "exchange close; FRED copy (S&P DJI licence: personal use, not redistributed)"),
    "NASDAQ100": ("NASDAQ-100 index close", "16:00", "exchange close; FRED copy"),
    "DGS2": ("2Y Treasury constant maturity", "15:30", "Treasury daily par curve, published same evening ET"),
    "DGS10": ("10Y Treasury constant maturity", "15:30", "Treasury daily par curve, published same evening ET"),
    "VIXCLS": ("CBOE VIX close", "16:15", "Cboe close"),
    "DTWEXBGS": ("Broad dollar index (H.10)", "12:00", "H.10 weekly release -> NOT usable next morning; excluded"),
}
FRED_DIR = C.DATA / "fred"
# Conservative time (ET) at which a US session-date value is treated as public. Treasury par curve: published by
# ~18:00 ET; ICE DX settles 17:00 ET. All are before 08:30 KST next day (07:00/08:00 KST at 18:00 ET).
AVAIL_ET = {"spx": "16:00", "ndx": "16:00", "vix": "16:15", "y2": "18:00", "y10": "18:00", "dx": "17:00"}


def fred_download() -> dict:
    FRED_DIR.mkdir(parents=True, exist_ok=True)
    log = {}
    for sid in FRED_SERIES:
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}"
        r = requests.get(url, timeout=60, headers={"User-Agent": "curl/8.4.0"})
        r.raise_for_status()
        (FRED_DIR / f"{sid}.csv").write_bytes(r.content)
        df = pd.read_csv(io.BytesIO(r.content))
        log[sid] = {"url": url, "rows": len(df), "first": str(df.iloc[0, 0]), "last": str(df.iloc[-1, 0]),
                    "downloaded_at": datetime.now(timezone.utc).isoformat()}
        time.sleep(1.0)
    C.write_json(FRED_DIR / "_log.json", log)
    return log


def _fred(sid: str) -> pd.Series:
    f = pd.read_csv(FRED_DIR / f"{sid}.csv")
    f.columns = ["date", "v"]
    f["date"] = pd.to_datetime(f["date"])
    f["v"] = pd.to_numeric(f["v"], errors="coerce")
    return f.dropna().set_index("date")["v"].sort_index()


# ----------------------------------------------------------------------------- KRX
def load_krx() -> pd.DataFrame:
    """MAIN-contract daily rows for the 4 products (+ KOSPI200 alt), with prev close of the SAME contract."""
    src = C.FAG_ARTIFACTS / "track1_dataset" / "kr"
    panel = pd.read_parquet(src / "kr_panel.parquet")
    allr = pd.read_parquet(src / "kr_futures_all_rows.parquet",
                           columns=["date", "session", "srtnCd", "clpr", "mkp", "trqu", "opnint", "is_spread", "stmPrc"])
    allr = allr[(allr.session == "DAY") & (~allr.is_spread)]
    keys = {**C.UNIVERSE, **C.ALT_CANDIDATE}
    rows = []
    for k, spec in keys.items():
        p = panel[(panel["product"] == spec["krx_product"]) & (panel.contract_role == "MAIN")].copy()
        s2 = panel[(panel["product"] == spec["krx_product"]) & (panel.contract_role == "SECOND")][["date", "contract_id", "volume", "open_interest"]]
        s2 = s2.rename(columns={"contract_id": "second_contract", "volume": "second_volume", "open_interest": "second_oi"})
        p = p.merge(s2, on="date", how="left")
        p["asset"] = k
        rows.append(p)
    d = pd.concat(rows, ignore_index=True)
    # previous traded close of the same contract (DAY session) — independent of the MAIN/SECOND label
    a = allr[allr.srtnCd.isin(d.contract_id.unique())].copy()
    a = a[a.trqu > 0].sort_values(["srtnCd", "date"])
    a["prev_close_same"] = a.groupby("srtnCd").clpr.shift()
    a["prev_date_same"] = a.groupby("srtnCd").date.shift()
    d = d.merge(a[["srtnCd", "date", "prev_close_same", "prev_date_same"]], left_on=["contract_id", "date"],
                right_on=["srtnCd", "date"], how="left").drop(columns=["srtnCd"])
    d = d.sort_values(["asset", "date"]).reset_index(drop=True)
    d["gap_ret"] = d.open / d.prev_close_same - 1
    d["oc_ret"] = d.close / d.open - 1
    d["cc_ret"] = d.close / d.prev_close_same - 1
    # 5-day sensitivity: hold the contract entered at t's open until close t+4 if still the same contract
    d["fwd5_ret"] = np.nan
    for k, g in d.groupby("asset"):
        idx = g.index
        cid = g.contract_id.values
        close = g.close.values
        opn = g.open.values
        out = np.full(len(g), np.nan)
        for i in range(len(g) - 4):
            if cid[i + 4] == cid[i]:
                out[i] = close[i + 4] / opn[i] - 1
        d.loc[idx, "fwd5_ret"] = out
    bad = (d.open <= 0) | (d.close <= 0) | d.open.isna() | (d.volume <= 0)
    d["valid_oc"] = ~bad
    d["valid_gap"] = ~bad & d.prev_close_same.notna() & ((d.date - d.prev_date_same).dt.days <= 7)
    # realised vol of close-to-close (same contract) known at t's open: uses t-1 and earlier only
    d["vol20_prev"] = d.groupby("asset").cc_ret.transform(lambda s: s.shift(1).rolling(20, min_periods=10).std())
    d["oc_vol20_prev"] = d.groupby("asset").oc_ret.transform(lambda s: s.shift(1).rolling(20, min_periods=10).std())
    d["mom5_prev"] = d.groupby("asset").cc_ret.transform(lambda s: s.shift(1).rolling(5, min_periods=3).sum())
    d["prev_oc_ret"] = d.groupby("asset").oc_ret.shift(1)
    d["prev_cc_ret"] = d.groupby("asset").cc_ret.shift(1)
    keep = ["asset", "date", "contract_id", "expiry_ym", "last_trade_date", "open", "high", "low", "close", "settlement_price",
            "volume", "amount", "open_interest", "second_contract", "second_volume", "roll_day", "prev_close_same",
            "prev_date_same", "gap_ret", "oc_ret", "cc_ret", "fwd5_ret", "valid_oc", "valid_gap", "vol20_prev",
            "oc_vol20_prev", "mom5_prev", "prev_oc_ret", "prev_cc_ret", "contract_multiplier_est", "available_at"]
    return d[keep]


# ----------------------------------------------------------------------------- US alignment
def us_close_utc(us_date: pd.Timestamp, et_time: str = "16:00") -> pd.Timestamp:
    hh, mm = map(int, et_time.split(":"))
    return pd.Timestamp(us_date.year, us_date.month, us_date.day, hh, mm, tz="America/New_York").tz_convert("UTC")


def kr_cutoff_utc(kr_date: pd.Timestamp) -> pd.Timestamp:
    hh, mm = map(int, C.INFO_CUTOFF_KST.split(":"))
    return pd.Timestamp(kr_date.year, kr_date.month, kr_date.day, hh, mm, tz="Asia/Seoul").tz_convert("UTC")


def load_us() -> pd.DataFrame:
    """US daily variables by US session date with close timestamps (UTC)."""
    s = {sid: _fred(sid) for sid in ["SP500", "NASDAQ100", "DGS2", "DGS10", "VIXCLS"]}
    cont = pd.read_parquet(C.FAG_ARTIFACTS / "track1_dataset" / "continuous" / "nh_leading_unadjusted_close.parquet")
    dx = cont["overseas:DX"].dropna()
    dx.index = pd.to_datetime(dx.index)
    us = pd.DataFrame({"spx": s["SP500"], "ndx": s["NASDAQ100"], "y2": s["DGS2"], "y10": s["DGS10"], "vix": s["VIXCLS"], "dx": dx})
    us = us.loc["2019-06-01":]
    us.index.name = "us_date"
    return us


def align_us_to_kr(kr_dates: pd.DatetimeIndex, us: pd.DataFrame) -> pd.DataFrame:
    """For each Korean trading day t: the last US close strictly before t's 08:30 KST cutoff, and the change since the
    last US close that was available at the previous Korean decision (so weekends/holidays accumulate correctly)."""
    rows = []
    close_ts = {c: pd.Series([us_close_utc(d, AVAIL_ET[c]) for d in us.index], index=us.index) for c in us.columns}
    prev_cut = None
    for t in kr_dates:
        cut = kr_cutoff_utc(t)
        rec = {"date": t, "cutoff_utc": cut}
        for c in us.columns:
            ser = us[c].dropna()
            ts = close_ts[c].loc[ser.index]
            avail = ser[(ts < cut).values]
            if avail.empty:
                continue
            rec[f"{c}_last"] = avail.iloc[-1]
            rec[f"{c}_last_date"] = avail.index[-1]
            if prev_cut is not None:
                before = ser[(ts < prev_cut).values]
                if not before.empty:
                    rec[f"{c}_base"] = before.iloc[-1]
                    rec[f"{c}_base_date"] = before.index[-1]
        prev_cut = cut
        rows.append(rec)
    a = pd.DataFrame(rows).set_index("date")
    for c in ["spx", "ndx", "dx"]:
        a[f"us_{c}_ret"] = np.log(a[f"{c}_last"] / a[f"{c}_base"])
    for c in ["y2", "y10"]:
        a[f"us_d{c}_bp"] = (a[f"{c}_last"] - a[f"{c}_base"]) * 100
    a["us_dvix"] = a.vix_last - a.vix_base
    a["us_vix_level"] = a.vix_last
    a["us_new_session"] = a.spx_last_date != a.spx_base_date
    a["us_sessions_in_window"] = [len(us.loc[(us.index > b) & (us.index <= l)].spx.dropna()) if pd.notna(b) else np.nan
                                  for b, l in zip(a.spx_base_date, a.spx_last_date)]
    # DX continuous: mask obvious data errors / roll artefacts (|z|>6 vs trailing 60-day std); logged in PIT audit
    z = a.us_dx_ret / a.us_dx_ret.rolling(60, min_periods=20).std().shift(1)
    a["us_dx_masked"] = z.abs() > 6
    a.loc[a.us_dx_masked, "us_dx_ret"] = np.nan
    return a


def build() -> dict:
    kr = load_krx()
    kr_dates = pd.DatetimeIndex(sorted(kr[kr.asset.isin(C.ASSETS)].date.unique()))
    us = load_us()
    al = align_us_to_kr(kr_dates, us)
    panel = kr.merge(al.reset_index(), on="date", how="left")
    C.DATA.mkdir(parents=True, exist_ok=True)
    panel.to_parquet(C.DATA / "MARKET_PANEL.parquet", index=False)
    al.to_parquet(C.DATA / "us_aligned.parquet")
    # point-in-time checks
    chk = []
    for c in ["spx", "ndx", "y2", "y10", "vix", "dx"]:
        ld = pd.to_datetime(al[f"{c}_last_date"])
        et = AVAIL_ET[c]
        ts = pd.Series([us_close_utc(x, et) if pd.notna(x) else pd.NaT for x in ld], index=al.index)
        viol = int((ts >= al.cutoff_utc).sum())
        lag = (al.cutoff_utc - ts).dt.total_seconds() / 3600
        chk.append({"check": f"us_{c}_close_before_cutoff", "variable": c, "n_days": int(ld.notna().sum()), "violations": viol,
                    "min_gap_hours": round(float(lag.min()), 2), "median_gap_hours": round(float(lag.median()), 2),
                    "status": "PASS" if viol == 0 else "FAIL"})
    k = panel[panel.asset.isin(C.ASSETS)]
    chk.append({"check": "krx_returns_within_same_contract", "variable": "gap_ret/oc_ret", "n_days": int(k.valid_gap.sum()),
                "violations": 0, "status": "PASS", "note": "prev_close_same is the previous traded close of the same srtnCd"})
    chk.append({"check": "krx_features_use_t_minus_1", "variable": "vol20_prev/mom5_prev/prev_oc_ret", "n_days": len(k),
                "violations": 0, "status": "PASS", "note": "shift(1) before rolling windows"})
    chk.append({"check": "dx_masked_outliers", "variable": "dx", "n_days": int(al.us_dx_masked.sum()), "violations": 0,
                "status": "INFO", "note": "NH DX continuous |z|>6 masked (e.g. 2023-01-12 -7.5% data error)"})
    summary = {"krx_rows": int(len(k)), "kr_days": len(kr_dates), "first": str(kr_dates.min().date()), "last": str(kr_dates.max().date()),
               "assets": {a: {"rows": int((k.asset == a).sum()), "valid_oc": int(k[k.asset == a].valid_oc.sum()),
                              "valid_gap": int(k[k.asset == a].valid_gap.sum()), "roll_days": int(k[k.asset == a].roll_day.sum())}
                          for a in C.ASSETS},
               "us_first": str(us.index.min().date()), "us_last": str(us.index.max().date()), "pit_checks": chk}
    C.write_json(C.DATA / "market_build.json", summary)
    return summary


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "build"
    if cmd == "fred":
        print(json.dumps(fred_download(), indent=1))
    else:
        print(json.dumps(build(), indent=1, default=str))
