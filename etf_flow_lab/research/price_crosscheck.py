"""Phase 2 item 4 — cross-check basket-implied contract prices against independent sources.

Sources compared with `contract_prices_from_baskets.parquet` (basket on date t values the contract at the close of
trade date t-1):
  * NH_CONT_1MIN: NH continuous front-month 1-minute series (cidx_yn=1). It contains the *expired* front months for
    the days they were front, so expired Jun–Nov 2026 near-month closes can be checked: closing price = close of the
    day's last bar (15:45 auction bar; 16:45 on the CSAT day). Only days where the basket contract is the front month
    by the KRX calendar and the day is not an LTD or LTD+1 (continuous switch) are compared.
  * KRX_OPENAPI: KRX Open API 주식선물(유가) 일별매매정보 (every listed contract month, closing and settlement price).
    Used only when `artifacts/data/krx/eqsfu_stk_bydd_trd/*.json` exist (needs the user's KRX AUTH_KEY).
Output: artifacts/research/price_crosscheck.csv, price_crosscheck.json
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from etf_flow_lab.quant.contracts import add_trading_days, contract_code, front_and_next, last_trading_day, tick_size
from etf_flow_lab.settings import ARTIFACTS, now_kst_iso, write_json

OUT = ARTIFACTS / "research"
PREFIX = {"A11": "005930", "A50": "000660"}


def _ltd_days() -> set:
    s = set()
    for y, m in [(2026, k) for k in range(1, 13)]:
        ltd = last_trading_day(y, m)
        s |= {ltd, add_trading_days(ltd, 1)}
    return s


def nh_front_closes() -> pd.DataFrame:
    rows = []
    for pre, stock in PREFIX.items():
        for folder in ("nh_controls", "nh"):
            p = ARTIFACTS / "data" / folder / "minute" / f"{stock}_CONT.parquet"
            if p.exists():
                break
        else:
            continue
        m = pd.read_parquet(p)
        for d, g in m.groupby("date"):
            g = g.sort_values("hhmm")
            last = g["hhmm"].iloc[-1]
            if last not in ("1545", "1645"):
                continue
            day = pd.Timestamp(d).date()
            (fy, fm), _ = front_and_next(day)
            rows.append({"trade_date": pd.Timestamp(d), "contract": contract_code(pre, fy, fm),
                         "px_nh": float(g["close"].iloc[-1]), "switch_day": day in _ltd_days()})
    return pd.DataFrame(rows)


def krx_closes() -> pd.DataFrame:
    p = ARTIFACTS / "data" / "krx_futures_daily.parquet"      # data/normalizers/krx_panels.py
    if not p.exists():
        return pd.DataFrame()
    k = pd.read_parquet(p).dropna(subset=["contract"])
    return pd.DataFrame({"trade_date": pd.to_datetime(k["date"]), "contract": k["contract"],
                         "px_krx_close": k["close"], "px_krx_settle": k["settle"]})


def _num(v):
    try:
        s = str(v).replace(",", "").strip()
        return float(s) if s not in ("", "-") else None
    except ValueError:
        return None


def run() -> dict:
    b = pd.read_parquet(OUT / "contract_prices_from_baskets.parquet")
    b = b[b["price_source"] != "NH"].rename(columns={"px": "px_basket"})
    nh = nh_front_closes()
    m = b.merge(nh, on=["trade_date", "contract"], how="inner")
    m = m[~m["switch_day"]]
    m["diff"] = m["px_basket"] - m["px_nh"]
    m["diff_ticks"] = m["diff"] / m["px_nh"].map(tick_size)
    m["exact"] = m["diff_ticks"].abs() < 0.01          # float rounding of KRW values
    res = {"generated_at": now_kst_iso(), "nh_cont_1min": _stats(m)}
    k = krx_closes()
    if not k.empty:
        mk = b.merge(k, on=["trade_date", "contract"], how="inner")
        mk["diff_close"] = mk["px_basket"] - mk["px_krx_close"]
        mk["diff_settle"] = mk["px_basket"] - mk["px_krx_settle"]
        both = m.merge(mk[["trade_date", "contract", "diff_close"]], on=["trade_date", "contract"], how="inner")
        src = sorted(set(pd.read_parquet(ARTIFACTS / "data" / "krx_futures_daily.parquet")["source"].dropna()))
        res["krx_openapi"] = {"pairs": int(len(mk)), "contracts": int(mk["contract"].nunique()),
                              "exact_close": float((mk["diff_close"].abs() < 0.5).mean()),
                              "exact_settle": float((mk["diff_settle"].abs() < 0.5).mean()),
                              "nh_checked_pairs_also_official": int(len(both)),
                              "nh_checked_pairs_official_exact": int((both["diff_close"].abs() < 0.5).sum()),
                              "official_source": src,
                              "note": "official daily close / settlement (KRX via data.go.kr when the KRX key is pending)"}
        mk.to_csv(OUT / "price_crosscheck_krx.csv", index=False, encoding="utf-8-sig")
    else:
        res["krx_openapi"] = "NOT RUN — no KRX Open API data (AUTH_KEY not provided)"
    m.to_csv(OUT / "price_crosscheck.csv", index=False, encoding="utf-8-sig")
    write_json(OUT / "price_crosscheck.json", res)
    return res


def _stats(m: pd.DataFrame) -> dict:
    if m.empty:
        return {"pairs": 0}
    by = {}
    for c, g in m.groupby("contract"):
        by[c] = {"pairs": int(len(g)), "exact": int(g["exact"].sum()),
                 "max_abs_ticks": float(g["diff_ticks"].abs().max()),
                 "first": str(g["trade_date"].min().date()), "last": str(g["trade_date"].max().date())}
    return {"pairs": int(len(m)), "exact_share": float(m["exact"].mean()),
            "within_1_tick_share": float((m["diff_ticks"].abs() <= 1).mean()),
            "median_abs_ticks": float(m["diff_ticks"].abs().median()),
            "max_abs_ticks": float(m["diff_ticks"].abs().max()),
            "expired_contracts_checked": sorted(c for c in by if c[4:5] in "6789AB" and c[3] == "6"),
            "by_contract": by, "mismatches": m[~m["exact"]][["trade_date", "contract", "px_basket", "px_nh",
                                                                  "price_source"]]
            .astype(str).head(30).to_dict("records")}


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=1, default=str)[:3000])
