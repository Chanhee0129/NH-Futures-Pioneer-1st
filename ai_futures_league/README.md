# AI Futures League — Generational Memory in Competitive Financial LLM Agents

**경쟁적 금융 LLM 에이전트의 세대 간 경험 계승과 투자 의사결정 변화** · NH Futures Pioneer 최종 프로젝트 (독립 트랙)

동일한 LLM(로컬 Qwen3-8B)에서 출발한 6개 에이전트가 두 리그로 나뉘어 실제 NH 해외 선물 시세로 경쟁한다.
**League M**은 거래가 끝날 때마다 자신의 메모리 파일을 직접 고쳐 써서 다음 세대에 최신본만 물려주고, **League N**은
같은 절차로 메모리를 쓰지만 다음 세대는 항상 빈 메모리에서 시작한다. LLM 가중치는 바꾸지 않는다 — 바뀌는 것은
에이전트가 스스로 쓰는 Markdown 메모리뿐이다.

> 수익성을 주장하지 않는다. Replay 3세대와 Live 1세대는 탐색적 관찰이며, 2026-11-30 NH DEMO 세션은 실시간 의사결정과
> 안전한 주문 실행 기능을 검증하기 위한 것이다.

## 결과 요약

[FINAL_REPORT.md](FINAL_REPORT.md) §0 표를 본다. 세부: [REPLAY_REPORT.md](REPLAY_REPORT.md),
[AGENT_COMPARISON_REPORT.md](AGENT_COMPARISON_REPORT.md), 기계 생성 표 [reports/GENERATED_TABLES.md](reports/GENERATED_TABLES.md).

## 문서

| 문서 | 내용 |
|---|---|
| [LEAGUE_DESIGN.md](LEAGUE_DESIGN.md) | 리그·정보 범위·결정 검증·선점·대화·실행 엔진·로그 |
| [MEMORY_PROTOCOL.md](MEMORY_PROTOCOL.md) | 메모리 파일·계승 규칙·검증·Diff·평가 지표 |
| [REPLAY_REPORT.md](REPLAY_REPORT.md) | 2026-11-25/26/27 Replay 3세대 × 3반복 결과 |
| [AGENT_COMPARISON_REPORT.md](AGENT_COMPARISON_REPORT.md) | Memory vs No-Memory, 메모리 사례 |
| [NH_DEMO_READINESS.md](NH_DEMO_READINESS.md) | Gate D 점검(실제 DEMO 읽기 전용 결과) |
| [TOMORROW_RUNBOOK.md](TOMORROW_RUNBOOK.md) | 2026-11-30 세션 운영 절차 |
| [FORWARD_PROTOCOL.json](FORWARD_PROTOCOL.json) | 라이브 G4 동결 프로토콜 |
| [DATA_MANIFEST.json](DATA_MANIFEST.json) | 데이터 출처·해시·재수집 방법 (원시 데이터는 Git 제외) |
| [LLM_COST_LEDGER.json](LLM_COST_LEDGER.json) | LLM 호출·토큰·비용 (전부 로컬, 0 USD) |
| [FINAL_REPORT.md](FINAL_REPORT.md) | 최종 보고 |

## 구조

```
ai_futures_league/
  league_manager.py          CLI (check, replay, live, web, approve-demo, stop/kill, status, report, freeze ...)
  configs/                   league.json (실험 설정, 승인 해시 대상), contracts.json, llm_policy.json, local.example.json
  prompts/                   trading_prompt.md, memory_update_prompt.md (과제 원문 + 형식 안내)
  league/                    runner (세대 진행), agent (프롬프트·LLM), decision (스키마·위험 검증), memory, reservations,
                             messages, accounts, logs (해시 체인)
  market_data/               specs, indicators, snapshot (Replay 시간순 공개), live (공유 NH 수집기), master
  execution/                 nh_client (DEMO 전용), approval (서버 측 승인 게이트), virtual_engine, nh_demo_engine,
                             readonly_check
  llm/provider.py            Ollama(로컬), OpenAI(정책상 차단), Scripted(오프라인 테스트) + 호출 원장
  evaluation/                metrics (프로그램 계산 지표), report
  ops/                       checks (환경 점검), live (라이브 세션 런처)
  web/                       FastAPI 서버 + 8페이지 SPA (127.0.0.1:8793), capture.py (Playwright 점검)
  agents/<ID>/memory|logs/   실제 메모리 파일과 객관적 로그 (커밋됨)
  database/                  실행별 이벤트·시장 스냅샷·오류, LLM 원장
  replicates/r2, r3/         독립 시드 반복 Replay
  reports/                   NH 점검, 지표, 생성 표, 스크린샷, 브라우저 점검, 테스트 결과
  scripts/*.ps1              Windows 실행 스크립트
  tests/                     pytest (Mock/Stub, 실제 주문 없음)
```

## 빠른 시작 (Windows PowerShell, 저장소 루트)

```powershell
python -m venv ai_futures_league\.venv
ai_futures_league\.venv\Scripts\python.exe -m pip install -r ai_futures_league\requirements.txt
Copy-Item ai_futures_league\configs\local.example.json ai_futures_league\configs\local.json   # 경로만 수정
.\ai_futures_league\scripts\start_llm.ps1      # 로컬 Qwen3-8B (portable Ollama, 127.0.0.1:11436)
.\ai_futures_league\scripts\check.ps1          # 전체 점검 (NH 읽기 전용)
.\ai_futures_league\scripts\web.ps1            # http://127.0.0.1:8793
```

| 기능 | 명령 |
|---|---|
| 오프라인 테스트 (LLM·NH 없음) | `ai_futures_league\.venv\Scripts\python.exe -m ai_futures_league.league_manager offline-test` |
| 과거 데이터 리플레이 | `.\ai_futures_league\scripts\replay.ps1` (`--replicate N`은 CLI) |
| 메모리 상태 | `.\ai_futures_league\scripts\memory_status.ps1` (갱신은 각 세대 종료 시 자동) |
| 실시간 시장 관찰 + 가상 거래 | `.\ai_futures_league\scripts\live_virtual.ps1` |
| 리허설 (3분 간격 6라운드, 별도 폴더, 주문 없음) | `... league_manager live --date <오늘> --rehearsal` |
| NH DEMO 실행 (승인 후) | `.\ai_futures_league\scripts\approve_demo.ps1` → `.\ai_futures_league\scripts\live_demo.ps1` |
| 긴급 중단 | `stop.ps1` (신규 진입) / `kill.ps1` (전체) / `status.ps1` / `flatten_demo.ps1` |
| 보고서 | `.\ai_futures_league\scripts\report.ps1` |
| 하루 한 번에 시작 | `.\ai_futures_league\scripts\start_day.ps1 [-Demo]` |
| 테스트 | `ai_futures_league\.venv\Scripts\python.exe -m pytest ai_futures_league\tests -q` |
| 브라우저 점검 | `ai_futures_league\.venv\Scripts\python.exe -m ai_futures_league.web.capture` |

## 실행 모드

1. **Offline Test** — Scripted provider, LLM·NH 없음 (테스트용, 결과로 쓰지 않음)
2. **Historical Replay** — 실제 NH 5분봉을 시간순으로 공개, 가상 체결
3. **Live Market Virtual Trading** — 실시간 NH DEMO 시세, 6개 가상계좌 (기본)
4. **NH DEMO Trading** — 3 + 사전 지정 에이전트 M-A의 승인된 결정을 NH DEMO 1계약으로 복제 (기본 비활성, 사용자 승인 필요)

## 안전 원칙

* NH REAL 주문 경로 없음(호스트 고정 `apidemo.futures.co.kr`, `NH_ENV=DEMO` 아니면 시작 거부).
* LLM은 구조화된 결정만 제출하고 프로그램이 검증·실행. LLM에는 도구·파일·API 접근이 없다.
* 위험 제한은 서버 측 설정이며 LLM·메모리로 바꿀 수 없다. DEMO 승인은 날짜·계좌 태그·설정 해시·지정 에이전트에 묶인다.
* 주문 타임아웃은 UNKNOWN — 재전송하지 않고 주문내역을 먼저 조회한다. 기존 포지션은 사용자 승인 없이 청산하지 않는다.
* API 키·토큰·계좌번호는 출력·저장하지 않는다. `configs/local.json`, `runtime/`, `market_data/raw/`는 Git 제외.
* 외부 유료 LLM 호출 0건(정책상 차단, `configs/llm_policy.json`). 모든 에이전트 호출은 로컬 모델.

## 재사용한 기존 구성요소 (기존 프로젝트는 변경하지 않음)

* NH 읽기 전용 클라이언트 설계·허용 목록: `futures_alpha_graph/connectors/nh_readonly.py` (브랜치 `feature/futures-alpha-graph-beta`)
* 주문 본문·응답 처리·재전송 금지 원칙: `week06/trading/nh.py`
* 공개 마스터 파일 파서: `futures_alpha_graph/connectors/nh_master.py`
* 5분봉 데이터(11/16–11/27 사본, 해시 기록): Futures Alpha Graph `artifacts/data/min5/`
* 디자인 토큰(`web/static/base.css`)과 차트 라이브러리(lightweight-charts): Futures Alpha Graph 프런트엔드
* 기존 백테스트 엔진은 재사용하지 않았다. 체결·비용·손익 계산은 새로 작성하고 테스트로 고정했다(`tests/test_finance_risk.py`,
  `tests/test_league_parts.py`).
