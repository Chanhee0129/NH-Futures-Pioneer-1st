# PECO 이전 연구 확장 기록 — 제출 기본 전략 아님

이 문서는 S1/S2 이벤트 제출 범위로 축소하기 전의 P0~P4 연구 구현 기록이다.
아래 설정·테스트 횟수·판정은 당시 범위의 기록이며 현재 제출 판정을 대체하지 않는다.
현재 기본값과 실제 체결 기준의 판정은 [README](PECO_LEGACY_README.md), 운영은 [Runbook](PECO_RUNBOOK.md)을 따른다.
연구 확장은 config/peco_research.yaml을 명시한 오프라인 실행으로만 사용한다.

NH선물 REST API Pioneer 3주차 연구보고서 · 2026-11-02

**정치 확률만으로 진입 방향을 결정하는 연구·실행 시스템을 구현했다. 실제 수익성은 미검증이다.**
기본 실행은 REPLAY이며 실계좌 주문 기능은 없다.

| 판정 | 결과 | 근거 |
|---|---|---|
| Research | PASS: 합성 데이터 구현 검증 | P0~P3, H+/H−/H0, 시점 정렬, 비용·손절·체결 원장 |
| Execution | PASS: Mock Broker 통합 범위 | 기존 DemoExecutor, 응답 유실·재시작·청산·중복 방지 테스트 |
| Live Data | BLOCKED | Gamma 시장 정의 확인, CLOB 상원·하원 모두 HTTP 451 |
| NH MCL | 읽기 검증 / 체결 미검증 | MCLZ26 마스터·호가·계좌 조회·현금결제·만기 확인, 주문 0건 |
| 예측력 / P4 | 미검증 / NOT ESTIMABLE | 독립 역사 사건과 당시 가용 시계열 부족 |

Mock 체결·합성 손익은 실제 NH 모의 체결 증거가 아니다. 기존 MES 체결도 MCL 증거로 사용하지 않았다.

## 1. Audit 및 전환 범위

작업 시작 당시 기본 폴더는 변경사항이 있는 `fix/1-week02-execution-flow`였다.
지정한 `feat/week03-election-shock`의 기준 커밋
`aa132e3088ad45ebc0ec8fcc2c201750e9a63b2b`에서 별도 worktree와
`feat/week03-political-expectation-oil` 브랜치를 생성했다.
원래 폴더, week02 코드·결과, 다른 worktree의 월간 수집기는 보존했다.

기존 B0~B3은 가격 돌파 방향에 정치 확률 충격·범위/ATR 제약을 적용한다.
이를 [Legacy 보고서](LEGACY_EIST_README.md)와 코드로 보존했다.
PECO의 `political_features.py`와 `political_signals.py`는 기존 가격 특징·신호·ATR 함수를 호출하지 않는다.
공용 PaperBroker에 선택 가능한 decision callback을 추가하고 NH DemoExecutor를 재사용했다.
기존 executor 호환 필드 `bar_end`는 PECO에서는 **정치 episode 시각**이며 가격 봉이 아니다.
`config/strategy.yaml`은 legacy, `config/peco.yaml`은 PECO overlay다.

## 2. 연구 동기·경쟁 가설

예측시장이 반영한 의회 권력구도 기대가 외교정책과 원유 공급 위험 기대에 추가 정보를 제공하는지 연구한다.

| 가설 | 아직 검증되지 않은 전달 경로 | 확률 상승 시 실험 방향 |
|---|---|---|
| H+ Political Pressure | 민주당 상원 기대 상승 → 대통령 정치적 압박 → 이란 강경 대응 유인 → 공급 위험 프리미엄 상승 | LONG |
| H− Congressional Constraint | 민주당 의회 기대 상승 → 군사행동 제약·외교 타협 기대 → 공급 위험 완화 | SHORT |
| H0 No Incremental Information | 정치 기대가 원유 미래 수익률에 추가 정보를 제공하지 않음 | 신규 진입 없음 |

선거 승리 확률은 이란 공격 확률이 아니다. 의회와 행정부 사이의 제도적 매개변수,
역인과 및 공통 뉴스가 존재한다. LLM ALLOW는 가설의 사실성·거래 성공 확률을 뜻하지 않는다.
RQ1~RQ6은 상원 예측력, 하원 증분 정보, 수준 대비 변화, 양방향 선행·후행,
LLM 손실 차단, 비용·지연 후 손익이다. 현재 어느 질문도 실증적으로 해결했다고 주장하지 않는다.

## 3. 선행연구 원문 검토와 적용

**Paper A.** Kim et al., *LLM as a Risk Manager: LLM Semantic Filtering for Lead–Lag Trading in Prediction Markets*.
[ACL 2026 Industry](https://aclanthology.org/2026.acl-industry.68/),
[arXiv 본문](https://arxiv.org/html/2602.07048v1).
일별 YES 가격의 log-odds, ADF·차분, 양방향 Granger, 학습구간 후보 선별 후
LLM 의미 평가와 고정 거래 규칙을 검토했다. 원 실험은 Kalshi Economics 예측시장 쌍,
60일 학습·30일 평가, 1~5일 lag 및 여러 보유기간을 사용한다.
이를 분 단위 원유 전략의 근거로 직접 이전할 수 없다.
PECO는 정치→상품 선물이라는 별도 확장 가설이다. 통계적 선별과 의미 평가를 분리하며
현재 규칙 기반 P3는 원 논문의 순위 선정·성과 재현이 아니다.
Granger는 조건부 예측력 검정이지 구조적 인과관계의 증명이 아니다.

**Paper B.** Hwang, Park, Lee, Lim (2023), *Stop-loss Adjusted Labels for Machine Learning-based Trading of Risky Assets*.
[DOI](https://doi.org/10.1016/j.frl.2023.104285),
[UNIST 공개 13쪽 PDF 제공 페이지](https://aigs.unist.ac.kr/stop-loss-adjusted-labels-for-machine-learning-based-trading-of-risky-assets-financ-res-lett-prof-dong-young-lim/),
[저자 코드](https://github.com/Yoontae6719/Stop-loss-adjusted-labels).
공개 원문의 방법·실험과 코드를 읽었다. 식 (2)는 미래 가격 상승과
보유 중 최저가격이 손절 경계 이상이라는 조건을 결합한다.
원문의 4시간 특징량·ML 분류기·무비용 가정은 복제하지 않았다.
PECO는 방향 수익률, 표본 경로의 손절 조정 레이블, 실행 규칙의 순손익을 분리한다.
고정 틱 손절·양방향 거래·호가·수수료·다음 호가 체결은 본 연구의 확장이다.
실행에서는 경계 접촉도 손절로 처리하므로 원문의 엄격 부등식과 구분한다. ML 학습은 하지 않았다.

## 4. 시장 선정·데이터 계층

[상원 사건](https://polymarket.com/event/which-party-will-win-the-senate-in-2026)과
[하원 사건](https://polymarket.com/event/which-party-will-win-the-house-in-2026)을 공식 Gamma로 조회했다.

| 역할 | Market ID | 민주당 YES token |
|---|---|---|
| Senate | 562793 | 113287701564209339913693347405685749986285999146352375265161592243948562084773 |
| House | 562802 | 83247781037352156539108067944461291821683755894607244160607042790356561625563 |

[선정 JSON](../results/peco_discovery_20261102/selections.json)에 event ID,
질문·판정 규칙, 토큰, status, volume/liquidity, selection hash를 보관했다.
질문은 민주당의 해당 의회 장악 여부이고 배열 위치가 아닌 `Yes` 레이블로 토큰을 찾는다.
다수 의석·무소속 caucus·동률·미확정 결과 처리도 원문에 보존한다.
질문·규칙·시장·토큰 변경 시 자동 재선정하지 않는다. 시장 종료·resolution 상태 변화는 차단한다.
**상원×하원 확률 곱셈은 구현하지 않았다.**

| 구분 | 의미 |
|---|---|
| REAL_VERIFIED | 공식 허용 경로, 고정 ID, 유효 bid/ask, 공급자·수신 시각 검증 |
| HISTORICAL_RESEARCH | 출처·시간 해상도·당시 가용성이 명시된 과거 연구 자료 |
| SYNTHETIC | 결정론적 기능 시험; 로그·결과·그래프에 명시 |

관측에는 bid/ask/midpoint, provider/receive timestamp, data quality와 selection hash를 포함한다.
중복 provider update로 데이터 나이를 갱신하지 않고, 잘못된 최신값에서 과거 정상값으로 fallback하지 않는다.
Gamma 표시가격을 실시간 CLOB 호가로 사용하지 않는다.
이번 검사에서도 CLOB `/book`은 양 시장 모두 HTTP 451이었다.
기존 진단의 Cloudflare 1026과 함께 접근 장애로 기록하되 법적·지리적 원인은 단정하지 않는다.
VPN·프록시·비공식 우회 경로를 쓰지 않았다. **실제 정치 확률 관측은 0개**다.
선택적 Iran/Hormuz·결합시장은 핵심 전략의 의존성이 아니며 이번 실증에는 넣지 않았다.

## 5. 정치 특징량·P0~P4

```text
delta_pS(t) = pS(t) - pS(t-Δ)
logit(p) = log(clip(p, ε, 1-ε) / (1-clip(p, ε, 1-ε)))
shock_S(t) = logit(pS(t)) - logit(pS(t-Δ))
shock_H(t) = logit(pH(t)) - logit(pH(t-Δ))
```

ε=1e-6, 기본 Δ=15분, 연구창 5/15/30/60분.
현재 관측 최대 30초, 과거 as-of 오차 30초, 창 내 최소 3관측, 최대 공백 90초.
이 값과 다음 임계값은 **초기 미검증 연구값**이다.

| 정책 | 신호 |
|---|---|
| P0 | 상원 .75 상향 / .50 하향 교차, .02 hysteresis로 재무장 |
| P1 기본 | 상원 log-odds shock ≥ .12 / ≤ −.12 |
| P2 | 1.0 × shock_S + .5 × shock_H, 동일 임계값 |
| P3 | P1 또는 P2 후보에 유효한 LLM ALLOW 필요 |
| P4 선택 | 학습한 정치 민감도에서 비용·위험 여유를 초과하는 기대수익 |

H−는 H+ 방향을 뒤집고 H0는 거래하지 않는다.
P1/P2는 같은 방향 충격 episode를 반복 소비하지 않는다.
intent·소비된 신호·신호 상태를 영속화해 재시작에 대응한다.
P0는 관측된 교차를 요구한다. P2는 하원 자료 부족·시각 불일치 시 차단한다.
상·하원의 공선성, 공통 뉴스와 중복 정보는 별도 진단 대상이다.

**P0~P3 진입 방향은 원유 가격·MA·EMA·RSI·MACD·돌파·추세·직전 수익률·ATR를 사용하지 않는다.**
가격은 주문, 비용, 손익, 위험 청산과 선택적 P4 비교에만 사용한다.

P4: `r(t,h)=alpha+betaS*shock_S+betaH*shock_H+error`.
학습 label이 cutoff 전에 가용해야 하며 최소 100행·5독립 event, 검증된 역사 가용성,
비특이 설계행렬을 요구한다. 이 하한 자체가 충분한 식별을 보증하지는 않는다.
LLM은 beta를 생성하지 않는다. 현재 `FAIR_VALUE_NOT_ESTIMABLE`, 손익은 null이다.
`fit_fair_value`, `expected_return`, `fair_price`, `--fair-value-model`을 구현했다.
학습 이후 시점에서만 선택적 정치 조건부 가격을 계산한다.

## 6. LLM Semantic Risk Manager

기본 `llm.enabled: false`. P0~P2는 키 없이 동작한다.
DisabledProvider, MockLLMProvider, OpenAICompatibleProvider를 지원한다.
기존 B4/Codex 모듈은 legacy로 보존했다. Mock을 현재 Codex의 실제 판단이라고 표시하지 않는다.

입력은 가설, 확률 변화, 공식 시장 정의, 경쟁 가설, 사전 연구 상태,
문서 ID·본문·출처·발표/수신 시각이다. 수동 JSON 문서 입력을 지원한다.
미래 문서를 제외하고 오래된 문서를 새 뉴스로 취급하지 않는다.
계좌·인증정보는 입력 구조에 없으며 민감 패턴을 제거한다.
외부 문서를 untrusted data로 구분하고 명령성 패턴을 차단하며 도구 호출을 제공하지 않는다.
이 방어가 모든 prompt injection을 판별한다는 보장은 아니다.

[엄격한 Schema](../src/llm/schemas.py):
`hypothesis_id, evaluated_at, evidence_cutoff_at, market_ids, direction_considered,
mechanism_steps, supporting_evidence_ids, contradicting_evidence_ids, counter_hypothesis,
assumptions, unverified_claims, semantic_assessment, decision`.
추가 필드·없는 근거 ID·다른 방향·시간 역전은 무효다.
Decision은 ALLOW/VETO/ABSTAIN뿐이다. ALLOW에도 근거·반대 가설이 필요하다.
응답은 수량·손절·청산을 바꿀 수 없다. 실제 주문 시 위험 조건과 후보를 다시 검증한다.

후보 episode·문서·시장 정의·정책·모델·프롬프트 hash로 캐시하고 완료 시각 이후에만 사용한다.
TTL 기본 1시간이며 새 후보/근거에서 갱신한다. 매 tick 외부 호출은 하지 않는다.
실제 runner에는 고정 정책과 일치하는 semantic record를 공급한다.
실패·VETO·ABSTAIN은 P3 신규 진입을 막는다. Mock은 실제 주문을 승인할 수 없다.

환경: `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_TIMEOUT_SECONDS`.
모델을 임의 선택하지 않는다. 기본은 로컬 JSON Schema 검증이며
`response_format`, `temperature` 옵션을 추측해 전송하지 않는다.
제공자/모델에서 검증한 경우에만 `capabilities_verified`, `structured_output`,
`temperature_supported`를 활성화한다.
[OpenAI 공식 문서](https://developers.openai.com/api/docs/guides/structured-outputs)를 확인했으며,
호환 서버에 같은 기능이 있다고 가정하지 않았다.
추가 retry 최대 2회, 요청 timeout 최대 120초. model/usage/hash/시각을 기록한다.
단가가 없으면 호출 비용은 UNKNOWN이다. 이번 외부 LLM 호출은 미실시이며 Mock·주입 HTTP 응답으로 검증했다.

## 7. 시점 정렬·사후 평가

내부는 UTC, 한국 보고는 KST(UTC+9)다.
실제 NH 호가 `2026-11-02T08:37:41Z` = **17:37:41 KST**.
provider ≤ receive ≤ decision을 구분하며 실제로 수신하지 못한 확률은 사용하지 않는다.
candidate 결정 후 다음 실행 가능한 호가에서 체결하고 주문 제출·체결 시각을 따로 남긴다.
과거 자료에 없는 receive timestamp를 provider timestamp로 대체하지 않는다.

event study는 replay 이후 forward return과 손절 조정 레이블을 계산한다.
이 결과는 신호·LLM 입력으로 들어가지 않는다.
분 단위 midpoint 표본의 최저/최고는 전체 tick 경로가 아니므로 레이블도 진단용이다.
실제 실행 결과는 bid/ask, 비용, 다음 호가 체결, 고정 손절·시간·반대 신호 청산으로 평가한다.

## 8. NH 실행·리스크

[CME 상품 설명](https://www.cmegroup.com/markets/energy/crude-oil/micro-wti-crude-oil.contractSpecs.html):
MCL, 100 barrels. 현재 NH 마스터에서 MCLZ26, 2026-12 월물, tick .01, tick value 1 USD를 확인했다.
NH `product-expiry`는 현금결제 및 만기/최종결제일 **2026-11-19**를 반환했다.
장중 최종 거래시각을 추정하지 않고 그날 KST 00:00부터 신규 진입을 차단한다.

기본은 1계약, 미체결 진입 1개, 일 신규 진입 2회, 일 손실 −50 USD부터 신규 진입 중단,
계획 손실 ≤25 USD, 고정 손절 15틱, 최대 보유 60분이다.
기본 가정 비용 포함 계획액은 19 USD다. 손절은 보장 체결가가 아니어서 실제 손실은 이를 넘을 수 있다.
서버측 보호주문은 미검증이며 감시 후 청산 주문 방식이다.

기존 intent-before-send, 응답 유실 시 재전송 금지, 주문 내역·잔고·미체결 동기화,
계좌 fingerprint, writer 잠금, 체결 수량 검증, 재시작 복구를 재사용한다.
분수/다수 계약 체결을 1계약으로 가장하지 않는다.
반대 정치 신호는 기존 포지션 청산을 먼저 요청한다.
손절·시간 종료·데이터 장애·emergency stop은 LLM보다 우선한다.
청산 실패는 미해결로 기록하며 자동 재전송하지 않는다.

실제 주문에는 `BROKER_DEMO`와 `--enable-demo-orders`,
현재 마스터·만기·세션, clean commit의 사전 experiment freeze, 고정 시장,
충분한 REAL_VERIFIED 확률 history, 유효 NH 호가와 기존 bar-clock 운영 게이트가 필요하다.
가격 봉은 방향 결정에 쓰지 않지만 기존 운영 검증 게이트는 보존했다.
PECO worktree들은 계좌별 writer 잠금도 공유한다.
다른 legacy checkout 자동주문과의 동시 운용은 미검증이며 계좌 소유권 검사로 충돌을 차단한다.
Polymarket 주문 코드는 없다.

## 9. 실제 실행한 테스트·합성 결과

[테스트 보고서](../results/peco_validation_20261102/test_report.json):
**563 PASS / 0 FAIL / 1 SKIP**, 별도 **105 subtests PASS**.
기존 week03 299개와 PECO 신규 65개, 기존 week02 테스트를 직접 실행했다.
SKIP은 기존 week02 WebSocket 미구현 항목이다.
초기 Windows 임시 폴더 rename 권한 오류는 workspace TEMP/TMP로 해결했다.
Git CRLF로 달라지는 calendar hash는 LF checkout 속성으로 고정했다.
week02 구현·결과는 수정하지 않았다.

[합성 replay](../results/peco_validation_20261102/replay/comparison.csv)는
2026-11-04 00:00~03:59 UTC라는 **가상의 미래 fixture 시간축**이다.
정치 확률과 별도 위상의 결정론적 원유 경로를 생성했다.
아직 발생하지 않은 선거 결과나 실제 가격이 아니다.

| 정책 | H+ 순손익 USD | H− 순손익 USD | H0 |
|---|---:|---:|---|
| P0 | −1 | −36 | 0거래 |
| P1 | −38 | +41 | 0거래 |
| P2 | −37 | +36 | 0거래 |
| P3 Mock ALLOW | −38 | +41 | 0거래 |
| P4 | NOT ESTIMABLE | NOT ESTIMABLE | 거래 없음 |

편도 수수료 1 USD, 편도 슬리피지 1틱과 가상 bid/ask spread를 반영했다.
이는 NH 실제 수수료 검증값이 아니다. 정책당 거래는 최대 2회다.
38개 사전 정의 시간창·보유기간·임계값·비용 시나리오도 모두 보관한다.
H−의 가상 손익이 높아도 검증된 방향으로 채택하지 않는다.
P3 Mock ALLOW는 P1과 동일 체결로 연결을 검증한다.
이 fixture의 차단 손실·놓친 이익·증분손익은 0이며 LLM 효용의 증거가 아니다.
소수 거래로 연율화 Sharpe를 보고하지 않으며 MDD는 청산 거래 손익 기준이다.

그림:

1. [상원 확률](../results/peco_validation_20261102/replay/figures/1_senate.png)
2. [하원 확률](../results/peco_validation_20261102/replay/figures/2_house.png)
3. [정치 확률·MCL 시간축](../results/peco_validation_20261102/replay/figures/3_probability_oil.png)
4. [충격·미래 수익률](../results/peco_validation_20261102/replay/figures/4_shock_return.png)
5. [P0~P4 비교](../results/peco_validation_20261102/replay/figures/5_strategy_comparison.png)
6. [LLM 추가 전후](../results/peco_validation_20261102/replay/figures/6_llm_comparison.png)
7. [손익·낙폭](../results/peco_validation_20261102/replay/figures/7_pnl_drawdown.png)
8. [차단 사유](../results/peco_validation_20261102/replay/figures/8_block_reasons.png)

실시간 증거: [API 검사](../results/peco_preflight_20261102/api_validation.json),
[MCL 호가](../results/peco_preflight_20261102/nh_quotes.json),
[후속 만기 검증](../results/peco_preflight_20261102/nh_contract_verified.json).
첫 검사에서는 만기 응답 필드 검증 전 상태를 보존했고 후속 파일에 검증 완료를 기록했다.
실제 MCL 주문/체결 CSV는 헤더만 있다. **신규 실제 주문과 체결은 0건이다.**

## 10. 통계적 검증 한계

충격·확률 수준 대비 forward return, 양방향 시차, 양/음·크기·UTC 시간대별 평균/중앙값,
공선성, 지연 위약, 방향 반전과 임계값·비용 민감도를 구현했다.
겹치는 미래 수익률 표본 수를 독립 관측 수로 해석하지 않는다.
충분한 독립 자료에서만 HAC 회귀와 ADF/차분 후 Granger를 실행한다.
사건별 규칙적 시간격자를 요구하며 여러 방향·lag의 Bonferroni 보정을 기록한다.
HAC가 독립 선거 사건을 만들어내지는 않는다.

현재 단일 합성 사건의 유의성은 BLOCKED다.
실측 무관 시장 대조군, 개표 시점·정보 수신 대조와 1거래일용 역사 세션 달력이 없다.
1거래일을 임의로 벽시계 1,440분으로 가장하지 않고 NOT ESTIMABLE로 둔다.
향후 독립 선거·정책 사건, 학습구간 선택과 purge, 고정 평가구간 등록이 필요하다.
2026년 결과를 본 뒤 설정/프롬프트를 바꾸면 새 실험이며 OOS로 표시하지 않는다.

## 11. 재현 명령

PECO worktree의 저장소 루트에서 Python 3.10 이상으로 실행한다.
출력은 새 경로여야 한다. API 키 없이 모든 오프라인 검증이 가능하다.

```powershell
python -m pip install -r week03/requirements.txt
python week03/scripts/validate_peco.py --output week03/results/peco_validation_new
python -m week03.src.main political-replay --synthetic --mock-llm --robustness --output week03/results/peco_replay_new
python -m week03.src.main political-report --run week03/results/peco_replay_new
```

인자 없는 main은 PECO SYNTHETIC replay, LLM 비활성이다.
기존 전략은 `python -m week03.src.main legacy-replay`로 재현한다.

```powershell
python -m week03.src.main political-discover --output week03/results/political_discovery_new
python -m week03.src.main political-inspect --selection week03/results/political_discovery_new/selections.json --include-nh --output week03/results/political_inspect_new
python -m week03.src.main political-collect --selection week03/results/political_discovery_new/selections.json --include-nh --count 12 --interval 5 --output week03/results/political_collect_new
python -m week03.src.main political-shadow --selection week03/results/political_discovery_new/selections.json --count 12 --interval 5 --output week03/results/political_shadow_new
python -m week03.src.main political-demo --selection week03/results/political_discovery_new/selections.json --output week03/results/political_preflight_new
```

위 명령은 읽기 전용이다. 실제 저장 자료는
`political-replay --data <events.jsonl> --selection <selections.json>`로 재현한다.
HISTORICAL_RESEARCH에는 source, resolution_seconds, availability_verified 및 실제 당시 수신 시각이 필요하다.

수동 문서 입력 예시:

```json
[{"id":"document-001","source":"실제 공식 문서 URL","published_at":"2026-11-02T00:00:00Z","received_at":"2026-11-02T00:01:00Z","text":"당시 확보한 문서 본문"}]
```

candidate.json은 저장된 P3 signals.json의 단일 후보 객체다.

```powershell
python -m week03.src.main political-llm-eval --candidate week03/runtime/candidate.json --documents week03/runtime/documents.json --provider disabled --output week03/results/llm_disabled_new
python -m week03.src.main political-llm-eval --candidate week03/runtime/candidate.json --documents week03/runtime/documents.json --provider mock --output week03/results/llm_mock_new
# LLM_BASE_URL / LLM_API_KEY / LLM_MODEL / LLM_TIMEOUT_SECONDS를 환경에 설정한 후:
python -m week03.src.main political-llm-eval --selection week03/results/political_discovery_new/selections.json --candidate week03/runtime/candidate.json --documents week03/runtime/documents.json --provider openai-compatible --output week03/results/llm_api_new
```

실제 활성화 문법은 다음과 같다. **현재 CLOB 장애 때문에 실행 준비가 충족되지 않았다.**

```powershell
python -m week03.src.main political-freeze --selection week03/results/political_discovery_new/selections.json --output week03/runtime/peco_freeze.json
python -m week03.src.main political-demo --execution-mode BROKER_DEMO --enable-demo-orders --selection week03/results/political_discovery_new/selections.json --freeze-file week03/runtime/peco_freeze.json --semantics week03/runtime/verified_bar_clock.json --seconds 120 --interval 5 --output week03/results/political_demo_new
```

freeze/semantics는 실제 검증·clean commit·사전 등록을 요구한다.
P3는 같은 정책으로 평가한 실제 제공자의 record를 `--semantic-records`로 공급한다.
15분 history가 필요하므로 짧은 기본 실행은 진입 없이 끝날 수 있다.
원격 push·PR은 하지 않았다.

## 12. 남은 작업

공식 CLOB 접근 회복과 연속 history, 현재 bar-clock 운영 검증,
외부 LLM/모델 기능 실검증, 독립 역사 사건·대조군·1거래일 세션 달력,
실제 MCL 모의 체결·체결 비용·청산 지연 확인이 남았다.
Research/Execution PASS는 수익 전략 검증이나 무인 운용 승인이 아니다.
