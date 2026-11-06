# NH선물 REST API 오류 제보 정리 (team-10, 2026-11-06)

> 대상: 모의(DEMO) 서버 `apidemo.futures.co.kr`, 개발자센터 명세 49개 API, 공식 Java SDK v1.0.0. 모든 실측은 승인된 읽기 전용 조회와 모의주문 10건(잔고 0 확인)으로 수행했고 실계좌 호출은 없습니다. 계좌번호·키·토큰은 전부 마스킹했습니다.

## 요약

| 구분 | 건수 |
| --- | --- |
| 후보 총계 | 35 |
| 확인된 독립 오류 (CONFIRMED) | **24** |
| 제출 추천 | **24** |
| 서버 버그 의심 / 정책 확인 / 미재현 | 2 / 5 / 1 |
| 기존 제보 중복(제외) | 3 |

### 제보 가치 상위 5

| 순위 | ID | 한 줄 요약 | 근거 |
| --- | --- | --- | --- |
| 1 | F24 | 해외_현재가 Iccurs1 에 종목을 2개 이상 넣으면(유효 종목만이어도) HTTP 200 에 본문이 비어 있음(Content-Length 0, Content-Type 없음) — 다종목 조회가 오류 신호 없이 조용히 실패 | DEMO 실측 9/9 재현, 대조군 3/3 정상. REAL 미확인 |
| 2 | F08 | 해외_주문 응답 err_cd 가 성공 시 '00000'(5자리 0패딩)으로 반환되어 SDK 오류문서의 '0 정상처리'와 불일치 → 성공 주문을 거부로 오판하는 사고 발생 | DEMO 실주문 2건에서 관측 |
| 3 | F32 | 국내_주문내역 occurs1_ord_sts 가 '미체결·정정완료·취소완료' 세 상태에 모두 '3'을 반환해 명세(1:접수,3:확인,4:부분체결,6:전체체결,8:자동취소,9:거부)와 상태명 집합(접수,확인,체결,취소,거부)으로는 살아있는 주문과 끝난 주문을 구분할 수 없음 | DEMO 모의주문 3건 실측(승인 하) + 해외 대조 |
| 4 | F36 | 해외_주문내역이 정정으로 대체된 원주문·취소된 주문·취소/정정 주문 자체를 모든 조회구분(inq_div 0 전체/1 주문/2 체결/3 미체결/4)에서 반환하지 않아 당일 주문 이력(주문번호 1973~1977)이 API 로 복원 불가 | DEMO 모의주문 5건·조회 6종 실측 |
| 5 | F16 | 국내_차트(분)/(일) 페이징 미작동: req_qty 를 무시하고 전부 반환(5건 요청→32/24행), nxt_key 는 마지막 페이지에서도 값(첫 봉 시각)을 반환하며 그 값으로 재요청하면 동일 페이지를 다시 돌려줘 무한 순환 | DEMO 실측 2회 + 저장 로그 |

### 제출 전 체크

- [ ] 팀 오류-문의 채널 최신 글과 중복 대조 (기존 제보 15건과는 대조 완료 → `duplicate_index.json`)
- [ ] 제보 양식에 맞춰 `reports/submission_drafts.md` 의 항목 복사
- [ ] 증거 파일 첨부 (`evidence/` 하위 경로는 각 항목에 기재)

---

## 제출 추천 오류 상세

각 항목: 무엇이 문제인지 → 명세는 뭐라고 하는지 → 실제로 어떻게 나오는지 → 재현 방법 → 영향 → 제안 순서입니다.

### 해외 시세 — 다종목 조회·차트

#### 1. [F24] 해외_현재가 Iccurs1 에 종목을 2개 이상 넣으면(유효 종목만이어도) HTTP 200 에 본문이 비어 있음(Content-Length 0, Content-Type 없음) — 다종목 조회가 오류 신호 없이 조용히 실패

- **상태**: 🟠 서버 버그 의심 · **심각도**: 🔴 높음 · **재현**: 9회 · **최초 관측**: 2026-11-05T23:14:04+09:00 (DEMO)
- **API**: 해외_현재가 POST /trade/v1/overseas/price
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=124&a=276&v=1)
- **명세 원문**: 명세: Iccurs1 '객체'(F02), 응답 Occurs1 'Array[{Object}]', nrec 처리건수. 백엔드 IO: 비공개 입력 nrec(요청건수) 기본 '1'. 다종목 규칙 없음.
- **요청**: `T-02 {"Iccurs1":[{"iccurs1_exch_cd":"FCME","iccurs1_sym":"MESZ26"},{"iccurs1_exch_cd":"FCME","iccurs1_sym":"MNQZ26"}]} 외 T-03(3종목), T-04(FCME+FSGX), T-05x(순서 변경), T-06x(동일 종목 중복), T-07x(유효+XXXX99), T-08(2종목+nrec="2"), T-02r(10분 후 재시도), T-02s(MCLZ26+MGCZ26). 대조군 T-01/T-01b/T-01s(1종목 배열·객체)`
- **기대 동작**: 공식 규칙 없음. 최소한 배열 응답(Occurs1 n행, nrec n) 또는 명시적 오류코드
- **실제 응답**: 2종목 이상 9/9: HTTP 200, 응답 헤더 Content-Length 0, 본문 빈 문자열(JSON 아님), errorCode 없음. nrec="2" 명시해도 동일. 1종목 3/3: 200, Occurs1 1행, nrec "1". 순서·중복·혼합·거래소 차이와 무관하게 '개수 ≥ 2' 만으로 빈 본문. (2026-11-05 23:14~23:16 KST, CME 정규장 중 가격 수신 확인)
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 명세·마스터·SDK 어디에도 '1종목만 가능'이 없어 다종목 시세 전략이 200 응답을 성공으로 오인하고 빈 데이터로 진행. JSON 파서 예외로 전략 중단
- **수정 제안**: 다종목 처리 구현 또는 명세에 '1건만 허용' 명시 + 2건 이상 시 400/오류코드 반환
- **원인**: 서버가 배열 2건 이상을 처리하지 못하고 빈 본문 반환(원인 미확정, 기존 제보 D08 '잘못된 거래소 코드 빈 줄'과 같은 증상 계열 가능)
- **기존 제보 관련**: D08, D09 (원인은 다름, 채널 재확인 권장)
- **증거**: `evidence/live_readonly_20261105/live_log.json (T-02~T-08)`, `evidence/live_readonly_20261105/live_log_confirm.json (T-02r, T-02s, T-01s)`, `evidence/ioformat_276_H.json`

#### 2. [F02] 해외_현재가 공식 명세 내부 모순: 요청 Iccurs1을 '객체·필수N'으로 기술하고 샘플도 객체, 응답 Occurs1은 'Array[{Object}]'인데 응답 샘플은 객체, Excel(SDK 인용)은 배열, 실제 서버는 배열

- **상태**: ✅ 문서 오류 확정 · **심각도**: 🔴 높음 · **재현**: 2회 · **최초 관측**: 2026-11-05 정적 분석 (실응답 근거 2026-09-09)
- **API**: 해외_현재가 POST /trade/v1/overseas/price
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=124&a=276&v=1) · [2](https://apidev.futures.co.kr/dev-center-api/api/guide/detail?apiId=276&ver=1&apiType=H) · [3](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md#api-overseas_price)
- **명세 원문**: 웹 명세 요청: Iccurs1 | Type - | 필수 아니오 | 설명 '객체'; 하위 iccurs1_exch_cd/iccurs1_sym 필수 예. 요청 샘플 {"Iccurs1": {"iccurs1_exch_cd": "", "iccurs1_sym": ""}}. Python 샘플 payload={"Iccurs1": {...}} (미사용 변수 Iccurs1 = "Iccurs1값" 포함). 응답: Occurs1 설명 'Array[{Object}]' 이나 응답 샘플은 "Occurs1": { ... } 객체. 백엔드 IO 포맷(ioformat/get)에는 공개되지 않은 입력 nrec(요청건수, 기본 1)이 존재.
- **요청**: `제3자 REAL 2026-09-09: {"Iccurs1":[{"iccurs1_exch_cd":"FCME","iccurs1_sym":"MESU26"}]} → 200, {"Occurs1":[{...}],"nrec":"1"}`
- **기대 동작**: 요청 Iccurs1=배열(필수 Y), 응답 Occurs1=배열로 일관되게 기술. 다종목 요청 시 nrec/입력 개수 규칙 명시
- **실제 응답**: 세 문서(웹 표·웹 샘플·Excel/SDK)가 서로 다르고, 부모 객체 필수N·자식 필수Y 모순. 다종목 요청 규칙·응답 순서·부분 실패 규칙 미정의
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 개발자가 객체/배열 중 무엇을 보내야 하는지 알 수 없음. 다종목 조회의 결과 매칭 규칙이 없어 다종목 전략 구현 불가
- **수정 제안**: 요청 Iccurs1 'Array[{Object}]', 필수 Y 로 수정, 요청/응답 샘플을 배열로 수정, 최대 종목 수·nrec 의미·응답 순서 규칙 추가
- **원인**: 명세 작성 오류(확정)
- **기존 제보 관련**: D08, D09 (원인은 다름, 채널 재확인 권장)
- **증거**: `evidence/spec_detail_276_H.json`, `evidence/ioformat_276_H.json`, `evidence/static_checks.json (PARENT_OPTIONAL_CHILD_REQUIRED)`, `evidence/response_corpus_sanitised.json`

#### 3. [F01] 공식 Java SDK 해외_현재가 입력 모델이 Iccurs1을 단일 객체로만 받아 JSON 배열을 만들 수 없고 2종목 이상 조회를 표현할 수 없음

- **상태**: ✅ SDK 버그 확정 · **심각도**: 🔴 높음 · **재현**: 2회 · **최초 관측**: 2026-11-05 정적 분석(jar 클래스 상수풀)
- **API**: 해외_현재가 POST /trade/v1/overseas/price
- **문서**: [1](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md#api-overseas_price) · [2](https://github.com/NHFutures/Rest-Api-SDK/blob/main/lib/nh-futures-sdk.jar) · [3](https://apidev.futures.co.kr/#/api?g=124&a=276&v=1)
- **명세 원문**: SDK API.md: 'API 문서는 Iccurs1을 배열로 설명하지만, 현재 SDK Builder는 단일 Iccurs1 객체를 받습니다.' / jar 바이트코드: OverseasPriceInputBody 필드 iccurs1 타입 Lko/co/futures/nh/model/overseas/overseasprice/OverseasPriceInputBody$Iccurs1; 에 @JsonProperty("Iccurs1") → Jackson 직렬화 결과 {"Iccurs1":{"iccurs1_exch_cd":..,"iccurs1_sym":..}} (객체). 실제 서버는 배열 요청 {"Iccurs1":[{...}]}에 배열 Occurs1로 응답(제3자 REAL 캡처 2026-09-09).
- **요청**: `SDK: OverseasPriceInputBody.builder().iccurs1(Iccurs1.builder().iccurs1_exch_cd("FCME").iccurs1_sym("MESZ26").build()).build()`
- **기대 동작**: REST 계약(배열)대로 List<Iccurs1>를 받아 [{...},{...}] 로 직렬화하고 다종목 조회 가능
- **실제 응답**: 단일 객체만 수용·직렬화. 2종목 이상 불가. DEMO 실측(T-01b, 2026-11-05 23:14 KST): 객체 형태 {"Iccurs1":{...}} 도 서버가 200·정상 응답으로 수용 → 단일 종목은 SDK 로 동작하나 배열(다종목)은 표현 불가. 서버 쪽 다종목 동작은 F24 참조(2종목 이상이면 빈 본문)
- **사용자 영향**: SDK 사용자는 다종목 현재가 일괄조회 불가. 시세 LIMIT(10건/초) 안에서 종목 수만큼 호출 증가. REST 계약(배열)과 SDK 전송 형태(객체)가 달라 서버가 객체 수용을 중단하면 SDK 해외 현재가가 전부 중단
- **수정 제안**: OverseasPriceInputBody.iccurs1 를 List<Iccurs1>로 변경(@JsonProperty("Iccurs1")), 문서·샘플 갱신
- **원인**: SDK 모델 타입 오류(확정)
- **기존 제보 관련**: D09 (원인은 다름, 채널 재확인 권장)
- **증거**: `evidence/sdk_jar_input_models.txt`, `evidence/spec_detail_276_H.json`, `evidence/response_corpus_sanitised.json (overseas_price real 2026-09-09)`, `evidence/live_readonly_20261105/live_log.json (T-01, T-01b)`

#### 4. [F06] 해외_차트(일)/(분) 응답의 sym(종목코드)이 cidx_yn=0 요청에서 빈 문자열로 반환되고 cidx_yn=1 에서만 채워짐

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🟠 중간 · **재현**: 40회 · **최초 관측**: 2026-09-09 (REAL, 제3자) / 2026-11-02 (DEMO, 팀)
- **API**: 해외_차트(분) /trade/v1/overseas/chart-minute, 해외_차트(일) /trade/v1/overseas/chart-daily
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=124&a=273&v=1) · [2](https://apidev.futures.co.kr/#/api?g=124&a=274&v=1)
- **명세 원문**: 응답 sym 종목코드 Type String 길이 20 '종목코드 예) 6AU26' (조건 없음). 응답 exch_cd 는 채워짐.
- **요청**: `REAL 2026-09-09: {"exch_cd":"FCME","sym":"MESU26","inq_strt_dt":"20260909","inq_ed_dt":"20260909","req_qty":"300","cidx_yn":"0","nxt_key":"99999999"} / DEMO 2026-11-02: MCLZ26 chart-minute`
- **기대 동작**: 요청 종목코드가 응답 sym 에 반환
- **실제 응답**: "sym": "" (REAL chart-daily 2건, chart-minute 4건 모두 cidx_yn=0 → 빈값; cidx_yn=1 요청 1건만 "MESU26"). 팀 DEMO MCLZ26 분봉 30회 응답 response_symbol "" 
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 응답 종목 검증(요청 sym == 응답 sym) 로직이 항상 실패해 방어 코드가 데이터를 폐기. 다종목 병렬 조회 시 응답 식별 불가
- **수정 제안**: cidx_yn 값과 무관하게 sym 반환
- **원인**: 서버 응답 매핑 누락 추정
- **기존 제보 관련**: D13 (원인은 다름, 채널 재확인 권장)
- **증거**: `evidence/replay_checks.json (thirdparty_overseas_chart_sym_field)`, `evidence/response_corpus_sanitised.json`, `week03 results/commodity_oil_20261102/read_observations.jsonl (zip)`, `evidence/live_readonly_round2_20261106/live_log_r2.json (R-21 chart-daily MESZ26 4회 sym '', R-22 chart-minute MCLZ26 2회 sym '')`

#### 5. [F27] 차트 API 가 req_qty(요청건수)를 무시하고 가용 행을 모두(해외는 약 495행 상한까지) 반환 — 국내 차트(일/분)·해외 차트(일/분) 공통

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🟠 중간 · **재현**: 4회 · **최초 관측**: 2026-11-06T09:17+09:00 (DEMO)
- **API**: 국내_차트(일) 237, 국내_차트(분) 236, 해외_차트(일) 274, 해외_차트(분) 273
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=118&a=236&v=1) · [2](https://apidev.futures.co.kr/#/api?g=118&a=237&v=1) · [3](https://apidev.futures.co.kr/#/api?g=124&a=273&v=1) · [4](https://apidev.futures.co.kr/#/api?g=124&a=274&v=1)
- **명세 원문**: req_qty 요청건수/요청개수(조회수) '기본 300건 (최대 2000건/9999건)'. 응답 nrec 처리건수. nxt_key '응답 데이터가 요청 건수를 초과하는 경우' 다음 데이터 조회. 백엔드 검증 req_qty < 10000.
- **요청**: `R-04 국내 일봉 {"req_qty":"5", 20261001~20261106}; R-05 국내 분봉 {"req_qty":"5", 11/06}; R-21 해외 일봉 MESZ26 {"req_qty":"5"}; R-22 해외 분봉 MCLZ26 {"req_qty":"5","dcnt":"1"} (DEMO 2026-11-06 09:17 KST)`
- **기대 동작**: 5행 + 다음 키
- **실제 응답**: 국내 일봉 nrec 24(전체), 국내 분봉 nrec 32(전체), 해외 일봉 nrec 0027(전체), 해외 분봉 nrec 0495 + 2페이지 0004(= 전체 499행을 약 495행 단위로 분할). req_qty 값은 결과에 영향 없음
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 소량만 필요한 조회도 전체 데이터를 수신(지연·대역폭), 명세의 req_qty·페이징 모델로는 동작을 예측할 수 없음
- **수정 제안**: req_qty 적용 또는 명세에 '요청건수 미적용·페이지 크기 고정' 명시
- **원인**: 서버가 req_qty 를 적용하지 않음(확정)
- **기존 제보 관련**: D01, D12 (원인은 다름, 채널 재확인 권장)
- **증거**: `evidence/live_readonly_round2_20261106/live_log_r2.json (R-04, R-05, R-21, R-22)`

### 주문·체결 — 국내

#### 6. [F32] 국내_주문내역 occurs1_ord_sts 가 '미체결·정정완료·취소완료' 세 상태에 모두 '3'을 반환해 명세(1:접수,3:확인,4:부분체결,6:전체체결,8:자동취소,9:거부)와 상태명 집합(접수,확인,체결,취소,거부)으로는 살아있는 주문과 끝난 주문을 구분할 수 없음

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🔴 높음 · **재현**: 3회 · **최초 관측**: 2026-11-06T09:36+09:00 (DEMO)
- **API**: 국내_주문내역 POST /trade/v1/domestic/order-history
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=120&a=216&v=1) · [2](https://apidev.futures.co.kr/#/api?g=120&a=230&v=1) · [3](https://apidev.futures.co.kr/#/api?g=120&a=238&v=1)
- **명세 원문**: 응답 occurs1_ord_sts 주문상태 '1:접수, 3:확인, 4:부분체결, 6:전체체결, 8:자동취소, 9:거부'; occurs1_ord_sts_nm 처리상태명 '접수, 확인, 체결, 취소, 거부'.
- **요청**: `P-02 (DEMO 2026-11-06 09:36 KST): 10KTB 지정가 매수 1계약 @109.11(미체결 유도) → 정정 @109.12 → 취소. 각 단계 후 주문내역 조회`
- **기대 동작**: 미체결=접수/확인 코드, 정정·취소 완료 주문은 종료 상태 코드(또는 명세에 코드 추가)
- **실제 응답**: 주문 76(원주문): ord_sts '3' 상태명 '미체결' → 정정 후 '3' '정정완료'(rem 0, mod_qty 1). 주문 77(정정 주문): '3' '미체결' → 취소 후 '3' '정정완료'(cxl_qty 1). 주문 78(취소 주문): '3' '취소완료'. 세 행 모두 코드 '3'. 상태명 '미체결/정정완료/취소완료'는 명세 집합에 없음. 명세대로 ord_sts∈{1,3,4} 를 미체결로 간주한 감사 스크립트가 포지션 0·잔량 0 상태를 '미체결 3건'으로 오판(UNRESOLVED) → 실제 영향 재현
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 미체결 수량 계산·중복 취소·재주문 방지 로직이 코드만으로 불가능. 상태명 문자열 파싱 강제. 대조: 해외(P-03)는 미체결 지정가·정정·STOP 모두 ord_sts '3'(확인)으로 명세와 일치하고, 끝난 주문은 목록에서 사라짐(F36)
- **수정 제안**: 종료 상태 코드(정정완료/취소완료) 추가 또는 rem_ord_qty 기준 판정 규칙 명시, 상태명 집합 문서화
- **원인**: 상태 코드 체계가 상태명보다 좁음(확정)
- **증거**: `evidence/paper_orders_20261106/p02/paper_orders_state.json (rows_after_modify, rows_final)`, `evidence/paper_orders_20261106/manual_verdict.json`, `evidence/spec_detail_216_H.json`

#### 7. [F33] 국내 정정주문으로 생성된 새 주문 행의 occurs1_org_ord_no(원주문번호)가 빈 문자열이라 정정 체인(원주문→정정주문)을 응답만으로 복원할 수 없음(취소 행은 원주문번호 정상)

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🟠 중간 · **재현**: 1회 · **최초 관측**: 2026-11-06T09:36+09:00 (DEMO)
- **API**: 국내_주문내역 POST /trade/v1/domestic/order-history, 국내_정정주문 /trade/v1/domestic/modify
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=120&a=216&v=1) · [2](https://apidev.futures.co.kr/#/api?g=120&a=230&v=1)
- **명세 원문**: 응답 occurs1_org_ord_no 원주문번호 len 10. 정정주문 요청 org_ord_no 원주문번호 필수 Y.
- **요청**: `P-02: modify {"sym":"A676C000","trd_div":"1","ord_tp_cd":"1","ord_qty":"1","ord_pric":"109.12","exec_cnd_cd":"1","org_ord_no":"0000000076"} → ord_no 0000000077`
- **기대 동작**: 주문 77 행의 occurs1_org_ord_no = 0000000076
- **실제 응답**: 주문 77 행 occurs1_org_ord_no = ""(공백). 신규 주문 76 행은 org_ord_no = 자기 번호(0000000076), 취소 주문 78 행은 org_ord_no = 0000000077(정상). 2026-10-27~30 신규 주문들도 org_ord_no = 자기 번호
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 정정 후 주문번호 연결(시나리오 G) 불가 → 주문 수량 보존·미체결 추적을 주문내역만으로 할 수 없음. 대조: 해외 정정(P-03, 1973→1974)은 occurs1_org_ord_no 1973·occurs1_mo_ord_no 1973 으로 체인이 유지됨 → 국내만의 결함
- **수정 제안**: 정정 주문 행에 원주문번호 기록, 신규 주문은 공백 또는 규칙 명시
- **원인**: 국내 원장 원주문번호 매핑 누락 추정
- **증거**: `evidence/paper_orders_20261106/p02/paper_orders_state.json (rows_after_modify)`

#### 8. [F08] 해외_주문 응답 err_cd 가 성공 시 '00000'(5자리 0패딩)으로 반환되어 SDK 오류문서의 '0 정상처리'와 불일치 → 성공 주문을 거부로 오판하는 사고 발생

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🔴 높음 · **재현**: 2회 · **최초 관측**: 2026-11-02T00:39:07Z (DEMO)
- **API**: 해외_주문 POST /trade/v1/overseas/order
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=125&a=270&v=1) · [2](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/ERROR_CODES.md) · [3](https://apidev.futures.co.kr/#/api/info/error-code)
- **명세 원문**: 웹 명세 응답 err_cd 에러코드 String 길이 5 (값 집합 없음). SDK ERROR_CODES.md 주문오류 표: '0 | 정상처리 되었습니다.'. 개발자센터 페이지: '00000 | 정상처리 되었습니다.'
- **요청**: `DEMO 2026-11-02 00:39 UTC MESZ26 시장가 매수 1계약 (week03 demo-roundtrip)`
- **기대 동작**: err_cd '0' (SDK 문서) 또는 문서에 '00000' 명시
- **실제 응답**: HTTP 200, ord_no=0000000032, err_cd="00000" → 팀 구현이 '0'만 성공으로 보고 거부로 분류, 포지션 1계약이 잔고에서 발견되어 수동 복구. P-01(2026-11-06, 주문 1971/1972): 주문 응답 err_cd="00000", err_msg '주문이 정상처리 되었습니다.' 인데 같은 주문의 주문내역 occurs1_err_cd="0" → 해외 API 내부에서도 0패딩 불일치
- **HTTP/오류코드**: 200 / 00000
- **사용자 영향**: 주문 성공을 실패로 판단 → 중복 주문·미청산 위험(실제 발생)
- **수정 제안**: SDK 오류문서와 명세에 성공 코드 '00000' 및 0패딩 규칙 명시(국내 msg_cd 는 성공 시 빈 문자열이라 국내/해외도 상이)
- **원인**: 문서와 서버 포맷 불일치(확정)
- **증거**: `week03 docs/DEMO_VALIDATION.md, results/demo_roundtrip_20261102/run_manifest.json (zip)`, `evidence/spec_detail_270_H.json`

#### 9. [F11] 국내_주문내역 명세 vs 응답 명칭 불일치: 요청 ord_div_cd(0:전체,1:거부,2:오류)와 응답 occurs1_ord_div_cd(1:신규,2:정정,3:취소)가 같은 이름·다른 의미이고, 코드 1 의 occurs1_ord_div_nm 이 '신규'가 아닌 '정상'; occurs1_pric_cnd_cd 는 '(미사용)'으로 기술되나 값이 채워짐; exch_rcv_tm 은 HHMMSS 가 아닌 HHMMSSmmm

- **상태**: ✅ 문서 오류 확정 · **심각도**: 🟢 낮음 · **재현**: 23회 · **최초 관측**: 2026-09-09 (제3자) / 2026-10-27 (팀)
- **API**: 국내_주문내역 POST /trade/v1/domestic/order-history
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=120&a=216&v=1)
- **명세 원문**: 요청 ord_div_cd 주문구분코드 '0:전체, 1:거부, 2:오류'. 응답 occurs1_ord_div_cd 주문구분코드 '1:신규, 2:정정, 3:취소', occurs1_ord_div_nm 주문구분명. 응답 occurs1_pric_cnd_cd 가격조건코드 '(미사용)'. occurs1_exch_rcv_tm 거래소접수시간 길이 9 설명 'HHMMSS'.
- **요청**: `{"trd_div":"0","exec_div":"0","trd_tm_div_cd":"1","ord_div_cd":"0","nxt_key":""} (DEMO 2026-10-30)`
- **기대 동작**: 신규 시장가 체결 주문 행: occurs1_ord_div_cd='1'(신규), occurs1_pric_cnd_cd 비어있음
- **실제 응답**: 신규 행 occurs1_ord_div_cd="1", occurs1_ord_div_nm="정상"; P-02(2026-11-06) 정정 행 "2"/"정정", 취소 행 "3"/"취소" → 코드 자체는 응답 명세와 일치하고 명칭만 '정상'≠'신규'. occurs1_pric_cnd_cd="2"/"시장가", "1"/"지정가" 로 실제 사용됨. occurs1_exch_rcv_tm="152300269"(HHMMSSmmm). 팀 DEMO 2026-10-27~30, 11-06 + 제3자 DEMO 2026-09-09
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 요청/응답의 동명이의 필드와 '정상' 명칭 때문에 신규/정정/취소 식별 로직을 명세만 보고 작성하기 어려움(낮음)
- **수정 제안**: 요청 필드명을 다르게 하거나 설명 보강, ord_div_nm '신규' 통일, pric_cnd_cd '(미사용)' 삭제, 시간 형식 HHMMSSmmm 명시
- **원인**: 명세 기술 오류(확정)
- **증거**: `evidence/response_corpus_sanitised.json (domestic order-history)`, `evidence/spec_detail_216_H.json`, `evidence/paper_orders_20261106/p02/paper_orders_state.json (rows_final)`

#### 10. [F20] 국내/해외 주문내역 API 는 당일 주문만 반환하며(전일 이전 주문 0건) 조회 범위가 어느 문서에도 없음(백엔드 inq_dt 비공개)

- **상태**: ✅ 문서 오류 확정 · **심각도**: 🟠 중간 · **재현**: 2회 · **최초 관측**: 2026-11-05T23:14+09:00 (DEMO)
- **API**: 국내_주문내역 /trade/v1/domestic/order-history, 해외_주문내역 /trade/v1/overseas/order-history
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=120&a=216&v=1) · [2](https://apidev.futures.co.kr/#/api?g=125&a=263&v=1)
- **명세 원문**: 요청 필드에 일자 없음(trd_tm_div_cd/inq_div 등만). 주문오류내역(235/272)은 inq_dt 필수. 백엔드 IO 216: inq_dt 비공개.
- **요청**: `T-07 (DEMO 2026-11-05 23:14 KST): 국내 {"trd_div":"0","exec_div":"0","trd_tm_div_cd":"0","ord_div_cd":"0","nxt_key":""}, 해외 {"nxt_key":"","inq_div":"0","prd_cd":"","trd_div_cd":"0"}`
- **기대 동작**: 조회 범위(당일/최근 N일) 명시; 전일 체결 주문(국내 10/30 2건, 해외 11/02 2건)이 '전체' 조회에 포함되거나 미포함 규칙 명시
- **실제 응답**: 국내 nrec '0000', 해외 nrec '0000' — 10/30·11/02 체결 주문이 조회되지 않음(당일 한정)
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 익일 재시작 시 전일 미체결·체결 대조를 REST 로 할 수 없음(야간 보유 포지션 관리 불가). 문서 미기재
- **수정 제안**: '당일 주문만 조회' 명시 또는 조회일자 입력 공개
- **원인**: 조회 범위 미문서화(확정)
- **증거**: `evidence/live_readonly_20261105/live_log.json (T-07)`, `evidence/ioformat_216_H.json`

#### 11. [F34] 주문내역의 건별체결량(occurs1_per_exec_qty)이 전량 체결된 주문에서도 0 — 국내·해외 공통

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🟢 낮음 · **재현**: 8회 · **최초 관측**: 2026-10-27 (국내) / 2026-11-06 (해외)
- **API**: 국내_주문내역 216, 해외_주문내역 263
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=120&a=216&v=1) · [2](https://apidev.futures.co.kr/#/api?g=125&a=263&v=1)
- **명세 원문**: 국내 occurs1_per_exec_qty 건별체결수량 len 24; 해외 occurs1_per_exec_qty 건별체결량 len 7. 해외 occurs1_exec_no 체결번호.
- **요청**: `P-01 해외 1971/1972(시장가 1계약 전량 체결), 국내 2026-10-27~30 시장가 10계약 전량 체결 행`
- **기대 동작**: 체결 건별 수량(1 또는 10)
- **실제 응답**: 해외: occurs1_exec_qty '0000001' 인데 occurs1_per_exec_qty '0000000'(exec_no 1079/1080 존재). 국내: occurs1_exec_qty 10, occurs1_per_exec_qty '00000000000000.000000000', occurs1_ptt_exec_cnt '00000000000' (10/27~30 전 행)
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 부분체결 분해·VWAP 계산에 건별체결량을 쓸 수 없음(누적 체결수량만 사용 가능)
- **수정 제안**: 값 채우거나 '미제공' 표기
- **원인**: 필드 미구현 추정
- **기존 제보 관련**: D04 (원인은 다름, 채널 재확인 권장)
- **증거**: `evidence/paper_orders_20261106/paper_orders_state.json (entry_row, exit_row)`, `evidence/response_corpus_sanitised.json (domestic order-history)`

### 주문·체결 — 해외

#### 12. [F36] 해외_주문내역이 정정으로 대체된 원주문·취소된 주문·취소/정정 주문 자체를 모든 조회구분(inq_div 0 전체/1 주문/2 체결/3 미체결/4)에서 반환하지 않아 당일 주문 이력(주문번호 1973~1977)이 API 로 복원 불가

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🔴 높음 · **재현**: 2회 · **최초 관측**: 2026-11-06T09:53+09:00 (DEMO)
- **API**: 해외_주문내역 POST /trade/v1/overseas/order-history, 해외_주문 /trade/v1/overseas/order (qt_div_cd 2·3)
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=125&a=263&v=1) · [2](https://apidev.futures.co.kr/#/api?g=125&a=270&v=1)
- **명세 원문**: 요청 inq_div 조회구분 '0.전체 1.주문 2.체결 3.미체결 4.미체결(지정청산)'. 응답 occurs1_qt_tp 주문구분 '1:신규, 2:정정, 3:취소', occurs1_cxl_qty 취소수량, occurs1_mod_qty 정정수량, occurs1_ord_sts '8:자동취소'. 주문 응답은 취소 주문에도 ord_no(1975, 1977)를 발급.
- **요청**: `P-03 (DEMO 2026-11-06 09:52~09:53 KST): 지정가 매수 1973 @90.77 → 정정 1974 @90.78(org_ord_no 1973) → 취소 1975(org 1974) → STOP-M 매도 1976 → 취소 1977. 이후 inq_div 0/1/2/3/4 조회 + 주문오류내역`
- **기대 동작**: '전체' 조회에 1973(정정됨)·1974(취소됨)·1975/1977(취소 주문)·1976(취소됨)이 상태·취소수량과 함께 남음(국내는 정정완료/취소완료 행이 남음)
- **실제 응답**: 정정 직후 1973 행 소멸(1974 만 존재). 취소 직후 1974·1975 소멸. STOP 취소 후 1976·1977 소멸. 모든 inq_div 에서 당일 행은 체결된 1971/1972 뿐(nrec 0002), 주문오류내역 0건. 취소 주문번호 1975/1977 은 어느 응답에도 없음
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 취소 응답 유실·타임아웃 후 '취소가 됐는지' 를 주문내역으로 확인할 수 없음(미체결 목록 부재로만 추정). 주문번호 체인·수량 보존 감사 불가, 국내와 동작 상이
- **수정 제안**: 취소·정정된 주문을 상태(취소완료 등)와 함께 '전체' 조회에 유지하거나, 이력 조회 수단(일자 지정) 제공
- **원인**: 해외 원장이 종료 주문을 조회 대상에서 제외(확정, 설계 의도 미문서화)
- **증거**: `evidence/paper_orders_20261106/p03_overseas/paper_orders_ovs_state.json (rows_after_modify, rows_after_cancel, rows_after_stop_cancel)`, `evidence/paper_orders_20261106/p03_overseas/post_cancel_views.json`

#### 13. [F17] 해외_주문 REST 는 주문유효구분을 받지 않고 DAY(당일)로 고정 접수되며(실측 ord_div '0', ord_ed_dt 당일) 명세 응답에 정의된 GTC/GTD 를 설정할 수 없음 — 문서 미기재

- **상태**: ✅ 문서 오류 확정 · **심각도**: 🟠 중간 · **재현**: 1회 · **최초 관측**: 2026-11-05
- **API**: 해외_주문 /trade/v1/overseas/order, 해외_주문내역 /trade/v1/overseas/order-history
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=125&a=270&v=1) · [2](https://apidev.futures.co.kr/#/api?g=125&a=263&v=1)
- **명세 원문**: 해외_주문내역 응답 occurs1_ord_div 주문구분 '0:DAY, 1:GTC, 6:GTD', occurs1_ord_ed_dt 주문종료일자. 해외_주문 요청 8필드에 유효구분 없음. 백엔드 IO: glb_ord_div_cd(비공개, 기본 '0'), ord_ed_dt(비공개).
- **요청**: `정적 분석`
- **기대 동작**: GTC 미지원이면 문서에 'REST 주문은 DAY 고정' 명시
- **실제 응답**: 미기재
- **사용자 영향**: STOP 손절 주문이 DAY 로 당일 만료되는지 알 수 없음(FAQ 는 '서버 보관'만 언급)
- **수정 제안**: 유효구분 고정값 문서화 또는 입력 필드 공개
- **원인**: 명세 미정의
- **실측 보강**: P-01(2026-11-06) 주문 1971/1972 주문내역: occurs1_ord_div '0'(DAY), occurs1_ord_ed_dt '20261106'(당일). P-03 지정가 1973/정정 1974/STOP-M 1976 도 모두 ord_div '0', ord_ed_dt 당일 → 시장가·지정가·STOP 전부 DAY 고정 실측. 문서 어디에도 'REST 주문은 당일 유효' 기재 없음(FAQ 는 STOP 주문이 '서버에 접수되어 유지'라고만 설명)
- **증거**: `evidence/ioformat_270_H.json`, `evidence/spec_detail_263_H.json`

#### 14. [F25] 해외_주문가능수량 응답 prd_cd(품목코드)에 통화코드 'USD'가 들어감(cur_cd 와 동일 값), 요청 종목 MCLZ26 의 품목코드 MCL 아님

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🟠 중간 · **재현**: 5회 · **최초 관측**: 2026-11-05T23:14+09:00 (DEMO)
- **API**: 해외_주문가능수량 POST /trade/v1/overseas/orderable-quantity
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=125&a=271&v=1)
- **명세 원문**: 응답 prd_cd 품목코드 String 길이 10, cur_cd 통화코드 길이 3.
- **요청**: `T-14 (DEMO 2026-11-05 23:14 KST): {"sym":"MCLZ26","glb_ord_tp_cd":"1","ord_pric":"0","stop_pric":""}`
- **기대 동작**: prd_cd='MCL'
- **실제 응답**: {"prd_cd":"USD","cur_cd":"USD","ord_psb_amt":"00000000000000099989.750","new_buy_ord_psb_qty":"00000000000105.000000000",...} (9개 키는 명세와 일치). R-31(2026-11-06): MESZ26 지정가 7700.00 → prd_cd 'USD'(MES 아님), MCLZ26 시장가 재조회 → 'USD'. P-01 보유 중·P-03 지정가 대기 중 조회도 'USD'
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 응답을 품목별로 집계하거나 요청 종목과 대조하는 로직 오동작
- **수정 제안**: prd_cd 에 품목코드 반환
- **원인**: 응답 필드 매핑 오류(cur_cd 값 복사) 추정
- **증거**: `evidence/live_readonly_20261105/live_log.json (T-14)`, `evidence/live_readonly_round2_20261106/live_log_r2.json (R-31 x2)`

#### 15. [F13] 해외_주문 요청 명세의 필수 표기 모순: sym '필수 N'+설명 '필수입력', ord_qty '필수 Y'+'신규·정정 필수입력', org_ord_no '필수 Y'+'기본 0'+'정정·취소 필수입력'; SDK jar 는 sym nullable·org_ord_no non-null 로 구현

- **상태**: ✅ 문서 오류 확정 · **심각도**: 🟠 중간 · **재현**: 1회 · **최초 관측**: 2026-11-05 정적 분석
- **API**: 해외_주문 POST /trade/v1/overseas/order, 해외_주문가능수량 /trade/v1/overseas/orderable-quantity, 해외_장운영정보, 차트류
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=125&a=270&v=1) · [2](https://apidev.futures.co.kr/#/api?g=125&a=271&v=1) · [3](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md#api-overseas_order)
- **명세 원문**: 자동 검사 REQ_N_BUT_DESC_REQUIRED 8건: 해외_주문 sym('필수입력'), 해외_주문가능수량 stop_pric, 해외_장운영정보 prd_nm('검색구분코드 공백이 아닐경우 필수'), 국내/해외 차트 inq_ed_dt·ed_tm('조건 적용 시 시작일 필수'). 해외_주문 org_ord_no: 필수 Y, 백엔드 기본값 '0', 검증 연산자 '1'/'0'.
- **요청**: `정적 분석`
- **기대 동작**: 조건부 필수를 별도 컬럼으로 표기하거나 설명과 필수 플래그 일치
- **실제 응답**: 필수 플래그와 설명이 상반(8필드). 신규주문 시 org_ord_no 에 '0'을 보내야 하는지 생략 가능한지 불명확(SDK 는 non-null 강제). 실측(R-28, 2026-11-06): 해외_장운영정보 prd_cd='2'(상품코드 검색)에 prd_nm 공백('필수') → 오류 없이 전체 100건 반환(조건부 필수 미검증·검색 무시)
- **사용자 영향**: 취소 주문에 sym 누락, 신규 주문에 org_ord_no 누락 등 요청 오류 유발
- **수정 제안**: '조건부 필수' 표기 도입, 신규주문 시 org_ord_no='0' 규칙 명시
- **원인**: 명세 표기 체계 한계(확정)
- **증거**: `evidence/static_checks.json`, `evidence/ioformat_270_H.json`, `evidence/sdk_jar_input_models.txt`

### 오류코드·인증 문서

#### 16. [F07] 오류코드 공식 문서 3종(개발자센터 오류코드 페이지·정의서 Excel·SDK ERROR_CODES.md)의 코드 집합·메시지·자릿수가 서로 다름 (예: EGW023 의미 상반)

- **상태**: ✅ 문서 오류 확정 · **심각도**: 🔴 높음 · **재현**: 2회 · **최초 관측**: 2026-11-05 정적 비교 / 23:14 KST 실측
- **API**: 공통 (게이트웨이/주문 오류코드)
- **문서**: [1](https://apidev.futures.co.kr/#/api/info/error-code) · [2](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/ERROR_CODES.md) · [3](https://apidev.futures.co.kr/#/api/info/response-overview (정의서 다운로드 안내))
- **명세 원문**: 개발자센터 페이지(및 '오류 코드 정의서 다운로드'가 생성하는 Excel, 동일 데이터 141행): EGW023='접근 토큰이 누락되었습니다.(Authorization 헤더가 누락)'. SDK ERROR_CODES.md(오류코드_정의서.xlsx 인용): EGW021='Authorization 헤더가 누락되었습니다.', EGW023='유효하지 않은 토큰입니다.'. 페이지에만 있는 코드: EAU023/EAU025/EAU030, ERC000/ERC002/ERC008, ETR001/ETR018/ETR023/ETR029, EMG_001, ESTAT003. 정의서(xlsx)에만 있는 코드: EG041~EG049, EGW000~015, 017~022, 024~035, 037~040, 051, 052, EST02~EST08 등. 주문오류 코드 자릿수: 페이지 '00000','00052','00901'(5자리) vs SDK 문서 '0','52','901'. 페이지에 '5039 '(후행 공백) 코드가 2개 메시지로 중복.
- **요청**: `정적 비교 + T-10: Authorization 헤더 없이 국내_현재가 1회 호출(DEMO)`
- **기대 동작**: 단일 권위 있는 코드표, 동일 코드는 동일 의미
- **실제 응답**: 141 vs 164 코드, 의미 상반(EGW023), 자릿수 상이. 실측(T-10, 2026-11-05 23:14 KST): HTTP 401 {"errorCode":"EGW023","errorMessage":"접근토큰이 누락되었습니다: Authorization.","errorStatus":401,"errorPath":"/trade/v1/domestic/price","errorTime":...} → 서버는 개발자센터 페이지 의미(헤더 누락)를 따르고 SDK ERROR_CODES.md(EGW023=유효하지 않은 토큰, EGW021=헤더 누락)가 틀림. 오류 본문 구조(errorStatus/errorMessage/errorPath/errorTime/errorCode)는 어느 문서에도 없음
- **HTTP/오류코드**: 401 / EGW023
- **사용자 영향**: EGW023 수신 시 SDK 문서대로 '토큰 재발급'을 하면 헤더 누락을 영원히 못 고침. 미기재 코드(ETR023 등)·오류 본문 구조 처리 불가
- **수정 제안**: 페이지·Excel·SDK 문서를 단일 소스로 통합, 코드 자릿수 규칙·오류 본문 구조 명시
- **원인**: 문서 버전 불일치(확정)
- **증거**: `evidence/error_codes_web_devcenter.json`, `sdk ERROR_CODES.md (doc_inventory sha256)`, `nh-futures-open-api-main/backend/nh_api/error_codes.py (정의서 전사, 제3자)`, `evidence/live_readonly_20261105/live_log.json (T-10)`

#### 17. [F30] 실측 오류 응답이 문서와 다름: 미기재 코드 ETR015(req_qty 범위 초과), ERC002 가 405 아닌 400·일반 문구, EMG_001 문구 상이, 인증 오류 errorStatus 가 숫자/문자열("BAD_REQUEST") 혼재, errorPath 가 내부 경로(/v1/oauth2/token)

- **상태**: ✅ 문서 오류 확정 · **심각도**: 🟠 중간 · **재현**: 9회 · **최초 관측**: 2026-11-06T09:17+09:00 (DEMO)
- **API**: 공통 오류 응답 (게이트웨이/인증/시세)
- **문서**: [1](https://apidev.futures.co.kr/#/api/info/error-code) · [2](https://apidev.futures.co.kr/#/api/info/response-overview)
- **명세 원문**: 오류코드 페이지: ERC002 '허용되지 않는 HTTP Method 전송', EMG_001 '[%s] 거래소를 찾을 수 없습니다.', ETR018 '필드 [%s] 입력값이 허용된 형식과 일치하지 않습니다', EAU030 '필수 파라미터 누락 : [%s]'. ETR015 는 페이지·정의서 어디에도 없음. 오류 본문 구조(errorStatus/errorMessage/errorPath/errorTime/errorCode)는 문서화되지 않음.
- **요청**: `R-11/R-12 (DEMO 2026-11-06 09:17 KST): req_qty 20000, GET /trade/v1/domestic/price, 해외 호가 exch_cd 'CME', 토큰 요청 appsecret 누락, grant_type 'foo', Content-Type text/plain, 잘못된 토큰, 해외 토큰으로 국내 호출, 존재하지 않는 경로`
- **기대 동작**: 문서화된 코드·메시지, 일관된 본문 타입
- **실제 응답**: req_qty 20000 → 400 ETR015 '필드 [req_qty] 값은 10000 값보다 작아야합니다.'(미기재; 명세 최대 2000/9999 와도 불일치). GET → 400 ERC002 '오류가 발생 하였습니다.\n관리자에게 문의 하세요.'. exch_cd CME → 400 EMG_001 '[]종목을 찾을 수 없습니다. [PIBO7012@fts]'. appsecret 누락 → 400 EAU030 이지만 errorStatus "BAD_REQUEST"(문자열), errorPath '/v1/oauth2/token'(공개 경로는 /auth-service/v1/token). 일치: ETR023(nght_tp), ERC000(415), ESTAT003, EG047(401), EGW016(403), EAU023, EGW053(야간 API 모의 미지원, 명세에 기재됨)
- **HTTP/오류코드**: 400 / ETR015
- **사용자 영향**: errorStatus 를 정수로 파싱하는 클라이언트가 인증 오류에서 예외, 미기재 코드 분기 불가
- **수정 제안**: ETR015 등 전체 코드 문서화, errorStatus 타입·errorPath 통일, 오류 본문 구조 명세화
- **원인**: 오류 응답 구현·문서 불일치(확정)
- **기존 제보 관련**: D10 (원인은 다름, 채널 재확인 권장)
- **증거**: `evidence/live_readonly_round2_20261106/live_log_r2.json (R-11, R-12, R-20)`

### 국내 시세

#### 18. [F04] 국내_차트(분) 응답 occurs1_rt(등락률)가 모든 행에서 빈 문자열로만 반환됨(DEMO·REAL 공통)

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🟠 중간 · **재현**: 25235회 · **최초 관측**: 2026-09-09 (REAL, 제3자) / 2026-10-27 (DEMO, 팀)
- **API**: 국내_차트(분) POST /trade/v1/domestic/chart-minute
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=118&a=236&v=1)
- **명세 원문**: 응답 Occurs1.occurs1_rt 등락률 Type String 길이 8 (국내_차트(일)의 occurs1_rt 와 동일 정의). occurs1_diff_rt(전일대비)는 값이 채워짐.
- **요청**: `{"nght_tp":"1","sym":"A676C000","inq_strt_dt":"20261030","inq_ed_dt":"20261030","strt_tm":"084500","ed_tm":"235959","req_qty":"9999","dcnt":"1","cidx_yn":"0","nxt_key":"99999999","fut_cidx_exp_mod":"0"}`
- **기대 동작**: 각 봉의 등락률 값
- **실제 응답**: "occurs1_rt": "" — 팀 DEMO 저널 21,138행 전부, 커밋된 week02 결과 4,097행 전부(2026-10-27~30), 제3자 REAL 캡처 2026-09-09 10건(총 16·195·58·4·17행) 전부 빈값. 야간(nght_tp=2) 포함
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 분봉 등락률을 쓰는 전략은 직접 계산해야 하며, 명세만 보고 구현하면 빈 문자열 변환 오류
- **수정 제안**: 값을 채우거나 명세에서 '미제공' 표기
- **원인**: 서버 미구현 필드 추정
- **증거**: `evidence/replay_checks.json (domestic_chart_minute_occurs1_rt_empty)`, `evidence/thirdparty_fixture_shapes.txt`, `week02/results/*/cutoff_data.json`

#### 19. [F05] 국내_현재가 life_high_pric/life_low_pric(월물최고가/최저가)가 당일 고가·저가를 반영하지 않아 당일 high_pric > life_high_pric 등 정의상 불가능한 값이 반환됨

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🟠 중간 · **재현**: 18회 · **최초 관측**: 2026-09-09 (REAL 야간, 제3자) / 2026-10-30 (DEMO)
- **API**: 국내_현재가 POST /trade/v1/domestic/price, 국내_현재가(야간) /trade/v1/domestic/price-night
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=118&a=242&v=1) · [2](https://apidev.futures.co.kr/#/api?g=119&a=243&v=1)
- **명세 원문**: 응답 life_high_pric 월물최고가 / high_pric_dt 최고가일 / life_low_pric 월물최저가 / low_pric_dt 최저가일 (기준 기간·갱신 시점 설명 없음). 해외_현재가는 '해당 월물의 최고가'로 설명.
- **요청**: `{"sym":"A676C000"} (DEMO 2026-10-30 11:44~15:21 KST 15회)`
- **기대 동작**: 월물 상장 이후 최고가 ≥ 당일 고가, 월물 최저가 ≤ 당일 저가
- **실제 응답**: A676C000: high_pric=108.13(당일) 인데 life_high_pric=107.89, high_pric_dt=20261027 (=10/27 일봉 고가와 일치) — 15/15 샘플. A656C000: high 103.51 > life_high 103.39. 제3자 REAL 2026-09-09 현재가(야간) A7569000: low_pric 1340.10 < life_low_pric 1342.70. 같은 시각 현재가 vs 현재가(야간)의 월물최고가가 1554.90 vs 1545.90 으로 상이.
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 돌파 전략이 '월물 신고가'를 하루 늦게 판정. 주간/야간 API 정의 차이로 값 불일치
- **수정 제안**: 당일 장중 고저가 반영(또는 명세에 '전일까지 기준'과 주간/야간 산정 범위 명시)
- **원인**: 월물 고저가가 전일까지만 집계됨(장 마감 7.5시간 후에도 미반영) — 갱신 주기 미확정
- **증거**: `evidence/replay_checks.json (domestic_price_life_high_vs_day_high)`, `evidence/response_corpus_sanitised.json (domestic_price real)`, `week02/results/strategy_20261030_151911_281026_646eb3b9/previous_close.json (10/27 일봉 고가 107.89)`, `evidence/live_readonly_20261105/live_log.json (T-09)`

#### 20. [F03] 국내_호가 응답 cum_trd_amt(거래대금)가 '11453180.'처럼 소수점만 남은 숫자 문자열로 반환됨(소수부 0 생략)

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🟢 낮음 · **재현**: 7004회 · **최초 관측**: 2026-10-30T02:51:56Z (DEMO)
- **API**: 국내_호가 POST /trade/v1/domestic/price-bid
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=118&a=244&v=1)
- **명세 원문**: 응답 cum_trd_amt 거래대금 Type String 길이 9 (형식 정의 없음). 같은 응답의 다른 값은 '7441969.8' 처럼 소수 1자리.
- **요청**: `{"exch_cd":"KSP","sym":"A656C000"} (DEMO)`
- **기대 동작**: '11453180' 또는 '11453180.0' 등 완전한 숫자 표기
- **실제 응답**: cum_trd_amt="11453180." — DEMO 2026-10-30 10,366건 중 7,004건(67.6%)이 '정수.' 형태, 3,362건은 '정수.소수1자리'. 길이 9 초과 없음
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 엄격한 숫자 파서(정규식 ^\d+(\.\d+)?$ 검증 등)에서 파싱 실패. 값 자체는 소수부 0으로 해석되어야 함
- **수정 제안**: 소수부가 0이어도 '.0'을 붙이거나 소수점을 제거하도록 포맷 통일
- **원인**: 서버 숫자 포맷(소수부 0 trim) 추정
- **증거**: `evidence/replay_checks.json (domestic_price_bid_cum_trd_amt_formats)`, `evidence/response_corpus_sanitised.json`

#### 21. [F16] 국내_차트(분)/(일) 페이징 미작동: req_qty 를 무시하고 전부 반환(5건 요청→32/24행), nxt_key 는 마지막 페이지에서도 값(첫 봉 시각)을 반환하며 그 값으로 재요청하면 동일 페이지를 다시 돌려줘 무한 순환

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🟠 중간 · **재현**: 18회 · **최초 관측**: 2026-10-27 (DEMO) / 2026-11-05 실측
- **API**: 국내_차트(분)/(일) /trade/v1/domestic/chart-minute, chart-daily
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=118&a=236&v=1) · [2](https://apidev.futures.co.kr/#/api?g=118&a=237&v=1) · [3](https://apidev.futures.co.kr/#/api?g=124&a=273&v=1)
- **명세 원문**: 요청·응답 nxt_key '기본:99999999, 응답 데이터가 요청 건수를 초과하는 경우 다음 데이터를 조회하기 위해 응답에서 받은 값을 재요청에 사용' (길이 24). 마지막 페이지 값 정의 없음.
- **요청**: `T-06 (DEMO 2026-11-05 23:14 KST): {"nght_tp":"1","sym":"A676C000","inq_strt_dt":"20261105","inq_ed_dt":"20261105","strt_tm":"084500","ed_tm":"235959","req_qty":"9999","dcnt":"1","cidx_yn":"0","nxt_key":"99999999","fut_cidx_exp_mod":"0"} → 응답 nxt_key 로 재요청`
- **기대 동작**: 명세: '응답 데이터가 요청 건수를 초과하는 경우' 에만 다음 키 사용 → 초과하지 않으면 종료 표식(빈값/99999999 등)
- **실제 응답**: 1회차: nrec 411, 행 411(154500→084500), nxt_key='20261105084500'(첫 봉 시각). 2회차(동일 nxt_key): nrec 411, 동일 411행, nxt_key 동일 → 순환. R-04/R-05(2026-11-06): 차트(일) req_qty=5 → 24행 전부·nxt_key '20261001'(마지막 행 날짜) → 재요청 시 동일 24행; 차트(분) req_qty=5 → 32행 전부·nxt_key '20261106084500' → 재요청 동일 32행. 저장 로그도 동일(DEMO 10/27~30; REAL 제3자 '30919151086003' 불투명 키). 해외 차트는 마지막 페이지에 32자리 9 표식(단 해외도 req_qty 는 무시, F27)
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: nxt_key 유무로 종료를 판단하는 표준 페이징 구현은 무한 루프·중복 데이터. nrec<req_qty 로만 종료 가능하나 문서에 없음
- **수정 제안**: 마지막 페이지에 종료 표식 반환(해외와 통일) 및 규칙 명시
- **원인**: 서버 페이징 종료 표식 미구현(확정)
- **기존 제보 관련**: D11 (원인은 다름, 채널 재확인 권장)
- **증거**: `evidence/live_readonly_20261105/live_log.json (T-06 x2)`, `evidence/live_readonly_round2_20261106/live_log_r2.json (R-04, R-05)`, `evidence/corpus_vs_spec.json`, `evidence/response_corpus_sanitised.json`

#### 22. [F28] 국내 시세 API 가 잘못된 입력을 오류 없이 수용: 존재하지 않는 종목코드 현재가 → HTTP 200 에 51개 필드 전부 빈 문자열, 국내_호가 exch_cd 'XXX' → 정상 주간 호가 반환

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🟠 중간 · **재현**: 2회 · **최초 관측**: 2026-11-06T09:17+09:00 (DEMO)
- **API**: 국내_현재가 POST /trade/v1/domestic/price, 국내_호가 POST /trade/v1/domestic/price-bid
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=118&a=242&v=1) · [2](https://apidev.futures.co.kr/#/api?g=118&a=244&v=1) · [3](https://apidev.futures.co.kr/#/api/info/error-code)
- **명세 원문**: 현재가 요청 sym 종목코드 필수 Y. 호가 요청 exch_cd 거래소코드 필수 Y 'KSP:주간, NDV:야간'. 오류코드 페이지: ETR029 '해당 종목에 대한 종목 정보를 찾을 수 없습니다. [종목: %s]', EMG_001 '[%s] 거래소를 찾을 수 없습니다.' (해외는 실제로 EMG_001/400 반환, R-20)
- **요청**: `R-11: {"sym":"ZZZZ9999"} / {"sym":"A676C000","exch_cd":"XXX"} (DEMO 2026-11-06 09:17 KST)`
- **기대 동작**: 400 + ETR029 / EMG_001 (해외 API 와 동일한 검증)
- **실제 응답**: 현재가: 200, {"sym_exch":"","last_pric":"",... 51필드 모두 ""}. 호가: 200, A676C000 주간 호가 10단 정상 데이터(exch_cd 무시)
- **HTTP/오류코드**: 200 / -
- **사용자 영향**: 종목코드 오타가 오류가 아닌 빈 데이터로 전파(전략이 ''→0 변환 시 잘못된 신호). 야간 호가(NDV) 요청 오타가 주간 데이터로 조용히 대체
- **수정 제안**: 국내 시세도 해외처럼 미존재 종목/거래소 코드에 오류코드 반환
- **원인**: 국내 시세 백엔드 입력 검증 부재(확정)
- **증거**: `evidence/live_readonly_round2_20261106/live_log_r2.json (R-11 unknown symbol / invalid exch_cd, R-20)`

### SDK·WebSocket 문서

#### 23. [F14] 국내 주문/체결 WebSocket 구독 코드 'O1_K'(SDK API.md 표·명세 경로명)를 서버가 거부(RT_FAIL '허용된 action_code가 아닙니다')하고 'O1'만 수용 — SDK 문서 오류

- **상태**: ✅ 명세≠실응답 확정 · **심각도**: 🟠 중간 · **재현**: 2회 · **최초 관측**: 2026-11-05T23:14+09:00 (DEMO)
- **API**: 국내_주문/체결 WebSocket /trade/v1/O1_K
- **문서**: [1](https://apidev.futures.co.kr/#/api?g=123&a=207&v=1) · [2](https://apidev.futures.co.kr/#/api/info/socket-overview) · [3](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md#웹소켓-실시간-api)
- **명세 원문**: SDK API.md 웹소켓 표: '| 국내_주문/체결 | O1_K |'. 웹 명세 207 요청 body.action_code 샘플 'O1' (필수 N), 경로 /trade/v1/O1_K. 소켓 안내 3-2 예시 action_code 'O1'. 해외 주문/체결(190)도 'O1'.
- **요청**: `T-05 (DEMO 국내 WebSocket, 2026-11-05 23:14 KST): session_init → {"header":{"api_ver":"1","action":"A"},"body":{"action_code":"O1_K"}} → 해제 → 동일 요청을 'O1'로`
- **기대 동작**: 국내/해외 주문체결 구독 코드와 구분 방법이 한 곳에 명시, SDK 표의 코드가 서버에서 수용
- **실제 응답**: O1_K 구독/해제: {"code":"RT_FAIL","msg":"예외 발생 허용된 action_code가 아닙니다.","data":{"action":"A","action_code":"O1_K","action_sym":<사용자ID>}}. O1 구독/해제: {"code":"RT_INIT","msg":"","data":{"action":"A","action_code":"O1","action_acnt":<계좌>}}. 오류 메시지도 정의서 EST07 문구('msg_code')와 다르고 오류코드 필드 없음(코드 RT_FAIL)
- **사용자 영향**: SDK 문서대로 'O1_K'를 보내면 국내 체결통보를 받지 못함(주문 상태 추적 실패)
- **수정 제안**: SDK API.md 표를 'O1'로 정정, 명세 207 경로명(O1_K)과 action_code(O1) 관계 및 국내/해외 구분 규칙 명시
- **원인**: SDK 문서 오류(확정)
- **기존 제보 관련**: D14 (원인은 다름, 채널 재확인 권장)
- **증거**: `evidence/spec_detail_207_W.json`, `evidence/spec_detail_190_W.json`, `evidence/live_readonly_20261105/live_log.json (T-05)`

#### 24. [F09] 공식 SDK 문서(API.md)·SDK 모델의 필수/기본값 표기가 개발자센터 웹 명세와 불일치 (국내 호가 exch_cd·sym, 국내 신규주문 ord_pric, 해외 보유포지션만기조회 nxt_key 기본값, 국내 분봉 req_qty 최대)

- **상태**: ✅ 문서 오류 확정 · **심각도**: 🟠 중간 · **재현**: 1회 · **최초 관측**: 2026-11-05 정적 비교
- **API**: 국내_호가 /trade/v1/domestic/price-bid, 국내_신규주문 /trade/v1/domestic/order, 해외_보유포지션만기조회 /trade/v1/overseas/open-interest-expiry, 국내_차트(분)
- **문서**: [1](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md) · [2](https://apidev.futures.co.kr/#/api?g=118&a=244&v=1) · [3](https://apidev.futures.co.kr/#/api?g=120&a=221&v=1) · [4](https://apidev.futures.co.kr/#/api?g=125&a=264&v=1) · [5](https://apidev.futures.co.kr/#/api?g=118&a=236&v=1)
- **명세 원문**: 국내_호가 exch_cd/sym: 웹 필수 Y, SDK API.md 'N', SDK jar Builder non-null 미지정(null 전송 가능). 국내_신규주문 ord_pric: 웹 N('시장가·최유리 시 0'), SDK API.md 'Y', jar non-null. 해외_보유포지션만기조회 nxt_key: 웹 설명 '기본 : 공백'·샘플 '000', SDK 기본값 '000'. 국내_차트(분) req_qty: 웹 '최대 2000건', SDK '최대 9999건'(기존 제보 D01 관련).
- **요청**: `정적 비교 (evidence/static_checks.json, tools/sdk_vs_web.py 출력)`
- **기대 동작**: SDK 문서·모델과 웹 명세의 필수·기본값 일치
- **실제 응답**: 4개 API 5개 필드 불일치. 국내_호가는 SDK 로 exch_cd 를 비우면 서버 ETR023(필수 필드 비어있음) 가능성
- **사용자 영향**: SDK 문서만 보고 구현하면 필수값 누락 오류 또는 불필요한 값 요구
- **수정 제안**: SDK API.md 를 현재 웹 명세(Excel 최신본) 기준으로 재생성, Builder non-null 을 웹 필수와 일치
- **원인**: SDK 문서가 구버전 Excel('전체_API_문서 (6).xlsx') 기준(확정)
- **기존 제보 관련**: D01 (원인은 다름, 채널 재확인 권장)
- **증거**: `evidence/sdk_jar_input_models.txt`, `evidence/spec_detail_244_H.json`, `evidence/spec_detail_221_H.json`, `evidence/spec_detail_264_H.json`

---

## 제출 보류 항목 (의심·정책 확인·중복)

| ID | 상태 | 요약 | 비고 |
| --- | --- | --- | --- |
| F10 | ⚪ 미재현 | 국내_호가 정상 요청(sym+exch_cd=KSP)에 간헐적으로 HTTP 400 ETR023(필수 필드 값 비어있음) 응답 — 2026-10-27 2회 | 자체 로그 2회, 본문 없음 → 승인 T-11 재시도 |
| F12 | 🟠 서버 버그 의심 | 해외_보유포지션만기조회 응답 occurs1_exec_pric(체결가격)가 '7,745.25' 천단위 콤마 포함 문자열로 반환됨(다른 가격 필드는 '000000007640.75') | 제3자 캡처 1건(MES 7,745.25). P-01(2026-11-06) MCLZ26 보유 중 자체 조회: occurs1_exec_pric '91.17' — 다른 가격 필드('000000000091.17')와 달리 0패딩 없는 표시용 포맷임은 확인, 1000 미만이라 콤마 여부는 미확인 |
| F15 | ✅ 문서 오류 확정 | 개발자센터 명세 메타데이터 품질 문제 묶음: 스칼라 필드 60개에 arraySize=1, 필드명·설명 불일치(pre_sett_dy='최종결제일'), 시간 필드 길이 14·설명 HHMMSS, 소켓 명세 간 필수 표기 상이, 응답에 명세 외 비공개 필드 포함 | 정적 확정 |
| F18 | 🟡 정책 확인 필요 | 해외 상품 증거금(개시/유지·계약당 증거금)을 조회할 공개 API 가 없음 — 백엔드 IO 에는 해외_품목별세부정보 occurs1_mrgn_rt/occurs1_ctr_mrgn_amt/occurs1_mtn_mrgn, 해외_주문가능수량 init_mrgn/buy_ctr_mrgn/sel_ctr_mrgn 이 비공개로 존재 | 운영진 문의 |
| F19 | 🟡 정책 확인 필요 | 모의거래 해외 운영시간이 문서마다 다름: 개발자센터 FAQ '해외선물 07시~23시59분' vs 홈페이지 모의거래안내 '실제 상품별 거래시간과 동일하게 운영' vs 장운영정보 API(MCL 08:00~07:00) | 운영진 문의 또는 T-13(장운영정보 재조회) |
| F21 | ⛔ 기존 제보 중복 | 국내_주문내역 occurs1_avg_exec_pric 항상 0 (기존 제보 '국내 평균체결가격 0'과 동일) | 중복: D04 |
| F22 | ⛔ 기존 제보 중복 | 접근토큰 expires_in 이 문자열 '86400' (기존 제보 'expires_in 타입 불일치'와 동일) | 중복: D03 |
| F23 | ⛔ 기존 제보 중복 | 국내_차트(분) req_qty 최대값 웹 2000 vs SDK 9999 (기존 제보 '국내 분봉 req_qty 2000 상한' 관련) | 중복: D01 |
| F26 | 🟡 정책 확인 필요 | 해외_예수금조회 cvs_div(환산구분 1:개별, 2:환산) 변경 시 58개 필드 중 fx_psb_amt(환전가능금액)만 달라지고(99,989.75 → 0) 금액 통화·환율 적용 결과는 동일 — '환산'의 의미 미정의 | DEMO 1회 |
| F31 | 🟡 정책 확인 필요 | 해외_누적손익현황 KRW 환산 합계행(occurs1_prd_nm 'USD의 KRW환산합계')의 occurs1_cur_cd 가 'USD' 로 반환되고 환산 환율(≈1342.08)이 예수금 ref_exrt(1340.70)와 다름 | DEMO 1회 |
| F35 | 🟡 정책 확인 필요 | 해외_예수금조회 rsk_rt(위험비율)가 포지션 보유 중(위탁증거금 938 USD, 유지 853 USD)에도 0.000000 — 산식·갱신 시점 미정의 | DEMO 1회 |

---

## 검증 방법 요약

1. **정적 감사**: 개발자센터 명세 JSON 49개·백엔드 IO 포맷·오류코드 표·SDK jar 바이트코드를 자동 비교 (`tools/static_checks.py`, `sdk_vs_web.py`, `errcodes.py`).
2. **저장 로그 재생**: 팀 week02/week03 DEMO 응답 25,000행+ 및 제3자 캡처 152건을 명세와 대조 (`corpus_vs_spec.py`, `replay_checks.py`).
3. **읽기 전용 실측**: 2026-11-05 23:14 KST 33회, 2026-11-06 09:16 KST 54회 + WebSocket 2세션 (`live_readonly_tests.py`, `live_readonly_round2.py`).
4. **모의주문**: 2026-11-06 09:36~09:53 KST 10건 — 해외 MCL 시장가 왕복, 국내 10KTB 지정가→정정→취소, 해외 MCL 지정가→정정→취소→STOP-M→취소. 모두 잔고 0·미체결 0 확인 (`paper_orders.py`, `paper_orders_ovs.py`, 재실행 금지).

상세 매트릭스: `test_matrix.csv` · 명세 추출: `spec_contracts.json` · 자료 해시: `evidence/doc_inventory.json`