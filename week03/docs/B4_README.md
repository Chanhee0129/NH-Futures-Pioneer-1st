# B4 — LLM 의미 필터의 실제 데이터 관측 실험

로컬 Qwen 모델을 사용하는 추가 경로와 실제 비교 결과는
[B4_LOCAL_README.md](B4_LOCAL_README.md)를 참조한다.
이 문서의 기존 Codex 실행 기록과 정책은 보존한다.

## 목적과 완료 범위

B3를 유지하고 **B4 = B3 AND LLM 의미 필터 허용**으로 확장한다.
이번 단계는 실제 데이터 수집·실제 LLM 호출·판단 기록 및 감사 재생이다.
모의·실계좌 주문 모두 없는 `OBSERVE_ONLY` 경로이며 손익은 **N/A**다.
LLM의 ALLOW는 경제적 개연성만 의미한다. 선행 예측력·인과관계·거래 가능 수익을 뜻하지 않는다.

기존 `config/strategy.yaml`, B0~B3 신호·위험·체결 코드는 변경하지 않았다.
B3 config hash는 `51c3a9ae9383a3596115c6b93af565182e5a8f90e1b0093e4427c53813d2b7bd`다.
기본 REPLAY와 B0~B3 비교는 종전대로 실행된다. B4는 별도 명령으로만 실행된다.

## 논문에서 가져온 방법과 차이

[Kim et al., LLM as a Risk Manager, ACL 2026](https://aclanthology.org/2026.acl-industry.68.pdf)는
Kalshi 경제 시장의 통계적 선후행 후보를 사건 설명에 대한 LLM 평가로 재순위화한다.
여기서는 사건→MCLZ26의 1·3·5·10분 전달 경로를 평가한다.
**Granger 검정, 후보의 통계적 유의성, 논문 원본 데이터셋 재현은 아직 구현 범위 밖**이다.
LLM 입력에 미래 가격·성과·시장 최종 결과를 넣지 않는다.
지금 확보한 전향적 관측은 탐색용이며 11/4 이벤트 성과가 아니다.

## 실행 및 안전 경계

1. Gamma에서 B3의 기존 상원 시장 562793을 조회한다.
2. Iran/oil 검색에서 시장 ID 사전순으로 첫 활성 Yes/No 시장을 각각 수집한다.
   이는 의미 평가 비교용이며 거래 신호 시장의 자동 교체가 아니다.
3. 공개 질문·정산 조건·시장/토큰 ID·상태와 MCL 설명만 LLM에 전달한다.
4. LLM은 ALLOW/BLOCK/ABSTAIN, 작용 시간 적합성, 역방향 인과 위험,
   짧은 근거·불확실성·참조 필드를 JSON으로 반환한다.
5. B4는 같은 시각의 B3 판단에 추가 차단만 적용한다. 방향·수량·손절을 바꾸지 않는다.
6. 모델 응답은 완료 시각 이후에만 적용한다. 늦게 도착한 응답은 과거 판단에 소급하지 않는다.

대상 모델은 현재 사용 환경에서 확인한 `gpt-6-astra`, 제공 경로는 로그인된
`codex exec`다. 별도 API 키를 추출하거나 인증 파일을 읽지 않는다.
논문의 모델을 동일하게 재현했다고 주장하지 않는다.
CLI 버전·요청 모델·토큰 사용량을 기록하되, 서비스가 보고하지 않는 정확한 달러 비용과
고정 모델 스냅샷 버전은 **NOT VERIFIED**다. 같은 프롬프트의 재호출이 동일한 응답을 보장하지 않는다.

CLI 실행은 임시 빈 작업 디렉터리, 사용자 설정 제외, ephemeral, read-only sandbox를 사용한다.
셸·웹 검색·앱·플러그인·메모리·협업 도구·훅을 끄며, 도구 사용 이벤트가 관측되면 응답을 무효화한다.
계좌·포지션·NH 인증 정보는 모델 입력에 포함하지 않는다.
LLM 작업자는 메타데이터만 받으며 브로커 객체를 받지 않는다.
LLM 응답 대기 중에도 시세 수집 루프는 계속된다.

NH는 고정 DEMO 호스트의 인증과 시세·차트·거래시간 읽기만 사용한다.
주문이 비활성화된 브로커의 읽기 전용 포트만 수집기에 전달한다.
B4 명령에 `--enable-demo-orders` 또는 BROKER_DEMO/SIMULATE 모드를 함께 지정하면
네트워크 연결 전에 거부한다. B4에는 주문·체결·포지션 변경 기능이 없다.
기존 B3 모의 실행 경로의 손절·청산은 B4나 LLM을 거치지 않는다.

## 설정과 무효화

별도 [b4.yaml](../config/b4.yaml), [프롬프트](../config/b4_prompt.txt),
[JSON 스키마](../config/b4_schema.json)를 사용한다.

- 1회 실행 최대 3개 입력, 호출당 제한 60초, 자동 재시도 없음.
- 의미 판단 유효기간 24시간. 최적화된 값이 아닌 초기 관측 규칙이다.
- ALLOW이면서 작용 시간이 1~10분에 적합하고 역방향 인과 위험이 LOW여야 통과한다.
- BLOCK/ABSTAIN/누락/오류/시간 초과/스키마 오류는 모두 차단한다.
- 모델·정책·프롬프트·스키마·입력·기록 해시를 검증한다.
- 질문·정산 조건·정산 출처·조건 ID·토큰·상태 변경, 종료 시장, 다른 시장 판단은 차단한다.
- 수신 시각 ≤ 호출 시작 ≤ 응답 완료 ≤ 판단 시각을 확인한다.
- 합성 데이터와 실제 데이터를 혼합하지 않으며 Mock 응답을 실제 LLM 판단으로 적용하지 않는다.

한 실행 안에서는 같은 의미 입력에 재호출하지 않는다. 재시작은 별도 실험 실행이며
새 출력 디렉터리를 사용한다. 호출 예산은 실행별 제한이다.

## 실제 수집 데이터와 남은 제약

- Gamma: 실제 시장 정의·활성 상태·ID·유동성 메타데이터. 가격 필드를 확률 호가로 쓰지 않는다.
- CLOB: 기존 상원 시장의 실제 호가를 시도한다. 451/403이면 해당 실행 동안 추가 요청을
  중단하고 차단 기록을 남긴다. 프록시·지역 변경·다른 가격으로 대체하지 않는다.
- NH: MCLZ26 원본 호가·분봉·세션 응답을 필드 허용목록으로 저장한다.
  인증·계좌 응답은 공개 데이터셋에 포함하지 않는다.
- 분봉 시각 증빙이 실패해도 원본 수집은 계속하지만, 그 봉을 완료봉 신호에 사용하지 않는다.

현재 CLOB 451과 MCL 분봉 시각 미검증 때문에 확률-선물의 유효한 실시간 시계열 쌍은
아직 확보하지 못했다. 새 실행에서 이러한 차단이 유지되면 유효 신호 0건이 정상 결과다.
시세 조회 성공과 실제 거래 가능성은 구분한다.
장기 가격 이력, 실제 선후행 검정, LLM의 손실 감소 효과는 **NOT VERIFIED**다.

## 실행

저장소 루트에서 실행한다. Python 및 기존 week03 의존성, 로그인된 Codex CLI,
기존 NH 모의 해외 시세 자격 증명이 필요하다. 새 Python 패키지는 추가하지 않았다.
브로커 자격 증명은 기존 비공개 `~/NHFutures/config/config.yaml`의 paper.overseas만 사용한다.

```powershell
python -m week03.src.main b4-observe --semantics week03/results/commodity_oil_20261102/bar_semantics.json --cycles 12 --interval 5 --output week03/runtime/b4_new_run
python -m week03.src.main b4-audit-replay week03/runtime/b4_new_run
python -m pytest week03/tests -q
```

위 기존 semantics 파일은 **NOT VERIFIED**다. 명령은 이를 통과시키지 않고 원본 수집과
차단 판단을 기록한다. 증빙을 생략해도 원본 수집은 가능하며 완료봉은 차단된다.
출력 디렉터리가 이미 있으면 덮어쓰지 않는다.

## 출력과 재현 범위

|파일|내용|
|---|---|
|run_manifest.json|실행 시각, 코드 SHA·해시, B3/B4 설정 해시, 사용 모델, 건수, 파일 해시|
|policy_snapshot.json|실제 설정·전체 프롬프트·출력 스키마|
|discovery.jsonl / metadata.jsonl|검색 규칙과 실제 관측한 시장 정의|
|market_observations.jsonl|원본 MCL 시세·분봉·세션, 시각 및 정규화 상태|
|market_events.jsonl|검증 가능한 시세 이벤트만 저장|
|probability_observations.jsonl|CLOB 조회 성공 또는 차단·요청 억제 기록|
|llm_judgments.jsonl|실제 입력, 원본 최종 JSON, 검증 상태, 응답 시각·지연·토큰 사용량|
|assessments.jsonl / signal_log.csv|동일 시각의 B3/B4, 적용한 LLM 기록 해시, 차단 사유|
|strategy_comparison.csv|판단 건수 비교. 주문·체결 0, PnL N/A|
|data_quality.json / validation_report.md|데이터 장애와 실제 실행 결과 요약|

감사 재생은 저장된 B3 판단에 B4를 재적용해 동일한 결과인지 확인한다.
LLM 재호출·네트워크·주문은 없다. 시세에서 B3를 다시 계산하는 전체 백테스트나 수익 검증이 아니다.
호가가 없으면 실증 PnL을 생성하지 않는다. 합성 검증은 pytest에서 명시적으로 분리한다.

## 2026-11-02 실제 실행 결과

최종 검증은 **14:08:31~14:09:30 KST**, 깨끗한 코드 커밋
`dda466d62ed7dc1fb23bcf821f012e052a4ce0f3`에서 실행했다.
[실행 증빙](../results/b4_observation_20261102/validation_summary.json),
[전체 LLM 입력·응답](../results/b4_observation_20261102/llm_judgments.jsonl),
[관측 보고](../results/b4_observation_20261102/validation_report.md)를 함께 남긴다.

|대상|실제 모델 응답|해석|
|---|---|---|
|562793: 미국 상원 다수당|BLOCK|구체적인 단기 원유 전달 경로 부족|
|1535973: 이란 지도부 변화|ALLOW|새 정보가 공급·지역 위험 기대를 재평가할 가능성|
|2126461: 원유 사상 최고가 도달|BLOCK|원유 선물 가격 자체를 따라가는 역방향 관계 위험|

이는 모델의 의미 판단이며 사건 발생·인과관계·선행성의 확인이 아니다.
ALLOW 후보로 기존 상원 시장을 교체하지 않았다. **B3/B4 유효 신호 판단은 각각 0**이다.
최종 실행 LLM 호출 3건 모두 정상 응답, 도구 호출 0건, 평균 응답 지연 **8.135초**다.
개발 중 첫 실행 3건을 포함하면 이번 구현에서 실제 LLM 호출은 총 6건이다.
초기 실행 자료는 비공개 runtime에 보존했고 위 공개 증빙은 최종 커밋 실행 결과다.
최종 실행의 입력 토큰은 34,780(캐시 입력 8,960 포함), 출력 토큰은 344다.
정확한 금액은 CLI가 제공하지 않아 N/A다.

Gamma 주력 시장 메타데이터 12회, NH 호가 12회·원본 분봉 12회·세션 2회 조회를 기록했다.
최종 실행에서는 MCL 세션을 확인했으나 CLOB 451과 분봉 시각 미검증이 남았다.
실제 전송 감사는 인증 1회와 세션/차트/호가 조회만 기록했다.
**모의·실계좌 주문 0건, 체결 0건, 수익성 NOT VERIFIED**다.

전체 테스트 **228 PASS / 0 FAIL / 0 ERROR / 0 SKIP**.
그중 신규 B4 테스트 33개는 시간 누출, 정책·시장 변경, 스키마 오류, 응답 누락·시간 초과,
Mock/실제 구분, 원본 수집 지속, 기존 B3 보존, 주문 모드 거부, 감사 파일 변조를 검증한다.
최종 관측의 B3→B4 판단 **12건을 LLM 재호출 없이 재생해 모두 일치**했다.

```powershell
python -m week03.src.main b4-audit-replay week03/results/b4_observation_20261102
```

## 공식 참고

- [Codex 비대화형 실행·구조화 출력](https://learn.chatgpt.com/docs/non-interactive-mode)
- [Codex 설정 참조](https://learn.chatgpt.com/docs/config-file/config-reference)
- [Polymarket 데이터 문서](https://docs.polymarket.com/market-data/overview)
- [선행 논문](https://aclanthology.org/2026.acl-industry.68/)

기능을 구현할 때 OpenAI Docs 스킬의 공식 문서 확인 절차를 적용했다.
자동 매매 전에는 유효한 확률/봉 데이터, 시장 선택 잠금, 모델/프롬프트/코드의 사전 고정,
날짜별 OOS 비교, 비용·지연 평가를 별도로 완료해야 한다.
