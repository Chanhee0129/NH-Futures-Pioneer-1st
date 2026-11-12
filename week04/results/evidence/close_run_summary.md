# 장 마감 운영 요약 — 2026-11-12

모든 값은 기록 파일에서 계산했다(`week04/evidence/summary.py`). 전략 성과와 주문 경로 검증 거래의 손익은 합치지 않는다.

## 표 A. 일일 운영 요약

| 항목 | 값 |
|---|---|
| 운영일 / 대상 | 2026-11-12 · 삼성전자 주식선물 12월(A116C000) – 미니코스피200 선물 12월(A056C000) |
| 기본 운용 상태 | SHADOW (선정 전략 없음 → 자동 주문 없음) |
| 감독 구간 (감독 프로세스 기록 기준) | 09:57:59 ~ 15:32:01 |
| 감독 실행 수 (실시간 수신 있음 / 없음) | 57 (6 / 51) |
| 실시간 수신 운영 시간 | 243.5분 |
| 중단 사유 | market_stream_invalid 53회, market_connection_lost 2회, summary_missing 1회, finished 1회 |
| 기록 분봉 (웹소켓 / REST 보충) | 374 (247 / 127) |
| 엔진 실시간 판정 봉 | 186 |
| Z 범위 | -3.25 ~ +2.96 |
| 진입 구간 봉 / 비용 차감 후 남는 봉 | 24 / 0 |
| 전략 후보 / 전략 주문 | 0 / 0 |
| 운영자 승인 검증 거래 | 2건 · 주문 8건 · 손익 -196,239원 (전략 성과 제외) |
| 전략 신호 거래 | 0건 · 손익 0원 |
| 종료 시 보유 / 미체결 | 0 / 0 |
| 계좌 현금 변화 / 원장 계산 / 차이 | -196,238 / -196,239 / 1.11원 |
| 신규 진입 중지의 재시작 후 유지 | 확인 |

## 표 B. 이벤트 증거 목록

| 이벤트 시각 | 캡처 시각 | 이벤트 | 파일 | 구분 | 설명 |
|---|---|---|---|---|---|
| 09:41:15 | 09:41:15 | shadow_dashboard_morning | `week04/screenshots/dashboard_shadow_20261112_0941.png` | 운영 | 오전 SHADOW 대시보드 — 실시간 시세 수신 중 |
| 09:57:13 | 12:33:52 | order_entry_legA | `week04/screenshots/close_run/04_order_entry_legA_20261112_095713.png` | 검증 | 진입 주문 — 레그 A 삼성전자 주식선물 2026-12 |
| 09:57:15 | 12:33:53 | order_entry_legB | `week04/screenshots/close_run/05_order_entry_legB_20261112_095715.png` | 검증 | 진입 주문 — 레그 B 미니코스피200 선물 2026-12 |
| 09:57:19 | 12:33:53 | fill_confirmation | `week04/screenshots/close_run/06_fill_confirmation_20261112_095719.png` | 검증 | 진입 체결 확인 — 두 레그 |
| 09:57:19 | 12:33:54 | exit_order | `week04/screenshots/close_run/08_exit_order_20261112_095719.png` | 검증 | 청산 주문 — 두 레그 |
| 09:57:25 | 12:33:55 | exit_fill | `week04/screenshots/close_run/09_exit_fill_20261112_095725.png` | 검증 | 청산 체결·평탄 확인·손익 대사 |
| 10:43:25 | 10:43:25 | shadow_dashboard_zscore | `week04/screenshots/dashboard_shadow_20261112_1043_zscore.png` | 운영 | 오전 SHADOW 대시보드 — 스프레드 Z와 최근 탈락 사유(10:37 executable_signal_not_valid) |
| 12:21:06 | 12:21:06 | account_snapshot_start | `week04/screenshots/close_run/01_account_start.png` | 운영 | 장중 운영 시작 시점 계좌 조회: 보유 0·미체결 0, 오전 주문 경로 검증 4건 체결 내역 |
| 12:21:07 | 12:21:07 | shadow_dashboard_start | `week04/screenshots/close_run/02_shadow_dashboard_start.png` | 운영 | 장중 운영 시작 시점 SHADOW 대시보드 |
| 12:35:00 | 12:35:00 | stream_degraded | `week04/screenshots/close_run/03_stream_degraded_dashboard_20261112_123500.png` | 운영 | 시세 수신 지연(이 PC 회선의 패킷 손실)으로 SHADOW가 fail-stop·재시작을 반복하는 구간의 대시보드 |
| 12:47:22 | 12:47:22 | operator_halt_active | `week04/screenshots/close_run/03_operator_halt_dashboard_20261112_124717.png` | 운영 | 운영자 신규 진입 중지가 감독 재시작 뒤에도 유지된 상태의 대시보드 |
| 12:55:35 | 12:55:35 | quote_snapshot | `week04/screenshots/close_run/03_quote_snapshot_rest_20261112_125535.png` | 운영 | 두 종목 현재가·호가 스냅샷 (REST 조회 응답) |
| 12:56:15 | 12:56:15 | quote_snapshot | (파일 없음) | 운영 | 두 종목 현재가·최우선 호가 스냅샷 (REST 조회 응답) |
| 12:56:51 | 12:56:51 | quote_snapshot | `week04/screenshots/close_run/03_quote_snapshot_rest_20261112_125651.png` | 운영 | 두 종목 현재가·최우선 호가 스냅샷 (REST 조회 응답) |
| 12:58:04 | 12:58:04 | account_snapshot_mid | `week04/screenshots/close_run/03_account_mid_20261112_125803.png` | 운영 | 장중 중간 계좌 점검 — 보유 0·미체결 0 |
| 12:58:05 | 12:58:05 | shadow_dashboard_mid | `week04/screenshots/close_run/03_shadow_dashboard_mid_20261112_125804.png` | 운영 | 장중 중간 SHADOW 대시보드 (시세 수신 지연 구간) |
| 13:36:47 | 13:36:47 | quote_snapshot | `week04/screenshots/close_run/03_quote_snapshot_rest_20261112_133647.png` | 운영 | 두 종목 현재가·최우선 호가 스냅샷 (REST 조회 응답) |
| 13:36:47 | 13:36:47 | shadow_dashboard_live | `week04/screenshots/close_run/03_shadow_dashboard_live_20261112_133645.png` | 운영 | 시세 복구 후 SHADOW 대시보드 — 실시간 호가·Z 표시 |
| 13:38:06 | 13:38:06 | pre_trade_account_check | `week04/screenshots/close_run/03_pre_trade_account_20261112_133800.png` | 검증 | 검증 거래 직전 계좌 — 보유 0·미체결 0 확인 |
| 13:40:11 | 13:40:11 | validation_candidate_dashboard | `week04/screenshots/close_run/03_signal_snapshot_20261112_134011.png` | 검증 | 검증 거래 후보 생성 시점의 운영 대시보드 (전략 신호 아님) |
| 13:40:13 | 13:41:04 | order_entry_legA | `week04/screenshots/close_run/04_order_entry_legA_20261112_134013.png` | 검증 | 진입 주문 — 레그 A 삼성전자 주식선물 2026-12 |
| 13:40:14 | 13:40:14 | order_entry_dashboard | `week04/screenshots/close_run/04_order_entry_dashboard_20261112_134014.png` | 검증 | 진입 주문 접수 시점의 운영 대시보드 |
| 13:40:15 | 13:41:04 | order_entry_legB | `week04/screenshots/close_run/05_order_entry_legB_20261112_134015.png` | 검증 | 진입 주문 — 레그 B 미니코스피200 선물 2026-12 |
| 13:40:19 | 13:41:05 | fill_confirmation | `week04/screenshots/close_run/06_fill_confirmation_20261112_134019.png` | 검증 | 진입 체결 확인 — 두 레그 |
| 13:40:21 | 13:41:06 | position_open | `week04/screenshots/close_run/07_position_open_20261112_134021.png` | 검증 | 포지션 보유 — 진입 후 청산 전 계좌 잔고 |
| 13:40:22 | 13:40:22 | position_open_dashboard | `week04/screenshots/close_run/07_position_open_dashboard_20261112_134022.png` | 검증 | 두 레그 체결·포지션 보유 시점의 운영 대시보드 |
| 13:40:38 | 13:41:07 | exit_order | `week04/screenshots/close_run/08_exit_order_20261112_134038.png` | 검증 | 청산 주문 — 두 레그 |
| 13:40:41 | 13:40:41 | exit_order_dashboard | `week04/screenshots/close_run/08_exit_order_dashboard_20261112_134041.png` | 검증 | 청산 주문 접수 시점의 운영 대시보드 |
| 13:40:44 | 13:41:07 | exit_fill | `week04/screenshots/close_run/09_exit_fill_20261112_134044.png` | 검증 | 청산 체결·평탄 확인·손익 대사 |
| 13:40:47 | 13:40:47 | exit_fill_dashboard | `week04/screenshots/close_run/09_exit_fill_dashboard_20261112_134047.png` | 검증 | 청산 체결·평탄 확인 시점의 운영 대시보드 |
| 13:41:08 | 13:41:08 | post_trade_account_check | `week04/screenshots/close_run/09b_post_trade_account_20261112_133800.png` | 검증 | 검증 거래 직후 계좌 — 보유 0·미체결 0, 주문내역 반영 |
| 14:10:31 | 14:10:31 | shadow_dashboard_live | `week04/screenshots/close_run/03_shadow_dashboard_live_20261112_141031.png` | 운영 | VPN 해제 후 SHADOW 대시보드 — 실시간 호가·Z |
| 14:18:26 | 14:18:26 | shadow_signal_entry_band | `week04/screenshots/close_run/03_signal_snapshot_20261112_141826.png` | 운영 | SHADOW 주요 신호 — Z +2.27 (진입 기준 2) · 엔진 판정 blocked/executable_signal_not_valid |
| 14:32:19 | 14:32:19 | shadow_signal_entry_band | `week04/screenshots/close_run/03_signal_snapshot_20261112_143219.png` | 운영 | SHADOW 주요 신호 — Z +2.31 (진입 기준 2) · 엔진 판정 blocked/cost_exceeds_opportunity |
| 14:38:12 | 14:38:12 | shadow_signal_entry_band | `week04/screenshots/close_run/03_signal_snapshot_20261112_143812.png` | 운영 | SHADOW 주요 신호 — Z +2.71 (진입 기준 2) · 엔진 판정 blocked/cost_exceeds_opportunity |
| 15:16:16 | 15:16:16 | shadow_signal_entry_band | `week04/screenshots/close_run/03_signal_snapshot_20261112_151616.png` | 운영 | SHADOW 주요 신호 — Z -2.55 (진입 기준 2) · 엔진 판정 blocked/outside_entry_window |
| 15:19:24 | 15:19:24 | shadow_signal_entry_band | `week04/screenshots/close_run/03_signal_snapshot_20261112_151924.png` | 운영 | SHADOW 주요 신호 — Z -2.55 (진입 기준 2) · 엔진 판정 blocked/outside_entry_window |
| 15:19:26 | 15:19:26 | entries_halted_before_close | `week04/screenshots/close_run/03_entries_halted_dashboard_20261112_151926.png` | 운영 | 15:19 신규 진입 중지 후 SHADOW 대시보드 (장 마감 전) |
| 15:23:12 | 15:23:12 | shadow_signal_entry_band | `week04/screenshots/close_run/03_signal_snapshot_20261112_152312.png` | 운영 | SHADOW 주요 신호 — Z -2.42 (진입 기준 2) · 엔진 판정 blocked/outside_entry_window |
| 15:34:37 | 15:34:37 | shadow_dashboard_end | `week04/screenshots/close_run/10_shadow_dashboard_end.png` | 운영 | 장 마감 후 SHADOW 대시보드 — 실행 종료 상태 |
| 15:34:38 | 15:34:38 | quote_snapshot_end | `week04/screenshots/close_run/10_quote_snapshot_end_20261112_153438.png` | 운영 | 장 마감 무렵 두 종목 현재가·최우선 호가 (REST 조회 응답) |
| 15:34:50 | 15:34:50 | account_reconciliation_end | `week04/screenshots/close_run/10_account_reconciliation_end.png` | 운영 | 장 마감 계좌 대사 — 보유 0·미체결 0, 당일 주문 8건(검증 거래 2건) 전량 체결 |
| 15:35:46 | 15:35:46 | curated_panel | `week04/screenshots/curated/figure_01_instrument_overview.png` | 운영 | 그림 1. 삼성전자 주식선물 12월물과 미니코스피200 선물 12월물의 당일 1분봉(기록 자료)과 상품 사양. 왕복 거래비용은 레그 A 명목 대비 50.25 bp다. |
| 15:35:46 | 15:35:46 | curated_panel | `week04/screenshots/curated/figure_02_pre_entry_signal.png` | 검증 | 그림 2. 운영자 승인 DEMO 검증 거래 직전의 스프레드 Z와 호가. 진입 직전 Z는 +0.02로 전략 진입 조건을 충족하지 않았으며, 이 거래는 주문 경로 확인용이다. |
| 15:35:46 | 15:35:46 | curated_panel | `week04/screenshots/curated/figure_03_order_and_fill.png` | 검증 | 그림 3. 검증 거래의 두 레그 시장가 진입 주문과 체결. 체결가와 거래소 체결시각은 계좌 주문내역 응답이고 주문 요청·접수 시각은 실행 원장 기록이다. |
| 15:35:46 | 15:35:46 | curated_panel | `week04/screenshots/curated/figure_04_position_and_exit.png` | 검증 | 그림 4. 검증 거래의 보유 구간과 두 레그 청산. 순손익 -82,258원은 주문 경로를 확인한 비용이며 전략 성과에 넣지 않는다. |
| 15:35:46 | 15:35:46 | curated_panel | `week04/screenshots/curated/figure_05_account_reconciliation.png` | 운영 | 그림 5. 당일 계좌 시작·종료 상태와 거래별 손익 대사. 종료 시점 보유 0·미체결 0이며 계좌 현금 변화와 원장 계산 손익의 차이는 +1.11원이다. |
| 15:35:46 | 15:35:46 | curated_panel | `week04/screenshots/curated/figure_06_shadow_signal_no_trade.png` | 운영 | 그림 6. SHADOW 운영 중 스프레드 Z와 진입 구간에 든 24개 봉. 왕복 비용 50.25 bp를 빼면 남는 봉이 0개여서 전략 주문은 0건이다. |

## 표 C. 거래 상세

| 거래 | 구분 | 단계 | 종목 | 매매 | 수량 | 유형 | 거래소 체결시각 | 체결가 | 미체결 | 주문번호(해시) |
|---|---|---|---|---|---|---|---|---|---|---|
| smoke-a5adc96d… | 검증 | 진입 | A116C000 | SELL | 16 | 시장가 | 09:57:15.201 | 211500.0 | 0 | ord_f5c3d492f8 |
| smoke-a5adc96d… | 검증 | 진입 | A056C000 | BUY | 1 | 시장가 | 09:57:17.377 | 842.9 | 0 | ord_f940aabc34 |
| smoke-a5adc96d… | 검증 | 청산 | A116C000 | BUY | 16 | 시장가 | 09:57:22.789 | 212000.0 | 0 | ord_da40d715b2 |
| smoke-a5adc96d… | 검증 | 청산 | A056C000 | SELL | 1 | 시장가 | 09:57:23.938 | 842.36 | 0 | ord_74bead704c |
| smoke-a671dccb… | 검증 | 진입 | A116C000 | SELL | 17 | 시장가 | 13:40:14.354 | 209000.0 | 0 | ord_b2f41ed599 |
| smoke-a671dccb… | 검증 | 진입 | A056C000 | BUY | 1 | 시장가 | 13:40:17.638 | 834.64 | 0 | ord_8502e7746f |
| smoke-a671dccb… | 검증 | 청산 | A116C000 | BUY | 17 | 시장가 | 13:40:41.802 | 209500.0 | 0 | ord_c3fcd2137d |
| smoke-a671dccb… | 검증 | 청산 | A056C000 | SELL | 1 | 시장가 | 13:40:42.862 | 834.84 | 0 | ord_d774a7f604 |

## 손익 분리

| 구분 | 거래 수 | 주문 수 | 순손익(원) | 전략 성과 포함 |
|---|---|---|---|---|
| 전략 신호 거래 | 0 | 0 | 0 | 예 |
| 운영자 승인 검증 거래 | 2 | 8 | -196,239 | 아니오 |

## 완료 단계

| 단계 | 완료 |
|---|---|
| SHADOW_EVIDENCE_COLLECTED | 예 |
| DEMO_VALIDATION_EVIDENCE_COLLECTED | 예 |
| STRATEGY_TRADE_EXECUTED | 아니오 |
| END_OF_DAY_RECONCILED | 예 |
