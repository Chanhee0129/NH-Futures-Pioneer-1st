# 해외 Quant + Claude 전략 E2E 검증 — 2026-11-10

**부분 완료. STRATEGY_E2E_SUCCESS = NOT VERIFIED.** 실제 시장에서 자연 진입 후보가 없었고, 실행 가능한 과거 호가/PIT/비용을 포함한 OOS 표본도 부족했다. 이 두 gate를 유지해 이번 전략 Claude 호출과 NH 신규주문은 0건이다. 이전 `DEMO_API_E2E_SUCCESS`, 4건 주문 및 -11 USD 손익을 이번 전략 성과로 옮기지 않았다.

기준은 `6a1da870edff514ac581af82209f8f09f9039519`, 작업 브랜치는 `feat/week04-overseas-strategy-e2e`다. `D:/PycharmProjects/nh-week04-strategy-e2e` worktree를 새로 만들었다. 기존 국내 및 `feat/week04-overseas-demo-e2e` 브랜치와 원래 작업 폴더의 미커밋 README/week02 변경, 미추적 자료를 보존했다.

실측 집계는 [개인정보 없는 검증 JSON](../overseas/validation/strategy_20261110.json), 실행 방법은 [전략 운영 안내](../overseas/STRATEGY_E2E.md)에 있다. 원시 시세·실행 원장·인증 설정은 로컬 Git 제외 영역에 있다.

## 결과

| 항목 | 결과 |
| --- | --- |
| 해외 DEMO 인증 | PASS, 기존 paper.overseas 자동 발급 및 읽기 전용 계좌 조회 |
| 분봉 시각 정합성 | PASS, 이번 NH DEMO REST/FA 실측 범위의 `VERIFIED_START_KST` |
| Intraday OOS | FAIL — 배포 기준 `DATA_INSUFFICIENT`; 종가 연구와 실행가격 검증 분리 |
| Quant 실제 후보 | 0건, 300초×2 및 최종 60초 관측 |
| 이벤트 Evidence | COMPLETE — 최종 관측 시점 기준, BLS 403 기록 유지 |
| 실제 Claude Stage A / B | 각각 0건 |
| 실제 FOLLOW_QUANT / VETO / PENDING | 각각 0건, 모델 검토 전 차단/무신호 |
| 실제 정책 ENTER | 0건 |
| NH 전략 DEMO 주문 | 0건 |
| 실제 전략 체결 / 청산 체결 | 각각 0건, NOT VERIFIED |
| 최종 포지션 / 미체결 | 0계약 / 0건 |
| 전략 실현손익 | NOT VERIFIED |
| 최종 계좌 조회·대사 | PASS(평탄 상태 조회); 새 전략 거래 전후 손익 대사는 NOT VERIFIED |
| STRATEGY_E2E_SUCCESS | **NOT VERIFIED** |
| 전체 테스트 | **1,136 passed / 491 subtests passed**, 실패 0, 45.46초 |

최종 계좌 조회는 **20:25:29 KST**다. 당일 주문 내역 4건은 이전 스모크 거래이며 이번 관측에서 증가하지 않았다.

## 7개 블로커의 처리 상태

1. **분봉 시각: 수정·실측 완료.** 기존 검사는 최신 분봉 label이 조회 시각의 현재 분이어야 한다고 가정했다. 실제 무거래/지연 label과 timezone 오류를 구별하지 못했다. 현재 봉의 변화와 완료 후 안정화, FA 명시적 한국/거래소 시각, 고저 범위를 함께 검증하도록 별도 어댑터를 추가했다. 시각 검사를 끄거나 TTL을 늘리지 않았다.
2. **OOS: 코드·진단 완료, 표본 미충족.** 과거 종가 14일 페이지 수집·native engine 시간순 재현을 수행했다. 실제 당시의 호가 및 first_seen은 복원할 수 없어 전략 진입은 미승인이다. 앞으로 수집하는 실제 quote 원장을 위한 실행가격 replay도 구현·실행했다.
3. **BLS: HTTP 403 미해결, 사건별 상태 판정 복구.** 공식 FRED 일정으로 발표 전/없음/미확보를 구분하고 Fed 원문을 확인했다. BLS 실패를 성공으로 바꾸지 않았다. 발표 시각이 지나면 원문 없이는 `RELEASED_MISSING`이다.
4. **자연 Quant 후보: 0건.** 세 관측 구간 모두 Z가 원래 entry band에 도달하지 않았다. 임계값과 가격을 변경하지 않았다.
5. **실제 Claude 후보 검토: 미검증.** 승인된 키·Sonnet 5.5 provider 설정을 연결했지만 자연 후보/OOS gate를 통과하지 않아 호출하지 않았다. 토큰 0, 호출 지연 평균/최대는 N/A, 이번 호출 비용 0이다.
6. **전략 승인→해외 주문: 구현·Mock 통합 완료.** 원래 owner loop의 `accept_decision()` 결과를 기존 해외 `PairExecution`으로 연결했다. 실제 승인 후 NH 주문 경로는 조건 미충족으로 미검증이다.
7. **O1: 연결/구독 실측 완료, 체결 이벤트 복구는 미검증.** 실제 RT_INIT 및 O1/FA/FB 구독 응답을 받았다. 신규 주문이 없어 O1 체결 이벤트는 없었다. 중복·불일치·부분 체결·취소 경쟁·timeout·재시작은 오프라인 검증이다.

## 실제 시장 관측

| 관측 run_id | 시각(KST, 준비 포함) | beta | signal Z 최소 / 최대 | entry band / 후보 | FA / FB |
| --- | --- | ---: | ---: | ---: | ---: |
| `strategy-20261110T105328-a766d1` | 19:53:28~19:58:48 | 0.9296631 | -1.6488205 / 0.0017395 | 0 / 0 | 97 / 1426 |
| `strategy-20261110T111054-742e65` | 20:10:54~20:16:15 | 0.9527928 | -0.5470084 / 0.3692369 | 0 / 0 | 63 / 1381 |
| `strategy-20261110T112355-72af3b` (60초) | 20:23:55~20:25:29 | 0.7776227 | 0.3139571 / 0.5210539 | 0 / 0 | 8 / 210 |

모델 beta는 각 시작 시점에 충분한 완료 분봉으로 원래 엔진이 추정한 값이다. 이전 일별 beta 0.903749 또는 2:1 수량을 그대로 쓰지 않았다. 후보가 없으므로 이번 실행의 실제 계약 배분·execution Z·예상 순이익은 산출된 후보 값이 없다.

첫 실행은 `below_entry_threshold` 5회, `latest_quotes_updated` 121회, `QUOTE_TTL` 2회, `stale_bar` 7회, OOS 미충족 1회였다. 두 번째 실행은 각각 6회, 128회, `QUOTE_TTL` 1회와 `EXECUTABLE_REPLAY_REQUIRED` 1회였다. 최종 60초 실행은 threshold 미충족 2회, quotes 갱신 25회, 실행 가능한 replay 미확보 1회였다. 비용 거절 후보는 0건이며 비용 조건 통과를 의미하지 않는다. 지연 호가는 실제 차단하고 다음 정상 수신으로 갱신했다.

최신 NH 조회로 확인한 계약은 다음과 같다.

| 상품 | 실제 NH 코드 | 승수 USD/point | tick / tick value USD | 만기 / 최초 통지 | NH 시간 응답 |
| --- | --- | ---: | ---: | --- | --- |
| Micro E-mini Russell 2000 | M2KZ26 | 5 | 0.1 / 0.5 | 2026-12-18 / 2026-12-18 | 08:00 ~ 07:00 |
| Micro E-mini Dow | MYMZ26 | 0.5 | 1 / 0.5 | 2026-12-18 / 2026-12-18 | 08:00 ~ 07:00 |

NH 라우팅 FCME와 거래소 법인 명칭을 혼동하지 않는다(MYM은 CBOT 상품). 계좌 조회 기준환율은 1355.7 KRW/USD였으며 live FX 호가로 표현하지 않았다. 공개 E-micro 2 USD/편도/계약은 현재 공개 요율 추정이고, 이전 3계약 왕복 실제 수수료 12 USD는 과거 스모크 기록이다. 신규 계약 수량이 없는 이번 관측에 12 USD 비용을 부여하지 않았다.

### 시각 검증 근거

200초 읽기 전용 캡처에서 REST 각 50회, FA 52건, FB 798건을 수신했다. 두 상품 모두 변화 중인 봉 3개가 완료 후 안정화되었고, 완료 봉 개정/미래 label은 0이었다. REST 고저와 대조한 FA 일치는 M2K 6건/MYM 39건, 모순 0건이었다. 최신 label이 현재 분보다 늦은 조회는 M2K 15회/MYM 1회였다.

검증 예시 한 순간은 `10:36:43 UTC = 04:36:43 America/Chicago(-06:00) = 19:36:43 Asia/Seoul`, 세션 날짜 11월 10일이다. REST `occurs1_exch_tm`이라는 이름만으로 Chicago 시간이라고 해석하지 않았다. KST 분 시작 시각이라는 해석은 FA·봉 변화의 실측 결과이며 공식 REST 필드에 timezone 선언이 있었다고 주장하지 않는다. DST 및 날짜 경계는 별도 회귀 테스트했다.

공식 세션 근거는 [CME Russell 2000 안내](https://www.cmegroup.com/education/courses/event-contracts-underlying-markets/introduction-to-e-mini-russell-2000), [Micro E-mini FAQ](https://www.cmegroup.com/articles/faqs/frequently-asked-questions-micro-e-mini-equity-index-futures.html)를 확인했다. 실제 안전 검사에는 현재 NH 상품/호가 세션 응답을 함께 사용한다.

## OOS와 증거

과거 REST는 각 30페이지, 원시 행 M2K 14,500개/MYM 14,831개를 수집했다. 같은 시각의 완료 봉만 사용한 native 재현에서 12세션, OOS 관측 14,214개, entry band 관측 2,041개, 완료된 비중첩 **종가 연구** 에피소드 32개였다. 종가 기준 target 선행 40.625%, stop 선행 59.375%는 실체결 수익률·전략 성공률이 아니다. 과거 호가/PIT/비용이 없어 실행 가능한 에피소드는 0, 기대 순손익은 UNESTIMABLE이다.

두 번째 300초 관측 원장은 first_seen·호가·비용 조회 시각을 보존한다. 당시 환율 metadata는 없어 `HISTORICAL_FX_UNVERIFIED`도 기록했고, 과거 원장을 소급 수정하지 않았다. 이를 다시 replay했으나 1세션·6개 고유 완료 봉뿐이어서 60개 수익률 초기 학습을 충족하지 못했고 OOS 0/독립 거래 0으로 차단했다. 과거 OHLC를 현재 호가로 바꾸거나 forward-fill하지 않았다. 충분한 여러 세션의 동시 수집 기록이 후속 필요 사항이다.

환율 metadata를 추가한 최종 코드로 60초를 다시 관측하고 replay했다. 이 기록은 PIT·호가·비용·당시 환율이 모두 확인되었으나 1세션·2개 고유 봉, OOS 0/독립 거래 0으로 여전히 `DATA_INSUFFICIENT`다. 두 기록을 구분해 검증 JSON에 보존했다.

공식 [FRED CPI 일정](https://fred.stlouisfed.org/releases/calendar?rid=10&y=2026&m=11)은 11월 10일 07:30 Central(22:30 KST) 발표 예정으로 표시했다. 이는 CPI 실제 값 또는 FRED 데이터 가용 시각을 입증하지 않는다. BLS HTML/RSS는 403이며 시계열 API 성공으로 발표문 검증을 대체하지 않았다.

[Fed 11월 일정](https://www.federalreserve.gov/newsevents/2026-november.htm), 공식 RSS와 [Waller 실제 연설](https://www.federalreserve.gov/newsevents/speech/waller20261110a.htm)의 제목·본문·게시 시각을 대조했다. 이날 Waller는 `RELEASED_VERIFIED`, 이후 예정 연설과 CPI는 `SCHEDULED`였다. GDP/PCE/고용 등 선언한 다른 일정 가족은 오늘 발표 없음이 확인되었다. 상세 사건 ID·실제 evidence ID·수집 시각은 검증 JSON과 로컬 `event_states.json`에 있다. 정책 범위 밖의 모든 뉴스까지 완전하다는 뜻은 아니다.

## 통합 테스트와 감사 예시

사전 기준 테스트를 실제 재실행하여 **1010 passed / 491 subtests passed**를 확인했다. 새 테스트는 분봉 시각·DST·세션·결측/개정·PIT, OOS prefix 불변성·호가 공백 검열·비용, 실제 방향·후보 binding·TTL·최종 호가 검사, 이벤트 상태와 BLS 403, VETO/불확실성, native worker 지연, 기존 해외 실행기 부분체결/복구, REAL 차단을 추가했다. 기존 테스트는 수정하지 않았다.

최종 결과는 **1,136 passed / 491 subtests passed, 실패 0 (45.46초)**다. 신규 126개이며, 중간에 확인한 새 fixture의 필드명·인용·만기 metadata 및 예외 유형 오류를 수정하고 전체를 재실행했다. 기존 기대값이나 안전 조건은 완화하지 않았다.

최종 회귀 명령:

```powershell
python -X utf8 -m pytest -q week04/tests 'week04/trading/Opportunity Engine/tests' --tb=short
```

합성 리허설의 candidate ID는 `52a04f7369c00f366ee7`, 근거는 실제 **합성 입력 snapshot**에서 만든 `mkt_8f3c8e82409dfa92e2e81ee5240a4981`이다. Mock Stage A/B 2회 → `FOLLOW_QUANT` → `ENTER` → `reviewed_candidate` → 기존 해외 실행기 Paper 주문 4건 → 잔량/미체결 0을 확인했다. 이는 가상 자료이며 실제 뉴스·실제 Claude·NH 체결이 아니다. Paper 수수료 8 USD/손익 -10 USD도 실제 성과가 아니다. 검증된 새 반대 근거→VETO→REJECT와 필수 사건 미확보→PENDING도 테스트했다.

실제 후보가 없어서 실제 `candidate_id → Claude → NH execution` 원장은 생성되지 않았다. 입력 경로가 비어 있는 것을 가짜 후보로 채우지 않았다. Stage A/B 시각·토큰 기록 코드와 기존 audit logger는 연결했으며 실제 호출 지연은 이번 작업에서 측정하지 못했다.

## 변경 범위와 남은 작업

새 해외 모듈: `market_data.py`, `stream.py`, `qualification.py`, `quote_replay.py`, `strategy_events.py`, `strategy_execution.py`, `strategy_run.py`, `strategy_recover.py`, `strategy_rehearsal.py`. 새 테스트: `test_overseas_strategy_e2e.py`, `test_overseas_strategy_guards.py`. 운영 안내와 검증 JSON을 추가했다.

기존 수정은 M2K/MYM 자산 맥락 추가(`llm_decision/assets.py`), 해외 prompt/승인 binding/시간 기록(`provider.py`), Fed 연설 문서 검증과 의미 기반 버전(`evidence.py`), 최종 gate 확장점(`demo_risk.py`), 성공 인증 강화(`demo_execution.py`), README 연결에 한정했다. 기존 Opportunity Engine 및 llm_bridge, 국내 RSS 복구·주문 코드 변경은 0이다.

남은 우선순위:

1. 실제 동시 수집한 봉/호가/비용으로 최소 세션·표본·독립 거래를 충족하고 OOS를 다시 평가한다. 충분해져도 비용 차감 edge가 없으면 진입하지 않는다.
2. BLS 발표 시각 이후 공식 원문을 확보할 경로, GDP/PCE 등 due 사건 전용 원문 수집기를 추가한다. 현재 구현은 없으면 차단한다.
3. OOS를 통과한 자연 후보에서 실제 Claude 두 단계와 최종 비용/위험 재검사를 측정한다.
4. 그 조건이 충족될 때만 실제 NH 전략 체결·O1/REST 대사·Quant 청산·손익을 확인한다. 신규 주문을 강제로 만들어 검증하지 않는다.
5. O1 실제 부분 체결·취소 경쟁·재접속 복구, 휴일/특별 세션, 급변장 청산, 현재 계좌의 수수료 적용 확인은 미검증이다. 무인 장시간 운용 완료를 주장하지 않는다.

청산·최종 계좌 대사까지 확인하지 않은 단계에는 성공 표시를 하지 않았다. 최종 Git SHA와 원격 일치는 푸시 완료 후 사용자 보고에 제공한다.
