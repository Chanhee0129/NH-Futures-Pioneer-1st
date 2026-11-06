# 제보 초안 (제출 추천 24건)

양식: NH선물 공식 제보 양식은 공개 자료에서 확인되지 않아, 개발자센터 '문의하기' 항목(제목/API/환경/발생시각/요청/기대/실제/재현절차/영향/첨부)에 맞춘 공통 틀을 사용했습니다. **제출 전 팀 오류-문의 채널 최신 글과 중복 대조 필요(수동).** 계좌번호·키·IP 는 모두 제거했습니다.

---

## 1. [SDK] 해외_현재가 입력 모델 Iccurs1 단일 객체 → 배열 불가 (F01)
- API: `POST /trade/v1/overseas/price` / SDK `OverseasPriceInputBody`
- 환경: SDK v1.0.0 jar (GitHub main f667142), 정적 분석
- 요청(SDK): `OverseasPriceInputBody.builder().iccurs1(Iccurs1.builder().iccurs1_exch_cd("FCME").iccurs1_sym("MESZ26").build()).build()`
- 기대: REST 계약(배열)대로 `List<Iccurs1>` 직렬화, 2종목 이상 조회
- 실제: 필드 `iccurs1` 타입이 `OverseasPriceInputBody$Iccurs1`(단일) + `@JsonProperty("Iccurs1")` → `{"Iccurs1":{...}}` 객체만 전송 가능. API.md 도 "API 문서는 배열… SDK Builder 는 단일 객체" 라고 자인. DEMO 실측(T-01b, 11/05): 객체 형태도 서버가 수용하므로 1종목은 동작하나 2종목 이상은 표현 불가.
- 재현: jar 압축 해제 후 클래스 상수풀 확인(evidence/sdk_jar_input_models.txt)
- 영향: SDK 사용자는 다종목 현재가 불가, 시세 호출 수 증가
- 제안: `List<Iccurs1> iccurs1` 로 변경, 샘플 갱신
- 첨부: evidence/sdk_jar_input_models.txt, evidence/spec_detail_276_H.json

## 2. [문서] 해외_현재가 명세 객체/배열 3중 불일치 (F02)
- API: `POST /trade/v1/overseas/price` (개발자센터 apiId 276)
- 실제 서버: `{"Iccurs1":[{"iccurs1_exch_cd":"FCME","iccurs1_sym":"MESU26"}]}` → `{"Occurs1":[{...}],"nrec":"1"}` (REAL 2026-09-09, 제3자 캡처)
- 명세: 요청 Iccurs1 'Type -, 필수 아니오, 설명 객체', 요청 샘플 `"Iccurs1": {…}` (객체), Python 샘플도 객체(+미사용 변수 `Iccurs1 = "Iccurs1값"`). 응답 Occurs1 'Array[{Object}]' 이지만 응답 샘플은 `"Occurs1": {…}` (객체). Excel(SDK 인용)은 배열. 백엔드 IO 엔 비공개 입력 `nrec`(기본 1).
- 기대: 요청·응답 모두 배열로 일관, 다종목 규칙(최대 개수, 응답 순서, 부분 실패) 명시
- 제안: 필수 Y·Array 로 정정, 샘플 수정, 다종목 규칙 추가
- 첨부: evidence/spec_detail_276_H.json, evidence/ioformat_276_H.json

## 3. [문서] 오류코드 문서 3종 불일치 (F07)
- 대상: 개발자센터 오류코드 페이지(=정의서 다운로드 Excel 원본 141행) vs SDK ERROR_CODES.md(오류코드_정의서.xlsx 인용) vs 정의서 전사(164코드)
- 실제: `EGW023` 페이지='접근 토큰이 누락되었습니다.(Authorization 헤더가 누락)' / xlsx='유효하지 않은 토큰입니다.'(헤더 누락은 `EGW021`). **실측(T-10, 2026-11-05 23:14 KST, DEMO)**: Authorization 없이 국내_현재가 호출 → HTTP 401 `{"errorCode":"EGW023","errorMessage":"접근토큰이 누락되었습니다: Authorization.","errorStatus":401,"errorPath":"/trade/v1/domestic/price"}` → SDK ERROR_CODES.md 가 틀림. 오류 본문 구조는 어느 문서에도 없음. 페이지에만 있는 코드 13개(EAU023/025/030, ERC000/002/008, ETR001/018/023/029, EMG_001, ESTAT003), xlsx 에만 있는 코드 다수(EG041~049, EGW000~015 …, EST02~08). 주문오류 코드 자릿수 페이지 `00052` vs xlsx `52`. `5039 `(후행 공백) 중복 2건.
- 영향: EGW023 수신 시 조치 분기 불가, ETR023 등 미기재 코드 처리 불가
- 제안: 단일 소스 통합, 자릿수 규칙 명시
- 첨부: evidence/error_codes_web_devcenter.json

## 4. [명세≠응답] 해외_주문 성공 err_cd '00000' (F08)
- API: `POST /trade/v1/overseas/order`, DEMO, 2026-11-02 09:39 KST, MESZ26 시장가 1계약
- 실제: HTTP 200 `ord_no=0000000032, err_cd="00000"`. SDK ERROR_CODES.md 는 `0 | 정상처리`. 팀 구현이 '0'만 성공으로 판단해 거부로 분류 → 포지션 1계약 잔고에서 발견 후 수동 복구(재현 2회: 주문 32·33).
- 기대: 문서에 성공 코드 '00000'(5자리 0패딩) 및 국내(msg_cd 빈 문자열)와의 차이 명시
- 첨부: week03 results/demo_roundtrip_20261102/run_manifest.json (zip), docs/DEMO_VALIDATION.md

## 5. [명세≠응답] 국내_차트(분) occurs1_rt 항상 빈 문자열 (F04)
- API: `POST /trade/v1/domestic/chart-minute`, DEMO 2026-10-27~30 (25,235행) + REAL 2026-09-09 (제3자 10건)
- 요청: `{"nght_tp":"1","sym":"A676C000","inq_strt_dt":"20261030","inq_ed_dt":"20261030","strt_tm":"084500","ed_tm":"235959","req_qty":"9999","dcnt":"1","cidx_yn":"0","nxt_key":"99999999","fut_cidx_exp_mod":"0"}`
- 실제: 모든 행 `"occurs1_rt": ""` (diff_rt 는 채워짐). 야간 포함.
- 기대: 등락률 값 또는 '미제공' 표기
- 첨부: evidence/replay_checks.json, week02/results/*/cutoff_data.json

## 6. [서버 의심] 국내_현재가 월물최고가·최저가가 당일 고저가 미반영 (F05)
- API: `POST /trade/v1/domestic/price` (+ price-night), DEMO 2026-10-30 11:44~15:21 KST 15회, REAL 2026-09-09(제3자)
- 실제: A676C000 `high_pric=108.13`, `life_high_pric=107.89`, `high_pric_dt=20261027`(10/27 일봉 고가와 일치). A656C000 103.51 > 103.39. REAL 야간 A7569000 `low_pric 1340.10 < life_low_pric 1342.70`. 현재가 vs 현재가(야간) 월물최고가 1554.90 vs 1545.90.
- 실측(T-09, 2026-11-05 23:14 KST, 장 마감 7.5시간 후): A676C000 `high_pric=109.19`, `life_high_pric=108.74`, `high_pric_dt=20261104`; A656C000 103.69 > 103.63 — 마감 후에도 전일 값.
- 기대: 월물최고가 ≥ 당일 고가 (또는 '전일까지 기준'·주/야간 산정 범위 명시)
- 첨부: evidence/replay_checks.json

## 7. [명세≠응답] 해외_차트 응답 sym 빈값 (F06)
- API: `/trade/v1/overseas/chart-daily`, `/chart-minute`. REAL 2026-09-09(제3자 6건), DEMO 2026-11-02 MCLZ26 30회
- 실제: `cidx_yn=0` → `"sym": ""`, `cidx_yn=1` → `"sym": "MESU26"`. `exch_cd` 는 항상 채워짐.
- 기대: 요청 종목코드 반환(명세 응답 필드 sym, 조건 없음)
- 첨부: evidence/replay_checks.json

## 8. [명세≠응답] 국내_호가 cum_trd_amt '11453180.' (F03)
- API: `POST /trade/v1/domestic/price-bid`, DEMO 2026-10-30, 10,366회 중 7,004회(67.6%)
- 실제: 소수부가 0 이면 `"11453180."` 로 소수점만 남음(그 외 `"7441969.8"`)
- 기대: 완전한 숫자 표기
- 첨부: evidence/replay_checks.json

## 9. [문서] SDK 문서·모델 필수/기본값 불일치 (F09)
- 국내_호가 exch_cd/sym: 웹 Y / SDK API.md N / jar null 허용. 국내_신규주문 ord_pric: 웹 N / SDK Y. 해외_보유포지션만기조회 nxt_key 기본: 웹 '공백' / SDK '000'. 국내_차트(분) req_qty 최대: 웹 2000 / SDK 9999.
- 제안: SDK 문서를 최신 명세로 재생성
- 첨부: evidence/sdk_jar_input_models.txt, tools/sdk_vs_web.py 출력

## 10. [문서] 국내_주문내역 요청/응답 동명 필드·명칭 불일치 (F11)
- API: `POST /trade/v1/domestic/order-history`, DEMO 2026-10-27~30, 11-06 + DEMO 2026-09-09(제3자)
- 실제: 신규 행 `occurs1_ord_div_cd="1", occurs1_ord_div_nm="정상"`; 정정 행 `"2"/"정정"`, 취소 행 `"3"/"취소"`(P-02) → 코드는 응답 명세와 일치하나 명칭 '정상'≠'신규'. `occurs1_pric_cnd_cd="2"/"시장가"`, `"1"/"지정가"` 로 실제 사용, `occurs1_exch_rcv_tm="152300269"`
- 명세: 요청 ord_div_cd '0:전체, 1:거부, 2:오류'(응답과 동명이의), pric_cnd_cd '(미사용)', exch_rcv_tm 'HHMMSS'(길이 9)

## 11. [문서] 해외_주문 요청 필수 표기 모순 (F13)
- sym 필수 N + '필수입력', org_ord_no 필수 Y + 기본 0 + '정정·취소 필수입력', 차트 inq_ed_dt '조건 적용 시 시작일 필수' 등 8필드. SDK jar 는 sym nullable, org_ord_no non-null.
- 제안: 조건부 필수 표기 도입, 신규주문 org_ord_no='0' 규칙 명시

## 12. [명세≠응답] 국내 주문/체결 WebSocket 코드 O1_K 서버 거부 (F14)
- SDK API.md 표 'O1_K' / 개발자센터 명세 207 경로 `/trade/v1/O1_K`·샘플 'O1' / 소켓 안내 'O1' / 해외(190)도 'O1'
- 실측(T-05, 2026-11-05 23:14 KST, DEMO WebSocket, 주문 없음): session_init INIT_SUCCESS 후 `{"header":{"api_ver":"1","action":"A"},"body":{"action_code":"O1_K"}}` → `{"code":"RT_FAIL","msg":"예외 발생 허용된 action_code가 아닙니다."}`; `action_code:"O1"` → `{"code":"RT_INIT"}`. 해제(D)도 동일.
- 영향: SDK 문서대로 구현하면 국내 체결통보를 전혀 받지 못함
- 제안: SDK 표를 'O1'로 정정, 경로명(O1_K)과 action_code(O1) 관계·국내/해외 구분 규칙 명시

## 13. [서버 의심] 해외_현재가 2종목 이상 요청 시 HTTP 200·빈 본문 (F24)
- API: `POST /trade/v1/overseas/price`, DEMO, 2026-11-05 23:14~23:16 KST (CME 정규장, 1종목 가격 수신 확인)
- 요청: `{"Iccurs1":[{"iccurs1_exch_cd":"FCME","iccurs1_sym":"MESZ26"},{"iccurs1_exch_cd":"FCME","iccurs1_sym":"MNQZ26"}]}`
- 실제: HTTP 200, 응답 헤더 `Content-Length: 0`(Content-Type 없음), 본문 빈 문자열, errorCode 없음. 3종목, 거래소 혼합(FCME+FSGX), 순서 변경, 동일 종목 중복, 유효+잘못된 종목, `nrec:"2"` 명시, 10분 후 재시도, 다른 조합(MCLZ26+MGCZ26) 모두 동일 — **9/9**. 1종목(배열/객체)은 3/3 정상(`nrec:"1"`, Occurs1 1행).
- 기대: 배열 응답(Occurs1 n행, nrec n) 또는 명시적 오류코드. 명세·마스터·SDK 어디에도 '1종목만 가능' 없음
- 영향: 다종목 전략이 200 을 성공으로 오인 후 JSON 파서 예외 또는 빈 데이터 진행
- 제안: 다종목 처리 구현 또는 '1건만 허용' 명시 + 2건 이상 시 오류코드 반환
- 첨부: evidence/live_readonly_20261105/live_log.json, live_log_confirm.json
- 중복 주의: 기존 제보 '해외 현재가 잘못된 거래소 코드 빈 줄'(D08)과 증상 계열이 같을 수 있으나 트리거(유효 종목 2개)가 다름

## 14. [명세≠응답] 국내_차트(분) nxt_key 마지막 페이지 순환 (F16)
- API: `POST /trade/v1/domestic/chart-minute`, DEMO 2026-11-05 23:14 KST
- 요청: 11/05 분봉 `req_qty:"9999"`, `nxt_key:"99999999"` → 응답 `nrec:"411"`, 411행(154500→084500), `nxt_key:"20261105084500"` → 같은 값으로 재요청 → **동일 411행·동일 nxt_key**
- 명세: '응답 데이터가 요청 건수를 초과하는 경우 … 응답에서 받은 값을 재요청에 사용'. 종료 표식 정의 없음(해외 차트는 32자리 9 반환)
- 영향: nxt_key 유무로 종료를 판단하면 무한 루프·중복 데이터
- 제안: 마지막 페이지 종료 표식(해외와 통일) 및 규칙 명시

## 15. [문서] 주문내역 API 는 당일 주문만 반환 — 미문서화 (F20)
- API: `/trade/v1/domestic/order-history`, `/trade/v1/overseas/order-history`, DEMO 2026-11-05 23:14 KST
- 실제: 전체 조건(국내 trd_tm_div_cd 0, 해외 inq_div 0) 조회 → 둘 다 `nrec:"0000"`. 10/30(국내 2건), 11/02(해외 2건) 체결 주문 미포함. 요청에 조회일자 없음(백엔드 inq_dt 비공개)
- 영향: 익일 재시작 시 전일 체결·미체결 대조 불가
- 제안: '당일 주문만 조회' 명시 또는 조회일자 입력 공개

## 16. [명세≠응답] 해외_주문가능수량 prd_cd 에 'USD' (F25)
- API: `POST /trade/v1/overseas/orderable-quantity`, DEMO 2026-11-05 23:14 KST
- 요청: `{"sym":"MCLZ26","glb_ord_tp_cd":"1","ord_pric":"0","stop_pric":""}`
- 실제: `"prd_cd":"USD","cur_cd":"USD"` (명세: prd_cd 품목코드 길이 10). 나머지 8개 키는 명세와 일치
- 기대: `prd_cd:"MCL"`
- 제안: 응답 필드 매핑 수정 (재현 1회, 추가 재현 권장)

## 17. [명세≠응답] 차트 API req_qty 미적용 (F27)
- API: 국내_차트(일)/(분), 해외_차트(일)/(분), DEMO 2026-11-06 09:17 KST
- 요청: `req_qty:"5"` (국내 일봉 10/01~11/06, 국내 분봉 11/06, 해외 일봉 MESZ26, 해외 분봉 MCLZ26 dcnt 1)
- 실제: 국내 일봉 nrec 24(전체), 국내 분봉 32(전체), 해외 일봉 0027(전체), 해외 분봉 0495 + 2페이지 0004 — 요청건수와 무관하게 전체(해외는 약 495행 단위) 반환. 국내는 nxt_key 재요청 시 동일 페이지(F16)
- 명세: req_qty '기본 300건 (최대 2000/9999건)', nxt_key '응답 데이터가 요청 건수를 초과하는 경우' 사용
- 제안: req_qty 적용 또는 '요청건수 미적용·페이지 크기 고정' 명시
- 중복 주의: 기존 제보 D01(국내 분봉 2000 상한)·D12(해외 차트 실제 상한)는 상한 관련, 본 건은 소량 요청 무시

## 18. [명세≠응답] 국내 시세 API 입력 검증 부재 (F28)
- API: 국내_현재가, 국내_호가, DEMO 2026-11-06 09:17 KST
- 실제: `{"sym":"ZZZZ9999"}` → HTTP 200, 51개 응답 필드 전부 `""` (오류코드 없음). `{"sym":"A676C000","exch_cd":"XXX"}` → 200, 정상 주간 호가(exch_cd 무시). 해외 대조군: 해외_호가 `exch_cd:"CME"` → 400 EMG_001
- 기대: 오류코드 페이지의 ETR029/EMG_001 처럼 400 + 코드
- 영향: 종목코드 오타가 빈 데이터로 전파, 야간(NDV) 오타가 주간 데이터로 대체
- 제안: 국내 시세 입력 검증 추가

## 19. [문서] 실측 오류 응답과 문서 불일치 (F30)
- DEMO 2026-11-06 09:17 KST, 오류 경로 9종
- 미기재 코드: `req_qty:"20000"` → 400 **ETR015** '필드 [req_qty] 값은 10000 값보다 작아야합니다.' (페이지·정의서 모두 없음, 명세 최대 2000/9999 와도 불일치)
- 문구/상태 상이: GET 호출 → 400 ERC002 '오류가 발생 하였습니다. 관리자에게 문의 하세요.'(문서 '허용되지 않는 HTTP Method 전송'); 해외 호가 exch_cd 'CME' → EMG_001 '[]종목을 찾을 수 없습니다. [PIBO7012@fts]'(문서 '[%s] 거래소를 찾을 수 없습니다.')
- 본문 타입 혼재: appsecret 누락 → EAU030 `"errorStatus":"BAD_REQUEST"`(문자열), 다른 오류는 숫자 400/401/403/415; errorPath 가 내부 경로 `/v1/oauth2/token`
- 일치 확인: ETR023, ERC000(415), ESTAT003, EG047(401), EGW016(403), EAU023, EGW053
- 제안: 전체 코드 문서화, errorStatus 타입·errorPath 통일, 오류 본문 구조 명세화

## 20. [명세≠응답] 국내_주문내역 주문상태 코드 '3' 다의미 (F32)
- API: `POST /trade/v1/domestic/order-history`, DEMO 2026-11-06 09:36 KST, 모의주문(승인) 10년국채 1계약
- 절차: 지정가 매수 76 @109.11(미체결) → 정정 77 @109.12 → 취소 78. 단계별 주문내역
- 실제: 76 `ord_sts "3"`/`ord_sts_nm "미체결"` → 정정 후 `"3"`/`"정정완료"`(rem 0, mod_qty 1); 77 `"3"`/`"미체결"` → 취소 후 `"3"`/`"정정완료"`(cxl_qty 1); 78 `"3"`/`"취소완료"`. 세 행 모두 코드 3
- 명세: ord_sts '1:접수, 3:확인, 4:부분체결, 6:전체체결, 8:자동취소, 9:거부'; ord_sts_nm '접수, 확인, 체결, 취소, 거부'
- 영향: 명세 코드만으로 살아있는 주문 식별 불가. 감사 스크립트가 ord_sts∈{1,3,4}를 미체결로 간주해 포지션 0·잔량 0 상태를 '미체결 3건'으로 판정(실제 영향)
- 제안: 정정완료/취소완료 종료 코드 추가 또는 rem_ord_qty 기준 판정 규칙·상태명 집합 문서화

## 21. [명세≠응답] 국내 정정주문 행의 원주문번호 공백 (F33)
- API: `/trade/v1/domestic/modify` → `/trade/v1/domestic/order-history`, DEMO 2026-11-06 09:36 KST
- 요청: `{"sym":"A676C000","trd_div":"1","ord_tp_cd":"1","ord_qty":"1","ord_pric":"109.12","exec_cnd_cd":"1","org_ord_no":"0000000076"}` → `ord_no 0000000077`
- 실제: 주문내역 77 행 `occurs1_org_ord_no ""`. 신규 76 행은 자기 번호, 취소 78 행은 `0000000077`(정상)
- 영향: 정정 체인 복원 불가 → 수량 보존·미체결 추적을 주문내역만으로 할 수 없음
- 제안: 정정 행에 원주문번호 기록

## 22. [명세≠응답] 건별체결량 항상 0 (F34)
- API: 국내·해외 주문내역, DEMO. 해외 1971/1972(1계약 전량 체결): `occurs1_exec_qty "0000001"`, `occurs1_per_exec_qty "0000000"`(exec_no 1079/1080). 국내 10/27~30 10계약 체결 행: per_exec_qty 0, ptt_exec_cnt 0
- 제안: 값 채우거나 '미제공' 표기

## 23. [문서] 해외 REST 주문 DAY 고정 미문서화 (F17)
- P-01 주문내역: `occurs1_ord_div "0"`(DAY), `occurs1_ord_ed_dt "20261106"`. 요청에 유효구분 필드 없음(백엔드 glb_ord_div_cd 비공개 기본 0). 명세 응답엔 GTC/GTD 정의, FAQ 는 STOP 주문 '서버 보관'만 언급
- 제안: 'REST 주문은 당일(DAY) 유효' 명시 또는 유효구분 입력 공개

## 24. [명세≠응답] 해외_주문내역에서 정정·취소된 주문 이력 소멸 (F36)
- API: `POST /trade/v1/overseas/order-history` (+ `/overseas/order` qt_div_cd 2·3), DEMO 2026-11-06 09:52~09:53 KST, 모의주문(승인) MCLZ26 1계약
- 절차: 지정가 매수 1973 @90.77(미체결) → 정정 1974 @90.78(`org_ord_no 1973`) → 취소 1975(`org 1974`) → STOP-M 매도 1976 @90.57 → 취소 1977. 각 단계 후 inq_div 0·3 조회, 종료 후 inq_div 0/1/2/3/4·주문오류내역 조회
- 실제: 정정 직후 1973 행 소멸(1974만 존재, org/mo_ord_no 1973 으로 체인은 유지). 취소 직후 1974·1975 소멸. STOP 취소 후 1976·1977 소멸. 모든 조회구분에서 당일 행은 체결된 1971/1972 뿐(nrec 0002), 주문오류 0건. 취소 주문번호 1975/1977 은 어느 응답에도 없음
- 명세: inq_div '0.전체 1.주문 2.체결 3.미체결 4.미체결(지정청산)', 응답 qt_tp '1:신규, 2:정정, 3:취소', cxl_qty·mod_qty, ord_sts '8:자동취소' — 취소·정정 이력을 전제로 한 필드들이 정의돼 있으나 실제로는 반환되지 않음. 국내는 정정완료/취소완료 행이 남음
- 영향: 취소 요청이 타임아웃되거나 응답이 유실되면 '취소가 됐는지'를 주문내역으로 확인할 수 없음(미체결 목록이 비었다는 간접 추정만 가능). 주문번호 체인·수량 보존 감사 불가, 국내와 동작 불일치
- 제안: 종료 주문을 상태와 함께 '전체' 조회에 유지하거나 일자 지정 이력 조회 제공
