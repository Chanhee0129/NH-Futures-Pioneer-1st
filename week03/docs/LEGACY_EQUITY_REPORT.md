> ARCHIVE: 주가지수 초기 구현 보고서입니다. 현재 과제는 원자재 MCL이며 최신 README를 따릅니다. 아래 MES 체결은 원유 검증이 아닙니다.

# NH선물 REST API Pioneer 3주차 — EIST

**Election Information Shock Trading — 현재 상태: PARTIAL / 실증 성과: NOT VERIFIED**

2026-11-02 갱신. 과제 기간 10/31~11/06, 제출 11/06 23:59 KST.
기본 실행은 주문 없는 REPLAY다. **NH 해외 모의 MES 1계약의 주문·체결·청산을 실제 검증했다.**
실계좌 주문과 Polymarket 주문은 없다. `b3-demo`로 선거 전략→모의주문→청산 루프를 연결했지만,
현재 CLOB 451·시장 미고정으로 실제 B3 진입은 차단된다. `demo-roundtrip`은 별도 연결 검증이다.
[실제 모의 검증 보고서](DEMO_VALIDATION.md), [실행 증빙](../results/demo_roundtrip_20261102/run_manifest.json).
추가로 [B3 실제 데이터 무주문 검증](AUTOTRADE_VALIDATION.md)을 수행했다.
312개 실제 관측·24회 판단에서 유효 진입 0회, 추가 주문 0건이었다. CLOB 451로 전체 자동매매는 계속 차단된다.
[451 원인과 B3 모의주문 연동 보고서](B3_INTEGRATION.md)에 후속 구현·검증을 기록한다.

## 1. 프로젝트 개요

미국 중간선거 개표 중 Polymarket 상원 다수당 확률의 급변에
MES 미래 수익률·변동성의 추가 예측 정보가 있는지 검사하는 연구 시스템이다.
확률의 상승/하락을 선물의 매수/매도로 매핑하지 않는다.
확률 충격은 거래 시점 필터, 방향은 MES 돌파와 MNQ 확인으로 정한다.
수익성을 가정하지 않으며 합성 자료의 손실도 그대로 보고한다.

## 2. 거래소·상품·월물

|역할|거래소|2026-12 CME 표기|NH 마스터 관측 코드|승수 USD/pt|가격틱|틱 가치 USD|통화|
|---|---|---|---|---:|---:|---:|---|
|거래 대상 1계약|CME|MESZ26|MESZ26|5|0.25|1.25|USD|
|확인 신호 전용|CME|MNQZ26|MNQZ26|2|0.25|0.50|USD|

[공식 CME fact card](https://www.cmegroup.com/trading/equity-index/files/cme-micro-e-mini-futures-fact-card.pdf),
[공식 상품 안내](https://www.cmegroup.com/ko/cme-group-futures-exchange/micro-futures.html).
NH 코드와 틱 정보는 [실제 공개 마스터 증빙](../results/nh_master_evidence.json)에 있다.
`FCME`는 NH 마스터의 선물 시세용 거래소 코드다. 11/2 모의 서버에서 MESZ26 1계약 매수·매도 체결을 확인했다.
마스터 행의 `trdf=0`을 실시간 세션 허용이나 주문 가능 수량으로 대체하지 않는다.
매매 손익은 USD, 원화 환산 손익·환전비용은 미산출이다.

## 3. 경제적 배경과 가설

- H1: 확률 급변이 MES 단기 미래 수익률/변동성에 추가 정보를 제공한다.
- H2: MES 돌파와 MNQ 방향 일치가 돌파의 유효성을 높인다.
- H3: 확률 충격 필터가 동일한 가격 전략의 비용 차감 후 성과를 개선한다.

모두 미검증이다. 공통 뉴스에 대한 동시 반응, 선물 가격의 선행, 거래 재개 효과,
호가 폭 확대와 API 지연은 대안 설명이다. 상관관계, Granger 예측력, 체결 가능한 초과수익은 서로 다르다.
이번 구현은 서술 통계와 lead-lag 상관을 제공하며 Granger 인과나 통계적 유의성을 주장하지 않는다.

## 4. 선행연구와 이번 구현의 차이

[LLM as a Risk Manager, ACL 2026](https://aclanthology.org/2026.acl-industry.68/)은
통계적 관계 후보를 자연어 메커니즘 평가로 재순위화한다.
EIST는 선거 확률 충격의 추가 가치를 가격 기반 비교군으로 검증하는 별도 실험이다.
현재 전략에 LLM 호출·뉴스 감성 점수·사후 설명 기반 진입은 없다. 원논문 재현이라고 부르지 않는다.

## 5. Polymarket 데이터

Gamma는 검색/정의, CLOB는 YES outcome 최우선 bid/ask 관측에 사용한다.
[공식 검색 문서](https://docs.polymarket.com/market-data/discover-markets),
[호가 문서](https://docs.polymarket.com/market-data/prices-order-books),
[가격 이력 문서](https://docs.polymarket.com/api-reference/markets/get-prices-history).

실제 Gamma 조회에서 이벤트 32224, 시장 562793(민주당)/562794(공화당) 후보를 확인했다.
결과 정의·YES token·상태·공급자 liquidity/volume은 [공개 API 조사](../results/public_api_audit.json)에 보존했다.
**CLOB /book HTTP 451로 현재 호가 유효성 미검증, 최종 시장은 미선택**이다.
재고·확률을 만들어 채우지 않으며 접근 제한을 우회하지 않는다.

선택 명령은 이진 Yes/No 결과, 상원 통제 정의, 활성 상태, token 대응과 실제 호가를 확인한 뒤
배타 생성 파일에 identity와 해시를 고정한다. 이후 ID/정의 변경은 오류다. 이벤트 중 자동 시장 전환 없음.
현재는 CTF token ID만 지원하며 Protocol V2 position ID 시장은 명시적으로 차단한다.
별도 API 키·지갑·Polymarket 계정·주문 기능이 없다.

CLOB 가격 이력은 과거 bid/ask·수신 시각을 제공하지 않으므로 실행 가능한 과거 midpoint로 간주하지 않는다.
그 이력 API 결과는 THEORETICAL_ONLY로 분리한다.

## 6. 신호 및 진입·청산 규칙

`p(t) = (best_bid + best_ask)/2`, `shock = p(t)-p(t-300초)`.
t는 결정 시점의 이용 가능 정보 시각이다. t-300초 **이하**의 최근 수신 관측을 선택하며 허용 차이는 30초다.
확률 충격 임계값은 0.03(3%p), 검증된 최적값이 아니다.

현재 완료 MES 1분봉을 t라고 할 때 직전 10봉 `bars[-11:-1]`의 high 최대/low 최소를 기준으로 한다.
현재 종가가 상단보다 높으면 +1, 하단보다 낮으면 -1, 같으면 0이다.
타임스탬프 의미 확인·complete=true·봉 끝<=수신 시각인 봉만 사용한다.
15개 연속 1분봉이 있어야 10봉 돌파와 14개 true range 평균 ATR을 모두 계산한다. ATR은 단순평균 정의다.

MNQ는 동일 완료시점과 180초 전 완료봉 종가의 log return.
MES/MNQ 봉 끝·수신 시각 차이는 각각 최대 5초다. MNQ가 없거나 방향 불일치이면 B3 차단.

|전략|MES 돌파|이벤트 시간|확률 충격|MNQ|
|---|---|---|---|---|
|B0|사용|미사용|미사용|미사용|
|B1|사용|사용|미사용|미사용|
|B2|사용|사용|사용|미사용|
|B3|사용|사용|사용|사용|

모든 전략에 동일한 MES 호가 품질·ATR·손실/수량/보유시간 제한을 적용한다.
B3에 추가된 Polymarket·MNQ 자료도 각각 유효성 검사를 통과해야 한다.
실제 모의거래 후보는 B3뿐이며 B0~B2로 자동 강등하지 않는다.

신호 종가에서 체결하지 않는다. 신호 후 수신되고 관측 시각도 신호 이후인 다음 유효 호가에서
전체 진입 조건을 재검증한다. 10초 안에 실행 호가를 못 받으면 후보를 취소한다.
최대 보유 600초, 손절/익절/세션 종료/비상 중지 시 청산 의도를 만들고 그 이후 호가에서 로컬 체결한다.
최종 시세가 없으면 임의 종가 청산 없이 잔여 포지션을 기록한다.

## 7. 시간·캘린더·데이터 품질

내부 UTC, `zoneinfo`의 America/New_York, America/Chicago, Asia/Seoul 사용.
[2026-11-01 DST 종료](https://www.nist.gov/pml/time-and-frequency-division/popular-links/daylight-saving-time-dst)를 반영한다.
당일 18:00 ET = 다음날 08:00 KST, 17:00 CT = 다음날 08:00 KST다.

CME 기본 17:00~16:00 CT 세션, 16:00~17:00 유지보수와 주말 차단.
구형 문서의 15:15~15:30 CT 중단도 보수적으로 차단한다. 실제 세션 확인을 대체하지 않으며
이번 09:00~14:00 KST 창 밖이다. 재개 후 15분 신규 진입 차단은 CT에 연결하여 DST를 처리한다.
11/4 08:00~08:15 KST는 진단 구간, 기본 이벤트 거래 창은 **11/4 09:00 이상~14:00 미만 KST**.
일반 주간 관찰을 이 창으로 확대하거나 가짜 결과 발표를 만들지 않는다.

[events.csv](../config/events.csv)는 KY/IN의 ET·CT 지역, GA, VA 공식 투표 종료 시각을 담은 **부분 캘린더**다.
50개 주 전체를 검증했다고 주장하지 않는다. 투표 종료는 개표 결과 관측 시각이 아니다.
법원 연장 가능성이 있어 실제 운영 전에 출처 재확인이 필요하다.
개표 뉴스/실제 결과 발생 시각은 수집하지 않았으며 PM provider/수신, 선물 관측/수신,
decision, submission, execution 시각을 각각 보존한다.

|초기 품질 설정|값|이유|
|---|---:|---|
|확률 수신·provider 최대 경과|30초|짧은 충격 필터의 오래된 호가 차단|
|확률 spread 최대|0.04|4%p 이상 불확실한 midpoint 차단|
|5분 as-of 오차|30초|미래 관측 대신 제한된 과거 관측|
|선물 호가 최대 경과|5초|늦은 가격의 체결 금지|
|MES 호가 spread 최대|4틱|넓어진 호가에서 신규 진입 차단|
|완료봉 최대 경과|65초|1분 주기+작은 수집 지연|
|시장 간 시각 차이|5초|비동시 비교 차단|
|provider 시계 허용 편차|2초|초과 미래 provider 시각 차단|
|ATR 상한|10pt|급변/오염 구간 차단|

값은 초기 운영 가정이다. 동일 provider update ID/시간·해시의 반복으로 freshness를 새로 만들지 않는다.
새 데이터가 무효일 때 이전 정상 관측으로 조용히 되돌아가지 않는다.
REAL/SYNTHETIC 혼합 파일, provenance 누락, naive timestamp를 차단한다.
수신 시각순 안정 정렬을 사용하고 provider 시각 역전은 격리한다.

## 8. NH선물 API 구현 상태

[조사·지원 매트릭스](AUDIT.md), [기계 판독 목록](../results/nh_api_matrix.json) 참조.

- 공식 SDK의 해외 요청 필드와 로컬 참조 구현 대조.
- 최신 공개 마스터에서 월물·코드·틱 정보 실제 확인.
- 기록 응답/Mock 어댑터의 상품 확인 및 호가 정규화 구현.
- 11/2 해외 DEMO 인증, MES 현재가·MES/MNQ 호가, 잔고·주문가능수량, MES 1계약 주문·체결·청산 검증.
- MES/MNQ DEMO 분봉은 연속 관측에서 KST 시작 라벨 확인. 전용 shadow 수집기는 사전 증빙과 봉 끝+2초 조건을 요구한다.
- 1계약 전체 체결의 누적수량·평균체결가·마지막체결가를 대조. 다계약 개별 체결 복원은 미지원.
- 해당 모의 왕복 수수료는 4 USD로 계좌 증감과 대조. 실계좌 요율 및 STOP/OCO 서버 보호는 NOT VERIFIED.

REPLAY는 완전 오프라인 실행 가능하다.
SIMULATE 모드 선택지는 존재하지만 NH 실시간 어댑터가 BLOCKED라 종료코드 2로 중단된다.
기존 `--mode BROKER_DEMO` 단독 실행은 차단되며, 전용 `b3-demo` 명령이 증빙·상태 복구를 요구하는 연결 경로다.
이 경로는 실제 NH 사전검사에서 CLOB 451·시장 미고정으로 신규 진입 0건을 확인했다.
`demo-roundtrip --enable-demo-orders`는 별도 모의 연결 검증이며 MES 1계약 왕복만 허용한다.
config의 boolean만 수정하여 전략 주문을 열 수 없다. 실계좌 주문 transport는 구현하지 않았다.

## 9. 시스템 구조

`data/`는 읽기 전용 어댑터와 시점 정렬, `strategy/`는 feature/signal/risk,
`execution/`은 원장·잠금·로컬 체결, `research/`는 재생·비용·평가를 담당한다.
REPLAY와 B3 DEMO 실행에 같은 signal/risk 함수를 적용한다.
`B3DemoEngine → DemoExecutor → NHBrokerDemo`는 신호/위험 청산을 연결한다.
실제 브로커 주문 의도는 fsync+원자적 JSON 교체로 저장한다. 기존 SQLite 원장의 범용 부분체결 테스트도 유지한다.
**Mock 전체 경로는 검증했지만 실제 B3 end-to-end 모의체결은 미검증이다.**

`FLAT → ENTRY_PENDING → PARTIALLY_FILLED / OPEN → EXIT_PENDING → FLAT`.
UNKNOWN, UNRESOLVED, SYNC_REQUIRED는 별도 상태다.
SQLite 트랜잭션에 주문 의도를 저장한 뒤 Mock transport를 호출한다.
중복 intent/fill, cancel 미확인, 브로커 잔고/미체결 불일치는 새 주문을 차단한다.
재시작 시 반드시 새 broker snapshot과 대조한다. 응답 유실 주문은 자동 재전송하지 않는다.
부분체결 테스트는 원장 일반성 확인을 위해 3계약 fixture를 사용하지만 전략 설정은 MES 1계약으로 고정한다.
폴링 지연 및 체결 시각 차이를 실제 통신 지연으로 포장하지 않는다.

## 10. 위험 관리

- MES 1계약, 신규 미체결 1개 이하, KST 일자당 신규 진입 최대 2회.
- 계획 손절 USD 25 이하, 일일 손실 USD 50에서 신규 진입 중단.
- 손절틱 = clamp(ceil(0.75 × ATR14 / 0.25), 8, 20).
- 익절틱 = ceil(손절틱 × 1.5). 최대 보유 10분.
- ATR 결측/10pt 초과, stale data, 포지션 불일치, 이벤트/세션 밖에서 진입 차단.
- 위험 청산 판단은 새 신호보다 우선하며 PM/MNQ 결측 자체가 청산을 막지는 않는다.
- emergency_stop은 신규 진입 차단과 다음 유효 호가 청산 의도를 만든다.

25달러는 **비용 전 계획 손절 거리**의 한도이며 손실 보장이 아니다. 갭·슬리피지·수수료 때문에 초과할 수 있다.
실제 서버 보호주문은 미검증이다. 로컬 감시 프로세스 종료/통신 장애 때 보호된다고 주장하지 않는다.
청산할 다음 시세가 없으면 safe_to_stop=false와 잔여 수량을 남긴다.
SingleWriter 잠금 파일은 장애 후 자동 삭제하지 않으며 운영자가 기존 프로세스와 계좌 상태를 먼저 확인해야 한다.

## 11. 평가와 OOS 통제

훈련 날짜 <= 11/3, 평가 날짜 >= 11/4(KST). 과거 봉은 warm-up에만 사용할 수 있고
훈련 구간 신호로 평가 장부에 진입하지 않는다. 이벤트 스터디도 날짜 partition을 분리하고
forward horizon이 분할 경계를 넘으면 라벨을 제외한다. 학습·파라미터 탐색은 구현하지 않았다.

확률 충격 이후 1/3/5/10분 midpoint log return, 절대수익률, 실현변동성,
평균/중앙값/10·90분위, 방향/시간대, 양방향 돌파 빈도, 직전 5분 MES 수익률을 산출한다.
10분 이내 겹치는 충격은 대표 사건 하나로 묶는다. 정상 관측 대조군은 무작위/인과 대조군이 아니다.
이벤트 스터디 midpoint 수익률은 거래 PnL이 아니다.
`lead_lag.csv`의 과거/미래 상관은 서술 통계이고 공통 원인이나 누출을 배제한 알파 증거가 아니다.

`freeze`는 깨끗한 커밋, 이벤트 이전 시각, 실제 시장 잠금이 있어야 정식 실행된다.
config/calendar/selection/code hash와 commit SHA를 기록한다.
`freeze --parameters-only`는 초기 파라미터만 기록하며 실험 전체 사전등록/OOS로 인정하지 않는다.
현재 실제 시장이 미선택이므로 정식 사전등록은 미완료다. 사후에 이 이벤트에 맞춰 바꾼 값을 OOS로 보고하지 않는다.
실제 선거는 1회이며 짧은 표본의 유의성·Sharpe·연율화 수익률은 제시하지 않는다.

## 12. 실행 결과

실제 시세·실제 체결을 이용한 EIST 성과는 **NOT VERIFIED**다.
확인된 실자료에는 공개 NH 마스터, Gamma 시장 메타데이터, NH 모의 시세·계좌·체결 응답이 있다.
11/2 09:39:07 KST MESZ26 1계약 매수 7,642.00, 09:39:55 매도 7,640.75.
손익 -6.25 USD, 모의 수수료 4 USD, 계좌 증감 -10.25 USD. 보유·미체결 모두 0으로 종료했다.
이는 사용자 승인 연결 검증이며 B0~B3 또는 선거 사건의 성과에 합산하지 않는다.
분석 fixture 2,250개 관측은 전부 고정 규칙으로 만든 SYNTHETIC이다.

합성 fixture의 기본 시나리오(추가 슬리피지 0틱, 수수료 0 가정)는
B0~B3 각각 완료 거래 2건, 총손익/가정 순손익 **-62.50 USD**, 승률 0%, 종료 FLAT이다.
동일 결과는 필터 효과를 입증하지 않는다. 손절을 넘는 갭 손실을 의도적으로 포함한 기능 fixture다.
결과는 `results/final_replay/synthetic_*`에 기록한다.
0/1/2틱 추가 슬리피지 × 편도 0/1/2.5 USD 가정 수수료 × 4전략 = 36개 시나리오.
실제 성과가 없는 경우 일반 이름의 empirical CSV를 허위 값으로 채우지 않는다.

## 13. 체결가격과 비용

매수는 다음 ask, 매도는 다음 bid. 청산은 반대 호가.
추가 슬리피지는 각 체결가격에 불리한 방향으로 반영한다.
`gross_pnl=(exit_price-entry_price)×side×5×quantity`.
`net_pnl=gross_pnl-commission-other_fees`. 현재 기타 비용 미확인 상태는 **0 가정**의 시나리오 결과다.
합성 분석의 비용은 가정이며 실계좌 수수료·기타 비용은 미확인이다.
별도 연결 검증의 모의 비용은 [실제 모의 보고서](DEMO_VALIDATION.md)에 분리한다.
`reference_gross_pnl`은 추가 슬리피지 전 호가 기준, `slippage_cost`는 두 gross의 차이다.
이미 체결가격에 반영한 spread/슬리피지를 net에서 다시 차감하지 않는다.

보고 지표: 신호/차단/진입/완료 수, 승률, 평균/분포/총·순손익, PF, 완료거래 MDD,
비용 민감도, 로컬 체결률, 신호→가상체결 시간, B3-B0 차이.
MDD는 완료 거래 누적손익 기준으로 표시하며 장중 MDD와 구별한다.
합성 비교표의 실제 broker 체결률·주문 지연은 N/A. 무거래 또는 분모 0인 지표도 N/A.

## 14. 실패 사례·한계

- CLOB /book HTTP 451, 접근 제한 우회 없음. 시장 선택·확률 수집·실증 검증 미완료.
- NH 분봉 시각 검증은 관측한 DEMO 피드에 한정. 다계약 체결별 ID, 실계좌 수수료, 취소·보호주문은 미검증.
- 최초 모의 응답의 성공 코드 `00000` 오분류로 중단: 실제 잔고 1계약을 감지하고 재시작 복구로 청산. 중복 주문 없음.
- 기존 단독 `--mode SIMULATE/BROKER_DEMO`는 BLOCKED. 실제 단일 왕복 체결은 연결 검증 목적의 별도 명령에서 수행했다.
- `b3-demo`는 지속 신호/주문/청산을 연결한 후속 경로이며 실제 데이터 조건 충족 전에는 신규 진입하지 않는다.
- HTTP 451 본문 1026은 Cloudflare의 legal 제한 분류. 구체 국가·법률은 확인되지 않았다.
- PM 확률 충격만 관측하며 실제 개표 뉴스 도착 시각은 없음.
- REST 폴링 지연, 호가 깊이/대기열/시장 충격 모형 미지원.
- 세션은 기본 주간 규칙과 broker session flag만 표현. 완전한 거래소 휴일/조기폐장 달력 미구현.
- 기존 2주차 테스트의 날짜 의존 실패와 샌드박스 이슈는 별도로 기록; 기존 파일 수정 없음.
- 실제 주문 화면 없음. [screenshots 안내](../screenshots/README.md)는 화면 증빙을 대체하지 않는다.

## 15. 실행 방법

저장소 루트에서 Python 3.10 이상:

```powershell
python -m pip install -r week03/requirements.txt
python -m week03.src.main
python -m week03.src.main --output week03/results/my_replay
python -m week03.src.main api-status
```

출력 폴더는 새 폴더여야 한다. 기본값은 UTC timestamp를 붙여 기존 결과를 덮어쓰지 않는다.
선택적 그래프: matplotlib 설치 시 생성한다. fixture 재생에는 네트워크/인증정보가 필요 없다.

합법적으로 CLOB 읽기 접근이 허용되는 환경에서 공개 읽기만 수행:

```powershell
python -m week03.src.main polymarket-discover
python -m week03.src.main polymarket-inspect 562793
python -m week03.src.main polymarket-lock 562793 week03/config/market_selection.json --rationale "상원 다수당 이진 정의와 현재 호가를 검토한 선택 근거"
python -m week03.src.main polymarket-collect week03/config/market_selection.json week03/results/probability_capture.jsonl --count 60 --interval 5
```

562793은 조회로 존재를 확인한 후보 예시이며 최종 선택 확정이 아니다.
정의·현재 호가 검사가 실패하면 잠금/수집이 중단된다.
성공 후 strategy.yaml의 selection_file을 `config/market_selection.json`으로 설정하고 검토·커밋한다.
그 다음 이벤트 전에 `python -m week03.src.main freeze week03/results/experiment_freeze.json`.
freeze 파일을 사용할 때는 REPLAY에 `--freeze-file`로 전달한다.

전략 자동매매 전에는 PM 시장 고정·확률 이력과 신규 실행 루프의 실제 B3 모의체결 검증이 남아 있다.
단일 계약 체결을 사용하며 다계약 체결별 ID와 서버 보호주문은 미검증이다.
현재 `--mode BROKER_DEMO --enable-demo-orders`만 실행해도 주문은 열리지 않는다.

승인된 연결 검증의 명령은 다음과 같다. **실행 시 모의 주문이 발생한다.**
이 작업 공간의 1회 검증은 이미 완료돼 재실행하면 새 주문을 차단한다.

```powershell
python -m week03.src.main demo-roundtrip --enable-demo-orders
# 미완료 실행 복구 전용: 기존 주문을 조회하며 같은 진입 의도를 다시 전송하지 않음
python -m week03.src.main demo-roundtrip --enable-demo-orders --resume
```

자격 정보는 사용자 홈 `NHFutures/config/config.yaml`의 `paper.overseas`만 읽는다.
목적지는 `https://apidemo.futures.co.kr`로 고정된다. 개인 원장·응답은 Git 제외된 `week03/runtime/mes_demo_roundtrip/`에 보관한다.
시장가 청산이 접수되지 않거나 조회가 계속 실패하면 UNRESOLVED와 safe_to_stop=false를 유지한다.

실제 데이터 B3 검증은 주문 권한이 꺼진 별도 명령으로 실행한다.

```powershell
python -m week03.src.main shadow-validate --semantics week03/results/election_shadow_20261102/bar_semantics.json --seconds 120 --interval 5 --output week03/runtime/shadow_next
```

분봉 증빙 적용 범위·실제/합성 결과·남은 차단 조건은 [자동매매 검증 보고서](AUTOTRADE_VALIDATION.md) 참조.

후속 주문 연동의 명령과 검증 결과는 [B3 연결 보고서](B3_INTEGRATION.md) 참조.
`b3-demo`는 명시적 모의 활성화, 실제 CLOB 시장 잠금·사전등록 등 조건을 모두 요구하며
현재 451 환경에서는 새 주문을 보내지 않는다. 합성 전체 경로 검증은 다음 명령으로 재현한다.

```powershell
python -m week03.tests.replay_b3_integration --output week03/runtime/synthetic_b3_next
```

## 16. 테스트·재현

```powershell
python -m pytest week03/tests -q
python -m week03.validate
```

`validate`는 네트워크를 사용하지 않고 실제 pytest 결과/종료코드를 results/tests_report.json에 저장한다.
[검증 목록](TEST_MATRIX.md)과 [테스트 결과](../results/tests_report.json)를 함께 확인한다.
최신 B3 주문 연동까지 포함한 전체 결과는 [173개 통과 증빙](../results/b3_integration_20261102/tests_report.json)에 있다.
각 결과 manifest에 commit SHA, 코드 내용 해시, 설정 해시, 원본 입력 해시, 기간·출처·합성 여부를 기록한다.
코드 커밋 이후 생성한 결과는 별도 증빙 커밋에 보존하므로 manifest의 코드 SHA와 최종 증빙 커밋 SHA가 다를 수 있다.

## 17. 결론

오프라인 연구·실행 모형과 주요 안전 경계는 검증했다.
해외 모의계좌에서 MES 1계약 주문·체결·청산 및 재시작 복구를 실제 확인했다.
실제 분봉·호가를 사용한 B3 판단과 데이터 결측·이벤트 구간 밖 진입 차단도 확인했다.
선거 확률의 추가 예측력과 거래 가능한 수익은 미검증이다.
지속적인 전략/브로커 연결 코드는 구현했다. 공개 CLOB 접근이 정상화되고 실제 B3 모의체결을 검증한 뒤
선거 사건을 탐색적으로 평가해야 한다. 서버 보호주문은 여전히 미검증이다.
