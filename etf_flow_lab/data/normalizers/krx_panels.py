"""Phase 2 — normalize KRX / data.go.kr daily data into study panels (only from data actually collected).

etf_daily.parquet   date, etf_code, close, nav, aum (순자산총액 KRW), shares (상장좌수), source
                     + d_shares, net_creation_krw = Δshares × NAV_t, creation_units = Δshares / CU
                     (a creation/redemption settles in whole CUs, so Δshares not divisible by CU flags a data issue)
futures_daily.parquet date, underlying_name, isu_cd, contract (NH-style A<prefix><y><m>000), ym, close, settle,
                     volume, open_interest, session — spread and night rows dropped
"""
from __future__ import annotations

import json
import re
from functools import reduce
from math import gcd

import numpy as np
import pandas as pd

from etf_flow_lab.data.collectors.nh_controls import ALL as FUT_STOCKS
from etf_flow_lab.quant.contracts import contract_code
from etf_flow_lab.settings import ARTIFACTS, CONFIGS, read_json

KRX = ARTIFACTS / "data" / "krx"
NAME_TO_PREFIX = {name.replace(" ", ""): pre for _, (pre, name) in FUT_STOCKS.items()}


def num(v):
    try:
        s = str(v).replace(",", "").strip()
        return float(s) if s not in ("", "-", "None") else np.nan
    except ValueError:
        return np.nan


def etf_daily() -> pd.DataFrame:
    seed = {e["code"]: e for e in read_json(CONFIGS / "etf_universe_seed.json")["etfs"]}
    recs = []
    for f in sorted((KRX / "etf_bydd_trd").glob("*.json")):
        for r in json.loads(f.read_text(encoding="utf-8"))["OutBlock_1"]:
            recs.append({"date": r["BAS_DD"], "etf_code": r["ISU_CD"].strip(), "close": num(r.get("TDD_CLSPRC")),
                         "nav": num(r.get("NAV")), "aum": num(r.get("INVSTASST_NETASST_TOTAMT")),
                         "shares": num(r.get("LIST_SHRS")), "volume": num(r.get("ACC_TRDVOL")),
                         "value": num(r.get("ACC_TRDVAL")), "source": "KRX"})
    for f in sorted((KRX / "datagokr_etf").glob("*.json")):
        for r in json.loads(f.read_text(encoding="utf-8"))["items"]:
            recs.append({"date": r["basDt"], "etf_code": str(r["srtnCd"]).strip(), "close": num(r.get("clpr")),
                         "nav": num(r.get("nav")), "aum": num(r.get("nPptTotAmt")), "shares": num(r.get("stLstgCnt")),
                         "volume": num(r.get("trqu")), "value": num(r.get("trPrc")), "source": "DATA_GO_KR"})
    df = pd.DataFrame(recs)
    if df.empty:
        return df
    df = df[df["etf_code"].isin(seed)]
    df = df.sort_values(["etf_code", "date", "source"]).drop_duplicates(["etf_code", "date"], keep="first")
    df["leverage"] = df["etf_code"].map(lambda c: seed[c]["leverage"])
    df["underlying"] = df["etf_code"].map(lambda c: seed[c]["underlying"])
    df["cu"] = df["etf_code"].map(lambda c: seed[c].get("cu"))
    df["d_shares"] = df.groupby("etf_code")["shares"].diff()
    # CU observed in the data = gcd of all non-zero share changes (the seed CU is a manager-page value; the two are
    # compared in reports, and the observed one is used for the integer check)
    obs = {}
    for c, g in df.groupby("etf_code"):
        d = [int(abs(x)) for x in g["d_shares"].dropna() if x != 0]
        obs[c] = float(reduce(gcd, d)) if len(d) >= 5 else np.nan
    df["cu_observed"] = df["etf_code"].map(obs)
    df["net_creation_krw"] = df["d_shares"] * df["nav"]
    df["creation_units"] = df["d_shares"] / df["cu_observed"].fillna(df["cu"])
    df["cu_integer"] = np.isclose(df["creation_units"], df["creation_units"].round(), atol=1e-9) | df["d_shares"].isna()
    return df.reset_index(drop=True)


def _contract_from(name: str, isu_cd: str) -> tuple[str | None, str | None]:
    m = re.search(r"(20\d{2})(0[1-9]|1[0-2])", name)
    ym = m.group(0) if m else None
    nm = name.replace(" ", "")
    pre = next((p for n, p in NAME_TO_PREFIX.items() if nm.startswith(n[:4]) and n in nm), None)
    if ym and pre:
        return contract_code(pre, int(ym[:4]), int(ym[4:])), ym
    code = isu_cd.strip()
    if re.fullmatch(r"A?[0-9A-Z]{7}", code):
        return ("A" + code[-7:]), ym
    return None, ym


def _contract_dg(name: str) -> tuple[str | None, str | None]:
    """data.go.kr names: '<base>   F YYYYMM (  10)'; base names include pre-rename aliases (POSCO, 기아차)."""
    from etf_flow_lab.data.collectors.krx import FUT_ALIASES, futures_base_name
    base = futures_base_name(name)
    stock = next((s for s, names in FUT_ALIASES.items() if base in names), None)
    m = re.search(r"\sF\s+(20\d{2})(0[1-9]|1[0-2])", name)
    if not (stock and m):
        return None, (m.group(1) + m.group(2)) if m else None
    return contract_code(FUT_STOCKS[stock][0], int(m.group(1)), int(m.group(2))), m.group(1) + m.group(2)


def futures_daily() -> pd.DataFrame:
    recs = []
    for f in sorted((KRX / "eqsfu_stk_bydd_trd").glob("*.json")):
        for r in json.loads(f.read_text(encoding="utf-8"))["OutBlock_1"]:
            name = str(r.get("ISU_NM", ""))
            if "SP" in name.upper() or "스프레드" in name:        # calendar-spread instruments
                continue
            if str(r.get("MKT_NM", "")).strip() not in ("", "정규"):
                continue
            contract, ym = _contract_from(name, str(r.get("ISU_CD", "")))
            recs.append({"date": r["BAS_DD"], "isu_nm": name, "isu_cd": str(r.get("ISU_CD", "")).strip(),
                         "contract": contract, "ym": ym, "close": num(r.get("TDD_CLSPRC")),
                         "settle": num(r.get("SETL_PRC")), "spot": num(r.get("SPOT_PRC")),
                         "volume": num(r.get("ACC_TRDVOL")), "open_interest": num(r.get("ACC_OPNINT_QTY"))})
    for f in sorted((KRX / "datagokr_futures").glob("*.json")):
        for r in json.loads(f.read_text(encoding="utf-8"))["items"]:
            name = str(r.get("itmsNm", ""))
            if re.search(r"\sSP\s", name) or "야간" in str(r.get("prdCtg", "")):    # spreads / night session
                continue
            contract, ym = _contract_dg(name)
            recs.append({"date": r["basDt"], "isu_nm": name, "isu_cd": str(r.get("srtnCd", "")).strip(),
                         "contract": contract, "ym": ym, "close": num(r.get("clpr")), "settle": num(r.get("stmPrc")),
                         "spot": num(r.get("sptPrc")), "volume": num(r.get("trqu")),
                         "open_interest": num(r.get("opnint")), "source": "DATA_GO_KR"})
    df = pd.DataFrame(recs)
    if not df.empty and "source" in df:
        df["source"] = df["source"].fillna("KRX")
        df = df.sort_values(["date", "contract", "source"]).drop_duplicates(["date", "isu_nm"], keep="first")
    return df.reset_index(drop=True)


def main():
    out = ARTIFACTS / "data"
    e = etf_daily()
    if not e.empty:
        e.to_parquet(out / "etf_daily.parquet", index=False)
    fu = futures_daily()
    if not fu.empty:
        fu.to_parquet(out / "krx_futures_daily.parquet", index=False)
    print({"etf_rows": len(e), "futures_rows": len(fu)})


if __name__ == "__main__":
    main()
