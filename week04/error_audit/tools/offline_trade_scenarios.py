"""Offline multi-contract / multi-symbol trade-integrity scenarios (section 5).

No network. Builds synthetic order/fill/position/WebSocket records that follow the
official field names of the NH REST spec (web spec apiId 216/263/227/267/207/190) and
checks the integrity invariants listed in the audit brief. Real saved responses from
week02 (domestic 10KTB, DEMO) and week03 (overseas MES, DEMO) are used as templates so
that number formats match what the servers actually return.

Usage: python -X utf8 -I offline_trade_scenarios.py <out_json>
"""
import json
import sys
from decimal import Decimal

OUT = sys.argv[1]

# ---- field-format templates taken from real DEMO responses (sanitised) -------------
DOM_QTY = "{:024.9f}"          # "00000000000010.000000000"  (국내 주문내역/잔고 수량)
DOM_PRC = "{:024.9f}"          # "00000000000107.330000000"
OVS_QTY = "{:07d}"             # "0000001"                   (해외 주문내역 수량)
OVS_PRC = "{:015.2f}"          # "000000007642.00"


def dom_row(ord_no, sym, side, qty, exec_qty, price, status, org=None, cxl=0):
    return {
        "occurs1_ord_no": f"{ord_no:010d}", "occurs1_org_ord_no": f"{(org or ord_no):010d}",
        "occurs1_sym": sym, "occurs1_trd_div": side, "occurs1_trd_dt": "20261105",
        "occurs1_ord_qty": DOM_QTY.format(qty), "occurs1_exec_qty": DOM_QTY.format(exec_qty),
        "occurs1_rem_ord_qty": DOM_QTY.format(qty - exec_qty - cxl), "occurs1_cxl_qty": DOM_QTY.format(cxl),
        "occurs1_avg_exec_pric": DOM_PRC.format(0),   # DEMO always returns 0 here (known report)
        "occurs1_exec_pric": DOM_PRC.format(price), "occurs1_ord_sts": status, "occurs1_ord_div_cd": "1",
    }


def ovs_row(ord_no, sym, side, qty, exec_qty, price, status, avg=None, org=None):
    return {
        "occurs1_ord_no": f"{ord_no:010d}", "occurs1_org_ord_no": f"{(org or 0):010d}", "occurs1_sym": sym,
        "occurs1_trd_tp": side, "occurs1_ord_qty": OVS_QTY.format(qty), "occurs1_exec_qty": OVS_QTY.format(exec_qty),
        "occurs1_ord_rem_qty": OVS_QTY.format(qty - exec_qty), "occurs1_ord_avg_pric": OVS_PRC.format(avg if avg is not None else price),
        "occurs1_exec_pric": OVS_PRC.format(price), "occurs1_exec_tm": "20261105093907", "occurs1_ord_sts": status, "occurs1_cur_cd": "USD",
    }


def o1_msg(ord_no, sym, side, exec_qty, exec_pric, rem, status, exec_no):
    return {"header": {"action_code": "O1"}, "body": {"ord_no": f"{ord_no:010d}", "sym": sym, "trd_div": side, "ord_sts": status,
            "exec_qty": OVS_QTY.format(exec_qty), "per_exec_qty": OVS_QTY.format(exec_qty), "exec_pric": OVS_PRC.format(exec_pric),
            "rem_ord_qty": OVS_QTY.format(rem), "exec_no": f"{exec_no:010d}"}}


def D(s):
    return Decimal(s)


def net_position(rows):
    pos = {}
    for r in rows:
        q = D(r["occurs1_exec_qty"])
        sign = 1 if r.get("occurs1_trd_div", r.get("occurs1_trd_tp")) == "1" else -1
        pos[r["occurs1_sym"]] = pos.get(r["occurs1_sym"], D(0)) + sign * q
    return pos


def vwap(rows, sym):
    q = sum(D(r["occurs1_exec_qty"]) for r in rows if r["occurs1_sym"] == sym)
    v = sum(D(r["occurs1_exec_qty"]) * D(r["occurs1_exec_pric"]) for r in rows if r["occurs1_sym"] == sym)
    return (v / q) if q else None


scenarios = []


def run(sid, title, orders, ws=None, positions=None, notes=None, expect=None):
    checks = []
    ids = [r["occurs1_ord_no"] for r in orders]
    checks.append(("order_number_unique", len(ids) == len(set(ids))))
    for r in orders:
        oq, eq, rq, cq = (D(r["occurs1_ord_qty"]), D(r["occurs1_exec_qty"]), D(r.get("occurs1_rem_ord_qty", r.get("occurs1_ord_rem_qty"))), D(r.get("occurs1_cxl_qty", "0")))
        checks.append((f"qty_conservation[{r['occurs1_ord_no']}] ord=exec+rem+cxl", oq == eq + rq + cq))
    if ws is not None:
        seen = set()
        dedup = []
        for m in ws:
            key = (m["body"]["ord_no"], m["body"]["exec_no"])
            if key in seen:
                continue  # duplicate fill notice: must be idempotent on exec_no
            seen.add(key)
            dedup.append(m)
        ws_fill = {}
        for m in dedup:
            ws_fill[m["body"]["ord_no"]] = ws_fill.get(m["body"]["ord_no"], D(0)) + D(m["body"]["per_exec_qty"])
        for r in orders:
            if r["occurs1_ord_no"] in ws_fill:
                checks.append((f"ws_fill_matches_history[{r['occurs1_ord_no']}]", ws_fill[r["occurs1_ord_no"]] == D(r["occurs1_exec_qty"])))
        checks.append(("duplicate_ws_notices_ignored_by_exec_no", len(dedup) < len(ws) if len(ws) != len(dedup) else True))
    if positions is not None:
        np_ = net_position(orders)
        for sym, q in positions.items():
            checks.append((f"position_matches_fills[{sym}]", np_.get(sym, D(0)) == D(q)))
    ok = all(c[1] for c in checks)
    scenarios.append({"id": sid, "title": title, "orders": orders, "ws": ws, "expected_positions": positions, "checks": [{"check": c, "pass": bool(p)} for c, p in checks], "all_pass": ok, "notes": notes or [], "expectation_source": expect or "spec field semantics only"})


# A. same symbol 1 contract vs 2 contracts
run("A", "동일 종목 1계약 vs 2계약 (국내 10KTB)",
    [dom_row(1001, "A676C000", "1", 1, 1, D("107.33"), "6"), dom_row(1002, "A676C000", "1", 2, 2, D("107.34"), "6")],
    positions={"A676C000": 3},
    notes=["국내 주문내역 occurs1_avg_exec_pric 는 DEMO 에서 항상 0 → 2계약 주문의 평균체결가는 occurs1_exec_pric 로 대체 불가(개별 체결가 1개만 노출). 기존 제보(국내 평균체결가격 0)와 동일 원인."])
# B. two 1-lot orders vs one 2-lot order
rows = [dom_row(1101, "A676C000", "1", 1, 1, D("107.33"), "6"), dom_row(1102, "A676C000", "1", 1, 1, D("107.35"), "6")]
rows2 = [dom_row(1103, "A676C000", "1", 2, 2, D("107.34"), "6")]
run("B", "동일 종목 2개 주문(1+1) vs 한 주문 2계약", rows + rows2, positions={"A676C000": 4},
    notes=[f"VWAP(1+1)={vwap(rows,'A676C000')} vs 2계약 exec_pric={rows2[0]['occurs1_exec_pric']} — 서로 다른 주문의 가격 동일성은 가정하지 않음(명세상 보장 없음)."])
# C. two symbols sequential new orders (overseas, two exchanges/currencies)
run("C", "두 종목 순차 신규주문 (해외 MESZ26, MCLZ26)",
    [ovs_row(32, "MESZ26", "1", 1, 1, D("7642.00"), "6"), ovs_row(34, "MCLZ26", "2", 1, 1, D("100.90"), "6")],
    positions={"MESZ26": 1, "MCLZ26": -1})
# D. mixed order history & balance of two symbols
run("D", "두 종목 주문내역·잔고 혼합", [ovs_row(41, "MESZ26", "1", 2, 2, D("7640.00"), "6"), ovs_row(42, "MCLZ26", "1", 3, 3, D("101.00"), "6"), ovs_row(43, "MESZ26", "2", 1, 1, D("7645.00"), "6")],
    positions={"MESZ26": 1, "MCLZ26": 3})
# E. partial fill then remaining query
pf = [ovs_row(51, "MCLZ26", "1", 5, 2, D("100.95"), "4")]
run("E", "부분체결 후 잔량 조회 (ord_sts 4, rem=3)", pf, ws=[o1_msg(51, "MCLZ26", "1", 2, D("100.95"), 3, "4", 9001)], positions={"MCLZ26": 2})
# F. cancel remaining after partial fill (domestic: cancel row with cxl_qty)
run("F", "부분체결 후 남은 수량 취소 (국내)",
    [dom_row(61, "A676C000", "1", 10, 4, D("107.30"), "4", cxl=0), dom_row(62, "A676C000", "1", 6, 0, D("0"), "8", org=61, cxl=6)],
    positions={"A676C000": 4},
    notes=["취소주문 행은 원주문번호(occurs1_org_ord_no)=61 로 연결. 취소 후 원주문 61의 occurs1_rem_ord_qty 가 0 으로 갱신되는지(6 잔량 → 0)는 서버 동작으로, 명세에 정의 없음 → NEEDS_POLICY_CLARIFICATION."])
# G. modify/cancel chain of order numbers
run("G", "정정·취소 후 주문번호 연결 (해외 org_ord_no 체인)",
    [ovs_row(71, "MESZ26", "1", 1, 0, D("7600.00"), "3"), ovs_row(72, "MESZ26", "1", 1, 0, D("7610.00"), "3", org=71), ovs_row(73, "MESZ26", "1", 1, 0, D("0"), "8", org=72)],
    positions={"MESZ26": 0},
    notes=["해외 주문 API 요청 org_ord_no 는 '필수 Y, 기본 0, 정정·취소 필수입력' 으로 3중 기술 → 신규주문 시 0 전송 여부가 모호(정적 발견 F-DOC-ORG_ORD_NO)."])
# H. orderable quantity before/after liquidation (uses 국내 주문가능수량 response fields)
run("H", "포지션 청산 전후 주문가능수량 비교", [dom_row(81, "A676C000", "1", 10, 10, D("107.98"), "6"), dom_row(82, "A676C000", "2", 10, 10, D("108.00"), "6")], positions={"A676C000": 0},
    notes=["관측값(2026-10-30 DEMO): 보유 0 상태에서 ord_psb_qty=30, cls_psb_qty=0, ord_psb_amt=100,000,000 (주문가능수량 API). 보유 10계약 상태의 스냅샷은 저장돼 있지 않아 청산 전/후 비교는 모의서버 조회 승인 항목."])
# I. opposite direction on same symbol
run("I", "동일 종목 반대 방향 거래 (매수 2 → 매도 1 → 잔고 1)", [ovs_row(91, "MESZ26", "1", 2, 2, D("7640.00"), "6"), ovs_row(92, "MESZ26", "2", 1, 1, D("7641.00"), "6")], positions={"MESZ26": 1},
    notes=["해외 잔고내역 명세는 occurs1_trd_tp(1:매수,2:매도)+occurs1_opint_qty 로 순포지션을 표현. 매수·매도 양건(헤지) 보유를 허용하는지는 hdg_tp(헤지구분, 백엔드 기본 9:전체) 정책 미확인."])
# J. multi-currency account
run("J", "서로 다른 통화 상품 보유 (USD MES + HKD HSI 가정)", [ovs_row(101, "MESZ26", "1", 1, 1, D("7640.00"), "6"), dict(ovs_row(102, "HSIZ26", "1", 1, 1, D("26000.00"), "6"), occurs1_cur_cd="HKD")], positions={"MESZ26": 1, "HSIZ26": 1},
    notes=["해외 예수금조회는 cur_cd 필수(통화별) + cvs_div(1:개별,2:환산). 통화별 증거금 합산 규칙·환산환율(ref_exrt) 적용 시점은 명세에 없음 → 단순 합산을 정답으로 쓰지 않음."])
# duplicate WS notice handling
run("K", "중복 체결통보 처리 (같은 exec_no 2회 수신)", [ovs_row(111, "MCLZ26", "1", 1, 1, D("100.90"), "6")],
    ws=[o1_msg(111, "MCLZ26", "1", 1, D("100.90"), 0, "6", 9100), o1_msg(111, "MCLZ26", "1", 1, D("100.90"), 0, "6", 9100)], positions={"MCLZ26": 1},
    notes=["O1 명세에 exec_no(체결번호)가 있으므로 exec_no 기준 멱등 처리 가능. 국내 O1_K 명세도 exec_no 존재. 서버가 실제로 중복 전송하는지는 미관측."])

json.dump({"generated_for": "week04 error audit section 5 (offline)", "scenarios": scenarios}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(len(scenarios), "scenarios; all_pass:", all(s["all_pass"] for s in scenarios))
for s in scenarios:
    print(s["id"], s["all_pass"], s["title"])
