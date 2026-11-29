"""Read-only NH DEMO account + contract check. Sends NO orders (the order path is never touched).

Output: reports/nh_checks/nh_readonly_check_<ts>.json, sanitized (no account number, no key, no token, no order ids).
"""
from __future__ import annotations

from datetime import datetime

from ..settings import REPORTS, iso, league_config, now_kst, write_json
from ..market_data import master
from .nh_client import NHDemoClient, NHError, num

MONTH_CODES = "FGHJKMNQUVXZ"


def candidate_codes(master_rows: dict, root: str, n: int = 4) -> list[dict]:
    rows = []
    for code, r in master_rows.items():
        if code.startswith(root) and len(code) == len(root) + 3 and code[len(root)] in MONTH_CODES \
                and code[-2:].isdigit():
            rows.append(r)
    rows.sort(key=lambda r: (r.get("yymm") or "999999", r["code"]))
    return rows[:n]


def run_check(*, roots: list[str] | None = None, min_days: int = 7) -> dict:
    cfg = league_config()
    roots = roots or [p["root"] for p in cfg["universe"]["candidates"]]
    started = now_kst()
    out: dict = {"checked_at": iso(), "environment": "DEMO", "orders_sent": 0, "roots": {}, "account": {},
                 "notes": []}
    mst = master.download()
    out["master"] = mst
    rows = master.load(mst["day"])
    client = NHDemoClient()
    out["account_tag"] = client.account_tag
    try:
        client.authenticate()
        out["auth"] = "OK"
    except NHError as e:
        out["auth"] = f"FAILED: {e}"
        return _save(out)
    # ---- account (numeric only, no identifiers)
    try:
        dep = client.deposit_view()
        pos = client.positions()
        pend = client.orders(pending_only=True)
        today = client.orders()
        out["account"] = {"deposit": dep, "open_positions": len([p for p in pos if p["qty"]]),
                          "position_symbols": sorted({p["symbol"] for p in pos if p["qty"]}),
                          "pending_orders": len([o for o in pend if o["remaining"]]),
                          "orders_today": len(today),
                          "flat": not any(p["qty"] for p in pos) and not any(o["remaining"] for o in pend)}
    except NHError as e:
        out["account"] = {"error": str(e)}
    # ---- product details (group-wide query, filtered locally)
    details = {}
    try:
        for r in client.paged("product-detail", {"fut_opt_div_cd": "F", "prd_grp_cd": "", "exch_cd": "", "cur_cd": "",
                                                 "sett_cd": "", "prd_cd": "", "prd_nm": "", "nxt_key": ""}, max_pages=30):
            details[str(r.get("occurs1_prd_cd") or "").strip()] = r
    except NHError as e:
        out["notes"].append(f"product-detail failed: {e}")
    hours = {}
    try:
        for r in client.paged("market-operations", {"fut_opt_div_cd": "F", "prd_grp_cd": "", "exch_cd": "",
                                                    "cur_cd": "", "prd_cd": "", "prd_nm": "", "nxt_key": ""},
                              max_pages=30):
            hours[str(r.get("occurs1_prd_cd") or "").strip()] = r
    except NHError as e:
        out["notes"].append(f"market-operations failed: {e}")
    day = started.date()
    for root in roots:
        item: dict = {"status": "UNVERIFIED", "months": []}
        out["roots"][root] = item
        d = details.get(root)
        if d:
            item["spec"] = {"tick_size": num(d.get("occurs1_tick_unt")), "tick_value": num(d.get("occurs1_tick_val")),
                            "contract_unit": num(d.get("occurs1_ctr_unt")), "currency": d.get("occurs1_cur_cd"),
                            "margin_per_contract": num(d.get("occurs1_ctr_mrgn_amt")),
                            "delivery_div": d.get("occurs1_dlv_div"), "applied": d.get("occurs1_apl_dt")}
        h = hours.get(root)
        if h:
            item["hours_kst"] = {"trade": h.get("occurs1_trd_tm_inf"), "trade2": h.get("occurs1_trd_tm_inf_2"),
                                 "settle": h.get("occurs1_sett_pric_tm_inf")}
        chosen = None
        for c in candidate_codes(rows, root):
            m = {"code": c["code"], "exch": c["ExchName"], "yymm": c.get("yymm")}
            try:
                e = client.expiry(c["code"])
            except NHError as ex:
                m["expiry_error"] = str(ex)
                e = None
            if e:
                m["expiry"] = e.get("occurs1_exp_dt")
                m["first_notice"] = e.get("occurs1_fst_ntf_dt")
                deadlines = [datetime.strptime(e[f], "%Y%m%d").date() for f in ("occurs1_exp_dt", "occurs1_fst_ntf_dt")
                             if str(e.get(f) or "").strip().isdigit()]
                m["days_to_first_deadline"] = min((x - day).days for x in deadlines) if deadlines else None
                if chosen is None and m["days_to_first_deadline"] is not None and m["days_to_first_deadline"] > min_days:
                    chosen = m
                    m["selected"] = True
            item["months"].append(m)
        if chosen:
            item["contract"] = chosen["code"]
            item["exch"] = chosen["exch"]
            try:
                item["book"] = client.book(chosen["exch"], chosen["code"])
            except NHError as ex:
                item["book_error"] = str(ex)
            try:
                item["orderable_market"] = client.orderable(chosen["code"])
            except NHError as ex:
                item["orderable_error"] = str(ex)
            item["status"] = "LISTED" if item.get("spec") else "SPEC_MISSING"
        else:
            item["status"] = "NO_MONTH_BEYOND_WINDOW"
    out["calls"] = client.call_summary()
    return _save(out)


def _save(out: dict) -> dict:
    ts = now_kst().strftime("%Y%m%dT%H%M%S")
    path = REPORTS / "nh_checks" / f"nh_readonly_check_{ts}.json"
    write_json(path, out)
    out["_saved_to"] = str(path.relative_to(REPORTS.parent))
    return out
