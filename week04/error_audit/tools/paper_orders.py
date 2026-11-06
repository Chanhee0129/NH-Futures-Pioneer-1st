"""Approved DEMO paper-order tests P-01 and P-02 (user approval 2026-11-06 "모의주문 승인").

Guards: DEMO host only; at most 2 (P-01) + 3 (P-02) order requests; every order is confirmed by
order-history before the next step; a request timeout never triggers a resend (order-history is
queried instead); the run refuses to finish while any position or pending order remains and
reports UNRESOLVED instead. All bodies are sanitised before being written.

Usage: python -X utf8 paper_orders.py <out_dir> [--only P-01|P-02]
"""
import datetime
import json
import pathlib
import sys
import time
from decimal import Decimal

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import live_readonly_round2 as R  # noqa: E402  (http/token/sanitise helpers; DEMO host constant)

OUT = pathlib.Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
ONLY = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None
assert R.HOST == "https://apidemo.futures.co.kr"
ORDER_CALLS = {"P-01": 0, "P-02": 0}
LIMITS = {"P-01": 2, "P-02": 3}
STATE = {"P-01": {}, "P-02": {}}


def now():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).isoformat(timespec="milliseconds")


def mark(test, **kw):
    STATE[test].update(kw)
    R.LOG.append({"test_id": test, "state": dict(STATE[test]), "at": now()})
    print("STATE", test, json.dumps(kw, ensure_ascii=False)[:300])


def order(test, path, body, hdr, note):
    if ORDER_CALLS[test] >= LIMITS[test]:
        raise SystemExit(f"{test}: order call limit {LIMITS[test]} reached — stopping (UNRESOLVED)")
    ORDER_CALLS[test] += 1
    st, b = R.http("POST", path, body, hdr, test_id=test, note="ORDER " + note)
    return st, b


def dec(s):
    try:
        return Decimal(str(s))
    except Exception:
        return None


# ------------------------------------------------------------------ P-01 overseas MCL
def ovs_orders(O):
    st, b = R.http("POST", "/trade/v1/overseas/order-history", {"nxt_key": "", "inq_div": "0", "prd_cd": "", "trd_div_cd": "0"}, O, test_id="P-01", note="order-history")
    return (b.get("Occurs1") or []) if isinstance(b, dict) else None


def ovs_position(O):
    st, b = R.http("POST", "/trade/v1/overseas/open-interest", {"nxt_key": ""}, O, test_id="P-01", note="open-interest")
    rows = (b.get("Occurs1") or []) if isinstance(b, dict) else None
    if rows is None:
        return None, None
    qty = sum((dec(r.get("occurs1_opint_qty")) or Decimal(0)) * (1 if r.get("occurs1_trd_tp") == "1" else -1) for r in rows if r.get("occurs1_sym") == "MCLZ26")
    return qty, rows


def wait_fill(test, fetch, ord_no, tries=10):
    for i in range(tries):
        rows = fetch()
        if rows is None:
            continue
        row = next((r for r in rows if r.get("occurs1_ord_no") == ord_no), None)
        if row and row.get("occurs1_ord_sts") in ("6", "8", "9"):
            return row
        time.sleep(1.0)
    rows = fetch() or []
    return next((r for r in rows if r.get("occurs1_ord_no") == ord_no), None)


def p01(O):
    test = "P-01"
    qty0, rows0 = ovs_position(O)
    mark(test, pre_position=str(qty0))
    if qty0 is None or qty0 != 0:
        mark(test, aborted="pre-existing MCL position or read failure")
        return
    pend = [r for r in (ovs_orders(O) or []) if r.get("occurs1_sym") == "MCLZ26" and r.get("occurs1_ord_sts") in ("1", "3", "4")]
    if pend:
        mark(test, aborted="pending MCL orders exist")
        return
    R.http("POST", "/trade/v1/overseas/bid-price", {"exch_cd": "FCME", "sym": "MCLZ26"}, O, test_id=test, note="pre bid-price")
    R.http("POST", "/trade/v1/overseas/deposit", {"biz_dt": R.datetime.datetime.now().strftime("%Y%m%d"), "cur_cd": "USD", "cvs_div": "1"}, O, test_id=test, note="deposit before")
    body = {"qt_div_cd": "1", "sym": "MCLZ26", "trd_div_cd": "1", "glb_ord_tp_cd": "1", "ord_qty": "1", "ord_pric": "0", "stop_pric": "", "org_ord_no": "0"}
    mark(test, entry_intent=body, entry_sent_at=now())
    st, b = order(test, "/trade/v1/overseas/order", body, O, "market BUY 1 MCLZ26")
    ord_no = b.get("ord_no") if isinstance(b, dict) else None
    mark(test, entry_http=st, entry_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
    if not ord_no:
        # timeout or error: never resend; look for a new MCL order instead
        time.sleep(2)
        rows = ovs_orders(O) or []
        new = [r for r in rows if r.get("occurs1_sym") == "MCLZ26" and r.get("occurs1_trd_tp") == "1"]
        if not new:
            mark(test, result="entry not accepted (no row); nothing to unwind")
            return
        ord_no = new[0]["occurs1_ord_no"]
        mark(test, entry_recovered_ord_no=ord_no)
    row = wait_fill(test, lambda: ovs_orders(O), ord_no)
    mark(test, entry_row=R.sanitise(row))
    qty, rows = ovs_position(O)
    mark(test, position_after_entry=str(qty))
    if qty and qty > 0:
        # holding snapshots (the actual purpose of P-01)
        R.http("POST", "/trade/v1/overseas/deposit", {"biz_dt": R.datetime.datetime.now().strftime("%Y%m%d"), "cur_cd": "USD", "cvs_div": "1"}, O, test_id=test, note="deposit WHILE HOLDING")
        R.http("POST", "/trade/v1/overseas/open-interest-expiry", {"nxt_key": "", "und_sym": "", "inq_dy_cnt": ""}, O, test_id=test, note="open-interest-expiry WHILE HOLDING (T-12 exec_pric format)")
        R.http("POST", "/trade/v1/overseas/orderable-quantity", {"sym": "MCLZ26", "glb_ord_tp_cd": "1", "ord_pric": "0", "stop_pric": ""}, O, test_id=test, note="orderable WHILE HOLDING")
        R.http("POST", "/trade/v1/overseas/cumulative-pl", {"nxt_key": "", "inq_strt_dt": "20261106", "inq_ed_dt": "20261106", "prd_cd": "", "cvs_cur_cd": "USD", "cur_cd": ""}, O, test_id=test, note="cumulative-pl WHILE HOLDING")
        exit_body = {"qt_div_cd": "1", "sym": "MCLZ26", "trd_div_cd": "2", "glb_ord_tp_cd": "1", "ord_qty": str(int(qty)), "ord_pric": "0", "stop_pric": "", "org_ord_no": "0"}
        mark(test, exit_intent=exit_body, exit_sent_at=now())
        st, b = order(test, "/trade/v1/overseas/order", exit_body, O, "market SELL to flatten")
        xno = b.get("ord_no") if isinstance(b, dict) else None
        mark(test, exit_http=st, exit_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
        if not xno:
            time.sleep(2)
            rows = ovs_orders(O) or []
            sells = [r for r in rows if r.get("occurs1_sym") == "MCLZ26" and r.get("occurs1_trd_tp") == "2"]
            xno = sells[0]["occurs1_ord_no"] if sells else None
            mark(test, exit_recovered_ord_no=xno)
        if xno:
            xrow = wait_fill(test, lambda: ovs_orders(O), xno)
            mark(test, exit_row=R.sanitise(xrow))
    elif qty == 0 and row and row.get("occurs1_ord_sts") in ("1", "3", "4"):
        # unfilled market order still pending: cancel it (counts as the 2nd order call)
        cbody = {"qt_div_cd": "3", "sym": "MCLZ26", "trd_div_cd": "1", "glb_ord_tp_cd": "1", "ord_qty": "1", "ord_pric": "0", "stop_pric": "", "org_ord_no": ord_no}
        st, b = order(test, "/trade/v1/overseas/order", cbody, O, "CANCEL unfilled entry")
        mark(test, cancel_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
    time.sleep(1.5)
    qty, rows = ovs_position(O)
    pend = [r for r in (ovs_orders(O) or []) if r.get("occurs1_sym") == "MCLZ26" and r.get("occurs1_ord_sts") in ("1", "3", "4")]
    R.http("POST", "/trade/v1/overseas/deposit", {"biz_dt": R.datetime.datetime.now().strftime("%Y%m%d"), "cur_cd": "USD", "cvs_div": "1"}, O, test_id=test, note="deposit after")
    mark(test, final_position=str(qty), final_pending=len(pend), result=("FLAT_VERIFIED" if qty == 0 and not pend else "UNRESOLVED"))


# ------------------------------------------------------------------ P-02 domestic 10KTB
def dom_orders(D):
    st, b = R.http("POST", "/trade/v1/domestic/order-history", {"trd_div": "0", "exec_div": "0", "trd_tm_div_cd": "1", "ord_div_cd": "0", "nxt_key": ""}, D, test_id="P-02", note="order-history")
    return (b.get("Occurs1") or []) if isinstance(b, dict) else None


def dom_position(D):
    st, b = R.http("POST", "/trade/v1/domestic/open-interest", {"nxt_key": ""}, D, test_id="P-02", note="open-interest")
    rows = (b.get("Occurs1") or []) if isinstance(b, dict) else None
    if rows is None:
        return None
    return sum((dec(r.get("occurs1_opint_qty")) or Decimal(0)) * (1 if r.get("occurs1_trd_div") == "1" else -1) for r in rows if r.get("occurs1_sym") == "A676C000")


def p02(D):
    test = "P-02"
    pos0 = dom_position(D)
    mark(test, pre_position=str(pos0))
    if pos0 is None or pos0 != 0:
        mark(test, aborted="pre-existing 10KTB position or read failure")
        return
    live = [r for r in (dom_orders(D) or []) if r.get("occurs1_ord_sts") in ("1", "3", "4")]
    if live:
        mark(test, aborted="pending domestic orders exist")
        return
    st, q = R.http("POST", "/trade/v1/domestic/price-bid", {"sym": "A676C000", "exch_cd": "KSP"}, D, test_id=test, note="pre quote")
    bid = dec(q.get("Occurs1", [{}])[0].get("occurs1_bid_best_pric")) if isinstance(q, dict) else None
    if not bid:
        mark(test, aborted="no bid quote")
        return
    px1 = (bid - Decimal("0.20")).quantize(Decimal("0.01"))
    px2 = (bid - Decimal("0.19")).quantize(Decimal("0.01"))
    R.http("POST", "/trade/v1/domestic/deposit", {"biz_dt": R.datetime.datetime.now().strftime("%Y%m%d")}, D, test_id=test, note="deposit before")
    body = {"sym": "A676C000", "trd_div": "1", "ord_tp_cd": "1", "ord_qty": "1", "ord_pric": f"{px1}", "exec_cnd_cd": "1"}
    mark(test, bid=str(bid), limit_price=str(px1), entry_intent=body, entry_sent_at=now())
    st, b = order(test, "/trade/v1/domestic/order", body, D, f"limit BUY 1 @ {px1} (bid-0.20, expected to rest)")
    ord_no = b.get("ord_no") if isinstance(b, dict) else None
    mark(test, entry_http=st, entry_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
    if not ord_no:
        time.sleep(2)
        rows = dom_orders(D) or []
        cand = [r for r in rows if r.get("occurs1_sym") == "A676C000" and r.get("occurs1_ord_sts") in ("1", "3", "4", "6")]
        if not cand:
            mark(test, result="entry not accepted; nothing to unwind")
            return
        ord_no = cand[0]["occurs1_ord_no"]
        mark(test, entry_recovered_ord_no=ord_no)
    time.sleep(1.5)
    rows = dom_orders(D) or []
    row = next((r for r in rows if r.get("occurs1_ord_no") == ord_no), None)
    mark(test, entry_row=R.sanitise(row))
    if row and row.get("occurs1_ord_sts") == "6":
        mark(test, note="limit order filled unexpectedly -> flatten with market sell")
        st, b = order(test, "/trade/v1/domestic/order", {"sym": "A676C000", "trd_div": "2", "ord_tp_cd": "2", "ord_qty": "1", "ord_pric": "0", "exec_cnd_cd": "1"}, D, "market SELL flatten")
        mark(test, flatten_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
    else:
        # while pending: margin / orderable snapshots
        R.http("POST", "/trade/v1/domestic/deposit", {"biz_dt": R.datetime.datetime.now().strftime("%Y%m%d")}, D, test_id=test, note="deposit WHILE ORDER PENDING")
        R.http("POST", "/trade/v1/domestic/orderable-quantity", {"ord_sts": "1", "sym": "A676C000", "trd_div": "1", "ord_pric": f"{px1}"}, D, test_id=test, note="orderable WHILE ORDER PENDING")
        mbody = {"sym": "A676C000", "trd_div": "1", "ord_tp_cd": "1", "ord_qty": "1", "ord_pric": f"{px2}", "exec_cnd_cd": "1", "org_ord_no": ord_no}
        mark(test, modify_intent=mbody)
        st, b = order(test, "/trade/v1/domestic/modify", mbody, D, f"MODIFY price -> {px2}")
        mno = b.get("ord_no") if isinstance(b, dict) else None
        mark(test, modify_http=st, modify_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
        time.sleep(1.5)
        rows = dom_orders(D) or []
        mark(test, rows_after_modify=R.sanitise([r for r in rows if r.get("occurs1_sym") == "A676C000"]))
        live = [r for r in rows if r.get("occurs1_sym") == "A676C000" and r.get("occurs1_ord_sts") in ("1", "3", "4")]
        target = (mno if mno and any(r.get("occurs1_ord_no") == mno for r in live) else (live[0]["occurs1_ord_no"] if live else None))
        if target:
            cbody = {"sym": "A676C000", "trd_div": "1", "ord_qty": "1", "org_ord_no": target}
            mark(test, cancel_intent=cbody)
            st, b = order(test, "/trade/v1/domestic/cancel", cbody, D, f"CANCEL org_ord_no={target}")
            mark(test, cancel_http=st, cancel_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
        else:
            mark(test, note="no live order found to cancel")
    time.sleep(1.5)
    rows = dom_orders(D) or []
    mark(test, rows_final=R.sanitise([r for r in rows if r.get("occurs1_sym") == "A676C000"]))
    live = [r for r in rows if r.get("occurs1_sym") == "A676C000" and r.get("occurs1_ord_sts") in ("1", "3", "4")]
    pos = dom_position(D)
    R.http("POST", "/trade/v1/domestic/deposit", {"biz_dt": R.datetime.datetime.now().strftime("%Y%m%d")}, D, test_id=test, note="deposit after")
    mark(test, final_position=str(pos), final_pending=len(live), result=("FLAT_VERIFIED" if pos == 0 and not live else "UNRESOLVED"))


def main():
    keys = R.load_keys()
    dom = R.token("domestic", keys)
    ovs = R.token("overseas", keys)
    D = {"Authorization": f"Bearer {dom}"}
    O = {"Authorization": f"Bearer {ovs}"}
    try:
        if ONLY in (None, "P-01"):
            p01(O)
        if ONLY in (None, "P-02"):
            p02(D)
    finally:
        json.dump(R.LOG, open(OUT / "paper_orders_log.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        json.dump(STATE, open(OUT / "paper_orders_state.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("RESULT", {k: v.get("result") or v.get("aborted") for k, v in STATE.items()}, "order calls", ORDER_CALLS)


if __name__ == "__main__":
    main()
