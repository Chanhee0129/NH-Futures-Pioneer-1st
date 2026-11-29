# FINAL_REPORT — AI Futures League (2026-11-30 01:30 KST 기준)

**경쟁적 금융 LLM 에이전트의 세대 간 경험 계승과 투자 의사결정 변화** — 개발·리플레이·준비 단계 최종 보고.
라이브 세대 G4(2026-11-30 15:00–18:00 KST)는 아직 실행 전이며, 실행 후 같은 명령으로 보고서가 갱신된다.

## 0. 완료 보고 표

| 평가 항목 | 결과 |
|---|---|
| 구현된 AI 에이전트 수 | 6 (League M: M-A, M-B, M-C / League N: N-A, N-B, N-C), 같은 로컬 모델 Qwen3-8B Q4_K_M |
| 실행한 Replay 세대 수 | 3세대(2026-11-25·26·27) × 3반복(r1·r2·r3) = 9 세대 실행 (폐기한 시도 2건 별도 기록) |
| 생성된 메모리 파일 수 | LLM 작성 54개(18개 × 3반복; 전부 검증 통과) + 빈 초기 메모리 18개. 라이브 리허설 6개(로컬, Git 제외) |
| Memory League 순손익 | Replay 합계 −763.00 USD (r1 −186.50, r2 −424.50, r3 −152.00) |
| No-Memory League 순손익 | Replay 합계 −597.25 USD (r1 −262.25, r2 −13.00, r3 −322.00) |
| 메모리 계승 성공 여부 | 성공. M은 매 세대 직전 자기 메모리만, N은 항상 빈 메모리를 입력받음(로그·테스트로 확인). 계승 메모리는 행동을 바꿨으나(진입 거절률 0.34 vs 0.67, 관망 비율 0.62 vs 0.20) 순손익 개선 증거 없음(비교 셀 6개 중 M 우위 2) |
| AI 간 대화 기능 | 작동. 메시지 324건(리그 내부, 라운드 종료 후 공개, 리그 간 격리). 인용의 대부분은 자기 메시지, 경쟁자 메시지 인용률 0.07–0.09 |
| 종목 선점 기능 | 작동. 요청 M 88 / N 129, 평균 성공률 0.72 / 0.49, 미사용 만료·권한 박탈 규칙 테스트 통과 |
| NH API 연결 상태 | NH DEMO 인증·읽기 전용 조회 정상(계좌 FLAT, 예수금 99,895 USD, 6개 월물·명세 확인). 실시간 수집기와 라이브 리허설 정상 |
| 실제 DEMO 주문 준비 상태 | Gate D 조건부 준비 — 주문 경로는 Mock 테스트로 검증, 실제 전송은 0회. 사용자 승인(`approve_demo.ps1`) 전에는 차단 |
| 실제 NH 주문 발생 건수 | **0** (REAL 0 / DEMO 0) |
| 추가 LLM 비용 | **0 USD** (전부 로컬 모델; OpenAI 모델 접근은 메타데이터 조회로만 확인, 유료 호출 0) |
| 전체 테스트 결과 | pytest 69 passed / 0 failed; Playwright 16개 화면(데스크톱·모바일 8페이지) 콘솔 오류 0, 실패 요청 0, 가로 넘침 0 |
| 웹사이트 실행 주소 | http://127.0.0.1:8793 (`.\ai_futures_league\scripts\web.ps1`) |
| 내일(오늘 15:00) 실행 명령 | `.\ai_futures_league\scripts\start_day.ps1` (가상) / 승인 후 `.\ai_futures_league\scripts\start_day.ps1 -Demo` |
| Git 브랜치 | `research/ai-futures-league` |
| Commit Hash | `1bfaf59` (구현·결과), `6aeb718` (LF 고정), 이 보고 갱신 커밋은 §7 |
| Push 성공 여부 | 성공 — `origin/research/ai-futures-league` = 로컬 `6aeb718` (해시 일치 확인) |

## 1. 무엇을 만들었나

* **League Manager**(`league_manager.py`, `league/runner.py`): 세대 진행, 6개 독립 가상계좌, 공유 시장 스냅샷, 병렬 LLM 판단,
  결정론적 위험 검증, 시드 우선순위 선점, 라운드 종료 후 공개되는 리그 대화, 17:45/17:55 규칙, 세대 종료 메모리 갱신,
  재시작 복구(`_resume`).
* **메모리 계승**(`league/memory.py`): 덮어쓰지 않는 버전 파일 + 메타, M/N 계승 규칙, 분량·미래 참조·인증정보·규칙 변경·
  타인 메모리 중복 검증, MEM-ID Diff.
* **실행**: Virtual Execution Engine(보수적 봉 체결 규칙), NH DEMO 클라이언트(DEMO 호스트 고정, 허용 목록, 주문 무재시도),
  서버 측 승인 게이트(날짜·계좌 태그·설정 해시·지정 에이전트·시간창·STOP/KILL, 3초 단일 사용 permit), NH DEMO 미러 엔진
  (주문 상태 원장, UNKNOWN 시 재전송 금지, 손절·익절·청산·대사, 재시작 시 자기 포지션 재인수), 계좌 배타 잠금.
* **시장 데이터**: NH 마스터·product-detail·product-expiry 기반 상품 선정, 결정론적 지표, Replay 시간순 공개, 라이브 공유 수집기.
* **웹사이트**(8페이지, SSE 실시간 이벤트), **평가 지표**(프로그램 계산), **운영 스크립트**(PowerShell 18개), **문서**.

## 2. 실행 준비 Gate

| Gate | 상태 | 근거 |
|---|---|---|
| A Platform Ready | PASS | 6 에이전트·독립 계좌·구조화 판단·대화·선점·실제 시장 데이터(Replay + 라이브 리허설)·웹 정상 |
| B Memory Ready | PASS | 실제 LLM 메모리 54개, 최신본 계승, 대조군 초기화, 과거 버전 보존, Diff·참조 연결, 객관적 로그 연결 |
| C Replay Ready | PASS | 실제 NH 5분봉, 미래 정보 차단 테스트, 손익·비용 계산 테스트, 3세대 × 3반복 |
| D NH DEMO Ready | 조건부 PASS | 실제 DEMO 계좌·월물·주문가능수량·계좌 상태 확인, 중복 방지·위험 관리·잠금·청산/복구 Mock 검증, 승인 필요 상태 유지. 실제 주문 경로 미실사용 ([NH_DEMO_READINESS.md](NH_DEMO_READINESS.md)) |

Gate D 통과는 주문 실행 준비를 뜻하며 수익성이나 실제 체결 완료를 뜻하지 않는다.

## 3. 연구 결과 요약 (Replay, 탐색적)

* **수익성**: 두 리그 모두 손실. 순손익 합계 M −763.00, N −597.25 USD. G1(처치 차이 없음)에서도 리그 간 차이가 −133.5 ~
  +116.75 USD로 흩어져, G2·G3의 차이(−152.5 ~ +144.5)는 표본 잡음과 구별되지 않는다.
* **Experience Learning**: 계승 메모리는 규칙 위반을 줄였다(진입 거절률 0.34 vs 0.67, 6셀 중 5셀) — 그러나 손실 셋업 반복률
  (34% vs 35%)과 성과는 그대로였다.
* **Strategy Divergence**: 거래 빈도는 갈라졌다(r1 M-C는 G2·G3 전부 관망, M-A는 계속 진입). 상품·방향은 모두 거의 LONG.
* **Trust Evolution**: 경쟁자 메시지 활용은 양 리그 모두 낮았고, 메모리 속 경쟁자 평가에 사실 오류가 있었다(M-B `MEM-052`).
* **Memory Bias**: 손실 후에도 "전략이 효과적"이라는 결론 유지(M-A `MEM-002`), 지난 세대 사실을 현재로 착각(M-B
  `DEC-003-M-B-R1`), 단정 표현 증가(M 29 vs N 4), 길이 누적(1,520 → 2,577 토큰). 참조 ID 자체는 모두 실재 — 오류는 지어낸
  기록이 아니라 잘못된 요약·해석에서 생겼다.
* **Memory Adaptation**: 수정은 잦고 삭제는 드묾(18회 중 2회). 결론보다 사례를 바꾸는 경향.

상세: [REPLAY_REPORT.md](REPLAY_REPORT.md), [AGENT_COMPARISON_REPORT.md](AGENT_COMPARISON_REPORT.md).

## 4. 오늘 개발 중 발견하고 고친 문제 (투명성)

1. 공유 Ollama(11435)가 00:32 다른 세션에 의해 종료 → 첫 공식 시도 전원 폴백, **폐기**. 전용 서버(11436) + LLM 상태 가드.
2. 시장 블록의 `max_stop_ticks`를 모델이 가격 차이로 오독 → 파일럿 **폐기**, 가격 단위 `max_stop_dist`로 교체(trading-v1.1).
3. 메모리 갱신 중 모델 측 오류("token repeat limit")를 재시도하지 않던 정책 → 제한된 재시도로 수정(memory-v1.1).
4. NH chart-minute를 당일 범위로 조회하면 1행만 반환 → 10일 범위로 수정(실측).
5. 주말 호가의 시세 나이가 음수로 계산되어 "신선"으로 판정될 수 있던 버그 → 과거 시각만 인정하도록 수정, 테스트 추가.
6. DEMO 대사 로그 인자 충돌(테스트가 발견), Replay 익절 판정의 부동소수 경계, 모바일 가로 넘침, 경쟁자 메시지 인용률에
   자기 인용이 섞이던 지표, 참조 ID 정규식이 한국어 조사 앞에서 ID를 자르던 버그(→ 실행 당시 "존재하지 않는 참조" 플래그는
   과대 집계; 재계산 결과 전부 실재) — 모두 수정.

## 5. 2026-11-30 세션에 대한 최종 질문

**사용자가 최소한의 설정과 명시적인 DEMO 승인만으로 AI Futures League를 실행할 수 있는가? — 예, 조건부로.**

* 가상 거래(Live Market Virtual Trading)는 `start_day.ps1` 한 번으로 실행된다(LLM 서버 → 점검 → 웹 → 세션 → 메모리 갱신 →
  보고서). 라이브 리허설로 실제 NH 데이터에서 전 과정을 확인했다.
* NH DEMO 주문은 `approve_demo.ps1`에서 확인 문구를 입력한 뒤 `start_day.ps1 -Demo`로 활성화된다.
* 남은 위험과 작업:
  1. **실제 주문 경로는 오늘 처음 사용된다.** 주문 본문은 11/25–26 실제 체결에 쓰인 week06 클라이언트와 같지만, 첫 주문 직후
     `status.ps1`로 상태 확인을 권장한다.
  2. 리허설은 휴장 중이라 체결이 일어나지 않았다. **CME 재개장(08:00 KST) 이후 리허설을 한 번 더** 실행하면 실시간 체결·
     스프레드 판정까지 확인된다(`... league_manager live --date 2026-11-30 --rehearsal`, 약 22분, 주문 없음).
  3. 지정 에이전트 M-A가 진입을 제안하지 않으면 DEMO 주문은 0건일 수 있다(사전 지정 규칙, 사후 교체 금지).
  4. 로컬 LLM 서버가 PC 재시작 후 꺼져 있으면 `start_llm.ps1`이 다시 띄운다(`start_day`에 포함).
  5. MES/MNQ/MYM/M2K 수수료(2 USD/side)는 미확인 가정이다.

## 6. 비용과 안전

* 외부 LLM 비용 0 USD. OpenAI `gpt-6-luna`, `gpt-4o-2024-11-20`은 접근 가능(메타데이터 조회)하나 무료 사용량 미확인·유료
  승인 없음 → 로컬 모델 사용(`reports/llm_environment.json`, `configs/llm_policy.json`).
* NH: REAL 0, DEMO 0. 읽기 전용 호출만 사용. API 키·토큰·계좌번호를 출력·저장하지 않았다. 원시 시장 데이터, 모델 입력
  스냅샷(`market.jsonl`), 프롬프트 원문(`llm_io.jsonl`), DEMO 원장은 Git 제외.
* 기존 프로젝트(`futures_alpha_graph/`, `etf_flow_lab/`, week01–06)와 동결된 Forward Test는 변경하지 않았다.

## 7. Git

브랜치 `research/ai-futures-league`(main `39f2665` 기반, 새 worktree `.claude/worktrees/ai-futures-league-b11a3e`).

| 커밋 | 내용 |
|---|---|
| `1bfaf59` | feat: build multi-agent futures league with generational memory and demo execution guards (358 files) |
| `6aeb718` | chore: keep ai_futures_league files LF so freeze hashes verify on clones |
| (다음 커밋) | docs: 이 표와 §0의 커밋·푸시 결과 기록 |

* 커밋 전 비밀값 검사(`python -m ai_futures_league.ops.secret_scan`): 358개 파일, 실제 자격증명 값 4종 대조, 발견 0.
* Git 제외: `configs/local.json`, `runtime/`(승인·잠금·DEMO 원장·리허설·파일럿), `market_data/raw/`, `**/market.jsonl`,
  `**/llm_io.jsonl`, `.venv/`. force push 없음, 기존 브랜치 변경 없음, main에 병합하지 않음.
