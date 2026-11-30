# STATISTICAL_VALIDATION

자동 생성 (`reports/final_docs.py`), 프로토콜 e2a-protocol-1.0 + 수정 A1·A2. 모든 수치는 `outputs/*.csv|json`에서 읽었다.

## 1. 검증 장치

| 장치 | 구현 | 위치 |
|---|---|---|
| 시점별 가용성 | 08:30 KST 컷오프, 미국 종가·공식 발표·헤드라인 공개시각 점검 | POINT_IN_TIME_AUDIT.csv |
| Prefix truncation / 룩어헤드 | 학습은 테스트일 이전 행만, gap_ret 특징 제외(A1) | engine.walk_forward, tests |
| 실제 계약 롤오버 | 모든 수익률을 같은 종목코드 안에서 계산, MAIN=전일 미결제 최대 | data/market.py |
| 시간순 Walk-forward | 확장 창, 21일(뉴스 표본 10일)마다 재적합, alpha 고정 10 | WALK_FORWARD_RESULTS.csv |
| 중첩 수익률 | 주 목표는 비중첩 당일 시가→종가; 5일은 민감도만 | — |
| HAC / 블록 부트스트랩 | 이벤트 스터디 Newey-West(5), Sharpe·차이 정상 블록 부트스트랩(블록 10, 2000회) | — |
| 다중검정 | H1–H3 24개 Holm, 그래프 예측 엣지 Holm | EVENT_STUDY_RESULTS.csv, GRAPH_EDGE_STATS.json |
| 제도 변경 | KRX 자체 야간시장 2025-06-09 전후 분할 | NIGHT_MARKET_REGIME_RESULTS.csv |
| 재사용 데이터 | KRX 2020–2026은 Track 1에서 사용됨 → 신규 보류 표본이라고 주장하지 않음 | RESEARCH_PROTOCOL.json disclosure |

## 2. H1–H3 이벤트 스터디 (전체 정량 기간)

기울기 단위: 미 2년물은 bp당 국내 수익률 bp, S&P500은 로그수익률 1(=100%)당 bp. `effect_per_1sd`가 해석하기 쉽다.

| hypothesis | asset | target | event_days | slope_event_bp_per_unit | effect_per_1sd_driver_bp | t | p_holm | sign_matches |
|---|---|---|---|---|---|---|---|---|
| H1_INFLATION | KTB3 | gap_ret | 245 | -1.464 | -10.75 | -12.260 | 0.0000 | True |
| H1_INFLATION | KTB3 | oc_ret | 245 | 0.131 | 0.96 | 1.110 | 1.0000 | — |
| H1_INFLATION | KTB10 | gap_ret | 245 | -3.756 | -27.58 | -12.250 | 0.0000 | True |
| H1_INFLATION | KTB10 | oc_ret | 245 | 0.494 | 3.63 | 1.490 | 1.0000 | — |
| H1_INFLATION | USDKRW | gap_ret | 245 | 3.275 | 24.04 | 4.950 | 0.0000 | True |
| H1_INFLATION | USDKRW | oc_ret | 245 | 0.634 | 4.66 | 1.100 | 1.0000 | — |
| H1_INFLATION | MINI_KOSPI200 | gap_ret | 245 | -4.732 | -34.74 | -3.460 | 0.0091 | True |
| H1_INFLATION | MINI_KOSPI200 | oc_ret | 245 | 0.090 | 0.66 | 0.090 | 1.0000 | — |
| H2_GROWTH | MINI_KOSPI200 | gap_ret | 432 | 7527.287 | 100.46 | 13.450 | 0.0000 | True |
| H2_GROWTH | MINI_KOSPI200 | oc_ret | 432 | -627.426 | -8.37 | -0.700 | 1.0000 | — |
| H2_GROWTH | KTB3 | gap_ret | 432 | 61.922 | 0.83 | 0.910 | 1.0000 | False |
| H2_GROWTH | KTB3 | oc_ret | 432 | 42.322 | 0.56 | 0.840 | 1.0000 | — |
| H2_GROWTH | KTB10 | gap_ret | 432 | 277.928 | 3.71 | 1.480 | 1.0000 | False |
| H2_GROWTH | KTB10 | oc_ret | 432 | 86.500 | 1.15 | 0.410 | 1.0000 | — |
| H2_GROWTH | USDKRW | gap_ret | 432 | -1520.575 | -20.29 | -7.450 | 0.0000 | True |
| H2_GROWTH | USDKRW | oc_ret | 432 | -258.497 | -3.45 | -1.130 | 1.0000 | — |
| H3_MONETARY | KTB3 | gap_ret | 103 | -1.489 | -11.04 | -7.490 | 0.0000 | True |
| H3_MONETARY | KTB3 | oc_ret | 103 | 0.301 | 2.23 | 1.250 | 1.0000 | — |
| H3_MONETARY | KTB10 | gap_ret | 103 | -3.367 | -24.96 | -6.380 | 0.0000 | True |
| H3_MONETARY | KTB10 | oc_ret | 103 | 0.523 | 3.88 | 1.280 | 1.0000 | — |
| H3_MONETARY | USDKRW | gap_ret | 103 | 2.824 | 20.93 | 2.250 | 0.3961 | True |
| H3_MONETARY | USDKRW | oc_ret | 103 | 0.863 | 6.39 | 1.080 | 1.0000 | — |
| H3_MONETARY | MINI_KOSPI200 | gap_ret | 103 | -0.980 | -7.26 | -0.360 | 1.0000 | True |
| H3_MONETARY | MINI_KOSPI200 | oc_ret | 103 | -1.705 | -12.64 | -0.810 | 1.0000 | — |


- gap(진입 전 반영): Holm 5% 유의 8/12, 가설 부호 일치 10/12.
- oc(진입 후 거래 가능 구간): Holm 5% 유의 0/12. 최소 보정 전 p = 0.137.

## 3. 예측력 (Walk-forward, 자산 전체)

| sample | arm | asset | n | oos_r2_vs_zero | hit_rate | corr |
|---|---|---|---|---|---|---|
| FULL_QUANT | B0 | KTB10 | 1443 | -0.0033 | 0.514 | 0.091 |
| FULL_QUANT | B0 | KTB3 | 1443 | -0.0016 | 0.515 | 0.091 |
| FULL_QUANT | B0 | MINI_KOSPI200 | 1443 | -0.0099 | 0.509 | 0.059 |
| FULL_QUANT | B0 | USDKRW | 1443 | -0.0222 | 0.504 | 0.011 |
| FULL_QUANT | B1 | KTB10 | 1443 | -0.0246 | 0.512 | 0.068 |
| FULL_QUANT | B1 | KTB3 | 1443 | -0.0257 | 0.505 | 0.048 |
| FULL_QUANT | B1 | MINI_KOSPI200 | 1443 | -0.0400 | 0.517 | 0.041 |
| FULL_QUANT | B1 | USDKRW | 1443 | -0.0400 | 0.496 | 0.012 |
| NEWS_COMMON | B0 | KTB10 | 201 | -0.0941 | 0.438 | -0.103 |
| NEWS_COMMON | B0 | KTB3 | 201 | -0.0806 | 0.443 | -0.038 |
| NEWS_COMMON | B0 | MINI_KOSPI200 | 201 | -0.0475 | 0.488 | -0.094 |
| NEWS_COMMON | B0 | USDKRW | 201 | -0.0502 | 0.488 | -0.061 |
| NEWS_COMMON | B1 | KTB10 | 201 | -0.1863 | 0.463 | -0.084 |
| NEWS_COMMON | B1 | KTB3 | 201 | -0.1535 | 0.473 | -0.046 |
| NEWS_COMMON | B1 | MINI_KOSPI200 | 201 | -0.1174 | 0.468 | -0.174 |
| NEWS_COMMON | B1 | USDKRW | 201 | -0.1202 | 0.483 | -0.062 |
| NEWS_COMMON | B2 | KTB10 | 201 | -0.2291 | 0.468 | -0.066 |
| NEWS_COMMON | B2 | KTB3 | 201 | -0.2083 | 0.498 | -0.013 |
| NEWS_COMMON | B2 | MINI_KOSPI200 | 201 | -0.1252 | 0.453 | -0.163 |
| NEWS_COMMON | B2 | USDKRW | 201 | -0.1768 | 0.502 | -0.059 |
| NEWS_COMMON | B3 | KTB10 | 201 | -0.2638 | 0.428 | -0.119 |
| NEWS_COMMON | B3 | KTB3 | 201 | -0.2402 | 0.458 | -0.064 |
| NEWS_COMMON | B3 | MINI_KOSPI200 | 201 | -0.1743 | 0.443 | -0.177 |
| NEWS_COMMON | B3 | USDKRW | 201 | -0.2534 | 0.483 | -0.088 |
| NEWS_COMMON | B4 | KTB10 | 201 | -0.2638 | 0.428 | -0.119 |
| NEWS_COMMON | B4 | KTB3 | 201 | -0.2402 | 0.458 | -0.064 |
| NEWS_COMMON | B4 | MINI_KOSPI200 | 201 | -0.1743 | 0.443 | -0.177 |
| NEWS_COMMON | B4 | USDKRW | 201 | -0.2534 | 0.483 | -0.088 |


## 4. 실험군 비교 (C3, 자본 10억)

| sample | arm | days | trades | no_trade_ratio | net_return | gross_return | net_sharpe | sharpe_ci90_lo | sharpe_ci90_hi | sharpe_first_half | sharpe_second_half | max_drawdown | break_even_bp_per_side | gate |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| FULL_QUANT | B0 | 1443 | 2771 | 0.06 | -19.71% | 35.23% | -0.545 | -1.281 | 0.180 | -0.182 | -1.031 | -23.83% | 1.127 | RESEARCH_ONLY |
| FULL_QUANT | B1 | 1443 | 2930 | 0.05 | -33.01% | 27.03% | -0.905 | -1.601 | -0.181 | -0.475 | -1.410 | -32.75% | 0.793 | RESEARCH_ONLY |
| FULL_QUANT | NO_TRADE | 1443 | 0 | 1.00 | 0.00% | 0.00% | — | — | — | — | — | 0.00% | — | BENCHMARK |
| NEWS_COMMON | B0 | 201 | 486 | 0.00 | -14.43% | -3.42% | -2.546 | -4.273 | -0.990 | -1.676 | -3.517 | -13.85% | -0.555 | RESEARCH_ONLY |
| NEWS_COMMON | B1 | 201 | 546 | 0.00 | -17.25% | -4.46% | -3.093 | -4.817 | -1.648 | -3.007 | -3.194 | -16.21% | -0.628 | RESEARCH_ONLY |
| NEWS_COMMON | B2 | 201 | 542 | 0.00 | -21.32% | -8.15% | -4.067 | -5.583 | -2.648 | -4.135 | -3.983 | -19.06% | -1.118 | RESEARCH_ONLY |
| NEWS_COMMON | B3 | 201 | 548 | 0.00 | -20.83% | -8.05% | -4.023 | -5.420 | -2.692 | -4.377 | -3.676 | -18.74% | -1.137 | RESEARCH_ONLY |
| NEWS_COMMON | B4 | 201 | 546 | 0.00 | -20.72% | -7.99% | -3.996 | -5.393 | -2.660 | -4.370 | -3.631 | -18.65% | -1.133 | RESEARCH_ONLY |
| NEWS_COMMON | NO_TRADE | 201 | 0 | 1.00 | 0.00% | 0.00% | — | — | — | — | — | 0.00% | — | BENCHMARK |


## 5. 중첩 비교 (정보 추가 효과)

| sample | base | candidate | question | clark_west_t | clark_west_p | sharpe_diff_c3 | sharpe_diff_ci90_lo | sharpe_diff_ci90_hi | trades_base | trades_candidate |
|---|---|---|---|---|---|---|---|---|---|---|
| FULL_QUANT | B0 | B1 | official events add value? | 0.158 | 0.437 | -0.360 | -0.769 | 0.079 | 2771 | 2930 |
| NEWS_COMMON | B0 | B1 | official events add value? | -1.693 | 0.955 | -0.546 | -1.634 | 0.467 | 486 | 546 |
| NEWS_COMMON | B1 | B2 | conventional text adds value? | -0.216 | 0.586 | -0.974 | -2.030 | 0.033 | 546 | 542 |
| NEWS_COMMON | B1 | B3 | LLM event intelligence adds value? | -2.175 | 0.985 | -0.931 | -2.452 | 0.791 | 546 | 548 |
| NEWS_COMMON | B3 | B4 | graph-based candidate selection adds value? | — | — | 0.027 | 0.000 | 0.074 | 548 | 546 |


## 6. 거래비용 민감도 (Net Sharpe; 비용 시나리오마다 거래 허들도 같은 비용으로 계산)

| sample | arm | C0 | C1 | C2 | C3 | C4 |
|---|---|---|---|---|---|---|
| FULL_QUANT | B0 | 1.013 | 0.022 | -0.372 | -0.545 | -0.565 |
| FULL_QUANT | B1 | 0.682 | -0.518 | -0.773 | -0.905 | -0.931 |
| NEWS_COMMON | B0 | 0.657 | -1.791 | -2.076 | -2.546 | -2.869 |
| NEWS_COMMON | B1 | -0.133 | -1.922 | -2.895 | -3.093 | -3.237 |
| NEWS_COMMON | B2 | -0.494 | -3.037 | -3.369 | -4.067 | -3.901 |
| NEWS_COMMON | B3 | -1.726 | -3.690 | -4.080 | -4.023 | -4.408 |
| NEWS_COMMON | B4 | -1.686 | -3.647 | -4.056 | -3.996 | -4.403 |


## 7. 야간시장 전후

| sample | arm | period | days | trades | net_sharpe | net_return |
|---|---|---|---|---|---|---|
| FULL_QUANT | B0 | pre_night_market | 1082 | 2230 | -0.564 | -16.07% |
| FULL_QUANT | B0 | post_night_market | 361 | 541 | -0.486 | -3.64% |
| FULL_QUANT | B1 | pre_night_market | 1082 | 2356 | -1.045 | -29.42% |
| FULL_QUANT | B1 | post_night_market | 361 | 574 | -0.434 | -3.59% |
| NEWS_COMMON | B0 | pre_night_market | 147 | 379 | -2.672 | -11.65% |
| NEWS_COMMON | B0 | post_night_market | 54 | 107 | -2.149 | -2.77% |
| NEWS_COMMON | B1 | pre_night_market | 147 | 423 | -2.914 | -12.44% |
| NEWS_COMMON | B1 | post_night_market | 54 | 123 | -3.693 | -4.80% |
| NEWS_COMMON | B2 | pre_night_market | 147 | 413 | -4.445 | -17.41% |
| NEWS_COMMON | B2 | post_night_market | 54 | 129 | -2.943 | -3.91% |
| NEWS_COMMON | B3 | pre_night_market | 147 | 423 | -3.618 | -14.14% |
| NEWS_COMMON | B3 | post_night_market | 54 | 125 | -5.261 | -6.69% |
| NEWS_COMMON | B4 | pre_night_market | 147 | 422 | -3.614 | -14.12% |
| NEWS_COMMON | B4 | post_night_market | 54 | 124 | -5.153 | -6.60% |


단순 회귀(모든 날, 이벤트 상호작용 없음):

| asset | driver | period | target | n | slope | t | r2 |
|---|---|---|---|---|---|---|---|
| KTB3 | us_dy2_bp | pre | gap_ret | 1331 | -1.160 | -19.040 | 0.548 |
| KTB3 | us_dy2_bp | pre | oc_ret | 1331 | 0.228 | 2.930 | 0.015 |
| KTB3 | us_dy2_bp | post | gap_ret | 360 | -1.106 | -13.710 | 0.399 |
| KTB3 | us_dy2_bp | post | oc_ret | 360 | 0.243 | 2.160 | 0.013 |
| KTB10 | us_dy2_bp | pre | gap_ret | 1331 | -2.900 | -17.820 | 0.435 |
| KTB10 | us_dy2_bp | pre | oc_ret | 1331 | 0.550 | 3.430 | 0.012 |
| KTB10 | us_dy2_bp | post | gap_ret | 360 | -2.954 | -12.680 | 0.349 |
| KTB10 | us_dy2_bp | post | oc_ret | 360 | 0.256 | 0.770 | 0.002 |
| USDKRW | us_dy2_bp | pre | gap_ret | 1331 | 1.726 | 5.090 | 0.076 |
| USDKRW | us_dy2_bp | pre | oc_ret | 1331 | 0.293 | 1.240 | 0.002 |
| USDKRW | us_dy2_bp | post | gap_ret | 360 | 2.340 | 4.570 | 0.080 |
| USDKRW | us_dy2_bp | post | oc_ret | 360 | -0.784 | -1.690 | 0.008 |
| MINI_KOSPI200 | us_dy2_bp | pre | gap_ret | 1331 | -0.243 | -0.400 | 0.000 |
| MINI_KOSPI200 | us_dy2_bp | pre | oc_ret | 1331 | -0.235 | -0.320 | 0.000 |
| MINI_KOSPI200 | us_dy2_bp | post | gap_ret | 360 | -3.514 | -1.100 | 0.006 |
| MINI_KOSPI200 | us_dy2_bp | post | oc_ret | 360 | -3.568 | -1.800 | 0.006 |
| MINI_KOSPI200 | us_spx_ret | pre | gap_ret | 1331 | 4326.431 | 13.440 | 0.456 |
| MINI_KOSPI200 | us_spx_ret | pre | oc_ret | 1331 | -628.492 | -1.440 | 0.007 |
| MINI_KOSPI200 | us_spx_ret | post | gap_ret | 360 | 16592.325 | 12.000 | 0.392 |
| MINI_KOSPI200 | us_spx_ret | post | oc_ret | 360 | -2272.316 | -1.700 | 0.008 |
| KTB3 | us_spx_ret | pre | gap_ret | 1331 | 84.688 | 2.320 | 0.013 |
| KTB3 | us_spx_ret | pre | oc_ret | 1331 | 36.692 | 1.400 | 0.002 |
| KTB3 | us_spx_ret | post | gap_ret | 360 | 177.615 | 1.790 | 0.032 |
| KTB3 | us_spx_ret | post | oc_ret | 360 | 32.408 | 0.460 | 0.001 |
| KTB10 | us_spx_ret | pre | gap_ret | 1331 | 216.598 | 2.390 | 0.011 |
| KTB10 | us_spx_ret | pre | oc_ret | 1331 | 129.621 | 1.460 | 0.003 |
| KTB10 | us_spx_ret | post | gap_ret | 360 | 551.781 | 2.300 | 0.038 |
| KTB10 | us_spx_ret | post | oc_ret | 360 | 173.873 | 0.870 | 0.003 |
| USDKRW | us_spx_ret | pre | gap_ret | 1331 | -1351.050 | -7.900 | 0.212 |
| USDKRW | us_spx_ret | pre | oc_ret | 1331 | -31.050 | -0.300 | 0.000 |
| USDKRW | us_spx_ret | post | gap_ret | 360 | -1901.821 | -6.110 | 0.164 |
| USDKRW | us_spx_ret | post | oc_ret | 360 | 80.437 | 0.320 | 0.000 |


## 8. 그래프 엣지 통계

- 관측 연관(gap, 학습 구간): 7/9 유의, 가설 부호 일치 8/9.
- 예측 관계(oc, OOS + Clark-West + Holm): VALIDATED 1/9.

| edge_id | oos_r2 | oos_corr | clark_west_t | p_holm | validation_status |
|---|---|---|---|---|---|
| PRED:US_2Y->KTB3 | 0.00961 | 0.111 | 2.420 | 0.063 | NOT_VALIDATED |
| PRED:US_10Y->KTB10 | 0.00550 | 0.085 | 2.360 | 0.064 | NOT_VALIDATED |
| PRED:US_10Y->KTB3 | 0.00766 | 0.093 | 2.580 | 0.045 | VALIDATED |
| PRED:US_SPX->MINI_KOSPI200 | -0.00423 | 0.014 | 0.540 | 1.000 | NOT_VALIDATED |
| PRED:US_NDX->MINI_KOSPI200 | -0.00425 | 0.025 | 0.970 | 0.996 | NOT_VALIDATED |
| PRED:US_VIX->MINI_KOSPI200 | -0.00931 | -0.011 | -0.340 | 1.000 | NOT_VALIDATED |
| PRED:US_DOLLAR->USDKRW | -0.00389 | -0.011 | -0.320 | 1.000 | NOT_VALIDATED |
| PRED:US_VIX->USDKRW | -0.00164 | -0.047 | -1.330 | 1.000 | NOT_VALIDATED |
| PRED:US_2Y->USDKRW | -0.01200 | -0.005 | -0.140 | 1.000 | NOT_VALIDATED |


## 9. LLM 추출 정확도

- 평가 일수 261, 스키마 유효 1.000, 근거 ID 유효 1.000, 수치 근거 일치 0.999, 하루 평균 충격 수 3.96.
- 공식 캘린더(silver) 재현율: INFLATION 1.00 (발표일 48, 비발표일 검출률 0.48), GROWTH 1.00 (발표일 15, 비발표일 검출률 0.95), MONETARY_POLICY 1.00 (발표일 14, 비발표일 검출률 0.98)
- 시장 방향 일치: INFLATION 0.70 (n=111), MONETARY_POLICY 0.83 (n=187), GROWTH 0.85 (n=209)

독립 AI 참조 주석(사람 정답 아님, 23일, 파일럿):

| type | ref_days | llm_days | precision | recall | f1 | direction_agreement_when_both |
|---|---|---|---|---|---|---|
| INFLATION | 9 | 12 | 0.583 | 0.778 | 0.667 | 0.857 |
| GROWTH | 13 | 23 | 0.565 | 1.000 | 0.722 | 0.846 |
| MONETARY_POLICY | 12 | 22 | 0.545 | 1.000 | 0.706 | 0.667 |
| OTHER | 17 | 17 | 0.824 | 0.824 | 0.824 | 0.571 |

주 충격 일치율 0.52.

## 10. 한계

- 뉴스 표본은 수익률과 무관한 달력 규칙으로 고른 약 260일이며 장기 검증이 아니다. 2025년 이후는 GDELT GFG 소멸로 GKG 제목(다른 출처)을 사용했다.
- 08:45 시가 단일가 진입은 거래소 시가·종가 기반 진단 결과다. NH 09:05 진입은 과거 분봉이 없어 NOT_RUN.
- 컨센서스가 없어 서프라이즈를 계산하지 않았다. 이벤트 강도는 시장 반응(미 2년물·S&P500)과 이전 발표 대비 변화로만 측정했다.
- 증거금률은 2026-05 한 시점 값을 전 기간에 적용했다. 국채·통화 수수료는 가정값이다.
