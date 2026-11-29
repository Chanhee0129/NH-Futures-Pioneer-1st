"""Daily disclosed-exposure panel from manager PDFs (one row per ETF x PDF date).

PDF date semantics: the basket published for trading day t is built from the close of t-1 (prospectus: the PDF is
announced before the open of the day it applies to). Exposure columns therefore describe the fund as of the close of
t-1 and are `available_at` = t 08:00 KST (conservative; exact publication clock time UNVERIFIED).

Per-manager weight conventions (checked on 2026-11-27 rows):
  ACE  wg = value / CU value (%); val_AM = KRW value; cu_ITEM_CNT = quantity per CU
  PLUS ratio = value / CU value (%); amount = quantity per CU (contracts for futures, KRW for cash)
  SOL  WT_DISP = %; PRICE = KRW value; CASH00000001 ("100%현금설정액") QTY = CU value in KRW
Other ETFs held inside a basket (e.g. ACE holding RISE) are reported separately (etf_w) and NOT looked through.
"""
from __future__ import annotations

import pandas as pd

from etf_flow_lab.quant.contracts import last_trading_day
from etf_flow_lab.settings import ARTIFACTS, CONFIGS, read_json

DATA = ARTIFACTS / "data"


def _cu_value(g: pd.DataFrame) -> float | None:
    s = g[g["kind"] == "CASH_SETTLE"]["qty_per_cu"]
    if len(s) and s.iloc[0]:
        return float(s.iloc[0])
    v = g[(g["value_krw"].notna()) & (g["weight_pct"].abs() > 0.5) & (g["kind"] != "CASH_SETTLE")]
    if len(v):
        est = (v["value_krw"] / (v["weight_pct"] / 100.0)).median()
        return float(est)
    return None


def build() -> pd.DataFrame:
    h = pd.read_parquet(DATA / "pdf_holdings.parquet")
    seed = {e["code"]: e for e in read_json(CONFIGS / "etf_universe_seed.json")["etfs"]}
    rows = []
    for (etf, d), g in h.groupby(["etf_code", "pdf_date"]):
        fut = g[g["kind"] == "FUTURES"].copy()
        stock_w = g[g["kind"] == "STOCK"]["weight_pct"].sum() / 100.0
        etf_w = g[g["kind"] == "ETF"]["weight_pct"].sum() / 100.0
        fut_w = fut["weight_pct"].sum() / 100.0
        cu_val = _cu_value(g)
        rec = {"etf_code": etf, "pdf_date": d, "underlying": seed[etf]["underlying"], "leverage": seed[etf]["leverage"],
               "manager": seed[etf]["brand"], "cu_shares_seed": seed[etf]["cu"], "cu_value": cu_val,
               "stock_w": stock_w, "etf_w": etf_w, "fut_w": fut_w,
               "fut_share": abs(fut_w) / (abs(fut_w) + abs(stock_w) + abs(etf_w)) if (fut_w or stock_w or etf_w) else None,
               "total_w_ex_etf": fut_w + stock_w, "n_contracts": int(fut["contract"].nunique())}
        # contract-month split (near = earliest expiry in the basket)
        months = sorted(fut["contract"].dropna().unique(), key=lambda c: ("123456789ABC".index(c[4]) if False else c))
        months = sorted(months, key=lambda c: (int(c[3]), "123456789ABC".index(c[4])))
        for k, c in enumerate(months[:2]):
            sub = fut[fut["contract"] == c]
            rec[f"c{k}_contract"] = c
            rec[f"c{k}_w"] = sub["weight_pct"].sum() / 100.0
            rec[f"c{k}_qty_per_cu"] = sub["qty_per_cu"].sum()
        rows.append(rec)
    df = pd.DataFrame(rows).sort_values(["etf_code", "pdf_date"]).reset_index(drop=True)
    df["fe"] = df["fut_w"]                      # leverage-weighted disclosed futures exposure (our definition)
    df["available_at"] = pd.to_datetime(df["pdf_date"]) + pd.Timedelta(hours=8)
    df.to_parquet(DATA / "exposure_panel.parquet", index=False)
    return df


def contract_expiry(code: str):
    """A116C000 -> expiry date of Dec 2026 contract (2nd Thursday rule)."""
    y = 2020 + int(code[3])
    m = "123456789ABC".index(code[4]) + 1
    return last_trading_day(y, m)


if __name__ == "__main__":
    d = build()
    print(d.groupby("etf_code")[["fe", "stock_w", "etf_w", "fut_share", "total_w_ex_etf"]].describe().T.round(3).to_string())
