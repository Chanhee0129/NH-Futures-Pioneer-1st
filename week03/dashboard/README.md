# PECO Decision Explorer

**Quant × LLM Historical Decision Trace** — NH Futures Pioneer 1기 Team10 · Week03 (2026-11-03 ~ 11-04)

3주차 실제 운영 로그를 시간순으로 탐색하고, 이벤트를 클릭해 **Quant 규칙과 LLM이 무엇을 입력받아 어떤 이유로 판단했는지** 확인하는 읽기 전용 도구다.
주문 API·LLM 서버를 호출하지 않고 `week03/results/`의 기록만 읽는다.

![PECO Decision Explorer — 1920×1080](screenshots/peco_presentation_1920x1080.png)

## 실행

Node 20+ · Python 3.10+ (파서는 표준 라이브러리만 사용). 브라우저 자동화는 설치된 Edge/Chrome을 쓴다.

```powershell
cd week03/dashboard
npm install
npm run dev          # http://localhost:5173
```

| 명령 | 내용 |
|---|---|
| `npm run data` | `week03/results` → `public/data/replay.json` 재생성 + 무결성 검증 33항목 (실패 시 exit 1) |
| `npm run build` | 타입 검사 + 정적 빌드 (`dist/`, 상대 경로 — 정적 호스팅에 그대로 배포 가능) |
| `npm run preview` | 빌드본을 `http://localhost:4173`에서 확인 |
| `npm test` | 단위·컴포넌트 테스트 41개 (Vitest) |
| `node scripts/e2e.mjs` | 실제 브라우저 E2E 29항목 (`preview` 실행 중) |
| `npm run screenshot` | 1920×1080 PNG + 콘솔 오류·레이아웃 검사 (`preview` 실행 중). `DPR=2`로 고해상도 |

URL로 선택 상태를 공유한다: `?date=2026-11-04&event=E00393` (`event`는 replay.json의 실제 이벤트 ID), `&view=trade`, `?mode=presentation`(1920×1080 고정 캔버스, 실제 동작 화면 그대로).

## 사용 흐름

1. 왼쪽 **Date**에서 11월 4일 선택
2. 가운데 **Event Log**에서 시간순 로그 확인 (↑↓ 키, 상단 타임라인 마커, ◀ ▶ ▷ 버튼)
3. LLM 행(`LLM_RESPONSE`) 클릭
4. 오른쪽 **Input Context** — 모델이 받은 확률 변화·제안 방향·개표 상황·판단 기간 (입력에 없던 것: 뉴스·유가·손익)
5. **Why This Decision?** — 판정, 사유 원문, 경제 메커니즘, 반대 가설, 불확실성
6. **Hypothesis Assessment** — H+·H−·H0 평가. 클릭하면 모델 근거와 입력 가설 문장을 나란히 비교. 아래에 프롬프트 규칙 대조 결과
7. **Execution / Shadow Relation** — 같은 후보의 Quant 신호·실제 체결·손익, 판단과 주문의 시간 관계, 같은 거래의 이벤트 목록
8. **Raw Trace** — Input JSON · Model Response · Rule Evaluation · Source Log (파일:행). UI 근거에 쓰인 필드는 노란색으로 강조, Copy 제공

## 화면 구성

| 영역 | 내용 |
|---|---|
| Header | 제품명, Historical Replay · Shadow Mode, 모델, Data Source(출처·검증 결과), Reload, Presentation View |
| KPI | Actual Trades 9 · Net P&L −75 USD · Recorded LLM Decisions 4 (후보 5 → 요청 4 → 응답 4 → 유효 4, 생략 1) · LLM Execution Status QUANT ONLY |
| Activity Timeline | 날짜별 4개 레인: Quant 신호 / LLM 실제 호출 / LLM 사전심사·사후 / NH 체결. 마커 클릭 시 해당 이벤트로 이동 |
| 왼쪽 필터 | Date, View(Event·Trade), Source, LLM Result, Event Type, 세부 시스템 이벤트 표시 |
| Event Log | TIME · SOURCE · EVENT · RESULT · CONTEXT. 기본 102행(핵심 이벤트), 시스템 이벤트 포함 시 1,087행. Trade View는 거래별로 묶음 |
| Event Detail | 위 4–8 단계. 좁은 화면(< 1280px)에서는 Drawer로 열림 |

선택 상태는 `selectedEventId` 하나로 관리한다. 표·타임라인·상세·URL이 같은 이벤트를 가리킨다. 필터로 선택 행이 숨으면 표 위에 알림과 "필터 해제"가 나온다.

## LLM 기록의 네 가지 경우

| 경우 | 로그 표시 | 상세 화면 |
|---|---|---|
| 실제 LLM 응답 (11/04, 4건) | `LLM_RESPONSE` ALLOW ×3 · ABSTAIN ×1 | 입력·사유·가설·불확실성·원문 응답 |
| 실행 안 됨 (T7, 1건) | `SKIPPED` SKIPPED_DATA (회색) | **Execution Diagnostic** — 개표 중계 자료 828초 > 허용 300초, 모델 출력 NOT AVAILABLE, 판단 수에 미포함 |
| 사전 판단 (11/03 18:33) | `PRE-TRADE SCREENING` 태그, `DECISION` ABSTAIN ×2 | 고정 시각·3회 반복 일치. 실행기가 읽지 않아 **NOT LINKED** (재사용 기록 없음) |
| 사후 평가 (T7, 1건) | `POST_HOC` ALLOW, `POST-HOC` 태그 | **POST-HOC ASSESSMENT** — 당시 판단 아님, 주문 0건 |

사전심사 technical_v1의 실패 요청 6건은 `ERROR`로 남긴다(판단으로 쓰지 않음). 11/03 거래 4건은 LLM이 실행되지 않아 `NOT LINKED`다.

## "왜 이 판단인가"를 계산하는 방법

화면의 근거는 모두 기록된 값에서 나온다. 새 문장을 생성하지 않는다.

- **Quant 진입** — 기준 확률(설정 시각 포함)·관측 확률·Δ·임계값, 진입 검사 차단 사유, 진입 직전 호가 스프레드(≤ 5틱).
- **Quant 청산** — `run.py manage()`와 같은 기준(롱은 bid, 숏은 ask)으로 트리거 직전 기록 호가의 틱 손익을 다시 계산. 손절 4건·익절 3건이 모두 기준을 넘는 것을 확인한다.
  호가 장애 청산 2건(T5·T6)은 직전 호가의 거래소 시각이 그 전 기록과 같아 갱신되지 않았음을 보여 준다. T6에는 `quote_unavailable` 이벤트가 따로 없다.
- **LLM** — 실행 당시 프롬프트 원문(기록된 해시와 일치 확인)에서 판단 규칙 문장을 인용하고, 그 조건을 모델 출력 필드에 적용한다(**Rule Evaluation**).
  이것은 대시보드의 계산이며 모델의 사고 과정이 아니다. 모델 추론 텍스트는 저장되지 않았다(`think=false`).

규칙 대조로 드러난 점 (판단 검증에 쓰라고 표시함):

- **T5 ABSTAIN**: 모델이 `horizon=INCOMPATIBLE`을 냈는데 프롬프트는 이를 VETO 사유로 적었다 → 규칙상 VETO, 출력 ABSTAIN으로 **불일치**.
- **ALLOW 3건(T6·T8·T9)**: 조건 4개는 모두 충족한다. 다만 H+와 H−가 모두 POSSIBLE이라 프롬프트의 "반대 경로보다 상대적으로 강할 것"을 판단할 근거가 출력에 없다.
- H+·H− 사유가 입력으로 준 가설 문장을 그대로 반복했다. 불확실성 5개도 프롬프트가 지정한 항목명 그대로다. 프롬프트는 한국어 사유를 요구했지만 영어로 응답했다.
- 사전심사 H−: ALLOW 조건 미충족. 규칙 문장만으로는 ABSTAIN·VETO 중 무엇이어야 하는지 정해지지 않는다.

## 데이터 감사 (코드·로그 확인)

| 확인 항목 | 결과 | 근거 |
|---|---|---|
| Quant 신호 시각·입력·규칙 | 기록됨 | `events.jsonl` `political_signal_state.candidate`, manifest ±1%p |
| 주문·체결·청산 | 기록됨 | `order_intent`·`fill_confirmed`·`trade_completed`, `trades.csv` |
| LLM 호출 시작·완료 | 기록됨 (11/04) | `llm_cases/*.json` `started_at`·`completed_at` |
| 프롬프트·구조화 입력 | 기록됨 | manifest `llm_prompt`(해시 일치), `llm_cases` `payload`(입력 해시 재계산 5/5) |
| 응답 원문·판단·사유 | 기록됨 | `raw_text`와 저장된 `decision` 일치 4/4 |
| 추론(CoT) 텍스트 | **저장 안 됨** | `runtime.think=false` |
| Shadow ↔ 거래 매핑 | 기록됨 (11/04, 5/5) | `trade_links.json`: `entry_route=S1_RULE`, `llm_allowed_order=false` |
| 판단 재사용 | 없음 | 후보마다 1회 추론. 사전심사는 실행기와 연결 안 됨 |
| 뉴스 입력 | 없음 | 입력 = 확률 변화 + 개표 중계 + 상품 정보 |

`run.py`에서 `llm_policy=shadow`일 때 `gate_blockers()`는 항상 빈 목록을 반환한다. LLM 결과는 주문 경로로 돌아오지 않고, 9건 모두 S1 규칙으로 주문됐다.
유효 판단 4건 중 2건(T5·T6)은 주문 제출 후에 완료됐다.

사전심사 기록은 이 브랜치가 아니라 `feat/week03-semantic-screening` @ `236c5ac`의 `results/peco_semantic_20261103/`에만 있어 파서가 `git show`로 읽는다. 그 커밋에 닿지 못하면 `NOT AVAILABLE`이 되고 검증이 실패한다.

## 무결성 검증 (`npm run data`, 33/33 PASS)

| 항목 | 발표자료 | 원장 기록 |
|---|---:|---:|
| 왕복 거래 | 9 | 9 |
| 매매손익 · 수수료 · 순손익 | −39 · 36 · −75 USD | −39 · 36 · −75 USD |
| 11/03 · 11/04 순손익 | −25 · −50 USD | −25 · −50 USD |
| 임계값 · TP/SL · 최대 보유 | ±1%p · 20/20틱 · 60분 | 3/3 manifest 일치 |

그 밖에 `trades.csv`와 원장 일치 9/9, 수수료 검증 9/9, 종료 시 무포지션 3/3, `decision_timing` 재계산 일치 5/5, `llm_allowed_order=true` 0건, 프롬프트 해시 일치(실시간 2 · 사전심사 1), 공개 데이터 내 로컬 절대경로 0건을 확인한다.

발표자료와 다른 점:

- "LLM Mode: Shadow"는 11/04에만 해당한다. 11/03 실행에는 LLM 설정이 없다.
- ±2%p는 코드 기본값·과거 수집 표본의 설정이며 주문에 쓰이지 않았다.
- 지시서 후보 파일 중 `semantic_judgments.jsonl` 등은 위 별도 커밋에만 있고, `peco_semantic.py` 등은 `archive/week03-final-archive`에 보관된 이전 설계다. 최종 실행기는 `run.py` 하나다.

## 데이터 계층

`scripts/build_data.py` → `public/data/replay.json` (약 1.3 MB). 프런트엔드는 Zod 스키마로 검증해 읽는다.
이벤트 1,087건(핵심 107 + 확률·개표 관측 등, `nh_response` 43,649건은 세션별 집계 1행), 거래 9, 판단 8(실시간 5 · 사후 1 · 사전 2), 확률·호가 시계열 3세션.
모든 이벤트는 `id`, `ts_utc`·`ts_kst`, `source_file`(:행), `trade_id`, `judgment_id`, `provenance`(RECORDED / RETROSPECTIVE / SYNTHETIC TEST / NOT AVAILABLE), 원본 `payload`를 갖는다.

| 파일 | 역할 |
|---|---|
| `src/lib/events.ts` | 실제 이벤트 → 로그 행 분류 (Source · Event · Result · Context) |
| `src/lib/explain.ts` | 진입·청산 근거 재계산, 프롬프트 규칙 대조, 개표 입력 요약 |
| `src/state/store.tsx` | `selectedEventId`·필터·재생·URL 동기화 |
| `src/components/` | AppHeader · SideNav · ActivityTimeline · EventLogTable · EventDetailPanel |

## 안전

- 주문·시세·LLM 엔드포인트를 호출하지 않는다. `run.py`와 `results/`를 수정하지 않는다.
- 로컬 절대경로는 저장소 상대경로로 치환한다. 인증정보·계좌번호는 원본 이벤트에도 없다(테스트 포함).
- 공개 배포 전에 `public/data/replay.json`을 확인할 것. 거래 원장 payload에 모의계좌 예탁금 스냅샷(`deposit_before`)이 들어 있다.

## 한계

- 합성 Mock 시나리오는 출처 목록에 `SYNTHETIC TEST`로만 올렸고 내용은 검증하지 않았다.
- 시스템 이벤트를 모두 켜도 1,087행이라 가상 스크롤 없이 렌더링한다.
- 배포는 하지 않았다. `dist/`를 정적 호스팅에 올리면 된다.
