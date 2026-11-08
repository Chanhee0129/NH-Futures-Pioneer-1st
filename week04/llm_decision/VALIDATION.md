# 구현 검증 기록 — 2026-11-08 KST

구현 대상은 LLM Decision Engine과 Quant/실행 경계다. 전략 성과나 기대수익 검증 보고서가 아니다.

## 실행 결과

| 실행 | 실제 결과 |
|---|---|
| `python -m pytest week04/tests -q` | **49 passed**; 필수 T1~T15 포함 |
| `python -m pytest week04/tests tests week02/tests -q -rs` | **299 passed, 1 skipped, 105 subtests passed** (15.18초) |
| 커밋 대상만 추출한 새 환경: `python -m pytest week04/tests week02/tests -q -rs` | **248 passed, 1 skipped, 105 subtests passed** (14.09초); 로컬 전용 연구 테스트는 제외 |
| 같은 새 환경: `python -m week04.llm_decision mock` + NH 마스터 모듈 import | FOLLOW_QUANT, 최신 Mock 재검증 통과, 미추적 파일/ZIP 없이 실행 |
| `python -m compileall -q week04/llm_decision week04/tests` | 성공 |
| `git diff --check` | 오류 없음; Windows CRLF 변환 안내만 출력 |
| `python -m week04.llm_decision mock` | FOLLOW_QUANT, 비용/위험·최신 MOCK 재검증 통과, 주문 0 |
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
`python -m week04.llm_decision.export_examples`로 로컬 런타임의 예시를 다시 내보낼 수 있다.

## 현재 운영 상태와 완료 경계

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
