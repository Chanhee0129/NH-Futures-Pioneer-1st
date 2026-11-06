"""Approved DEMO overseas paper-order test P-03 (user approval 2026-11-06 "해외도 진행해줘").

MCLZ26: limit BUY 1 @ bid-0.30 (expected to rest) -> snapshots -> MODIFY (qt_div_cd 2) -> CANCEL (qt_div_cd 3)
-> optional STOP-M SELL 1 @ last-0.50 -> CANCEL. Max 7 order calls (incl. emergency flatten).
Same guards as paper_orders.py: confirm by order-history before each step, never resend on timeout,
refuse to finish while a position or live order remains (reports UNRESOLVED), sanitise before saving.

Usage: python -X utf8 paper_orders_ovs.py <out_dir> [--no-stop]
"""
import datetime
import json
import pathlib
import sys
import time
from decimal import Decimal

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import live_readonly_round2 as R  # noqa: E402

OUT = pathlib.Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
DO_STOP = "--no-stop" not in sys.argv
assert R.HOST == "https://apidemo.futures.co.kr"
SYM = "MCLZ26"
TEST = "P-03"
CALLS = [0]
LIMIT = 7
STATE = {}


def now():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).isoformat(timespec="milliseconds")


def mark(**kw):
    STATE.update(kw)
    R.LOG.append({"test_id": TEST, "state": {k: kw[k] for k in kw}, "at": now()})
    print("STATE", json.dumps(kw, ensure_ascii=False)[:400])


def order(body, O, note):
    if CALLS[0] >= LIMIT:
        raise SystemExit("order call limit reached — UNRESOLVED")
    CALLS[0] += 1
    return R.http("POST", "/trade/v1/overseas/order", body, O, test_id=TEST, note="ORDER " + note)


def dec(s):
    try:
        return Decimal(str(s))
    except Exception:
        return None


def orders(O):
    st, b = R.http("POST", "/trade/v1/overseas/order-history", {"nxt_key": "", "inq_div": "0", "prd_cd": "", "trd_div_cd": "0"}, O, test_id=TEST, note="order-history")
    return (b.get("Occurs1") or []) if isinstance(b, dict) else None


def unfilled(O):
    st, b = R.http("POST", "/trade/v1/overseas/order-history", {"nxt_key": "", "inq_div": "3", "prd_cd": "", "trd_div_cd": "0"}, O, test_id=TEST, note="order-history inq_div=3 (미체결)")
    return (b.get("Occurs1") or []) if isinstance(b, dict) else None


def position(O):
    st, b = R.http("POST", "/trade/v1/overseas/open-interest", {"nxt_key": ""}, O, test_id=TEST, note="open-interest")
    rows = (b.get("Occurs1") or []) if isinstance(b, dict) else None
    if rows is None:
        return None
    return sum((dec(r.get("occurs1_opint_qty")) or Decimal(0)) * (1 if r.get("occurs1_trd_tp") == "1" else -1) for r in rows if r.get("occurs1_sym") == SYM)


def live_rows(rows):
    return [r for r in rows if r.get("occurs1_sym") == SYM and (dec(r.get("occurs1_ord_rem_qty")) or Decimal(0)) > 0 and r.get("occurs1_ord_sts") not in ("6", "8", "9")]


def row_of(rows, no):
    return next((r for r in rows if r.get("occurs1_ord_no") == no), None)


def deposit(O, note):
    R.http("POST", "/trade/v1/overseas/deposit", {"biz_dt": datetime.datetime.now().strftime("%Y%m%d"), "cur_cd": "USD", "cvs_div": "1"}, O, test_id=TEST, note=note)


def flatten_if_needed(O, label):
    pos = position(O)
    if pos and pos != 0:
        side = "2" if pos > 0 else "1"
        st, b = order({"qt_div_cd": "1", "sym": SYM, "trd_div_cd": side, "glb_ord_tp_cd": "1", "ord_qty": str(abs(int(pos))), "ord_pric": "0", "stop_pric": "", "org_ord_no": "0"}, O, f"EMERGENCY market flatten ({label})")
        mark(**{f"flatten_{label}": R.sanitise(b) if isinstance(b, dict) else str(b)[:200]})
        time.sleep(2)
    return position(O)


def main():
    keys = R.load_keys()
    ovs = R.token("overseas", keys)
    O = {"Authorization": f"Bearer {ovs}"}
    pos0 = position(O)
    mark(pre_position=str(pos0))
    if pos0 is None or pos0 != 0 or live_rows(orders(O) or []):
        mark(aborted="pre-existing position or live order")
        return
    st, q = R.http("POST", "/trade/v1/overseas/bid-price", {"exch_cd": "FCME", "sym": SYM}, O, test_id=TEST, note="pre quote")
    bid, last = dec(q.get("bid_pric_1")) if isinstance(q, dict) else None, dec(q.get("last_pric")) if isinstance(q, dict) else None
    if not bid or not last:
        mark(aborted="no quote")
        return
    px1 = (bid - Decimal("0.30")).quantize(Decimal("0.01"))
    px2 = (bid - Decimal("0.29")).quantize(Decimal("0.01"))
    deposit(O, "deposit before")
    # 1. limit buy, expected to rest
    body = {"qt_div_cd": "1", "sym": SYM, "trd_div_cd": "1", "glb_ord_tp_cd": "2", "ord_qty": "1", "ord_pric": f"{px1}", "stop_pric": "", "org_ord_no": "0"}
    mark(bid=str(bid), last=str(last), limit_price=str(px1), entry_intent=body, entry_sent_at=now())
    st, b = order(body, O, f"limit BUY 1 @ {px1}")
    ord_no = b.get("ord_no") if isinstance(b, dict) else None
    mark(entry_http=st, entry_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
    if not ord_no:
        time.sleep(2)
        rows = orders(O) or []
        cand = [r for r in rows if r.get("occurs1_sym") == SYM and r.get("occurs1_trd_tp") == "1" and r.get("occurs1_ord_tp") == "2"]
        if not cand:
            mark(result="entry not accepted; nothing to unwind")
            return
        ord_no = cand[0]["occurs1_ord_no"]
        mark(entry_recovered_ord_no=ord_no)
    time.sleep(1.5)
    rows = orders(O) or []
    mark(entry_row=R.sanitise(row_of(rows, ord_no)), unfilled_view=R.sanitise(unfilled(O)))
    if (row_of(rows, ord_no) or {}).get("occurs1_ord_sts") == "6":
        mark(note="limit filled unexpectedly -> flatten")
        flatten_if_needed(O, "after_entry")
    else:
        # 2. snapshots while resting
        deposit(O, "deposit WHILE ORDER RESTING")
        R.http("POST", "/trade/v1/overseas/orderable-quantity", {"sym": SYM, "glb_ord_tp_cd": "2", "ord_pric": f"{px1}", "stop_pric": ""}, O, test_id=TEST, note="orderable WHILE ORDER RESTING")
        position(O)
        # 3. modify price
        mbody = {"qt_div_cd": "2", "sym": SYM, "trd_div_cd": "1", "glb_ord_tp_cd": "2", "ord_qty": "1", "ord_pric": f"{px2}", "stop_pric": "", "org_ord_no": ord_no}
        mark(modify_intent=mbody)
        st, b = order(mbody, O, f"MODIFY {ord_no} -> @ {px2}")
        mno = b.get("ord_no") if isinstance(b, dict) else None
        mark(modify_http=st, modify_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
        time.sleep(1.5)
        rows = orders(O) or []
        mark(rows_after_modify=R.sanitise([r for r in rows if r.get("occurs1_sym") == SYM]), unfilled_after_modify=R.sanitise(unfilled(O)))
        live = live_rows(rows)
        target = mno if (mno and row_of(rows, mno) and row_of(rows, mno) in live) else (live[0]["occurs1_ord_no"] if live else None)
        if target:
            tr = row_of(rows, target) or {}
            cbody = {"qt_div_cd": "3", "sym": SYM, "trd_div_cd": "1", "glb_ord_tp_cd": "2", "ord_qty": "1", "ord_pric": str(dec(tr.get("occurs1_ord_pric")) or px2), "stop_pric": "", "org_ord_no": target}
            mark(cancel_intent=cbody)
            st, b = order(cbody, O, f"CANCEL {target}")
            mark(cancel_http=st, cancel_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
            time.sleep(1.5)
            rows = orders(O) or []
            mark(rows_after_cancel=R.sanitise([r for r in rows if r.get("occurs1_sym") == SYM]), unfilled_after_cancel=R.sanitise(unfilled(O)))
            if live_rows(rows):
                mark(note="order still live after cancel; retrying cancel on original number once")
                alt = ord_no if target != ord_no else (mno or ord_no)
                st, b = order(dict(cbody, org_ord_no=alt), O, f"CANCEL retry {alt}")
                mark(cancel_retry_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
                time.sleep(1.5)
        else:
            mark(note="no live order found to cancel (possibly filled) -> check position")
            flatten_if_needed(O, "no_live")
    # 5. optional STOP-M sell register + cancel (only when flat and nothing live)
    pos = position(O)
    rows = orders(O) or []
    if DO_STOP and pos == 0 and not live_rows(rows):
        st, q = R.http("POST", "/trade/v1/overseas/bid-price", {"exch_cd": "FCME", "sym": SYM}, O, test_id=TEST, note="quote before STOP")
        last = dec(q.get("last_pric")) if isinstance(q, dict) else last
        stop = (last - Decimal("0.50")).quantize(Decimal("0.01"))
        sbody = {"qt_div_cd": "1", "sym": SYM, "trd_div_cd": "2", "glb_ord_tp_cd": "3", "ord_qty": "1", "ord_pric": "0", "stop_pric": f"{stop}", "org_ord_no": "0"}
        mark(stop_intent=sbody)
        st, b = order(sbody, O, f"STOP-M SELL 1 stop @ {stop}")
        sno = b.get("ord_no") if isinstance(b, dict) else None
        mark(stop_http=st, stop_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
        time.sleep(1.5)
        rows = orders(O) or []
        srow = row_of(rows, sno) if sno else None
        if not srow:
            cand = [r for r in rows if r.get("occurs1_sym") == SYM and r.get("occurs1_trd_tp") == "2" and r.get("occurs1_ord_tp") == "3"]
            srow = cand[0] if cand else None
            sno = srow["occurs1_ord_no"] if srow else None
        mark(stop_row=R.sanitise(srow), unfilled_with_stop=R.sanitise(unfilled(O)))
        if sno and srow and srow.get("occurs1_ord_sts") not in ("6", "8", "9"):
            c2 = {"qt_div_cd": "3", "sym": SYM, "trd_div_cd": "2", "glb_ord_tp_cd": "3", "ord_qty": "1", "ord_pric": "0", "stop_pric": f"{stop}", "org_ord_no": sno}
            mark(stop_cancel_intent=c2)
            st, b = order(c2, O, f"CANCEL STOP {sno}")
            mark(stop_cancel_resp=R.sanitise(b) if isinstance(b, dict) else str(b)[:200])
            time.sleep(1.5)
            rows = orders(O) or []
            mark(rows_after_stop_cancel=R.sanitise([r for r in rows if r.get("occurs1_sym") == SYM]))
        pos = flatten_if_needed(O, "after_stop")
        rows = orders(O) or []
    pend = live_rows(rows)
    deposit(O, "deposit after")
    mark(final_position=str(pos), final_live=len(pend), unfilled_final=R.sanitise(unfilled(O)), result=("FLAT_VERIFIED" if pos == 0 and not pend else "UNRESOLVED"))


if __name__ == "__main__":
    try:
        main()
    finally:
        json.dump(R.LOG, open(OUT / "paper_orders_ovs_log.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        json.dump(STATE, open(OUT / "paper_orders_ovs_state.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("RESULT", STATE.get("result") or STATE.get("aborted"), "order calls", CALLS[0])
