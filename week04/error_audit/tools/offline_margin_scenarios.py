"""Offline margin / risk-management audit (section 6).

Uses only (a) official field definitions from the web spec (apiId 223 국내 예수금, 265 해외 예수금,
241 국내 품목별세부정보, 271 해외 주문가능수량, 234 국내 주문가능수량), (b) the official risk
disclosure clauses (PD07) and (c) saved DEMO account responses (sanitised). It checks arithmetic
identities that the field names imply and flags every rule that the official material does not
define. It never assumes forced liquidation timing or that a margin-call API exists.

Usage: python -X utf8 -I offline_margin_scenarios.py <out_json>
"""
import json
import sys
from decimal import Decimal as D

OUT = sys.argv[1]

DEFINITIONS = {
    "개시(위탁)증거금": {"국내": "deposit.init_mrgn_tot_amt (위탁증거금총액금액) / product-detail.occurs1_init_mrgn (개시증거금, 예 '21.75%') / occurs1_ctr_init_mrgn (계약당 개시증거금액, 원)",
                   "해외": "deposit.init_mrgn (위탁증거금) / 해외 품목별세부정보 공개 명세에는 증거금 필드 없음(백엔드 IO 에만 occurs1_mrgn_rt, occurs1_ctr_mrgn_amt, occurs1_mtn_mrgn 존재·비공개)",
                   "source": "apidev spec 223/241/265/275 + ioformat 275"},
    "유지증거금": {"국내": "deposit.mtn_mrgn_tam_amt / product-detail.occurs1_mtn_mrgn ('14.50%')", "해외": "deposit.mtn_mrgn", "source": "spec 223/241/265"},
    "추가증거금": {"국내": "deposit.adt_mrgn_tot_amt + adt_mrgn_ocu_div_nm (추가증거금발생구분명, 관측값 '발생 없음')", "해외": "deposit.adt_mrgn",
               "rule": "손익산출 후 예탁평가액이 유지증거금 수준보다 작은 경우 개시증거금 수준으로 추가증거금 납부 (futures.co.kr 국내/해외 거래가이드 05.일일정산)", "source": "futures.co.kr content=1010200/1020200"},
    "예탁평가액": {"국내": "deposit.dps_aset_tot_amt (당일예탁자산금액) / dy_dps_aset_amt", "해외": "deposit.dps_aset_amt (예탁자산평가금액), tot_acc_aset_wth_amt", "source": "spec 223/265"},
    "주문가능금액/수량": {"국내": "deposit.ord_psb_tot_amt; orderable-quantity.ord_psb_qty/cls_psb_qty/tot_psb_qty/ord_psb_amt", "해외": "deposit.ord_psb_amt; orderable-quantity.new_buy_ord_psb_qty/buy_cls_psb_qty/buy_ord_psb_qty(=신규+청산) 등", "source": "spec 223/234/265/271"},
    "증거금 부족 상태": {"국내": "주문오류코드 52 주문증거금총액 부족, 53 주문증거금현금 부족, 50 매도.추가증거금발생으로 인하여 신규주문 불가, 850 사후증거금계좌가 추가증거금이 발생. 청산주문만 가능", "해외": "20118 new order restricted due to insufficient available balance, 50029 Insufficient margin, 90230 Shortage of available funds", "source": "apidev 오류코드 페이지(주문오류 ERROR)"},
    "신규주문 제한 / 청산주문 허용": {"rule": "오류코드 850 문구가 '추가증거금 발생 시 청산주문만 가능'을 암시. 공식 API 문서에는 상태 플래그 없음(adt_mrgn_ocu_div_nm 문자열만). 모의환경 구현 여부 미확인", "source": "오류코드 850; spec 223"},
    "마진콜 통지 방식": {"rule": "REST/WebSocket 명세에 마진콜 통지 API 없음. 위험고지서(PD07) 4항: 회사가 추가예탁을 요구하면 회사가 정한 기한까지 예탁. 통지 채널은 API 문서에 정의되지 않음", "source": "PD07 4항; spec 전수"},
    "강제청산(임의처분) 조건": {"rule": "PD07 5항: ①기한 내 미예탁 ②시세 급변으로 장중 위탁계좌잔고가 일정수준 이하로 하락 — 회사가 동의 없이 미결제약정 전부/일부 임의처분, ②는 당일 장중에도 가능. '일정수준'(위험률 %)·시점은 공개 자료에 수치 없음", "source": "PD07 5항"},
    "LME": {"rule": "개발자센터 API 목록(49개)에 LME 전용 API 없음. 해외 현재가 명세 예시만 'LME 선물: FLME' 언급. 마스터 파일 8종 중 LME 파일 없음", "source": "apidev menu, master list"},
}

UNDEFINED_IN_OFFICIAL_DOCS = [
    "모의환경의 증거금률이 실제와 다를 수 있다는 문구만 있고(모의거래 안내), 모의 계좌의 개시/유지증거금 적용 여부·강제청산 구현 여부는 공개 자료에 없음",
    "장중 임의처분(강제청산) 발동 위탁계좌잔고 '일정수준'의 수치(위험률)와 체크 주기",
    "추가증거금 납부 기한(회사가 정하는 기한)과 통지 채널",
    "해외 통화별 증거금 합산·환산 시점(ref_exrt) 및 교차상품 증거금 상쇄(스프레드/헤지) 규칙",
    "해외 품목별 증거금(개시/유지) 조회 API: 백엔드 IO 에는 있으나 공개 명세에서 제외",
]

# ---- saved DEMO snapshots (sanitised) ------------------------------------------------
SNAPSHOTS = [
    {"env": "DEMO 해외", "when": "2026-11-02T00:40:52Z (week03 postcheck, flat after MES round trip)",
     "deposit": {"cur_cd": "USD", "cls_pl_amt": "-0000000000000000006.250", "fee": "00000000000000000004.000", "fut_fee": "00000000000000000004.000", "etc_fee": "00000000000000000000.000", "dps_aset_amt": "00000000000000099989.750", "ord_psb_amt": "00000000000000099989.750"},
     "identity_checks": {"dps_aset_amt == 100000 + cls_pl_amt - fee": str(D("100000") + D("-6.250") - D("4.000")), "observed": "99989.750"}},
    {"env": "DEMO 국내 (제3자 캡처, 2026-09-09, flat after 1 USD-futures round trip)",
     "deposit": {"dps_csh_amt": "100000000.000", "fee": "1380.000", "cls_amt": "99998620.000", "ord_psb_tot_amt": "99998620.000", "init_mrgn_tot_amt": "0.000", "mtn_mrgn_tam_amt": "0.000", "adt_mrgn_tot_amt": "0.000", "adt_mrgn_ocu_div_nm": "발생 없음", "nxd_stl_tot_amt": "-1380.000"},
     "identity_checks": {"ord_psb_tot_amt == dps_csh_amt - fee": str(D("100000000") - D("1380")), "observed": "99998620.000", "note": "포지션 0 이므로 증거금 0 은 정합. 보유 중 스냅샷은 없음 → 증거금 차감 검증 불가(승인 목록)."}},
    {"env": "DEMO 국내 주문가능수량 (팀 캡처 2026-10-30, flat)", "orderable": {"ord_psb_qty": "30", "cls_psb_qty": "0", "tot_psb_qty": "30", "ord_psb_amt": "100000000.000", "sym": "A676C000", "ord_pric": "108.02"},
     "identity_checks": {"implied_per_contract_margin = ord_psb_amt / ord_psb_qty": str((D("100000000") / D("30")).quantize(D("1"))), "note": "10년국채선물 계약당 개시증거금(product-detail occurs1_ctr_init_mrgn) 과 비교 필요. 2026-10-30 기준 product-detail 응답은 저장돼 있지 않음 → 승인 목록(읽기 전용)."}},
]

# ---- synthetic scenarios (no server) ---------------------------------------------------
def pct(s):
    return D(s.strip("%")) / D(100)


synthetic = []
# S1: 국내 코스피200 선물 1계약, product-detail 2026-09-09 실측치 사용 (init 21.75%, mtn 14.50%, 계약당 59,816,850원)
init_rt, mtn_rt, ctr_init = pct("21.75%"), pct("14.50%"), D("59816850")
equity = D("100000000")
for px_move_pct in (D("0"), D("-0.05"), D("-0.10"), D("-0.30")):
    contract_value = ctr_init / init_rt           # 역산 명목가치
    pnl = contract_value * px_move_pct
    eq = equity + pnl
    mtn_level = contract_value * mtn_rt
    synthetic.append({"scenario": "S1 국내 KOSPI200 1계약 보유, 가격변동 %s" % px_move_pct, "contract_notional_est": str(contract_value.quantize(D("1"))), "pnl": str(pnl.quantize(D("1"))), "equity_after": str(eq.quantize(D("1"))),
                      "maintenance_level": str(mtn_level.quantize(D("1"))), "below_maintenance": eq < mtn_level,
                      "expected_api_signal_if_below": "deposit.adt_mrgn_tot_amt > 0 and adt_mrgn_ocu_div_nm != '발생 없음' (명세는 값 집합을 정의하지 않음)",
                      "forced_liquidation": "NOT ASSUMED — PD07 5항 조건·수준 비공개, 모의서버 구현 미확인"})
# S2: 해외 MES 1계약 — 해외 품목별 증거금은 공개 API 로 조회 불가
synthetic.append({"scenario": "S2 해외 MESZ26 1계약", "problem": "공개 명세의 해외 품목별세부정보(275)에는 증거금 필드가 없고, 백엔드 IO 포맷에만 occurs1_mrgn_rt/occurs1_ctr_mrgn_amt/occurs1_mtn_mrgn 이 비공개(policyPrivateF=Y)로 존재. 주문가능수량(271) 백엔드에도 init_mrgn/buy_ctr_mrgn/sel_ctr_mrgn 이 비공개. 따라서 API 사용자는 해외 증거금을 역산(ord_psb_amt / new_buy_ord_psb_qty)으로만 추정 가능.",
                  "observed": "2026-11-02 DEMO MCLZ26: new_buy_ord_psb_qty=94, (예탁 ~99,989.75 USD) → 계약당 약 1,063 USD 로 역산. 공식 증거금표(futures.co.kr content=3000017)는 스크립트 로딩이라 수치 미확보 → 비교 불가",
                  "classification": "NEEDS_POLICY_CLARIFICATION / DOCUMENTATION_CANDIDATE (해외 증거금 조회 수단 미제공)"})

json.dump({"definitions": DEFINITIONS, "undefined_in_official_docs": UNDEFINED_IN_OFFICIAL_DOCS, "saved_snapshots": SNAPSHOTS, "synthetic": synthetic,
           "safety": "no live calls; no order generation; forced-liquidation never assumed"}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("margin audit written:", OUT, "| synthetic rows:", len(synthetic))
