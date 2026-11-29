# TOMORROW_RUNBOOK — 2026-11-30 (월) AI Futures League 라이브 세션

> 이 문서는 2026-11-30 15:00–18:00 KST 세션용이다. 모든 명령은 **저장소 루트**
> (이 작업에 쓰인 git worktree `.claude\worktrees\ai-futures-league-b11a3e`, 브랜치 `research/ai-futures-league`)에서
> PowerShell로 실행한다.
> 오늘 세션의 목적은 **실시간 에이전트 의사결정과 안전한 주문 실행 기능 검증**이며, 투자 알파 검증이 아니다.

## 0. 한눈에 보기

| 할 일 | 명령 |
|---|---|
| 한 번에 시작 (가상 거래만) | `.\ai_futures_league\scripts\start_day.ps1` |
| 한 번에 시작 (+ NH DEMO, 승인 후) | `.\ai_futures_league\scripts\start_day.ps1 -Demo` |
| 웹사이트 | http://127.0.0.1:8793 |
| 신규 진입 중단 | `.\ai_futures_league\scripts\stop.ps1` |
| 전체 중단 | `.\ai_futures_league\scripts\kill.ps1` |
| 상태(계좌·미체결·플래그) | `.\ai_futures_league\scripts\status.ps1` |

## 1. 시작 전 (13:30–14:40 KST 권장)

1. **PC**: 전원 연결, 절전 해제 확인(실행 중에는 프로그램이 절전을 막지만 덮개 닫기·수동 절전은 막지 못함). VPN(ProtonVPN `ProTUN`)은
   끈다 — 11/12에 VPN이 시세 지연의 원인이었다. C:와 D: 여유 공간 3 GB 이상.
2. **시계**: `check`가 NTP 오차를 보여준다. 1초 이상이면 관리자 PowerShell에서 `w32tm /resync`(사용자 작업).
3. **인증정보 경로**: `ai_futures_league\configs\local.json`(Git 제외)에 **경로만** 있다.
   - NH 해외 DEMO: `.claude\worktrees\cool-solomon-fca114\week06\.env` (`NH_ENV=DEMO`, `NH_DEMO_OVERSEAS_APP_KEY`, `NH_DEMO_OVERSEAS_APP_SECRET`)
   - 키 값을 이 저장소에 복사하지 않는다.
4. **로컬 LLM 서버 시작** (이미 떠 있으면 그대로 둠):
   ```powershell
   .\ai_futures_league\scripts\start_llm.ps1
   ```
5. **전체 점검** (NH는 읽기 전용 호출만, 주문 없음):
   ```powershell
   .\ai_futures_league\scripts\check.ps1
   ```
   결과 `overall`: `READY`(DEMO 가능) / `READY_VIRTUAL_ONLY`(가상만) / `NOT_READY`. 상세는
   `ai_futures_league\reports\env_check_latest.json`. 확인할 것: `nh.ok`(인증, 계좌 FLAT, 명세 일치, 월물 동일),
   `memory_inheritance.next_generation = 4`, `other_executors.hits = []`, `llm.ok`.
6. **다른 실행기 중지 확인**: 같은 DEMO 계좌에 주문을 보내는 다른 세션(week03/04/05/06 러너, competition_day 등)이 없어야
   한다. `check`가 명령줄로 탐지하지만, 다른 PC/앱(NH HTS 포함)에서의 주문은 탐지하지 못한다.
7. (선택) **프로토콜 해시 기록**: `.\ai_futures_league\scripts\freeze.ps1` → `reports\protocol_freeze.json`.
8. (권장, 13:00–14:20) **장중 리허설** — 00:56 리허설은 휴장 중이라 체결을 확인하지 못했다. 시장이 열린 뒤 한 번 실행하면
   실시간 호가 신선도·스프레드 판정·가상 체결까지 확인된다. 3분 간격 6라운드(약 22분), 별도 폴더, **주문 없음**:
   ```powershell
   ai_futures_league\.venv\Scripts\python.exe -X utf8 -m ai_futures_league.league_manager live --date 2026-11-30 --rehearsal
   ```
   결과 폴더는 `ai_futures_league\runtime\rehearsal\<시각>\`. 본 실험 기록(`agents\`, `database\`)에는 영향이 없다.
   본 세션과 LLM 서버를 같이 쓰므로 14:30 이전에 끝나도록 시작한다.

## 2. NH DEMO 주문을 쓸 경우에만 — 승인 (14:40–14:55)

NH DEMO 주문은 기본 **비활성**이다. 사용자가 아래 명령을 직접 실행하고 확인 문구를 직접 입력해야만 오늘 날짜·이 계좌·
지정 에이전트에 한해 활성화된다. 웹사이트에는 승인 기능이 없다.

```powershell
.\ai_futures_league\scripts\approve_demo.ps1
```

승인 범위(기본값, 이보다 넓게 설정 불가): 날짜 2026-11-30 · 계좌 = 현재 DEMO 자격증명 · 에이전트 **M-A**(사전 지정) ·
최대 1계약 · 일일 손실 100 USD · 창 15:00–18:00 · 17:45 신규 진입 금지 · 17:55 청산.
입력할 문구: `I APPROVE NH DEMO ORDERS FOR 2026-11-30 AGENT M-A`

승인 파일: `ai_futures_league\runtime\approvals\demo_approval_20261130.json` (Git 제외). 설정 파일이 바뀌면 해시가 달라져
승인이 자동 무효가 된다. 승인을 취소하려면 이 파일을 삭제한다.

## 3. 실시간 세션 시작 (14:50 이전)

```powershell
# 가상 거래만 (NH DEMO 주문 없음)
.\ai_futures_league\scripts\start_day.ps1

# 또는 NH DEMO 미러 포함 (2단계 승인 필요; 승인이 없으면 시작을 거부함)
.\ai_futures_league\scripts\start_day.ps1 -Demo
```

`start_day`는 LLM 서버 → check → 웹사이트(백그라운드, 8793) → 라이브 세션 순으로 실행한다. 라이브만 따로:
`.\ai_futures_league\scripts\live_virtual.ps1` 또는 `.\ai_futures_league\scripts\live_demo.ps1`.
웹만 따로: `.\ai_futures_league\scripts\web.ps1`.

진행:
* 15:00 전에는 시세만 30초 간격으로 확인하며 대기한다.
* 15:00, 15:30, 16:00, 16:30, 17:00, 17:30에 6개 에이전트가 판단한다(공유 시세 1회 수집, 에이전트별 NH 호출 없음).
* 가상 체결은 관측 bid/ask 기준. 손절·익절은 10초 간격 시세로 집행.
* `-Demo`이면 M-A의 **승인된** 진입·청산만 NH DEMO 1계약 시장가로 복제된다. 나머지 5명은 가상 실행만.
* 15:10 이후에 시작하면 지난 라운드는 건너뛴다(늦은 판단 없음).

웹사이트(http://127.0.0.1:8793): League Arena(실시간 카드·Feed), Market & Resources(호가·선점), Agent Conversations,
Memory Evolution, Trades & Decisions, System & Research(위험 상태, 승인 상태, 오류, 긴급 정지).

## 4. 위험 제한 (서버 측, LLM·메모리로 변경 불가)

최대 1계약 · 하루 신규 진입 2회 · 손절 필수, 손절까지 예상 손실(비용 포함) ≤ 50 USD · 일일 손실 min(100 USD, 0.5%) 도달 시
진입 금지 · 17:45 이후 진입 금지 · 17:55 전량 청산 · 물타기/마틴게일 금지 · 스프레드 > 4틱, 시세 90초 이상 지연, 5분봉
7분 이상 지연 상품 진입 금지. 손절 설정이 실제 최대 손실을 보장하지 않는다(갭·슬리피지).

## 5. 오류 대응

| 상황 | 시스템 동작 | 사용자 조치 |
|---|---|---|
| LLM 서버 다운 | 해당 라운드 판단 NO_TRADE(FALLBACK), 포지션은 손절 유지 | `start_llm.ps1` 재실행 |
| 시세 지연·스프레드 과다 | 해당 상품 신규 진입 차단 | VPN/네트워크 확인 |
| NH 주문 응답 불명확(타임아웃) | UNKNOWN 기록, **재전송 안 함**, 주문내역 조회, 신규 진입 차단 | `status.ps1`로 확인 |
| 청산 미확인 | FLAT으로 표시하지 않고 EXIT_PENDING/UNKNOWN | `status.ps1`, 필요 시 `flatten_demo.ps1` 또는 NH 앱 |
| 시작 시 계좌에 기존 포지션·미체결 | DEMO 진입 전부 차단, 기존 포지션 **건드리지 않음** | 직접 정리 후 재시작 |
| 프로그램 재시작 | 실제 계좌·주문을 다시 조회해 같은 규칙으로 판단 | 기존 lock 파일 안내가 나오면 다른 실행기 없음을 확인 후 삭제 |
| 다른 실행기 탐지 | `--demo` 시작 거부 | 해당 프로세스 종료 후 재시작 |

## 6. 긴급 정지

```powershell
.\ai_futures_league\scripts\stop.ps1      # 신규 진입만 중단 (청산은 계속 가능)
.\ai_futures_league\scripts\resume.ps1    # STOP 해제
.\ai_futures_league\scripts\kill.ps1      # 모든 에이전트 중단 → 자기 DEMO 포지션 청산(승인된 청산 규칙) → 대사
.\ai_futures_league\scripts\status.ps1    # 위험 상태 / 미체결 / 포지션 확인 (읽기 전용)
.\ai_futures_league\scripts\flatten_demo.ps1   # (복구용) 리그 월물 DEMO 포지션 청산, 확인 문구 필요
```
웹 System 페이지 버튼: 신규 진입 중단(STOP), 모든 에이전트 중단(KILL, 문구 입력), NH DEMO 포지션 청산 요청(문구 입력).

## 7. 종료 후 (18:00–)

* 18:00 세션 종료 → 자동으로 6개 에이전트 메모리 갱신(`memory_gen_004.md`) → 보고서 재생성.
* 메모리 확인: `.\ai_futures_league\scripts\memory_status.ps1`, 웹 Memory Evolution(G3→G4 Diff).
* 보고서: `.\ai_futures_league\scripts\report.ps1` → `reports\GENERATED_TABLES.md`, `reports\metrics.json`,
  `LLM_COST_LEDGER.json`, `DATA_MANIFEST.json`.
* DEMO를 사용했다면 `status.ps1`로 포지션 0·미체결 0 확인. 원장: `runtime\nh_demo\orders.jsonl`(Git 제외, 주문번호 포함).
* 커밋 전 비밀값 검사 후 연구 브랜치 `research/ai-futures-league`에만 커밋.
