# PECO 관계 사전 Semantic Screening — 2026-11-03

## 판정

**구현·로컬 모델 검증 PASS / 전체 연구 성과 PARTIAL / 자동 모의주문 BLOCKED.**
실제 NH 인증·주문을 하지 않았다. 연구 구현을 거래 수익성이나 실제 MCL 체결 검증으로 표시하지 않는다.

기존 작업 기준은 `feat/week03-bluesky-latency-probe`의 `fcc3336`이다.
`run.py`, 기존 `local_client.py`, `local_cache.py`, 2주차 실행기·테스트는 이 기준 대비 동일하다.
공개 전 기존 미공개 로그의 PC 경로를 익명화하고, 원본 커밋·파일은 로컬에 보존했다.
원격에 전송할 기반 스냅샷은 `5e9aa07`이며 기존 원격 `08ecbc3` 위에 만들었다.
다른 로컬 브랜치·팀원 이력을 재작성하지 않았다. 상세 provenance는
[PUBLICATION_BASELINE.json](../../docs/PUBLICATION_BASELINE.json)에 있다.

## 방법론

[Kim et al., ACL 2026](https://aclanthology.org/2026.acl-industry.68/) 및
[arXiv v2](https://arxiv.org/html/2602.07048v2)를 읽고 의미 심사 단계만 응용했다.
원 논문은 여러 예측시장 간 통계적 관계를 먼저 선별한다. PECO는 하나의 사전 선언된 Senate→MCL
관계를 대상으로 H+와 H− 제안 방향을 비교한다. 두 가설 입력 모두 H0도 검토한다.
Granger 후보 발견, 원 논문의 모델·보유기간·성과를 재현한 것은 아니다.

공식 [Gamma 시장 562793](https://gamma-api.polymarket.com/markets/562793)의 질문·판정 규칙·민주당 Yes
토큰을 **09:16:38.756864 UTC / 18:16:38.756864 KST**에 읽어 정의 스냅샷으로 보존했다.
전체 resolution criteria를 생략하지 않고 사용했다. 원천 확률 호가 신선도를 확인한 것은 아니다.
보유기간은 현재 S1 parser에서 읽은 60분이다. 다른 S1 manifest의 horizon도 prepare 옵션으로 지정할 수 있다.
시장 정의·일반적 경제적 설명·H+/H−/H0만 입력했다. 현재 확률이나 과거/미래 손익, 뉴스 검색은 입력하지 않았다.

## 실제 모델 결과

| 항목 | 실측 |
|---|---|
| 모델 | `qwen3:8b-q4_K_M`, Q4_K_M |
| digest | `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41` |
| 런타임 | 로컬 Ollama 0.40.13, literal loopback |
| 정책 | PECO-relationship-screening-v2, temperature 0, seed 7, think false |
| 유효 반복 추론 | H+ 3회 + H− 3회 = 6회, 캐시 hit 0 |
| JSON/정책 검증 | 6/6 PASS |
| H+ 방향 제안 | POSITIVE → 평가 AMBIGUOUS, 최종 ABSTAIN 3/3 |
| H− 방향 제안 | NEGATIVE → 평가 NEGATIVE, 최종 ABSTAIN 3/3 |
| 가설 평가 | 모든 요청에서 H+ UNSUPPORTED / H− UNSUPPORTED / H0 NOT_REJECTED |
| horizon 평가 | INCOMPATIBLE 6/6 — 모델 의견이며 실증적 판정이 아님 |
| 관계별 결정·방향·horizon 일치 | 각각 3/3, pairwise agreement 1.0 |
| 지연 | 평균 2.596초, 최소 2.515초, 최대 2.734초 |
| 토큰 | 입력 합계 6,612 / 출력 합계 1,716 |
| 외부 API 요금 | $0, 전력·하드웨어 비용 제외 |
| 적용 시작 | 09:34:23.318343 UTC / 18:34:23.318343 KST |

같은 입력과 seed의 세 HTTP 요청이며 독립된 무작위 표본은 아니다. 반복 일치는 판단의 정확성이나
수익성을 입증하지 않는다. H− 응답의 enum은 NEGATIVE지만 설명에서는 ambiguous라고 표현했다.
최종 ABSTAIN을 그대로 유지했으며 모델의 문장·방향 일관성과 경제적 분석의 깊이는 추가 검토가 필요하다.
모델이 직접적 연결을 찾지 못했다는 것은 관계의 부재를 입증한 결과도 아니다.

첫 v1 6회는 JSON model 필드에 잘못된 문자열을 반환해 **모두 identity 검증 실패**였다.
`technical_v1/`에 원문·실패 판단·설정을 보존했다. v2는 schema model const만 추가해 기술적 오류를 고쳤다.
prompt_version은 새 버전으로 올렸지만 경제적 판단 문구·정책은 동일하다. 실패를 성공으로 덮어쓰거나
유리한 경제적 답변을 고르지 않았다. 이번 작업의 총 실제 모델 요청은 실패 포함 **12회**다.

frozen 파일 재실행은 추가 호출 **0회**였다. 이번 작업에서 시작한 관리 대상 서버를 종료한 뒤에도
같은 frozen 판단의 재사용·비교와 전체 3주차 회귀가 동작했다. 기존 수집 프로세스는 중지하지 않았다.

## S1/S2 연결 결과

실제 저장 기록 `single_run_20261103_101717_b3e41d`의 짧은 collect 구간을 읽었다.
이 표본은 후보 0, 주문 0, 체결 0이며 **S1/S2 손익은 NOT ESTIMABLE**이다.
이는 오늘 모든 세션의 거래 건수에 대한 주장이 아니다. 이 구간은 과거 기본 한도가 0이었던 수집 기록으로,
실제 모의 주문을 수행하지 않았다. 현재 S1의 기본 한도는 2회/$50이며 기존 기록을 소급 변경하지 않았다.

| 합성 Mock 시나리오 | S1 순손익 | S2 가상 순손익 | 검증 |
|---|---:|---:|---|
| ALLOW | −$22 | −$23 | 신호 후 ask 100.01 진입, 손절 확인 후 다음 bid 99.80 청산, 양방향 수수료 $2 |
| VETO | −$22 | $0 | 차단 손실 $22 |
| ABSTAIN | −$22 | $0 | 보류 손실 $22 |
| MISSED_PROFIT | +$18 | $0 | 놓친 이익 $18 |
| POSTHOC | −$22 | NOT ESTIMABLE | 거래 뒤 판단을 소급 적용하지 않음 |

이 5건은 모두 **SYNTHETIC / MOCK**이며 실제 Qwen의 관계 판단이나 NH 체결 성과가 아니다.
호가·가상 체결·실제 비용 검증 열을 구분했다. 추가 슬리피지 0 가정, 실제 시장의 체결 가능성 및
S1 기준 재설정 경로에 조건부라는 한계가 있다. 모델이 ABSTAIN한 하나의 관계를 쓰면 S2가 모든
동일 관계 거래를 보류할 수 있다. 거래별 좋은 후보를 선별했다는 결론은 낼 수 없다.

## 안전성·회귀

Gamma의 최근 수신시각은 원천 가격 갱신시각이 아니다. 기존 `source_price_freshness_verified`
Gate와 `POLITICAL_SOURCE_PRICE_FRESHNESS_UNVERIFIED` 차단을 유지했다. 기본 2회/$50과 기존
청산·복구를 바꾸지 않았다. 명시적 0 해제 옵션은 기존 동작으로 남아 있으므로 운영 시 사용하지 않는다.
이번 작업은 NH 종목·세션·필드를 새로 조회하지 않았으며 실제 MCL 모의 체결은 미검증이다.

실제 실행한 테스트:

```powershell
python -m pytest week03/tests/test_semantic_screening.py -q --basetemp=week03/runtime/semantic_test_v2
python -m pytest week03/test week03/tests -q --basetemp=week03/runtime/semantic_week03_final --junitxml=week03/runtime/semantic_week03_final.xml
python -m pytest -q --basetemp=week03/runtime/semantic_full_tests --junitxml=week03/runtime/semantic_full_tests.xml
# fcc3336의 week02/run.py 및 두 지원 테스트를 runtime에 복사한 별도 기준 재현:
python -m pytest week03/runtime/semantic_baseline/week02/tests/test_token_lifetime.py -q --basetemp=week03/runtime/semantic_baseline_temp
```

| 범위 | PASS | FAIL | SKIP | 보조 subtest |
|---|---:|---:|---:|---:|
| 신규 Semantic Screening | 44 | 0 | 0 | 0 |
| 전체 3주차 | 648 | 0 | 0 | 49 PASS |
| 전체 저장소 | 847 | 3 | 1 | 154 PASS |
| 기준 커밋 2주차 문제 3건 | 0 | 3 | 0 | 0 |

3개 실패 모두 `week02/tests/test_token_lifetime.py`에 있다. 14:08:53 시작 시 15:33까지 5,047초
수명을 요구하지만 토큰은 14:22:07까지 794초만 남은 fixture다. `ensure_token`이 이른 준비 단계에서
실패해 기대한 history 읽기와 cutoff 갱신에 도달하지 못한다. 기준 사본과 현재 코드에서 동일하게
실패했고 관련 파일 hash도 동일하다. 신규 회귀 0건이지만 **전체 저장소 PASS로 보고하지 않는다**.
기준 사본은 테스트 후 `.snapshot` 확장자로 보존해 이후 pytest 중복 수집을 방지했다.

## 산출물·재현

- `relationship_candidates.json`: 공식 정의와 사전 가설 입력 및 작성시각.
- `semantic_judgments.jsonl`: 실제 원문·검증 결과·digest·시각·usage·지연.
- `screening_summary.json`: 변경 불가 사전 판단, 적용 시각, 합의 상태.
- `model_validation.json`: 실제 추론과 캐시/서버 종료 재사용 확인.
- `shadow_comparison.csv`, `observed_collect/`: 실제 짧은 collect 표본의 무거래 결과.
- `synthetic_mock/`: 합성 연결·손익·소급 차단 검증, 실제 결과와 분리.
- `validation_summary.json`, `*_tests.txt/xml`: 직접 실행한 테스트와 기준 비교.
- `technical_v1/`: 최초 기술적 실패와 당시 정책 보존.

정확한 실행·follow·기존 Ollama 시작/종료 명령은
[PECO_SEMANTIC_SCREENING.md](../../docs/PECO_SEMANTIC_SCREENING.md)에 있다.
장기 수집·예약 작업을 새로 설정한 것은 아니다. 11월 4~5일 결과를 생성하지 않았다.

다음 단계는 허용된 공식 경로의 원천 확률 시점 검증, MCL 계약·세션·계좌 사전점검,
별도 승인된 모의 체결 확인이다. 그 전에는 자동 신규 진입을 열지 않는다. 이후 발생한 후보만
고정된 판단과 매핑해 평가하며, 충분한 실제 거래가 없으면 성과 결론을 보류한다.
