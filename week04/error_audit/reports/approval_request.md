# 모의서버 테스트 승인 상태

## A. 읽기 전용 조회 — **승인·실행 완료 (2026-11-05 23:14~23:16 KST)**

사용자 승인("읽기 전용 실행") 후 [tools/live_readonly_tests.py](../tools/live_readonly_tests.py) 로 실행. 호출 33회(토큰 3, HTTP 27, WebSocket 키 1 + 메시지 5), 간격 ≥0.7초, 주문 0회. 결과 원본: [evidence/live_readonly_20261105/live_log.json](../evidence/live_readonly_20261105/live_log.json), [live_log_confirm.json](../evidence/live_readonly_20261105/live_log_confirm.json). 요약은 [test_matrix.csv](../test_matrix.csv) 의 EXECUTED 행.

| ID | 결과 | 발견 |
| --- | --- | --- |
| T-01/T-01b/T-01s | 1종목 배열·객체 모두 200·1행 | F01 보완 |
| T-02~T-08, T-02r, T-02s | 2종목 이상 → 200·빈 본문 9/9 | **F24 (신규, 제출 추천)** |
| T-05 | O1_K RT_FAIL, O1 RT_INIT | F14 확정 |
| T-06 | 동일 페이지 반복 반환 | F16 확정 |
| T-07 | 전일 주문 0건 | F20 확정 |
| T-09 | 마감 후에도 전일 월물최고가 | F05 확정 |
| T-10 | 401 EGW023 '접근토큰이 누락되었습니다' | F07 확정 |
| T-11 | 3/3 정상(장마감 후) | F10 미재현 |
| T-13 | MCL 08:00~07:00 | F19 |
| T-14 | 키 9개 = 명세, prd_cd='USD' | **F25 (신규)**, F18 |
| T-15 | 10KTB 증거금 ↔ 주문가능수량 정합 | 증거금 감사 |
| T-16 | cvs_div 1/2 → fx_psb_amt 만 상이 | F26 |

## A-2. 3차 장중 읽기 전용 탐색 — **실행 완료 (2026-11-06 09:16~09:19 KST)**

사용자 지시("계속 오류 진단 진행") 하에 [tools/live_readonly_round2.py](../tools/live_readonly_round2.py) 로 실행. HTTP 54회(토큰 2) + WebSocket 2세션(KA/KB, FA/FB 각 12초), 주문·토큰폐기 0회. 원본: [evidence/live_readonly_round2_20261106/live_log_r2.json](../evidence/live_readonly_round2_20261106/live_log_r2.json). 요약은 test_matrix.csv 의 R-xx 행. 신규 발견 F27(req_qty 무시), F28(국내 시세 입력 검증 부재), F30(오류 응답 문서 불일치), F31(누적손익 합계행 cur_cd); 보강 F06, F10, F13, F16, F25.

## B. 모의주문 — **승인·실행 완료 (2026-11-06 09:36 KST)**

사용자 승인("모의주문 승인") 후 [tools/paper_orders.py](../tools/paper_orders.py) 실행. 주문 10건(P-01 2, P-02 3, P-03 5 — 해외 지정가·정정·취소·STOP-M·취소, [tools/paper_orders_ovs.py](../tools/paper_orders_ovs.py)), 접수 확인 후 다음 단계, 재전송 0회. 최종 잔고 0·미체결 0([evidence/paper_orders_20261106/manual_verdict.json](../evidence/paper_orders_20261106/manual_verdict.json)). P-01 순손익 −6 USD(틱 2 + 수수료 4). P-02·P-03 체결 0, 수수료 0. 신규 발견 F32(국내 주문상태 코드 3 다의미), F33(국내 정정 행 원주문번호 공백), F34(건별체결량 0), F35(rsk_rt 0), F36(해외 정정·취소 이력 소멸); 보강 F08, F11(범위 축소), F12, F17(확정, STOP 포함), F25.

### 실행 전 계획(참고)

| ID | 종목 | 수량 | 유형 | 목적 | 예상 영향 | 청산 계획 |
| --- | --- | --- | --- | --- | --- | --- |
| P-01 | MCLZ26 (마이크로 WTI) | 1계약 | 시장가 매수 → 즉시 시장가 매도 | T-12(보유포지션만기조회 exec_pric 콤마), 보유 중 예수금 init_mrgn/mtn_mrgn/rsk_rt 스냅샷, 해외 잔고내역 필드 | 왕복 수수료 약 4 USD, 틱 손실 1~3 USD | 매수 체결 확인 → 조회 3건 → 즉시 반대 매도, 잔고 0·미체결 0 확인까지 종료 금지 |
| P-02 | A676C000 (10년국채) | 1계약 | 지정가 매수(현재가 −20틱) → 정정 1회 → 취소 | 정정·취소 후 주문내역 org_ord_no 연결·ord_div_cd 값(F11), 취소 행 cxl_qty, 국내 주문 중 예수금 증거금 차감 | 체결 없음 목표(체결 시 즉시 시장가 매도) | 취소 확인 후 미체결 0 확인 |

실행 조건: 주간 장중(국내 09:00~15:45, 해외 CME 정규장), 사용자의 명시 승인. 금지: 증거금 부족 유발, 반복 주문, 자동 재주문, 타임아웃 시 재전송(주문내역으로 접수 여부 먼저 확인).
