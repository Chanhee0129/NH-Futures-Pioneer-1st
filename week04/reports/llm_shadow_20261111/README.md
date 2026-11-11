# LLM 그림자 평가 — 2026-11-11 국내 Quant + Claude DEMO 실행 (11/13 중간 발표용)

읽기 전용 사후 평가다. 2026-11-11 DEMO 전략 실행(`results/approved_pipeline_demo_20261111_strategy`, 12:30~15:30 KST)에서
Z-score가 진입 구간에 들어온 9개 분봉(13:04~13:20 KST)은 모두 네이티브 게이트에서 차단되어 **후보 0건·Claude 호출 0회·주문 0건**이었다.
이 보고서는 그 9봉을 원장에서 복원해 같은 두 단계 Claude 검토(Sonnet 5.5)를 그림자 실행한 결과다. 주문 경로와 분리되어 있고
어떤 결과도 엔진·실행기·브로커에 전달되지 않았다. **성과 개선의 근거가 아니다.** 평가 대상은 "모델이 추가하는 위험 정보가 정확하고
시의적절했는가"이며, 실행 명령은 `Opportunity Engine/run.py shadow-llm`, 구현은 `opportunity/llm_shadow_eval.py`다.

## 1. 한 장 요약

| 항목 | 결과 |
| --- | --- |
| 복원한 실제 사건 | 9봉 (실행 호가 Z 차단 6, 비용 차단 3) → 재준비 규칙으로 **2 사례**(C1 13:04~13:05, C2 13:11~13:20), 모두 LONG_SPREAD(삼성 매수·미니 매도 17:1) |
| 복원 검증 | 9봉 모두 엔진 재생 결과의 Z·실행 Z·왕복 비용·총이익이 원장 `trade_check`와 일치(불일치 시 실패하도록 구현) |
| 증거 | 삼성 뉴스룸 RSS 검증 문서 4건, 결정 시각 12.5~61.8초 전 수집 스냅샷, 당시 라이브 수집기의 문서 ID와 9/9 일치. 모델 기준시각(11:30) 이후 신규 공개 문서 **0건** |
| Claude 판정(실제 9봉) | 9/9 `FOLLOW_QUANT`, 반대 근거 `NONE`, 인과 `NOT_ESTABLISHED`. 네이티브 매핑 ENTER → 그러나 퀀트 재검사는 9/9 동일 사유로 차단 |
| 지연 | Stage A 10.3초(이후 8봉은 캐시), Stage B 중앙값 8.9초(8.6~15.2). 첫 봉 전체 19.0초, 나머지 8.7~15.2초. **9/9 후보 TTL 30초 이내** |
| 비용 | 실제 9봉 0.568 USD(입력 241,945·출력 8,454 토큰), 봉당 0.055~0.108 USD. 합성 포함 1차 실행 0.733 USD, 합성 재실행 0.224 USD |
| 인용 정확성 | 실제 9봉의 Stage B 인용 14건·Stage A 사실 3건 모두 원문 오프셋 일치 검증 통과. 1차 합성 S1에서 실제 기사 인용이 1글자 어긋나 코드 검증기가 거부(fail-closed) |
| 합성 체제 | S2 이미 알려진 공시 → FOLLOW_QUANT ✔, S3 필수 공시 미확보 → PENDING(모델 호출 0) ✔, S4 수집기 지연 → SYSTEM_UNAVAILABLE(모델 호출 0) ✔, S1 새 구조적 공시 → 모델이 `synthetic=true`를 이유로 WEAK 판정 → FOLLOW_QUANT(**VETO 분기는 실제 모델로 미검증**) |
| 최종 | Quant-only와 Quant + Claude 모두 주문 0건. 차이는 결과가 아니라 **검증된 인용·명시된 미지수가 붙은 위험 서술**뿐 |

## 2. 자료와 복원 방법

원장 폴더의 `events.jsonl`, `observations.jsonl`, `warmup_history.jsonl`, `runtime_config.json`, `llm_audit/source_collection/journal/*.jsonl`만 읽었다.
실행 중인 프로세스의 `domestic_demo_execution.lock`·`domestic_demo_execution_state.jsonl`·SQLite 색인은 열지 않았고, 테스트가 원장 폴더의
파일 해시가 실행 전후 같음을 확인한다.

1. **사건 복원**: `status=blocked`, `reason ∈ {executable_signal_not_valid, cost_exceeds_opportunity}`, `metrics.z_score`가 있는 봉 사건 9건.
2. **사례 묶음**: 엔진의 재준비 규칙을 그대로 적용했다. 같은 부호의 연속 사건은 한 사례이고, 중간 봉에서 |Z| ≤ `rearm_z`(1.0)이 되거나
   부호가 바뀌거나 봉 사건 간격이 300초를 넘으면 닫는다. C1은 13:08:06 봉, C2는 13:24:07 봉에서 |Z| ≤ 1.0으로 닫혔다.
3. **후보 복원**: 과거 초기 자료 209봉을 같은 `seed_history`로 적재한 뒤 관측 34,000여 행을 새 분봉은 `update`, 같은 분봉은 `refresh_quotes`로
   재입력했다. 차단 직전의 후보(사이징 17:1, 고정 스프레드, 레그, 위험 계획, 호가 스냅샷)를 엔진 `_evaluate`와 같은 공식으로 만들고,
   엔진의 `_trade_evaluation`을 다시 호출해 원장의 `trade_check`(Z·왕복 비용·총이익·총명목·현금 스프레드)와 수치가 일치하는지 검사했다.
   후보 번호는 `shadow-` 접두사를 붙였다.
4. **시점 고정 증거**: 결정 시각 이전의 마지막 `w4_live_evidence_snapshot` asof(결정 12.5~61.8초 전)를 기준으로,
   `max(published_at, first_seen_at) ≤ asof`인 문서의 사건별 최신 판을 골랐다. `knowledge_cutoff`는 라이브 제공자와 같은
   `min(모델 기준시각 11:30 KST, asof)`다. 복원한 문서 ID 집합은 당시 수집기가 보고한 ID와 9/9 일치한다.
5. **검토기**: 라이브 `MarketGroundedValidator`와 같은 구성요소(시장 카드, 시점 고정 패킷, `EventAnalyst` Stage A, `reversion_validator`
   Stage B 프롬프트·스키마, `decide()` 정책, `FinalDecisionAdapter.to_native`)를 썼다. 가상 시계는 사건 시각에서 시작해 실제 경과만큼 진행하므로
   TTL 판정은 실제 지연을 반영한다. 단계별 한도는 라이브 `ConfiguredProvider`와 같은 35초다.

**의도된 차이 하나**: 라이브에서는 현금 스프레드 가드가 실패하면 모델을 부르지 않는다. 9봉 모두 그 전 단계인 네이티브 게이트에서 끝났으므로
라이브 경로를 그대로 재생하면 관찰할 것이 없다. 그림자 검토는 가드 결과를 `quant_guard`에 기록만 하고(9/9 `NATIVE_EXECUTABLE_SIGNAL_NOT_VALID`
또는 `NATIVE_COST_EXCEEDS_OPPORTUNITY`) Stage A·B와 정책을 끝까지 실행했다.

## 3. 구조도

[architecture.svg](architecture.svg)는 원장이 기록한 실제 흐름(시세 → 분봉 → Z → 게이트 → 후보 → 증거 스냅샷 → Stage A/B → 정책 → 실행기)과
그림자 경로가 갈라지는 지점을 그린 것이다. 요약:

```mermaid
flowchart LR
  Q[① NH DEMO 웹소켓 KA/KB] --> B[② 1분봉 확정 · 호가 refresh]
  B --> Z[③ Z-score 일봉 β 1.175 · 60봉 μσ]
  Z --> G{"④ 네이티브 게이트<br/>abs Z ≥ 2 · 호가 ≤ 5s · 정수 헤지<br/>실행 호가 Z ≥ 2 · 총이익 > 비용 × 1.5"}
  G -- 통과 0건 --> C[⑤ 후보 TTL 30s]
  C --> E[⑥ 증거 스냅샷 ≤120s]
  E --> R[⑦ 현금 스프레드 가드]
  R --> A[⑧ Stage A 사건 분석 H1/H2/H3]
  A --> V[⑨ Stage B 후보 검토 conflict]
  V --> P[⑩ decide: FOLLOW/VETO/PENDING]
  P --> N[⑪ 어댑터 · accept_decision 재검사]
  N --> X[⑫ TradeCoordinator · PairExecutor · DemoPairBroker]
  G -- blocked 9봉 --> L[(events.jsonl)]
  L -.-> S1[Ⓐ 원장 복원 · 2 사례] -.-> S2[Ⓑ 엔진 재생 · 후보 복원] -.-> S3[Ⓒ 시점 고정 증거] -.-> S4[Ⓓ ShadowReviewer<br/>⑦ 기록만 · ⑧⑨⑩ 동일 실행] -.-> S5[(shadow_cases.jsonl<br/>orders_sent=0)]
```

## 4. 사건별 비교표

전체 표는 [comparison_table.md](comparison_table.md), 원 기록은 [shadow_cases.jsonl](shadow_cases.jsonl)(사건별 가설·인용·토큰·지연 포함),
사례 묶음은 [cases.json](cases.json), 실행 요약은 [summary.json](summary.json)이다. 합성 시나리오 재실행은 [synthetic_v2/](synthetic_v2/)에 있다.

| 사례 | 시각 | Z(모델 β·종가) | Z(유효 β·호가 mid) | 퀀트 게이트 | 총이익/비용(원) | Claude 반대 근거 | 정책 → 매핑 | 전체 지연(s) | 비용(USD) |
| --- | --- | ---: | ---: | --- | --- | --- | --- | ---: | ---: |
| C1 | 13:04:19 | −2.47 | −2.23 | 비용 | 69,417 / 266,151 | NONE | FOLLOW_QUANT → ENTER | 19.0 | 0.108 |
| C1 | 13:05:25 | −2.80 | −1.51 | 실행 Z | – | NONE | FOLLOW_QUANT → ENTER | 14.7 | 0.055 |
| C2 | 13:11:11 | −2.53 | −1.44 | 실행 Z | – | NONE | FOLLOW_QUANT → ENTER | 9.3 | 0.058 |
| C2 | 13:13:06 | −3.01 | −2.18 | 비용 | 84,404 / 267,119 | NONE | FOLLOW_QUANT → ENTER | 9.2 | 0.058 |
| C2 | 13:15:11 | −2.11 | −1.26 | 실행 Z | – | NONE | FOLLOW_QUANT → ENTER | 15.2 | 0.057 |
| C2 | 13:16:09 | −2.65 | −1.58 | 실행 Z | – | NONE | FOLLOW_QUANT → ENTER | 9.0 | 0.058 |
| C2 | 13:17:09 | −2.79 | −2.32 | 비용 | 106,441 / 266,103 | NONE | FOLLOW_QUANT → ENTER | 9.0 | 0.058 |
| C2 | 13:18:10 | −2.17 | −1.48 | 실행 Z | – | NONE | FOLLOW_QUANT → ENTER | 8.7 | 0.058 |
| C2 | 13:20:05 | −2.37 | −1.99 | 실행 Z | – | NONE | FOLLOW_QUANT → ENTER | 8.7 | 0.058 |

모든 행에서 Quant-only 결과는 "차단·주문 0건"이고, Quant + Claude 그림자 결과도 ENTER 매핑 뒤 `accept_decision`의 동일 거래 검사에서
같은 사유로 차단되므로 "주문 0건"이다. 게이트 자체의 분해(마지막 체결이 bid에 찍힌 −0.5틱 효과, 266k원 = 호가차 87k + 1틱 슬리피지 172k +
수수료 7k, DEMO 실측 수수료 7,123원)는 [게이트 분해 보고서](../gate_analysis_20261111/README.md)를 본다.

## 5. 대표 사례 3건

### 사례 1 — C1 13:04:19, 비용 게이트 차단 (Stage A 신규 호출 포함, 전체 19.0초)

- 퀀트: 모델 Z −2.47, 실행 Z −2.23(진입 구간 유지), 목표 도달 시 총이익 69,417원 < 왕복 비용 266,151원 × 1.5 → 차단.
- Stage A(10.3초, 20k 토큰): 문서 4건을 "반복된 비재무 뉴스룸 자료(C랩 데모데이·현대차그룹 행사·갤러리 동기화)"로 분류, 사실 3건을 원문 인용으로 고정,
  H1·H2·H3 모두 NOT_ESTABLISHED. H2 반대 근거로 4건 ID를 지목했다. 미지수로 "실적·가이던스 없음, 가격·거래량·베타 이력 미제공"을 명시.
- Stage B(8.6초): 반대 근거 NONE. 되돌림 쪽 서술은 "−2.2~−2.5σ 괴리는 일시 압력일 수 있음(가설)"에 그치고, 지속 쪽 서술이 위험 정보를 담았다:
  5분·15분 유효 β Z 변화 −1.05·−3.13(확대 중), 유효 β 1.20 vs 모델 β 1.18(헤지 오차 ~2.3%), 종가 Z −2.47 vs 호가 Z −2.23(실행 우위가 더 작음),
  과거 되돌림 통계 UNESTIMABLE, **"그림자 기록에도 비용이 기회를 초과한다고 적혀 있다"**. 이 숫자들은 모두 시장 카드·후보 입력과 일치한다.
- 정책: 새 검증 문서가 없으므로 FOLLOW_QUANT → ENTER 매핑. 어댑터 통과(TTL 잔여 11초). 그러나 퀀트 가드 `NATIVE_COST_EXCEEDS_OPPORTUNITY`.

### 사례 2 — C1 13:05:25, 실행 호가 Z 차단 (Stage A 캐시, 14.7초)

- 퀀트: 모델 Z −2.80이지만 호가 mid 기준 실행 Z −1.51로 진입 구간 밖. 게이트 분해 보고서가 밝힌 bid-ask bounce 사례.
- Stage B: 첫 문장에서 **"모델 β 종가 Z −2.80과 유효 β 호가 Z −1.51은 별개의 척도"**라고 분리했고, 15분 Z 변화 −3.2의 확대 형태를
  "지속적 재평가 또는 헤지 β 이동의 가설"로만 두었다. 사건 지평은 설정하지 않았다("문서 중 이 구간에 해당하는 회사 사건 없음").
- 정책: FOLLOW_QUANT. 인용 0건(문서를 근거로 쓸 이유가 없다고 판단). 퀀트 가드 `NATIVE_EXECUTABLE_SIGNAL_NOT_VALID`.

### 사례 3 — C2 13:13:06, 최대 |Z| 3.01, 비용 게이트 차단 (합성 시나리오의 바탕)

- 퀀트: 모델 Z −3.01, 실행 Z −2.18, 총이익 84,404원 vs 비용 267,119원.
- Stage B(9.2초): C랩 데모데이·삼성-현대차그룹 기사 2건을 정확 인용하며 "반복된 비계량 자료, 회사 재평가를 보여주지 않음"으로 기각.
  "장기 β 변화 가능성(유효 1.20 vs 모델 1.18)"과 "5·15분 확대"를 지속 가설로, "일시 압력 또는 β 인공물"을 되돌림 가설로 병기.
  지평 13:13~13:43(보유 1800초, 15:30 청산 전).
- 정책: FOLLOW_QUANT. 퀀트 가드 `NATIVE_COST_EXCEEDS_OPPORTUNITY`.

## 6. 세 체제 비교 (실제 + 합성)

합성 시나리오는 사례 3의 실제 시장 맥락 위에 증거만 바꿨고, 모든 기록에 `synthetic: true`·`mode: MOCK`·`candidate_id: shadow-synthetic-…`로 표시된다.
합성 문서의 `synthetic` 필드도 모델에 그대로 보인다(감사 기록에 거짓 필드를 넣지 않기 위함).

| 체제 | 시나리오 | 증거 | Stage A | Stage B | 정책 → 매핑 | 모델 호출 | 기대 | 판정 |
| --- | --- | --- | --- | --- | --- | ---: | --- | --- |
| 정상 괴리 | 실제 9봉 | 반복 문서 4건 | 3×NOT_ESTABLISHED | NONE | FOLLOW_QUANT → ENTER | 10 | FOLLOW_QUANT | ✔ |
| 구조적 사건 | S1 새 공시(1차, 본문에 "합성" 명시) | 기준시각 이후 합성 공시 + 4건 | 완료했지만 실제 기사 인용 오프셋 1글자 오류 → 검증기 거부 | 미호출 | SYSTEM_UNAVAILABLE | 1 | VETO | ✘ fail-closed |
| 구조적 사건 | S1 새 공시(재실행, 본문은 공시체) | 동일 | H2 **SUPPORTED**(합성 문서) | **WEAK**·material·direct 아님·DOWN | FOLLOW_QUANT → ENTER | 2 | VETO | ✘ 미검증 |
| 구조적 사건 | S2 같은 공시가 기준시각 이전 공개 | 합성 공시(REPEATED) + 4건 | H2 NOT_ESTABLISHED | WEAK·REPEATED | FOLLOW_QUANT → ENTER | 2 | FOLLOW_QUANT | ✔ |
| 증거 부족 | S3 필수 공시 공개 기록만 있고 원문 미확보 | RELEASED_MISSING | 미호출 | 미호출 | PENDING → WAIT | 0 | PENDING | ✔ |
| 증거 부족 | S4 수집기 스냅샷 180초 지연 | 신선도 초과 | 미호출 | 미호출 | SYSTEM_UNAVAILABLE(검토 불가) | 0 | SYSTEM_UNAVAILABLE | ✔ |

S1 재실행에서 모델은 합성 공시를 "새 회사 고유 정보, 지속적 재평가를 정당화할 수 있음"(H2 SUPPORTED)으로 읽고 방향 효과 DOWN·material을 표시했지만,
`synthetic=true`인 문서의 **진위와 시장 영향을 검증할 수 없다**는 이유로 conflict를 WEAK로 두고 direct_conflict를 거부했다. 정책은 STRONG·material·direct·
방향 일치·지평 내·검증된 새 문서가 모두 있어야 VETO이므로 FOLLOW_QUANT가 됐다. 즉 **실제 모델로는 VETO 분기를 한 번도 통과시키지 못했다.**
FOLLOW_QUANT/VETO/PENDING 매핑 자체는 고정 응답(STRONG) 제공자로 `tests/test_llm_shadow_eval.py`에서 S1→VETO→REJECT, S2→FOLLOW_QUANT,
S3→PENDING→WAIT, S4→SYSTEM_UNAVAILABLE을 검증했고, 기존 `test_claude_pipeline.py`의 검증된 새 기사 거부 시험도 같은 정책을 지난다.

## 7. LLM은 어떤 상황에서 위험 정보를 더하는가

실측에서 확인된 것(실제 9봉, 입력과 대조해 사실인 서술만):

1. **두 Z의 분리**: 9봉 중 7봉에서 모델 β 종가 Z와 유효 β 호가 Z를 숫자로 병기하고 "실행 우위가 더 작다/별개 척도"라고 적었다. 게이트가 차단한 이유를
   사람이 읽을 수 있는 문장으로 설명한 셈이다.
2. **β 추정의 약점**: "일봉 20개 표본, 달력 연속성 미검증, 체제 상태 UNKNOWN, 유효 β 1.20 vs 모델 β 1.18(헤지 오차 ~2.3%)"를 반복해 지적했다.
   시장 카드의 `model_calibration`·`unknowns`를 그대로 옮긴 것이지만, 후보마다 자동으로 붙는 경고다.
3. **괴리의 방향성**: 5분·15분 Z 변화로 "확대 중(WIDENING)"을 식별하고 "압력이 소진되지 않았을 수 있음"을 지속 가설로 명시했다.
4. **문서의 재무적 무관성**: 4건을 "실적·가이던스·수주 수치 없음, 반복 공개"로 일관되게 분류했고 인용은 모두 원문 일치 검증을 통과했다.
5. **비용 인식**: 비용 차단 3봉에서 "비용이 조건부 목표 이익을 초과"를 스스로 언급했다(후보의 `trade_estimate`를 읽음).

실측에서 확인되지 않은 것: 모델이 **퀀트와 다른 결론**을 낸 경우는 0건이다. 합성 구조적 공시에도 "검증 불가"로 물러섰다. 따라서 현재 설계에서 LLM의
기여는 "거부"가 아니라 **"거부하지 않는 이유와 남은 위험을 인용 가능한 형태로 기록"**하는 데 있다.

## 8. Quant-only와 무엇이 다른가

| 관점 | Quant-only | Quant + Claude(그림자) |
| --- | --- | --- |
| 결정 | 게이트 사유 코드 1개(`executable_signal_not_valid` 등) | 같은 사유 + 정책 코드 + 되돌림/지속 양쪽 가설 서술 + 미지수 목록 |
| 근거 | 수치만 | 수치 + 문서 인용(ID·발행시각·오프셋 검증) + 신규성(NEW/REPEATED) |
| 거부 능력 | 비용·신호 게이트 | 추가로 "검증된 새 회사 문서가 방향에 반할 때"만 VETO. 11/11에는 그런 문서가 없어 거부 0건 |
| 지연 | 봉 확정 후 즉시 | +9~19초(Stage A 캐시 시 ~9초). 전부 TTL 30초 이내였지만 여유는 11~21초 |
| 비용 | 0 | 봉당 0.055~0.108 USD(입력 24~46k 토큰) |
| 실패 양상 | 없음 | 인용 1글자 오류·스냅샷 지연·필수 공시 미확보는 모두 **주문 없음** 쪽으로 닫힘 |
| 주문 결과(11/11) | 0건 | 0건(동일) |

## 9. 미검증·한계

- **VETO 분기**: 실제 모델로는 한 번도 통과하지 않았다. 합성 문서에 `synthetic=true`가 보이는 한 모델은 STRONG을 내지 않았고, 거짓 필드로 시험하지 않았다.
  실제 새 공시(DART 등)가 수집원에 들어온 날의 재평가가 필요하다.
- **수집원 범위**: 삼성 뉴스룸 RSS 한 곳이다. 11/11 13:04~13:20 사이 공개된 새 문서는 0건이었고, 이 범위 밖의 뉴스·공시는 평가에 없다.
- **Stage A의 정보량**: 방향·가격을 숨긴 설계라 H1(일시 압력)·H3(β 불안정)은 "자료 없음"으로 항상 NOT_ESTABLISHED였다. 실제 위험 서술은 Stage B에서 나왔다.
- **성과**: 거래가 없었으므로 손익·수렴 여부·LLM의 가치는 측정되지 않았다. 9봉은 Quant-only와 Quant + Claude 모두 주문 0건이다.
- **지연의 일반화**: 13회 호출의 네트워크 조건에서의 수치다. Stage A가 캐시되지 않는 첫 후보는 19~24초로 TTL 여유가 6~11초뿐이었다.
- **합성 시나리오 1차의 실패**: 본문에 "합성"을 적어 모델이 스스로 기각했고, 별도로 실제 기사 인용 오프셋 오류로 검증기가 전체 메모를 거부했다.
  재실행은 본문만 공시체로 바꾼 것이며 두 결과를 모두 보존했다(`shadow_cases.jsonl`의 S1, `synthetic_v2/`의 S1).
- **복원의 한계**: 후보 복원은 원장 수치 일치로 검증했지만, 라이브였다면 존재했을 결정 시각의 호가 갱신·계좌 상태는 재현하지 않았다.

## 10. 재현

```powershell
python -X utf8 'week04/Opportunity Engine/run.py' shadow-llm --run-dir '<approved_pipeline_demo_20261111_strategy>' --env-file 'week04/.env' --output '<새 폴더>' --report-dir 'week04/reports/llm_shadow_<날짜>'
python -X utf8 'week04/Opportunity Engine/run.py' shadow-llm --run-dir '<동일>' --env-file 'week04/.env' --events none --synthetic all --output '<새 폴더>'   # 합성 시나리오만
python -X utf8 'week04/Opportunity Engine/run.py' shadow-llm --run-dir '<동일>' --mock   # 네트워크 없이 복원·연결 검사
python -X utf8 -m pytest -q 'week04/Opportunity Engine/tests/test_llm_shadow_eval.py'
```

1차 실행 `results/llm_shadow_20261111_sonnet55`(실제 9봉 + 합성 4건, Sonnet 5.5 `claude-sonnet-5-5`, 단계 한도 35초), 재실행
`results/llm_shadow_20261111_sonnet55_synthetic_v2`(합성만). 모델 입력·응답 원문이 담긴 `llm_audit/` 원장은 결과 폴더에만 두고 이 보고서 폴더로
복사하지 않았다. 환경 파일 값은 어디에도 기록하지 않는다. 원장 폴더·실행 중 프로세스의 변경은 없다.
