# THESIS TERMINAL — Agentic Trading Decision & Execution Workstation

NH Futures Pioneer Week05 · 2026-11-18 KST · 브랜치 `feat/week05-agentic-trading-terminal`

기존 Week05 거래 엔진(`week05.live_cpi`, `week05.execution`, `week05.llm`, `week05.risk`)이 **실제로 기록한 파일만** 읽어
시세 → Quant 신호 → LLM 결정 → Risk → 주문 → 체결을 하나의 추적 가능한 체인으로 보여 주는 읽기 전용 웹 터미널이다.
터미널은 거래 엔진을 새로 만들지 않았고, 엔진 코드를 한 줄도 바꾸지 않았다.

**먼저 읽어야 할 한계.** 지금 실행 중인 엔진은 NH 주문이 꺼져 있고(`ORDER_GO = NO_GO_NH_ORDERS_DISABLED`) 브로커가
`FakeBroker`다. 그래서 이 터미널이 보여 주는 실제 데이터는 **NH 실시간 시세·호가, 실제 모델 결정(전부 WAIT), 엔진의 위험·대사 기록**까지다.
실제 NH DEMO 주문·체결은 0건이며 화면도 그렇게 표시한다. ENTER → 주문 → 체결 체인은 `SAMPLE DATA`로 표시되는 테스트 fixture에서만 검증했다.

| | |
|---|---|
| 접속 | `http://127.0.0.1:3005` (로컬 전용) |
| Backend | `http://127.0.0.1:8710` (FastAPI, GET 전용, 토큰 필요) |
| 실행 | `powershell -ExecutionPolicy Bypass -File week05\terminal\scripts\start_terminal.ps1` |
| 중지 | `...\start_terminal.ps1 -Stop` (터미널만 종료, 거래 엔진은 건드리지 않음) |

![Trading Cockpit — 실제 NH 시세와 실제 모델 결정](screenshots/trading_cockpit_desktop.png)

## 1. 저장소 조사 결과와 화면별 데이터 출처

| 화면 | 실제 데이터 출처 | 실제 데이터 연결 |
|---|---|---|
| Trading Cockpit | `live_cpi/runtime/market_ticks.jsonl`(NH FA/FB 원문), `completed_bars.jsonl`, `results/model_calls/*.json`, `decision_log.jsonl`, `runtime/engine.sqlite`, `runtime/fake_broker.json`, `event_capture.jsonl`, `consensus_snapshot.json` | 시세·이벤트·LLM 결정·위험: 연결됨. 주문·체결: 엔진이 만들지 않아 0건 |
| Thesis Board | `week05/terminal/data/theses.json` — `week05/README.md` §1의 H1/H2/H3와 `live_cpi/README.md`의 가설을 구조화해 옮긴 것 | 문서 기반. 결정과의 연결은 event_id로 **추론**(엔진이 thesis_id를 기록하지 않음) |
| Decision Replay | 위 엔진 기록 + 과거 이벤트는 `week05/results/market_sample.json`(실제 NH 분봉) | 오늘 세션: 연결됨. 과거 발표: 당시 결정 없음, 분봉은 사후 다운로드로 표시 |
| Strategy Research | `week05/results/backtest.json`, `historical_recovery/backtest_summary.json`·`backtest_results.csv` | 연결됨. 단 적격 이벤트 0·거래 0이라 수치 대신 BLOCKED 상태를 표시 |
| Evidence Library | 저장소 문서(SHA-256), `consensus_snapshot.json`의 HTTP 수집 기록, `boe_context.json`, ONS 48개 발표 URL, 결정 기록 | 연결됨. 사내 문서 라이브러리 연동은 없음(`NOT_CONNECTED`) |
| System Health | `results/status.json`, `process_status.json`, `connections.jsonl`, `minute_quality.jsonl`, 터미널 자체 계측 | 연결됨 |

조사에서 확인한 사실:

- 저장소에 M6B/6B 실시간 엔진은 `week05/live_cpi/run.py` 하나다. `TradingEngine(mode='LLM_DECISION')` 한 개만 만들고 `FakeBroker`를 쓴다. `NHBroker`·Quant-only 병행 프로세스는 없다.
- MGC는 실시간 수집 대상이 아니다. `market_sample.json`의 과거 분봉(827개)만 있어 차트에 `HISTORICAL_SAMPLE`로만 나온다.
- 엔진 저널(`audit` 테이블)에는 타임스탬프가 없다. 그래서 Risk Events 탭은 seq 순서만 보여 준다.
- `FakeBroker`는 체결 시각을 저장하지 않는다. 체결 마커는 주문 제출 봉에 놓고 `time n/r`(not recorded)라고 적는다.
- 엔진은 모델 버전·프롬프트 버전을 기록하지 않는다. 화면은 요청한 모델명과 `not confirmed`/`not recorded`를 표시한다.

## 2. 아키텍처

```mermaid
flowchart LR
  subgraph ENGINE["기존 거래 엔진 프로세스 (변경 없음)"]
    NH[NH DEMO WebSocket FA/FB] --> COL[week05.live_cpi.market]
    COL --> FEAT[features / strategies]
    FEAT --> LLM[LiveModel · 실제 모델 호출]
    LLM --> TE[TradingEngine LLM_DECISION]
    TE --> RISK[week05.risk]
    RISK --> FB[FakeBroker]
  end
  COL -- market_ticks.jsonl --> FILES[(엔진이 쓰는 파일)]
  LLM -- model_calls/*.json --> FILES
  TE -- decision_log.jsonl · engine.sqlite --> FILES
  FB -- fake_broker.json --> FILES
  FILES -- 잠금 없는 읽기 --> AD[Read-only Adapter\nbackend/live.py]
  AD --> BUS[Normalized Event Bus\nseq + uid]
  BUS --> STORE[(terminal_events.sqlite)]
  AD --> REST[REST Snapshot API]
  BUS --> SSE[SSE /api/stream]
  REST --> PROXY[Next.js 서버 프록시\n토큰 부착]
  SSE --> PROXY
  PROXY --> UI[브라우저 Terminal UI]
```

- **Backend** `week05/terminal/backend/` — Python 3.10, FastAPI, uvicorn. 표준 라이브러리 `sqlite3`.
- **Frontend** `week05/terminal/frontend/` — Next.js 16 App Router, TypeScript, Tailwind CSS 4, TradingView Lightweight Charts 5,
  TanStack Query, Zustand, react-resizable-panels, Lucide. shadcn/ui 대신 같은 수준의 접근성 속성(`role`, `aria-*`)을 가진 작은 자체 컴포넌트를 썼다.
- 터미널은 NH에 로그인하지 않는다. 같은 시세를 REST로 다시 폴링하지 않고 엔진이 이미 받은 WebSocket 원문 파일을 tail 한다.
- 시장 상태는 Next.js 메모리가 아니라 Python 장기 실행 프로세스가 소유한다. 브라우저는 거래 상태를 계산하지 않는다.

### 데이터 흐름

```mermaid
sequenceDiagram
  participant E as 엔진 파일
  participant A as Adapter (0.5초 주기)
  participant B as Event Bus
  participant C as 브라우저
  C->>A: GET /api/status (stream_seq 포함) + 각 패널 Snapshot
  C->>B: GET /api/stream?cursor=stream_seq
  loop 0.5초
    A->>E: 새로 추가된 줄만 읽기
    A->>B: publish(channel, payload, uid)
    B-->>C: id: seq / event: channel
  end
  Note over C: 연결이 끊기면 Last-Event-ID로 재개,<br/>보존 범위를 벗어나면 resync → Snapshot 재조회
```

### 결정 흐름 (LLM은 SHADOW가 아니다)

```mermaid
flowchart LR
  EV[Event\nUK CPI] --> MS[Market Snapshot\nmkt:&lt;input sha&gt;]
  MS --> QS[Quant Signals\n엔진 패킷의 candidates]
  QS --> TH[Thesis Version\n추론 연결]
  TH --> LO[LLM Output\nLONG/SHORT/WAIT/EXIT]
  LO --> RK{Risk / 엔진 가드}
  RK -- PASSED --> OR[Order] --> FL[Fill] --> PL[P&L]
  RK -- REJECTED / BLOCKED --> NS[ORDER_NOT_SUBMITTED]
  LO -- 실패·시간초과 --> NE[진입 없음 · Quant 우회 주문 없음]
```

엔진에서 주문은 `TradingEngine.on_decision`의 LLM 분기를 지나야만 생긴다. 터미널은 이 사실을 두 가지로 확인한다:
모든 주문 ID가 VALID 모델 결정 ID와 같고 방향이 일치하는지(테스트), 그리고 엔진 진입점에 엔진이 하나뿐이며 `QUANT_BASELINE`·`NHBroker`가 없는지(정적 검사).
Quant Baseline은 Strategy Signals 패널에 `UNAVAILABLE — 독립 모드, 실시간 미실행`으로 나오고 실시간 SHADOW LLM 프로세스는 없다.

## 3. 화면

화면 글자는 한국어다. 상태 표시도 한국어로 보이며(예: WAIT → 관망, NOT_SUBMITTED → 미제출), 표시 위에 마우스를 올리면 서버가 준 원래 상태 코드가 보인다. 결정 ID, 종목 코드, 모델 사유 코드, 엔진 판정 코드는 원본 그대로 둔다. 번역 사전은 `frontend/lib/ko.ts`(스냅샷용 `scripts/snapshot_ko.js`와 같은 내용)에 있다.

| # | 경로 | 내용 |
|---|---|---|
| 01 | `/` Trading Cockpit | 좌 20% Event & Thesis Monitor · 중앙 50% Live Chart · 우 30% Strategy Signals / LLM Decision / Execution Monitor · 하단 Dock(Decisions, Orders, Fills, Positions, Risk Events, System Logs). 패널 드래그 리사이즈·접기, 레이아웃은 `localStorage`에 저장 |
| 02 | `/thesis` Thesis Board | 구조화 Thesis(가설·인과 사슬·강세/약세/중립·Catalyst·Trigger·Kill Conditions·반대 근거), 버전 이력, 연결된 근거·결정·거래, 성과 귀속 |
| 03 | `/replay` Decision Replay | 타임라인 클릭·시각 입력·이전/다음 결정. `Known at t`와 `After t — post-hoc`를 물리적으로 분리. 과거 발표 선택 시 사후 분봉만 표시 |
| 04 | `/research` Strategy Research | No-trade / Quant Baseline / Continuation·Reversal / LLM 비교표(비용 시나리오 선택), 이벤트 적격 등급, 제외 사유, LLM 실시간 결정 분포 |
| 05 | `/evidence` Evidence Library & Graph | 문서 목록(종류·검색 필터)과 선택한 Thesis 또는 Decision의 소규모 Subgraph(SUPPORTS / CONTRADICTS / TRIGGERED / REFERENCED_BY / PRODUCED / EXECUTED_AS). 추론 연결은 점선 |
| 06 | `/health` System Health | 연결·엔진 프로세스·LLM/Risk·측정된 지연·스트림 카운터·연결 로그·분 품질 |

차트 마커는 사실마다 따로 그린다: 이벤트(노란 세로선), Quant 신호(작은 원), LLM 결정(파란 사각형), 주문 제출(회색 원), 체결(진한 삼각형). 신호와 체결을 하나로 합치지 않는다.
시간 축은 KST다. 거래가 없던 분은 봉을 만들지 않는다(보간 없음). 호가 중간값 선은 FB에서 각 분에 마지막으로 관측한 값이다.

상태 표기: `LIVE` `STALE`(거래시간 중 10초 무수신) `DISCONNECTED`(엔진 프로세스 없음) `MARKET_CLOSED`(CME FX 휴장 시간) `NO_DATA` `SNAPSHOT`(커밋된 사본만 있음)
`LLM_NOT_CONNECTED` `ORDER_NOT_SUBMITTED` `AWAITING_DATA` `BACKEND_DOWN` `OFFLINE`. CME 휴일은 모델링하지 않아 휴일에는 `STALE`로 보인다.

| Thesis Board | Decision Replay |
|---|---|
| ![Thesis Board](screenshots/thesis_board.png) | ![Decision Replay](screenshots/decision_replay.png) |
| Strategy Research | Evidence Library |
| ![Strategy Research](screenshots/strategy_research.png) | ![Evidence](screenshots/evidence_library.png) |

모바일(390px)은 연결 상태 → 차트 → LLM 결정 → Risk/Position → Strategy Signals → 이벤트 → Blotter 순서로 재배치한다.

<img src="screenshots/trading_cockpit_mobile.png" width="260" alt="모바일 Cockpit">

아래 한 장만 `SAMPLE DATA`다. 실제 엔진이 아직 거래하지 않았기 때문에 ENTER → Risk → 주문 → 체결 표시를 보여 줄 수 있는 유일한 화면이며, 상단 배너로 구분된다.

![SAMPLE DATA fixture](screenshots/sample_data_cockpit.png)

## 4. API

모든 응답은 `{status, source, as_of, data}` 형태다. 모든 경로는 GET 전용이고 `X-Terminal-Token`이 필요하다(`/api/health` 제외).

| Endpoint | 내용 |
|---|---|
| `GET /api/status` | 피드·LLM·Risk·엔진 프로세스·대사 상태, `stream_seq` |
| `GET /api/instruments` | M6BZ26, 6BZ26, MGCZ26 명세와 역할 |
| `GET /api/market/snapshot?instrument=` | 마지막 호가·체결(정규화 필드) |
| `GET /api/market/candles?instrument=&interval=1m\|5m\|15m&start_time=&end_time=` | 실시간 세션 또는 과거 샘플 분봉 + `quote_line` |
| `GET /api/events?event_type=` | 실시간 이벤트, ONS 예정, 과거 48건, 수집 로그 |
| `GET /api/strategies` · `GET /api/signals?strategy_id=` | 전략별 현재 신호, 엔진 패킷의 후보 |
| `GET /api/theses` · `GET /api/theses/{id}` | Thesis와 버전, 연결된 결정·주문 |
| `GET /api/decisions?event_id=&start_time=&end_time=&execution_mode=` · `GET /api/decisions/{id}` | 결정 목록, 전체 Decision Trace |
| `GET /api/orders` · `/api/fills` · `/api/positions` · `/api/pnl` · `/api/risk/events` | 주문·체결·포지션·손익·엔진 저널 |
| `GET /api/replay?at=\|decision_id=\|event_id=&instrument=&interval=` | 시점 재현(`known_at_t` / `post_hoc` / `integrity`) |
| `GET /api/research/summary` · `GET /api/evidence?decision_id=&thesis_id=&kind=&q=` | 연구 요약, 문서와 그래프 |
| `GET /api/system/health` | 상세 상태·지연 |
| `GET /api/stream?cursor=&channels=&instrument=` | SSE. 채널: `market_tick` `candle_update` `economic_event` `quant_signal` `thesis_update` `llm_decision` `risk_decision` `order_update` `fill_update` `position_update` `pnl_update` `system_health` |

없는 자원은 404, 잘못된 인자는 400, 쓰기 메서드는 405(`READ_ONLY_TERMINAL`)다. 미구현 경로가 200으로 가짜 데이터를 돌려주는 일은 없다.
`thesis_update` 채널은 정의만 있고 아직 발행되지 않는다(Thesis 편집 기능 없음).

## 5. 정규화와 저장

시세 한 건의 공통 필드: `event_id, event_type, instrument, exchange, event_time_utc, received_at_utc, processed_at_utc, source, sequence_number, payload 필드(bid, ask, last, bid_size, ask_size, volume), exchange_timestamp, receive_timestamp, schema_version`.
NH는 날짜 없는 거래소 시각(`exch_tm`)만 주므로 `exchange_timestamp`는 `null`이고 원문은 `exchange_time_raw`에 둔다. 추정값을 관측값처럼 저장하지 않는다.

| 요구 테이블 | 실제 위치 |
|---|---|
| market_events / market_candles | 원본: 엔진의 `market_ticks.jsonl`·`completed_bars.jsonl`. 터미널: 메모리 집계 + `stream_events` |
| economic_releases | `event_manifest.json`, `consensus_snapshot.json`, `event_capture.jsonl`, `results/first_actual.json`, `economic_events.csv` |
| strategy_signals / llm_decisions / risk_decisions | `results/model_calls/*.json`, `decision_log.jsonl`, `engine.sqlite` `audit` |
| orders / fills / positions / account_snapshots | `fake_broker.json`, `engine.sqlite` `state`. NH 계좌 스냅숏은 없음(`NOT_QUERIED`) |
| theses / thesis_versions | `week05/terminal/data/theses.json` (정정은 새 version 추가) |
| evidence_documents | 저장소 파일·수집 기록에서 요청 시 구성 |
| audit_events | `terminal/.runtime/terminal_events.sqlite` `stream_events(seq, uid UNIQUE, channel, instrument, published_at, payload)` |

**미구현:** PostgreSQL과 위 15개 테이블의 정규화 스키마. 원본 거래 기록의 단일 원천은 엔진 파일이고 터미널은 그것을 복제·수정하지 않는다.
터미널의 영속 저장은 재개 가능한 이벤트 로그 하나다(최근 20만 건 보존).

## 6. 실시간 연결 설계

- 파일 tail은 완성된 줄만 소비하고, 덜 쓰인 마지막 줄은 다음 주기로 넘긴다. 파일이 잘리면 처음부터 다시 읽는다.
- `engine.sqlite`는 **바이트 사본**을 떠서 읽는다. 엔진 저널에는 busy timeout이 없어 원본에 읽기 잠금을 걸면 엔진의 commit이 실패할 수 있기 때문이다.
- 엔진 프로세스 생존 확인은 Windows `OpenProcess`/`GetExitCodeProcess`로 한다. Windows에서 `os.kill(pid, 0)`은 프로세스를 종료시키므로 쓰지 않는다.
- 이벤트마다 단조 증가 `seq`. 엔터티 이벤트는 결정 ID 같은 결정적 `uid`를 가져 재시작 후 같은 파일을 다시 읽어도 중복 발행되지 않는다.
- 틱은 한 주기에 종목당 호가 1건·체결 1건으로 합쳐 보낸다. 첫 주기의 과거 틱은 상태만 만들고 발행하지 않는다.
- 브라우저: Snapshot → `cursor=stream_seq`로 스트림 연결 → `seq <= lastSeq`는 버림 → 끊기면 마지막 seq부터 재개 → `resync` 수신 시 전 패널 재조회.
  10초마다 heartbeat, 25초 무소식이면 연결을 버리고 다시 붙는다. 스트림 재연결은 주문과 무관하다(브라우저에는 쓰기 경로가 없다).
- 지연은 측정한 값만 표시한다: NH 원천 시각(1초 해상도) → 수집기, 수집기 → 터미널, 모델 호출 시간, 서버 발행 → 브라우저.
  Quant 신호·주문 제출·주문 확인 지연은 엔진이 시각 쌍을 남기지 않아 `not measured`다.

## 7. 보안과 위험 통제

- Backend·Frontend 모두 `127.0.0.1`에만 바인딩하고 Host 헤더 허용 목록을 검사한다.
- 토큰은 `terminal/.runtime/token`(git 제외)에 만들어지고 Next.js 서버 프록시가 붙인다. 브라우저 코드·응답·`localStorage`에 토큰이 없다(테스트로 확인).
- Backend에는 주문 API, NH 클라이언트, HTTP 클라이언트 import가 없다(정적 검사). 화면에 주문·취소 버튼이 없다. 운영자 액션은 구현하지 않았다.
- 화면을 열거나 새로고침하거나 탭을 여러 개 띄워도 엔진 파일의 해시가 바뀌지 않는다(테스트).
- 계좌번호·API Key를 읽는 코드가 없다. 응답 전체에 대해 관련 필드명 부재를 검사한다.
- 공개 배포는 하지 않았다. 계좌·결정 로그가 포함되므로 별도 승인과 인증 계층 없이 외부에 올리지 않는다.

## 8. Replay 메커니즘

`GET /api/replay?at=t`는 `known_at_t`와 `post_hoc`를 분리해 돌려준다.

- 결정: 모델 응답 수신 시각 ≤ t 인 것만. 각 결정은 t 시점 상태로 축소한다 — 엔진 결과 기록이 t 이후면 `NOT_YET_RECORDED_AT_T`, 주문은 제출 시각 ≤ t 인 것만 `SUBMITTED`로, 체결·손익은 제거.
- 봉·호가선: t 이전에 완전히 닫힌 분만.
- 이벤트: Actual은 `available_at ≤ t`일 때만. Consensus는 고정 시각 ≤ t일 때만.
- Thesis: `valid_from ≤ t ≤ valid_until`인 version만. 없으면 `NO_VERSION_VALID_AT_T`.
- `integrity`: 모델 입력의 `as_of`나 근거의 `available_at`이 시점을 넘으면 `FUTURE_DATA_LEAK`로 표시.
- `decision_id`로 열면 t는 그 결정의 기록이 완성된 순간(모델 응답·엔진 결과·주문 제출 중 가장 늦은 시각)이다.
- 과거 발표(`event_id`)는 `NO_DECISION_RECORDED`이고 분봉은 2026-11-17에 내려받은 것이라 `post_hoc`에만 들어간다.

실제로 확인된 사례: 오늘 10:36~11:51 KST의 결정들은 `TH-UKCPI-2026-10`의 `valid_from`(10:58 KST, 해당 README 커밋 시각)보다 이른 것이 있어 그 시점 Replay에서 `NO_VERSION_VALID_AT_T`로 나온다.

## 9. 실행

```powershell
# 저장소 루트에서
powershell -ExecutionPolicy Bypass -File week05\terminal\scripts\start_terminal.ps1
# 종료
powershell -ExecutionPolicy Bypass -File week05\terminal\scripts\start_terminal.ps1 -Stop
```

bash: `./week05/terminal/scripts/start_terminal.sh`. 필요 환경: Python 3.10+, Node.js 20+(검증은 24.22).
수동 실행: `python -m venv week05/terminal/.venv` → `pip install -r week05/terminal/requirements.txt` → `python -m week05.terminal.backend.serve`,
그리고 `week05/terminal/frontend`에서 `npm ci` → `npm run dev`.

엔진 디렉터리는 자동으로 찾는다: `THESIS_LIVE_CPI_ROOT` 환경변수 → `git worktree` 중 `week05/live_cpi/runtime/market_ticks.jsonl`이 가장 최근에 바뀐 곳 → 이 브랜치에 커밋된 사본(이때는 `SNAPSHOT`으로 표시되고 실시간이 아니다).

## 9-1. 공유용 HTML 스냅샷

실행 중인 터미널의 현재 상태를 HTML 파일 하나로 저장해 다른 사람에게 보낼 수 있다. 서버·설치·인터넷 없이 더블클릭으로 열리며, 저장 시각이 화면 상단에 표시된다(실시간 아님).

```powershell
week05	erminal\.venv\Scripts\python week05/terminal/scripts/export_snapshot.py --lang ko --out week05/terminal/snapshot/THESIS_TERMINAL_snapshot_ko.html
```

`--lang en`은 영문판이다. 한국어 템플릿은 `scripts/make_ko_template.py`가 영문 템플릿에서 만든다. 파일에는 접근 토큰, 계좌번호, 이 PC의 경로가 들어가지 않는다. 결과 폴더 `snapshot/`은 git에서 제외된다.

## 9-2. 결정 보고 캡처 (보고서용)

결정 하나를 한 장(1920×1080)에 담는 `/report?decision=<ID>` 화면과, CPI 수집기와 격리된 읽기 전용 Export 일괄 캡처(`scripts/report_from_export.ps1`)가 있다. 2026-11-18 CPI 실제 결정 7건(14장)과 SAMPLE(12장), 대표 이미지 캡션은 [`screenshots/reports/README.md`](screenshots/reports/README.md)에 있다.

대표 이미지:
- [발표 직후, 실제치 수신 전 판단 (16:00:18)](screenshots/reports/real/96778993029c4db198e7f4f97daae61d_at_t.png)
- [실제치 반영 후 첫 판단과 사후 반응 (16:00:48)](screenshots/reports/real/331adde0e7c24182b711c443c34fca2d_post.png)
- [Quant 지표 계산 불가(MISSING_BARS) 판단 (16:03:16)](screenshots/reports/real/90bbca352a724702b8fac153fd3552f0_at_t.png)
- [마지막 판단과 전체 반응 (16:30:18)](screenshots/reports/real/251f28765ee6423ba56368caf44b7bf1_post.png)
- [매매 체인 예시 — SAMPLE DATA](screenshots/reports/sample/sample_trade_post.png)

`frontend/scripts/capture.mjs`(실시간 감시 캡처)는 터미널 백엔드가 수집기 파일을 직접 읽으므로 수집기 실행 중에는 쓰지 않는다.

## 10. 테스트

```powershell
week05\terminal\.venv\Scripts\python -m pytest week05/terminal/tests -q          # backend 49개
cd week05\terminal\frontend; npx playwright test                                 # 브라우저 24개
week05\terminal\.venv\Scripts\python week05/terminal/scripts/collect_results.py  # 실행 중인 스택에서 결과 JSON 생성
```

| 묶음 | 실행 | 통과 | 대상 |
|---|---:|---:|---|
| Backend pytest | 49 | 49 | SAMPLE DATA fixture(엔진과 같은 파일 형식) + 실제 HTTP SSE |
| Playwright E2E | 24 | 24 | SAMPLE 스택(8711/3006) 14개 + SAMPLE 스크린샷 1개 + 실제 스택(3005) 읽기 전용 확인 2개 + 스크린샷 7개. 설치된 Chrome 사용, 한국어 화면 기준 |

요구 항목과 테스트: 시세 수신·중복 제거·역순 메시지·STALE·봉 생성·시간대·tail 재개(`test_market.py`),
Quant 신호·LLM 결정·LLM 미연결·NO_TRADE 기록·Risk 거부·결정↔주문 연결·SHADOW 경로 부재·접수/체결 구분·부분 체결·취소·포지션 일치·대사 불일치(`test_decisions_orders.py`),
시점 필터·미래 데이터 차단·Thesis 버전·ID 연결·과거 주문 상태·최신/과거 혼합 방지(`test_replay.py`),
seq·중복 제거·재개·resync·재시작·SSE·인증·읽기 전용·토큰 비노출·엔진 파일 불변(`test_stream_security.py`),
데스크톱/모바일 레이아웃·마커·패널 리사이즈·필터·빈/로딩/오류 상태·재연결·다중 탭(`frontend/e2e`).

테스트가 잡아낸 실제 문제 하나: 모델 호출이 실패했을 때 엔진 로그의 기본값 `WAIT`가 모델의 결정처럼 표시되고 있었다. 지금은 실패한 호출에 action을 표시하지 않고 `LLM_FAILED_NO_ORDER`로 끝난다.

**검증하지 못한 것:** 실제 NH DEMO 주문·체결, 실제 모델의 ENTER/EXIT가 주문으로 이어지는 경로, 실제 브로커의 부분 체결·취소·거부, NH 인증 만료, 수 시간 연속 실행 시 메모리 증가. 결과 파일: [`results/`](results/).

## 11. 완료 기준

[`results/dashboard_validation.json`](results/dashboard_validation.json)이 실행 중인 스택에서 측정해 기록한 값이다(생성 시각은 파일 안에 있다).

| 구분 | 상태 | 근거 |
|---|---|---|
| 디자인 | PASS | 6개 화면을 실제 브라우저에서 렌더링, 스크린샷 |
| 시장 시세 | PASS | 엔진이 받은 NH FA/FB 실시간 틱이 스트림으로 도착 |
| 실시간 차트 | PASS | 240초 측정에서 실제 체결로 봉 갱신 6회, 틱 이벤트 286건, 순서 역전·중복 0. 체결이 없는 분은 봉이 생기지 않는다 |
| Quant | NOT_VERIFIED | 엔진 패킷의 후보를 그대로 읽지만 실제 후보가 아직 0건(발표 +3분 이후에만 계산) |
| LLM | NOT_VERIFIED | 실제 모델 결정은 기록·표시됨(전부 WAIT). 실제 ENTER/EXIT가 주문 경로를 지난 적은 없음 |
| Risk | PASS | 엔진 결과·저널 표시. 실제 진입 거부 사례는 아직 없음 |
| 주문 | BLOCKED | 엔진의 NH 주문이 꺼져 있음. 터미널이 켤 수 없고 켜서도 안 됨 |
| 체결 | BLOCKED | 주문이 없어 체결도 없음. 주문/체결 구분은 fixture로만 검증 |
| Thesis | PASS | 버전·근거 연결. 결정 연결은 추론임을 표시 |
| Replay | PASS | 실제 결정 재현, 미래 데이터 검사 |
| Research | BLOCKED | 적격 이벤트 0, 거래 0 |
| 안정성 | PASS | 재연결·재시작·오프라인 테스트 |
| 보안 | PASS | 로컬 한정, 토큰, GET 전용 |
| 실행 | PASS | 로컬 브라우저 확인 |
| Git | 커밋 후 확인 | 브랜치 `feat/week05-agentic-trading-terminal`. `results/dashboard_validation.json`은 push 전에 생성되므로 이 항목을 NOT_VERIFIED로 적는다 |

## 12. 지원 기능 / 미구현

지원: 위 6개 화면, 실시간 스트림과 재개, Decision Trace와 Inspector, 시점 Replay, Evidence Subgraph(연결 중복 제거), 패널 리사이즈·레이아웃 저장, 모바일 배치, SAMPLE 모드.

미구현:

- NH 계좌·주문·체결 조회(O1 구독 포함). 터미널은 NH 세션을 만들지 않는다.
- PostgreSQL과 정규화 스키마, Thesis 편집 UI, 수동 근거 등록 UI(Adapter 인터페이스 대신 저장소 파일만 읽음), 사내 문서 라이브러리 연동.
- 운영자 위험관리 액션, 사용자 계정 인증(로컬 토큰만 있음), 외부 배포.
- 손절·익절 가격선은 포지션과 후보가 모두 있을 때만 그려지며 실제 데이터로는 본 적이 없다.
- MGC 실시간 시세, 틱 단위(분 미만) Replay, CME 휴일 달력.
- Cumulative P&L·Drawdown·분포 차트는 거래가 생기면 그려지도록 되어 있지만 거래 0건이라 빈 상태만 확인했다.

## 13. 디렉터리

```text
week05/terminal/
├── README.md
├── requirements.txt
├── backend/        config · util · bus · market · decisions · live · research · app · serve
├── data/theses.json
├── frontend/       app/(6 화면 + api 프록시) · components · lib · e2e
├── tests/          fixtures(SAMPLE DATA) · sample_server · test_*.py
├── scripts/        start_terminal.ps1 · start_terminal.sh · collect_results.py
├── results/        dashboard_validation · realtime_connectivity · decision_trace_samples · integration_test_results
└── screenshots/
```

과제 안내의 `week05/dashboard/` 대신 `week05/terminal/`을 썼다. `week05/results/`와 `week05/screenshots/`는 기존 매크로 이벤트 연구 산출물이 쓰고 있어 덮어쓰지 않았다.
