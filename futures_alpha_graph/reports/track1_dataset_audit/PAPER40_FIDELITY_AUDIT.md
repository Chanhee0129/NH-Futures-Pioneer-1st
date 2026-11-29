# PAPER40_FIDELITY_AUDIT — 원 논문 40개 팩터 충실도 감사와 E1–E4 평가

작성 2026-11-30. 논문: Cheng, Liu, Zhou, *Large Language Models and Futures Price Factors in China* (arXiv:2509.23609v1), Appendix B Table B1.
정의·가정·평가 설계는 **성과 계산 전에 동결**: [configs/track1_paper40.json](../../configs/track1_paper40.json) (`paper40-1.0`, SHA-256 `f36e78b9…`, 커밋 `8dbce73`에서 평가보다 먼저 push).
기존 동결 결과(`kr-protocol-1.0`, KR_FACTOR_EVALUATION 등)는 변경하지 않았다. 신규 LLM 호출 0회, NH 주문 0건.
원 논문의 코드는 공개되지 않았다 — **아래 어떤 구현도 저자 구현과 같다고 주장하지 않는다.**

## 1. 결론

1. **40개 중 39개 구현** (명시 수식 A 3 · 근사(소) B 23 · 근사(대) C 13), 재현 불가 D 1개(DMP). 이전에는 17개만 식이 있었다.
2. **FCSR 분류 오류 수정**: Table B1은 FCSR = close / spot − 1을 명시한다. Phase 1(해외)에서는 현물이 없어 NOT_REPRODUCIBLE이었고, 이를 KR 재분류(KR_PAPER40_RECOVERY.csv)가 "수식 미공개"로 잘못 옮겼다. 이제 A(명시 수식) — 패널의 `prem = (close − spot)/spot`과 정의상 동일.
3. **원 논문과 비슷한 크기의 Sharpe는 E1(같은 종가 체결 가정)에서만 재현**: 정적 Multi-Factor Long-Short 평가 구간 Sharpe **12.0**(논문 표본 내 3.0, 단일 팩터 최고 8.9). E1은 같은 종가 체결이 보장되지 않아 **실행 가능 성과가 아니다**. 그 크기의 상당 부분은 저유동 시계열에서 나온다(유동성 상위 30%만이면 5.1).
4. **NH 자료로 다음날 시가 진입(E2)하면 비용 전 Sharpe 3.4**(유동성 상위 30%만이면 1.9–2.3) — 논문 표본 외 Multi-Factor(3.4–3.6)와 비슷한 크기. 그러나 일 회전율 3.2배 때문에 **손익분기 비용은 편도 8.7bp**이고, KRX 틱 기반 비용(편도 중앙 11.4bp)을 넣으면 **Sharpe −1.1**. 논문식 비용 2.5bp를 넣으면 2.4.
5. **공공데이터포털 공개 시점(E3: D+1 종가 진입)에서는 비용 전에도 Sharpe ≈ 0**, 비용 후(E4) 단일 팩터 39개 전부 음수(t<−2: 37개).
6. 해석: 이 팩터들의 정보는 **D 장 마감 → D+1 오전**에 소멸한다. 실행 가능한 경로는 NH 자료로 D+1 시가(단일가) 진입뿐이고, 그 경로의 손익은 **실제 체결 비용이 편도 8.7bp보다 낮은지**에 달려 있다. 현재 근거(1틱 가정)로는 음수.

## 2. 재분류 기준 (항목 6)

| 분류 | 정의 | 개수 | 팩터 |
|---|---|---|---|
| A 명시 수식 | Table B1에 계산식이 모두 있음 | 3 | CMDI, LPAI, FCSR |
| B 근사(소) | 구성 요소의 식은 있고 창 길이·정규화·가중치만 가정 | 23 | IMVSI, ALOWS, AATI, MRSI, ABMI, FPS, FTVA, MMLI, FPDI, FMSI, FPMI, FBVI, FVMDI, SVI, VASI, FMSO, FIG, LSI, MMM, BVS, BAVO, BMVI, SFCD |
| C 근사(대) | 구성 요소 이름과 입력만 있고 식은 없음 → 우리가 정의 | 13 | FSI, PSVCI, BVI, FMAT, MMDI, MVO, SRMI, BMI, FPRTI, AMEI, FMS, CMSI, FLABT |
| D 재현 불가 | 핵심 정의 부재 | 1 | DMP (STVT와 이 행의 LSI가 정의되지 않음) |

이전 분류(KR_PAPER40_RECOVERY.csv)의 "FORMULA_UNPUBLISHED 23개"는 Phase 1의 **데이터 부재(NOT_REPRODUCIBLE)** 와 **수식 미공개**를 섞은 것이었다. 그 파일은 기록으로 남기고, 이 감사의 [PAPER40_RECLASSIFICATION.csv](PAPER40_RECLASSIFICATION.csv)가 대체한다.
FBVI, BVS, BAVO, BMVI, SFCD, ABMI는 모두 B(근사 가능)로 구현했다.

## 3. 공통 가정 (동결, 원문 미기재 사항)

- G1 "normalize" = 같은 시계열의 60세션 시계열 z-score. G2 결합 방식 미기재 시 동일가중 합. G3 행에 최종 normalize가 있으면 바깥 z-score.
- G4 가격 = 같은 계약 수익률 지수(롤 갭 제거), 현물 대비 비율은 원 종가 사용. G5 가격 변화 = 일 로그수익률, n일 % 변화 = diff/lag.
- G6 **Basis 부호** = 현물 − 선물(논문 Sec. 3.1 문구와 일치). **프리미엄 단위**는 논문에 없음 → (선물−현물)/현물 비율로 두고, 행이 프리미엄을 현물로 나누면 비율 그대로, 가격 단위와 더하거나 빼면 비율×현물(수준)로 환산.
- G7 미기재 창: 단기 5, 중기 10, 장기 20, 최대 거래량 20, EMA 5/20(단일 EMA 10), RSI 14, Basis 이동평균·표준편차 20.

## 4. 논문 Factor 번호와 Table B1 행 순서 (항목 4)

- Table B1에는 번호 열이 없다. 본문 6.3절만 이름과 번호를 짝짓는다: Factor 1 IMVSI, 6 MRSI, 7 **FSI**, 10 MMLI, 34 **FMAT**.
- 1·6·10은 B1 행 위치와 일치, **FSI(행 4)와 FMAT(행 25)는 불일치**. 논문은 이를 해소하지 않는다 → 미해결로 기록, 두 매핑을 모두 보고.
- 검증 시도: 6.2절의 고성과(1, 9, 17, 18, 22, 28, 31)·저성과(7, 10, 11, 20, 29, 32, 34, 37) 목록을 KRX E1 결과와 대조하면 행 순서 매핑에서 고성과 평균 Sharpe −2.29, 저성과 +0.68, 6.3절 매핑(7→FSI, 34→FMAT)에서 저성과 +0.24. 시장이 달라 **어느 매핑도 지지하지 못함** — 번호 문제는 KRX 데이터로 판별 불가.

## 5. Multi-Factor 구현 대조 (항목 10)

| 항목 | 논문 (Sec. 3.2, Table 5·10 주석) | 이번 구현 |
|---|---|---|
| 단일 팩터 | 매일 순위, 상위 10% 매수·하위 10% 매도, Long-only는 상위 10% | 동일, 동일가중(가중 방식 논문 미기재) |
| 표준화 | "standardized factor signals" — 방식 미기재 | 일별 횡단면 z-score, ±3 절단 |
| Static polarity | 첫 구간의 Long-Short 수익으로 부호 결정 | 2020-01-03~2022-12-29 일평균 LS 비용 전 수익의 부호 |
| Dynamic polarity | 누적 과거 수익으로 매일 부호 조정(LS 기준·LO 기준) | 매일, 결정 시점에 실현된 누적 수익(E1 1일, E2–E4 2일 지연), 시작일부터 누적 |
| 결합 | 미기재 | 부호×z의 동일가중 평균 |
| IPCA 벤치마크 | IPCA-5 | **이번 감사에서 실행 안 함** |
| 거래비용 | 0.025% (편도·왕복 미기재) | E4_PAPER: 편도 0.025% × 회전율 |
| 연환산·Sharpe | 미기재 | 일수익 평균 × 252, 평균/표준편차 × √252, 누적은 복리 |
| 논문 주의점 | 표본 외 정적 부호를 2023-05~2023-12(평가 구간 내부)에서 정함(Table 10 주석) | 부호 구간과 평가 구간을 분리 |

## 6. E1–E4 조건

| 조건 | 정의 | 실행 가능 |
|---|---|---|
| E1 | D 종가 신호, D 종가 체결, D+1 종가까지, 비용 없음 | **아니오 (진단용)** |
| E2 | NH 자료(D 마감 직후), D+1 시가 진입, D+2 시가 청산, 비용 없음 | 예 (NH) |
| E3 | 공공데이터포털(D+1 13:00 공개), D+1 종가 진입, D+2 종가 청산, 비용 없음 | 예 |
| E4 | E3 + KRX 비용 C_KR(수수료 0.0025% + 편도 1틱). 민감도: E4_NH(E2+C_KR), E4_PAPER(E3+편도 0.025%) | 예 |

구간: 부호 결정 2020-01-03~2022-12-29, **평가 2023-01-02~2026-11-26**(GPT-4 학습 cutoff 2023-04 이후 2023-05-02~2026-11-26 따로).
무결성: 엔진 일치 검사 — P40-03 CMDI(기존 B1-03과 같은 식)의 E3 전체 Sharpe 0.6054 = 동결 엔진 값 0.6054. 수익률 정렬·부호·롤 테스트는 tests에 포함.

## 7. 단일 팩터 결과 (평가 구간 Long-Short, 39개)

| 조건 | Sharpe 중앙 | \|Sharpe\| 중앙 | t>2 | t<−2 | 학습 구간 부호 적용 Sharpe 중앙 | 학습 부호 적용 t>2 | Rank IC 중앙 |
|---|---|---|---|---|---|---|---|
| E1 (진단) | −0.46 | 1.02 | 6 | 13 | 1.02 | 19 | −0.014 |
| E2 (NH 시가) | −0.82 | 0.85 | 2 | 13 | 0.85 | 15 | −0.012 |
| E3 (공공 종가) | 0.03 | 0.41 | 2 | 1 | 0.03 | 3 | −0.003 |
| E4 (E3+C_KR) | −3.50 | 3.50 | 0 | 37 | −3.50 | 0 | — |
| E4_NH (E2+C_KR) | −4.07 | 4.07 | 0 | 37 | −1.60 | 0 | — |
| E4_PAPER (E3+2.5bp) | −0.81 | 0.81 | 0 | 13 | −0.55 | 0 | — |

분류별 E3 Sharpe 중앙: A −0.11, B −0.01, C 0.07 — 근사 정도와 무관하게 0 근처.
E1에서 크게 한쪽으로 기운 팩터는 모두 프리미엄·Basis 성분을 가진다(FCSR −13.8, FMSI −7.8, FIG −7.4, IMVSI −5.8 / FVMDI +10.3, FMSO +9.9, FPDI +8.2, ABMI +7.4): **프리미엄이 높으면 다음날 선물이 하락**. 하루 지연(E3)에서는 사라진다.

## 8. Multi-Factor 결과 (평가 구간, A+B 26개 / 전체 39개)

| 포트폴리오 | E1 (진단) | E2 (NH) | E4_NH | E3 | E4 | E4_PAPER | 일 회전율 (E3) |
|---|---|---|---|---|---|---|---|
| Static LS (A+B) | 12.02 | 3.37 | −1.06 | 0.10 | −2.94 | −0.58 | 2.56 |
| Dynamic LS ref LS (A+B) | 10.98 | 3.36 | −0.93 | 0.39 | −3.79 | −0.54 | 2.82 |
| Static LO (A+B) | 5.30 | 1.85 | −0.09 | 0.66 | −0.57 | 0.39 | 1.24 |
| Dynamic LO ref LO (A+B) | 4.37 | 0.60 | −0.72 | 0.71 | −0.67 | 0.41 | 1.35 |
| Static LS (전체 39) | 10.49 | 2.42 | −0.78 | 0.18 | −2.08 | −0.32 | 2.12 |
| Dynamic LS ref LS (전체 39) | 8.50 | 2.20 | −1.01 | 0.39 | −2.95 | −0.35 | 2.52 |

(값은 평가 구간 Sharpe. 6개 포트폴리오 × 2개 그룹 × 6개 조건 전체: [PAPER40_MULTI_FACTOR_E1_E4.csv](PAPER40_MULTI_FACTOR_E1_E4.csv))

진단 ([PAPER40_DIAGNOSTICS.csv](PAPER40_DIAGNOSTICS.csv), Static LS A+B, 평가 구간):

| 조건 | 범위 | 일 시계열 | 비용 전 Sharpe | 일 평균 비용 전 (bp) | 손익분기 편도 비용 (bp) | C_KR 편도 (bp) | C_KR 후 | 논문 2.5bp 후 |
|---|---|---|---|---|---|---|---|---|
| E1 | 전체 | 214 | 12.02 | 102.1 | 32.1 | 11.4 | 7.75 | 11.09 |
| E1 | 유동성 상위 30% | 65 | 5.14 | 59.1 | 18.6 | 11.1 | 2.06 | 4.45 |
| E1 | 나머지 | 149 | 13.14 | 119.7 | 37.3 | 11.6 | 9.05 | 12.26 |
| E2 | 전체 | 214 | 3.37 | 28.1 | **8.7** | 11.4 | **−1.06** | **2.40** |
| E2 | 유동성 상위 30% | 65 | 1.86 | 25.3 | 7.8 | 11.1 | −0.78 | 1.27 |
| E2 | 주력만 | 190 | 3.42 | 29.1 | 8.9 | 11.4 | −0.96 | 2.46 |
| E3 | 전체 | 214 | 0.10 | 0.9 | 0.35 | 11.2 | −2.94 | −0.58 |

- E1은 같은 종가 체결과 비동시 종가(저유동 선물 종가 vs 15:30 현물 종가)의 혜택을 받는다 — 실행 성과로 쓰면 안 된다.
- E2의 비용 전 수익은 유동성 상위 30%와 주력만에서도 남아 있어 저유동 착시만은 아니다. 다만 순수익 여부는 시가 단일가 체결 비용(호가 절반·충격)이 편도 8.7bp보다 낮은지에 달려 있다. **1틱 가정(11.4bp)으로는 손실** — 비용 가정을 낮춰 결과를 만들지 않았다.

## 9. 미해결·한계

- 논문 코드 미공개: 표준화 범위, 결합 가중치, 동적 창 길이, 거래 시점, 비용 부과 방식이 모두 미기재(UNKNOWN). 저자(교신저자: Yanchu Liu, 중산대 영남학원 — 논문 각주 연락처)에게 코드·데이터 요청은 사용자 판단.
- C 분류 13개는 우리가 구성 요소 식을 정의했다 — 논문 팩터라기보다 "논문 설명에 맞춘 근사".
- MMDI와 MVO는 순위 상관 0.99(거의 중복), C 분류.
- 한국 데이터는 2020년부터, 개별주식선물 중심 — 원 논문(중국 원자재 중심 2010–2024)과 시장이 다르다.
- 이 결과는 이미 본 데이터에 대한 회고 분석이다. 실행 가능성(E2) 검증은 Forward 데이터(2026-11-27~)와 실제 시가 단일가 체결 비용 측정이 필요하다.

## 10. 40개 팩터 전체 표 (원문 근거 · 구현 · 차이 · 가정 · 계산 가능 · 검증)

원문 근거는 Table B1의 요약(직역 아님, research/literature/paper01_factors_b1.json). 성과는 평가 구간 Long-Short Sharpe(E1 진단 / E3 / E4).

| 행 | 약어 | 분류 | 원문 근거 (Table B1 요약) | 구현 (DSL, 코드: track1/paper40.py) | 가정 | 기존 구현과 차이 | 검증 | E1 / E3 / E4 Sharpe |
|---|---|---|---|---|---|---|---|---|
| 1 | IMVSI | B 근사(소) | Momentum = 5-day MA of close minus 20-day MA of close. Volatility = 10-day standard deviation of daily returns. Sentiment = ratio of futures premium to spot price. Normalize the three and combine into IMVSI (combination weights NOT STATED). | `zscore(ts_mean(cl("X"), 5) - ts_mean(cl("X"), 20), 60) + zscore(ts_std(ret("X"), 10), 60) + zscore(prem("X"), 60)` | combination weights not stated -> equal sum (G2); sentiment = premium/spot = prem (G6) | B1-01 removed sentiment; B1R-01 identical | PASS (결측 0.3%, 미래정보 PASS, 기존 최대 ρ 1.00) | -5.81 / -0.60 / -2.95 |
| 2 | ALOWS | B 근사(소) | Liquidity = volume / open price. Price oscillation = 14-day ATR / spot price. Adjusted sentiment = 10-day EMA of the futures premium-and-discount ratio. Combine and normalize to form ALOWS. | `zscore(zscore(vol("X") / op("X"), 60) + zscore(ts_mean(max2(max2(hi("X") - lo("X"), abs(hi("X") - lag(cl("X"), 1))), abs(lo("X") - lag(cl("X"), 1))), 14) / spot("X"), 60) + zscore(ewm(prem("X"), 10), 60), 60)` | ATR inputs not stated -> true range on high/low/close; 'combine and normalize' -> equal sum then outer Z | B1-02 removed premium and used ATR/close; B1R-02 had no outer Z | PASS (결측 1.1%, 미래정보 PASS, 기존 최대 ρ 0.87) | -4.92 / -0.25 / -3.14 |
| 3 | CMDI | A 명시 수식 | Price trend strength = \|close - 60-day MA\|. Volume volatility = 30-day rolling std of volume. Market volatility = 30-day rolling std of percentage price changes. Multiply the three to form CMDI. | `abs(cl("X") - ts_mean(cl("X"), 60)) * ts_std(vol("X"), 30) * ts_std(ret("X"), 30)` | percentage price change = daily return (G5) | B1-03 identical | PASS (결측 0.1%, 미래정보 PASS, 기존 최대 ρ 1.00) | 0.49 / 0.48 / -0.06 |
| 4 | FSI | C 근사(대) | Compute Basis Impact (BI), futures Premium/Discount Impact (FPDI), Price Momentum (PM) and Volume and Amount Impact (VAI); combine and normalize into FSI. Formulas and windows for each component NOT STATED. | `zscore(zscore(basis("X") / spot("X"), 60) + zscore(prem("X"), 60) + zscore(cumret("X", 5), 60) + zscore(vol("X") / ts_mean(vol("X"), 20) + amt("X") / ts_mean(amt("X"), 20), 60), 60)` | component formulas not stated: BI = basis/spot, FPDI = premium, PM = 5-day return, VAI = volume and amount relative to 20-day means; equal sum, outer Z | not implemented before | PASS (결측 1.5%, 미래정보 PASS, 기존 최대 ρ 0.83) | -1.02 / 0.03 / -2.55 |
| 5 | AATI | B 근사(소) | Anomaly Volatility Indicator = 10-day rolling std / 30-day rolling std (series NOT STATED). Trend Continuity Indicator = short-term price change / long-term price change (horizons NOT STATED). Multiply to form AATI. | `(ts_std(ret("X"), 10) / ts_std(ret("X"), 30)) * (cumret("X", 5) / cumret("X", 20))` | volatility series = daily return; short/long horizons 5/20 (G7) | B1-05 identical | PASS (결측 0.4%, 미래정보 PASS, 기존 최대 ρ 1.00) | 0.92 / 1.17 / -4.33 |
| 6 | MRSI | B 근사(소) | Extreme price movement = sum of deviations from the 10-day maximum and 10-day minimum price. Volume anomaly = deviation from 10-day average volume. Sentiment score = correlation of price changes and volume changes (window NOT STATED). Multiply the three to form MRSI. | `((cl("X") - ts_max(hi("X"), 10)) + (cl("X") - ts_min(lo("X"), 10))) * (vol("X") - ts_mean(vol("X"), 10)) * ts_corr(ret("X"), diff(log(vol("X")), 1), 10)` | max/min on high/low; correlation window 10 (G7) | B1-06 identical | PASS (결측 0.8%, 미래정보 PASS, 기존 최대 ρ 1.00) | 0.80 / -0.64 / -4.35 |
| 7 | ABMI | B 근사(소) | Basis Movement (BM) = basis minus previous day's basis. Volume-Adjusted Basis Change (VABC) = BM normalized by volume. Combine BM, VABC and Price Momentum (PM; definition NOT STATED) into ABMI, then normalize. | `zscore(zscore(diff(basis("X"), 1), 60) + zscore(diff(basis("X"), 1) / vol("X"), 60) + zscore(cumret("X", 5), 60), 60)` | price momentum not defined -> 5-day return; equal sum then outer Z | not implemented before | PASS (결측 1.7%, 미래정보 PASS, 기존 최대 ρ 0.68) | 7.40 / 0.36 / -4.83 |
| 8 | FPS | B 근사(소) | Basis Strength Index (BSI) = basis / spot price, 7-day rolling mean. Volume Intensity (VI) = volume / its 7-day average. Price Volatility (PV) = daily range / average of open and close. Normalize components, combine into FPS, normalize again. | `zscore(zscore(ts_mean(basis("X") / spot("X"), 7), 60) + zscore(vol("X") / ts_mean(vol("X"), 7), 60) + zscore((hi("X") - lo("X")) / ((op("X") + cl("X")) / 2), 60), 60)` | equal sum; 'normalize again' -> outer Z | B1-08 removed basis; B1R-08 had no outer Z | PASS (결측 0.6%, 미래정보 PASS, 기존 최대 ρ 0.95) | 3.09 / 0.70 / -3.41 |
| 9 | FTVA | B 근사(소) | Trend Score (TS) = position of close within the daily range, 7-day rolling mean. Volume Confirmation (VC) = volume / its 7-day average, counting only increases. Combine, normalize, form FTVA. | `zscore(zscore(ts_mean((cl("X") - lo("X")) / (hi("X") - lo("X")), 7), 60) + zscore(max2(vol("X") / ts_mean(vol("X"), 7), 1), 60), 60)` | 'counting only increases' -> max(volume/MA7, 1); equal sum, outer Z | B1-09 had no outer Z | PASS (결측 0.7%, 미래정보 PASS, 기존 최대 ρ 0.96) | -2.17 / -0.17 / -3.50 |
| 10 | MMLI | B 근사(소) | Momentum Score (MS) = 7-day rolling mean of the daily price movement percentage. Liquidity Ratio (LR) = volume / amount, normalized. Combine normalized scores and normalize the result to form MMLI. | `zscore(zscore(ts_mean(ret("X"), 7), 60) + zscore(vol("X") / amt("X"), 60), 60)` | equal sum, outer Z; amount = exchange-reported traded value (KRX) | B1-10 had no outer Z and a derived amount | PASS (결측 0.4%, 미래정보 PASS, 기존 최대 ρ 0.71) | -1.35 / 0.19 / -1.37 |
| 11 | FPDI | B 근사(소) | Basis Movement Index (BMI) = change in normalized basis (basis/spot). Price Range Volume Index (PRVI) = normalized daily range ((high-low)/close) times volume, normalized. Combine BMI and PRVI, normalize, form FPDI. | `zscore(zscore(diff(basis("X") / spot("X"), 1), 60) + zscore((hi("X") - lo("X")) / cl("X") * vol("X"), 60), 60)` | normalized basis = basis/spot; equal sum, outer Z | B1-11 removed basis; B1R-11 had no outer Z | PASS (결측 1.6%, 미래정보 PASS, 기존 최대 ρ 0.97) | 8.22 / 0.26 / -5.51 |
| 12 | FMSI | B 근사(소) | Premium/Discount Factor (PDF) = futures premium or discount as a percentage of spot price. Volume-Weighted Price Movement (VWPM) = 7-day sum of volume-weighted daily price movements divided by total volume. Combine PDF and normalized VWPM, normalize, form FMSI. | `zscore(zscore(prem("X"), 60) + zscore(ts_sum(vol("X") * ret("X"), 7) / ts_sum(vol("X"), 7), 60), 60)` | premium as % of spot = prem; equal sum, outer Z | B1-12 removed premium; B1R-12 had no outer Z | PASS (결측 0.2%, 미래정보 PASS, 기존 최대 ρ 0.95) | -7.84 / -0.50 / -3.78 |
| 13 | LPAI | A 명시 수식 | Intraday Price Amplitude = (high-low)/open. Closing Price Pressure Index = close minus mean(high, low). Volume-Weighted Deviation = deviation of close from its 10-day average, weighted by volume. Amount Momentum Trend = percentage change in amount. Multiply the four to form LPAI. | `((hi("X") - lo("X")) / op("X")) * (cl("X") - (hi("X") + lo("X")) / 2) * ((cl("X") - ts_mean(cl("X"), 10)) * vol("X")) * (diff(amt("X"), 1) / lag(amt("X"), 1))` | 'weighted by volume' -> multiplied by volume | B1-13 identical (amount now measured) | PASS (결측 0.9%, 미래정보 PASS, 기존 최대 ρ 1.00) | 0.15 / -0.11 / -4.75 |
| 14 | FPMI | B 근사(소) | Price Momentum (PM) = 5-day percentage change in close. Volume Momentum (VM) = 5-day percentage change in volume. Combine (operation NOT STATED) to form FPMI; optionally z-score it over time. | `zscore(diff(cl("X"), 5) / lag(cl("X"), 5), 60) + zscore(diff(vol("X"), 5) / lag(vol("X"), 5), 60)` | combination not stated -> equal sum of normalised parts; optional final z-score not applied | B1-14 identical | PASS (결측 1.8%, 미래정보 PASS, 기존 최대 ρ 1.00) | -1.27 / -0.25 / -2.77 |
| 15 | FBVI | B 근사(소) | Basis Volatility (BV) = 10-day rolling std of basis. Volume Weight (VW) = normalized volume. Combine BV and VW equally, normalize, form FBVI. | `zscore(zscore(ts_std(basis("X"), 10), 60) + zscore(vol("X"), 60), 60)` | 'normalized volume' = Z(volume); equal sum, outer Z | not implemented before | PASS (결측 0.6%, 미래정보 PASS, 기존 최대 ρ 0.51) | -0.27 / -0.32 / -3.49 |
| 16 | FVMDI | B 근사(소) | Basis Value Deviation = deviation of basis from spot price. Premium/Discount Adjustment = \|futures premium and discount\|. Price Stability Index = 1 / daily price range. Trading Momentum Amount Correlation = correlation between volume momentum and amount change (window NOT STATED). Multiply all four to form FVMDI. | `(basis("X") / spot("X")) * abs(prem("X")) * (1 / (hi("X") - lo("X"))) * ts_corr(diff(vol("X"), 5) / lag(vol("X"), 5), diff(amt("X"), 1) / lag(amt("X"), 1), 20)` | basis deviation from spot = basis/spot; volume momentum = 5-day % change; correlation window 20; multiply all four | not implemented before | PASS (결측 1.8%, 미래정보 PASS, 기존 최대 ρ 0.42) | 10.27 / 0.95 / -3.94 |
| 17 | SVI | B 근사(소) | Price Stability = 1 / 20-day rolling std of price changes. Volume Change = 10-day percentage change in volume. Combine with the 20-day rolling correlation between price changes and volume changes to form SVI (combination operation NOT STATED). | `(1 / ts_std(ret("X"), 20)) * (diff(vol("X"), 10) / lag(vol("X"), 10)) * ts_corr(ret("X"), diff(log(vol("X")), 1), 20)` | combination not stated -> product; volume change in the correlation = log difference | B1-17 identical | PASS (결측 1.7%, 미래정보 PASS, 기존 최대 ρ 1.00) | -1.00 / 0.19 / -4.17 |
| 18 | VASI | B 근사(소) | Volatility Ratio = 5-day volatility / 30-day volatility. Price Asymmetry = sum of positive price changes / sum of negative price changes over 5 days. Volume Synergy = 5-day rolling correlation of price changes and volume changes. Combine to form VASI (operation NOT STATED). | `(ts_std(ret("X"), 5) / ts_std(ret("X"), 30)) * (ts_sum(max2(ret("X"), 0), 5) / (abs(ts_sum(min2(ret("X"), 0), 5)) + 0.000001)) * ts_corr(ret("X"), diff(log(vol("X")), 1), 5)` | combination not stated -> product | B1-18 identical | PASS (결측 3.8%, 미래정보 PASS, 기존 최대 ρ 1.00) | 0.00 / -0.59 / -3.32 |
| 19 | FMSO | B 근사(소) | Spot-Premium Ratio (SPR) = spot price / (spot price + futures premium/discount). Volume Impact Factor (VIF) = volume / its maximum (max window NOT STATED). Combine SPR and VIF into FMSO, normalize to the FMSO Index. | `zscore(zscore(1 / (1 + prem("X")), 60) + zscore(vol("X") / ts_max(vol("X"), 20), 60), 60)` | SPR = spot/(spot + premium level) = 1/(1 + prem) (G6); max window 20; equal sum, outer Z | not implemented before | PASS (결측 1.5%, 미래정보 PASS, 기존 최대 ρ 0.57) | 9.86 / 1.20 / -3.85 |
| 20 | FIG | B 근사(소) | Daily Price Range (DPR) = (high-low)/open. Premium/Discount Influence (PDI) = futures premium/discount / spot price. Volume Significance Score (VSS) normalized using maximum volume and DPR. Combine DPR, PDI and VSS into FIG, normalize to the FIG Index. | `zscore(zscore(((hi("X") - lo("X")) / op("X")), 60) + zscore(prem("X"), 60) + zscore(vol("X") / ts_max(vol("X"), 20) * ((hi("X") - lo("X")) / op("X")), 60), 60)` | VSS = (volume / 20-day max volume) x DPR; equal sum, outer Z | B1-20 removed premium; B1R-20 had no outer Z and a simpler VSS | PASS (결측 1.5%, 미래정보 PASS, 기존 최대 ρ 0.92) | -7.43 / -0.86 / -5.71 |
| 21 | LSI | B 근사(소) | Daily Price Range = high - low; Daily Volume Change Percentage per contract. Smooth both with a rolling std (window NOT STATED), z-score each, LSI = product of the z-scores, then normalize to the LSI Factor. | `zscore(zscore(ts_std(hi("X") - lo("X"), 10), 60) * zscore(ts_std(diff(vol("X"), 1) / lag(vol("X"), 1), 10), 60), 60)` | rolling-std window 10; final normalize -> outer Z | B1-21 had no outer Z | PASS (결측 1.5%, 미래정보 PASS, 기존 최대 ρ 0.83) | 0.36 / 0.52 / -1.79 |
| 22 | MMM | B 근사(소) | Premium/Discount Momentum (PDM) = rate of change of futures premium/discount. Volatility Gauge (VG) = high-low range. Volume Trend Indicator (VTI) = change in volume. Normalize and combine equally to form MMM. | `zscore(diff(prem("X"), 1), 60) + zscore(hi("X") - lo("X"), 60) + zscore(diff(vol("X"), 1), 60)` | rate of change of premium -> 1-day change of the ratio (a % change of a near-zero ratio is unstable) | B1-22 removed premium; B1R-22 identical | PASS (결측 0.9%, 미래정보 PASS, 기존 최대 ρ 1.00) | -5.72 / 0.17 / -5.16 |
| 23 | PSVCI | C 근사(대) | Per futuresname group: intraday price stability, volume change rate, price-volume coordination; PSVCI = product of the three. Formulas/windows NOT STATED. | `(1 / ((hi("X") - lo("X")) / op("X"))) * (diff(vol("X"), 1) / lag(vol("X"), 1)) * ts_corr(ret("X"), diff(log(vol("X")), 1), 10)` | intraday stability = 1/((high-low)/open); volume change rate = 1-day %; coordination = 10-day return-volume correlation; product | not implemented before | PASS (결측 1.7%, 미래정보 PASS, 기존 최대 ρ 0.23) | -1.80 / 0.57 / -6.62 |
| 24 | BVI | C 근사(대) | Standardized basis volatility x price-basis correlation x volume adjustment. Formulas/windows NOT STATED. | `zscore(ts_std(basis("X"), 20), 60) * ts_corr(ret("X"), diff(basis("X"), 1), 20) * (vol("X") / ts_mean(vol("X"), 20))` | basis volatility = 20-day std of basis (standardised); price-basis correlation = 20-day corr(return, basis change); volume adjustment = volume / 20-day mean | not implemented before | PASS (결측 0.3%, 미래정보 PASS, 기존 최대 ρ 0.06) | -0.57 / 0.29 / -2.73 |
| 25 | FMAT | C 근사(대) | Compute Daily Price Movement Indicator (DPMI), Basis Indicator (BI) and Liquidity Indicator (LI); normalize each and average. Component formulas NOT STATED. | `(zscore(ret("X"), 60) + zscore(basis("X") / spot("X"), 60) + zscore(amt("X") / ts_mean(amt("X"), 20), 60)) / 3` | DPMI = daily return; BI = basis/spot; LI = traded value / 20-day mean; 'normalize each and average' | not implemented before | PASS (결측 0.2%, 미래정보 PASS, 기존 최대 ρ 0.57) | 5.28 / 0.73 / -3.13 |
| 26 | BVS | B 근사(소) | Basis Volatility (BV) = rolling std of basis; Mean futures Premium/Discount (MFPD) = rolling mean of premium/discount; BVS = BV - MFPD. Windows NOT STATED. | `ts_std(basis("X"), 20) - ts_mean(prem("X") * spot("X"), 20)` | windows 20; premium converted to a price level so BV - MFPD has one unit (G6) | not implemented before | PASS (결측 0.1%, 미래정보 PASS, 기존 최대 ρ 0.38) | 0.43 / -0.18 / -0.80 |
| 27 | MMDI | C 근사(대) | Per futuresname group: price momentum x volume dynamics x adjusted volatility. Formulas/windows NOT STATED. | `cumret("X", 10) * (vol("X") / ts_mean(vol("X"), 20)) * (ts_std(ret("X"), 20) / ts_mean(ts_std(ret("X"), 20), 60))` | momentum = 10-day return; volume dynamics = volume / 20-day mean; adjusted volatility = 20-day vol / its 60-day mean | not implemented before | PASS (결측 0.1%, 미래정보 PASS, 기존 최대 ρ 0.83) | -0.89 / -0.16 / -1.85 |
| 28 | MVO | C 근사(대) | Per futuresname group: price momentum x volume dynamics x volatility. Formulas/windows NOT STATED. | `cumret("X", 10) * (vol("X") / ts_mean(vol("X"), 20)) * ts_std(ret("X"), 20)` | momentum = 10-day return; volume dynamics = volume / 20-day mean; volatility = 20-day std | not implemented before | PASS (결측 0.1%, 미래정보 PASS, 기존 최대 ρ 0.81) | -0.92 / -0.04 / -1.59 |
| 29 | BAVO | B 근사(소) | Volume oscillator = short-term EMA of volume - long-term EMA of volume (spans NOT STATED). Normalized basis = basis / spot price. BAVO = volume oscillator x normalized basis. | `(ewm(vol("X"), 5) - ewm(vol("X"), 20)) * (basis("X") / spot("X"))` | EMA spans 5 / 20 (G7) | not implemented before | PASS (결측 0.0%, 미래정보 PASS, 기존 최대 ρ 0.12) | -1.72 / 0.75 / -3.82 |
| 30 | SRMI | C 근사(대) | Daily percentage changes of futures price and spot price; daily price change ratio; adjust by a volume-weighted ratio; apply an EMA (span NOT STATED) to the volume-weighted ratio to get SRMI. | `ewm(((cl("X") / lag(cl("X"), 1)) / (spot("X") / lag(spot("X"), 1))) * (vol("X") / ts_mean(vol("X"), 20)), 10)` | futures/spot daily change ratio = (1 + futures change)/(1 + spot change); volume weight = volume / 20-day mean; EMA span 10 | not implemented before | PASS (결측 0.0%, 미래정보 PASS, 기존 최대 ρ 0.79) | -0.21 / 0.20 / -1.48 |
| 31 | BMI | C 근사(대) | Per futuresname group: BMI = trend intensity x (volume acceleration + price acceleration). Formulas/windows NOT STATED. | `(abs(cumret("X", 20)) / ts_sum(abs(ret("X")), 20)) * (diff(diff(log(vol("X")), 1), 1) + diff(ret("X"), 1))` | trend intensity = 20-day efficiency ratio; volume acceleration = 2nd difference of log volume; price acceleration = 1-day change of the return | not implemented before | PASS (결측 1.8%, 미래정보 PASS, 기존 최대 ρ 0.47) | -0.42 / 0.42 / -6.10 |
| 32 | BMVI | B 근사(소) | Basis volatility, momentum score and average volume over a 20-day period (whether 20 days applies to all three is ambiguous in the text). Volume amplification = current volume / average volume. BMVI = basis volatility x momentum score x volume amplification. | `ts_std(basis("X"), 20) * cumret("X", 20) * (vol("X") / ts_mean(vol("X"), 20))` | 20 days for all three; momentum score = 20-day return | not implemented before | PASS (결측 0.1%, 미래정보 PASS, 기존 최대 ρ 0.84) | -0.33 / -0.01 / -1.18 |
| 33 | SFCD | B 근사(소) | Convergence Divergence Ratio (CDR) = basis / moving average of basis (window NOT STATED). Volume trend = percentage change in volume over 10 periods. SFCD = CDR x volume trend. | `(basis("X") / ts_mean(basis("X"), 20)) * (diff(vol("X"), 10) / lag(vol("X"), 10))` | basis moving-average window 20 | not implemented before | PASS (결측 2.6%, 미래정보 PASS, 기존 최대 ρ 0.15) | 0.12 / -0.55 / -7.26 |
| 34 | FPRTI | C 근사(대) | Daily Price Range (DPR) and Price Range Movement (PRM); average volume over a specified period (length NOT STATED) and a volume weighting; FPRTI = DPR x PRM x volume weighting. | `((hi("X") - lo("X")) / op("X")) * diff(((hi("X") - lo("X")) / op("X")), 1) * (vol("X") / ts_mean(vol("X"), 20))` | DPR = (high-low)/open (row 20 definition); PRM = 1-day change of DPR; volume weighting = volume / 20-day mean | not implemented before | PASS (결측 0.3%, 미래정보 PASS, 기존 최대 ρ 0.55) | -0.03 / 0.41 / -4.57 |
| 35 | AMEI | C 근사(대) | Per futuresname group: AMEI = efficiency ratio x normalized deviation from moving average / volatility adjustment. Formulas/windows NOT STATED. | `(abs(diff(cl("X"), 10)) / ts_sum(abs(diff(cl("X"), 1)), 10)) * ((cl("X") - ts_mean(cl("X"), 20)) / ts_mean(cl("X"), 20)) / ts_std(ret("X"), 20)` | efficiency ratio 10 (Kaufman); deviation from the 20-day MA as a fraction; volatility adjustment = 20-day std | not implemented before | PASS (결측 0.5%, 미래정보 PASS, 기존 최대 ρ 0.91) | -0.68 / 0.07 / -1.12 |
| 36 | FMS | C 근사(대) | Price momentum, volume intensity and volatility range; normalize each and average to form FMS. Formulas/windows NOT STATED. | `(zscore(cumret("X", 10), 60) + zscore(vol("X") / ts_mean(vol("X"), 20), 60) + zscore((hi("X") - lo("X")) / cl("X"), 60)) / 3` | momentum = 10-day return; volume intensity = volume / 20-day mean; volatility range = (high-low)/close; normalize each and average | not implemented before | PASS (결측 0.1%, 미래정보 PASS, 기존 최대 ρ 0.78) | -0.46 / -0.39 / -3.56 |
| 37 | DMP | D 재현 불가 | Compute high-low average, volume average, STVT and LSI (STVT and LSI are not defined in the row; LSI here is not stated to be row 21). DMP = STVT x LSI / basis. | 미구현 | STVT and the row's LSI are never defined (and LSI is not stated to be row 21) -> not reproducible | not implemented | NOT_IMPLEMENTED (core definition missing) | — |
| 38 | FCSR | A 명시 수식 | FCSR = close / spot price - 1. | `prem("X")` | close / spot - 1 exactly: prem() is computed in the panel as (close - spot) / spot with the raw close | Phase 1 NOT_REPRODUCIBLE (no spot then); KR_PAPER40_RECOVERY mislabelled it FORMULA_UNPUBLISHED | PASS (결측 0.0%, 미래정보 PASS, 기존 최대 ρ 0.58) | -13.75 / -1.44 / -6.39 |
| 39 | CMSI | C 근사(대) | Price momentum, Relative Strength Index (RSI) and sentiment score combined with specified weights (weights, RSI window and sentiment definition NOT STATED). | `(zscore(cumret("X", 10), 60) + zscore(100 - 100 / (1 + ts_mean(max2(ret("X"), 0), 14) / (ts_mean(abs(min2(ret("X"), 0)), 14) + 0.0000001)), 60) + zscore(prem("X"), 60)) / 3` | weights not stated -> equal; RSI 14; sentiment = futures premium (the paper uses the premium as sentiment in rows 1-2) | not implemented before | PASS (결측 0.2%, 미래정보 PASS, 기존 최대 ρ 0.77) | -5.26 / -0.71 / -2.91 |
| 40 | FLABT | C 근사(대) | EMA of basis (span NOT STATED); liquidity ratio from normalized volume and amount; adjusted basis trend (operation NOT STATED); normalize to get the FLABT score. | `zscore(zscore(ewm(basis("X"), 10), 60) * zscore(vol("X") / ts_mean(vol("X"), 20) + amt("X") / ts_mean(amt("X"), 20), 60), 60)` | EMA span 10; liquidity ratio = volume and amount relative to 20-day means; 'adjusted basis trend' = EMA basis x liquidity; outer Z | not implemented before | PASS (결측 1.5%, 미래정보 PASS, 기존 최대 ρ 0.20) | -1.62 / -0.64 / -5.57 |
