# Opportunity Engine 연결 · 2026-11-10 09:00 KST 테스트 안내

최신 정본 v1은 **[llm_bridge/FINAL_V1.md](../Opportunity%20Engine/llm_bridge/FINAL_V1.md)**에 있다.
현재 브랜치는 `feat/week04-final-design-v1`, 새 진입점은 `python -m week04.llm_decision.final_rehearsal`다.
아래 기존 통합 이력·호환 명령보다 정본 문서의 모드/정책/검증 결과를 우선한다.
원본 대비 수정 라인·신규 파일·실제 모델 판단 기록과 API 점검 항목도 해당 문서에 정리했다.

첫 테스트 범위는 **실시간 시세 수신 → 1분봉 → 정량 후보 생성**이다. LLM은 선택형 SHADOW다.
실전·모의 주문은 전송하지 않는다. 이 연결의 `ENTER`도 검토 완료 후보를 기록하는 동작이다.

## 가져온 코드와 변경 범위

찬희의 `origin/feat/week04-opportunity-engine` 커밋
`0f8b83c6b00084cbdd9664ccb8f057d0fccc837a`의 `week04/Opportunity Engine/`을 가져왔다.
현재 작업 브랜치는 `feat/week04-llm-bridge`다. 원격 팀원 브랜치는 수정하지 않았다.
`opportunity/engine.py`, `statistics.py`, `sizing.py`, `streaming.py`, `nh_websocket.py`의 계산·시세 로직은 원본 그대로다.

| 파일 | 역할 / 이번 변경 |
|---|---|
| `Opportunity Engine/run.py` | `live --llm-shadow` 선택 연결, 피드 스레드에서 응답 적용 |
| `Opportunity Engine/llm_bridge/runtime.py` | 기존 수집기·기록기에 비동기 LLM 부착 |
| `Opportunity Engine/opportunity/models.py` | Python 3.10의 `YYYYMMDD` 만기 파싱 호환성 수정 |
| `Opportunity Engine/preflight.py` | 설정·인증 존재 여부·패키지·비동기 루프 오프라인 점검 |
| `Opportunity Engine/llm_bridge/` | MarketContextBuilder, EventEvidenceBuilder, SpreadReversionValidator, DecisionAdapter, AsyncBridge 및 비용 가드 |
| `llm_decision/opportunity_adapter.py`, `opportunity_demo.py` | 새 패키지로 연결하는 이전 import/명령 호환 진입점 |
| `llm_decision/decision_schema.py`, `earnings_analyzer.py`, `thesis_validator.py` | 일시성·기준 수준 유효성·당일 수렴 가정의 구조화 판단 |
| `llm_decision/sources.py` | 수집기의 검증된 PIT 스냅샷을 원자적으로 파일 교체하여 전달 |
| `llm_decision/mock_candidate.py` | 새 구조의 결정적 합성 응답 |
| `tests/test_opportunity_integration.py` | 연결 경계·지연·중복·자료 복구·비용·기본 실행 검증 29개 |
| `tests/test_llm_bridge.py` | 별도 패키지·실제 StreamOpportunity 콜백·정책 기본값 등 추가 15개 |
| `llm_decision/examples/opportunity_review.synthetic.json` | 실제 오프라인 실행에서 추출한 합성 판단 예시 |

## 장 시작 전 준비

저장소 루트의 PowerShell에서 실행한다. 기존 전역 Python 환경을 바꾸지 않도록 별도 환경을 쓴다.
현재 작업 PC에는 `week04/.venv`를 생성하고 아래 requirements를 설치했다. 가상환경은 Git에 포함하지 않는다.

```powershell
# 새 체크아웃에서 한 번 실행
python -m venv week04/.venv
# Windows 기본 CP949인 Python 3.10/pip에서도 UTF-8 requirements를 읽도록 지정
& week04/.venv/Scripts/python.exe -X utf8 -m pip install `
  -r week04/requirements.txt -r 'week04/Opportunity Engine/requirements.txt'

# 기존 파일이 없을 때만 템플릿 복사
if (!(Test-Path 'week04/Opportunity Engine/config.local.json')) {
  Copy-Item 'week04/Opportunity Engine/config.example.json' 'week04/Opportunity Engine/config.local.json'
}
if (!(Test-Path week04/.env)) { Copy-Item week04/.env.example week04/.env }

# 공식 마스터 탐색: 이 명령은 공개 자료를 다운로드한다.
& week04/.venv/Scripts/python.exe -m week04.llm_decision discover
```

`config.local.json`에는 **API·상품 마스터로 확인한** 두 계약의 코드, 승수, 틱 크기,
편도 계약당 수수료, 월물(`YYYY-MM`), 최종거래일을 입력한다. 템플릿의 null을 추정값으로 채우지 않는다.
2026-11-12 만기 당일 계약은 후보 생성에서 차단한다. 다른 월물의 장중 유동성도 별도로 확인해야 한다.
`entry_start`, `entry_cutoff`, `flatten_time`은 전략 설정이며 거래소 세션 검증을 대체하지 않는다.

`week04/.env`에는 본인의 `NH_ENV=DEMO`, `NH_APP_KEY`, `NH_APP_SECRET` 또는 유효한
`NH_ACCESS_TOKEN`을 설정한다. Opportunity live는 **week04/.env 한 곳**을 읽는다.
명시적 `--env-file <경로>`도 가능하다. 기본 파일이 없을 때만 프로세스 환경을 사용하며 두 출처를 합치지 않는다.
LLM 제공자와 기존 `discover --nh-readonly`/`shadow-probe`는 기존 week02 설정 경로를 사용하므로 구별한다.
현재 PC에서는 `--env-file week02/.env`를 명시하면 모의 인증값 존재 점검을 통과했다.
이는 값의 존재만 확인한 것이며 이번 WebSocket 서버 인증 성공을 의미하지 않는다.
`.env`, `config.local.json`, 실행 로그는 커밋하지 않는다.

```powershell
# 네트워크·인증·주문을 호출하지 않는 사전 점검
& week04/.venv/Scripts/python.exe 'week04/Opportunity Engine/preflight.py' `
  --config 'week04/Opportunity Engine/config.local.json' --trade-date 2026-11-10

# 오프라인 엔진 단독 확인
& week04/.venv/Scripts/python.exe 'week04/Opportunity Engine/run.py' demo
# 오프라인 원본 엔진 + LLM 정책 연결 확인
& week04/.venv/Scripts/python.exe -m week04.llm_decision.opportunity_demo
```

preflight의 `offline_configuration_ready=true`는 설정 형태와 실행 의존성 점검 결과다.
NH 인증 성공, 실제 계약 정보의 정확성, 휴장/특별장일, 시세 신선도 또는 계좌 주문가능성을 보증하지 않는다.
현재 예제 설정으로는 계약 필드·인증 미입력을 보고하며 정상적으로 차단한다.

## 09:00 엔진 단독 실행

```powershell
# 첫 5분: 인증/구독, 두 종목 KA 체결·KB 호가, 시각·봉 생성 확인
& week04/.venv/Scripts/python.exe 'week04/Opportunity Engine/run.py' live `
  --config 'week04/Opportunity Engine/config.local.json' --duration 300

# 충분한 표본 수집과 후보 관찰. 이 실행도 주문하지 않는다.
& week04/.venv/Scripts/python.exe 'week04/Opportunity Engine/run.py' live `
  --config 'week04/Opportunity Engine/config.local.json' --duration 5400
```

결과는 `week04/Opportunity Engine/results/<실행ID>/`에 저장된다.
`summary.json`, `ws_messages.jsonl`, `observations.jsonl`, `events.jsonl`, `candidates.jsonl`을 확인한다.
첫 실행의 관찰 순서는 두 종목 구독·수신, 실제 거래 시각, 양쪽 호가, 완료된 1분봉,
`warming_up`에서 `observing`으로의 전환, 조건 충족 시 `candidate`다.

**5분 안에 후보가 없어도 실패라고 판단하지 않는다.** 기본 beta/baseline 창은 60이며
최소 61개 이전 완료 봉과 다음 평가 봉이 필요하다. 최초 부분 봉도 버린다.
REST 과거 분봉으로 초기화하는 기능은 팀 엔진에 아직 없다. 09:00부터 정상 수신해도 약 10:00 이후에야
평가가 가능하며, 중간 재시작은 표본을 다시 쌓는다. 양 레그 체결 누락·누적량 불일치·휴장·유동성 부족이면
더 늦어질 수 있다. 정상 평가 시작도 거래 후보 발생을 보장하지 않는다.

## LLM이 판단하는 적합성

Stage A에서는 방향·수량·목표/손절 가격을 숨기고 다음 세 질문을 분리한다.

1. 평소와 다른 괴리가 일시적 충격이라는 근거가 있는가?
2. 사건 전 고정한 스프레드 기준 수준이 지금도 경제적으로 유효한가?
3. 일시적이라 하더라도 이번 **당일 보유시간 안**의 수렴을 뒷받침하는 근거가 있는가?

고정 beta/reference로 최근 5분·15분 잔차 변화를 다시 계산하고, widening/narrowing,
통계 기준과 정수 헤지 적용 기준, 양 레그 시세 시각·호가, 남은 당일 시간을 전달한다.
과거 시점이 없으면 null이며 보간하지 않는다. R²를 정상성/베타 안정성으로 바꾸지 않는다.
`max_holding_seconds`는 시간의 **상한**이며 예상 수렴시간이 아니다.
가격 움직임만으로 원인·구조적 재평가·수렴 확률·반감기를 만들어내지 않는다.

| 적합성 결과 | 의미 |
|---|---|
| `SUPPORTED_INTRADAY_REVERSION` | 일시성·기준 유효성·당일 시간 범위가 모두 근거 ID로 뒷받침됨 |
| `QUANT_ELIGIBLE_UNCONTRADICTED` | 확인된 반대 근거 없음; 정량 후보 유지, 수렴 여부는 미확인일 수 있음 |
| `UNSUITABLE_VERIFIED_CONTRADICTION` | 새로운 검증된 기업 정보가 현재 방향·보유시간의 수렴 가정과 직접 충돌 |
| `PENDING_REQUIRED_EVIDENCE` | 필수 자료 미확보/수집·파싱 실패/갱신 누락 |

`rank_suitability(reviews, now)`는 위험 가드를 통과하고 아직 유효한 FOLLOW_QUANT 후보 중
첫 번째 범주를 우선하고, 같은 범주에서는 Quant 입력 순서를 유지한다. 확률·가짜 점수는 없다.
현 원본 엔진은 한 쌍의 후보 하나만 pending으로 유지한다. 여러 후보의 동시 포트폴리오 선택기는 아니며,
순위 결과를 주문 승인으로 사용하지 않는다. 적용 직전에는 다시 최신 시세·Quant 조건을 검사한다.

Stage B의 FOLLOW_QUANT/VETO/PENDING은 원본 엔진의 ENTER/REJECT/WAIT로 대응한다.
일반적인 미래 불확실성은 PENDING 사유가 아니다. VETO는 기존의 출처·정확한 인용·새 정보·중요성·방향·시간 검증을 모두 거친다.

## 선택형 LLM SHADOW

```powershell
# 기존 모델/인증 사용. 이 설정은 모델 이름을 바꾸지 않는다.
$env:CODEX_REASONING_EFFORT = 'low'
& week04/.venv/Scripts/python.exe 'week04/Opportunity Engine/run.py' live `
  --config 'week04/Opportunity Engine/config.local.json' --duration 5400 `
  --llm-shadow --llm-evidence 'data/week04_decision/current_evidence.json' `
  --llm-risk-config 'week04/Opportunity Engine/config.local.risk.json'
```

`--llm-shadow`를 생략하면 모델 설정이나 증거 파일을 읽지 않는다.
활성화하면 별도 worker 한 개가 분석하고 시세 콜백은 계속 진행한다. 응답 적용은 피드 스레드에서만 한다.
후보 교체·연결 끊김·TTL 만료 시 적용하지 않는다. 원본 TTL은 30초 그대로이며 분석을 위해 연장하지 않는다.
초기 실제 모델의 두 단계 호출은 이 제한에서 EXPIRED였다. 최신 패키지는 검증된 새 기업 정보가 없을 때
실제 Stage A 분석 뒤 QUANT-FIRST 기본값을 적용하여 두 번째 호출을 생략한다. 실제 모델 약 26.87초에
FOLLOW_QUANT를 기록했지만, 합성 재생의 오래된 호가 때문에 ENTER 적용은 차단됐다.
새 기업 정보가 있는 두 단계 경로의 장중 응답시간은 여전히 검증해야 한다.

`--llm-evidence`는 `EvidenceSnapshot` JSON이다. 누락/읽기·파싱 실패는 PENDING,
기본 120초 이상 갱신되지 않은 수집 상태도 PENDING이다. 오래된 기업 문서 자체가 부적격이라는 뜻은 아니다.
수집기는 성공적으로 관련 뉴스가 없음을 확인한 경우에만 coverage=COMPLETE를 선언한다.
`knowledge_cutoff`는 해당 가설에서 이미 알려졌던 정보의 경계로 지정한다. 발표 이후로 임의 이동시켜
새 정보를 기존 정보로 숨기지 않는다. 첫 수집 시각을 과거로 되돌리지 않는다.

기존 `EvidenceBuilder.collect`, `poll_rss`, `snapshot_after_polls`를 이용하는 수집기에서 다음처럼 발행한다.
모든 필수 감시원의 실제 poll 결과를 전달해야 하며 이 예시가 수집 실패를 성공으로 바꾸지 않는다.

```python
from week04.llm_decision.sources import snapshot_after_polls, publish_snapshot

snapshot = snapshot_after_polls(builder, asof, knowledge_cutoff, poll_results)
publish_snapshot(snapshot, "data/week04_decision/current_evidence.json")
```

증거는 내용·버전·사건·모델·프롬프트·후보 ID로 중복을 제거한다. 동일 파일을 가격 tick마다 다시 LLM에 보내지 않는다.
실시간 LLM 호출은 후보 생성 이벤트에서만 수행한다. 증거가 복구되어도 가격/idle 콜백에서 재호출하지 않고
다음 원본 후보 이벤트까지 기다린다. 같은 candidate_id의 중복 제출·응답을 차단한다.
최초 기록을 지우지 않으며, 같은 사건 분석도 시장 맥락이 달라지면 다시 검토한다.
원자적 파일 교체로 부분 JSON 읽기를 방지한다.

`--llm-risk-config`는 `CashSpreadRiskPolicy` 스키마의 JSON이다.
`max_position_loss_krw`, `min_reward_risk`, 당일 확인한 `instruments: list[Instrument]`,
`cost_verified_at`, `cost_reference`를 갖는다. Instrument는 기존 검증 계약의 실제 코드·월물·승수·틱·세션·확인 출처다.
정책이 없으면 분석 결과는 기록하되 검토 완료 ENTER는 하드 가드가 차단한다.
세션/비용 검증과 손실 한도를 임의 기본값으로 채우지 않는다.

현금 스프레드 후보는 기존 레그별 목표 가격형 `QuantCandidate`로 억지 변환하지 않는다.
양 레그 midpoint 현금 스프레드의 목표/손절을 보존하고,
왕복 양 레그 호가 간격 + 왕복 슬리피지 + 왕복 수수료를 계산한다.
목표 순손익·손절 손실·손익비·최대손실·최대보유·호가 신선도·잔량·틱·계약 만기를 독립 검사한다.
조건부 목표 손익은 기대수익이 아니다. 최종적으로 원본 `accept_decision()`이 최신 z/비용/세션도 재검증한다.

## 상태와 남은 검증

MOCK은 원본 후보 두 방향 모두 판단·재검증 완료, 주문 0이다. SHADOW 연결 코드는 구현·오프라인 테스트 완료다.
새 WebSocket 수집기와 장중 실제 후보를 함께 검증한 것은 아니다. 기존 REST read-only 확인과 구분한다.
MOCK_TRADE 및 실전 계좌 연결은 비활성이다. 이 어댑터는 해당 모드를 지원하지 않는다.

원본 엔진에는 실제 포지션 관리·두 레그 주문/복구 모듈이 없다. 기존 LLM의 `PositionMonitor`와
KEEP/EXIT_RECOMMEND, 강제손절 우선 로직은 테스트되어 있으나 원본 cash-spread 포지션 실행기와 연결되지 않았다.
보유 중 현금 스프레드 감시·실제 계좌·한쪽 체결 복구·당일 평탄화는 후속 연결과 모의계좌 검증이 필요하다.
또한 실시간 증거 감시원의 인증/라이선스·정확한 실적발표 시각·컨센서스는 아직 운영 설정되지 않았다.
실제 NAVER 3Q 수치나 미확인 계약 코드를 만들어 넣지 않았다.

테스트 명령과 실측 결과는 [VALIDATION.md](VALIDATION.md)에 기록한다.
