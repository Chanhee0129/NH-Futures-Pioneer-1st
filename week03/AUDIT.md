# Phase A — 저장소·API 조사 및 구현 경계

> 아래는 11/1 최초 조사 시점의 기록이다. 11/2 해외 모의 인증·호가·계좌 및 MES 1계약
> 주문·체결·청산 검증 결과는 [DEMO_VALIDATION.md](DEMO_VALIDATION.md)에 추가했다.
> 최초 조사와 합성 결과의 출처를 보존하기 위해 당시 미검증 표를 덮어쓰지 않았다.

## 브랜치와 원본 보호

대상 remote: https://github.com/Chanhee0129/NH-Futures-Pioneer-1st

기준: `fix/1-week02-execution-flow`, `a39a1604841784713c3872a561732e058f6ed285`.
이 커밋은 평균체결가 대응 `7cc6c30`, 조회 장애 복구 `d3b1c83`, 예약 청산 개선 `a39a160`을 모두 포함한다.
원본 작업 트리는 .gitignore, README.md, week02/run.py가 수정되어 있었으며
docs/, riskcollector/, tests/, nh-futures-open-api-main/, week02/.env.example, 10/30 결과가 미추적이었다.
이를 복사·커밋·수정하지 않고 별도 worktree에 `feat/week03-election-shock`을 만들었다.
변경 범위는 week03/뿐이다. main, 원래 브랜치와 원래 결과 파일은 보존한다. push/PR/merge 없음.

## 기존 코드 조사와 재사용

|기존 기능|조사 위치|3주차 적용|
|---|---|---|
|실행 잠금·전송 의도 선저장|week02/run.py RuntimeGuard, DemoSession|SingleWriter의 배타 잠금, SQLite FULL synchronous 원장|
|중복 전송·응답 유실 방지|DemoBroker, UnknownOrderOutcome, 저장된 주문 이력|고유 client order ID, UNKNOWN 이후 자동 재전송 금지|
|주문 직전 재검증|주문 시각 검사·최신 잔고/주문 대조|다음 유효 호가에서 Signal/Risk 재평가|
|조회 장애 복구|TransientReadError, recovery policy|SYNC_REQUIRED, 완전한 스냅샷 전 신규 주문 차단|
|재시작 동기화|RuntimeGuard, load_resume|SQLite 재개 시 강제 재동기화|
|부분체결·미체결 정리|DemoSession 부분체결 처리|체결별 수량/가격 원장, cancel ACK 전 대기|
|평균가격 0 대응|verified_order_average, 체결·잔고 대조|유효한 개별 체결로 VWAP 계산; 누적 수량×마지막 가격으로 추정 금지|
|미청산 표시|예약 청산 실패·잔여 포지션 보고|UNRESOLVED, remaining_quantity, safe_to_stop=false|

국내 API 필드가 포함된 2주차 실행기를 해외 API에 직접 연결하지 않았다.
검증된 안전 원칙을 작은 독립 모듈에 적용하고 기존 코드/테스트를 그대로 보존했다.
미커밋 riskcollector에 대한 런타임 의존성을 만들지 않았다.

## 공식/참고 자료

- NH 공식 SDK 요청 필드: https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md
- NH 개발자센터: https://apidev.futures.co.kr/ (웹 접근에서 세부 명세 본문 미확보)
- NH 공식 마스터: https://apidev.futures.co.kr/guide/master/cme_fut.mst.gz
- 로컬 참고 구현: nh-futures-open-api-main/backend/nh_api/catalog.py 및 overseas_futureoption/
- 공개 참고: https://github.com/PetterChanHyuk/nh-futures-open-api

공식 SDK의 요청 필드 목록과 로컬 구현을 비교했다. SDK 현재가 Builder는 단일 iccurs1 객체이고
API 문서는 Iccurs1 배열이라는 차이가 공식 SDK 문서에 명시되어 있다.
확인되지 않은 구조를 live POST로 시험하지 않았다. 최신 종목 마스터만 공개 GET으로 조회했다.

## NH 해외 API 지원 매트릭스

아래 경로는 로컬 참고 코드에서 확인했고 요청 필드는 공식 SDK 문서와 대조했다.
응답 항목은 명세의 일부를 확인한 참고 수준이며 실제 계좌 연결 성공을 의미하지 않는다.
기계 판독 목록은 `src/data/nh_overseas.py:CATALOG`, `results/nh_api_matrix.json`에 있다.
별도 TR ID는 참고 구현에 없고 경로로 구분한다. 인증은 Bearer, 토큰 발급은 form POST다.
시세 10/s, 계좌 10/s, 주문 5/s, 인증 3/s는 로컬 카탈로그 값이며 계정별 실측 제한은 미확인이다.

|공식 명칭|경로|요청 핵심|응답 핵심/한계|DEMO/실연결|
|---|---|---|---|---|
|접근토큰 발급|/auth-service/v1/token|grant_type, appkey, appsecret|access_token, token_type|NOT VERIFIED|
|종목 마스터|공개 master/cme_fut.mst.gz GET|없음|MESZ26, MNQZ26, FCME, 202612, tsiz, tval|마스터만 VERIFIED|
|해외_현재가|/trade/v1/overseas/price|Iccurs1: 거래소·종목|Occurs1, occurs1_sym, occurs1_last_pric|NOT VERIFIED|
|해외_호가|/trade/v1/overseas/bid-price|exch_cd, sym|bid_pric_1, ask_pric_1, qt_rcv_tm|NOT VERIFIED|
|해외_차트(분)|/trade/v1/overseas/chart-minute|exch_cd, sym, 조회일시, req_qty, dcnt, cidx_yn, nxt_key|Occurs1; 봉 시작/끝·수신 지연 미확인|BLOCKED|
|해외_품목별세부정보|/trade/v1/overseas/product-detail|품목/거래소/통화, nxt_key 등|계약단위·틱 정보; 계좌 실응답 없음|NOT VERIFIED|
|해외_장운영정보|/trade/v1/overseas/market-operations|품목/거래소/통화, nxt_key 등|세션 시간; 실시간 주문 허용과 구분|NOT VERIFIED|
|해외_만기일조회|/trade/v1/overseas/product-expiry|sym, rem_dy, fut_opt_div_cd, nxt_key|만기일; 최종 거래 시각 미확인|NOT VERIFIED|
|해외_주문가능수량|/trade/v1/overseas/orderable-quantity|sym, glb_ord_tp_cd, ord_pric, stop_pric|주문 가능 수량 필드 미검증|NOT VERIFIED|
|해외_주문·정정·취소|/trade/v1/overseas/order|qt_div_cd, sym, trd_div_cd, glb_ord_tp_cd, ord_qty, ord_pric, stop_pric, org_ord_no|ord_no, err_cd, err_msg; 응답 성공은 체결 아님|BLOCKED|
|해외_주문내역|/trade/v1/overseas/order-history|nxt_key, inq_div, prd_cd, trd_div_cd|ord_no, exec_qty, exec_pric, ord_avg_pric; 개별 체결 ID 미확인|BLOCKED|
|해외_잔고내역|/trade/v1/overseas/open-interest|nxt_key|Occurs1; 실제 포지션 대조 미검증|NOT VERIFIED|

qt_div_cd의 1/2/3은 신규/정정/취소, glb_ord_tp_cd의 1/2/3/4는 시장가/지정가/STOP-M/STOP-L이라는
공식 SDK 요청 필드 설명을 확인했다. **STOP 유형 존재만으로 DEMO 서버 보호주문·OCO를 검증했다고 간주하지 않는다.**
실전 주문 전송 함수는 없다. BrokerDemo는 명시적 플래그를 주어도 검증 미완료 상태에서 차단된다.

## 실제 공개 연결 확인

`results/public_api_audit.json`: Gamma public-search 성공. 이벤트 32224의 민주/공화 상원 다수당 이진 후보,
YES token ID, 정의, 상태, 공급자 liquidity/volume 값을 기록했다.
공급자 집계 liquidity는 최우선 호가의 거래 가능 깊이를 보증하지 않는다.
CLOB /book은 HTTP 451. 차단을 우회하지 않았으며 결과는 BLOCKED.
검증된 midpoint·spread가 없으므로 시장을 고정하지 않았다. 실제 확률 시계열/실증 PnL 없음.

`results/nh_master_evidence.json`: 공개 마스터의 실제 선택 행·원본 해시·Last-Modified를 저장.
MESZ26/MNQZ26 매핑과 .25 가격틱, 1.25/.5 달러 틱 가치를 확인했다.
이는 현재 DEMO 주문 가능 여부/계좌 인증 성공을 뜻하지 않는다.

## 단계별 상태

- A: 저장소와 공식 SDK 요청 필드·공개 마스터 조사 완료. 계좌 명세/세션/체결 미검증 목록 분리.
- B: 오프라인 시점 무결성, B0~B3, 비용 민감도, 이벤트 스터디 구현 및 실행.
- C: 공개 Polymarket 읽기 전용 클라이언트, NH 기록/Mock 인터페이스. NH 실시간 경로 BLOCKED.
- D: 독립 체결 원장/잠금/복구 상태 머신과 로컬 호가 체결 구현. 실제 broker transport 미연결.
- E: 요구된 22개 범주를 포함한 자동 테스트. 실제 실행 결과는 tests_report.json에 기록.

현재의 완료 판정은 PARTIAL이다. 연구 코어의 기능 검증과 실제 모의주문 검증을 합치지 않는다.
