# 구현 검증 기록 — 2026-11-09 KST

## 별도 llm_bridge 패키지 검증 · 최신

작업 브랜치 `feat/week04-llm-bridge`. 원본 `0f8b83c6`의 계산·후보·웹소켓·비용 검증 코드는 보존했다.
변경 파일/라인, 신규 구성요소, API 점검 항목은 [패키지 보고서](<../Opportunity Engine/llm_bridge/README.md>)에 있다.

| 실제 실행 | 결과 |
|---|---|
| 작업 시작 전 원본 Opportunity Engine unittest | **66개 통과** / 0.224초 |
| 통합 후 같은 원본 unittest | **66개 통과** / 0.266초 |
| `pytest week04/tests/test_llm_bridge.py week04/tests/test_opportunity_integration.py -q` | **44 passed**: 기존 연결 29개 + 신규 15개 |
| `pytest week04/tests week02/tests -q -rs` | **292 passed, 1 skipped, 105 subtests passed** / 16.97초 |
| 커밋 파일만 추출한 새 체크아웃에서 같은 검사 | **292 passed, 1 skipped, 105 subtests passed** / 16.69초; 원본 unittest 66개와 양방향 MOCK도 통과 |
| `python -m llm_bridge --limit 1` / 이전 호환 demo 명령 | FOLLOW_QUANT → ENTER 검토 완료, execution_allowed=false, 주문 0 |
| 실제 설정된 `codex_cli:gpt-6-astra`, reasoning=low | Stage A **26.86675초**, 이후 정책 기본값 FOLLOW_QUANT. 원래 호가 노후로 ENTER 적용 차단 |

실제 모델은 H1/H2 모두 UNRESOLVED, 기준 유효성과 당일 수렴은 NOT_ESTABLISHED로 기록했다.
제공된 합성 입력에서 검증된 새 기업 정보가 없으므로 두 번째 모델 호출을 생략하고
`decision_basis=POLICY_AFTER_LLM_ANALYSIS`로 FOLLOW_QUANT를 적용했다. 모델이 미래 수익을 예측한 것은 아니다.
전체 후보·실제 모델 분석·정책 결정·최신 호가 가드 기록은
[configured_review.synthetic.json](<../Opportunity Engine/llm_bridge/examples/configured_review.synthetic.json>)에 있다.

새 검사는 증거 읽기와 모델 호출을 각각 지연시키면서 원본 StreamOpportunity의 KB 메시지 6개 처리,
실제 응답 처리 시각으로 accept_decision 호출, 후보 이벤트 외 호출 없음, PENDING 중복 응답·만료,
5초 이상 호가 차단, 같은 사건/시장 맥락 캐시와 모델 변경 시 분리, 신규성과 수집 시각 구별,
공개 실적 다운로드 실패, 잘못된 인과·ID 차단, 새 기업 정보가 있을 때 두 단계 유지 등을 포함한다.
초기 실제 호출의 EXPIRED와 잘못 복사된 ID에 대한 ERROR도 실패로 보존했다.
검증된 새 기업 정보가 있는 두 단계 경로의 30초 내 처리와 실제 장중 WebSocket 통합은 남은 검증이다.

---

## Opportunity Engine 연결 추가 검증 · 11월 9일

찬희의 `feat/week04-opportunity-engine@0f8b83c6`을 가져와 현금 스프레드 후보와 연결했다.
내일 09시 우선 범위는 엔진 단독 시세·후보 생성이다. 실행·환경 변수·입출력 계약·변경 파일은
[OPPORTUNITY_INTEGRATION.md](OPPORTUNITY_INTEGRATION.md)에 있다.

| 실제 실행 | 결과 |
|---|---|
| 새 `week04/.venv`: `python -m pytest week04/tests week02/tests -q -rs` | **277 passed, 1 skipped, 105 subtests passed** / 12.56초 |
| 커밋 대상만 추출한 새 체크아웃에서 같은 회귀 검사 | **277 passed, 1 skipped, 105 subtests passed** / 14.95초; 원본 엔진 66개와 연결 demo도 통과 |
| `python -m unittest discover -s "week04/trading/Opportunity Engine/tests" -q` | **66 tests OK** |
| 새 연결 테스트 `week04/tests/test_opportunity_integration.py` | **29 passed**, 위 277개에 포함 |
| `Opportunity Engine/run.py demo` | 200개 합성 봉, 양방향 후보 2개·검토 완료 2개, 주문 0 |
| `python -m week04.trading.llm_decision.opportunity_demo` | 원본 양방향 후보 각각 FOLLOW_QUANT, native 재검증 2건, 주문 0 |
| `opportunity_demo --provider configured --limit 1`, `CODEX_REASONING_EFFORT=low` | 실제 `codex_cli:gpt-6-astra` 호출, Stage A timeout → **EXPIRED**, 검토 적용 0·주문 0 |
| `Opportunity Engine/preflight.py --config ...config.example.json --trade-date 2026-11-10` | 미입력 계약 필드·인증을 보고하며 차단, 네트워크 0. 별도 환경 websockets 15.0.1 및 asyncio 검사 통과 |

새 환경에는 Python 3.10.11, Pydantic 2.14.3, pytest 9.2.0, websockets 15.0.1을 설치했다.
기존 전역 websockets 16.1.1은 변경하지 않았다. Windows 기본 인코딩에서 기존 pip가 한국어 주석을
읽지 못하는 문제가 있어 설치 명령에 `-X utf8`을 사용했다. 원본 테스트 1개는 Python 3.10의
basic ISO 만기 날짜 파싱 차이 때문에 실패했으며 명시적 `strptime` 호환 처리 후 통과했다.

추가 테스트는 방향 비공개, 정확한 5/15분 잔차 변화·누락 null, 현금 스프레드 비용 산술,
두 방향의 계약/수량/목표 보존, 당일 수렴 근거와 순위, 가짜 ID·가격만의 구조적 단정 거부,
필수 자료 PENDING 및 복구 revision, 후보 내용 불변성·중복 재사용, worker 지연 중 시세 처리,
응답 만료·연결 끊김·최신 시세/손실 한도 우선, SHADOW/MOCK_TRADE 경계와 기본 live opt-in을 검사한다.
기존 필수 T1~T15도 계속 통과한다.

합성 후보 `d979e7ff129c13e61a6e`의 결과는 FOLLOW_QUANT /
`QUANT_ELIGIBLE_UNCONTRADICTED`였고, 실제 저장된 MARKET 근거 ID는
`ev_ac807cb975ce2b8328862d40aab55316`이다. 기업 반대 근거 ID는 빈 배열이다.
수렴 가능성과 소요시간은 NOT_ESTABLISHED이며 확률을 만들지 않았다.
원본 엔진의 검토 완료에는 이 MARKET 출처를 전달했다. 이는 실제 NAVER 뉴스나 수익 보장이 아니다.
전체 구조화 예시는 [opportunity_review.synthetic.json](examples/opportunity_review.synthetic.json)에 있다.

현재 MOCK 연결은 검증 완료다. 선택형 SHADOW는 코드·오프라인 검증 완료이며 **장중 WebSocket+LLM
실데이터 통합 성공을 주장하지 않는다.** 기존 REST read-only 검증은 아래 기록과 같다.
MOCK_TRADE·실전 주문은 연결하지 않았다. 현금 스프레드 실제 포지션/주문/복구 연결, 장중 유동성·세션·수수료,
실시간 증거 수집 설정, 그리고 30초 안의 모델 처리시간은 남은 검증이다. 이번 실제 모델 지연을
TTL 연장이나 가짜 최신 호가로 숨기지 않았다.

---

## 최초 LLM 구현 검증 · 11월 8일

구현 대상은 LLM Decision Engine과 Quant/실행 경계다. 전략 성과나 기대수익 검증 보고서가 아니다.

## 실행 결과

| 실행 | 실제 결과 |
|---|---|
| `python -m pytest week04/tests -q` | **49 passed**; 필수 T1~T15 포함 |
| `python -m pytest week04/tests tests week02/tests -q -rs` | **299 passed, 1 skipped, 105 subtests passed** (15.18초) |
| 커밋 대상만 추출한 새 환경: `python -m pytest week04/tests week02/tests -q -rs` | **248 passed, 1 skipped, 105 subtests passed** (14.09초); 로컬 전용 연구 테스트는 제외 |
| 같은 새 환경: `python -m week04.trading.llm_decision mock` + NH 마스터 모듈 import | FOLLOW_QUANT, 최신 Mock 재검증 통과, 미추적 파일/ZIP 없이 실행 |
| `python -m compileall -q week04/trading/llm_decision week04/tests` | 성공 |
| `git diff --check` | 오류 없음; Windows CRLF 변환 안내만 출력 |
| `python -m week04.trading.llm_decision mock` | FOLLOW_QUANT, 비용/위험·최신 MOCK 재검증 통과, 주문 0 |
| `mock --scenario required-missing` | PENDING / MATERIAL_EVENT_UNAVAILABLE, 모델 호출 없이 차단 |
| `mock --provider configured` | 실제 Codex Stage A/B 완료, FOLLOW_QUANT |
| `mock --provider configured --scenario positive-guidance` | 실제 Codex Stage A/B 완료, 근거 검증된 VETO |
| `discover` | NH 공개 마스터 다운로드·기존 파서로 12개 관련 주간 선물 행 확인 |
| `shadow-probe --trade-date 2026-11-12` | NH DEMO 인증·price·product-detail·두 price-bid 조회 성공, 주문 0 |
| `discover-evidence` | NAVER 공식 실적 링크 탐색 성공; 2Q PDF 다운로드(197,722 bytes)·텍스트 추출(9,528자) 별도 확인 |

건너뛴 기존 테스트는 `week02/tests/test_early_exit_diagnostics.py:207`이다.
해당 runner에 WebSocket/access-key/resubscribe 경로가 없어 적용 대상이 아니라는 기존 skip다.
초기 전체 실행에서는 기존 `test_preview_and_schedule_unchanged`가 오늘이 일요일인 탓에 실패했다.
테스트에 `--date 20261030`을 명시하여 해결했으며 거래 실행 로직은 바꾸지 않았다.
Ruff는 현재 Python 환경에 설치되어 있지 않아 실행하지 못했다. 위 구문 검사·pytest 결과와 구분한다.

## 필수 정책 테스트

| ID | 확인 내용 | 통과 결과 |
|---|---|---|
| T1 | 새 관련 정보 없음 | FOLLOW_QUANT |
| T2 | 실적 검토 완료, 직접 반대 근거 없음 | FOLLOW_QUANT |
| T3 | 일반적인 미래 불확실성으로 모델이 PENDING | 코드가 FOLLOW_QUANT로 정규화, 원래 출력 보존 |
| T4 | 검증된 신규 정보와 방향·시간 충돌 | VETO, 실제 존재하는 evidence_id 인용 |
| T5 | 공개된 필수 자료 미확보 | PENDING, 불필요한 LLM 호출 없음 |
| T6 | 긍정 실적과 가격 하락 | H1/H2 유지, 근거 없는 인과 확정 거부 |
| T7 | 손절 미도달 상태의 가격 확대 | KEEP, 가격만으로 LLM 호출/가설 실패 없음 |
| T8 | Quant 위험 실패 | 모델 호출 전 하드 차단 |
| T9 | LLM 응답 중 후보 만료 | EXPIRED, submit 호출 없음 |
| T10 | 없는 근거 ID | 검증 ERROR, decision 없음 |
| T11 | 같은 사건 반복 및 엔진 재생성 | 원래 evidence/analysis/decision 재사용 |
| T12 | 보유 중 새로운 중대 반대 정보 | EXIT_RECOMMEND, 이전 판단 revision 연결 |
| T13 | KEEP 뒤 정량 손절 | FORCE_EXIT 우선 |
| T14 | 한 레그 체결 + 손절 동시 | 기존 controller의 recover_legs 우선 |
| T15 | 실제 week03 ZIP의 합성 Mock ABSTAIN 분기 재실행 | 새 정책 FOLLOW_QUANT; Quant 무효 후보는 계속 BLOCKED |

T15는 원본 `week03/src/llm/mock.py`를 ZIP에서 추출한 fixture로 실행하며 원문 SHA-256을 검사한다.
ZIP 없이 새 체크아웃에서도 실행된다. 기존 분기는 documents=[]이면
ABSTAIN, 설명은 전이 메커니즘이 검증되지 않았다는 합성 테스트 문구다. 실제 week03의 모든
ABSTAIN 원인이 가격 불확실성이었다거나, 과거 원유 후보가 정량적으로 유효했다는 뜻은 아니다.

추가 검사는 PIT 지연 수집·수정/복원 버전·동일시각 상태 회복, 필수 수집 실패와 빈 피드의 구분,
방향 비공개, 허위 인용·미래시각·임의 수량 필드 거부, 비용 산술, 만기·낡은 호가·최신 계좌,
모델 버전 캐시 분리·동시 lease, MOCK_TRADE opt-in·실전 URL 거부,
LLM worker가 막혀도 별도 위험 타이머가 즉시 청산을 호출하는 경계를 검사한다.

## 실제 모델 호출과 판단 예시

기존 설정의 **codex_cli:gpt-6-astra**를 사용했다. 서버가 반환한 고정 모델 snapshot 확인은
CLI 인터페이스에서 제공하지 않으므로 모델 식별 근거는 요청 설정이다.
첫 시도는 기존 xhigh 설정/35초 제한에서 정상 완료하지 못해 ERROR로 차단됐다.
모델 이름을 유지한 채 현재 프로세스의 `CODEX_REASONING_EFFORT=low`로 실행한 두 사례는
Stage A와 B 모두 정상 완료했다. `week02/.env`와 사용자 전역 설정은 바꾸지 않았다.

```json
{
  "case": "configured model / no new firm-specific information",
  "action": "FOLLOW_QUANT",
  "reason_code": "NO_VERIFIED_CONTRADICTION",
  "contradicting_evidence_ids": [],
  "requires_quant_recheck": true
}
```

```json
{
  "case": "configured model / SYNTHETIC positive guidance vs short NAVER",
  "action": "VETO",
  "reason_code": "MATERIAL_GUIDANCE_CHANGE",
  "contradicting_evidence_ids": ["ev_6fa74e7c52db451fd742c691c9dfe9a3"],
  "market_evidence_id": "ev_e10722ba5849155298878b8280cfcfdd",
  "priced_in_assessment": "NOT_ESTABLISHED",
  "requires_quant_recheck": true
}
```

두 번째 자료의 “가이던스 50% 상향”은 **명시적인 합성 테스트 내용이며 실제 NAVER 실적이 아니다.**
VETO는 원문 그대로의 인용, UP 효과와 SELL NAVER의 충돌, 10분 보유기간과 겹치는 영향 시간대를
구조화해 통과했다. 모델은 가격 확대만으로 거부했다고 주장하지 않았다.

실제 모델 호출 시간 동안 최초 호가가 오래되어 응답 시 가드는 BLOCKED를 기록했다.
FOLLOW 사례는 최신 Mock Quant/호가/계좌 재검증 후 `SHADOW_ONLY`로 종료했다.
VETO 사례는 그대로 차단했다. 실제 NH 시세로 가상 호가를 대체한 거래 검증은 아니다.

전체 구조화 예시는 [examples/validated_decisions.json](examples/validated_decisions.json)에 있다.
이 파일은 검토한 합성 입력 판단만 내보낸 것이며 비밀정보/계좌/원문 HTTP 로그는 포함하지 않는다.
`python -m week04.trading.llm_decision.export_examples`로 로컬 런타임의 예시를 다시 내보낼 수 있다.

## 최초 구현 당시 운영 상태와 완료 경계 (11월 8일)

| 모드 | 상태 |
|---|---|
| MOCK | 저장 후보·결정적 응답·실제 모델 호출·최신 재검증 실행 완료 |
| SHADOW | 실제 NH read-only 연결·계약·호가 조회 완료. `WAITING_FOR_QUANT_AND_VERIFIED_SESSION` |
| MOCK_TRADE | 비활성, 두 레그 실행기 미연결. 가짜 executor로 게이트만 단위 테스트 |
| 실전 주문 | 경로 없음, REAL 계좌/실전 URL 거부 |

NH 조회에서 11월물 둘 다 최종거래일 2026-11-12, 다음 12월물 둘 다 2026-12-10을 확인했다.
SHADOW 조회 후보는 마스터에서 찾아낸 NAVER `A566C000`, 미니코스피 `A056C000`이었다.
최초 조회된 마지막 체결 누적 거래량은 각각 1,093 / 6,516, 조회 호가는 각각
190,300/192,400 및 781.24/782.26이었다. **휴장 시간의 잔존 응답이므로 실시간 유동성으로 인정하지 않았다.**
이 코드와 관측치를 주문 설정에 하드코딩하지 않는다.

남은 검증은 실제 Quant Engine 후보·beta/수량 비율, NAVER 개별 세션/호가단위·특별장일,
장중 양 레그 유동성·수수료·슬리피지·계좌 주문가능수량, 공식 3Q 발표시각/자료와 컨센서스,
두 레그 주문/부분체결 복구/당일 잔고 평탄화다. 실제 모의주문은 전송하지 않았다.

팀원 연결은 `QuantCandidate -> DecisionBridge.on_candidate()`와
`QuantAdapter.recheck() -> Recheck`, 보유 관리는 `PositionMonitor.tick()`이다.
세부 계약·환경 변수·전체 파일 목록은 [README.md](README.md)에 있다.
