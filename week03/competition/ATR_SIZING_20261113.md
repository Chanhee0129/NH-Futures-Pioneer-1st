# ATR 위험예산 적응형 계약 수 — 2026-11-13

- 브랜치 `feat/week03-atr-risk-position-sizing`, 기반 `fix/week03-h3-integration` `a6171f8`(H1+H3 통합). 기존 운영 브랜치는 덮어쓰거나 병합하지 않음.
- **NH DEMO 주문 0건.** NH 호출은 읽기 전용(preflight, 호가 40회)뿐.
- 기본 동작 불변: `--sizing`을 주지 않으면 모든 진입이 지금처럼 `risk.max_contracts`(현재 1)를 씁니다.

## 1. 기존 수량 경로 감사 (a6171f8)

```
H1 러너  execution/runner._loop ──┐
H3 실행기 event/runner.Run.loop ───┼─ select() → entry_guard() → [새: Sizer.quantity()] → TradeMachine.open(signal, qty)
                                   │                                   (기존: config.risk.max_contracts 고정)
TradeMachine.open → DemoBroker.authorize (주문 직전 관문):
   qty ≤ risk.max_contracts(load_config가 ≤3 강제) · 최우선 호가 잔량 ≥ qty(QUOTE_SIZE, 줄이지 않고 거부)
   · 명목금액 ≤ max_gross_krw(1억 원) · 증거금 × qty + 100 ≤ ord_psb_amt · 주문가능수량 ≥ qty
TradeMachine: 부분 진입 → 미체결 취소 후 체결 수량만 보유 · 청산은 REST 보유 수량 전체를 close_attempts회까지 반복
   · 손절/목표/트레일/40분/17:55/미실현 손실 한도는 내부 판정(거래소 잔존 손절 주문 없음 → 청산 수량 = 실제 보유 수량)
   · 계좌 ≠ 원장이면 RECOVERY_REQUIRED, 신규 진입 차단 · 수수료는 체결 계약 수 × 편도 수수료
```

- H1·H3 모두 사실상 1계약 고정이었습니다(`max_contracts` = 1). H3 경로 테스트도 1계약입니다.
- 이전 사이징 연구(`research/week03-competition-position-sizing`, `-sizing-final`, `-quant-adaptive-sizing`, holdout `2a3216b`)는 오프라인 정책 비교였고, 운영 경로에 수량 결정 모듈은 없었습니다. 중복이 아니라 그 결과(MGC 명목 상한, DEMO 최우선 잔량 약 3계약)를 입력으로 썼습니다.
- live_params 대조: `results/research_20261112/edge.json` MGC:H1 `rsi_max 68`, `stop_atr 2.5` / MCL:H1 `rsi_max 75`, `stop_atr 1.5` — 두 실행기 모두 이 값을 씁니다(기존 테스트 `test_h3_executor_builds_h1_with_the_h1_runner_live_parameters`). 단, 대회 스크립트는 14:20에 research를 다시 돌려 edge.json을 새로 만들기 때문에 당일 live_params는 달라질 수 있습니다.

## 2. 구현

| 파일 | 내용 |
|---|---|
| `execution/sizing.py` | `risk_size()` 순수 함수, `load_sizing()`, 라이브 어댑터 `Sizer` |
| `config/sizing.json` | ATR_RISK 설정(위험비율 0.2%, 거래당 150 USD, hard cap 5, H1 5 / **H3 1**) |
| `execution/runner.py`, `event/runner.py` | `entry_guard()` 다음에 `Sizer.quantity()`; 0이면 `SIZING_ZERO`로 보류; 결정은 `sizing.jsonl`에 기록 |
| `cli.py`, `event/runner.py` 인자, `scripts/competition_day.ps1` | `--sizing` / `-Sizing` (없으면 FIXED) |
| `tests/test_sizing.py` | 42건 |
| `research/atr_sizing_eval.py`, `research/atr_sizing_results/` | 백테스트 A–D |

공식(단위 USD, 계약당):

```
risk_budget = min(equity × 0.002, 일일손실한도 + 실현손익 + min(미실현,0) − 보유위험, 150)
unit_risk   = 손절틱 × 틱가치 + (2 × 수수료 + 스프레드틱 × 틱가치) + (2 × 슬리피지틱 + 추가버퍼) × 틱가치
N = max(0, min(⌊risk_budget / unit_risk⌋, 증거금, 최우선 잔량, 명목 상한, max_contracts − 보유, 가설별 상한, hard cap))
```

- 손절틱은 가설 계획(ATR 또는 구조 레벨, 8–40틱)의 실제 손절 거리입니다. ATR로 한 번 더 나누지 않습니다.
- 추가버퍼 0이면 `unit_risk` = 계획의 `risk_usd`(비용 중복 없음, 테스트 확인).
- 0은 정상 보류이며 1로 올리지 않습니다. 결측·NaN·음수·0 입력, 계좌/호가 조회 실패는 0(fail closed).
- LLM 출력은 계산에 들어가지 않습니다. H3 상한 > 1 설정은 `load_sizing`이 거부합니다.
- 실제 운영 상한은 `config/default.json`의 `risk.max_contracts`(load_config가 3 초과 거부)이며, 이 브랜치는 값을 바꾸지 않았습니다(1). 따라서 `--sizing`을 켜도 지금 설정으로는 **0 또는 1계약**만 나옵니다.

## 3. 테스트

`week03/competition/tests` 전체 235건 통과(기존 193 + 신규 42), 프로젝트 venv(Python 3.12).

| 요구 | 테스트 |
|---|---|
| ATR(손절) 증가 시 수량 비증가 / 예산 감소 시 비증가 | `test_wider_atr_stop_never_increases_contracts`, `test_smaller_budget_never_increases_contracts` |
| 0–5 정수 / 틱 가치 / 증거금·유동성·명목 상한 | `test_every_cap_binds_and_the_result_is_an_integer_between_0_and_5`, `test_mcl_and_mgc_tick_values` |
| 비용 중복 방지 | `test_unit_risk_equals_the_h1_plan_risk_no_cost_counted_twice` |
| 잔여 일일 위험·미실현·보유 위험 | `test_remaining_daily_loss_and_unrealized_and_open_risk_shrink_the_budget` |
| NaN·음수·0·None 거부 / 데이터 누락 보류 | `test_bad_inputs_give_zero_never_a_default`, `test_live_adapter_fails_closed_when_a_read_fails` |
| H1 신호·결과 불변(FIXED) | 기존 193건 + `test_fixed_mode_is_the_old_behaviour_and_reads_nothing`, `test_h1_loop_without_sizing_is_unchanged` |
| H2 차단 유지 | `test_h2_fail_cell_stays_blocked_under_atr_sizing` |
| H3 경로·1계약 상한 / H1·H3 충돌 / H3 예외 | `test_h3_order_stays_at_one_contract_under_atr_sizing`, `test_h1_h3_conflict_still_blocks_both_under_atr_sizing`, `test_h1_sized_and_h3_exception_does_not_stop_h1` |
| 1–3계약 진입·목표가 청산 | `test_n_contract_entry_target_exit_reconciles_flat[1-3]`, `test_h1_loop_sizes_three_contracts_and_logs_the_decision` |
| 부분체결·부분취소 / 부분청산 / 손절 시 잔여 처리 | `test_partial_entry_holds_only_the_filled_contracts_and_closes_them`, `test_partial_close_fill_is_followed_by_a_close_of_the_remainder` |
| 청산 실패 시 평탄 보고 금지 | `test_close_that_never_fills_with_three_contracts_is_never_reported_flat` |
| 강제 평탄화 | `test_h1_loop_flattens_three_contracts_at_17_55` |
| 재시작 대사·재진입 없음 | `test_restart_recovers_three_contracts_and_flattens_without_reentry` (+ 기존 1계약 recovery 테스트) |
| 계좌 ≠ 원장 시 신규 차단 | `test_foreign_position_blocks_new_entries` (+ 기존 `test_foreign_order_stops_the_machine`) |
| 0계약은 주문 0 | `test_h1_loop_zero_size_is_a_no_trade_not_one_contract` |
| 중복 진입 방지, 실계좌 거부, 주문 플래그 없으면 0건, 손실 한도 차단 | 기존 `test_same_key_is_never_sent_twice`, `test_unknown_response_is_reconciled_by_inquiry_not_resent`, `test_real_environment_is_refused_everywhere`, `test_roundtrip_requires_explicit_order_flag`, `test_loss_limit_consecutive_losses_and_time_flatten` |

4–5계약 주문 경로는 테스트하지 않았습니다. `load_config`가 `max_contracts` > 3을 거부해서 운영 경로에서 나올 수 없기 때문입니다(순수 함수는 0–5 테스트). 다계약 경로는 **가짜 브로커에서만** 검증됐고, NH DEMO에서 2계약 이상 주문을 보낸 적은 없습니다.

## 4. 백테스트 A–D (탐색적)

- **데이터와 신호:** 15:00–18:00 창, MGC 23일·MCL 18일(10/13–11/12)에서 낸 H1 신호(live 파라미터)입니다.
- **조건:** 모든 실험이 같은 1계약 체결 모델(다음 봉 시가 ± 반스프레드 + 슬리피지 1틱, 수수료 2/편도)과 같은 청산 규칙을 씁니다. 일일 손실 한도·3연패·일 6회 제한은 두 종목 합산으로 다시 적용했습니다(실시간과 같음).
- **실험 범위:**
  - OPERATIONAL: 명목 상한 1억 원(MGC는 항상 1계약), 최우선 잔량 대용치 min(3, 신호봉 거래량의 20%).
  - RISK_ONLY: 명목·잔량 상한 없음.
  - 과거 호가가 없으므로 잔량 상한은 가정입니다.
- **데이터 사용 이력:** 이 날짜들은 반복 분석됐습니다(OOS 아님).

일일 손실 한도 150 USD (브랜치 기본 설정)

| 정책 | 거래 | 계약 합 | 순손익 | 거래당 | 계약당 | MDD | 최대 단일 손실 | 최악 일 | 0/1/2/3/4/5계약 | 1계약 대비 |
|---|---|---|---|---|---|---|---|---|---|---|
| A 1계약 | 83 | 83 | −343.0 | −4.13 | −4.13 | 560.0 | −45.5 | −85.0 | 0/83/0/0/0/0 | — |
| B 0–5 OPERATIONAL | 81 | 126 | −471.0 | −5.81 | −3.74 | 652.0 | −54.0 | −115.0 | 2/55/7/19/0/0 | −128.0 |
| C 0–3 OPERATIONAL | 81 | 126 | −471.0 | −5.81 | −3.74 | 652.0 | −54.0 | −115.0 | 2/55/7/19/0/0 | −128.0 |
| D 0–2 OPERATIONAL | 81 | 107 | −454.0 | −5.60 | −4.24 | 653.0 | −45.5 | −99.0 | 2/55/26/0/0/0 | −111.0 |
| B 0–5 RISK_ONLY | 58 | 190 | −1,319.0 | −22.74 | −6.94 | 1,835.0 | −136.5 | −146.0 | 38/10/3/23/5/17 | −976.0 |
| C 0–3 RISK_ONLY | 65 | 166 | −1,117.5 | −17.19 | −6.73 | 1,669.5 | −136.5 | −143.0 | 19/11/7/47/0/0 | −774.5 |
| D 0–2 RISK_ONLY | 78 | 149 | −798.0 | −10.23 | −5.36 | 1,193.5 | −91.0 | −145.5 | 6/7/71/0/0/0 | −455.0 |

일일 손실 한도 300 USD (대회 worktree 설정): OPERATIONAL B·C −440.0 / D −423.0 vs A −343.0, RISK_ONLY B −1,586.0(MDD 2,168.5) / C −1,091.0 / D −686.0. 위험예산 초과 거래 0건(모든 행). 계약당 1틱 시장충격을 추가하면 다계약 정책은 더 나빠집니다(`sizing_comparison.csv`의 impact 1 행).

해석: 계약 수를 늘리면 **손익과 낙폭이 함께 커질 뿐**입니다. 1계약의 거래당 기대값이 음수(−4.13)이므로, 수량을 키우는 어떤 정책도 총손익을 개선하지 못했습니다. OPERATIONAL에서는 MGC가 명목 상한 때문에 늘 1계약이라 추가 수량은 MCL에서만 나오는데, MCL이 더 나쁜 종목입니다.

## 5. 운영 전 점검 (13:29 KST, 읽기 전용)

| 항목 | 결과 |
|---|---|
| PC 시계 | time.google.com 대비 **+0.11 s 지연**(11:07 동기화 후 드리프트, 11:49엔 +0.035 s) |
| 호가 40회 | **40/40 OK, QUOTE_TTL 0**, 응답 중앙값 0.078 s, 최대 0.297 s |
| VPN | 활성 어댑터는 이더넷 1개(VPN 없음) |
| 월물 | MGCZ26 (202612), MCLF27 (202701), NH master로 확인 |
| DEMO 계좌 | demo_authentication PASS(paper.overseas), real_account_path_blocked PASS, account_flat PASS |
| Polymarket | 17개 시장 모두 열림, 181회 수집, 오류 0 |
| preflight (이 브랜치 코드, 대회 설정 hash `e89a2bb5`) | **PASS 26/26** |
| H1+H3 설정 | 두 실행기 `default.json` 동일, live_params 동일 |

## 6. 판정

| 상태 | 판정 | 근거 |
|---|---|---|
| RESEARCH_PASS | **예** | 계산 테스트, 백테스트, 위험 한도 초과 0건 |
| TECH_PASS_1C | **예** | 회귀 235/235, preflight PASS, 호가 40/40 |
| TECH_PASS_MULTI | **가짜 브로커 기준 1–3계약만 예** | 부분체결·부분청산·손절·17:55·재시작·계좌 불일치 E2E 통과. NH DEMO 실주문 검증 없음, 4–5계약은 코드상 불가 |
| EDGE_INSUFFICIENT | **예** | 모든 적응형 정책이 1계약보다 총손익·MDD 악화 |
| TECH_GO / NO_GO | **TECH_GO (1계약)** | 차단 사유 없음. 단, 시계 드리프트가 커지면 QUOTE_TTL이 재발할 수 있으니 시작 직전 동기화 확인 |

- 기술적으로 허용 가능한 최대 계약 수: **3**(load_config·브로커 관문). 단 MGC는 명목 상한 1억 원 때문에 **1**, H3는 **1**.
- 수익성 기준 권고 최대 계약 수: **1**(그리고 기대값 기준으로는 0 = 무거래가 더 낫습니다).

## 7. 실행·롤백

이 브랜치 체크아웃에서(대회 worktree 전환은 사용자 결정):

```powershell
.\week03\competition\scripts\competition_day.ps1 -Orders                                                     # H1, FIXED 1계약 (이전과 동일)
.\week03\competition\scripts\competition_day.ps1 -Orders -Sizing week03/competition/config/sizing.json       # H1, ATR 사이징 (max_contracts=1이면 0 또는 1)
.\week03\competition\scripts\competition_day.ps1 -Orders -H3 -Sizing week03/competition/config/sizing.json   # H1+H3, H3는 항상 ≤1
```

- 롤백: `-Sizing`을 빼면 즉시 이전 동작. 코드 롤백은 `git switch fix/week03-h3-integration`(H1+H3) 또는 `git switch feat/week03-competition-saed-mgc-mcl`(H1_ONLY).
- 비상 종료:
  - `week03/competition/runtime/STOP` 파일 생성: 보유분을 평탄화하고 종료합니다.
  - `nh-overseas-demo-state/KILL` 파일 생성: 신규 진입을 막습니다.
  - 이상 시 `python -m week03.competition recover --demo-orders`: 조회로 대사한 뒤 평탄화만 하고 재진입하지 않습니다.
  - 세 가지 모두 사용자가 직접 실행합니다.
