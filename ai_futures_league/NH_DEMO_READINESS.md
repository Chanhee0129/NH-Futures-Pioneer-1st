# NH_DEMO_READINESS — Gate D 점검 (2026-11-30)

결론: **Gate D = 승인 대기 상태로 준비됨(조건부).** 주문 실행 경로는 오늘 실제 NH로 한 번도 전송되지 않았다(개발 단계
주문 금지). 모든 사전 점검은 실제 NH DEMO 읽기 전용 호출로 확인했고, 주문·체결·장애 처리 로직은 Mock 테스트로 검증했다.
첫 실제 DEMO 주문이 이 코드 경로의 첫 실사용이 된다. Gate D 통과는 주문 실행 준비를 뜻하며 수익성 검증이나 체결 완료를
뜻하지 않는다. 사용자가 `approve_demo.ps1`로 승인하지 않으면 시스템은 Live Market Virtual Trading으로만 동작한다.

## 1. 실제 NH DEMO 읽기 전용 점검 (2026-11-30 00:12 KST, 주문 0건)

근거: `reports/nh_checks/nh_readonly_check_20261130T001241.json` (계좌번호·키·토큰·주문번호 없음)

| 항목 | 결과 |
|---|---|
| 환경 | DEMO 호스트 `apidemo.futures.co.kr`, 자격증명 파일 `NH_ENV=DEMO` |
| 인증 | OK |
| 예수금 / 주문가능금액 | 99,895 USD / 99,895 USD (USD, biz_dt 20261130) |
| 이전 손익·수수료 (누적 필드) | cls_pl_amt −49 USD, fee 56 USD (이전 세션들의 기록, 이번 프로젝트 무관) |
| 미결제 포지션 | 0 |
| 미체결 주문 | 0 |
| 당일 주문 | 0 |
| API 호출 | 45회, 오류 0 (token, deposit, open-interest, order-history, product-detail, market-operations, product-expiry, bid-price, orderable-quantity) |

## 2. 상품·월물·명세 (NH product-detail / product-expiry / master)

| 상품 | 선택 월물 | 만기 = 최초통지 | 남은 일수 | Tick / Tick Value / 승수 | 증거금 | 시장가 주문가능 (매수/매도) |
|---|---|---|---|---|---|---|
| MGC | MGCG27 | 2027-01-29 | 60 | 0.1 / 1.00 / 10 | 2,334 | 42 / 42 |
| MCL | MCLF27 | 2026-12-18 | 18 | 0.01 / 1.00 / 100 | 860 | 115 / 115 |
| MES | MESZ26 | 2026-12-18 | 18 | 0.25 / 1.25 / 5 | 2,860 | 34 / 34 |
| MNQ | MNQZ26 | 2026-12-18 | 18 | 0.25 / 0.50 / 2 | 4,602 | 21 / 21 |
| MYM | MYMZ26 | 2026-12-18 | 18 | 1 / 0.50 / 0.5 | 1,665 | 59 / 59 |
| M2K | M2KZ26 | 2026-12-18 | 18 | 0.1 / 0.50 / 5 | 1,218 | 81 / 81 |

* MGCZ26은 만기·최초통지가 **2026-11-30(오늘)**이라 제외했다(규칙: 7일 초과).
* 6개 명세 모두 CME 공시값과 일치(`market_data/specs.verify_against_check`, `check`가 매번 재확인; 불일치 시 NOT_READY).
* 점검 시각은 주말(시장 휴장) — 호가는 금요일 값이라 스프레드가 넓다. 실시간 신선도는 세션 중 `max_quote_age 90 s`,
  `max_spread 4 ticks`로 상품별 진입 가능 여부를 다시 판정한다.
* 수수료: MGC 2 USD/side, MCL 왕복 4 USD는 11/12 DEMO 예수금 변화로 확인. MES/MNQ/MYM/M2K 2 USD/side는 **미확인 가정**.
* 최소 1계약으로 위험 제한(손절까지 ≤ 50 USD)을 지킬 수 있는 최대 손절 거리: MGC 4.3, MCL 0.43, MES 8.25, MNQ 22.25,
  MYM 89, M2K 8.9 (가격 단위, Replay 비용 가정 기준). 모두 > 0 이므로 6개 모두 거래 가능.

## 3. 계좌 구성

NH 해외 DEMO 자격증명은 **1개**뿐이다(`cool-solomon-fca114/week06/.env`). 따라서:
* 6개 에이전트는 독립 가상계좌에서 경쟁(연구 비교용, 메모리도 가상 기록으로 갱신).
* 사전 지정 에이전트 **M-A**(Memory 리그 첫 에이전트, 세션 전 고정)의 승인된 진입·청산만 DEMO 1계약으로 복제.
* DEMO 체결은 별도 원장 `runtime/nh_demo/orders.jsonl`(Git 제외)에 기록, 가상 결과와 혼합하지 않음.
* 여러 에이전트가 같은 실제 계좌에 독립적으로 주문하는 구조는 없다.

## 4. Gate D 체크리스트

| 항목 | 상태 | 근거 |
|---|---|---|
| DEMO 계좌 확인 | PASS | §1 |
| 현재 상장 월물 확인 | PASS | §2, `configs/contracts.json` |
| 주문가능수량 확인 | PASS | §2 (세션 중 진입 직전 다시 조회) |
| 계좌 상태 정상 (포지션·미체결 0) | PASS | §1; 세션 시작 시 `preflight`가 재확인, 아니면 DEMO 진입 전면 차단 |
| 주문 중복 방지 | PASS (Mock) | 단일 사용 3초 permit, POST 재시도 없음, 타임아웃 = UNKNOWN 후 재전송 금지, 송신 전 기존 주문 ID 스냅샷과 대조 — `test_order_timeout_is_unknown_and_never_resent`, `test_mirror_unknown_order_never_resent` |
| 서버 측 위험 관리 | PASS | `league/decision.py` (가상·DEMO 공통), 테스트 13개 |
| 실행 계좌 잠금 | PASS | `runtime/locks/nh_demo_account.lock` 배타 생성, 다른 실행기 명령줄 탐지 — `test_account_lock_exclusive` |
| 청산 및 장애 복구 | PASS (Mock) | 손절·익절 NH 호가 기반 청산, 17:55 청산, KILL 시 자기 포지션 청산·대사, 청산 미확인 = EXIT_PENDING, 재시작 시 실제 계좌 재조회 — `test_mirror_fill_stop_and_flat` |
| 주문 승인 필요 상태 유지 | PASS | 오늘 승인 파일 없음 → 모든 DEMO 주문 차단 (`test_gate_blocks_without_approval`) |
| REAL 주문 차단 | PASS | 코드에 REAL 호스트 없음, `NH_ENV≠DEMO` 또는 다른 호스트 설정 시 시작 거부 — `test_demo_only_credentials` |
| 날짜 보호 | PASS | 오늘 KST 날짜 ≠ `--date`이면 `--demo` 거부(우회 옵션 없음), 승인 파일도 날짜에 묶임 |
| 실제 주문 경로 실사용 | **미실시** | 개발 단계 주문 금지. 주문 본문은 11/25–26 실제 체결에 쓰인 week06 클라이언트와 같은 필드 구성 |

## 5. 운영 위험 점검

| 위험 | 대응 |
|---|---|
| 절전 | 라이브 러너가 `SetThreadExecutionState(ES_SYSTEM_REQUIRED)` 호출. 덮개 닫기·수동 절전은 막지 못함 |
| 네트워크 / VPN | `check`의 NH 왕복 확인, 실시간 시세 나이 검사. 11/12 VPN 지연 사례 → VPN 끄기 권장 |
| 시계 오차 | `check`가 w32tm으로 NTP 오차 측정(1초 초과 경고). 재동기화는 관리자 권한 필요(사용자) |
| 인증 만료 | 읽기 호출은 401 시 1회 재인증. 주문 경로는 재인증·재시도하지 않음 |
| 서버(PC) 재시작 | 재시작 후 `preflight`가 실제 포지션·미체결을 다시 조회; 남은 포지션이 있으면 DEMO 진입 차단, 정리는 사용자 승인(`flatten_demo.ps1` 또는 NH 앱) |
| LLM 서버 중단 | Replay는 세대 중단, Live는 NO_TRADE 폴백 + 포지션은 손절 유지 (오늘 00:32 공유 서버가 다른 세션에 의해 종료된 사례 → 전용 서버 11436) |
| 시세 지연·스프레드 | 상품별 진입 차단 (`max_quote_age_seconds` 90, `max_bar_age_seconds` 420, `max_spread_ticks` 4) |

## 6. 사용자가 해야 할 일 (DEMO를 쓸 경우)

1. 같은 DEMO 계좌에 주문하는 다른 세션·앱 종료.
2. `.\ai_futures_league\scripts\check.ps1` → `overall`과 `nh.ok` 확인.
3. `.\ai_futures_league\scripts\approve_demo.ps1` → 문구 `I APPROVE NH DEMO ORDERS FOR 2026-11-30 AGENT M-A` 직접 입력.
4. `.\ai_futures_league\scripts\start_day.ps1 -Demo`.
5. 첫 DEMO 주문 직후 `status.ps1`과 웹 System 페이지에서 원장 상태(SUBMITTED → FILLED)를 확인.
