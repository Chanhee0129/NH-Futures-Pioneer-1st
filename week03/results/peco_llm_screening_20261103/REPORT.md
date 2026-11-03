# PECO Local LLM Risk Manager — 실제 구현·검증 결과

작성일: **2026-11-03 KST**. **전체 PARTIAL / LLM·Shadow 구현 PASS / AUTO_DEMO_READY BLOCKED**.
실제 NH 모의주문·취소 0건. 11월 4일 미래 실행을 완료하거나 예약한 것은 아니다.

## 기준과 변경

기준 브랜치 `feat/week03-semantic-screening`, 기준 SHA `236c5ac9cf1d00b9496a405461bfc61517e32590`.
원격 최신 standalone `d7b98273c1215bcb5188a8dc2dd8201f53764046`은 이 기준의 조상이며 새 커밋을 빠뜨리지 않았다.
신규 브랜치 `feat/week03-llm-risk-manager`. 원격 대상은 `Chanhee0129/NH-Futures-Pioneer-1st`다.

`run.py`는 **0바이트 변경**. 수정 전후 Windows SHA-256:
`69b7022984f57f43286a0086926f3bdd4ce493f917dce8fae0eb3b8f167a0ce5`.
LF 정규화 내용 해시는 `ac413ae7342f832f82ada03820550d1a430fae38fd54911b7a208cbf0541f973`.
원천 신선도 게이트, ±2%p, 청산 후 기준 재설정, MCLZ26 1계약, 손절/익절 20틱, 최대 60분,
기본 일일 2회/$50, 주문·청산·복구, collect/check/demo를 모두 보존했다. week02도 변경하지 않았다.

기존 `relationship_screening.py` / `semantic_screening.py`를 확장했다. 새로운 모델 클라이언트는 만들지 않았다.
새 방향별 설정·프롬프트와 20개 테스트를 추가했다. 기존 `LocalClient`, digest 검사, `LocalAnnotationStore`,
엄격한 JSON Schema, Journal 추출기와 `peco_shadow_report.simulate`를 재사용했다.
손익 비교는 실제 수수료가 검증된 경우 실측 순손익을 추정치보다 우선하도록 보정하고 회귀 테스트를 추가했다.
직전 읽기 전용 준비상태 감사와 29개 테스트도 별도 산출물로 보존했다.

## 논문 응용 범위

[Kim et al., ACL 2026](https://aclanthology.org/2026.acl-industry.68/)의 의미적 관계 선별 단계만 응용했다.
원 연구는 예측시장 사이의 통계적 후보를 사건 설명으로 평가한다. PECO는 Granger 기반 후보 발견을 재현하지 않고
사전 선언된 정치 가설과 기존 ±2%p S1 후보를 연결한다. 원 논문의 성과를 재현한 것이 아니다.

동일한 H+ 아래 두 충격을 따로 심사한다. H−는 경쟁 경로이며 SHORT 거래와 같은 뜻이 아니다.
각 입력은 실제 Polymarket 질문·판정 기준, MCL 정의, H+/H−/H0, 실제 S1 보유기간을 포함한다.
외부 뉴스, 미래 가격, 실제 거래 손익은 모델 입력에 없다. 최신 정책 사실 검증 및 모델 학습 cutoff는 미확인이다.

## 실제 Qwen 평가

- 모델: `qwen3:8b-q4_K_M`, Q4_K_M, Ollama **0.40.13**.
- digest: `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`.
- endpoint: literal loopback `http://127.0.0.1:11435`, temperature 0, seed 7, think=false.
- 프롬프트: `PECO-direction-screening-v1`; 정책 기본 disabled, 명시적으로 enable한 이번 평가만 추론.
- 실제 HTTP 추론 **2회**, 캐시 재사용을 독립 추론으로 세지 않음. JSON·모델·관계·horizon 검증 **2/2 유효**.

| 관계 | 판단 | 전달 방향 | H+ | H− | H0 | 60분 horizon | 요청 지연 |
|---|---|---|---|---|---|---|---|
| 확률 상승 → LONG | ABSTAIN | POSITIVE | POSSIBLE | POSSIBLE | NOT_REJECTED | INCOMPATIBLE | 6.953초 |
| 확률 하락 → SHORT | ABSTAIN | NEGATIVE | UNSUPPORTED | UNSUPPORTED | NOT_REJECTED | INCOMPATIBLE | 2.812초 |

평균 4.8825초이며 첫 요청에는 모델 로딩이 포함될 수 있다. 입력 1,174 tokens씩, 출력 281/282 tokens.
호출 요금 0은 로컬 API 사용료만 의미하며 전력·하드웨어 비용은 측정하지 않았다.
이번에는 방향별 한 번만 평가했으므로 **반복 판단 일관성은 NOT_MEASURED**다.

양쪽 모델 응답에서 economic_plausibility=UNCERTAIN이었다. 원문을 수정하지 않았다.
SHORT의 이유에는 “both paths possible”라는 정형 문구가 있지만 구조화 H+/H−는 UNSUPPORTED로 나오는 등
설명의 내부 모호함이 있다. JSON 검증 통과가 경제적 추론 품질 검증을 뜻하지 않는다. 안전한 최종 판단은 ABSTAIN으로
유지하며, 긍정 결론을 얻으려고 프롬프트나 결과를 수정하지 않았다. INCOMPATIBLE도 모델 의견이지 실증 결론은 아니다.

적용 시작 **2026-11-03 23:08:27.732684 KST / 14:08:27.732684 UTC**.
각 요청의 실제 시작·완료는 `llm_inference_log.jsonl`, prompt/schema/input hash와 digest는 frozen 결과에 보존했다.
서버를 종료한 다음 같은 `screen` 명령을 다시 실행해 **FROZEN_REUSED, 추가 호출 0회**를 확인했다.
현재 서버는 정지돼 있다. S1이나 기존 수집 프로세스는 중지·재시작하지 않았다.

## Journal → S2 검증

기존 실제 collect 기록 `single_run_20261103_101717_b3e41d`를 읽는 CLI를 --follow --max-seconds 2로 실행했다.
사전 평가/비교 프로그램은 NH 인증·주문·취소를 호출하지 않았다. 모델 서버 없이 결과 보고가 생성됐다.

- 실제 확인한 Journal 이벤트 5건, 정치 후보 0건, 주문 intent 0건, 체결 0건, 종료 거래 0건.
- 비교 가능한 실제 거래 **0건**. S1/S2 손익·차단 손실·놓친 이익 **NOT_ESTIMABLE**, null로 기록.
- 이것은 당일 계좌 전체 거래 내역이 아니라 **지정한 Journal의 범위**다. 실제 체결 증거를 생성하지 않았다.
- 기존 후보·주문보다 늦게 만든 판단을 사전 판단으로 적용하지 않는다. 조건이 맞지 않으면 POSTHOC_ONLY다.

합성 Mock 6개 시나리오는 `synthetic_mock/`에 별도 저장했다. LONG/SHORT 각 ALLOW·VETO·ABSTAIN을 테스트했다.
가상 S1 손실 $22를 VETO한 경우 차단 손실 $22, 가상 S1 이익 $18을 ABSTAIN한 경우 놓친 수익 $18이 계산됐다.
ALLOW라도 유효한 후속 호가가 없는 경우 NOT_ESTIMABLE을 반환했다. 호가가 있는 체결·비용 계산은 기존 회귀 테스트로 확인했다.
이 수치는 기능 검증용이며 실제 모델이나 NH 모의 성과가 아니다. `SYNTHETIC_FIXTURE`와 `COUNTERFACTUAL_LOCAL_SIMULATION`을 구분한다.

S2는 별도 S1 기준확률 재설정 경로를 만드는 독립 전략이 아니라, 실제 S1 후보 경로에 조건부인 비교다.
고정된 관계 판단은 모든 후보를 보류할 수 있다. 이것만으로 좋은 거래 선별·손실 감소·통계적 초과수익을 주장하지 않는다.

## 테스트

| 실행 범위 | PASS | FAIL | SKIP | 추가 subtests PASS |
|---|---:|---:|---:|---:|
| 전체 3주차 `week03/tests week03/test` | 697 | 0 | 0 | 49 |
| 전체 저장소 | 896 | 3 | 1 | 154 |
| 기준 236c5ac의 week02 토큰 테스트 사본 | 0 | 3 | 0 | 0 |

명령과 상세 식별자는 `validation_summary.json`에 있다. 전체 저장소를 PASS라고 표시하지 않는다.
기준 사본과 현재의 실패 테스트 이름·실패 형태가 일치하고 week02 diff가 0이다.
원인은 `execute_demo`의 토큰 확인이 전일 종가 조회 전에 청산+여유시간까지의 수명을 요구하는 반면,
테스트는 14:22 만료 토큰으로 초기 이력을 조회하고 진입 시점에 갱신할 수 있다고 기대하는 불일치다.
두 테스트는 history_reads 0 대 기대 1, 하나는 조기 authentication 실패 대 기대 성공이다. 이번 범위에서 고치지 않았다.

첫 신규 테스트 실행은 **63 PASS / 1 FAIL**(프롬프트 context budget 초과)이었다.
실제 모델 호출 전에 프롬프트를 기존 8192 한도 안으로 축약했고 이후 **64/64** 및 위 전체 테스트가 통과했다.
모델 데이터 정의를 자르거나 ALLOW 기준을 완화하지 않았다.
크로스 플랫폼 Git 줄바꿈을 코드 변경으로 오인하지 않도록 SHA 회귀 테스트는 LF 정규화 해시도 검사한다.

## 자동 모의거래 안전성

별도 직전 [읽기 전용 감사](../peco_readiness_20261103_2240/REPORT.md)에서 MCL 계약·세션·호가·양방향 주문 가능 수량,
보유·미체결 0을 22:39 KST에 확인했다. NH 모의시간 공식 FAQ는 07:00~23:59, MCL 현재 세션은 08:00~익일 07:00이다.
11월 4일 사용 전에는 현재 상태를 다시 확인해야 한다.

Gamma 77.5% 표시값은 원천 가격 시점 미검증이고, 22:42 KST 공개 Market WebSocket은 HTTP 451이었다.
접근 제한을 우회하거나 재시도하지 않았다. `source_price_freshness_verified` 자동 신규 진입 게이트는 그대로다.
일일 2회/$50 기본값도 유지된다. 실제 MCL 주문 접수·체결·왕복 PnL은 이번에 검증하지 않았다.
**LLM/Shadow PASS가 AUTO_DEMO_READY를 PASS로 바꾸지 않는다.**

## 파일과 실행

- `relationship_candidates.json`: 공개 시장 정의와 두 방향의 입력, 실제 60분 horizon 출처.
- `relationship_assessments.json`: canonical `screening_summary.json`의 동일 사본.
- `llm_inference_log.jsonl`: `semantic_judgments.jsonl`의 동일 사본, 실제 원문과 검증 결과 분리.
- `shadow_comparison.csv`: 실제 지정 Journal의 빈 비교표. 실증 손익을 발명하지 않았다.
- `observed_collect/`: 실제 Journal 비교 보고서.
- `synthetic_mock/`: Mock 합성 시나리오 결과, 실증과 합산 금지.
- `nov04_preview.json`: 실제 확인한 11월 4일 설정 미리보기. RUNNING 문자열은 설정 상태이지 실행/예약 증거가 아니다.
- `run_manifest.json`: 기준 SHA, 소스 해시, S1 전후 해시, 모델 설정·데이터 범위.
- `validation_summary.json`: 이번 실행 테스트·기존 실패 비교·모델·안전성 결과.

복사 가능한 실제 CLI는 [11월 4일 실행 가이드](../../docs/LLM_RISK_MANAGER.md)에 있다.
새 브랜치만 Push하며 main 병합·PR·강제 Push는 하지 않는다. 계좌 자격증명, 개인 경로, SQLite와 모델 가중치는
이번 신규 공개 산출물에 포함하지 않는다. 원본 개인 실행 로그와 JUnit hostname/절대경로는 ignored runtime에 남긴다.
