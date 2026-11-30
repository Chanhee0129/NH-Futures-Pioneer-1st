"""China replication — contract table, unit checks, point-in-time MAIN / SECOND selection and the factor panel.

  python -m futures_alpha_graph.research.china_replication.panel

Input : artifacts/china_replication/raw/ (collect.py)
Output: artifacts/china_replication/cn_contracts.parquet   every contract-day (exchange + Sina DCE), unit-normalised
        artifacts/china_replication/cn_panel.parquet       one row per (series, date): MAIN / SECOND role per Table A1 product
        artifacts/china_replication/cn_build.json          coverage, unit checks, selection statistics
All parquet files are git-ignored (exchange data is not redistributed). Only aggregates go to reports/.

Selection rule (decided from the data definition, before any return was computed; Wind's own rule is not published):
  MAIN(D)   = contract with the largest open interest at the close of D-1, excluding contracts whose delivery month has
              started (D's month >= contract month); switches only forward in expiry (no return to an earlier month).
  SECOND(D) = largest open interest at the close of D-1 among contracts expiring AFTER MAIN(D) (never the same contract).
  -> the contract used on D is known before D's first trade. Factor inputs on D are that contract's own OHLCV / OI;
     returns are same-contract (no roll gap enters any return).
"""
from __future__ import annotations

import glob
import json
import re

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json

OUT = ARTIFACTS / "china_replication"
RAW = OUT / "raw"
A1 = pd.read_csv(PKG / "reports" / "track1_dataset_audit" / "PAPER_UNIVERSE_REFERENCE.csv")
A1["variety"] = A1.leading_code.str.replace(r"ZL\..*$", "", regex=True)
A1["exch"] = A1.exchange.map({"CFE": "CFFEX", "CZC": "CZCE", "DCE": "DCE", "SHF": "SHFE"})
INE_VARIETIES = {"SC", "LU", "NR"}                       # Wind files these under SHF; they trade on INE (an SHFE subsidiary)
INDEX_SPOT = {"IF": "sh000300", "IC": "sh000905", "IH": "sh000016", "IM": "sh000852"}
# exchanges counted volume / open interest / turnover on both sides (buy + sell) until 2019-12-31 (unit change 2020-01-01);
# verified empirically below with the turnover / (volume x settle x multiplier) ratio and the Dec-2019 / Jan-2020 jump
BILATERAL_UNTIL = pd.Timestamp("2019-12-31")


def czce_year(sym: str, trade_year: int) -> str:
    m = re.fullmatch(r"([A-Z]+)(\d{3,4})", sym)
    if not m:
        return sym
    v, d = m.groups()
    if len(d) == 4:
        return sym
    y = trade_year // 10 * 10 + int(d[0])
    if y < trade_year - 1:
        y += 10
    elif y > trade_year + 5:
        y -= 10
    return f"{v}{y % 100:02d}{d[1:]}"


def load_exchange(mk: str) -> pd.DataFrame:
    files = [f for f in glob.glob(str(RAW / "exchange" / mk / "*" / "*.csv"))]
    parts = []
    for f in files:
        try:
            d = pd.read_csv(f, dtype={"symbol": str, "variety": str})
        except pd.errors.EmptyDataError:
            continue
        parts.append(d.drop(columns=[c for c in d.columns if c == "index"]))
    if not parts:
        return pd.DataFrame()
    df = pd.concat(parts, ignore_index=True)
    df["date"] = pd.to_datetime(df.date.astype(str), format="%Y%m%d")
    df["variety"] = df.variety.str.upper()
    df["symbol"] = df.symbol.str.upper().str.strip()
    if mk == "CZCE":
        df["symbol"] = [czce_year(s, y) for s, y in zip(df.symbol, df.date.dt.year)]
    df["exchange"] = mk
    df["source"] = f"{mk} daily statistics via akshare.get_futures_daily"
    return df


def load_dce_sina() -> pd.DataFrame:
    parts = []
    for f in glob.glob(str(RAW / "dce_sina" / "*.csv")):
        sym = f.replace("\\", "/").rsplit("/", 1)[1][:-4]
        try:
            d = pd.read_csv(f)
        except pd.errors.EmptyDataError:
            continue
        if d.empty:
            continue
        d["symbol"] = sym
        d["variety"] = re.match(r"[A-Z]+", sym).group(0)
        parts.append(d)
    df = pd.concat(parts, ignore_index=True)
    df = df.rename(columns={"hold": "open_interest"})
    df["date"] = pd.to_datetime(df.date)
    df = df.sort_values(["symbol", "date"])
    df["pre_settle"] = df.groupby("symbol").settle.shift()
    df["turnover"] = np.nan
    df["exchange"] = "DCE"
    df["source"] = "Sina per-contract daily via akshare.futures_zh_daily_sina (DCE site blocks scripted access)"
    return df


def contract_month(sym: str) -> pd.Timestamp | None:
    m = re.fullmatch(r"[A-Z]+(\d{2})(\d{2})", sym)
    return pd.Timestamp(2000 + int(m.group(1)), int(m.group(2)), 1) if m else None


def specs() -> pd.DataFrame:
    """Multiplier and tick by variety from futures_rule snapshots (earliest first; 2021-01-04 is the earliest available)."""
    rows = []
    for f in sorted(glob.glob(str(RAW / "misc" / "rule_*.csv"))):
        d = pd.read_csv(f)
        d["snap"] = f[-12:-4]
        rows.append(d[["代码", "合约乘数", "最小变动价位", "涨跌停板幅度", "交易保证金比例", "snap"]])
    r = pd.concat(rows).rename(columns={"代码": "variety", "合约乘数": "multiplier", "最小变动价位": "tick", "涨跌停板幅度": "limit_pct", "交易保证金比例": "margin_pct"})
    r["variety"] = r.variety.str.upper()
    first = r.sort_values("snap").groupby("variety").first()
    changes = r.groupby("variety").agg(n_mult=("multiplier", "nunique"), n_tick=("tick", "nunique"))
    return first.join(changes)


def fees() -> pd.DataFrame:
    f = sorted(glob.glob(str(RAW / "misc" / "fees_info_*.csv")))[-1]
    d = pd.read_csv(f)
    d = d.rename(columns={"品种代码": "variety", "开仓费率": "open_rate", "开仓费用/手": "open_fee", "平仓费率": "close_rate", "平仓费用/手": "close_fee",
                          "平今费率": "closetoday_rate", "平今费用/手": "closetoday_fee", "合约乘数": "multiplier_now", "最小跳动": "tick_now", "成交量": "vol_now"})
    d["variety"] = d.variety.str.upper()
    # one fee schedule per variety: the most traded contract's row
    d = d.sort_values("vol_now", ascending=False).groupby("variety").first()
    d["fee_snapshot"] = f[-12:-4]
    return d[["open_rate", "open_fee", "close_rate", "close_fee", "closetoday_rate", "closetoday_fee", "multiplier_now", "tick_now", "fee_snapshot"]]


def contracts() -> tuple[pd.DataFrame, dict]:
    ex = [load_exchange(m) for m in ("SHFE", "CZCE", "CFFEX", "INE")]
    dce = load_dce_sina()
    keep = ["exchange", "variety", "symbol", "date", "open", "high", "low", "close", "settle", "pre_settle", "volume", "open_interest", "turnover", "source"]
    df = pd.concat([d[keep] for d in ex if len(d)] + [dce[keep]], ignore_index=True)
    want = set(A1.variety)
    df = df[df.variety.isin(want)].copy()
    for c in ["open", "high", "low", "close", "settle", "pre_settle", "volume", "open_interest", "turnover"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    # SHFE's daily file also lists INE products (SC / LU / NR / BC): keep the INE row (the listing exchange) and drop the copy
    df = df[~((df.exchange == "SHFE") & df.variety.isin(INE_VARIETIES))]
    df = df.drop_duplicates(["symbol", "date"]).sort_values(["variety", "symbol", "date"]).reset_index(drop=True)
    sp = specs()
    df = df.join(sp[["multiplier", "tick", "limit_pct", "margin_pct"]], on="variety")
    df["contract_month"] = [contract_month(s) for s in df.symbol]
    # zero / missing prices: a contract with no trade reports 0 (SHFE) or the previous settle; keep rows, flag no-trade
    for c in ["open", "high", "low", "close"]:
        df.loc[df[c] <= 0, c] = np.nan
    df["traded"] = (df.volume > 0) & df.close.notna()
    df.loc[(df.turnover <= 0) & (df.volume > 0), "turnover"] = np.nan   # INE 2018-2021 reports 0 turnover on traded days: unpublished, not zero
    # unit check: turnover (10k CNY) / (volume x settle x multiplier)
    df["turnover_cny"] = df.turnover * 1e4
    ratio = df.turnover_cny / (df.volume * df.settle * df.multiplier)
    df["turnover_ratio"] = ratio.where(df.volume > 0)
    chk = {}
    for (mk, yr), g in df[df.turnover_ratio.notna()].groupby([df.exchange, df.date.dt.year]):
        chk[f"{mk}:{yr}"] = round(float(g.turnover_ratio.median()), 3)
    # bilateral -> unilateral (2020-01-01) for the commodity exchanges, from the data: volume jump Dec-2019 vs Jan-2020
    jump = {}
    for mk in ("SHFE", "CZCE", "INE", "DCE", "CFFEX"):
        g = df[(df.exchange == mk)]
        daily = lambda x: x.groupby(["variety", "date"]).volume.sum().groupby("variety").mean()   # mean daily total volume
        a = daily(g[(g.date >= "2019-11-01") & (g.date <= "2019-12-31")])
        b = daily(g[(g.date >= "2020-01-02") & (g.date <= "2020-01-23")])
        r = (b / a).replace([np.inf, -np.inf], np.nan).dropna()
        jump[mk] = round(float(r.median()), 3) if len(r) else None
    return df, {"turnover_ratio_median_by_exchange_year": chk, "volume_jan2020_over_dec2019_median": jump}


def normalise_units(df: pd.DataFrame, info: dict) -> pd.DataFrame:
    """Halve pre-2020 volume / OI / turnover where the exchange reported both sides (decided by the measured jump)."""
    df = df.copy()
    for c in ["volume", "open_interest", "turnover", "turnover_cny"]:
        df[c] = df[c].astype(float)
    halved = []
    for mk, j in info["volume_jan2020_over_dec2019_median"].items():
        if j is not None and j < 0.65:
            m = (df.exchange == mk) & (df.date <= BILATERAL_UNTIL)
            df.loc[m, ["volume", "open_interest", "turnover", "turnover_cny"]] = df.loc[m, ["volume", "open_interest", "turnover", "turnover_cny"]] / 2
            halved.append(mk)
    info["halved_pre2020_bilateral"] = halved
    df["amount"] = df.turnover_cny                                       # measured traded value (CNY), NaN where not published
    df["amount_est"] = df.volume * df.settle * df.multiplier             # ESTIMATE (settle ~ VWAP); never used as measured
    return df


def select_roles(df: pd.DataFrame) -> pd.DataFrame:
    """MAIN / SECOND per variety and date from D-1 open interest (forward-only)."""
    out = []
    for v, g in df.groupby("variety"):
        piv_oi = g.pivot_table(index="date", columns="symbol", values="open_interest", aggfunc="first").sort_index()
        dates = piv_oi.index
        cm = {s: contract_month(s) for s in piv_oi.columns}
        prev_oi = piv_oi.shift(1)                                    # known before D's first trade
        main_prev = None
        for i, d in enumerate(dates[1:], start=1):
            oi = prev_oi.iloc[i].dropna()
            oi = oi[oi > 0]
            # commodities: no holding into the delivery month; CFFEX index futures expire on the 3rd Friday -> leave by the 15th
            month_d = pd.Timestamp(d.year, d.month, 1)
            if v in INDEX_SPOT:
                oi = oi[[cm[s] is not None and (cm[s] > month_d or (cm[s] == month_d and d.day < 15)) for s in oi.index]]
            else:
                oi = oi[[cm[s] is not None and cm[s] > month_d for s in oi.index]]
            if main_prev is not None and cm[main_prev] is not None:
                oi = oi[[cm[s] >= cm[main_prev] for s in oi.index]]  # never roll back to an earlier month
            if oi.empty:
                continue
            main = oi.idxmax()
            main_prev = main
            later = oi[[cm[s] > cm[main] for s in oi.index]]
            second = later.idxmax() if len(later) else None
            out.append((v, d, "MAIN", main))
            if second:
                out.append((v, d, "SECOND", second))
    return pd.DataFrame(out, columns=["variety", "date", "contract_role", "symbol"])


def spot_table() -> pd.DataFrame:
    parts = []
    for f in glob.glob(str(RAW / "spot" / "*" / "*.csv")):
        try:
            d = pd.read_csv(f, dtype={"symbol": str})
        except pd.errors.EmptyDataError:
            continue
        parts.append(d[["date", "symbol", "spot_price"]])
    sp = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["date", "symbol", "spot_price"])
    sp["date"] = pd.to_datetime(sp.date.astype(str), format="%Y%m%d")
    sp["variety"] = sp.symbol.str.upper()
    sp["spot_source"] = "100ppi via akshare.futures_spot_price"
    idx = []
    for v, code in INDEX_SPOT.items():
        d = pd.read_csv(RAW / "misc" / f"index_{code}.csv")
        idx.append(pd.DataFrame({"date": pd.to_datetime(d.date), "variety": v, "spot_price": d.close, "spot_source": f"index close {code} via akshare (Sina)"}))
    return pd.concat([sp[["date", "variety", "spot_price", "spot_source"]]] + idx, ignore_index=True).drop_duplicates(["date", "variety"])


def build():
    df, info = contracts()
    df = normalise_units(df, info)
    roles = select_roles(df)
    p = roles.merge(df, on=["variety", "date", "symbol"], how="left")
    # same-contract returns and next-session prices of the SAME contract (looked up from the contract table, PIT-safe:
    # the contract is fixed before D; its later prices are only used as forward returns, never as inputs)
    c = df.set_index(["symbol", "date"]).sort_index()
    g = df.sort_values(["symbol", "date"]).groupby("symbol")
    df["prev_close"] = g.close.shift(1)
    df["prev_date"] = g.date.shift(1)
    nxt = {k: g[k].shift(-1) for k in ("open", "close", "date")}
    nxt2 = {k: g[k].shift(-2) for k in ("open", "date")}
    df["next_open"], df["next_close"], df["next_date"] = nxt["open"], nxt["close"], nxt["date"]
    df["next2_open"], df["next2_date"] = nxt2["open"], nxt2["date"]
    p = p.merge(df[["symbol", "date", "prev_close", "prev_date", "next_open", "next_close", "next_date", "next2_open", "next2_date"]], on=["symbol", "date"], how="left")
    p["return"] = np.log(p.close / p.prev_close)                       # same contract, D-1 close -> D close
    sp = spot_table()
    p = p.merge(sp, on=["date", "variety"], how="left")
    # spot unit sanity: futures / spot median per variety must be within [0.67, 1.5]; otherwise the spot series is a different unit
    rat = (p.close / p.spot_price).groupby(p.variety).median()
    bad_units = sorted(rat[(rat < 0.67) | (rat > 1.5)].index)
    p.loc[p.variety.isin(bad_units), "spot_price"] = np.nan
    p["basis"] = p.spot_price - p.close                                # paper wording: basis = spot - futures
    p["futures_premium_discount"] = (p.close - p.spot_price) / p.spot_price
    a1 = A1.set_index("variety")
    p["product"] = p.variety.map(a1["product"])
    p["asset_class"] = p.variety.map(a1["asset_class"])
    p["futuresname"] = p.variety + np.where(p.contract_role == "SECOND", "_M2", "")
    p["underlying_id"] = p.variety
    p["contract_id"] = p.symbol
    p["currency"] = "CNY"
    p["data_source"] = p.source
    p["quality_status"] = np.where(p.close.notna() & (p.volume > 0) & (p.high >= p.low) & (p.high >= p[["open", "close"]].max(axis=1) - 1e-9)
                                   & (p.low <= p[["open", "close"]].min(axis=1) + 1e-9), "OK", "NO_TRADE_OR_BAD_OHLC")
    p["available_at"] = "D 15:00 CST close (settle published after the close); spot ASSUMED by D close (100ppi publication time UNVERIFIED)"
    info.update({"generated_at": now_kst_iso(), "contract_rows": int(len(df)), "panel_rows": int(len(p)), "spot_unit_mismatch_varieties": bad_units,
                 "futures_over_spot_median": {k: round(float(v), 3) for k, v in rat.items()},
                 "date_range": [str(p.date.min().date()), str(p.date.max().date())],
                 "products_with_data": int(p.variety.nunique()), "series_with_data": int(p.futuresname.nunique()),
                 "role_switches_main": int((roles[roles.contract_role == "MAIN"].sort_values(["variety", "date"]).groupby("variety").symbol.shift() !=
                                            roles[roles.contract_role == "MAIN"].sort_values(["variety", "date"]).symbol).sum())})
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_parquet(OUT / "cn_contracts.parquet", index=False)
    p.to_parquet(OUT / "cn_panel.parquet", index=False)
    write_json(OUT / "cn_build.json", info)
    print(json.dumps({k: v for k, v in info.items() if k not in ("futures_over_spot_median",)}, ensure_ascii=False, indent=1, default=str)[:4000])
    return p, df, info


if __name__ == "__main__":
    build()
