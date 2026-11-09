# LLM Spread Reversion Validator

현재 코드·실행 방법·테스트·실제 SHADOW 결과는 **[정본 v1 보고서](FINAL_V1.md)**에 있다.
`live --llm-shadow`와 기본 CLI는 정본의 H1/H2/H3·두 단계 모델·결정론적 정책을 사용한다.
아래는 이전 호환 경로의 구현 이력이다. 새 실행 경로에는 정본 보고서를 적용한다.

원본 `OpportunityEngine` 위에 붙이는 선택형 검토 패키지다. 새 정량 엔진이나 주문 모듈을 만들지 않는다.
`StreamOpportunity`가 낸 `candidate` 이벤트만 worker에 제출하고, 완료 응답은 피드 스레드에서
기존 `accept_decision()`으로 넘긴다. 기본 live는 계속 LLM 없이 실행된다.

## 원본 보존과 수정 위치

비교 기준은 찬희의 `feat/week04-opportunity-engine@0f8b83c6b00084cbdd9664ccb8f057d0fccc837a`다.
이번 작업 브랜치는 `feat/week04-llm-bridge`, 직전 통합 커밋은 `53f5902`다.

| 기존 파일 | 원본 대비 변경 / 현재 위치 |
|---|---|
| `opportunity/engine.py` | 변경 없음. `update()`, 후보 생성, `accept_decision()` 그대로 |
| `opportunity/statistics.py`, `sizing.py` | 변경 없음. 베타·잔차·수량 계산 그대로 |
| `opportunity/streaming.py`, `nh_websocket.py` | 변경 없음. 분봉 집계·시세 수신·재연결 그대로 |
| `run.py` | **22줄 추가**. 195행 연결 초기화, 205/210/216행 응답 poll, 227행 종료, 255행 선택 옵션. `_stream_emit()` 변경 없음 |
| `opportunity/models.py` | 66행부터 **5줄 추가/1줄 교체**. 이전 통합의 Python 3.10 `YYYYMMDD` 파싱 호환 수정만 유지 |
| `README.md` | 선택형 연결·현재 검증 안내 갱신. 계산에 영향 없음 |

직전 통합에 있던 `opportunity/llm_shadow.py`는 제거하고 `llm_bridge/runtime.py`로 옮겼다.
`week04/llm_decision/opportunity_adapter.py`, `opportunity_demo.py`는 이전 import/실행 명령을 위한
작은 호환 진입점만 남겼다. 새 기능의 구현은 이 패키지에 있다.
기존 Pydantic 검증 계약, PIT 수집기, 모델 전송기와 로그 저장소는 `week04/llm_decision`에서 재사용한다.

## 신규 파일과 역할

| 파일 | 역할 |
|---|---|
| `market_context.py` | `MarketContextBuilder`: 원본 history와 고정 beta/reference로 5/15분 변화·확대/축소, 시간·호가 상태 작성. 누락은 UNKNOWN/null |
| `event_evidence.py` | `EventEvidenceBuilder`: 기존 HTTPS/RSS 수집기, 공개/수집 시각·근거 ID·신규성 구분, 분석 메모 캐시 |
| `validator.py` | `SpreadReversionValidator`: 방향 비공개 H1/H2 분석, 당일 수렴 적합성, FOLLOW_QUANT/VETO/PENDING |
| `decision_adapter.py` | `DecisionAdapter`: ENTER/REJECT/WAIT 대응, 원본 후보 ID·실제 근거 시각 유지, 중복 응답 거부 |
| `async_bridge.py` | `AsyncBridge`: 후보 이벤트에서만 worker 제출. 증거 파일 읽기와 모델 호출 모두 콜백 밖에서 실행 |
| `risk.py` | 추가 손실·세션·호가 검사. 원본 거래비용 검증을 우회하거나 변경하지 않음 |
| `runtime.py` | 기존 수집기 emit/기록기에 선택형 SHADOW 부착 |
| `prompts.py`, `output_schema.py` | 프롬프트 버전, 간결한 출력, 실제 존재하는 evidence ID만 JSON Schema enum으로 제시 |
| `demo.py`, `__main__.py`, `__init__.py` | 공개 인터페이스와 MOCK CLI. 원본 합성 시세·엔진 재사용 |
| `examples/configured_review.synthetic.json` | **실제 설정된 모델**의 합성 입력 분석·정책 결정·최신 호가 차단 기록 |
| `../../tests/test_llm_bridge.py` | 별도 패키지·원본 시세 콜백·캐시·근거·지연·중복 검증 |

## 의사결정과 비동기 경계

Stage A는 매매 방향을 숨기고 일시적 괴리/구조적 재평가 양쪽 가설, 기존 스프레드 기준,
최대 보유시간과 남은 당일 시간, 가격 반응과 기업 정보의 충돌을 분석한다.
원인·지속시간·수렴 확률을 가격만으로 만들지 않는다. R²는 정상성 검정이 아니다.

필수 자료가 확보·검증됐고 **검증된 새 기업 정보가 없다면**, 실제 LLM 분석이 끝난 후 코드가
QUANT-FIRST 기본값 FOLLOW_QUANT를 적용한다. 이 경우 `decision_basis=POLICY_AFTER_LLM_ANALYSIS`이며,
불필요한 두 번째 모델 호출을 생략한다. 모델이 거래 수익을 확신했다는 의미가 아니다.
새 기업 정보가 있으면 Stage B가 방향·보유시간과의 직접 충돌을 검토한다.
VETO에는 실제 새 근거 ID, 정확한 원문 인용, 중요한 경제적 효과·방향·영향 시간 검증이 필요하다.
수집 실패·공개된 필수 자료 미확보만 PENDING이며 미래 불확실성은 PENDING 사유가 아니다.

`EventEvidenceBuilder.analyze()` 캐시는 사건 버전·모델·프롬프트·knowledge cutoff와 **시장 맥락까지**
같을 때만 재사용한다. 최초 분석 기록의 시각을 덮어쓰지 않는다. 다른 가격·고정 기준에는 새 분석이 필요하다.
가격 tick, idle, 증거 파일 갱신으로 LLM을 호출하지 않는다. PENDING 뒤 자료가 복구되어도 다음
원본 후보 생성 이벤트까지 기다린다. 같은 candidate_id는 한 번만 제출한다.

응답 적용은 원래 signal_time이 아닌 실제 응답 처리 시각을 사용한다. 로그에 response_received_at과
accepted_at을 분리한다. 모델 지연·장애·잘못된 ID·만료·후보 교체·연결 단절은 진입 승인을 만들지 않는다.
5초 **이상** 지난 호가를 추가 가드에서 차단한다. Quant의 더 짧은 신선도 제한도 따른다.
ENTER 전 추가 가드와 원본 `accept_decision()`의 최신 z/비용/잔량/세션 검사를 모두 거친다.
`execution_allowed=False`, `requires_independent_risk_check=True` 의미를 유지한다.

## 실행과 연결 인터페이스

저장소 루트에서:

```powershell
& week04/.venv/Scripts/python.exe -m unittest discover -s 'week04/Opportunity Engine/tests' -q
& week04/.venv/Scripts/python.exe -m pytest week04/tests/test_llm_bridge.py week04/tests/test_opportunity_integration.py -q
& week04/.venv/Scripts/python.exe -m week04.llm_decision.opportunity_demo

# 실제 설정된 모델로 합성 관측을 분석. 모델/인증 설정은 기존 것을 사용한다.
$env:CODEX_REASONING_EFFORT = 'low'
& week04/.venv/Scripts/python.exe -m week04.llm_decision.opportunity_demo --provider configured --limit 1

# 장중 시세·후보부터 확인: LLM 없이 실행
& week04/.venv/Scripts/python.exe 'week04/Opportunity Engine/run.py' live `
  --config 'week04/Opportunity Engine/config.local.json' --env-file week02/.env --duration 5400

# 선택형 LLM 연결: 별도로 검증한 evidence/risk 설정 필요
& week04/.venv/Scripts/python.exe 'week04/Opportunity Engine/run.py' live `
  --config 'week04/Opportunity Engine/config.local.json' --env-file week02/.env --duration 5400 `
  --llm-shadow --llm-evidence 'data/week04_decision/current_evidence.json' `
  --llm-risk-config 'week04/Opportunity Engine/config.local.risk.json'
```

패키지 디렉터리의 부모(`Opportunity Engine`)에서는 `python -m llm_bridge`도 가능하다.
기본 로그 위치는 실행 cwd와 관계없이 저장소의 `data/week04_decision/opportunity/`다.
환경 변수·계약 설정·PIT 파일 발행은 [전체 실행 안내](../../llm_decision/OPPORTUNITY_INTEGRATION.md)를 따른다.

프로그래밍 연결은 `MarketContextBuilder.build(candidate, history)` →
`SpreadReversionValidator.review(candidate, config, history, external)`이다.
실시간에서는 `AsyncBridge.submit(candidate)`를 **candidate 이벤트에서만** 호출하고
시세/idle 콜백에서 `poll(received_at)`을 호출한다. `DecisionAdapter.to_native()`가 검증된 결정을 변환한다.

## 테스트 및 실제 모델 기록

수정 시작 전에 기존 테스트 **66개 통과**를 확인했다. 수정 후에도 같은 66개가 통과했다.
연결 테스트는 기존 29개에 신규 15개를 더한 **44개 통과**다.
원본 엔진이 생성한 합성 양방향 후보의 FOLLOW_QUANT → ENTER와 VETO → REJECT,
PENDING → WAIT·만료, 실제 StreamOpportunity 콜백 지연, 가격만의 인과 단정 거부 등을 검사했다.

실제 `codex_cli:gpt-6-astra` / `low` 호출은 약 **26.87초**에 Stage A를 완료했다.
모델 분석은 H1/H2 모두 UNRESOLVED, 기준 유효성과 당일 수렴은 NOT_ESTABLISHED였다.
제공된 합성 입력 안에 검증된 새 기업 정보가 없으므로 코드가 FOLLOW_QUANT를 기록했다.
근거 ID는 `ev_576f37cd06990d364fd3498ec3adc218`, 후보 ID는 `d979e7ff129c13e61a6e`다.
다만 합성 재생에는 응답 중 새 호가가 없으므로 **최신 호가 가드가 ENTER 적용을 차단**했다.
원본 30초 TTL을 늘리거나 가짜 최신 호가를 넣지 않았다. 주문 0이다.

앞선 두 단계 호출은 총 30초 제한에서 만료됐으며, 한 응답의 잘못 복사된 근거 ID도 검증 오류로 거부했다.
이를 계기로 실제 ID enum과 출력 길이 제한을 추가했다. 검증을 완화하거나 틀린 ID를 자동 수정하지 않는다.
새 기업 정보가 있는 두 단계 경로의 실시간 응답시간은 아직 별도 검증이 필요하다.

## 09:00 이후 확인할 API 항목

1. `NH_ENV=DEMO`, `/auth-service/v1/token`, `/permission/v1/web-socket-key` 응답 및 만료/재발급.
2. WebSocket `session_init`와 두 실제 계약의 KA 체결·KB 호가 구독 성공, heartbeat·재연결.
3. 공식 상품 마스터의 NAVER/미니코스피 코드·월물·최종거래일·승수·틱과 당일 세션.
   11월 12일 만기물은 신규 후보 차단 대상이며 다른 월물의 유동성은 별도로 확인한다.
4. 양쪽 exchange/received 시각·5초 미만 호가·양 레그 시각 차이·최우선 잔량·누적 거래량 증가.
5. 1분봉 누락·최초 부분 봉 폐기·재연결 시 기존 후보 무효화와 `warming_up` → `observing` 전환.
   REST 초기 분봉 공급이 없어 기본 설정은 61개 이전 완료 봉과 다음 평가 봉이 필요하다.
   09시에 시작하면 후보 평가는 약 10시 이후이며 실제 거래 조건 충족을 보장하지 않는다.
6. LLM을 켰다면 검증된 증거 수집 상태·당일 계약/비용/위험 설정과 30초 내 응답·현재 호가 재검증 로그.

## 아직 없는 기능

MOCK 및 선택형 SHADOW만 있다. 이 WebSocket 수집기의 실제 장중 검증은 아직 하지 않았다.
MOCK_TRADE/실전 주문, 계좌 증거금·주문 가능 수량 연결, 두 레그 주문·취소·체결 조회,
부분 체결 복구, 실제 보유 현금 스프레드 손절·조기 청산·당일 평탄화는 추가하지 않았다.
기존 LLM PositionMonitor의 단위 테스트가 실제 포지션·주문 연결을 뜻하지 않는다.
