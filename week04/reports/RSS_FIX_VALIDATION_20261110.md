# RSS 수정 및 NH DEMO 검증 — 2026-11-10

## A. 최종 판단

**코드 수정·회귀·공식 RSS/HTML·실제 Claude 사건 분석은 완료. NH DEMO 주문·체결·청산은 미검증.** 주문 성공을 만들기 위해 신호·호가·위험 기준을 변경하지 않았다.

- 작업 브랜치: `fix/week04-error-fix`, 수정 기준 `223fff63ada4df06cd9b702d5e8884ed1e4a1a61`.
- 원래 작업 폴더의 `feat/week04-claude-sonnet@2a51284`, README·week02 사용자 수정, 미추적 자료를 보존하고 별도 `nh-week04-rss-fix` worktree에서 작업했다.
- 전체 **828 passed / 0 failed / 491 subtests passed**. 요구된 부분 회귀 **215 passed / 64 subtests passed**.
- 실제 Claude Sonnet 5.5: **사건 분석 1회 성공**, 동일 메모 재사용 확인. 실제 후보에 대한 두 단계 검토 성공과 구분한다.
- 실제 NH 서버 주문 0건. 실계좌 접근·주문 경로 사용 없음.
- 이번 실행의 실측 메타데이터와 합성 candidate 추적은 [검증 JSON](../validation/rss_fix_20261110.json)에 기록했다. 원문 HTML, 인증 파일, 계좌 원장, 전체 실행 로그는 커밋하지 않았다.

## B. 원인과 수정

기존 `_feed()`는 RSS의 UTC를 올바르게 해석했지만 미래 시각이면 기사 HTML을 확인하기 전에 예외를 발생시켰다. `_newsroom_publication()`에 이미 시간대 충돌 검사가 있었어도 도달할 수 없었다. 도달한 경우에도 잘못 표기된 더 늦은 RSS 시각을 유지했다. `poll_once()`의 소스 전체 예외 처리 때문에 한 기사 실패가 정상 기사 검증까지 중단했다. 따라서 날짜 파서 자체의 오류와는 다르다.

| 변경 파일·함수 | 수정 내용 |
| --- | --- |
| `llm_decision/live_evidence.py::_newsroom_publication` | 공식 RSS/기사 URL, 동일 벽시각의 UTC/+09:00, 정확한 9시간 차이, HTML 내부 시각 일치를 확인 |
| `live_evidence.py::_verify_document` | 본문·정확한 제목을 확인한 시간대 충돌만 복구. 복구 후에도 미래 시각이면 거절. 실제 증거 ID·버전·first_seen 감사 기록 |
| `live_evidence.py::_feed`, `_quarantine`, `poll_once` | 발견과 검증을 분리. 기사 단위 격리, 정상 기사 계속 처리. COMPLETE/PARTIAL/FAILED 및 개수 기록 |
| `llm_decision/sources.py::snapshot_after_polls` | 필수 PARTIAL/FAILED/알 수 없는 상태는 INCOMPLETE. 정상 빈 피드는 수집 실패와 구별 |
| `llm_decision/evidence_builder.py::ingest` | UTC 정규화 발행 시각을 버전 서명에 포함. 발행 시각만 바뀌어도 새 버전, 이전 기록은 보존 |
| `Opportunity Engine/opportunity/decision_runtime.py::poll` | 기존 `decision_provider_failed` 집계 감사 이벤트를 상세 오류 분류와 함께 보존. 차단 횟수는 한 번만 증가 |
| `tests/test_live_evidence.py` | 기존의 ‘잘못 표기된 늦은 RSS 시각 보존’ 기대값을 요청된 검증 복구 정책으로 변경. 실제 수집 시각 보존 검사는 유지 |
| 신규 `tests/test_rss_timestamp_recovery.py` | 16개 독립 회귀 사례 |
| `Opportunity Engine/tests/test_claude_pipeline.py` | 복구 → 두 단계 검토 및 미래/부분 실패 → 호출·주문 0건의 3개 통합 사례 추가 |
| `README.md`, `PIPELINE_RUN.md`, 이 문서·검증 JSON | 실행 환경, 감사 필드, 실측 범위 및 제한 기록 |

`OpportunityEngine`의 계산·후보 생성·베타·계약 수·거래비용, 웹소켓 수신, 주문·부분체결 복구·청산 로직은 변경하지 않았다. `run.py`도 변경하지 않았다. H1/H2/H3, 결정론적 FOLLOW_QUANT/VETO/PENDING, 30초 후보 TTL, 5초 호가 TTL, 2초 레그 시차, 최신 계좌·호가·비용 재검증은 유지했다.

발행 시각 복구는 실제 관측 시각을 과거로 옮기지 않는다. 각 버전은 `max(published_at, first_seen_at) <= decision_time`일 때만 사용할 수 있다. 같은 내용을 재수집해도 동일 버전의 first_seen은 바뀌지 않는다. 수정된 버전은 수정 내용을 실제 확보한 시각부터 사용한다.

## C. 검증 결과

### 회귀·통합

Python 3.12.10, 저장소 `Opportunity Engine/requirements.txt`의 의존성을 별도 가상환경에 설치했다. 초기 Python 3.10 환경에는 PyYAML이 없었고 `Z`/기본 ISO 날짜 해석 차이도 있었다. 엔진 계산을 고쳐 이를 숨기지 않고 Python 3.11 이상을 실행 기준으로 명시했다.

| 실행 | 결과 |
| --- | --- |
| 수정 전, 요청된 테스트 명령 | 193 passed, 3 failed, 64 subtests passed |
| 원격 원본 223fff6을 별도 추출해 Python 3.12 전체 재현 | 806 passed, 3 failed, 491 subtests passed |
| 수정 후, 요청된 테스트 명령 | 215 passed, 64 subtests passed |
| 수정 후, week04 + Opportunity Engine 전체 | **828 passed, 491 subtests passed, 실패 0** |
| 신규 RSS 및 Claude HTTP 경계 통합 묶음 | 26 passed (신규 사례와 기존 Claude 경로 포함) |

기존 실패 3개는 invalid JSON, invalid schema, timeout 경로의 감사 이벤트 이름 불일치다. 기존 테스트의 주문 0건·차단 횟수·이벤트 검증을 약화하지 않고 집계와 상세 이벤트를 함께 기록했다.

```powershell
& "week04/.venv/Scripts/python.exe" -m pytest -q week04/tests "week04/trading/Opportunity Engine/tests/test_decision_runtime.py" "week04/trading/Opportunity Engine/tests/test_claude_pipeline.py" --tb=short
& "week04/.venv/Scripts/python.exe" -m pytest -q week04/tests "week04/trading/Opportunity Engine/tests" --tb=short
```

| 요구 사례 | 확인 |
| --- | --- |
| 정상 RSS/HTML, 두 기사 동시 9시간 오류 | COMPLETE, 실제 기사 검증 후 복구 |
| 실제 미래 게시물, 복구해도 미래인 게시물 | QUARANTINED/PARTIAL/INCOMPLETE |
| 정상·오류 기사 혼합, 앞/뒤 순서 | 정상 기사 보존, 필수 완전성 회복으로 오인하지 않음 |
| 제목·날짜·링크 누락, HTML 날짜/메타 충돌, 부분 제목 일치 | 안전하게 격리, 승인 차단 |
| 발행 시각만 변경, 동일 사건 재수집, 이전 판단 시점 | 새 버전·실제 first_seen, 이전 시점에 수정 버전 사용 불가 |
| 필수 뉴스 확보 / 불완전 | Mock HTTP 두 단계 호출 / 호출 0·주문 0 |
| 모델 오류·응답 스키마·후보 31초·호가 6초 | 기존 실패 차단 회귀 통과 |
| 승인 후 비용/계좌 실패, 부분체결, 재시작 복구 | 기존 execution 테스트 통과, 재검증 우회 없음 |

### 공식 뉴스의 실제 HTTP

14:38 KST에 수정 전 코드로 공식 피드를 조회해 `rss_publication_time_invalid`, 수집 0건, INCOMPLETE를 재현했다. 이전 장애의 서버 원본 파일은 없지만 **현재에도 동일한 두 기사와 동일한 시각 표기가 유지됨을 실제 HTTP로 확보**했다. 로컬 RSS/HTML 원본과 해시를 보관했다. 합성 회귀 픽스처와 구분한다.

1. [삼성전자 C랩 14년 인포그래픽](https://news.samsung.com/kr/%ec%9d%b8%ed%8f%ac%ea%b7%b8%eb%9e%98%ed%94%bd-1000%ea%b0%9c%ec%9d%98-%ea%b0%80%eb%8a%a5%ec%84%b1%ec%9d%84-%ed%82%a4%ec%9a%b4-14%eb%85%84-%ec%82%bc%ec%84%b1%ec%a0%84%ec%9e%90-c%eb%9e%a9%ec%9d%b4)
2. [2026 C랩 스타트업 데모데이](https://news.samsung.com/kr/%ec%82%bc%ec%84%b1%ec%a0%84%ec%9e%90-2026-c%eb%9e%a9-%ec%8a%a4%ed%83%80%ed%8a%b8%ec%97%85-%eb%8d%b0%eb%aa%a8%eb%8d%b0%ec%9d%b4-%ea%b0%9c%ec%b5%9c-%ec%8a%a4%ed%83%80%ed%8a%b8%ec%97%85%ec%9d%98)

두 기사 모두 RSS `2026-11-10T10:00:00+00:00`, HTML `2026-11-10T10:00:00+09:00`, 표시일 `2026/11/10`. 본문도 각각 1,633/4,204자 확인했다. 수정 후 최근 72시간의 관련 기사 **3건** 검증, 원 RSS 기준 미래 기사 2건, 격리 0건, COMPLETE. 나머지 과거 기사 1건에도 같은 시간대 충돌이 있어 총 3건을 대조 복구했다. 문서가 없는 경우와 필수 수집 실패를 정상으로 합치지 않았다.

### 실제 Claude와 Mock E2E 구분

사용자에게 개인 대회 사용 승인을 확인한 후 호출했다. 제공된 파일은 `claude-sonnet-4-5`를 지정했지만 요청된 기본 모델 5.5를 **별도 검증 설정**에 적용했다. 원본 `.env`는 변경하지 않았다. 서버 반환 모델도 `claude-sonnet-5-5`다.

- 실제 단계: `event_analyst`, 완료 1회, 2026-11-10 14:51:21 KST.
- 응답 지연 평균/최대: **8.761652초 / 8.761652초**. 입력 14,744, 출력 798토큰.
- 저장소 계산식 기준 추정 비용 **USD 0.037468**. 공급자 청구액·현재 요금표를 독립 확인한 실비가 아니다.
- 뉴스 세 건에 대한 H1 일시적 압력 / H2 구조적 재평가 / H3 베타 불안정은 모두 `NOT_ESTABLISHED`. 이는 수렴 보장 또는 매매 승인이 아니다.
- 증거 ID: `ev_10417a1a78d57e8f4ff7907f3111a428`, `ev_98a5fc944a02aec586f815c1c7eacdc1`, `ev_bd7c3efe8df9c78c0d3feec23fc59f08`.
- 동일 사건의 재분석은 메모 캐시 적중, 추가 API 호출 0회.

별도 **오프라인 HTTP 모형**에서는 candidate `34eac08d39bd0de09b8a`를 끝까지 추적했다. 사건 근거 → 두 단계 검토 → `FOLLOW_QUANT / NO_VERIFIED_STRONG_CONTRADICTION` → `ENTER` → 최신 위험 검사 → 가상 진입 2레그 → 가상 청산 2레그 → `CLOSED`, `flat_verified=true`, 미체결 잔량 0. 정량 근거는 `mkt_1e5931b9ffee538cda8bf9d81fd7a449`다. 이 테스트는 생산 검증 경로를 실행하기 위해 live 형식의 시험 자료를 사용하며 **실제 시세·실제 Claude 응답·NH 체결 기록이 아니다**. 가상 4주문을 NH 주문 건수에 합산하지 않았다.

### NH API·시장 관측

- `check-api`: 국내 DEMO 인증, 웹소켓 키, 공개 마스터·상품 조회 성공. 삼성 `A116B000`과 미니 `A056B000`, 두 만기 `2026-11-12` 확인. 미니 승수 50,000·틱 0.02·주간 시간 08:45~15:45 조회. 삼성 마스터 승수 10 확인. 삼성 상세 상품 응답은 빈 배열이므로 그 성공 플래그만으로 가격별 틱·수수료까지 검증됐다고 보지 않았다.
- `check-account`: 첫 검사는 주문 가능 수량 단계, 후속 검사는 예수금 단계에서 HTTP 401 / `EGW023 invalid_token`. 일부 조회가 성공해도 계좌 검사 전체 성공으로 처리하지 않았다.
- `check-account --use-app-token`: 저장된 국내 DEMO 앱 토큰 만료로 차단. 토큰 파일 수정·자동 대체·실계좌 인증 대체 없음.
- `check-history`: 처음에는 새 worktree에 웹소켓 비교 기록이 없어 차단. 300초 관측 기록으로 재검사할 때는 HTTP 401. 이후 paper 실행에서는 실제 비교 기록과 REST가 일치해 **355개 완료 분봉**을 공급했다. 간헐적 인증 실패와 최종 분봉 확보 성공을 함께 기록한다.
- `compare-stocks`: 이번 재조회는 SK하이닉스 조회의 401에서 중단되어 새 완전 비교 보고서로 사용하지 않았다. 삼성 일봉의 최신 반환일은 11월 6일이었다. 오늘 09:14에 성공한 기존 원본 보고서와 수익률을 확인하고 `prepare-stock`으로 다시 산출하여 11월 10일 유효 설정을 별도 생성했다. 이전 날짜의 베타를 날짜만 바꿔 재사용하지 않았다. 같은 원자료로 값은 1.1736664199이며 거래일 달력 연속성은 미검증이다.
- 문서의 최대 보유시간은 60분이나 실제 제공된 local 설정은 **1,800초(30분)**였다. 원본 설정·진입 조건·수량·비용을 보존하고 문서만으로 60분으로 변경하지 않았다.

최종 관측 창별 메시지·후보·승인·주문 수는 검증 JSON의 `market_observations`를 기준으로 한다. 실제 후보가 없으면 호출/주문 0건이 정상이다. 별도 사건 분석 1회를 후보 판단 완료로 계산하지 않는다.

| 실제 관측 실행(각 300초) | 기록된 WS 메시지 | 페어 관측 | 후보 | 후보 LLM 호출 | 승인 / VETO / PENDING / expired | NH / 가상 주문 |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| 주문 없는 live | 6,179 | 2,365 | 0 | 0 | 0 / 0 / 0 / 0 | 0 / 0 |
| 실제 시세 + Mock 제공자 paper | 5,498 | 1,437 | 0 | 0 | 0 / 0 / 0 / 0 | 0 / 0 |
| 실제 시세 + Claude 5.5 설정 paper | 6,298 | 547 | 0 | 0 | 0 / 0 / 0 / 0 | 0 / 0 |

paper 실행 두 건은 연결·관측·작업자 종료까지 정상 완료했다. WS 원장에는 제어 메시지도 포함되며 실제 시장 메시지 수는 각각 5,497 / 6,297이다. Claude 설정 paper에서는 RSS를 5회 갱신했고 마지막에도 COMPLETE·검증 기사 3건·격리 0건이었다. 자연 후보가 없어 후보 판단·가상 주문은 수행하지 않았다. 실제 Claude 호출 총계는 위 별도 사건 분석 **1회**, 실제 모의체결·청산 완료 총계는 **0회**다. 실행 종료 시각에는 15:00 신규 진입 마감도 지났으므로 NH 주문을 추가로 시작하지 않았다.

## D. 거래 성과

**NOT VERIFIED.** NH 모의주문·모의체결·청산체결을 실행하지 않았다. 실제 진입 방향·수량·가격·수수료·실현손익·슬리피지 또는 실제 잔고/미체결 0을 보고할 근거가 없다. 오프라인 손익과 가상 체결은 성과 지표에서 제외했다.

## E. GitHub 및 재실행

브랜치 [fix/week04-error-fix](https://github.com/Chanhee0129/NH-Futures-Pioneer-1st/tree/fix/week04-error-fix)에 코드·테스트·검토된 문서/메타데이터만 일반 push한다. 원본 사용자의 미커밋 파일, 인증 파일, 전체 원문과 런타임 거래 상태는 포함하지 않는다. 최종 SHA와 원격 일치는 전달 응답에서 확인한다.

```powershell
# NH DEMO 및 사용 승인된 Claude 설정, 오늘 유효한 config.local.json 준비 후 실행
& "week04/.venv/Scripts/python.exe" -X utf8 week04/run.py --check-config
& "week04/.venv/Scripts/python.exe" -X utf8 "week04/trading/Opportunity Engine/run.py" check-account --config "week04/trading/Opportunity Engine/config.local.json" --timeout 10
# 실제 시세·실제 모델 설정·가상 주문. NH 주문 전송 없음
& "week04/.venv/Scripts/python.exe" -X utf8 week04/run.py --duration 300
# 키 없이 실행 가능한 완전 오프라인 리허설
& "week04/.venv/Scripts/python.exe" -X utf8 "week04/trading/Opportunity Engine/run.py" run --mode rehearsal --llm-provider mock
```

이번 실제 검증에는 보존된 다른 worktree의 config를 `--config`로, 별도 Git 무시 파일 `.env.rss-validation`을 `--env-file`로 명시했다. 일반 재실행은 본인 `week04/.env`/`config.local.json`을 사용한다. 공유 실행 상태 파일을 발견하지 못한 것을 실제 계좌가 비었다는 근거로 사용하지 않았다.

## F. 남은 문제와 후속 순서

1. **NH 계좌 인증부터 확인**: 토큰을 새로 받았다는 응답만으로 성공 판단하지 말고 잔고·미체결·주문 가능 수량·예수금을 동일 세션으로 모두 확인. 다른 전략 사용 및 청산 추적 가능성도 확인. 검사 불완전·recovery_required이면 신규 진입 금지.
2. **실제 후보의 두 단계 LLM 판단과 주문 E2E**: 이번 실제 시세 창에는 자연 발생 후보가 없었다. 실제 후보 → 최종 승인 → NH 접수 → 체결 → 청산 → 계좌 대사는 남아 있다. 15:00 이후 및 만기 당일 진입을 시작하지 않는다.
3. **상품/일봉 신선도**: 삼성 상세 상품·가격별 틱, 계좌 실제 수수료, 11월 9일 종가 미반환 이유·거래일 달력, 다음 월물 유동성 재검증. 새 거래일에는 비교·prepare 절차를 다시 거친다.
4. **뉴스 범위 확장(긴급 수정과 분리)**: 삼성 뉴스룸은 현재 주식 레그에 적합하지만 지수·거시·시장 전체·DART·전체 금융 뉴스를 완비하지 않는다. 검증된 공식 공시/시장 소스와 의도한 필수 범위를 별도 설계해야 한다. 이번에는 필수 소스를 완화하지 않았다.
5. **수집·캐시 개선(별도 변경)**: 후보마다 재수집하지 않지만 수집 스레드는 매 주기 RSS/원문을 다시 읽는다. HTTP 조건부 요청·동일 원문 검증 캐시를 검토할 수 있다. 수집 최대 30초 + 다음 대기 60초는 통상 120초 신선도 안에 들어오지만 실패/지연 시 계속 차단한다. 사건 메모와 판단 캐시는 유효 시 재사용하되 후보 TTL을 연장하지 않는다. 사전 사건 분석은 현재 자동 운영 경로에 추가하지 않았다.
