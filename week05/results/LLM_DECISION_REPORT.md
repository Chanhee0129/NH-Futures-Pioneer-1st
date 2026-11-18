# Week05 LLM_DECISION 통합 + GBP48 과거 연구 — 2026-11-18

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
