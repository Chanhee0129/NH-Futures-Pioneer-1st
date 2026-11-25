# PECO Risk Explorer — 구현 감사와 실행 기록

작성: 2026-11-26 (KST). 기준 브랜치 `origin/feat/week06-risk-manage` (`7ec117c`), 작업 브랜치 `feat/week06-risk-explorer`.

## 1. 기존 구현 감사

| 항목 | 확인 결과 |
|---|---|
| 기준 브랜치 | 원격에만 존재. 작업 트리에 변경 없음 상태에서 `feat/week06-risk-explorer`를 생성했다. |
| 사용자 제공 ZIP | `NH-Futures-Pioneer-1st-feat-week06-risk-manage.zip`의 `week06/` 32개 파일이 기준 브랜치와 줄바꿈 제외 동일. |
| 실행 중 프로세스 | 감사 시점(08:10 KST)에 week06 거래 엔진 없음. |
| 11/25 원본 | 저장소·ZIP·이 PC 어디에도 `runtime.jsonl`, `events.jsonl`, `state.json`, NH 5분봉 캐시가 없다. `trades.csv`(8행)와 보고서만 있다. |
| 이전 Explorer | `week03/explorer`(별도 worktree, 브랜치 `claude/peco-decision-explorer-0f8e29`)를 확인했다. 표준 라이브러리 `http.server` + 바닐라 JS, GET 전용, 실행 중 `state.json` 미개방, 오프셋 기반 JSONL 수집 원칙을 계승했다. week03 코드는 대회 러너 전용 스키마여서 직접 import하지 않고 같은 원칙으로 새로 작성했다. |
| 참고 실로그 | `week05/results/trading/MGCZ26/20261119/`(5주차 엔진의 실제 DEMO 로그)는 같은 계열 로그 형식이다. 화면에서 "참조: Week05 엔진 로그(ATR 이전)"로 별도 표시하며 6주차 위험관리 증빙으로 쓰지 않는다. |

### 문서와 구현 일치

* `risk.py`의 배수(오전 1.2258/1.8672, 야간 1.2956/1.9547), 경계(07:00, 20:00, 23:30, 23:50), 1틱 올림, 체결가 기준 가격, Best Bid/Ask 감시는 README·보고서와 일치한다. 테스트 `test_01`, `test_02`가 화면 계산을 엔진 함수와 직접 대조한다.
* `latest_entry_at()`: 23:50 이상 종료는 23:30, 이른 종료는 종료 30분 전 5분 경계. 화면은 엔진 값을 그대로 쓴다.
* `engine._event()`는 같은 이벤트를 `events.jsonl`(UTC µs, phase·position 포함)과 `runtime.jsonl`(KST 초 단위)에 함께 쓴다. 수집기는 상태+초가 같고 필드가 부분집합일 때 하나로 합친다.
* 금액 손실 한도는 백테스트 `limited` 전략에만 있고 운영(ATR_ONLY)에서는 꺼져 있다(`RISK_POLICY strategy=ATR_ONLY`).
* `selected_model.json`의 `decision_hours_kst`는 `07:00~23:20`이지만 엔진은 23:30 신호까지 진입을 허용한다(`LAST_ENTRY_KST`). 엔진 동작을 기준으로 표시했다.

### 발견한 차단 사항: 모델 무결성 해시

`FrozenModel`은 `trading/features.py`의 SHA-256이 `runtime_manifest.json`의 `runtime_features_sha256`(`b134a860…`)과 같아야 시작한다. 커밋된 파일은 `94d26272…`이며, 저장소 전체 이력의 `features.py` 6개 blob을 LF/CRLF/BOM/개행 변형까지 대조해도 일치하는 파일이 없다. 따라서 **커밋된 기준 브랜치 그대로는 week05·week06 엔진 모두 `ModelError`로 시작하지 않는다**(week05 회귀 테스트 1건 실패도 같은 원인).

오프라인 검증: 이 프로세스 안에서만 해시 조회를 대체하고, 커밋된 `features.py`로 11월 19일 실제 DEMO 로그의 SIGNAL 48건을 같은 NH 5분봉 캐시(`week05/data/bars_5min/nh_live/MGCZ26.csv`)로 재계산했다. 48/48 방향 일치, 확률 최대 차이 0.0, 12개 특징 최대 차이 0.0. 계산은 당시와 같고 저장된 해시만 오래된 것으로 판단한다. 해시 갱신은 무결성 검사를 바꾸는 일이므로 사용자 결정 사항으로 남겼다(아래 7절).

## 2. 변경 파일

| 파일 | 변경 | 이유 |
|---|---|---|
| `week06/explorer/*` | 신규 | 웹사이트·수집기·캡처·보고서 |
| `week06/trading/observe.py` | 신규 | 선택형 관측 계측 |
| `week06/trading/run.py` | `--observe` 플래그와 `if tap:` 훅 5곳 | 메모리 시세·엔진 상태를 1초 간격으로 복사, 새 5분봉 tail 기록 |
| `week06/tests/test_explorer*.py` | 신규 | 20개 검증 항목 + 골든 테스트 |
| `week06/.gitignore` | 원본 로그 제외 | 주문번호 등이 담긴 원본 로그는 로컬 보존 |

`engine.py`, `risk.py`, `model.py`, `features.py`, `nh.py`, `locks.py`, 모델 자산은 바꾸지 않았다.

### 관측 계측 조건

* 기본값은 꺼짐. `--observe`를 줄 때만 `ObservationTap`을 만든다. 없으면 `run.py`는 이전과 같은 경로로 실행된다.
* 거래 스레드는 `broker.get_quote()`(기존 메모리 사본)와 엔진 상태 일부를 복사해 `queue.put_nowait`만 한다. 큐(256)가 차면 버리고 `dropped`를 센다. 새 NH REST·WebSocket 호출이 없다.
* 직렬화·파일 쓰기는 데몬 스레드가 하고 `fsync`하지 않는다. 예외는 삼키고 `offer_errors`/`write_errors`로 센다.
* 기록: `results/trading/MGCZ26/YYYYMMDD/observation.jsonl`. 화면은 지연·누락 수를 표시한다.

## 3. 데이터 흐름

NH REST/WebSocket → 기존 week06 엔진 → `runtime.jsonl`·`events.jsonl`·`trades.csv`(+선택 `observation.jsonl`) → `collector.py`(오프셋 수집, 불완전 줄 보류, 교체 감지) → `replay.py`(중복 제거, 세션, 거래 연결, `as_of` 숨김) → `server.py`(GET) → 브라우저 → `capture.py`(별도 프로세스).

### 연결 규칙(시각 근접으로 연결하지 않음)

1. `SIGNAL.decision_id` = `trades.csv trade_id` (엔진 `_trade()`의 trade_id는 entry_signal.decision_id).
2. `ENTRY_REQUEST_DURABLE.decision_at` = `SIGNAL.decision_at`.
3. 이후 엔진 이벤트는 단일 포지션 수명주기(진입 실패 또는 `EXIT_FILLED`까지)에 속한다. `EXIT_FILL_RECONCILED.trade.trade_id`가 확정한다. 불일치는 충돌로, 근거 없음은 `UNRESOLVED`로 표시한다.
4. 차단 판정(`STALE_QUOTE` 등)은 `runtime.jsonl` 줄 순서상 `SIGNAL` 직후 같은 `tick()`에서 나온 경우에만 그 신호에 붙인다.

## 4. 화면

| 페이지 | 내용 |
|---|---|
| Live Trading | KPI 10개, 실제 5분봉 캔들(원본 없으면 체결 가격 점만), 진입·청산·손익절선·발동 호가·시간 청산·보유 구간, Risk Monitor, 거래 원장, 최근 이벤트 |
| Decision Explorer | 필터(세션·거래·유형·분류·반복 이벤트) / 시간순 타임라인 / 12단계 PASS·BLOCKED·NOT_EVALUATED·UNKNOWN, XGBoost 확률·12특징·0.5 규칙, 원본 Trace(file:line) |
| Risk Analysis | 배수 산정(분포 미제공 명시), 전체 217일·별도 검증 5일, 독립/동일 진입 전환, 누적 순손익·Drawdown, 청산 사유별·오전/야간 성과, 체결 가정 |
| Execution Audit | 거래별 주문·발동·체결 시각과 가격, 손절선→발동 호가→체결가 2단계 분해(틱·USD), 지연, 세션 대사 |
| Evidence Gallery | 캡처 출처 4종 구분, 실제 거래 여부, 원본 증빙, Decision Explorer 링크, PNG 저장, 발표 추천 |

재생 막대: 날짜·데이터셋, 이전/다음 거래·이벤트, 재생/일시정지, 속도, URL 공유, 선택 이벤트 캡처 명령 복사.

## 5. 검증

* `python -X utf8 -m pytest week06/tests -q` → 48 passed (기존 risk 16 + 신규 32, Playwright 캡처 3 포함).
* `python -X utf8 -m pytest week05/tests -q` → 138 passed, 1 failed (`test_model_predicts_without_research_folders_or_network`: 위 해시 문제, 기준 브랜치에서 이미 실패, week05 파일 변경 없음).
* 11/25 골든: 8건, +$443 / −$604, −$161, 추정 −$193, MDD $555, 손절 4·익절 1·시간 3, 거래 #5 11틱+26틱, 계획 $120 → 실제 −$157.
* 백테스트 화면 수치는 `summary.json`과 테스트로 대조(전체·검증 5일·동일 진입 MDD $3,558 포함).
* 브라우저: 1920×1080에서 5개 페이지, 가로 넘침 없음, 콘솔 오류 0. 미래정보 노출(신호 시점에 원장 대사가 PASS로 보이던 문제)을 발견해 수정하고 다시 캡처했다.

## 6. 캡처

* 이벤트 → 캡처 분류 매핑: `week06/results/explorer/event_mapping.json`.
* 11/25 Historical Replay: 17장(원장 체결 16 HISTORICAL_REPLAY, 23:50:01 대사 1 REPORT_DERIVED), 검증 통과.
* TEST FIXTURE: 35장, `week06/screenshots/test_fixture/`(별도 폴더·manifest).

## 7. 미해결·데이터 누락

* 11/25 원본 로그·호가·5분봉 없음 → 확률·특징·주문 시각·발동 시각 미표시. 거래 #5 외 손절 3건의 손절가·발동 호가 미상(보고서 합계 $54만 REPORT_DERIVED).
* 배수 산정 MAE/MFE 표본 분포가 결과 JSON에 없어 분포 그래프를 그리지 않았다.
* 동일 진입 비교는 trades.csv에 행이 없어 요약 수치만 표시한다.
* 모델 해시 불일치(1절) — 해결 전에는 엔진이 시작하지 않는다.
* NH DEMO 해외 키가 이 PC의 `week06/.env`에 없다.
