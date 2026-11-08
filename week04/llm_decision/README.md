# Week04 NAVER LLM Decision Engine

최신 원본 보존형 구현은 [Opportunity Engine/llm_bridge](../Opportunity%20Engine/llm_bridge/README.md)에 있다.
기존 `opportunity_adapter`/`opportunity_demo` 명령은 해당 패키지의 호환 진입점으로 유지한다.

**새로 올라온 Opportunity Engine 연결과 11월 10일 09시 실행은
[OPPORTUNITY_INTEGRATION.md](OPPORTUNITY_INTEGRATION.md)를 먼저 읽는다.**
원본 현금 스프레드 후보를 직접 받으며 일시성·기존 기준 수준·당일 수렴 가정을 평가한다.
선택형 `live --llm-shadow`와 비동기 재검증을 구현했고 기본 live는 시세·후보 생성만 수행한다.

정량 엔진이 통과시킨 NAVER 주식선물–미니코스피200선물 평균회귀 후보를 검토하는 실행 모듈이다.
기본은 MOCK이며 실전 주문 구현은 없다. 기존 `week02/run.py`, `riskcollector/`, NH backend의
신호·주문·복구 코드는 변경하지 않았다. week03은 제공된 ZIP의 프롬프트/Mock 코드만 참고했다.

## 실행

저장소 루트에서 Python 3.10 이상을 사용한다. 개발 환경에서 Python 3.10.11 / Pydantic 2.12.5로 검증했다.

```powershell
python -m pip install -r week04/requirements.txt
python -m pytest week04/tests week02/tests -q

# 저장된 합성 후보 + 결정적 테스트 응답, 네트워크/주문 없음
python -m week04.llm_decision mock
python -m week04.llm_decision mock --scenario positive-guidance
python -m week04.llm_decision mock --scenario required-missing

# 같은 합성 후보를 실제 설정된 모델로 분석. 기존 인증/모델을 재사용한다.
# 응답 지연을 줄이기 위한 현재 프로세스 설정이며 모델 이름은 바꾸지 않는다.
$env:CODEX_REASONING_EFFORT = 'low'
python -m week04.llm_decision mock --provider configured

# NH 공식 마스터 탐색. 코드/월물을 추측하지 않는다.
python -m week04.llm_decision discover

# 실제 NH 모의 서버: 만기물을 제외한 두 계약의 시세·호가만 조회
python -m week04.llm_decision shadow-probe --trade-date 2026-11-12

# 공식 실적자료 링크 탐색 및 검증된 manifest의 자료 수집
python -m week04.llm_decision discover-evidence
python -m week04.llm_decision collect --manifest path/to/verified_sources.json

# 팀원 Quant Engine에서 생성한 현재 유효 후보/증거 스냅샷
python -m week04.llm_decision evaluate --mode SHADOW --provider configured `
  --candidate path/to/candidate.json --evidence path/to/evidence_snapshot.json

# Pydantic 입력 계약을 JSON Schema로 출력
python -m week04.llm_decision schema
```

기본 로그는 `data/week04_decision/mock/<실행ID>/`과 `data/week04_decision/shadow/`에 분리된다.
`--root`로 별도 저장 위치를 지정할 수 있다. 원문·프롬프트·판단·revision·오류·캐시는
기존 `riskcollector.store.Store`의 마스킹 JSONL 저널과 SQLite 인덱스를 재사용한다.
런타임 디렉터리는 Git에서 제외한다. CLI는 검증 오류/만료에서 비정상 종료하고,
VETO/PENDING/위험 차단 같은 정상 업무 결과는 JSON 상태로 반환한다.

## 환경 변수

| 변수 | 처리 |
|---|---|
| `WEEK04_LLM_PROVIDER` | `codex_cli` 또는 `openai`; 없으면 기존 `RISK_LLM_PROVIDER` |
| `CODEX_MODEL`, `CODEX_REASONING_EFFORT`, `CODEX_EXECUTABLE` | 기존 `week02/.env` 또는 프로세스 환경; 모델 미지정 시 기존 Codex 설정 사용 |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | OpenAI 사용 시 기존 환경 설정; 모델 이름은 명시해야 함 |
| `NH_APP_KEY`, `NH_APP_SECRET` 등 | 기존 REST `shadow-probe`는 week02 설정, Opportunity live는 week04/.env 또는 명시적 --env-file 사용 |
| `WEEK04_ENABLE_MOCK_TRADE` | 정확히 `YES`일 때만 모의 실행 어댑터 진입 가능; 기본 미설정/NO |

기존 LLM/REST 명령은 week02 설정을 재사용한다. 새 Opportunity live는 `week04/.env.example`을
복사해 만든 `week04/.env`를 읽으며, 존재하는 파일이나 프로세스의 인증값을 자동으로 덮어쓰지 않는다.
키와 계좌 원문은 모델 입력에 넣지 않는다. 모델에 도구/검색/주문 권한을 부여하지 않는다.
Codex CLI는 기존 frozen-input wrapper의 도구 차단과 예상 밖 도구 이벤트 거부를 적용한다.
기존 CLI wrapper는 호출당 최대 40초, 새 Provider 기본은 35초다. 실패는 기술 오류로 차단하며
FOLLOW_QUANT 또는 PENDING을 만들어 대체하지 않는다. 재시도는 운영자가 새 유효 후보로 수행한다.

## 정책과 독립 위험관리

1. Stage A는 후보 ID·매매 방향·수량 없이 기업 증거와 시장 관측만 받는다. 7개 분석 항목,
   VERIFIED_FACT / SUPPORTED_HYPOTHESIS / UNKNOWN, H1·H2를 모두 반환한다.
2. Stage B는 후보를 결합한다. 확인된 직접 반대 근거가 없으면 FOLLOW_QUANT다.
   수익 확신, 예상 적중률, LLM 기대효용을 요구하지 않는다.
3. VETO에는 검증된 **새** 기업 증거 ID, 실제 원문 인용, 중요한 경제적 의미,
   NAVER 레그 방향과 충돌하는 효과, 보유시간과 겹치는 영향 범위, reason_code가 필요하다.
   알려진 자료를 늦게 받았다는 이유만으로 새로운 구조적 재평가라고 간주하지 않는다.
4. PENDING은 필수 사건/필수 수집 실패에만 허용된다. 필수 자료 검토 후의 일반적인
   미래 불확실성은 코드가 FOLLOW_QUANT로 정규화하며 원래 응답도 감사 로그에 남긴다.
5. 거래비용, 두 레그 목표 순손익, 손절 손실, 손익비, 최대손실, 호가 잔량·스프레드,
   실제 거래승수·호가단위, 당일 청산·계약 만기·계좌·주문가능수량은 코드로 검사한다.
   기존 `QuantCandidate` 계약의 목표/손절은 **체결 가능한 레그 가격**이다.
   새 Opportunity Engine의 현금 스프레드 후보는 별도 어댑터에서 midpoint 기준과 전체 호가 비용을
   그대로 사용한다. 두 가격 계약을 혼용하거나 임의의 레그별 목표 가격을 만들지 않는다.
   비용은 양 레그 `2 × 수량 × (편도 수수료 + 편도 슬리피지 틱 × 틱 크기 × 승수)` 합계다.
   현재 매수 ask/매도 bid로 손익을 계산하므로 스프레드를 비용에 이중 가산하지 않는다.
   슬리피지 예산은 추정이며 실제 체결을 보장하지 않는다.
6. 검증된 조건부 기대손익/위험은 Quant 입력과 provenance로 전달·보존한다.
   없으면 `NOT_ESTIMATED`로 두며 정량 목표·손절 위험 규칙을 적용한다.
7. 응답 만료·알 수 없는 후보/근거·가짜 인용·필수 필드 누락·임의 주문 필드는 검증 오류다.
   오래된 원래 호가를 유지해 분석을 재현하되, `DecisionBridge`는 최신 재검증 성공 전에는
   실행하지 않는다. 응답 중 원래 호가만 노후화했다면 최신 재검증으로 해소할 수 있다.

기본 가드: 호가/계좌 5초, 시장 관측 10초, 계약·비용 확인 24시간, 최대 스프레드 10틱,
최소 누적 거래량 1. 이는 전략 성과로 튜닝한 수치가 아니다. 팀의 검증된 기준으로
`DecisionGuard(...)`를 설정하고, 스프레드 비용·슬리피지 가정과 함께 승인해야 한다.

## Point-in-Time와 수집

`EvidenceBuilder.ingest()`는 실제 런타임의 `first_seen_at`을 기록한다.
`published_at <= asof`와 `first_seen_at <= asof`를 모두 만족하는 버전만 스냅샷에 들어간다.
수정·원문 복원·검증 상태 변경도 새 버전이고, 이전 버전은 당시 시점 조회에 남는다.
`relevant_facts`는 원문에 그대로 있는 발췌만 허용한다. 외부 문서 전체는 데이터다.
`market()`는 Quant 관측을 인용 가능한 MARKET 증거로 저장한다.

`collect()`는 공식 실적·공시·뉴스·컨센서스의 확인된 HTTPS 문서 URL과 공개 시각을 받아
HTML/PDF/text를 수집한다. 날짜만 알고 시각을 모르면 공개 시각을 추측하지 말고 검증 대기로 둔다.
실적 사이트 링크 발견은 발표 시각/자료 내용 검증과 별개다. 2026-11-08 직접 조회 당시
[NAVER 공식 실적 페이지](https://www.navercorp.com/en/investment/earnings)는 2Q 2026이 최신이었다.
2Q PDF 다운로드·텍스트 추출도 확인했다. 3Q 수치나 컨센서스는 생성하지 않았다.

`poll_rss()`는 구성한 뉴스/공시/컨센서스 RSS를 읽는다. 성공했으나 관련 항목이 없는 경우는
`NO_RELEVANT_ITEMS`, 실패는 `FAILED`다. 피드 요약만으로 verified를 부여하지 않는다.
`snapshot_after_polls()`는 required source 실패를 `coverage=INCOMPLETE`로 연결한다.
프로덕션에서는 모든 필수 감시원을 poll 결과에 포함해야 한다. 목록에서 빠진 감시원의 장애는
엔진이 알아낼 수 없다. 뉴스 공급사/DART 컨센서스 라이선스·키·실시간 감시 일정은 아직 설정하지 않았다.

`event()`에 발표 예상시각과 required를 등록한다. 미공개 예정 사건은 SCHEDULED다.
예정시각을 지났는데 검증된 자료가 없으면 PENDING, 정상 수집/검증 후 REVIEWED로 진행한다.
실제 발표 관측 시 RELEASED_MISSING, 다운로드·파싱 실패 시 별도 상태를 기록한다.
공식 발표시각이 바뀌면 확인한 일정으로 event revision을 기록해야 한다.

## 팀원 Quant Engine 연결

현재 팀의 `OpportunityEngine`은 `OpportunityReviewer.review(candidate, config, history, external)`와
`AsyncOpportunityBridge.submit()/poll()`로 직접 연결한다. 현금 스프레드용 비용 가드와
입출력 대응, 적합성 순위는 [연결 안내](OPPORTUNITY_INTEGRATION.md)에 있다.
아래 `QuantCandidate`는 기존 레그별 가격형 인터페이스로 계속 지원한다.

`QuantCandidate`와 `Recheck`는 `decision_schema.py`의 검증 계약이다.
최소 후보는 두 `Leg`(실제 계약·방향·수량·승수·검증된 세션·비용), beta/residual/z-score,
5분·15분 변화, 양쪽 호가와 갱신시각, 예상/최대 보유시간, 목표·손절 레그 가격,
손실 한도·최소 손익비·조건 무효화 기준·quant signal/risk 유효 플래그를 포함한다.
`knowledge_cutoff`는 기존 기업 정보를 이미 알고 있었던 기준시각이다. 후보 생성시각과 혼동하지 않는다.
`candidate_id`는 불변이다. 방향·수량·목표나 최초 시장 관측을 바꾸면 새 ID를 발급한다.

```python
from week04.llm_decision.decision_logger import DecisionLogger
from week04.llm_decision.llm_decision_engine import DecisionEngine
from week04.llm_decision.providers import ConfiguredProvider
from week04.llm_decision.integration import DecisionBridge

log = DecisionLogger("data/week04_decision/shadow")
engine = DecisionEngine(ConfiguredProvider(log), log, mode="SHADOW")
bridge = DecisionBridge(engine, quant=team_quant_adapter)
result = bridge.on_candidate(candidate, evidence_snapshot)
```

`team_quant_adapter.recheck(candidate) -> Recheck`는 **현재** 신호·위험·두 호가·계좌를 조회한다.
`candidate_fingerprint`는 `decision_guard.fingerprint(candidate)`다. 연결/증거금/한도/잔고 평탄/
미체결/계약별 주문가능수량을 모두 확인해야 한다. 과거 LLM 판단이나 캐시 계좌로 대신하지 않는다.
조건부 기대손익 모델이 있으면 `conditional_expected_pnl_krw`, `conditional_risk_krw`,
`estimate_reference`로 연결한다. LLM은 이를 생성할 수 없다.

Quant 후보 또는 중요한 사건에서만 `on_candidate`를 호출한다. 모든 가격 틱에 호출하지 않는다.
캐시는 candidate fingerprint, event ID/버전, content hash/버전, knowledge cutoff,
thesis/model/prompt version에 묶인다. Stage A에는 최초 시장 관측도 포함한다.
같은 입력은 재시작 후에도 재사용하며, SQLite lease로 동시 중복 호출을 막는다.
새 증거의 판단은 이전 decision_id를 `revision_of`로 연결하고 덮어쓰지 않는다.

## 보유 중 판단과 실행 경계

`PositionMonitor.tick(position_id, snapshot)`을 기존 Quant 관리 타이머에서 호출한다.
LLM은 별도 worker에서 실행하므로 손절·보유시간·한쪽 레그 문제의 점검이 기다리지 않는다.
controller는 `latest_position`, `force_exit`, `recover_legs`, `record_exit_recommendation`을 구현한다.
신규 기업 사건이 없으면 모델을 부르지 않는다. KEEP은 기존 규칙 유지, EXIT_RECOMMEND는
검증된 신규 반대 사건에 대한 **두 레그 청산 제안**이다. 실행 여부는 기존 청산 정책이 결정한다.
가격 확대만으로 LLM이 자유롭게 손절을 만든다고 해석하지 않는다.

`MOCK_TRADE`는 모드 + `WEEK04_ENABLE_MOCK_TRADE=YES` + 최신 DEMO 계좌 확인 +
`DemoPairExecutor`의 모의 서버/복구 검증 + 최신 가드를 모두 요구한다.
현재 저장소에는 해당 스프레드의 검증된 두 레그 실행기가 없어 **기본 executor는 None**이다.
기존 단일 상품 `DemoBroker`를 직접 두 번 호출하는 임시 주문 구현은 제공하지 않는다.
팀 실행기는 `submit_pair(candidate, idempotency_key, final_guard)`를 기존 주문 lock 안에서 구현하고,
각 주문 직전 final_guard, 영구 중복 방지, 부분체결·취소·잔고 대사·반대 레그 복구를 보장해야 한다.
`SHADOW`와 `MOCK`는 executor가 있더라도 submit하지 않는다. REAL 계좌·실전 URL은 거부한다.

## 확인한 계약과 남은 검증

2026-11-08 NH 공식 마스터 및 모의 price 응답 직접 조회 결과다. 운영 코드에는 이 코드를 고정하지 않는다.

| 대상 | 11월물 / 최종거래일 | 12월물 / 최종거래일 | 조회 승수 |
|---|---|---|---:|
| NAVER | A566B000 / 2026-11-12 | A566C000 / 2026-12-10 | 10 |
| 미니코스피200 | A056B000 / 2026-11-12 | A056C000 / 2026-12-10 | 50,000 |

출처: [NH 주식선물 마스터](https://apidev.futures.co.kr/guide/master/stk_fut_opt.mst.gz),
[NH 선물 마스터](https://apidev.futures.co.kr/guide/master/fut_opt.mst.gz), 기존 NH `price`/`product-detail`/`price-bid` 읽기 어댑터.
실제 `exp_ym`은 8자리 날짜였고 price의 `lst_trd_dt`와 일치했다.
엔진은 최종거래일 당일 신규 진입을 차단한다. `shadow-probe --trade-date 2026-11-12`는
조회용으로 다음 만기 두 계약을 찾지만 거래 계약을 최종 확정하지 않는다.

미니 선물 product-detail 응답은 일반 주간 08:45~15:45, 최종거래일 08:45~15:20,
호가단위 0.02였다. 해당 응답에 NAVER 개별주식 세션 정보는 없다.
NAVER 세션·호가단위는 별도 공식 자료/API로 확인해 `verified_instrument()`에 넣어야 한다.
정규장/마지막 거래일/휴장일/특별 개장시간을 임의로 공통값 처리하지 않는다.

휴장 시간에 받은 12월물 호가는 최신성이 검증되지 않았고 잔량이 적고 스프레드가 넓었다.
당일 장중 실제 유동성, NAVER 세션·호가단위, 수수료·슬리피지, beta/수량 비율,
계좌 주문가능수량·증거금, 공식 3Q 발표시각·자료·컨센서스, 두 레그 복구와 당일 평탄화를
검증한 뒤에 모의 주문을 연결해야 한다. **NH 모의주문/체결 성공은 검증하지 않았고 주문 0건이다.**

## 파일 역할

| 파일 | 역할 |
|---|---|
| `decision_schema.py` | Pydantic 후보·증거·분석·판단·계좌·포지션 계약 |
| `evidence_builder.py`, `sources.py` | PIT 버전 저장, HTML/PDF/text/RSS 수집, 공식 링크 탐색, 필수 수집 상태 |
| `earnings_analyzer.py` | 방향 비공개 Stage A 프롬프트·근거/가설 검증 |
| `thesis_validator.py` | Stage B, 인용·방향·시간 검증, quant-first 정책 강제 |
| `decision_guard.py` | 비용·손익·유동성·만기·시각·최신 계좌 및 강제청산 우선순위 |
| `llm_decision_engine.py` | 모델 순서·캐시·revision·보유 중 재검토 |
| `providers.py` | 기존 OpenAI Responses/Codex CLI 호출 재사용 |
| `decision_logger.py` | 기존 Store 재사용, 불변 후보 binding, 호출 lease |
| `integration.py`, `position_monitor.py` | Quant 재검증·모의 실행 경계·비동기 보유 관리 |
| `nh_adapter.py` | 기존 NH 인증·마스터 파서·읽기 전용 시세 연결 |
| `mock_candidate.py`, `examples/mock_candidate.json` | 명시적으로 합성인 저장 후보·테스트 모델·재검증 어댑터 |
| `__main__.py` | MOCK/SHADOW·수집·조회·스키마 CLI |
| `export_examples.py`, `examples/validated_decisions.json` | 검토한 합성 입력의 실제/Mock 모델 판단 예시 내보내기 |
| `../tests/test_decision_engine.py`, `../tests/test_boundaries.py` | T1~T15, PIT·캐시·모드·계좌·비동기 위험 우선순위 검사 |

부수 변경: `week04/__init__.py`, `week04/requirements.txt`, `week04/.env.example`,
`week04/README.md` 링크, 루트 `.gitignore`의 새 런타임 제외.
기존 week02 테스트의 기본 날짜만 고정해 일요일 실행 오류를 수정했다. 새 체크아웃에서도 실행되도록
기존 미추적 파일 중 필요한 `riskcollector` 공통 모듈과 NH backend 마스터 파서·필드 정의만 함께 포함했다.
전체 NH 앱·연구 수집기는 포함하지 않는다. 기존 작업 중이던 루트 README, week02/run.py,
그 밖의 결과·연구 파일은 이번 커밋에서 제외한다. T15는 원본 ZIP에서 추출한 작은 합성 Mock fixture와
SHA-256 provenance를 사용하며 ZIP 전체를 배포하지 않는다.

실제 검증 결과와 예시는 [VALIDATION.md](VALIDATION.md)에 기록한다.
모델 구조화 출력은 [OpenAI 공식 문서](https://developers.openai.com/api/docs/guides/structured-outputs)를 확인했고,
사용한 `openai-docs` 스킬 위치는 `C:/Users/hyunj/.codex/skills/.system/openai-docs/SKILL.md`다.
