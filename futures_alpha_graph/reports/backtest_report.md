# Backtest 및 비교 실험 보고서

생성: 2026-11-29T03:11:32+09:00 · 파이프라인 실행 2026-11-29T03:01:12+09:00

## 실험 환경

- 데이터: NH chart-minute 5분봉, 2026-07-01 ~ 2026-11-27, 29,576 격자 봉, 대표 상품 37개 (6A, 6B, 6C, 6E, 6J, 6M, 6N, 6S, CL, DX, FGBL, FGBM, FGBS, FGBX, FOAT, HCUS, HG, HO, MES, MGC, MNQ, NG, RB, SI, SNK, SR3, TN, UB, ZB, ZC, ZF, ZL, ZM, ZN, ZS, ZT, ZW) + 차월물 CL_M2, HO_M2, NG_M2, RB_M2
- 거래 창: 15:00 – 18:00 KST, 당일 청산, 진입=신호봉 다음 봉 시가(스트레스: 다음 봉 OHLC/4)
- 분할(KST 거래일): train 2026-07-02~2026-09-14 (53일), validation 2026-09-16~2026-10-21 (26일), OOS 2026-10-23~2026-11-27 (26일), embargo 1일
- labels span at most 12 bars (60 min) inside one KST trading day; positions are flat by the window end, and splits are by whole KST days with a 1-day embargo, so no label overlaps a split boundary.
- 비용: base {"commission_usd_per_contract_side": 2.5, "slippage_ticks_per_side": 0.5, "half_spread_ticks": 0.5, "fill": "next_bar_open"}; stressed {"commission_usd_per_contract_side": 3.75, "slippage_ticks_per_side": 1.5, "half_spread_ticks": 0.5, "fill": "next_bar_ohlc4"}
- 탐색 격자: 보유 [1, 3, 6, 12]봉 × 임계 |z| [1.0, 1.5, 2.0] (팩터당 12개 설정), z = 288봉 롤링 표준화. 선택 기준: validation net Sharpe (base costs), must be > 0 with >= min trades and positive under stressed costs
- Sharpe: daily PnL / capital, mean/std * sqrt(252); days without trades count as 0 return. 수익률 분모 = 전략당 자본 $25,000.
- Holdout: 2026-11-29T03:01:12+09:00 1회 개방, 동결 전략 5개 평가. evaluated exactly once with frozen configs; no strategy changed afterwards.

## 실험군 결과

| Arm | 설계 | 팩터 | 시도 | 검증통과 | OOS통과 | 포트폴리오 val 순손익 | 포트폴리오 OOS 순손익 | OOS Sharpe | 최고 전략 OOS | DSR | WF(dev) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| B0-REL | statistical relations (top |corr|) + conventional factors | 20 | 180 | 0 | 0 | $0 | $0 | 0.00 | — | — | −$4,304 |
| B3 | human-defined economic relations (project brief) + conventional factors | 11 | 132 | 2 | 1 | $11,228 | −$501 | -0.44 | B3-NET-RB −$901 | 0.000 | $854 |
| B4 | LLM economic graph + conventional factors | 20 | 204 | 0 | 0 | $0 | $0 | 0.00 | — | — | −$4,292 |
| PROPOSED | LLM economic graph + LLM-generated factors | 20 | 204 | 1 | 0 | $4,455 | −$4,205 | -6.66 | PROPOSED-F12 −$4,205 | 0.000 | $1,790 |
| BASELINE | own time-series momentum per product (no relations); no-trade is the zero line | 37 | 444 | 2 | 2 | $9,990 | $864 | 0.87 | BASE-TSMOM-CL $605 | 0.000 | $1,865 |

## 상태 분포

- B0-REL: COST_REJECTED 1, DUPLICATE 5, STATISTICAL_REJECTED 14
- B3: COST_REJECTED 1, OOS_PASSED 1, OOS_REJECTED 1, STATISTICAL_REJECTED 8
- B4: COST_REJECTED 2, FORMULA_INVALID 3, STATISTICAL_REJECTED 15
- PROPOSED: COST_REJECTED 3, FORMULA_INVALID 3, OOS_REJECTED 1, STATISTICAL_REJECTED 13
- BASELINE: COST_REJECTED 5, OOS_PASSED 2, STATISTICAL_REJECTED 30

## 질문별 비교

| 질문 | A | B | A OOS | B OOS | A WF | B WF |
|---|---|---|---|---|---|---|
| LLM economic graph vs statistical relations (conventional factors) | B0-REL | B4 | $0 | $0 | −$4,304 | −$4,292 |
| LLM economic graph vs human-defined relations (conventional factors) | B3 | B4 | −$501 | $0 | $854 | −$4,292 |
| LLM-generated factors vs conventional factors (same LLM graph) | B4 | PROPOSED | $0 | −$4,205 | −$4,292 | $1,790 |
| Proposed vs own-momentum baseline | BASELINE | PROPOSED | $864 | −$4,205 | $1,865 | $1,790 |

## 선택 편향 (Deflated Sharpe)

- B0-REL: 검증 통과 전략 없음 → DSR 계산 대상 없음
- B3: 최고 검증 전략 B3-NET-RB 일별 SR 0.495, 시도 132회의 기대 최대 SR0 1.203 → DSR 0.000; OOS PSR(>0) 0.396
- B4: 검증 통과 전략 없음 → DSR 계산 대상 없음
- PROPOSED: 최고 검증 전략 PROPOSED-F12 일별 SR 0.312, 시도 204회의 기대 최대 SR0 1.458 → DSR 0.000; OOS PSR(>0) 0.017
- BASELINE: 최고 검증 전략 BASE-TSMOM-CL 일별 SR 0.459, 시도 444회의 기대 최대 SR0 1.372 → DSR 0.000; OOS PSR(>0) 0.630

## LLM 연구 지표

- PROPOSED: 생성 20, 정적검증 통과율 0.85, 중복률 0.00, 검증 통과 1, OOS 통과 0, 생성 비용 $0.600 (팩터당 $0.0300)
- 관계: LLM 24개 중 사용 가능 24, 상태 {'ECONOMIC_HYPOTHESIS_REVIEWED': 20, 'HYPOTHESIS': 4}

## 해석상 주의

- 표본: 5개월(약 105 거래일)의 탐색적 결과. 26일 OOS로는 통계적 유의성을 주장할 수 없음.
- 백테스트 손익은 NH DEMO 실현손익이 아니며 서로 섞지 않음.
- 실제 호가 이력이 없어 스프레드·슬리피지는 가정값 (base: 1틱 왕복, stressed: 2틱 편도+OHLC/4 체결).
