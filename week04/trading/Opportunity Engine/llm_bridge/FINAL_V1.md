# Market-Grounded Spread Reversion Validator — final v1

> 이 문서는 `afe9169e5397341585e6361e93537052840006bc`의 NAVER 구현·실행 이력을 보존한 원본 보고서다.
> 아래 `week02/.env` 경로, 파일 변경 줄 수, 당시 테스트 수와 시세 결과는 현재 삼성전자 통합의 상태가 아니다.
> 현재 실행 방법은 [README](README.md), 변경 범위는 [IMPORT_NOTES](IMPORT_NOTES.md)를 따른다.

찬희의 Opportunity Engine 후보에 현준의 사건·시장 검토를 연결한다. `ENTER`도 검토된 후보일 뿐이다.
`execution_allowed=False`, `orders_sent=0`을 유지하며 주문·체결·청산 코드는 없다.
정본은 사용자가 제공한 `NH_Week04_LLM_Final_Design_v1.md` 전체다.
SHA-256: `d2a18d51494bc63f22ae50fb67fff9075b96a0822fc4ff90c3b0e8c55aff0e4d`.
문서의 연구 성능 수치나 논문 주장을 구현의 검증 결과로 사용하지 않았다.

## Git와 원본 보존

- 시작: `feat/week04-llm-bridge`, HEAD `bb747ff00f1b82455cb35a082cd41424ebc86cc9`.
- 원격: `https://github.com/Chanhee0129/NH-Futures-Pioneer-1st.git`.
- 작업: `feat/week04-final-design-v1`. 팀원 브랜치 fetch 결과는 `0f8b83c6b00084cbdd9664ccb8f057d0fccc837a` 그대로다.
- 사용자의 루트 `README.md`, `week02/run.py`, 미추적 작업 파일은 보존한다.
- 최초 66개 테스트 모두 통과. 로컬 실행 로그:
  `data/week04_decision/final_design_cc0f695b6ea84a8685e31c8aacdf34d8/baseline_unittest.txt`.

| 원본 파일 | 변경 |
|---|---|
| `opportunity/engine.py`, `statistics.py`, `sizing.py`, `streaming.py`, `nh_websocket.py`, `tests/` | 팀원 원본과 동일 |
| `opportunity/models.py:66` | 이전 Python 3.10 `YYYYMMDD` 파싱 호환 수정 5줄 추가/1줄 삭제만 유지. 이번 변경 없음 |
| `run.py:195` | 이전 선택형 LLM hook 유지 |
| `run.py:220` | 이번에는 수신 coroutine을 `bridge.run()`으로 감싸는 2줄 추가/1줄 삭제만 수행 |
| `run.py` 전체 대 팀원 원본 | 24줄 추가/1줄 삭제. `_stream_emit()` 유지 |

## 파일과 인터페이스

신규 파일:

| 파일 | 역할 |
|---|---|
| `schemas.py` | MarketCard, EvidencePacket, H1/H2/H3 EventMemo, ReversionAssessment, PolicyDecision |
| `event_analyst.py:44` | 방향·후보·가격을 받지 않는 Stage A, 사건 캐시 |
| `reversion_validator.py:29` | `MarketGroundedValidator.review(candidate, config, history, external=None)` |
| `decision_policy.py:9` | LLM 평가를 결정론적 FOLLOW_QUANT/VETO/PENDING으로 변환 |
| `logging.py:26` | 호출 시간·토큰·근거·차단·검토 원장, 민감 정보 마스킹 |
| `fixtures.py` | MOCK 전용 응답. 장애 fallback으로 사용하지 않음 |
| `rehearsal.py` | 원본 엔진의 합성/저장 시장 자료 재생 CLI |
| `examples/final_v1.configured.synthetic.json` | 실제 설정 모델의 합성 입력 판단·토큰·호가 차단 기록 |
| `examples/final_v1.shadow_observation.json` | 실제 SHADOW 수신 요약·차단 예시·마스터 출처, 인증정보 제외 |
| `../../llm_decision/final_rehearsal.py` | 저장소 루트 실행 진입점 |
| `../../tests/test_final_design.py` | 정본 계약·상태 전이·실제 수신 콜백 테스트 |
| `FINAL_V1.md` | 이번 구현·실행·검증 보고 |

기존 패키지의 추가/변경점:

| 파일 | 연결점 |
|---|---|
| `market_context.py:92` | `MarketCardBuilder.build(candidate, engine.history, engine.config)` |
| `event_evidence.py` | `packet(candidate, EvidenceSnapshot)`; 기존 HTTPS/PDF/HTML/RSS 수집 재사용 |
| `decision_adapter.py:59` | `FinalDecisionAdapter.to_native(result, candidate, now)` 및 `apply()` |
| `async_bridge.py:73` | `AsyncDecisionBridge.start/submit/poll/run/aclose` |
| `runtime.py:6` | live hook을 정본 경로에 연결, 기존 신호 원장 유지 |
| `output_schema.py` | 실제 source ID를 출력 JSON Schema enum으로 제한 |
| `__main__.py`, `__init__.py` | 기본 CLI를 정본 재생으로 전환, 새 클래스 공개 |
| 패키지/상위 README, `OPPORTUNITY_INTEGRATION.md` | 정본 진입점·실행 현황 안내 |

이전 `SpreadReversionValidator`, `DecisionAdapter`, `AsyncBridge`, `demo.py`는 기존 import/테스트 호환용이다.
**`live --llm-shadow`와 `python -m llm_bridge`는 정본 경로를 사용한다.**
이전 `opportunity_demo`의 H1/H2·두 번째 호출 생략 정책과 혼용하지 않는다.

```python
bridge = AsyncDecisionBridge(stream.engine, reviewer, emit, evidence_loader=read_verified_snapshot)
# client.run()을 bridge.run()으로 감싸 owner event loop에 worker 생성
# 기존 candidate 이벤트: bridge.submit(event['candidate'])
# market/idle callback: bridge.poll(actual_received_at)
```

큐 크기 1, 실행 worker 1. 수집 파일 읽기와 동기 모델 전송은 `asyncio.to_thread`에서 실행한다.
엔진 변경은 owner loop의 `poll()`에서만 한다. 가격 갱신은 추론을 생성하지 않는다.
후보 만료 시 EXPIRED를 기록하고 늦은 응답을 승인하지 않는다. 진행 중인 동기 요청은 전송기 timeout까지
회수한 뒤 다음 요청을 시작하므로 네트워크 스레드가 무제한 누적되지 않는다.

## 판단과 시점 규칙

1. 정량·비용·최대손실·호가 조건 실패는 LLM 전 `REJECT_QUANT`. 한도나 계약 검증 설정이 없어도 차단한다.
2. Stage A는 기업 자료와 최대 보유시간만 받는다. H1 일시적 압력, H2 구조적 재평가, H3 beta 불안정을 모두 검토한다.
   FACT에는 존재하는 source ID, 정확한 원문·문자 범위가 필요하다. 지지·반대 가설을 함께 보존한다.
3. Stage B는 후보 + MarketCard + EventMemo를 받아 NONE/WEAK/STRONG/UNKNOWN 반대 근거를 평가한다.
   차트만으로 경제적 인과를 확인하거나 LLM 수익률·확률·계약 수를 생성하도록 하지 않는다.
4. 신규·검증·중대 기업 근거, 방향 충돌, 보유기간 중 영향, 정확한 인용이 모두 있어야 `VETO → REJECT`.
   약한 반대나 일반적 미래 불확실성은 `FOLLOW_QUANT → ENTER`다.
5. 이미 공개된 필수 사건의 자료 미수집/미검증만 `PENDING → WAIT`.
   발표 예정은 공개 확인이 아니다. 소스 모니터 장애/잘못된 모델 출력은 `SYSTEM_UNAVAILABLE`로 구분한다.
6. ENTER 직전 최신 호가·비용을 독립 재검사하고 원본 `accept_decision()`이 현재 Z·유동성·상태·세션을 재검증한다.
   호가 5초 이상, 레그 시각차 2초 초과, 후보 30초 만료를 완화하지 않는다.

WAIT는 pending 후보를 TTL까지 유지한다. REJECT는 pending을 제거하고 cooldown을 시작한다.
둘 다 `armed=False`를 임의 해제하지 않으며 원본 rearm 조건을 기다린다.
자료가 뒤늦게 도착해도 같은 candidate_id를 반복 호출/자동 ENTER로 바꾸지 않는다. 새 후보 이벤트에서 재검토한다.

- 신호 Z: **model.beta + 완료봉 close + signal.baseline**.
- 실행 Z: **frozen_spread.beta(실효 beta) + midpoint 호가 + frozen_spread baseline**.
- 5/15분 변화는 각각 현재와 같은 beta·reference·평균·표준편차로 재계산한다. 서로 다른 모델의 Z를 빼지 않는다.
- 독립 거래 원장이 없어 `n_independent_episodes=0`, `quality=UNESTIMABLE`.
  목표/손절 선행률·반감기·도달시간은 null/UNKNOWN이다. 짧은 봉 경로를 독립 성공 사례로 세지 않는다.
- 후보 시각으로 자료 고정: `published_at ≤ first_seen_at ≤ collected_at ≤ as_of`.
  기존 수집기의 실제 최초 수집 시각 first_seen_at을 collected_at으로 보존한다. 읽는 시각으로 갱신하지 않는다.
- 사건 캐시는 event ID/내용 hash/버전/novelty/cutoff/보유기간/model/prompt를 사용한다.
  Stage A에는 시장이 없으므로 같은 사건을 다른 후보에도 재사용한다. Stage B는 후보·MarketCard도 같아야 재사용한다.
  원본 메모를 덮어쓰지 않고 새로운 판단은 revision_of와 별도 원장에 기록한다.

2026-11-12 실제 실적·컨센서스 수치는 이 실행 자료에 없다. 발표 전 수치나 surprise를 넣지 않았다.
공식 링크 탐색은 `python -m week04.trading.llm_decision discover-evidence`, 승인된 문서 manifest 수집은
`python -m week04.trading.llm_decision collect --manifest <파일>`을 재사용한다.
`EventEvidenceBuilder.poll()`의 필수 RSS 실패는 성공한 빈 결과와 다르다.
검증한 결과만 `sources.publish_snapshot()`으로 원자적으로 게시한다.
snapshot이 없거나 120초보다 오래되면 신규 진입을 승인하지 않는다. 후보보다 나중 자료는 소급하지 않는다.
운영 수집기는 실제 공개 확인에 따라 SCHEDULED/RELEASED_MISSING/REVIEWED를 갱신해야 한다.

## 실행과 환경 변수

저장소 루트 PowerShell:

```powershell
# 가상환경이 없으면 먼저: python -m venv week04/.venv
& week04/.venv/Scripts/python.exe -X utf8 -m pip install -r week04/requirements.txt -r 'week04/trading/Opportunity Engine/requirements.txt'
& week04/.venv/Scripts/python.exe -m week04.trading.llm_decision.final_rehearsal
$env:CODEX_REASONING_EFFORT = 'low'
& week04/.venv/Scripts/python.exe -m week04.trading.llm_decision.final_rehearsal --provider configured

# 실제 시장 SHADOW: 검증된 로컬 계약/비용/위험/증거 설정 필요
& week04/.venv/Scripts/python.exe 'week04/trading/Opportunity Engine/run.py' live `
  --config 'week04/trading/Opportunity Engine/config.local.json' --env-file week02/.env --duration 5400 `
  --llm-shadow --llm-risk-config 'week04/trading/Opportunity Engine/config.local.risk.json' `
  --llm-evidence 'data/week04_decision/current_evidence.json'

# 저장된 실제 시장 관측 SHADOW 재생. 합성 자료는 SHADOW에서 거절한다.
& week04/.venv/Scripts/python.exe -m week04.trading.llm_decision.final_rehearsal `
  --mode SHADOW --provider configured --input '<observations.jsonl>' --config '<settings_used.json>' `
  --risk '<검증한 위험설정.json>' --evidence '<당시 증거스냅샷.json>'
```

재생은 당시 자료로 분석하되 실제 모델 대기시간은 경과한다. 새 호가를 위조해 TTL을 갱신하지 않는다.

| 설정 | 용도 |
|---|---|
| `WEEK04_LLM_PROVIDER` / `RISK_LLM_PROVIDER` | `openai` 또는 `codex_cli`, 기존 설정 재사용 |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | OpenAI 전송기 인증/명시 모델 |
| `CODEX_MODEL`, `CODEX_REASONING_EFFORT`, `CODEX_EXECUTABLE` | 기존 CLI 설정·인증. 모델에 도구 권한 부여하지 않음 |
| `NH_ENV=DEMO`, `NH_APP_KEY`, `NH_APP_SECRET` 또는 기존 token | `--env-file` 또는 기존 week04 환경 로더. REAL 거부 |
| `--llm-risk-config` | CashSpreadRiskPolicy: max loss, min reward/risk, verified instruments/session/cost provenance |
| `--llm-evidence` | 당시 EvidenceSnapshot, 필수 소스 상태 포함 |

`NH_DEMO_ORDER`는 명시적으로 거절한다. 예전 `WEEK04_ENABLE_MOCK_TRADE`를 설정해도 이 브리지에 주문 기능은 생기지 않는다.

## 실행한 테스트와 모델 기록

```powershell
& week04/.venv/Scripts/python.exe -m unittest discover -s 'week04/trading/Opportunity Engine/tests' -v
& week04/.venv/Scripts/python.exe -m pytest week04/tests/test_final_design.py -q
& week04/.venv/Scripts/python.exe -m pytest week04/tests week02/tests -q -rs
```

원본 **66개 통과**. 신규 정본 테스트 **39개 포함**, 전체 `week04/tests week02/tests`는
**331 passed, 1 skipped, 105 subtests passed** (19.00초).
skip은 기존 week02 runner의 WS 경로 부재로 적용 대상이 아닌 테스트다.
전체 출력은 로컬 `data/week04_decision/final_design_unittest.txt`, `final_design_pytest.txt`에 보관했다.
범위: 원본 후보→MarketCard→Stage A/B→ENTER/REJECT/WAIT, WAIT TTL/REJECT disarm,
source·인용·후보 ID, beta 구분, 독립 사례 0, 호가/후보 TTL·skew, 위험 우선,
캐시·원본 메모 보존, 모델 오류·지연, 실제 StreamOpportunity 수신 6건, 민감 정보 마스킹,
후보/근거 순서와 중립 재서술에 대한 코드 정책 불변성. 실제 모델의 문장별 안정성 평가와는 구분한다.
또한 stage한 파일만 추출한 별도 작업 복사본에서 week04 테스트 131개를 통과했다
(이후 정책 불변성 테스트 1개 추가, 실행 코드는 동일). 미추적 로컬 소스에 의존하지 않음을 확인했다.

MOCK 전체 흐름: `d979e7ff129c13e61a6e` → `FOLLOW_QUANT` → `ENTER` → `reviewed_candidate`.
근거 ID는 합성 관측 snapshot의 `mkt_aabbb49306c3c1b6bc6ec6a45ed27cd6`다. 뉴스로 표시하지 않는다.

[실제 모델 판단 원문](examples/final_v1.configured.synthetic.json):

| 항목 | 실제 결과 |
|---|---|
| 설정 모델 / prompt | `codex_cli:gpt-6-astra` / `final-v1.0`; 서버 반환 model 필드는 미제공 |
| Stage A | 11.863초, input 9,999 / output 311 tokens |
| Stage B | 15.726초, input 12,878 / output 508 tokens; reasoning 42 포함 |
| 실제 UTC 완료 | 2026-11-09 01:22:26.815 / 01:22:42.547 |
| 모델 평가 | `conflict=UNKNOWN`, beta/레짐 UNKNOWN, 차트 확대만으로 원인 단정 안 함 |
| 코드 정책 | `FOLLOW_QUANT`, `NO_VERIFIED_STRONG_CONTRADICTION` |
| 적용 결과 | 27.6초 경과로 저장 호가가 오래되어 `REJECT_QUANT:STALE_OR_FUTURE_QUOTE`, ENTER 미적용 |

합성 시각 10:23:01 KST에 elapsed wall time을 더한 재생이며 실제 NH 장중 판단·수익 검증이 아니다.
토큰·시각·모델은 `llm_audit/ledgers/llm_calls.jsonl`, 미제공 usage는 `UNAVAILABLE`이다.
같은 폴더의 `evidence_memos`, `market_cards`, `llm_decisions`, `blocked_reasons`, `reviewed_candidates`는
append-only 원장이다. API key/token/계좌 키, 이메일·전화번호·주민번호 형식을 마스킹한다.

## 실제 SHADOW와 다음 09시 점검

2026-11-09 NH 마스터/모의 REST 재조회에서 11/12 만기를 피하는 **조회용** 다음 월물은
NAVER `A566C000`, 미니코스피 `A056C000`, 두 계약 만기는 2026-12-10이었다.
코드를 마스터에서 선택했으며 운영 코드에 고정하지 않았다. 유동성·NAVER 틱/세션·수수료가 미검증이므로
로컬 `observation_only.config.json`의 미확인 값은 null이다.

실행한 명령:

```powershell
& week04/.venv/Scripts/python.exe 'week04/trading/Opportunity Engine/run.py' live `
  --config 'data/week04_decision/final_design_live/observation_only.config.json' `
  --env-file week02/.env --duration 20 --llm-shadow `
  --output 'data/week04_decision/final_design_live/websocket_shadow'
```

[실제 수신 요약](examples/final_v1.shadow_observation.json): WS 메시지 88건,
`future_stream_message` 32건, 유효 관측/후보/LLM 호출 0건.
거래소 `exch_tm=102440` 대비 로컬 수신 `10:24:39.670404+09:00`인 예시가 있었다.
로컬/서버 시계 차이와 거래소 시각 표현 확인이 필요하다. 원인을 추측하거나 미래 시각 가드를 완화하지 않았다.
차단 기록 때문에 종료코드 1이다. SHADOW 연결·수신은 확인했으나 장중 유효 후보→실제 LLM은 **NOT VERIFIED**다.

다음 장중 확인:

1. DEMO 인증·1회용 WS key·KA/KB 양 종목 구독, NTP/수신 시각/`exch_tm`, 단절·재구독.
2. 마스터 코드·월물·만기, 승수·틱·상품별 세션·수수료·특별장 시간. 11/12 만기일 신규진입 차단 유지.
3. 61개 이상의 선행 완료 분봉과 다음 평가봉. 과거 seed가 없으면 09시에 즉시 후보가 생성되지 않는다.
4. 양 호가 5초 미만, 레그 시각차 2초 이내, 실제 거래량·잔량, 목표 순손익과 손절 한도.
5. 공식 IR 공개 확인, 수집 시각/hash·검증/미확보 상태와 최신 소스 snapshot.
6. 두 모델 호출 합산 지연 30초 이내, 모델 대기 중 최신 호가 유지 여부.

주문·체결·부분체결·한쪽 레그 복구·미체결 취소·계좌 한도·실제 손절/시간청산·당일 잔고 0 확인은
**미구현/NOT VERIFIED**다. 현재 브리지에 보유 포지션 청산을 실행하는 경로도 추가하지 않았다.
