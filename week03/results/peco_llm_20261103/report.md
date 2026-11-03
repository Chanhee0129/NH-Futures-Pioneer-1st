# PECO Local LLM Semantic Risk Manager — 2026-11-03 구현 검증

## 판정

**PARTIAL. 연구 구현·기존 3주차 회귀·실제 로컬 추론은 PASS. 실제 거래에서의 LLM 가치, 데이터 신선도, 수익성은 미검증이다.**

기준은 찬희 standalone `d7b98273c1215bcb5188a8dc2dd8201f53764046` 및 이를 포함한 기존 Shadow 통합 `08ecbc327b480e09fe1261cdeb2386e46383f7c2`다. 로컬 브랜치는 `feat/week03-peco-llm-shadow`다. 원격 Push/PR은 하지 않는다. 기존 미커밋 `probability_audit_20261103` 폴더는 보존한다.

## 구현

`run.py`의 기존 Journal을 독립 Worker가 읽는다. 거래 후보별 E1(시장 정의)·E2(시점 검증 근거)를 평가하고 ALLOW/VETO/ABSTAIN을 기록한다. 실제 거래 프로세스가 Worker나 판단 파일을 읽지 않으며, 주문·청산·복구 코드 수정은 없다. 모델·프롬프트·입력·근거·캐시·완료 시각·오류를 보존한다.

기존 `local_client.py`를 그대로 재사용한다. `local_cache.py`에는 B4 기본 동작을 유지하는 선택적 정책 함수 주입만 추가했다. B4 모델/프롬프트/스키마/결과는 보존했다. `run.py` SHA256은 전후 동일하다: `000b32bdfb417a11d31dfd7188f72b3ceee3c1407898b97f4c4fb70e07842b5d`.

## 실제 로컬 모델

- Qwen `qwen3:8b-q4_K_M`, Q4_K_M, Ollama `0.40.13`
- digest: `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`
- temperature 0, seed 7, think false, num_ctx 8192, num_predict 768
- 실제 추론: 합성 LONG·SHORT × E1·E2 = **4건**. JSON/정책 검증 **4/4**, **ABSTAIN 4건**.
- 실제 지연: **5.781 / 1.672 / 1.500 / 1.734초**, 평균 약 **2.672초**. 작은 표본이며 지연 보장이 아니다.
- 별도 캐시 재사용: **4건**, 추가 추론 **0건**, 원래 완료시각과 해시 보존.
- 배경자료 3건을 이번 실제 확인 후 등록했다. 뉴스가 없는 상태에서 최신 정치 사건을 지어내지 않았다. H+ 및 60분 전달 근거 부족을 보류 사유로 기록했다.
- 실제 모델 서버는 작업에서 시작한 전용 PID를 확인해 종료했다. 모델 다운로드·학습·클라우드 호출·실제 NH 주문 없음.

여기의 실제는 **모델 호출이 실제라는 뜻**이다. 정치 확률 후보와 거래 경로는 명시적으로 SYNTHETIC이며 NH 체결 실적이 아니다. 네 번 모두 주문 시각 이후에 판단했다. 해당 판단을 사전 사용한 것으로 기록하지 않았다.

## 비교 결과와 한계

| 자료 | 후보 | 판단 | 주문/성과 해석 |
|---|---:|---:|---|
| 저장된 실제 collect 기록 | 0 | 0 | NH 주문·체결 0, 실제 효과 NOT_ESTIMABLE |
| 합성 + Mock | 4 | 4 | ALLOW/VETO/ABSTAIN·이익 차단 사례 검증 |
| 합성 + 실제 Qwen | 2 | 4(E1/E2) | 모두 ABSTAIN. 실제 시장 성과 없음 |

Mock 합성 손실 거래 VETO의 손실 귀속은 22 USD, 이익 거래 VETO의 놓친 수익은 18 USD다. ALLOW 예제는 실제 판단 완료 이후의 다음 호가로 진입하고 이후 가격 차이를 반영해 -29 USD의 가상 순손익을 계산했다. 이는 계산·연결 검증이며 전략 수익성 증거가 아니다.

`matched_*`는 늦은 평가를 포함한 사후 기술통계, `timely_*`는 S1 주문 전에 사용 가능했던 평가만 포함한다. 실제 Qwen 사례의 timely 손실 회피는 0이다. S2는 완료/사용 시각 이후 호가로만 평가하며 실제 NH 체결과 구분한다. S1 후보·기준확률 경로에 조건부인 평가로, 독립적인 기준확률 재설정 전략 전체를 재현하지 않는다. 표본 부족으로 정확도·통계 유의성·독립 반복 추론 일관성을 주장하지 않는다.

## 테스트

실행 명령:

```powershell
D:\python310\python.exe -m pytest week02/tests week03/tests week03/test -q --basetemp=week03/runtime/peco_local/pytest_release --junitxml=week03/results/peco_llm_20261103/release_tests.xml --tb=short
```

- **3주차: 535 PASS / 0 FAIL / 0 SKIP** — 새 PECO 56개, 기존 B4 Local 31개 포함.
- 전체: **734 PASS / 3 FAIL / 1 SKIP**, 추가 subtests 154 PASS.
- 실패: 기존 `week02/tests/test_token_lifetime.py`의 만료 갱신 응답·짧은 토큰 갱신·청산까지 유효기간 사전검증 3건. 2주차 코드는 변경하지 않았다.
- 개발 초기 임시 경로의 부모 폴더 미생성 오류와 새 테스트 helper의 반환값 개수 오류를 해결한 후 위 결과를 얻었다. 이전 PASS 수를 복사하지 않았다.
- 실제 모델 검증 뒤 서버 없이 저장된 후보 `--once`/종료된 source의 `--follow`와 보고서 CLI도 실행했다. 실행 중 수집/거래 Worker나 미래 예약 작업을 남겨 두지 않았다.

## 미해결 안전성

**CF-01:** 기존 S1은 `source_price_freshness_verified=False` 자체로 demo 주문을 차단하지 않는다. Gamma 수신 시각과 원천 가격 갱신 시각은 다르다. S1의 토큰 ID 고정 게이트도 없으며 Worker의 토큰 검증은 주문 권한이 없어 이를 보완하지 못한다.

**SF-02:** 기존 `--max-entries 0`, `--daily-loss-usd 0` 기본값은 제한 해제다. 이번 LLM 통합에서 주문 정책을 바꾸지 않았으며 실제 주문은 별도 데이터 검증·승인이 필요하다.

기존 CLOB 451, 원천 가격 신선도 미검증, 야간 관측 공백도 그대로다. LLM은 이 문제를 해결하지 않는다.

## 파일 및 재현

- `run_manifest.json`, `validation_summary.json`: 범위·Git 기준·모델·검증 집계
- `release_tests.xml`, `release_tests.txt`: 실제 전체 테스트 출력
- `synthetic_mock/`: 합성 Mock 네 사례, 입력·판단·가상 비교·블라인드 검토
- `real_local_on_synthetic/`: 합성 LONG/SHORT에 대한 실제 Qwen E1/E2 결과, 원본 응답, 토큰·지연, 캐시 재사용 기록
- `observed_collect/`: 실제 저장 collect 로그 후보 0건의 독립 Worker 출력
- 각 실행 폴더: `political_candidates.jsonl`, `llm_judgments.jsonl`, `evidence_audit.json`, `shadow_comparison.csv`, `human_review.csv`, `run_manifest.json`, `validation_summary.json`, `worker_status.json`

정확한 실행 명령과 자료 해석: [운영 문서](../../docs/PECO_LLM_SHADOW.md). 실증 성과 개선 여부는 후속 실제 후보·주문·체결 표본으로 평가해야 한다.
