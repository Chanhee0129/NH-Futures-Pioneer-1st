# PECO Decision Explorer

**Quant × LLM Historical Decision Trace** — NH Futures Pioneer 1기 Team10 · Week03 (2026-11-03 ~ 11-04)

3주차 실제 거래 후보마다 **Quant 신호와 LLM의 병행 검토(Shadow Assessment)를 나란히 비교**하고, 이벤트를 클릭해 무엇을 입력받아 어떤 이유로 판단했는지 확인하는 읽기 전용 도구다.
주문은 모두 Quant 단독 경로로 실행됐다(Quant-Only Execution). LLM은 주문을 승인·차단하지 않았다.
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
| `npm run data` | `week03/results` → `public/data/replay.json` 재생성 + 무결성 검증 35항목 (실패 시 exit 1) |
| `npm run build` | 타입 검사 + 정적 빌드 (`dist/`, 상대 경로 — 정적 호스팅에 그대로 배포 가능) |
| `npm run preview` | 빌드본을 `http://localhost:4173`에서 확인 |
| `npm test` | 단위·컴포넌트·원본 대조 테스트 60개 (Vitest) |
| `node scripts/e2e.mjs` | 실제 브라우저 E2E 34항목 (`preview` 실행 중) |
| `npm run screenshot` | 1920×1080 PNG + 콘솔 오류·레이아웃 검사 (`preview` 실행 중). `DPR=2`로 고해상도 |

URL로 선택 상태를 공유한다: `?date=2026-11-04&event=E00393` (`event`는 replay.json의 실제 이벤트 ID, `date=all` 가능), `&view=event` / `&view=trade`, `?mode=presentation`(1920×1080 고정 캔버스, 실제 동작 화면 그대로).
기본 화면은 11월 4일 Hybrid Review이며 대표 사례 T8(주문 3.6초 전에 ALLOW 응답 완료, 주문은 Quant 단독)이 선택된다.

## Hybrid Review (기본 탭)

| TIME | TRADE | QUANT SIGNAL | LLM REVIEW | TIMING | ACTUAL RESULT |
|---|---|---|---|---|---|
| 11/03 T1–T4 | | 확률 변화 → LONG/SHORT | LLM NOT RUN | — | 실제 체결·손익 |
| 09:18:27 | T5 | SHORT −1.50%p | ABSTAIN · POLICY MISMATCH | Reviewed After Order (+414ms) | −2 USD |
| 09:37:24 | T6 | LONG +2.00%p | ALLOW | Reviewed After Order (+407ms) | −5 USD |
| 10:00:04 | T7 | LONG +1.00%p | SKIPPED_DATA (모델 출력 없음) | No Model Output | +15 USD |
| 10:24:15 | T8 | LONG +1.95%p | ALLOW | Reviewed Before Order (−3.6초) | −28 USD |
| 11:14:20 | T9 | LONG +1.15%p | ALLOW | Reviewed Before Order (−25.1초) | −30 USD |

거래를 선택하면 오른쪽 맨 위에 **QUANT ENGINE**(파랑)과 **LLM REVIEW**(보라) 카드가 같은 크기로 나란히 나오고, 그 아래 Integration Status가 표시된다(예: `LLM REVIEWED BEFORE ORDER · SHADOW ONLY` / `ORDER CONTROLLED BY QUANT`).
그 아래 **Why LLM Decided This**는 최종 판정 → 주요 사유 원문 → H+·H−·H0 → 전달 방향·기간 → 불확실성 순으로 보여 주고, Policy Audit과 Input Context는 펼침 패널에 둔다.
가운데 **Decision Timeline**은 선택 거래만 Quant 레인(Signal → Entry Check → Order → Fill)과 LLM 레인(Request → Response → Shadow Review)으로 그린다. 두 레인 사이에는 화살표가 없고, 주문 제출 시각만 세로 기준선으로 겹쳐 LLM 응답이 앞인지 뒤인지 보인다.
Hybrid Review와 Event Log는 같은 거래·이벤트 ID를 쓰며, "Event Log에서 보기"로 같은 이벤트를 로그에서 연다.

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
| KPI | Actual Trades 9 · Net P&L −75 USD · LLM Judgments(실시간 응답) 4 = ALLOW 3 · ABSTAIN 1 (요청 4 · 실행 안 됨 1, 사전심사 2·사후 1은 별도) · LLM Execution Status QUANT ONLY |
| Activity Timeline | 날짜별 4개 레인: Quant 신호 / LLM 실제 호출 / LLM 사전심사·사후 / NH 체결. 마커 클릭 시 해당 이벤트로 이동 |
| 탭 | Hybrid Review(거래별 Quant×LLM) · Event Log(시간순) · Trade Events(거래별 이벤트 묶음) |
| 왼쪽 필터 | Date, Source, LLM Records(실시간 응답·요청·실행 안 됨·사전심사·사후·기술 오류), Judgment(ALLOW·VETO·ABSTAIN), Event Type, 세부 시스템 이벤트. Hybrid Review에는 Date만 적용 |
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

## 판단 건수 집계 기준

KPI와 왼쪽 필터는 같은 함수(`llmCounts`)로 센다. 종류를 섞지 않는다.

| 종류 | 건수 | 판단 수에 포함 |
|---|---:|---|
| 실시간 모델 응답 (11/04) | 4 (ALLOW 3 · ABSTAIN 1) | 예 — "LLM Judgments" |
| 요청 전송 | 4 | 아니오 (응답 4와 1:1) |
| 실행 안 됨 SKIPPED_DATA (T7) | 1 | 아니오 — 시스템 상태 |
| 사전심사 고정 판단 (11/03) | 2 (반복 호출 6) | 별도 집계 |
| 사후 평가 (T7) | 1 | 별도 집계 |
| 사전심사 기술 오류 (technical_v1) | 6 | 아니오 |

Judgment 필터(ALLOW·ABSTAIN)는 기록 종류를 고르지 않으면 실시간 응답만 대상으로 한다.

## 모델 출력과 Policy Audit의 구분

- **Model Output / Why LLM Decided This** — 모델이 실제 출력한 값(`raw_text`)만 표시한다. ALLOW 옆에는 "제안 경로가 조건부로 가능하다는 개연성 판단이며 경제적 인과나 거래 수익성을 검증한 결과가 아님"과 프롬프트 원문 *"Plausibility is not alpha or profitability."*를 함께 보여 준다.
- **Policy Audit** — 대시보드가 프롬프트 규칙 문장을 출력 필드에 적용한 재검증이다(점선 테두리, "모델 출력 아님"). `POLICY MISMATCH` · `POLICY CONSISTENT` · `NOT DETERMINED`로 표시하고, `raw_text`에서 다시 읽은 필드와 프롬프트 해시 일치 여부를 함께 적는다.
- T5는 `raw_text`가 `horizon_assessment=INCOMPATIBLE`, `semantic_decision=ABSTAIN`이고, 실행 당시 프롬프트에 "VETO for an implausible relationship, clear horizon incompatibility, …"가 있어 **POLICY MISMATCH**로 표시한다. 로그 행·Hybrid 표·상세 헤더에 같은 표시가 붙는다.

## 호가 지연과 확정된 장애의 구분

| 거래 | 확정된 장애 (실행기 `quote_unavailable` 기록) | 호가 갱신 지연 (`quotes.csv` observed_at 반복) | 기록된 사유 |
|---|---|---|---|
| T5 | 1건 (09:23:54, `nh_quote_stale_or_clock_mismatch`) | 관측됨 (09:23:43 반복) | `oil_quote_unavailable` |
| T6 | **없음** | 관측됨 (09:48:43 반복) | `oil_quote_unavailable` |

두 거래가 나온 11/04 첫 세션의 실행 코드(code_sha256 `9ae6e677…`)는 저장소 이력 어디에도 없어 정확한 판정 조건은 확인할 수 없다. 화면에는 "기록된 사유 코드"로만 표시한다.
다음 세션 manifest부터 `quote_outage_seconds=300`(호가 공백 5분 허용)이 생겼다. 다음 세션과 11/03 실행 코드는 이력에서 찾았다(`run_new.py@30e1e5e7`, `run.py@3cfca3c8`).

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

## 원본 대조 테스트 (`src/test/raw.test.ts`)

파서를 거치지 않고 `week03/results`의 `trades.csv` · `llm_cases/*.json` · `trade_links.json` · `events.jsonl` · `quotes.csv` · `manifest.json`을 직접 읽어 화면 값과 비교한다.
거래 가격·손익·종료 시각, 판단 시각·결정·사유·가설(`raw_text` 기준), LLM 입력 후보 = S1 신호, 주문 시각·타이밍·`llm_allowed_order=false`, T5 불일치의 원본 근거, T5·T6 장애/지연 구분, 세션 코드 보존 여부를 검사한다.
이 테스트에서 파서가 마이크로초를 밀리초로 **반올림**해 화면 시각이 원본보다 1ms 늦게 보이는 문제를 찾아 **버림**으로 고쳤다(예: 원본 `10:24:20.447719` → 화면 `10:24:20.447`).

## 무결성 검증 (`npm run data`, 35/35 PASS)

| 항목 | 발표자료 | 원장 기록 |
|---|---:|---:|
| 왕복 거래 | 9 | 9 |
| 매매손익 · 수수료 · 순손익 | −39 · 36 · −75 USD | −39 · 36 · −75 USD |
| 11/03 · 11/04 순손익 | −25 · −50 USD | −25 · −50 USD |
| 임계값 · TP/SL · 최대 보유 | ±1%p · 20/20틱 · 60분 | 3/3 manifest 일치 |

그 밖에 `trades.csv`와 원장 일치 9/9, 수수료 검증 9/9, 종료 시 무포지션 3/3, `decision_timing` 재계산 일치 5/5, LLM 입력 후보 = S1 신호 5/5, `llm_result` 이벤트 시각·판정 = `llm_cases` 4/4, `llm_allowed_order=true` 0건, 프롬프트 해시 일치(실시간 2 · 사전심사 1), 공개 데이터 내 로컬 절대경로 0건을 확인한다.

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
| `src/lib/events.ts` | 실제 이벤트 → 로그 행 분류 (Source · Event · Result · Context · LLM 기록 종류 · Policy Audit) |
| `src/lib/hybrid.ts` | 거래별 Quant×LLM 행 (Hybrid Review), 타이밍·Integration Status |
| `src/lib/explain.ts` | 진입·청산 근거 재계산, 프롬프트 규칙 대조, 개표 입력 요약 |
| `src/state/store.tsx` | `selectedEventId`·필터·재생·URL 동기화 |
| `src/components/` | AppHeader · SideNav · ActivityTimeline · HybridReview(탭·표·2레인 타임라인) · EventLogTable · EventDetailPanel(비교 카드·판단 근거·Policy Audit·Raw Trace) |

## 안전

- 주문·시세·LLM 엔드포인트를 호출하지 않는다. `run.py`와 `results/`를 수정하지 않는다.
- 로컬 절대경로는 저장소 상대경로로 치환한다. 인증정보·계좌번호는 원본 이벤트에도 없다(테스트 포함).
- 공개 배포 전에 `public/data/replay.json`을 확인할 것. 거래 원장 payload에 모의계좌 예탁금 스냅샷(`deposit_before`)이 들어 있다.

## 한계

- 합성 Mock 시나리오는 출처 목록에 `SYNTHETIC TEST`로만 올렸고 내용은 검증하지 않았다.
- 시스템 이벤트를 모두 켜도 1,087행이라 가상 스크롤 없이 렌더링한다.
- 배포는 하지 않았다. `dist/`를 정적 호스팅에 올리면 된다.
