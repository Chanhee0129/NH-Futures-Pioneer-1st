# Week05 LLM_DECISION 통합 + GBP48 과거 연구 — 2026-11-18

## 0. 15:47 KST 방향 전환: 오늘 목적은 기술적 E2E 검증

- **오늘의 목적은 수익성 입증이 아니라 LLM → NH 해외선물 모의주문 경로의 기술적 E2E 검증이다.** 실제 수익성과 LLM 추가 효과(LLM vs Quant)는 **미검증(UNVALIDATED)**으로 남는다.
- Massive GBP48 Train 27·Validation 10 연구 결과(아래 5절, `gbp48_research.json`)는 그대로 보존한다. **수익성 미입증(EXPLORATORY_NO_GO)**이며, 추가 864개 파라미터 탐색은 **중단**한다. Test 10건은 계속 봉인한다.
- SHADOW 경로는 쓰지 않는다. FakeBroker는 사전 통합 테스트에만 쓰며, FakeBroker 체결을 NH 체결로 보고하지 않는다.
- 16:00 CPI 수집기(Claude A, `nh-week05-uk-cpi-live`)는 수정·재시작하지 않았고, 별도 NH WebSocket 수집기도 만들지 않았다. NH 로그인은 A의 토큰과 충돌할 수 있어 A 세션이 끝나기 전에는 하지 않는다.

### 추가된 것 (기존 게이트는 그대로)

| 항목 | 내용 |
|---|---|
| 실제 LLM provider | `WEEK05_LLM_PROVIDER=claude_cli`, `CLAUDE_CLI_MODEL=<모델>`: 로컬 `claude -p`(도구 0개, `--json-schema` 구조화 출력, 호스트 세션 환경변수 제거). 기존 `openai`/`anthropic` API provider도 유지. 대체 모델 없음 |
| 탐색적 모의주문 별도 게이트 | `--research-exploration-approval <파일>` (`--demo-orders --decision-mode llm`과 함께만). 기존 `llm_demo_admission`의 **EDGE_EVIDENCE_MISSING 한 항목만** 대체하고 나머지(DEMO 호스트, M6B, 만기, enabled, explicit_demo_approval, instrument/fees/bar_labels verified, 실수수료)는 그대로 요구 |
| 승인 파일 조건 | 사용자 작성 문구, `acknowledges_unvalidated_edge=true`, 종목 일치, 1계약·1회 진입, 유효 창 ≤ 4시간이며 현재 시각 포함 (`config/llm_exploration_approval.example.json`은 미승인 템플릿) |
| 안전성 검증 조건 | `python -m week05.results.safety_suite`가 **실행 중인 커밋**(week05 트리 clean)에서 전체 테스트 통과, 12시간 이내 기록 (`week05/runtime/safety_suite_record.json`, Git 제외) |
| 탐색 실행 제한 | `Limits(max_contracts=1, entries_per_day=1)`, edge=None으로 기록(검증된 것으로 표시하지 않음), NHBroker `research_demo` + write_guard |
| 테스트 | `tests/test_llm_exploration_gate.py` 28건: 승인·안전성·기존 게이트 유지, 차단 시 NH 클라이언트 미생성, CLI provider(인증 실패 → 신규 진입 0), LLM 장애 중 손절 청산, 1회 진입 제한 |

### 실행 결과 기록 (15:55 KST 기준)

| 구분 | 값 |
|---|---|
| 실제 LLM 호출 | **0회 성공**. `claude` CLI 호출 3회 시도(연결 점검용, 거래 결정 아님) 모두 401 인증 만료. API 키 환경변수 없음 |
| LONG / SHORT / NO_TRADE / HOLD / EXIT | 0 / 0 / 0 / 0 / 0 |
| NH 모의주문 제출 | **0** (사용자 탐색 승인 파일 없음, A 실행 중 NH 로그인 보류) |
| NH 체결 / 청산 | 0 / 없음 |
| 순손익 | 없음 (주문 0) |
| FakeBroker 통합 테스트 | week05/tests 162 passed (기존 134 + 신규 28), data_massive 24 passed |

남은 차단 사유: (1) LLM 자격 증명(`claude` CLI 재로그인 또는 API 키), (2) 사용자 탐색 승인 파일, (3) 실수수료·종목·봉 라벨 확인 후 `demo.json`의 플래그, (4) A 세션 종료 후 NH 인증·주문가능수량 조회.

**판정: EXPLORATORY_NO_GO.** NH 해외선물 모의투자 실제 주문 **NH_MOCK_ORDERS = 0**이다.
LLM의 결정이 주문 경로를 직접 제어하는 코드는 완성됐고, FakeBroker 통합 테스트로 입증했다. 그러나 수익성 게이트(검증된 OOS edge)와 승인·수수료 게이트를 통과하지 못해 NH DEMO 전송 전에 차단된다. FakeBroker 체결은 NH 모의 체결이 아니다.

## 1. 기준 코드와 데이터

| 항목 | 값 |
|---|---|
| 기준 브랜치 | `origin/feat/week05-rule-based` @ `9fbb0e9` (요청한 ZIP은 로컬에서 찾지 못해 원격 브랜치 사용) |
| 작업 브랜치·worktree | `feat/week05-llm-decision`, `D:\PycharmProjects\nh-week05-llm-decision` |
| GBP48 데이터 | `feat/week05-gbp48-zip-verify` @ `00df3b7` (Claude B), 로컬 `_private/massive` 원시 응답(읽기 전용, Git 미포함) |
| A 수집기 | 수정·중단·재시작 없음. `nh-week05-uk-cpi-live/week05/live_cpi` 결과 파일만 읽기 전용으로 사용 |

## 2. 실행 경로

```
LLM(DecisionEngine, ConfiguredProvider) -> TradingEngine(mode='LLM_DECISION')
  -> Risk Engine(check_entry: 상품·만기·창·호가·손실·건수·edge)
  -> NHBroker.submit -> POST https://apidemo.futures.co.kr/trade/v1/overseas/order
  -> order-history 체결 확인 -> manage()/LLM EXIT 청산 -> open-interest 대사
```

- `ENTER_LONG/ENTER_SHORT`는 Quant 후보 중 같은 방향·전략·보유시간 1개와 정확히 일치할 때만 주문된다. 일치하지 않으면 `MODEL_DIRECTION_POLICY_BLOCKED`로 막히며, Quant 주문으로 대체하지 않는다.
- `NO_TRADE`/`HOLD`이면 주문 0건이다. `EXIT`는 실제 보유 포지션의 반대 주문 경로로 연결된다.
- LLM timeout·잘못된 JSON·provider 실패는 신규 진입 0건이다. 손절·시간·일손실 청산은 LLM과 무관하게 계속 동작한다.
- LLM 입력 전체와 SHA-256이 `LLM_REQUEST`로, 출력이 `LLM_DECISION`으로 주문 저널(`orders.sqlite` audit)에 남는다.
- LLM 모드의 NH DEMO 실행은 연구용 edge 우회(`research_demo`)를 쓰지 않는다. `admission()` 전 항목, M6B, 검증된 `EdgeEvidence`(validation_passed, 독립 사건 12건 이상, 비합성)가 모두 필요하다.
- SHADOW 경로는 없다.

## 3. 명령과 환경변수

| 목적 | 명령 |
|---|---|
| 기존 Quant 연구 모의주문 (변경 없음, LLM 호출 0) | `python week05/run.py --demo-orders --z-threshold 1.5 --holding-minutes 15 --reversal-fraction 0.5 --stop-vol-multiplier 1.5 --carry-pre-close` |
| LLM이 NH DEMO 주문 결정 | 위 명령 + `--decision-mode llm` |
| LLM이 로컬 PaperBroker 주문 결정 | `--demo-orders` 없이 `--decision-mode llm` |
| GBP48 연구 재현 | `python -m week05.data_massive.gbp48_research` |
| 게이트 기록 재생성 | `python -m week05.results.llm_demo_gate` |

환경변수: `WEEK05_LLM_PROVIDER`(openai|anthropic), `OPENAI_MODEL`+`OPENAI_API_KEY` 또는 `ANTHROPIC_MODEL`+`ANTHROPIC_API_KEY`, NH 모의 인증은 기존 `week05/.env`. 선택: `WEEK05_GBP48_DIR`(GBP48 원시 데이터 위치).

오늘 `--decision-mode llm --demo-orders` 실행 결과: NH 전송 전 차단이다. 사유는 `ACTUAL_FEE_UNKNOWN, BAR_LABELS_VERIFIED_REQUIRED, EDGE_EVIDENCE_MISSING, ENABLED_REQUIRED, EXPLICIT_DEMO_APPROVAL_REQUIRED, FEES_VERIFIED_REQUIRED, INSTRUMENT_VERIFIED_REQUIRED`.

## 4. 주문 전 8개 확인 항목

[llm_demo_gate_20261118.json](llm_demo_gate_20261118.json)

| 항목 | 상태 |
|---|---|
| 1 모의 서버·인증 | 코드상 `apidemo` 고정. 이 브랜치는 신규 로그인하지 않았다(A 토큰 충돌 방지). A preflight 기록만 사용 |
| 2 실계좌/모의 구분 | `write_guard` NON_DEMO 차단, 테스트 통과 |
| 3 활성 월물·주문 가능 | 6BZ26/M6BZ26 만기 2026-12-14(A preflight). 주문가능수량은 이전 조회에서 0이고 재조회하지 않았다 → **차단** |
| 4 주문 접수 API | `POST /trade/v1/overseas/order` (정적 확인, 미실행) |
| 5 주문·체결 조회 | `order-history`. 접수와 체결을 구분한다(test_07) |
| 6 포지션·잔고 | `open-interest`, `deposit` (정적) |
| 7 청산·대사 | FakeBroker 테스트(test_04) |
| 8 위험관리·중복 방지 | `check_entry`, `manage`, `journal.claim` 테스트 |

필수 기록: CPI 실제값은 A 기록에서 읽는다(생성 시각 기준 `WAITING_FOR_OFFICIAL_RELEASE`). 이 브랜치는 실시간 세션을 실행하지 않아 Quant 후보·LLM 호출이 0이다. Risk Engine에 도달하지 않았고 NH 주문번호·체결·청산·실현손익·수수료가 없다. **NH_MOCK_ORDERS = 0**.

## 5. GBP48 과거 연구 (Train 27 / Validation 10, Test 10 봉인)

[gbp48_research.json](gbp48_research.json)

- 데이터: Massive 6B 만기 월물 1분봉을 사용했다. 무거래 분 123개는 `synthetic=True`, `PROVEN_NO_TRADE_CARRY` 분석용 봉이며 체결가로 쓰지 않는다. 2025-06-20 1건은 미해명 결측으로 제외했다.
- 체결 가정: 신호 후 다음 실제 1분봉 시가(2분 이내)에 진입한다. 실제 봉에서만 stop/target을 판정하고, 둘 다 닿으면 stop을 우선한다. M6B 경제성(틱 $0.625)과 실제 Risk Engine 필터(목표 > 비용+버퍼, 손실 ≤ $25)를 적용했다.
- 비용 기본값: 편도 수수료 $1, 스프레드 2틱, 편도 슬리피지 1틱(가정, NH 실수수료 아님).

| 규칙 | 구간 | 사건 | 거래 | 순손익(기본) | MDD | 수수료 | 스프레드·슬리피지 | 비용 0 | 비용 4× |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 기존 (z 1.5, 보유 15, 반전 0.5, 손절 1.5) | Train | 27 | 3 | −16.0 | 16.0 | 6.0 | 7.5 | −2.5 | −56.5 |
| 기존 | Validation | 10 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Train 선택 (z 1.0, 반전 0.7, 손절 1.5, R:R 3, 보유 15) | Train | 27 | 5 | −20.0 | 20.0 | 10.0 | 12.5 | +2.5 | −87.5 |
| Train 선택 (변경 없이 1회 평가) | Validation | 10 | 1 | −7.0 | 7.0 | 2.0 | 2.5 | −2.5 | −20.5 |

- 기존 규칙의 손절은 3~5틱, 목표는 1~17틱이다. M6B 왕복 비용은 약 9틱이라, 신호 대부분(Train 16건, Validation 5건)이 Risk Engine의 목표 < 비용 조건으로 거래되지 않는다.
- 864개 설정을 Train에서 탐색했으나 Train에서조차 양(+)의 비용 차감 성과가 없다. Validation도 개선되지 않았다(다중 비교로 인한 선택 편향 주의).
- 최소 기준(Train·Validation 각 12건 적격 거래)을 충족하지 못했다. **EXPLORATORY_NO_GO**. 추가 데이터(더 많은 발표, 실제 호가)와 넓은 목표를 쓰는 다른 진입 설계가 필요하다.
- LLM 입력에는 Train 집계만 들어간다([gbp48_train_stats.json](gbp48_train_stats.json): 사건 ID·가격 없음, validation/test 미사용). 로더는 validation/test가 섞인 파일을 거부한다.

## 6. 테스트

`week05/tests/test_llm_decision_mode.py` 20개와 기존 138개, 총 **158 passed**. 요구 10개 항목과의 대응:

| 요구 | 테스트 |
|---|---|
| ENTER_LONG → 매수 요청 | test_01 |
| ENTER_SHORT → 매도 요청 | test_02 |
| NO_TRADE → 0건 | test_03 |
| EXIT → 청산 | test_04 |
| Timeout → 신규 0건 | test_05, 05b |
| Risk 거절 → 0건 | test_06, 06b |
| 접수 ≠ 체결 | test_07 |
| 결정이 바뀌면 주문도 바뀜 | test_08 |
| QUANT_BASELINE LLM 호출 0 | test_09 |
| SHADOW 경로 없음 | test_10 |

추가 테스트: NH DEMO 게이트가 전송 전에 차단되는지(클라이언트 미생성), research 우회가 LLM에 적용되지 않는지, LLM 입력 저널, Train 통계·합성 봉 공개, GBP48 어댑터 봉인.

## 7. 실제 NH 모의주문을 열려면

1. Validation·Test에서 비용 차감 후 양의 하한을 갖는 `EdgeEvidence`(독립 사건 12건 이상)
2. 계좌 실수수료 확인(`fees_verified`, `commission_per_side_usd`)
3. M6B 주문가능수량 > 0 재확인(A 세션과 충돌하지 않는 시간대)
4. 비공개 설정 `enabled`, `explicit_demo_approval`, `instrument_verified`, `bar_labels_verified`
5. 사용자의 실행 시간대 명시 승인

위 조건 없이 이 브랜치는 주문하지 않는다.

## 9. 2026-11-18 16:00 CPI 실제 NH 모의투자 E2E 시도 (PAPER_E2E_TEST)

**결과: NH_MOCK_ORDERS = 0, 실제 LLM 호출 0회(이 세션), 체결 0.** 기술 검증과 수익성 검증을 분리해 기록한다.

| 구분 | 결과 |
|---|---|
| 사용자 승인 | 채팅 "그래도 거래 하라고", 질문 응답 "위험 감수하고 진행", E2E 지시, "Allow, then proceed" (16:05 KST) |
| 실행 코드 | `3e96a13`. 깨끗한 트리에서 안전성 스위트 163 passed |
| 명령 | `python week05/run.py --demo-orders --decision-mode llm --paper-e2e-test --z-threshold 1.5 --holding-minutes 15 --reversal-fraction 0.5 --stop-vol-multiplier 1.5 --carry-pre-close` |
| 분리된 게이트 | 수익성(EdgeEvidence)만 분리했다. 실계좌 차단, M6B 전용, 주문가능수량, 중복 주문, 손절·시간 청산은 유지했다. 신호 유효시간 15→120초(LLM 지연 반영, 호가 3초 신선도는 유지) |
| LLM | 로컬 Codex CLI(ChatGPT 로그인, 도구 비활성). 사전 시험 호출 성공(7.8~9.9초) |
| CPI (A 읽기 전용 Export) | 10월 CPI 3.6% / 컨센서스 3.7% / 서프라이즈 −0.1%p, 근원 2.8% / 2.8%, 수신 16:00:30 |
| NH 모의서버 | `apidemo.futures.co.kr` 인증, 포지션·주문내역 대사 정상(16:08:28, 포지션 0) |
| 진입 창 16:03~16:30 | 매 분 `MISSING_BARS` 11회, `WAITING_FOR_FRESH_QUOTE` 11회 → 특징 계산 불가로 LLM 미호출, 주문 0 |
| 원인 | M6BZ26 발표 직후 무거래 분과 3초 내 호가 갱신 부재. 엔진은 완성된 분봉 창이 있어야 LLM을 호출한다 |
| A 엔진(참고, A의 결과) | 발표 후 실제 LLM 결정 전부 WAIT, Quant 후보 0, NH 주문 0 (FakeBroker 전용 모드) |
| 같은 시각 Quant 연구 세션 | 15:57 시작, 16:03 `MISSING_BARS`, 주문 0. E2E 전환을 위해 16:04 중지 |

기록: [paper_e2e_20261118.json](paper_e2e_20261118.json), [cpi_20261118_decision_trace.json](cpi_20261118_decision_trace.json).

남은 기술 검증(별도 승인 필요):
1. `BROKER_DIAGNOSTIC_ORDER`: LLM 거래가 아닌 별도 표시의 M6B 1계약 진입·청산으로 NH 접수→체결→청산→대사를 확인한다.
2. 신호 기준 상품을 유동성 높은 6BZ26으로 하고 주문은 M6B로 내는 설계: 코드 변경과 테스트가 필요하다.

전략 수익성 판정은 **EXPLORATORY_NO_GO**를 유지한다. FakeBroker 테스트 결과를 NH 모의 체결로 표시하지 않는다.

## 10. BROKER_DIAGNOSTIC_ORDER (17:17 KST, LLM·전략 거래 아님)

`python week05/run_diagnostic.py --confirm-demo-diagnostic` (코드 `9e9ca6e`, 안전성 스위트 168 passed)

- 결과: **NH_MOCK_ORDERS = 0.** NH 주문가능수량 조회에서 M6BZ26 신규 매수·매도 0, 주문가능금액 0이 나왔다. 그래서 `NHBroker.submit`이 주문 POST 전에 거절했다(`ORDER_REJECTED`, 요청→판정 1.8초).
- 원인(읽기 전용 예수금 조회, USD): 예수금 100,000 / 미결제 평가손익 −60,285 / 포지션 증거금 95,882 / 유지증거금 87,165 / 평가자산 38,250 / **주문가능금액 −57,632**.
- 기존 미결제: **MGCZ26 매수 45계약**(평균 3,897.17)이다. 이 세션이 만든 포지션이 아니다. 이 증거금 부족 때문에 모든 신규 주문이 불가하다.
- 해결: 사용자가 기존 MGC 포지션을 정리하거나 NH 모의계좌를 초기화해야 한다. 그 뒤 같은 명령으로 1사이클(진입→체결→30초→청산→대사)을 재실행한다.

기록: [broker_diagnostic_20261118.json](broker_diagnostic_20261118.json)
