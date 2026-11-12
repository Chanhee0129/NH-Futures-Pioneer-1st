# PECO | Hybrid Decision Intelligence

**Rule-Based Trading × LLM Semantic Screening** — NH Futures Pioneer 1기 Team10 · Week03 (2026-11-03 ~ 11-04)

실제로 수행한 Week03 모의매매를 시간순으로 다시 보는 **읽기 전용 Historical Replay Dashboard**다.
새 매매 시스템이 아니다. 주문 API·LLM 서버를 호출하지 않고, `week03/results/`의 기록만 읽는다.

![PECO presentation capture](screenshots/peco_presentation_1920x1080.png)

## 실행

Node 20+ · Python 3.10+ (파서는 표준 라이브러리만 사용). 브라우저 자동화는 설치된 Edge/Chrome을 쓴다.

```powershell
cd week03/dashboard
npm install
npm run dev          # http://localhost:5173
```

| 명령 | 내용 |
|---|---|
| `npm run data` | `week03/results` → `public/data/replay.json` 재생성 + 무결성 검증 (실패 시 exit 1) |
| `npm run build` | 타입 검사 + 정적 빌드 (`dist/`, 상대 경로 base — 정적 호스팅에 그대로 배포 가능) |
| `npm run preview` | 빌드본을 `http://localhost:4173`에서 확인 |
| `npm test` | 단위·컴포넌트 테스트 (Vitest) |
| `npm run screenshot` | 발표용 1920×1080 PNG 생성 + 콘솔 오류·잘림 검사 (`preview` 실행 중이어야 함) |
| `node scripts/e2e.mjs` | 브라우저 E2E 27항목 (`preview` 실행 중이어야 함) |

URL 옵션: `?mode=presentation` (1920×1080 고정 캔버스), `&static=1` (애니메이션 정지), `&trade=T9` (초기 선택), `&day=2026-11-04`.

## 화면 구성

| 영역 | 내용 |
|---|---|
| Header · KPI | 재생 상태, 모델·모드·데이터 상태(검증 결과와 동기화), 날짜 선택, 거래 9 / 순손익 −$75 / LLM 판단 4 / ORDER CONTROL |
| Strategy Thesis | 실제 운영 설정(3/3 manifest), H+·H−·H0 가설과 선택한 판단의 평가, 기록된 평가 플래그, 출처 상태 |
| Hybrid Decision Graph | S1(실제 주문 경로)과 S2(LLM 의견 경로)의 **기록된** 데이터 흐름. 실선=기록된 흐름, 점선=Shadow·비활성 |
| Decision Timeline | 선택 거래의 2-레인 이벤트 시퀀스, Polymarket 확률·MCLZ26 호가 차트, 리플레이(PLAY/PAUSE/RESTART/PREV/NEXT, 1x·2x·4x) |
| LLM Decision Inspector | 입력·메커니즘·경쟁 가설·불확실성·최종 판단, 원본 응답·입력 JSON·프롬프트 |
| Actual vs Shadow | S1 실제 결과와 S2 의견 비교. 반사실적 손익은 `NOT ESTIMABLE` |
| Audit Log Terminal | 실제 로그 1,087건 탐색: 검색, 컴포넌트·범위 필터, 원본 JSON, 로그 ID 복사, 원본 파일·행 번호 |

거래·판단·로그 행·그래프 노드·차트 마커 중 무엇을 눌러도 나머지 패널이 같은 이벤트로 이동한다.

## 데이터 감사 결과 (코드·로그 확인)

| 확인 항목 | 결과 | 근거 |
|---|---|---|
| Quant 신호 시각·입력·규칙 | 기록됨 | `events.jsonl` `political_signal_state.candidate` (기준 확률 대비 ±1%p) |
| 주문 요청·체결·청산 | 기록됨 | `order_intent`·`fill_confirmed`·`trade_completed`, `trades.csv` |
| LLM 호출 시작·완료 시각 | 기록됨 (11/04) | `llm_cases/*.json` `started_at`·`completed_at` |
| LLM 프롬프트·구조화 입력 | 기록됨 | `manifest.json` `llm_prompt`, `llm_cases` `payload` (입력 해시 재계산 5/5 일치) |
| 모델 응답 원문·판단·근거 | 기록됨 | `llm_cases` `raw_text`·`decision` (원문과 저장 판단 4/4 일치) |
| LLM 추론(CoT) 텍스트 | **저장 안 됨** | `runtime.think=false` — 화면은 `STRUCTURED DECISION EXPLANATION`만 표시 |
| Shadow 결과 ↔ 실제 거래 매핑 | 기록됨 (11/04, 5/5) | `trade_links.json` (`decision_timing`, `entry_route=S1_RULE`, `llm_allowed_order=false`) |
| 입력·판단 재사용 | 실거래 평가는 후보당 1회 추론, 재사용 없음 | `run.py` `CandidateReviewer.submit` |
| 뉴스 입력 | 없음 | LLM 입력 = 확률 변화 + 개표 중계 + 상품 정보 |

**두 시스템의 데이터 교환 범위** (`run.py`):
S1이 만든 후보의 사본이 LLM 워커로 전달된다(단방향). `llm_policy=shadow`에서 `gate_blockers()`는 항상 빈 목록을 반환하므로
LLM 결과는 주문 경로로 돌아오지 않는다. 주문은 9건 모두 S1 규칙으로 제출됐고, LLM 판단은 사후에 `trade_links.json`으로 연결만 됐다.
실제로 유효 판단 4건 중 2건은 주문 제출 **후**에 완료됐다(T5 ABSTAIN, T6 ALLOW).

### LLM 기록의 세 종류

| 종류 | 건수 | 화면 표기 | 출처 |
|---|---|---|---|
| 실시간 후보 평가 (11/04) | 후보 5 → 판단 4 (ALLOW 3, ABSTAIN 1), 생략 1 (`SKIPPED_DATA`) | `RECORDED` | `results/new_run_20261104_*/llm_cases/` |
| 사후 재평가 (T7) | 1 (ALLOW, `orders_generated=0`) | `RETROSPECTIVE` — 판단 수에 미포함 | `results/llm_replay_20261104_102052_d0d508/` |
| 사전 Frozen Screening (11/03 18:34 KST) | 유효 6회 → H+·H− 모두 ABSTAIN | `RECORDED`, **거래 매핑 기록 없음** | `feat/week03-semantic-screening` @ `236c5ac` `results/peco_semantic_20261103/` |

Frozen Screening은 현재 브랜치가 아닌 별도 커밋에만 있어 파서가 `git show 236c5ac:…`로 읽는다.
그 커밋에 닿지 못하면 해당 항목은 `NOT AVAILABLE`이 되고 검증이 실패한다.
실행기(`run.py`)는 이 Frozen 판단을 읽지 않았고 매핑 산출물(`shadow_comparison.csv`)도 헤더뿐이다.
그래서 거래별로는 `applicable_from`과 신호 시각만 비교해 `IN TIME · NOT MAPPED`(T4–T9) 또는 `POST-HOC ONLY`(T1–T3)로 표시하며, 이 비교는 `RETROSPECTIVE`로 분류한다.

## 무결성 검증

`npm run data` 실행 시 31개 항목을 검사하고 `public/data/validation.json`에 남긴다. 현재 **31/31 PASS**.

| 항목 | 발표자료 | 원장 기록 |
|---|---:|---:|
| 왕복 거래 | 9 | 9 |
| 매매손익 | −39 USD | −39 USD |
| 수수료 | 36 USD | 36 USD |
| 순손익 | −75 USD | −75 USD |
| 11/03 · 11/04 | −25 · −50 USD | −25 · −50 USD |
| 임계값 · TP/SL · 최대 보유 | ±1%p · 20/20틱 · 60분 | 3/3 manifest 일치 |

그 밖에 `trades.csv`와 `trade_completed` 일치(9/9), 수수료 검증(9/9), 종료 시 무포지션(3/3), `decision_timing` 재계산 일치(5/5),
`llm_allowed_order=true` 0건, 공개 데이터 내 로컬 절대경로 0건을 확인한다.

### 발표자료와 다른 점·주의할 점

- **"LLM Mode: Shadow"는 11/04에만 해당한다.** 11/03 실행 manifest에는 LLM 설정이 없고 거래별 판단 기록도 없다(4거래).
- **±2%p는 주문에 쓰이지 않았다.** 코드 기본값이자 Frozen Screening이 참조한 수집 표본의 설정이다. 실제 세 실행은 모두 ±1%p.
- 지시서의 후보 파일(`semantic_judgments.jsonl`, `screening_summary.json`, `run_manifest.json`, `shadow_comparison.csv`)은 위 별도 커밋에만 있다.
  `local_client.py`·`peco_semantic.py`·`peco_shadow_runner.py`·`peco_shadow_report.py`는 `archive/week03-final-archive`의 `week03/archive/src/`에 보관된 이전 설계이며 최종 실행기는 `run.py` 단일 파일이다.
- 합성 Mock 시나리오(ALLOW·VETO·ABSTAIN·MISSED_PROFIT·POSTHOC)는 `SYNTHETIC TEST`로만 분류하고 재생 화면에 넣지 않았다. 목록만 확인했고 내용은 검증하지 않았다.
- 프롬프트는 한국어 사유를 요구했지만 모델은 영어로 답했다. 원문 그대로 표시한다.

## 데이터 계층

`scripts/build_data.py` → `public/data/replay.json` (약 1.2 MB). 프런트엔드는 이 파일을 Zod 스키마로 검증해 읽는다.

| 엔티티 | 수 | 비고 |
|---|---:|---|
| `sessions` | 3 | 실행 설정·코드 해시·LLM 프롬프트 |
| `trades` | 9 | 신호·주문·체결·손익, 판단 연결, Frozen 시간 적격성 |
| `judgments` | 8 | 실시간 5 · 사후 1 · Frozen 2 |
| `events` | 1,087 | 핵심 107 + 확률·개표 관측. `nh_response` 43,649건은 세션별 집계 1행 |
| `series` | 3 | Polymarket 표시 확률, MCLZ26 호가 (원본 CSV 그대로) |
| `registry` · `validation` | 10 · 31 | 출처 분류, 검증 결과 |

모든 이벤트는 `id`, `ts_utc`·`ts_kst`, `source_file`(:행), `trade_id`, `judgment_id`, `provenance`, 원본 `payload`를 갖는다.
출처 상태는 `RECORDED` / `SYNTHETIC TEST` / `RETROSPECTIVE` / `NOT AVAILABLE` 네 가지다. 원본에 없는 값은 `null`로 두고 화면에 `N/A`·`NOT RECORDED`로 표시한다.

**대표 이벤트**(초기 선택)는 파서가 규칙으로 고른다: 실시간 판단이 유효하고 기록된 `decision_timing`이 `BEFORE_ORDER`인 첫 거래 → T8 (11/04 10:24 KST).

## 안전

- 주문·시세·LLM 엔드포인트를 호출하지 않는다. `run.py`와 `results/`를 수정하지 않는다.
- 원본 로그의 로컬 절대경로는 저장소 상대경로로 치환한다. 인증정보·계좌번호는 원본 이벤트에도 없다(검사 포함).
- 공개 배포 전에는 `public/data/replay.json`을 한 번 더 확인할 것. 모의계좌 예탁금 스냅샷(`deposit_before`)이 거래 원장 payload에 포함돼 있다.

## 한계

- 기록된 호가는 실행 중인 세션 구간에만 있다(11/04 10:05–10:14 공백).
- 일반 모드는 1840px 설계 폭 기준이며 더 좁은 창에서는 전체를 비례 축소한다. 모바일 레이아웃은 없다.
- 배포는 하지 않았다. `dist/`를 정적 호스팅에 올리면 된다.
