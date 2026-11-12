# 실행 보고 — 2026-11-12

생성 시각 2026-11-12T11:51:16.104053+09:00 · 선정 전략 `baseline_zscore` · live_mode `SHADOW`

## 1. 실시간 실행(SHADOW)

| 실행 폴더 | 모드 | 신호 봉 | 후보 | NH 주문 | 가상 주문 | 종료 사유 |
|---|---|---|---|---|---|---|
| shadow_quant_20261112_samsung_mini | SHADOW | 0 | 0 | 0 | 0 | market_stream_invalid |
| shadow_quant_20261112b_r01 | SHADOW | 0 | None | None | None | 운영자 중단(요약 없음) |
| shadow_quant_20261112c_r01 | SHADOW | 0 | None | None | None | 운영자 중단(요약 없음) |
| shadow_quant_20261112d_r01 | SHADOW | 0 | None | None | None | 운영자 중단(요약 없음) |
| shadow_quant_20261112e_r01 | SHADOW | 0 | None | None | None | 운영자 중단(요약 없음) |
| domestic_demo_smoke_20261112_dec | DEMO_ORDER_PATH_SMOKE | 0 | 1 | 4 | None | 정상 종료 |
| shadow_quant_20261112f_r01 | SHADOW | 41 | 0 | 0 | 0 | market_stream_invalid |
| shadow_quant_20261112f_r02 | SHADOW | 0 | 0 | 0 | 0 | market_stream_invalid |
| shadow_quant_20261112f_r03 | SHADOW | 18 | 0 | 0 | 0 | market_stream_invalid |
| shadow_quant_20261112f_r04 | SHADOW | 5 | None | None | None | 운영자 중단(요약 없음) |
| shadow_quant_20261112g_r01 | SHADOW | 11 | None | None | None | 진행 중 |

- 엔진이 받아들인 완료 분봉: 135개, Z-score가 계산된 봉: 75개
- Z-score 범위: -3.248 ~ +2.093, 진입 구간(|Z| ≥ 2) 봉: 6개
- 엔진 이벤트 집계(시세 갱신 제외): duplicate_trade/same_cumulative_volume 6445, volume_recovered/same_minute_cumulative_delta 860, blocked/quote_time_skew 424, observing/below_entry_threshold 69, warming_up/insufficient_baseline_samples 60, broker_request/None 32, broker_response/None 32, discarded_bar/partial_missing_or_empty_bar 26, blocked/stale_quote 25, blocked/missing_trade_ticks 9

## 2. NH 국내 DEMO 주문

- 전략 신호에 의한 거래: **0건**
- 주문 경로 검증(smoke) 거래: 1건
- 주문 4건, 전량 체결 주문 4건, 체결 계약 34계약, 평탄 확인된 왕복 1회, 복구 필요 아니오
- 계좌 조회: 주문내역 4행, 보유 0, 미체결 0

| 체결시각(거래소) | 거래 ID | 종목 | 방향 | 구분 | 주문 | 체결 | 체결가 | 출처 |
|---|---|---|---|---|---|---|---|---|
| 09:57:15.201 | smoke-a5adc96de085347b8800 | A116C000 | SELL | entry | 16 | 16 | 211500.0 | account_order_history |
| 09:57:17.377 | smoke-a5adc96de085347b8800 | A056C000 | BUY | entry | 1 | 1 | 842.9 | account_order_history |
| 09:57:22.789 | smoke-a5adc96de085347b8800 | A116C000 | BUY | exit | 16 | 16 | 212000.0 | account_order_history |
| 09:57:23.938 | smoke-a5adc96de085347b8800 | A056C000 | SELL | exit | 1 | 1 | 842.36 | account_order_history |

- 거래 `smoke-a5adc96de085347b8800` (order_path_smoke): 상태 CLOSED, 사유 smoke_flatten_after_fill, 평탄 True, 총손익 -107,000원, 수수료 6,981원, 순손익 -113,981원

## 3. 손익 대사

- 체결가 기준 계산 순손익: -113,981원 (수수료 6,981원)
- 계좌 주문가능현금 변동(첫 조회 → 마지막 조회): -113,981원
- 계좌 수수료 항목: 6,981원
- 계좌 − 계산: 0원
- 계좌 조회값과 내부 계산이 다르면 조정하지 않고 둘 다 기록한다. 실행기는 NH 응답으로 계약당 평균체결가를 검증하지 못해 자체 손익을 null로 둔다.

## 4. 계좌 스냅샷

| 시각 | 출처 | 보유 | 미체결 | 주문내역 | 주문가능현금 | 수수료 |
|---|---|---|---|---|---|---|
| 2026-11-12T09:04:41.808683+09:00 | account_check_20261112_open | 0 | 0 | 0 | 100000000.000 | 0.000 |
| 2026-11-12T09:54:57.471360+09:00 | account_check_20261112_pre_smoke | 0 | 0 | 0 | 100000000.000 | 0.000 |
| 2026-11-12T09:58:38.747892+09:00 | account_20261112_095843_after_smoke | 0 | 0 | 4 | 99886019.000 | 6981.000 |
| 2026-11-12T11:51:09.884044+09:00 | account_20261112_115114_midday | 0 | 0 | 4 | 99886019.000 | 6981.000 |

주문번호는 해시로 가렸고 계좌번호·인증값은 기록하지 않았다. 가상 체결(SHADOW)은 2절 수치에 포함하지 않는다.
