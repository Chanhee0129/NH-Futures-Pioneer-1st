# Macro Event-Driven Trading: Economic Surprise & Post-Announcement Price Discovery

**NH Futures Pioneer Week05 · 2026-11-18 KST · 제출 마감 2026-11-20 23:59 KST**

현재 결론은 **NO_GO**이다. 수집기, 이벤트 특징, Continuation/Reversal, 비용을 반영한 백테스트,
LLM 실제 행동 경로, DEMO 주문 어댑터와 안전장치를 구현했다. 그러나 **유효한 GBP 이벤트 창,
과거 최초 발표값과 Consensus, 검증된 기대수익, 실제 DEMO 체결을 확보하지 못했다.**
이 제출물은 수익 전략 완성 보고서가 아니라, 실행 가능한 연구 코드와 실패 원인을 재현하는 검증 결과다.

새 코드의 자동 테스트 **77개 통과**, 기존 회귀 테스트 **418개 통과·1개 건너뜀·148개 subtest 통과**.
실제 Week05 NH 주문 **0건**, 실제 모델 호출 **0건**이다. 합성 테스트의 주문을 모의계좌 체결로 표시하지 않는다.
> **2026-11-18 16시대 추가 (`feat/week05-llm-decision`)**: `run.py --decision-mode llm`이 LLM 결정을 실제 주문 경로에 연결한다.
> 코드 경로 LLM → Risk Gate → NH REST 해외 모의주문은 FakeBroker 통합 테스트로 검증했다(158개 통과).
> 실제 NH 모의투자 서버 주문은 **0건**(NH_MOCK_ORDERS=0)이며, 수익성·승인 게이트 미충족으로 전송 전에 차단된다.
> GBP48 과거 연구 판정은 **EXPLORATORY_NO_GO**다. 상세: [LLM_DECISION_REPORT.md](results/LLM_DECISION_REPORT.md).

근거: [자동 테스트](results/week05_tests.txt), [기존 회귀 테스트](results/regression_tests.txt),
[30개 필수 시나리오 매핑](results/test_matrix.csv), [최종 판정](results/completion.json).

## 1. 연구 질문과 경제적 메커니즘

영국 CPI·소매판매 발표는 인플레이션, 성장, BoE 정책 기대를 바꿀 수 있다. 새로운 정보가 GBP 가격에
반영되는 동안 참가자의 해석과 주문 도착 속도가 달라 추세가 이어지거나 초기 반응이 되돌려질 수 있다.
발표 → 기대의 수정 → 가격 충격 → 지속 또는 반전이라는 경로를 연구한다.

높은 CPI를 무조건 GBP 매수로 연결하지 않는다. 성장 우려, 미국 금리와의 상대 변화, 위험 선호,
근원·서비스 물가와 PPI의 동시 발표가 결과를 바꿀 수 있다. 가격 방향을 경제지표 부호에 고정하지 않는다.

| 가설 | 반증 가능한 관찰 | 현재 판정 |
|---|---|---|
| H1: 발표 후 지속 | 초기 충격 방향으로 이후 5·15·30분 수익이 이어지고, 고정 정책의 OOS 순손익이 비용을 넘는가? | 미검증 |
| H2: 초기 과잉 반응의 반전 | 되돌림 확인 후 반대 방향 거래의 OOS 순손익이 양수인가? | 미검증 |
| H3: Surprise 조건부 개선 | 실제 사전 Consensus를 추가했을 때 동일 이벤트의 OOS 결과가 가격 기준선보다 개선되는가? | Consensus 부재로 차단 |

이 문서의 H1/H2/H3는 Week05 연구 가설이다. 기존 주차의 동명 전략을 변경하지 않았다.

## 2. 상품과 실제 확인 범위

기본 연구 상품은 **M6B 1계약**이다. CME 공식 명세와 NH 마스터에서 틱 크기·가치를 확인했다.

| 상품 | 계약 크기 | 최소 틱 | 틱 가치 | 현재 NH 코드 |
|---|---:|---:|---:|---|
| Micro GBP/USD | 6,250 GBP | 0.0001 USD/GBP | $0.625 | M6BZ26 |
| British Pound | 62,500 GBP | 0.0001 USD/GBP | $6.25 | 6BZ26 |

출처: [CME Micro FX 명세](https://www.cmegroup.com/markets/microsuite/fx.html),
[CME GBP 상품 설명](https://www.cmegroup.com/education/lessons/british-pound-product-overview),
[NH 조회 결과](results/selected_instruments.json).

두 코드의 현재가·호가·분봉 응답을 실제로 받았다. `product-expiry`의 `occurs1_exp_dt`는 두 GBP 월물 모두
`20261214`였다. [API 감사 기록](results/api_audit.json)의 `expiry:` 행에 보관했다.
과거 시점의 활성 월물·롤오버 선택은 검증하지 않았다. 현재 Z26 월물을 과거 모든 날짜의 대표 월물로 간주하지 않는다.

신규 주문 가능 수량 조회는 M6B·6B·MGC 모두 매수·매도 **0**을 반환했다. 이는 이 계좌의 해당 시점
신규 주문 여력 결과이며, 상품이 모든 DEMO 계좌에서 영구적으로 미지원이라는 증거는 아니다.
6B는 별도 위험 한도를 검증하지 않았으므로 실행 엔진에서 차단한다. M6B 실패 시 자동 대체하지 않는다.

## 3. 실제 경제 이벤트와 시각

작성·수집은 2026-11-18 00시대 KST에 진행했다. 아래 두 이벤트는 모두 **발표 전**이다.
런던 `Europe/London`과 서울 `Asia/Seoul`을 사용하며, 11월은 GMT이므로 07:00 런던 = 16:00 KST다.
BST 기간의 같은 07:00 발표는 15:00 KST로 변환된다.

| 이벤트 | 예정 KST | 함께 확인한 공개 정보 |
|---|---|---|
| 영국 2026년 10월 CPI | 11월 18일 16:00 | CPI 시계열·PPI 및 시계열; 근원·서비스 물가는 CPI 발표 묶음의 세부값을 따로 확인해야 함 |
| 영국 2026년 10월 소매판매 | 11월 20일 16:00 | 소매판매 시계열·공공재정 및 시계열 |

공식 출처: [ONS CPI 일정](https://www.ons.gov.uk/releases/consumerpriceinflationukoctober2026),
[ONS 소매판매 일정](https://www.ons.gov.uk/releases/retailsalesgreatbritainoctober2026),
[ONS 발표 달력](https://www.ons.gov.uk/releasecalendar).
저장한 동시 발표 목록은 [upcoming_events.json](results/upcoming_events.json)이다. 임대료·주택가격 등
18:30 KST 발표를 16:00 동시 발표로 섞지 않았다. 이번 주 Actual을 미리 채워 넣지 않았다.

## 4. 수집·정제와 실제 데이터 규모

기존 로컬 Week05 수집기를 별도 worktree로 복사한 뒤 패키지 경로, 장기 페이징, 안전한 출력 위치를 보완했다.
원본 스크립트 해시는 [inherited_provenance.json](results/inherited_provenance.json)에 남겼다.
새로 실행한 NH HTTP 호출은 **491회**이며, 이전 로컬 증거 102회를 별도로 포함했다.
원시 응답은 약 127 MB로 Git에서 제외했다. 공개 샘플은 실제 이벤트 주변 **1,305개 봉**이다.

| 월물 | 고유 1분봉 | 반환된 기간(KST 날짜) | 추가 연속조회 결과 | 봉 시작 시각 확인 |
|---|---:|---|---|---|
| M6BZ26 | 19,623 | 2026-07-07 ~ 11-18 | 40페이지 후 서버 커서 종료 | **NOT_VERIFIED** |
| 6BZ26 | 65,501 | 2026-05-18 ~ 11-18 | 133페이지, 요청 시작일 도달 | 기존 WS와 1개 온전한 분의 OHLC 일치 |
| MGCZ26 | 137,529 | 2026-05-18 ~ 11-18 | 278페이지, 요청 시작일 도달 | 기존 WS와 1개 온전한 분의 OHLC 일치 |

근거: [data_inventory.json](results/data_inventory.json). 고유 봉 222,653개 중 수집 당시 미완성 봉 2개를
제외한 222,651개를 로컬 정제 데이터로 저장했다. 닫힌 봉의 상충 버전, 관측된 0 거래량, 누락 거래량은
각각 0개였다. **봉 자체가 없는 분을 거래량 0인 봉으로 생성하지 않았다.**

요청 날짜·요청 개수와 반환 날짜·개수가 다를 수 있었다. 날짜 인자만 믿지 않고 실제 타임스탬프와
`nxt_key`를 검사했다. 5분봉도 별도로 호출했고 1분봉 정제에서는 제외했다. 중복은 월물·시각으로 제거하되
확정 봉의 OHLCV가 다르면 오류 처리한다. 수정된 값을 조용히 덮어쓰지 않는다.

6B·MGC의 첫 반환 시각이 6개월 전이라고 해서 6개월의 완전한 활성 월물 시계열을 확보한 것은 아니다.
M6B의 커서 종료 역시 다른 월물까지 포함한 공급자 보존 한도의 증거가 아니다. 연속선물 가격을 실제 월물 가격에 혼합하지 않았다.

![실제 데이터 범위와 이벤트 창 완전성](screenshots/data_coverage.png)

## 5. 이벤트 자료와 Point-in-Time 제한

과거 CPI·소매판매 **48개 발표일**(2024-11-20 ~ 2026-10-23)과 이번 주 예정 이벤트 2개를 확보했다.
ONS 날짜별 본문에서 Actual 48개를 파싱했지만, 현재 읽은 본문이 최초 공개본이라는 증명은 없다.
따라서 최초 발표값 검증 **0개**, 발표 직전 Consensus **0개**로 기록했다.
근거: [economic_events.csv](results/economic_events.csv), [공급자 접근 상태](results/provider_comparison.csv).

[Trading Economics PIT 문서](https://docs.tradingeconomics.com/economic_calendar/point-in-time/)에서
`Forecast`와 `TEForecast`가 별개 필드임을 확인했다. 계정 자격증명과 이용 권한은 확보되지 않았다.
서비스 결제·가입이나 제한 우회는 하지 않았다. ONS 수정 가능 본문이나 현재 예상치를 과거 Consensus로 대체하지 않는다.

`event_time`은 예정 발표 시각, `published_at`은 공개 시각, `received_at`은 실제 수신 시각,
`available_at`은 처리 후 이용 가능 시각, `decision_time`은 판단 시각이다.
`available_at <= decision_time`이 아니면 계산에 사용할 수 없다. 분봉은 종료 시각도 이 조건을 만족해야 한다.
오늘 다운로드한 과거 분봉의 수신 시각을 과거 봉 종료 시각으로 소급하지 않았다.

가격만 사용하는 전략은 Consensus 없이 동작할 수 있다. 다만 이번 데이터에서는 GBP 이벤트 창의 필수 분봉이
누락돼 가격 전략도 검증 단계로 넘어가지 못했다. 현재 상태는 **PARTIAL_DATA / CONSENSUS_UNAVAILABLE / DEMO_UNAVAILABLE**이다.

## 6. 계산식과 신호

`t0`를 발표 시각, `Ppre`를 발표 직전 확정 봉 종가로 둔다. 처음 3분에는 진입하지 않는다.
아래 값은 완료·수신된 봉만 사용한다. 초기 연구값은 수익성이 확인된 최적값이 아니다.

| 특징 | 계산 |
|---|---|
| 발표 전 범위 | `[t0-30분, t0)`의 고가 최댓값·저가 최솟값 |
| 1분 변동성 | 발표 전 30봉에서 계산한 29개 로그수익률의 표본 표준편차 `sigma` |
| 5분 실현변동성 | 마지막 5개 확정 로그수익률 제곱합의 제곱근 |
| 최초 충격 | `I3 = log(P[t0+3분] / Ppre)` |
| 표준화 충격 | `Z = I3 / (sigma * sqrt(3))` |
| 초기 최대 상승·하락 | 첫 3봉 고가·저가와 `Ppre` 차이 |
| 되돌림 | `sign(I3) * (초기 방향 극값 - 현재 종가) / abs(초기 극값 - Ppre)` |
| 거래량 비율 | 초기 3봉 평균 거래량 / 발표 전 30봉 평균 거래량; 미확보 시 null |
| 변동성 변화 | 초기 3개 로그수익률 표준편차 / 발표 전 `sigma` |
| 최근 방향·5/15분 변화 | 각각의 두 확정 가격 사이 로그수익률; 길이가 부족하면 null |
| Surprise | 검증된 최초 Actual − 실제 발표 전 Consensus, 같은 단위일 때만 계산 |

원시 Surprise를 지표 단위가 다른 CPI와 소매판매 사이에서 직접 합치지 않는다. 과거 동일 시간대
변동성 정규화는 향후 확장 항목이다. 현재는 발표 전 정보만으로 기대 3분 변동성을 추정한다.

**Continuation**: `abs(Z)>=1.5`, 발표 전 범위 이탈, 3분 이후 완료 봉 종가가 초기 극값을 1틱 이상
추가 돌파하고 직전 종가보다 같은 방향으로 움직일 때 후보가 된다.

**Reversal**: 유의미한 초기 충격 후 50% 이상 되돌림, 직전 종가 대비 역방향 이동이 함께 나타나고,
아직 발표 전 가격까지 되돌아갈 공간이 있을 때 후보가 된다. 단순 과매수만으로 매도하지 않는다.
서로 충돌하는 후보가 있으면 거래하지 않는다.

손절 틱은 `ceil(1.5 * sigma * sqrt(3) * 현재가격 / tick)`이며 최솟값은 1틱이다.
지속형 목표는 손절의 2배, 반전형 목표는 발표 전 가격까지의 틱 수다. 구조 붕괴·시간 만료·독립 위험 한도도 청산을 발생시킨다.

`ExpectedGrossEdge > EstimatedRoundTripCost + $1 buffer`가 필요하다. 기대수익 근거에는 방향·전략·보유기간,
학습 종료 시각·독립 이벤트 수·검증 상태·출처가 있어야 한다. 검증된 edge 자료를 이번 실행에서 발급하지 않았다.
목표까지의 가격 공간 자체가 비용과 버퍼보다 작아도 차단한다. LLM의 자신감만으로 edge를 만들지 않는다.

## 7. 두 실행 정책과 LLM의 실제 권한

`QUANT_BASELINE`은 가격 규칙으로 주문을 결정하며 LLM을 호출하지 않는다.
`LLM_DECISION`은 LLM이 `ENTER_LONG / ENTER_SHORT / HOLD / EXIT / NO_TRADE`를 선택한다.
Quant 후보는 구조화 입력이고, 모델의 NO_TRADE·EXIT가 실제 주문 경로를 바꾼다.
검증된 반대 방향 정책이 없는데 모델이 반대 방향을 택하면 주문 자체를 차단한다. 기존 Quant 방향으로 대체하지 않는다.

모델은 `as_of`, 이벤트 출처·시각·이용 가능한 Actual/Consensus, 가격 특징·현재 호가, 포지션·주문·위험 여력을 받는다.
미공개/미수신 Actual은 null이다. 자유 뉴스 원문을 전달하지 않는다.
[JSON Schema](llm/decision.schema.json)는 필수 필드·행동·수량·보유기간을 강제한다. 근거는 알려진 evidence ID와
허용된 짧은 reason code로 제한해 임의 뉴스 주장을 거부한다. NaN, 중복 JSON 키, 미등록 evidence, 오래된 응답도 실패한다.

10초 안에 유효한 응답이 없으면 신규 진입하지 않는다. 늦게 끝난 모델 작업에는 주문 권한이 없다.
기존 포지션의 손절·익절·최대 보유시간·일일 손실 제한은 모델 없이도 점검한다. 실시간 SHADOW 프로세스는 존재하지 않는다.

실제 외부 모델 호출과 실제 DEMO 체결은 **NOT_VERIFIED**이다. 자동 테스트에서 같은 주문 엔진과 가짜 broker를 통해
NO_TRADE→주문 없음, ENTER_LONG→매수 요청, 검증된 ENTER_SHORT→매도 요청, EXIT→청산 요청,
모델 실패→우회 주문 없음이 확인됐다. [명시적 합성 실행 기록](results/routing_rehearsal.json).

### 7.1 `run.py` LLM_DECISION 모드와 GBP48 과거 연구 (2026-11-18 추가)

| 실행 | 명령 | 주문 결정 | NH 전송 조건 |
|---|---|---|---|
| Quant 연구 모의주문(기존, 변경 없음) | `python week05/run.py --demo-orders --z-threshold 1.5 --holding-minutes 15 --reversal-fraction 0.5 --stop-vol-multiplier 1.5 --carry-pre-close` | 규칙, LLM 호출 0 | 기존 연구 승인 |
| LLM 모의주문 | 위 명령 + `--decision-mode llm` | LLM 행동 | 전체 승인 설정 + 검증된 EdgeEvidence(12건 이상), 연구용 우회 없음 |
| LLM 로컬 모의 | `--decision-mode llm` (`--demo-orders` 없음) | LLM 행동 | NH 주문 없음(PaperBroker) |

- LLM의 ENTER는 같은 방향·전략·보유시간의 Quant 후보 1개와 일치할 때만 Risk Engine으로 간다. NO_TRADE·HOLD는 주문 0건이고, EXIT는 실제 포지션 청산 주문으로 이어진다. 실패하면 신규 진입이 없고 Quant로 대체하지 않는다.
- 모델 입력 전체와 SHA-256을 `LLM_REQUEST`, 출력을 `LLM_DECISION`으로 주문 저널에 남긴다. `--carry-pre-close` 합성 분 수와 Train 전용 GBP48 집계를 근거로 함께 전달한다. Validation·Test 결과는 전달하지 않는다.
- GBP48 과거 데이터는 Claude B가 확보한 Massive 6B 만기 월물 1분봉이다(`feat/week05-gbp48-zip-verify` 00df3b7, 원시 데이터는 로컬 `_private`에만 있다). 무거래로 확인된 분은 분석용 합성 봉이며 체결가로 쓰지 않는다. Train 27 / Validation 10 / Test 10(봉인)으로 나눴다.
- 결과: 기존 규칙은 Train 3거래 −$16, Validation 0거래였다. Train 선택 규칙은 Train 5거래 −$20, Validation 1거래 −$7이었다(M6B, 가정 비용). 12/12 기준 미달로 **EXPLORATORY_NO_GO**다. 손절 3~5틱이 M6B 왕복 비용 약 9틱보다 작다.
- 2026-11-18 CPI 기록은 Claude A 엔진의 읽기 전용 Export다([cpi_20261118_decision_trace.json](results/cpi_20261118_decision_trace.json)). A는 FakeBroker 전용 모드라 NH 주문이 0이다. 이 브랜치의 실제 모델 호출도 0이다.
- 실제 NH 모의주문을 열 조건: 검증된 EdgeEvidence, 계좌 실수수료, M6B 주문가능수량 > 0, 비공개 승인 설정, 사용자의 실행 시간대 승인. [게이트 기록](results/llm_demo_gate_20261118.json)

## 8. 위험관리와 주문 흐름

DEMO 호스트만 허용한다. 기본 승인 파일은 비활성화돼 있다. 별도 private 승인 파일에서 실행 승인과
상품·수수료·봉 시각·검증된 edge를 충족해야 주문 transport에 도달한다.

| 제한 | 초기값 |
|---|---|
| 동시 보유 | M6B 1계약 |
| 거래당 손실 예산 | 비용 포함 $25 |
| 일일 손실 예산 | 실현·평가손익 합계 $75 |
| 일일 신규 진입 | 최대 3회 |
| 보유기간 | 5·15·30분 후보, 최대 30분 |
| 신규 진입 | 발표 3~30분 사이, 17:30 KST 이전 |
| 전량 정리 | 17:55 KST까지 시도·체결 대사 |
| 주문 명목금액 | 최대 $10,000 |
| 호가 | 최대 3틱 스프레드, 관측·수신 후 3초 이내 |
| 만기 | 확인된 만기일 2일 전부터 신규 진입 금지 |

호가를 틱에 맞추고 1틱 가격 보호를 둔 시장성 지정가를 사용한다. 진입 비용에는 현재 스프레드,
왕복 가격 보호·슬리피지·수수료를 포함한다. 지정가 미체결과 급변·갭으로 인한 손실 초과가 가능하다.
손절이 $25 손실을 보장한다고 주장하지 않는다.

```mermaid
flowchart LR
    ONS[이벤트 시각·발표 자료] --> PIT[시각·수신·품질 검사]
    NH[NH REST / FA·FB] --> PIT
    PIT --> F[가격 반응 특징]
    F --> Q[QUANT_BASELINE]
    F --> L[LLM_DECISION]
    Q --> R[독립 위험관리]
    L --> R
    R --> J[SQLite 요청 선기록·중복 방지]
    J --> D[NH DEMO 주문]
    D --> A[응답 → 체결 수량 → 잔고 대사]
    A --> X[청산·취소·상태 복구]
```

주문 응답은 체결이 아니다. 요청 전에 SQLite에 기록하고, 서버 주문번호·체결 수량·포지션을 확인한다.
10초 미체결이면 취소를 한 번 요청하고 확인한다. 30초 이상 불확실하거나 응답이 유실되면
`ORDER_STATE_UNKNOWN`으로 신규 진입을 막는다. 주문 HTTP 401/timeout도 자동 재전송하지 않는다.
읽기 요청의 401만 토큰 재발급 후 한 번 재시도한다.

재시작은 저널을 읽어 미체결·체결을 대사한다. 프로세스 파일 잠금과 결정 ID의 unique 제약으로 중복 실행을 막는다.
선택 종목에 소유하지 않은 포지션·미체결이 있으면 차단한다. 계좌의 기존 다른 전략 포지션은 변경하지 않았다.
단절 시 신규 진입을 멈추고 재인증·재구독한다. 호가가 오래돼 안전한 청산을 확인할 수 없으면 attention 상태를 남긴다.
이때 자동 청산 완료를 주장하지 않으며 운영자의 계좌 확인이 필요하다.

## 9. 백테스트 설계와 비용

런던 발표일을 독립 그룹으로 묶어 동시 지표와 같은 날의 봉을 분할하지 않는다. 시간순 60/20/20으로 나누고,
학습 구간에서만 `Z={1.5,2.0}` × 보유 `{5,15,30}`의 **6개 사전 정의 조합**을 비교한다.
검증 구간은 통과/차단에만 사용하며 테스트 구간으로 재선택하지 않는다. 향후 탐색을 늘리면 시도 횟수도 갱신해야 한다.

진입은 신호 종가가 아니라 **의사결정 시각보다 엄격히 뒤에 시작하는 다음 봉 시가**에 비용을 반영한다.
유효한 Bid/Ask가 있으면 호가를 쓰고 스프레드를 다시 더하지 않는다. OHLC만 있으면 추정 반스프레드와
각 방향 슬리피지를 체결가에 넣고 수수료는 별도 차감한다. 손절·익절이 같은 봉에서 닿으면 손절 우선,
갭 손절은 더 불리한 시가를 쓴다. 종가 구조 붕괴 후에도 같은 종가 청산을 가정하지 않는다.

MAE/MFE는 청산 이전 완료 봉과 실제로 모형화한 청산 체결가를 사용한다. 청산 봉 내부의 정확한 극값·체결 순서는
1분봉만으로 알 수 없으므로 실제 틱 기반 MAE/MFE와 다를 수 있다. 실제 체결률은 null이다.

수수료를 편도 $1로 **가정한 연구 비용**은 아래와 같다. 계좌의 실제 수수료로 검증한 값이 아니다.

| 조건 | M6B 왕복 비용 |
|---|---:|
| 수수료만 | $2.00 |
| 추정 스프레드 2틱 추가 | $3.25 |
| 추가 슬리피지 편도 1틱 | $4.50 |
| 추가 슬리피지 편도 2틱 | $5.75 |
| 추가 슬리피지 편도 3틱 | $7.00 |
| 스트레스: 수수료 2배·스프레드 4틱·편도 5틱 | $12.75 |

시뮬레이터는 순손익·평균/중앙값·승률·Profit Factor·MDD·MAE/MFE·가격 차이·종류/시간대/보유시간별 성과를 계산한다.
불확실성은 거래별이 아닌 **발표일별 손익**을 부트스트랩하며 거래하지 않은 이벤트도 0으로 포함한다.
소표본에서 높은 승률·Sharpe를 통계적 입증으로 해석하지 않는다. 현재 실제 전략 성과는 산출할 수 없다.

## 10. 독립 실험 A~F와 전략 비교 결과

| 실험 | 구현 | 실제 데이터 결과 |
|---|---|---|
| A: 이벤트일 vs 비이벤트일 | 요일·시각을 맞춘 검증된 대조일의 변동성 차이·부트스트랩 | BLOCKED: 다른 거시 발표까지 배제한 대조일 없음 |
| B: 지속 vs 반전 | 초기 충격 이후 5/15/30분 방향 비율·지표 종류별 보고 | GBP BLOCKED: 완전한 창 0개 |
| C: Surprise 조건부 | 최초 vintage와 사전 Consensus만 사용, 크기별 기술 통계 | BLOCKED: 적격 Consensus 0개 |
| D: 비용 견고성 | 6가지 비용 시나리오 | 엔진 검증 PASS, 실제 손익 비교 BLOCKED |
| E: 미사용 데이터 | 날짜 그룹 시간순 분리·파라미터 고정 | 실제 PIT 적격 테스트 이벤트 0개 |
| F: LLM 추가 가치 | 동일 그룹의 paired 손익 차이, NO_TRADE 포함 | NOT_VERIFIED: 실제 모델 결정 로그 없음 |

[event_study.json](results/event_study.json), [backtest.json](results/backtest.json),
[window_coverage.json](results/window_coverage.json)가 원자료다.
최근 4개 발표의 6B 창은 64분 중 58~60분만 존재했고, M6B는 9~26분이었다.
누락을 채우거나 기준을 낮춰 거래를 만들지 않았다. 최초 3분이나 기준선의 결측을 놓치지 않도록 엄격한 창 검사를 사용했다.

| 기준선 | 결과 |
|---|---|
| B0 No Trade | 이론적 현금 손익 0. 실제 비교는 공통 적격 이벤트에서만 가능 |
| B1 단순 초기 모멘텀 | 코드 실행, 실제 적격 거래 0; 수익성 미측정 |
| B2 Adaptive Event Reaction | 코드 실행, 실제 적격 거래 0; 수익성 미측정 |
| B3 LLM Decision | 행동 경로 합성 검증; 실제 모델 성과 미측정 |

실제 전략의 순손익·승률·평균 손익·MDD·실제 수수료·슬리피지·OOS 성과는 **N/A**다.
결측으로 계산하지 못한 손익을 전략 수익률 0%라고 보고하지 않는다.

## 11. MGC 대체 주제의 실제 관찰

대체 연구는 **European Session Open Price Discovery**다. 런던 08:00 전후 참여자·정보 반영의 변화가
금 선물 변동성과 가격 발견에 영향을 주는지 탐색했다. EMA/RSI 조합으로 주제를 바꾸지 않았다.

MGCZ26에서 완전한 64분 창 **80개 세션**을 얻었다. 개장 후 30분 / 개장 전 30분 실현변동성 비율의
중앙값은 **1.1315**, 일자 부트스트랩의 평균 비율 95% 구간은 **[1.1224, 1.2610]**이었다.
이 구간은 중앙값의 신뢰구간이 아니다. 두 구간 모두 30개 수익률을 사용했다.
근거: [mgc_fallback.json](results/mgc_fallback.json).

![MGC 개장 전후 변동성](screenshots/mgc_open_volatility.png)

완전한 창만 남긴 선택 효과, 시계열 의존, 뉴스 동시 발생, 단일 월물의 과거 유동성이 통제되지 않았다.
개장 직후 변동성이 더 컸다는 기술 통계는 거래 방향·순수익·인과관계의 증명이 아니다.
6개월 전체의 동일 시간대 완전성도 충족하지 못했고 기존 계좌 포지션과의 소유권 문제도 있어 대체 실행은 **NO_GO**다.
UK 발표 주변 MGC의 6개 완전한 창도 GBP 전략의 표본 수로 세지 않았다.

## 12. 구현 구조와 기존 코드 재사용

| 경로 | 책임 |
|---|---|
| `collect_data.py`, `data/feasibility/` | 기존 DEMO 인증·수집·WS 프로토콜을 재사용, 읽기 allowlist·페이징 |
| `data/dataset.py`, `data/quality.py` | 시각 계약·중복·누락·미래정보 검사 |
| `features/`, `strategies/` | 발표 전 기준선·충격·지속/반전 후보 |
| `llm/` | 독립 행동 결정·JSON 검증·제한시간; Week04의 HTTP provider transport만 재사용 |
| `backtest/` | 체결·비용·이벤트 그룹·통계 |
| `risk/` | 상품·계약·손실·시각·호가·edge 검사 |
| `execution/` | DEMO 전용 NH 어댑터·저널·대사·취소·재시작·WS |
| `tests/` | 합성 단위·통합·장애·시나리오 테스트 |
| `results/`, `screenshots/` | 검증 결과와 실제 자료에서 생성한 그림 |

기존 Week02의 국내 주문 API와 해외 API의 side/status/수량 필드는 달라 그대로 혼용하지 않았다.
로컬 `overseas_futureoption_functions.py`의 확인된 필드 매핑과
[NH 공식 SDK API 목록](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md)을 대조해 얇은 해외 어댑터를 작성했다.
Week03 실행 소스는 현재 체크아웃에 없고 runtime 파일만 있었으므로, zip이나 다른 worktree의 전략을 가져와 변경하지 않았다.
기존 Week04의 SHADOW 정책은 재사용하지 않았다.

## 13. 실제 API·실행 증거

`getOverseasProductDetail`, `getOverseasPrice`, `getOverseasBidPrice`, `getOverseasChartMinute`에 해당하는
REST 경로, 1분·5분 조회, 주문내역·잔고·예수금 조회를 이 계좌에서 실행했다.
실제 새 WebSocket 수집은 2개 세션, **929개 메시지**였다. 6B 체결 14·호가 360,
M6B 호가 52·체결 0, MGC 체결 192·호가 311개였다.
이전 캡처에서는 M6B 체결 메시지 4개도 관측했지만 봉 라벨을 검증할 온전한 분이 부족했다.
[새 WS 증거](results/websocket_fresh.json), [이전 WS 증거](results/websocket_inherited.json).

수신 시각 − 한국 시세 시각 중앙값은 새 세션에서 약 0.43~0.47초였다.
원본 시각은 초 단위이고 호스트 NTP를 검증하지 않았으므로 거래소부터 클라이언트까지의 정밀 지연으로 해석하지 않는다.
의도적 접속 종료·재구독은 실행했지만 재접속 구간의 메시지 무손실 복구는 미검증이다.

이번 주 발표 시각의 실시간 운용은 아직 수행하지 않았다. 승인 설정이 비활성화되고 검증된 edge도 없어
주문 전 단계에서 중단했다. [DEMO admission](results/demo_admission.json)은 이 사실만 기록하며 체결 보고서가 아니다.

## 14. 테스트와 실패 사례

요구된 30개 상황은 [test_matrix.csv](results/test_matrix.csv)의 개별 테스트 이름에 연결돼 있다.
최종 77개 테스트에는 DST·동시 발표 그룹·결측/중복·PIT·Consensus 부재·수신 지연·수정 지표,
지속/반전/충돌·비용·0 가격·WS 재연결·토큰 만료·주문 응답 지연·미체결 취소·중복·재시작·일일 손실,
LLM timeout/schema/위험 초과·실계좌 차단·청산 실패·동일 봉 손절/익절·LLM 실제 행동 경로가 포함된다.

기본 주문은 1계약이므로 정상적인 정수 부분체결은 발생할 수 없다. 테스트는 0.5계약 같은 비정상 부분 수량을
완전체결로 승격하지 않고 불명 상태로 막는 것을 검증한다. 다계약 부분체결의 실계좌 검증을 완료했다고 주장하지 않는다.

실패·제한: M6B 봉 라벨 미확인, GBP 이벤트 창 결측, 과거 활성 월물 미확인, historical receipt 부재,
Consensus/최초 vintage 부재, 수수료 미확인, 신규 주문 가능 수량 0, 미승인 DEMO, 실제 모델 결정 없음.
이 경우에도 안전한 차단을 정상 결과로 남긴다. 실제 체결·청산 알림 통합은 조회 기반 대사와 별도로 추가 검증이 필요하다.

## 15. 재현 방법

저장소 루트에서 실행한다. Python 3.10 이상이며 시간대 DB가 없는 Windows는 `tzdata`를 설치한다.

```powershell
python -m pip install -r week05/requirements.txt -r week04/requirements.txt
python -m pytest week05/tests -q
python -m pytest week02/tests week04/tests "week04/Opportunity Engine/tests" -q
python -m week05.run_event_study
python -m week05.run_backtest --commission-per-side 1.0
python -m week05.rehearsal
python -m week05.render_evidence
python -m week05.validate_results
```

수집 전체 재현은 [REPRODUCIBILITY.md](results/REPRODUCIBILITY.md)를 따른다. 규칙 매매 실행은 `week05/run.py`에서 시작한다.
인증은 `week05/.env`의 `NH_DEMO_OVERSEAS_APP_KEY` 및 `NH_DEMO_OVERSEAS_APP_SECRET`을 우선 읽는다.
[.env.example](.env.example)을 복사해 모의계좌 키를 설정한다. 실제 `.env`는 Git에서 제외된다.

```powershell
python week05/run.py --event-time 14:00
```

입력한 한국시간을 발표 시각처럼 사용한다. 직전 30분의 분봉과 시작 후 최초 3분의 반응을 바탕으로 기존 추세·반전 규칙을 적용한다. `--event-time`을 생략하면 데이터에 저장된 발표 일정을 사용한다. 기존 신규 진입 마감은 한국시간 17:30이다.

기본 실행은 NH 모의 시세에 연결해 체결을 로컬에서 모의한다. 원장은 `week05/runtime/paper/` 아래 세션 폴더에 저장한다. 분봉 타임스탬프를 봉 시작으로 해석하며, 별도 수수료를 설정하지 않으면 편도 1달러를 가정한다.

NH 모의계좌에 주문을 전송하려면 아래처럼 실행한다. 현재 산출물에는 실측 수수료와 검증된 전략 근거 등 실행 조건을 충족하는 승인 파일이 없다.

```powershell
python week05/run.py --demo-orders --config week05/runtime/demo-approval.json
```

## 16. 완료 기준

| 검사 | 상태 | 의미 |
|---|---|---|
| 데이터 확보 | BLOCKED | 실제 가격·일정 일부 확보, 필수 GBP 창/PIT/Consensus 미충족 |
| 경제적 가설 | PASS | 반증 가능한 H1/H2/H3 정의 |
| 신호 구현 | BLOCKED | 합성 규칙 검증 PASS, 실제 적격 GBP 입력 없음 |
| 백테스트 | PASS | 코드의 누출·체결·비용 검증; 실제 성과 검증과 구분 |
| OOS | BLOCKED | 실제 적격 미사용 이벤트 0 |
| NH REST/WebSocket | PASS | 읽기 통합 실제 실행; 주문 성공 의미 아님 |
| 주문 엔진 | PASS | 결정론적 안전·대사 테스트; 실제 DEMO 체결 NOT_VERIFIED |
| LLM 행동 경로 | PASS | SHADOW 없는 주문 선택 경로; 실제 모델/체결 NOT_VERIFIED |
| 자동·기존 회귀 테스트 | PASS | 79 + 418 passed, 기존 1 skipped |
| 코드·README·results·그림 | PASS | 실제 계좌 스크린샷은 없음 |
| 신규 브랜치 Commit·Push | NOT_VERIFIED | Push 후 delivery 증거와 함께 갱신 |

PASS는 표의 범위에 한정한다. 수익성·실제 체결 완료로 확장하지 않는다.

## 17. 제출 전 남은 일과 최종 프로젝트 확장

제출 전: 발표 시각의 M6B/6B 호가·체결·확정 봉을 수집하고 M6B 라벨을 확인한다. 계약별 누락이 없는 이벤트 창과
활성 월물 선택 근거를 확보한다. 정확한 수수료·신규 주문 여력·전략 소유권을 확인한다. 실제 사전 Consensus와
최초 발표본 권한을 확보하거나 가격 전용 연구로 제한한다. 그 후에도 edge가 검증되지 않으면 주문하지 않는다.

최종 프로젝트: 과거 활성 월물 캘린더·인도/롤오버 규칙, 틱/Bid-Ask 체결 재현, 동일 시각 대조일 전체 뉴스 스크리닝,
지표별 Surprise 정규화, 최소 24개 이상 독립 이벤트의 OOS 확장, 실제 모델 latency·비용·NO_TRADE 효과 비교,
체결 통지와 조회 대사의 교차 검증, 장애 중 청산 운영 절차를 보완한다.

## 18. Git·원본 보호

저장소: [Chanhee0129/NH-Futures-Pioneer-1st](https://github.com/Chanhee0129/NH-Futures-Pioneer-1st).
브랜치: `feat/week05-macro-event-trading`. 기반 HEAD: `2a512840af742363f8750c571067cb509e1996df`.
작업 경로는 원본과 분리된 `nh-week05-macro-event` worktree이며 변경은 `week05/`에만 제한한다.
원래 `README.md`, `week02/run.py`, 다른 주차의 미추적 파일은 포함하거나 덮어쓰지 않는다.
원본 Week05 수집 스크립트가 이 작업 중 외부에서 추가 수정된 사실도 해시 비교로 확인했다. 그 변경을 되돌리지 않았고,
초기 스냅샷을 기반으로 한 이 worktree의 구현에 임의로 합치지 않았다.
최종 구현 커밋 메시지는 `feat(week05): implement event-driven macro trading and evaluation`을 사용한다.
원시 자료·실제 계좌 저널은 `.gitignore`로 제외하고 제출 파일의 비밀정보를 검사한다. 강제 Push는 사용하지 않는다.

?? ??: [`b02de577e110cc95b13e96d45876e7fc3c35766c`](https://github.com/Chanhee0129/NH-Futures-Pioneer-1st/commit/b02de577e110cc95b13e96d45876e7fc3c35766c).
?? SHA ??? ????, ? ?? ??? ?? ?? ???? ????. ?? ??? HEAD? `git ls-remote origin refs/heads/feat/week05-macro-event-trading`?? ??? ? ??.
