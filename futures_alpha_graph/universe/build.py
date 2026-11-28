"""Phase 1 — Discoverable Universe from NH master files + NH REST product endpoints.

Product (e.g. MCL) and Contract (e.g. MCLF27) are kept separate:
  products.json   one row per (market, product code)
  contracts.json  one row per orderable contract (futures and calendar spreads, options excluded)

Run:  python -m futures_alpha_graph.universe.build
"""
from __future__ import annotations

import argparse
import re
from collections import defaultdict
from pathlib import Path

from futures_alpha_graph.connectors import nh_master
from futures_alpha_graph.connectors.nh_readonly import NHReadOnly, NHError
from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso, write_json, read_json

OUT = ARTIFACTS / "universe"

GROUP_BY_FG = {"FG1": "RATES", "FG2": "FX", "FG3": "EQUITY_INDEX", "FG4": "METALS", "FG5": "AGRICULTURE",
               "FG6": "ENERGY", "FG9": "SOFTS"}
SECT_TO_CLASS = {"10": "FX", "20": "RATES", "30": "EQUITY_INDEX", "40": "AGRICULTURE", "50": "METALS",
                 "60": "ENERGY", "70": "SOFTS", "80": "SINGLE_STOCK"}
PRECIOUS = {"GC", "MGC", "SI", "MSI", "SIL", "PL", "PA", "1OZ", "QO"}
LIVESTOCK = {"LE", "GF", "HE", "DA"}
# Display taxonomy required by the brief: equity index / energy / precious / industrial metals / rates / FX /
# agriculture & livestock / other commodities.
def asset_class(raw_class: str, code: str) -> str:
    if raw_class == "METALS":
        return "PRECIOUS_METALS" if code in PRECIOUS else "INDUSTRIAL_METALS"
    if raw_class == "AGRICULTURE":
        return "LIVESTOCK" if code in LIVESTOCK else "AGRICULTURE"
    if raw_class == "SOFTS":
        return "OTHER_COMMODITY"
    return raw_class


DOMESTIC_PRD = {"01": "KOSPI200", "05": "MINI_KOSPI200", "06": "KOSDAQ150", "AG": "KOSDAQ_GLOBAL",
                "08": "KRX300", "04": "VKOSPI", "75": "USD", "77": "EUR", "76": "JPY", "78": "CNH", "65": "KTB3",
                "67": "KTB10", "66": "KTB5", "70": "KTB30", "A3": "K200_CONS_DISC", "A2": "K200_FIN",
                "A0": "K200_ENERGY", "A1": "K200_IT", "AC": "BBIG", "AD": "BATTERY_TOP10", "AE": "BIO_TOP10",
                "AL": "KRX_SEMI"}
DOMESTIC_CLASS = {"75": "FX", "77": "FX", "76": "FX", "78": "FX", "65": "RATES", "67": "RATES", "66": "RATES",
                  "70": "RATES", "04": "VOLATILITY"}


def num(v, default=None):
    try:
        s = str(v).strip().replace(",", "")
        if s == "":
            return default
        return float(s)
    except (TypeError, ValueError):
        return default


def _hours(text: str) -> str | None:
    t = (text or "").strip()
    return None if not t or t == "00:00 ~ 00:00" else t


def build(*, live: bool = True) -> dict:
    started = now_kst_iso()
    master = nh_master.download_all()
    files = master["files"]
    ov_rows, dom_rows = [], []
    for name, (market, fields) in nh_master.FILES.items():
        info = files.get(name, {})
        if not info.get("path"):
            continue
        for r in nh_master.parse(Path(info["path"]), fields):
            r["_file"] = name
            (ov_rows if market == "overseas" else dom_rows).append(r)

    # ---------------- NH REST product endpoints (read-only)
    api_status = {}
    pdetail, mops, dom_quotes = {}, {}, {}
    ov_client = dom_client = None
    if live:
        try:
            ov_client = NHReadOnly("overseas")
            for r in ov_client.paged("product-detail", {"fut_opt_div_cd": "", "prd_grp_cd": "", "exch_cd": "",
                                                        "cur_cd": "", "sett_cd": "", "prd_cd": "", "prd_nm": ""}):
                if r.get("occurs1_fut_opt_div_cd") == "F":
                    pdetail[r["occurs1_prd_cd"].strip()] = r
            for r in ov_client.paged("market-operations", {"fut_opt_div_cd": "", "prd_grp_cd": "", "exch_cd": "",
                                                           "cur_cd": "", "prd_cd": "", "prd_nm": ""}):
                if r.get("occurs1_fut_opt_div_cd") == "F":
                    mops[r["occurs1_prd_cd"].strip()] = r
            api_status["overseas"] = ov_client.call_summary()
        except Exception as e:
            api_status["overseas"] = {"error": str(e)[:200]}
        try:
            dom_client = NHReadOnly("domestic")
            for prd in DOMESTIC_PRD:
                try:
                    dom_quotes[prd] = dom_client.rows(dom_client.call("price-all-futures", {"prd": prd}))
                except NHError as e:
                    dom_quotes[prd] = {"error": str(e)[:160]}
            api_status["domestic"] = dom_client.call_summary()
        except Exception as e:
            api_status["domestic"] = {"error": str(e)[:200]}

    # ---------------- overseas products / contracts
    products: dict[tuple, dict] = {}
    contracts = []
    by_comd = defaultdict(list)
    for r in ov_rows:
        if r["type"] not in ("F", "S"):
            continue
        by_comd[r["comd"]].append(r)
    for comd, rows in by_comd.items():
        fut = [r for r in rows if r["type"] == "F"]
        if not fut:
            continue
        sample = sorted(fut, key=lambda r: r["yymm"])[0]
        front_vol = next((r for r in fut if r["lmon"] == "1"), None)
        front_exp = next((r for r in fut if r["lmon_my"] == "1"), None)
        raw_class = SECT_TO_CLASS.get(sample["sect"], "OTHER")
        pd_row = pdetail.get(comd, {})
        mo_row = mops.get(comd, {})
        if raw_class == "OTHER" and mo_row.get("occurs1_prd_grp_cd") in GROUP_BY_FG:
            raw_class = GROUP_BY_FG[mo_row["occurs1_prd_grp_cd"]]
        name = re.sub(r"\s*\(\d{6}\)\s*$", "", sample["enam"]).strip()
        exch = sample["ExchName"]
        tick = num(pd_row.get("occurs1_tick_unt")) or num(sample["tsiz"])
        tick_value = num(pd_row.get("occurs1_tick_val")) or num(sample["tval"])
        # Quote scale: NH chart/quote prices are in display units; true price = display x adjv (master
        # "가격조정계수", e.g. 0.01 for 6J per-100-yen and grains in cents). Backtests use the master tick on the
        # quote scale so that (price change) x tick_value / tick_size is correct money.
        ref = front_vol or sample
        adjv = num(ref["adjv"], 1.0) or 1.0
        tick_quote = (num(ref["tsiz"]) or tick or 0) / adjv if (num(ref["tsiz"]) or tick) else None
        tick_value_quote = num(ref["tval"]) or tick_value
        p = {
            "product_id": f"OV:{comd}", "market": "overseas", "code": comd, "name": name,
            "exchange": exch.removeprefix("F"), "nh_exch_cd": exch, "asset_class": asset_class(raw_class, comd),
            "raw_sector": sample["sect"], "currency": (pd_row.get("occurs1_cur_cd") or "").strip() or None,
            "contract_size": num(pd_row.get("occurs1_ctr_unt")), "tick_size": tick, "tick_value": tick_value,
            "multiplier": (tick_value / tick) if tick and tick_value else None,
            "price_adj": adjv, "tick_size_quote": tick_quote, "tick_value_quote": tick_value_quote,
            "multiplier_quote": (tick_value_quote / tick_quote) if tick_quote and tick_value_quote else None,
            "margin_per_contract": num(pd_row.get("occurs1_ctr_mrgn_amt")),
            "delivery": {"1": "CASH", "2": "PHYSICAL"}.get((pd_row.get("occurs1_dlv_div") or "").strip()),
            "trading_hours_kst": _hours(mo_row.get("occurs1_trd_tm_inf")),
            "trading_hours_kst_2": _hours(mo_row.get("occurs1_trd_tm_inf_2")),
            "settlement_time_kst": _hours(mo_row.get("occurs1_sett_pric_tm_inf")),
            "front_contract": front_vol["code"] if front_vol else None,
            "front_contract_by_expiry": front_exp["code"] if front_exp else None,
            "n_contracts": len(fut), "n_spreads": len(rows) - len(fut),
            "nh_tradable_flag": all(r["trdf"] == "0" for r in fut[:1]),
            "in_product_detail": bool(pd_row), "in_market_operations": bool(mo_row),
            "source": "NH master " + sample["_file"] + (" + product-detail" if pd_row else "")
                      + (" + market-operations" if mo_row else ""),
        }
        products[("overseas", comd)] = p
        for r in rows:
            contracts.append({
                "contract_id": f"OV:{r['code']}", "product_id": p["product_id"], "symbol": r["code"],
                "kind": "FUTURE" if r["type"] == "F" else "CALENDAR_SPREAD", "expiry_yyyymm": r["yymm"] or None,
                "expiry2_yyyymm": r["yymm1"] or None, "front_by_volume": r["lmon"] == "1",
                "front_by_expiry": r["lmon_my"] == "1", "tradable_flag": r["trdf"] == "0",
                "prev_close": num(r["prev"]), "tick_size": num(r["tsiz"]), "tick_value": num(r["tval"]),
                "nh_exch_cd": r["ExchName"],
            })

    # ---------------- domestic products / contracts (futures only, day session rows)
    dom_by_under = defaultdict(list)
    for r in dom_rows:
        if r["fo_tp"] not in ("F", "C") or r["cme_tp"] != "day":
            continue
        dom_by_under[(r["mrkt_tp"], r["under_name"])].append(r)
    prd_by_sym = {}
    for prd, rows in dom_quotes.items():
        if isinstance(rows, list):
            for q in rows:
                prd_by_sym[q.get("occurs1_sym_exch", "").strip()] = (prd, q)
    for (mrkt_tp, under), rows in dom_by_under.items():
        fut = sorted([r for r in rows if r["fo_tp"] == "F"], key=lambda r: r["exp_ym"])
        if not fut:
            continue
        code = under
        front = fut[0]
        prd = prd_by_sym.get(front["series"], (None, None))[0]
        # mrkt_tp differs between day/night rows of the same product, so classify by mrkt_code (stable).
        cls = {"01": "SINGLE_STOCK", "02": "SINGLE_STOCK", "03": "EQUITY_INDEX", "05": "RATES", "06": "FX",
               "07": "PRECIOUS_METALS", "08": "LIVESTOCK"}.get(front.get("mrkt_code", ""), "OTHER")
        if prd in DOMESTIC_CLASS:
            cls = DOMESTIC_CLASS[prd]
        if under == "VKI":
            cls = "VOLATILITY"
        size = num(front["ctrt_size"])
        q = prd_by_sym.get(front["series"], (None, {}))[1] or {}
        products[("domestic", code)] = {
            "product_id": f"KR:{code}", "market": "domestic", "code": code,
            "name": re.split(r"\s+F\s+\d", front["name_eng"])[0].strip() or code, "exchange": "KRX",
            "nh_exch_cd": "KSP",
            "asset_class": cls, "raw_sector": mrkt_tp, "currency": "KRW", "contract_size": None,
            "tick_size": None, "tick_value": None, "multiplier": size, "margin_per_contract": None,
            "price_adj": 1.0, "tick_size_quote": None, "tick_value_quote": None, "multiplier_quote": size,
            "delivery": None, "trading_hours_kst": "08:45 ~ 15:45" if cls in ("EQUITY_INDEX", "RATES", "FX", "VOLATILITY") else None,
            "trading_hours_kst_2": None, "settlement_time_kst": None, "front_contract": front["series"],
            "front_contract_by_expiry": front["series"], "n_contracts": len(fut), "n_spreads": len(rows) - len(fut),
            "nh_tradable_flag": True, "in_product_detail": False, "in_market_operations": False,
            "domestic_prd_code": prd, "market_open_interest_front": num(q.get("occurs1_opint")),
            "source": "NH master " + front["_file"] + (" + price-all-futures" if q else ""),
        }
        for r in rows:
            q = prd_by_sym.get(r["series"], (None, {}))[1] or {}
            contracts.append({
                "contract_id": f"KR:{r['series']}", "product_id": f"KR:{code}", "symbol": r["series"],
                "kind": "FUTURE" if r["fo_tp"] == "F" else "CALENDAR_SPREAD", "expiry_yyyymm": r["exp_ym"][:6],
                "expiry_date": r["exp_ym"], "front_by_volume": r is front, "front_by_expiry": r is front,
                "tradable_flag": True, "prev_close": None, "tick_size": None, "tick_value": None,
                "nh_exch_cd": "KSP", "market_open_interest": num(q.get("occurs1_opint")),
                "volume_today": num(q.get("occurs1_trd_qty")),
            })

    plist = sorted(products.values(), key=lambda p: (p["market"], p["asset_class"], p["code"]))
    summary = {
        "built_at": started, "master_day": master["day"],
        "master_files": {k: {kk: v.get(kk) for kk in ("sha256", "bytes", "status")} for k, v in files.items()},
        "api_status": api_status,
        "n_products": len(plist), "n_products_overseas": sum(p["market"] == "overseas" for p in plist),
        "n_products_domestic": sum(p["market"] == "domestic" for p in plist),
        "n_contracts": len(contracts),
        "n_futures_contracts": sum(c["kind"] == "FUTURE" for c in contracts),
        "notes": [
            "Korean product names returned by both the master files and REST responses contain U+FFFD replacement "
            "characters (server-side encoding); English names are used.",
            "Domestic product-detail in DEMO returned zero multipliers/tick values; domestic multipliers come from "
            "the master file ctrt_size.",
            "Options (and LME 3M forwards without front flags) are excluded from contracts; option master files are "
            "downloaded but not parsed.",
            "Market-wide open interest is only available for domestic futures (price-all-futures occurs1_opint). "
            "Overseas REST responses in this audit expose no market open interest field; account open-interest "
            "endpoints are positions, not market OI.",
        ],
    }
    write_json(OUT / "products.json", plist)
    write_json(OUT / "contracts.json", contracts)
    write_json(OUT / "build_summary.json", summary)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="master files only, no NH REST calls")
    a = ap.parse_args(argv)
    s = build(live=not a.offline)
    print({k: s[k] for k in ("n_products", "n_products_overseas", "n_products_domestic", "n_contracts")})
    print(s["api_status"])


if __name__ == "__main__":
    main()
