"""Daily PDF (납부자산구성내역 / creation basket) and NAV collection from asset-manager websites.

Only endpoints that answer a plain, unauthenticated request are used (see research/sources/SOURCE_NOTES_ETF.md):
  ACE  (한국투자신탁운용)  papi.aceetf.co.kr  /api/funds/{fundCd}/pdf?std_dt=YYYYMMDD
  PLUS (한화자산운용)      plusetf.co.kr     /api/v1/product/pdf/list?d=YYYYMMDD , /standardPrice/list (NAV, close)
  SOL  (신한자산운용)      soletf.com        /api/fund/pdfList?work_dt=YYYYMMDD
Excluded and recorded in DATA_SOURCE_AUDIT.md: KODEX (Cloudflare challenge / HTTP 429), KIWOOM (TLS certificate
failure with verification on), TIGER (HTTP 500 to plain requests), RISE and 1Q (no public JSON endpoint found).
No header spoofing, no challenge solving, no TLS bypass.

Output (artifacts/data): pdf_holdings.parquet (one row per ETF x PDF date x item), etf_nav_plus.parquet,
collection_log.json.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import date, timedelta

import pandas as pd

from etf_flow_lab.data.collectors.http import PoliteFetcher
from etf_flow_lab.quant.contracts import is_trading_day
from etf_flow_lab.settings import ARTIFACTS, CONFIGS, now_kst_iso, read_json, write_json

DATA = ARTIFACTS / "data"
DATA.mkdir(parents=True, exist_ok=True)

SOURCES = {
    "0194M0": ("ACE", "K55101EV7093"), "0194T0": ("ACE", "K55101EV7101"),
    "0193K0": ("PLUS", "006405"), "0193L0": ("PLUS", "006406"),
    "0197W0": ("SOL", "211113"), "0197X0": ("SOL", "211114"),
}

_FUT_ISIN = re.compile(r"KR4A(\d{2})(\d)([1-9ABC])\d{4}")


def _num(v):
    if v is None:
        return None
    try:
        s = str(v).replace(",", "").replace("%", "").strip()
        return float(s) if s not in ("", "-") else None
    except ValueError:
        return None


def futures_contract_from(name: str, code: str | None) -> str | None:
    """Return NH-style contract code (e.g. A116C000) for a futures holding, else None."""
    code = (code or "").strip()
    m = _FUT_ISIN.fullmatch(code) if code else None
    if m:
        return f"A{m.group(1)}{m.group(2)}{m.group(3)}000"
    if re.fullmatch(r"A\d{2}\d[1-9ABC]0", code):          # ACE short code A116C0
        return code + "00"
    if "선물" in (name or ""):
        und = "A11" if "삼성전자" in name else ("A50" if "하이닉스" in name else None)
        ym = re.search(r"(20\d{2})-(\d{2})", name) or re.search(r"선물(\d{2})(\d{2})", name)
        if und and ym:
            y, mth = ym.group(1), int(ym.group(2))
            return f"{und}{int(y) % 10}{'123456789ABC'[mth - 1]}000"
    return None


def classify(name: str, code: str | None) -> str:
    code = (code or "").strip()
    if futures_contract_from(name, code):
        return "FUTURES"
    if code in ("005930", "000660", "KR7005930003", "KR7000660001"):
        return "STOCK"
    if code.startswith("KRD") or code.startswith("CASH") or "현금" in (name or "") or "예금" in (name or ""):
        return "CASH_SETTLE" if "설정액" in (name or "") else "CASH"
    if re.fullmatch(r"0\d{3}[A-Z0-9]0|KR70\d{3}[A-Z0-9]\d{4}", code) or "레버리지" in (name or ""):
        return "ETF"
    return "OTHER"


def parse_ace(etf, payload, pdf_date):
    rows = []
    for it in (payload or {}).get("pdfList") or []:
        name, code = it.get("sec_NM"), it.get("jm_KSC_CD")
        rows.append({"etf_code": etf, "pdf_date": pdf_date, "item_name": name, "item_code": code,
                     "kind": classify(name, code), "contract": futures_contract_from(name, code),
                     "qty_per_cu": _num(it.get("cu_ITEM_CNT")), "value_krw": _num(it.get("val_AM")),
                     "weight_pct": _num(it.get("wg")), "reported_date": (it.get("std_DT") or "").replace("-", "")})
    return rows


def parse_plus(etf, payload, pdf_date):
    rows = []
    for it in (payload or {}).get("content") or []:
        name, code = it.get("jmNm"), it.get("krJmCd") or it.get("jmCd")
        kind = classify(name, code)
        amt = _num(it.get("amount"))
        rows.append({"etf_code": etf, "pdf_date": pdf_date, "item_name": name, "item_code": code, "kind": kind,
                     "contract": futures_contract_from(name, code), "qty_per_cu": amt,
                     "value_krw": amt if kind == "CASH" else None, "weight_pct": _num(it.get("ratio")),
                     "reported_date": str(it.get("wkdate") or "")})
    return rows


def parse_sol(etf, payload, pdf_date):
    rows = []
    for it in payload or []:
        name, code = it.get("SEC_NM"), it.get("STOCK_CODE")
        rows.append({"etf_code": etf, "pdf_date": pdf_date, "item_name": name, "item_code": code,
                     "kind": classify(name, code), "contract": futures_contract_from(name, code),
                     "qty_per_cu": _num(it.get("QTY")), "value_krw": _num(it.get("PRICE")),
                     "weight_pct": _num(it.get("WT_DISP")), "reported_date": str(it.get("WORK_DT") or "")})
    return rows


def fetch_pdf(f: PoliteFetcher, etf: str, d: date):
    brand, key = SOURCES[etf]
    ymd = d.strftime("%Y%m%d")
    if brand == "ACE":
        res, js = f.json(f"https://papi.aceetf.co.kr/api/funds/{key}/pdf?page=1&size=1000&std_dt={ymd}")
        return res, parse_ace(etf, js, ymd)
    if brand == "PLUS":
        res, js = f.json(f"https://www.plusetf.co.kr/api/v1/product/pdf/list?n={key}&page=0&d={ymd}&pageSize=100")
        return res, parse_plus(etf, js, ymd)
    res, js = f.json(f"https://www.soletf.com/api/fund/pdfList?fund_cd={key}&work_dt={ymd}")
    return res, parse_sol(etf, js, ymd)


def collect_pdfs(start: date, end: date, etfs=None) -> dict:
    f = PoliteFetcher(min_interval=1.0)
    rows, log = [], []
    d = start
    while d <= end:
        if is_trading_day(d):
            for etf in (etfs or SOURCES):
                res, part = fetch_pdf(f, etf, d)
                log.append({"etf": etf, "date": d.isoformat(), "status": res.status, "rows": len(part),
                            "cached": res.cached})
                rows.extend(part)
        d += timedelta(days=1)
    df = pd.DataFrame(rows)
    DATA.mkdir(parents=True, exist_ok=True)
    if not df.empty:
        # a manager may return its latest PDF for a date it has no file for; keep only exact-date answers
        df["date_mismatch"] = (df["reported_date"].astype(str) != df["pdf_date"].astype(str))
        df.to_parquet(DATA / "pdf_holdings.parquet", index=False)
    summary = {"collected_at": now_kst_iso(), "start": start.isoformat(), "end": end.isoformat(),
               "requests": len(log), "live_requests": sum(not x["cached"] for x in log),
               "non_200": [x for x in log if x["status"] != 200][:200], "rows": int(len(df)),
               "http_log_tail": f.log[-20:]}
    write_json(DATA / "pdf_collection_log.json", summary)
    return summary


def collect_plus_nav(start: date, end: date) -> pd.DataFrame:
    f = PoliteFetcher(min_interval=1.0)
    recs = []
    for etf in ("0193K0", "0193L0"):
        key = SOURCES[etf][1]
        res, js = f.json(f"https://www.plusetf.co.kr/api/v1/product/standardPrice/list?n={key}"
                         f"&f={start:%Y%m%d}&t={end:%Y%m%d}")
        for it in js or []:
            recs.append({"etf_code": etf, "date": str(it.get("wkdate")), "nav": _num(it.get("price")),
                         "close": _num(it.get("marketPrice")), "premium_pct_reported": _num(it.get("disparateRatio")),
                         "tax_base_price": _num(it.get("tprice")), "source": "plusetf standardPrice"})
    df = pd.DataFrame(recs).sort_values(["etf_code", "date"]).reset_index(drop=True)
    df.to_parquet(DATA / "etf_nav_plus.parquet", index=False)
    return df


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2026-05-27")
    ap.add_argument("--end", default="2026-11-27")
    a = ap.parse_args()
    s, e = date.fromisoformat(a.start), date.fromisoformat(a.end)
    nav = collect_plus_nav(s, e)
    print("PLUS NAV rows", len(nav))
    print(json.dumps({k: v for k, v in collect_pdfs(s, e).items() if k != "http_log_tail"}, ensure_ascii=False)[:2000])


if __name__ == "__main__":
    main()
