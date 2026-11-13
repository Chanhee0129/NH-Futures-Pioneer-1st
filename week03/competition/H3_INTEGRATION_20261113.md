# H3 (Polymarket + Claude) 실전 통합 복구 — 2026-11-13

- 브랜치: `fix/week03-h3-integration`
- 기반: `7e3897a` (`fix/week03-h3-failclosed-budget`) ← `a9fbe8b` (`feat/week03-competition-polymarket-h3`)
- H1 대회 기준선 `feat/week03-competition-saed-mgc-mcl` (`b43832b`)은 변경하지 않음
- **NH DEMO 주문 0건, 실계좌 주문 0건.** NH 접속은 읽기 전용 조회(분봉·호가·계좌·preflight)뿐입니다.
- 근거 자료: `results/h3_integration_20261113/`

## 1. 7e3897a 수정 사항이 실제 실행 경로에 반영됐는지

| 항목 | 실제 경로 | 근거 |
|---|---|---|
| `gamma_collector check` fail-closed | `competition_day.ps1 -H3`가 이 명령의 종료 코드만 봄 | `tests/test_ops_fixes.py`: 스크립트 줄을 Windows PowerShell에서 실행 |
| Claude PARTIAL 캐시 | `event/runner.Run.request_views` → `TransmissionAnalyst.request` | E2E G: 160분에 2회 호출 (유효 120분) |
| 10/20/40분 재시도, 시장당 3회 | 같은 경로 | E2E G-timeout: 3회 후 `retry_limit` |
| 잘못된 market_id 응답 무효 | `validate` → `view()` | E2E F: `CD_LLM_MARKET_ID_MISMATCH` |
| 예산 소진 중복 호출 방지 | `request` + 시장별 1회 기록 | `test_ops_fixes.py` |

## 2. Gamma 데이터

- **수집기 상태:** 10:28:45 KST에 커밋 `b5a523d` 스냅샷(`D:\PycharmProjects\nh-h3-runtime\b5a523d`)으로 재시작했고 `--out D:\PycharmProjects\nh-polymarket-gamma`를 씁니다. 17개 시장 모두 열림, 오류 0입니다. 같은 폴더에서 이전 수집기를 STOP 파일로 정상 종료한 뒤(10:27:38, 44회 수집, 오류 0) 시작했습니다.
- **잠금:** `collector.lock`은 OS 파일 잠금이라 프로세스가 죽으면 풀립니다. 파일을 지우지 않습니다. `recover-markets`는 같은 잠금을 잡기 때문에 다른 수집기가 돌고 있으면 거부합니다(테스트 있음).
- **손상된 줄:** 이제 격리합니다(`event/gamma.py`).
  - 깨진 JSON, 미래 시각, 시간대 없는 시각은 `quarantine` 목록과 카운터에 남고, 그 뒤 줄은 계속 읽습니다.
  - 격리된 줄이 끼어 있는 변화 구간은 불완전으로 보고 계산하지 않으므로 WAIT가 됩니다.
  - 중복·역순 관측과 범위를 벗어난 확률은 카운터에 기록합니다.
  - 실행기는 `gamma_quarantine.jsonl`과 `GAMMA_LINE_QUARANTINED`를 남기고, health에 `gamma_reader` 카운터를 넣습니다.
- **재부팅 후 복구:** `scripts/gamma_recorder_autostart.cmd`(로그온 시 시작). 등록 명령은 파일 안에 있으며, 시스템 설정이라 운영자가 직접 등록합니다.

## 3. 15개 → 13개 시장

09:43 재시작 때 실제로는 **4개가 빠지고 2개가 새로 들어왔습니다**(처음 보고한 "2개 누락"은 틀렸고 바로잡았습니다).

| market_id | 질문 | Gamma 상태 (10:20 조회) | 처리 |
|---|---|---|---|
| 3215007 | Fed 12월 금리 동결 | 활성·미종료·만기 12/9, 유동성 35만 | 복구 |
| 4906129 | 이란 봉쇄 해제 2027-03 | 활성·미종료, 유동성 14만 | 복구 |
| 5087228 | 미-이란 호르무즈 합의 | 활성·미종료, 유동성 13만 | 복구 |
| 6831497 | 미-이란 휴전 | 활성·미종료, 유동성 11만 (밤사이 7pp 변동) | 복구 |
| 3215012 | Fed 2027-01 동결 (신규) | 활성 | 유지 |
| 4906128 | 이란 봉쇄 해제 11/30 (신규) | 활성, 만기 12/1 | 유지 (만기 시 EXPIRED로 제거) |

- **원인:** 종목별 상위 8개 선정의 순위(유동성 기준)가 바뀌는데, 재시작 때 기존 목록을 불러오지 않았습니다.
- **수정:** 재시작 시 `markets.json`을 복원하고, 시장은 CLOSED / INACTIVE / EXPIRED 사유를 기록할 때만 뺍니다.
- **시계열:** 시장 id별로 따로 저장하며, 다른 id끼리 이어 붙이지 않습니다. 빠졌던 동안은 관측 공백으로 남습니다.

## 4. H3 진입 검사

| 확인 항목 | 위치 | WAIT 사유 |
|---|---|---|
| 1. market_id·question 일치 | 관측 id, Claude가 분석한 질문 = 현재 질문 | `B_MARKET_ID_MISMATCH`, `CD_LLM_QUESTION_CHANGED`, `CD_LLM_MARKET_ID_MISMATCH` |
| 2. 활성·미종료·미만기 | markets.json `end_date`, 관측 `closed` / `active` | `B_MARKET_EXPIRED`, `B_MARKET_END_UNKNOWN`, `B_MARKET_CLOSED_OR_INACTIVE` |
| 3. YES 확률 | `outcomes[0] == Yes`일 때만 `prices[0]` 사용 | `B_OUTCOME_NOT_YES` |
| 4. 5/10/20/60분 과거 관측 | 시작점 90초 이내, 관측 비율 60% 이상, 격리 공백 없음 | `A_NO_PAST_OBSERVATION`, `A_coverage` |
| 5. 지금 유효한 변화인가 | 마지막 움직임이 300초 이내 **이고** 300초 전에는 임계값 미달 | `A_MOVE_NOT_FRESH`, **`A_EVENT_ALREADY_SEEN`** (신규) |
| 6. 호가·유동성·최신성 | 관측 150초 이내, Gamma 스프레드 4pp 이하, 유동성 2만 USD 이상 | `B_OBSERVATION_STALE`, `B_EVENT_SPREAD_WIDE`, `B_EVENT_LIQUIDITY_LOW` |
| 7. 선물과 관련성 | Claude relevance = DIRECT | `CD_LLM_RELEVANCE_*` |
| 8. 경제적 전달 경로 | transmission_clear, LONG/SHORT, 불확실성 HIGH 아님, 인용 근거 id 존재 | `CD_LLM_*` |
| 9. 비용·위험 | 같은 구간 선물 방향 확인(E), 보상/비용 2 이상(F), 손실 한도·쿨다운·주문 직전 점검(G) | `E_*`, `F_*`, 주문기 거부 |
| 10. H1 충돌 | 같은 봉 반대 방향이면 둘 다 거래 안 함, 같은 방향이면 순위상 H1 | `H1_H3_CONFLICT`, `SIGNAL_NOT_TRADED` |

"과거 변화를 새 신호로 재사용하지 않는다"는 두 겹으로 막습니다. 신선도 검사(마지막 움직임 300초 이내)와, 새로 넣은 "300초 전에는 임계값 미달"(`A_EVENT_ALREADY_SEEN`)입니다. 11/12 밤 실제 데이터에서 5회 작동했습니다.

## 5. Claude와 주문의 연결

- **Claude의 역할:** 방향(YES가 오를 때 금·원유가 오르는지)과 관련성만 판단합니다. 수량은 정하지 않습니다(`max_contracts` = 1).
- **구조화 기록:** 결정 로그 `claude_view`에 다음을 남깁니다. 모델 스키마는 검증된 기존 것을 그대로 씁니다.
  - market_id, event_summary, affected_asset, direction_if_yes_rises, expected_direction
  - transmission_mechanism, supporting_evidence, counter_evidence, confidence, valid_until, analysed_question
- **근거 없는 방향:** UNKNOWN이거나, 경로가 불명확하거나, INDIRECT/NONE이거나, 불확실성이 HIGH이거나, 인용 근거가 없으면 사용 불가입니다.
- **PARTIAL·실패:** 사용 가능한 자산만 승인하고, 나머지는 `CD_LLM_*`로 WAIT합니다.
- **승인 이후:** 선물 확인(E)과 비용(F), 그리고 주문기·브로커의 위험 점검을 모두 통과해야 주문 후보가 됩니다.

## 6. E2E (실제 실행 루프, 가짜 브로커)

`tests/test_h3_e2e.py` 24건은 모두 다음 경로를 그대로 탑니다. `event/runner.Run.loop` → GammaReader → H3Engine → 실제 TransmissionAnalyst(모델 응답만 가짜) → `select()` → `TradeMachine` → 스크립트 브로커 → 계좌 평탄 확인.

| 시나리오 | 결과 |
|---|---|
| A 확률 하락 + Claude(인상→금 SHORT) → LONG 체결 | 통과, `claude_view` 구조 확인 |
| B 확률 상승 → SHORT 체결 | 통과 |
| C UNKNOWN / NONE / 경로 불명확 | 주문 0 |
| D 수집 중단 (관측 180초 초과) | WAIT, 주문 0 |
| E 만기·종료·비활성·YES 아님·만기 미상 | WAIT, 주문 0 |
| F 다른 시장 응답 | WAIT, 재시도 제한 |
| G 타임아웃 / PARTIAL | 백오프 3회 / 유효기간 캐시, 주문 0 |
| H 같은 방향 H1+H3 | H1 1건만 체결, H3는 `SIGNAL_NOT_TRADED` |
| I 반대 방향 | 둘 다 차단, `conflicts.jsonl`에 두 신호 기록 |
| J 깨진 Gamma 줄 / H3 예외 | 격리·`H3_ERROR` 기록, **H1은 체결** |
| K 중복 관측·같은 이벤트 | H3 주문 1건, `A_EVENT_ALREADY_SEEN` |
| L 거절·부분체결·STOP·17:55 | 모두 계좌 평탄 |

**실제 데이터** (`results/h3_integration_20261113/`, `scripts/h3_real_event_replay.py`):

- **Gamma 녹화 재생** (11/12 17:05~11/13 10:17, 623회 관측, 실제 Claude 응답 13개, 약 0.11 USD):
  - H3 후보는 1건입니다. 11/12 23:08 MGC LONG, 3215009(Fed 50bp 이상 인상)의 YES가 5분에 −3.75pp.
  - Claude 판단은 "인상 확률이 오르면 금 SHORT"였으므로, 하락은 LONG입니다. 선물도 +1.28bp로 같은 방향이었습니다.
- **S2:** 위 실제 이벤트를 실제 실행 루프에 넣었습니다. H3 LONG이 주문되어 체결됐고, 손절(−73)로 끝나 계좌가 평탄해졌습니다. 같은 구간에서 H1도 실제 분봉으로 1건 체결(+82)했습니다.
- **S0/S1:** 11/12 15:42~18:00 실제 분봉에서 H1 러너와 H3 실행기의 H1이 같은 13개 신호(실거래 로그와도 13/13)와 같은 5건 거래(진입 분·청산 사유·손익)를 냈습니다.

## 7. 실행 후보

| | A. H1_ONLY | B. H1_PLUS_H3 |
|---|---|---|
| 브랜치 | `feat/week03-competition-saed-mgc-mcl` `b43832b` (변경 없음) | `fix/week03-h3-integration` (이 브랜치) |
| 실행기 | `python -m week03.competition demo` (H1 러너) | `python -m week03.competition.event.runner --hypotheses H1,H3` |
| 명령 | `competition_day.ps1 -Orders` | `competition_day.ps1 -Orders -H3` (H3 브랜치 체크아웃에서) |
| 설정 | `config/default.json` (config hash `4b694355ffa7`) | 같은 파일, 같은 해시 + `config/h3.json` |
| H1 | edge.json live_params | **같은 live_params** (이 브랜치에서 수정) |
| Claude | H1 신호 SHADOW 리뷰 (주문에 영향 없음) | H3 전달 경로 판단만. H1 SHADOW 리뷰는 없음 |
| 위험·종료 | 1계약, −150, 1억, 연속 3패, 일 6회, 17:50 / 17:55 / 18:00 | 동일 |

- **H1 코드:** strategy / execution / market / preflight / review와 `default.json`은 기준선과 같습니다(`git diff b43832b b5a523d`에서 변경 없음).
- **H3가 준비되지 않았을 때:** 스크립트의 수집기 점검이 실패하면 H3 실행 전에 멈춥니다. 이때 `-H3` 없이 다시 실행하면 H1만 돕니다. 자동 전환은 없습니다.

## 8. 실행 전 조건

| 항목 | 상태 |
|---|---|
| VPN | 해제됨 (10:24 기준 이더넷만, Polymarket geoblock은 KR 451) |
| VPN 해제 후 NH 통신 | 로그인 0.19초, REST 중앙값 0.078초 (VPN 경유 때 0.31초) |
| PC 시계 | **미동기화, 0.98초 늦음.** time.google / bora / pool / windows 4개 서버에서 같은 값 |
| QUOTE_TTL | 40회 중 25회 거부 (전부 호가 시각 > PC 시계). 시계 정상화 전에는 우회하지 않음 |
| preflight | 시계 정상화 후 다시 실행 필요 (09:49에는 호가 신선도 BLOCK) |

## 9. 판정

**TECH_GO: 아직 아님 (PENDING_CLOCK)**

| 조건 | 상태 |
|---|---|
| Gamma 수집 정상 | ✅ 17개 시장, 연속 수집, 오류 0 |
| 시계·호가 신선도 | ❌ 시계 0.98초 지연 → QUOTE_TTL |
| H3 이벤트 검증 | ✅ E2E 24건, 실제 데이터 재생 |
| Claude 호출 예산 통제 | ✅ |
| 실제 H3 신호 → 가짜 주문 | ✅ 11/12 23:08 이벤트 (S2) |
| H1 회귀 | ✅ 전체 1,583건 통과, H1 동등성 13/13 |
| 주문 0건 | ✅ |
| preflight 통과 | ❌ 시계 정상화 후 재실행 필요 |

**EDGE_VERIFIED: INSUFFICIENT**

- 실제 이벤트 후보는 한 번뿐이고, 그나마 재생상 손절이었습니다.
- 그 결과가 손익을 개선했다는 독립적 증거는 없습니다.
- H3 엣지는 UNVERIFIED입니다. TECH_GO가 되더라도 수익 근거는 아닙니다.
