# Paper-based Research Track 보고서 (원 논문 방식 Cross-sectional)

생성: 2026-11-29T03:11:32+09:00 · 실행 2026-11-29T02:48:35+09:00

- Universe: 37개 대표 상품, split {"train": {"first": "2026-07-02", "last": "2026-09-14", "n": 53}, "validation": {"first": "2026-09-16", "last": "2026-10-21", "n": 26}, "oos": {"first": "2026-10-23", "last": "2026-11-27", "n": 26}}
- B1 (Table B1 40개) 상태: {'NOT_REPRODUCIBLE': 23, 'REPRODUCED_ASSUMED': 8, 'VARIANT': 7, 'REPRODUCED': 2}
- LLM (B2 schema-only) 비용: {"B2_daily_cost_usd": 0.3155, "B2_intraday_cost_usd": 0.2256, "B2_calls": [{"call_id": "7ee4373012d14b0f", "cost_usd": 0.133}, {"call_id": "8ee677890a6b4faa", "cost_usd": 0.1825}], "B2i_calls": [{"call_id": "394a6f5211e9463c", "cost_usd": 0.1137}, {"call_id": "775c508913484bbd", "cost_usd": 0.1119}]

## 구현 가정 (원문 미명시)

- equal weight inside the long and the short leg (paper does not state the weighting)
- k = max(1, floor(0.1 * n_eligible)); with ~37 products this is 3 long and 3 short
- eligible at t = product has a finite factor score at t (decided with information at t only)
- composite = average of polarity-signed cross-sectional z-scores; z-scores clipped to [-3, 3]
- polarity 0 (no information yet) excludes the factor from the dynamic composite on that date
- costs = turnover x (commission + (half spread + slippage) ticks x tick value) / contract notional
- a missing forward return (roll day or no bar) contributes 0 return but the position is still counted
- daily session = KST time minus 7 hours (CME/Eurex sessions map to one date); sessions with < 12 five-minute bars dropped
- amount = sum over bars of volume x close x multiplier x USD rate (NH overseas daily has no amount)
- where the paper says 'normalize' we use a 60-day time-series z-score; cross-sectional z-scores are used to combine factors
- static polarity = sign of the factor's mean net long-short return on the training split
- dynamic polarity = sign of cumulative realised net return up to the last fully known period (2 sessions back for open-to-open, 1 for close-to-close)
- intraday book: decisions every 30 minutes 15:00-17:00 KST, hold 30 minutes, fixed (no tuning)

## Daily · 다음 세션 시가 체결 (주 결과)

### 단일 팩터 (Long-short, 기본 비용, 연환산)

| Factor | Arm | State | Val ann | Val SR | OOS ann | OOS SR | LO OOS ann | OOS stressed ann |
|---|---|---|---|---|---|---|---|---|
| B0-MOM20 | B0 | VALID | -0.23 | -0.86 | -0.42 | -1.28 | -1.07 | -0.46 |
| B0-MOM5 | B0 | VALID | -1.47 | -6.16 | 1.31 | 3.45 | -0.43 | 1.24 |
| B0-STREV | B0 | VALID | 0.89 | 3.80 | 1.86 | 4.39 | 0.44 | 1.72 |
| B0-LOWVOL | B0 | VALID | 0.58 | 2.92 | 1.65 | 6.21 | 0.04 | 1.64 |
| B0-VOLTREND | B0 | VALID | 0.28 | 1.90 | 0.06 | 0.35 | -0.55 | 0.01 |
| B0-RANGE | B0 | VALID | 0.38 | 1.56 | -1.91 | -6.74 | -1.91 | -1.92 |
| B1-01-IMVSI | B1 | FORMULA_INVALID | | | | | | 81% missing on training dates |
| B1-02-ALOWS | B1 | FORMULA_INVALID | | | | | | 78% missing on training dates |
| B1-03-CMDI | B1 | REPRODUCED | -0.27 | -1.66 | -0.47 | -1.43 | -0.61 | -0.48 |
| B1-04-FSI | B1 | NOT_REPRODUCIBLE | | | | | | needs basis and premium; component formulas not stated |
| B1-05-AATI | B1 | REPRODUCED_ASSUMED | -0.00 | -0.02 | -0.46 | -2.35 | -0.47 | -0.54 |
| B1-06-MRSI | B1 | REPRODUCED_ASSUMED | -0.50 | -3.34 | -0.44 | -1.93 | -0.86 | -0.54 |
| B1-07-ABMI | B1 | NOT_REPRODUCIBLE | | | | | | basis movement is the core input |
| B1-08-FPS | B1 | FORMULA_INVALID | | | | | | 74% missing on training dates |
| B1-09-FTVA | B1 | FORMULA_INVALID | | | | | | 74% missing on training dates |
| B1-10-MMLI | B1 | FORMULA_INVALID | | | | | | 75% missing on training dates |
| B1-11-FPDI | B1 | FORMULA_INVALID | | | | | | 71% missing on training dates |
| B1-12-FMSI | B1 | VARIANT | -0.29 | -2.02 | 0.57 | 1.81 | -0.51 | 0.51 |
| B1-13-LPAI | B1 | REPRODUCED | 0.62 | 4.17 | 0.59 | 2.18 | -0.49 | 0.47 |
| B1-14-FPMI | B1 | FORMULA_INVALID | | | | | | 78% missing on training dates |
| B1-15-FBVI | B1 | NOT_REPRODUCIBLE | | | | | | basis volatility is the core input |
| B1-16-FVMDI | B1 | NOT_REPRODUCIBLE | | | | | | two of four multiplicative terms need basis/premium; product undefined without t |
| B1-17-SVI | B1 | REPRODUCED_ASSUMED | -0.31 | -4.04 | -0.16 | -1.52 | -0.08 | -0.21 |
| B1-18-VASI | B1 | REPRODUCED_ASSUMED | 0.14 | 0.71 | 1.26 | 5.35 | -0.10 | 1.18 |
| B1-19-FMSO | B1 | NOT_REPRODUCIBLE | | | | | | spot/premium ratio is the core input |
| B1-20-FIG | B1 | FORMULA_INVALID | | | | | | 83% missing on training dates |
| B1-21-LSI | B1 | FORMULA_INVALID | | | | | | 78% missing on training dates |
| B1-22-MMM | B1 | FORMULA_INVALID | | | | | | 74% missing on training dates |
| B1-23-PSVCI | B1 | NOT_REPRODUCIBLE | | | | | | component formulas not stated |
| B1-24-BVI | B1 | NOT_REPRODUCIBLE | | | | | | basis-based; formulas not stated |
| B1-25-FMAT | B1 | NOT_REPRODUCIBLE | | | | | | basis component; formulas not stated |
| B1-26-BVS | B1 | NOT_REPRODUCIBLE | | | | | | basis and premium only |
| B1-27-MMDI | B1 | NOT_REPRODUCIBLE | | | | | | component formulas not stated |
| B1-28-MVO | B1 | NOT_REPRODUCIBLE | | | | | | component formulas not stated |
| B1-29-BAVO | B1 | NOT_REPRODUCIBLE | | | | | | normalised basis is a multiplicative term |
| B1-30-SRMI | B1 | NOT_REPRODUCIBLE | | | | | | needs spot price changes |
| B1-31-BMI | B1 | NOT_REPRODUCIBLE | | | | | | component formulas not stated |
| B1-32-BMVI | B1 | NOT_REPRODUCIBLE | | | | | | basis volatility is a multiplicative term |
| B1-33-SFCD | B1 | NOT_REPRODUCIBLE | | | | | | basis convergence ratio is a multiplicative term |
| B1-34-FPRTI | B1 | NOT_REPRODUCIBLE | | | | | | price-range movement and volume weighting not defined |
| B1-35-AMEI | B1 | NOT_REPRODUCIBLE | | | | | | component formulas not stated |
| B1-36-FMS | B1 | NOT_REPRODUCIBLE | | | | | | component formulas not stated |
| B1-37-DMP | B1 | NOT_REPRODUCIBLE | | | | | | STVT/LSI undefined and basis in denominator |
| B1-38-FCSR | B1 | NOT_REPRODUCIBLE | | | | | | close/spot - 1 needs spot price |
| B1-39-CMSI | B1 | NOT_REPRODUCIBLE | | | | | | weights, RSI window and sentiment not stated |
| B1-40-FLABT | B1 | NOT_REPRODUCIBLE | | | | | | basis EMA is the core input |
| B2-F01 | B2 | VALID | -0.80 | -3.28 | 0.17 | 0.62 | -0.80 | 0.14 |
| B2-F02 | B2 | VALID | -0.31 | -1.83 | 1.28 | 4.76 | 0.16 | 1.25 |
| B2-F03 | B2 | VALID | -0.61 | -3.80 | -0.17 | -0.98 | -0.26 | -0.24 |
| B2-F04 | B2 | FORMULA_INVALID | | | | | | 70% missing on training dates |
| B2-F05 | B2 | VALID | 0.25 | 1.10 | 0.19 | 0.48 | -1.23 | 0.15 |
| B2-F06 | B2 | VALID | -0.19 | -1.40 | 1.31 | 6.38 | 0.22 | 1.28 |
| B2-F07 | B2 | VALID | -0.34 | -2.49 | -1.08 | -4.44 | -1.14 | -1.11 |
| B2-F08 | B2 | FORMULA_INVALID | | | | | | 100% missing on training dates |
| B2-F09 | B2 | VALID | -0.14 | -0.53 | 0.01 | 0.02 | -0.77 | -0.02 |
| B2-F10 | B2 | VALID | 0.23 | 1.19 | 0.09 | 0.53 | -0.12 | 0.01 |
| B2-F11 | B2 | VALID | -0.24 | -1.40 | -0.58 | -3.62 | -0.51 | -0.59 |
| B2-F12 | B2 | FORMULA_INVALID | | | | | | 73% missing on training dates |
| B2-F13 | B2 | VALID | 0.15 | 0.90 | 0.29 | 0.90 | -0.59 | 0.23 |
| B2-F14 | B2 | VALID | 0.14 | 0.78 | 0.41 | 1.61 | -0.22 | 0.38 |
| B2-F15 | B2 | FORMULA_INVALID | | | | | | 84% missing on training dates |
| B2-F16 | B2 | FORMULA_INVALID | | | | | | 70% missing on training dates |
| B2-F17 | B2 | VALID | 0.06 | 0.66 | 0.19 | 0.70 | -0.63 | 0.15 |
| B2-F18 | B2 | FORMULA_INVALID | | | | | | 100% missing on training dates |
| B2-F19 | B2 | FORMULA_INVALID | | | | | | 72% missing on training dates |
| B2-F20 | B2 | VALID | 0.84 | 4.59 | -0.43 | -1.13 | -1.29 | -0.46 |

### 다중 팩터 (OOS 연환산 수익률 / Sharpe, 기본 비용)

| Arm | static LS | dynamic(LS) LS | dynamic(LO) LS | static LO | dynamic(LS) LO | dynamic(LO) LO |
|---|---|---|---|---|---|---|
| B0 | -0.06 / -0.26 | -0.36 / -1.16 | -0.19 / -0.69 | -0.24 / -1.03 | -0.51 / -1.61 | -0.07 / -0.29 |
| B1 | -0.20 / -0.98 | 0.20 / 0.95 | 0.51 / 2.70 | -0.60 / -3.85 | -0.20 / -2.22 | -0.20 / -1.84 |
| B2 | -1.00 / -3.29 | -1.28 / -4.75 | 0.34 / 0.78 | -1.28 / -4.62 | -1.29 / -5.93 | -0.71 / -2.92 |
| B1+B2 | -0.77 / -2.23 | -1.30 / -5.48 | 0.38 / 1.02 | -1.44 / -4.98 | -1.30 / -6.16 | -0.67 / -3.20 |

### IPCA (학습 구간 적합, 특성 = B0 6개 + 상수)

- IPCA-1: ok=True train total R² 0.200
- IPCA-2: ok=True train total R² 0.323
- IPCA-3: ok=True train total R² 0.405
- IPCA-4: ok=True train total R² 0.447
- IPCA-5: ok=True train total R² 0.472

| Portfolio | Alpha (연환산) | HAC t | n |
|---|---|---|---|
| B0:static_ls_base:validation | 0.07 | 0.25 | 26 |
| B0:static_ls_base:oos | 1.24 | 2.01 | 24 |
| B0:dynamic_ls_ls_base:validation | 0.55 | 1.54 | 26 |
| B0:dynamic_ls_ls_base:oos | 0.83 | 1.84 | 24 |
| B0:dynamic_lo_ls_base:validation | -0.10 | -0.40 | 26 |
| B0:dynamic_lo_ls_base:oos | 0.43 | 0.70 | 24 |
| B1:static_ls_base:validation | -0.39 | -0.87 | 26 |
| B1:static_ls_base:oos | -0.11 | -0.22 | 24 |
| B1:dynamic_ls_ls_base:validation | -0.11 | -0.23 | 26 |
| B1:dynamic_ls_ls_base:oos | -1.30 | -4.22 | 24 |
| B1:dynamic_lo_ls_base:validation | 0.00 | 0.01 | 26 |
| B1:dynamic_lo_ls_base:oos | -0.92 | -2.71 | 24 |
| B2:static_ls_base:validation | 0.13 | 0.38 | 26 |
| B2:static_ls_base:oos | 0.90 | 1.75 | 24 |
| B2:dynamic_ls_ls_base:validation | 0.11 | 0.39 | 26 |
| B2:dynamic_ls_ls_base:oos | 0.24 | 0.40 | 24 |
| B2:dynamic_lo_ls_base:validation | 0.16 | 0.35 | 26 |
| B2:dynamic_lo_ls_base:oos | 0.06 | 0.09 | 24 |
| B1+B2:static_ls_base:validation | 0.56 | 1.39 | 26 |
| B1+B2:static_ls_base:oos | 0.47 | 0.84 | 24 |
| B1+B2:dynamic_ls_ls_base:validation | 0.19 | 0.39 | 26 |
| B1+B2:dynamic_ls_ls_base:oos | 0.08 | 0.18 | 24 |
| B1+B2:dynamic_lo_ls_base:validation | -0.14 | -0.52 | 26 |
| B1+B2:dynamic_lo_ls_base:oos | -0.23 | -0.26 | 24 |

### 정수 계약 실행 가능성 (static LS 최근 포지션)

- B0 @ $100,000: 계약 {}, 가중치 오차 100.0%, 증거금 $0, 0계약 반올림 ['6J', 'CL', 'DX', 'SI', 'SNK', 'SR3']
- B0 @ $1,000,000: 계약 {'6J': -4, 'CL': 4, 'DX': -3, 'SI': 2, 'SNK': 2, 'SR3': -1}, 가중치 오차 13.7%, 증거금 $123,858, 0계약 반올림 []
- B1 @ $100,000: 계약 {'MNQ': -1, 'ZM': 1, 'ZS': 1}, 가중치 오차 75.3%, 증거금 $8,837, 0계약 반올림 ['6C', 'HCUS', 'SNK']
- B1 @ $1,000,000: 계약 {'6C': 5, 'HCUS': -3, 'MNQ': -6, 'SNK': -2, 'ZM': 9, 'ZS': 5}, 가중치 오차 6.7%, 증거금 $96,672, 0계약 반올림 []
- B2 @ $100,000: 계약 {'ZL': 1, 'ZM': -1}, 가중치 오차 68.7%, 증거금 $4,015, 0계약 반올림 ['FGBL', 'FGBX', 'HG', 'HO']
- B2 @ $1,000,000: 계약 {'FGBL': -2, 'FGBX': -3, 'HG': 2, 'HO': 2, 'ZL': 10, 'ZM': -9}, 가중치 오차 9.1%, 증거금 $107,836, 0계약 반올림 []
- B1+B2 @ $100,000: 계약 {'NG': -1, 'ZL': 1, 'ZM': -1}, 가중치 오차 53.0%, 증거금 $7,334, 0계약 반올림 ['FGBX', 'HG', 'RB']
- B1+B2 @ $1,000,000: 계약 {'FGBX': -3, 'HG': 2, 'NG': -9, 'RB': 3, 'ZL': 10, 'ZM': -9}, 가중치 오차 6.9%, 증거금 $132,722, 0계약 반올림 []

## Daily · 종가 체결 (논문식, 낙관적)

### 단일 팩터 (Long-short, 기본 비용, 연환산)

| Factor | Arm | State | Val ann | Val SR | OOS ann | OOS SR | LO OOS ann | OOS stressed ann |
|---|---|---|---|---|---|---|---|---|
| B0-MOM20 | B0 | VALID | -0.26 | -0.93 | -0.78 | -2.33 | -1.11 | -0.82 |
| B0-MOM5 | B0 | VALID | -1.57 | -6.85 | 0.89 | 2.14 | -0.55 | 0.82 |
| B0-STREV | B0 | VALID | 0.75 | 3.13 | 1.97 | 4.19 | 0.68 | 1.83 |
| B0-LOWVOL | B0 | VALID | 0.62 | 3.31 | 1.58 | 6.31 | 0.04 | 1.57 |
| B0-VOLTREND | B0 | VALID | 0.27 | 1.79 | -0.05 | -0.27 | -0.48 | -0.10 |
| B0-RANGE | B0 | VALID | 0.39 | 1.77 | -1.75 | -6.27 | -1.75 | -1.76 |
| B1-01-IMVSI | B1 | FORMULA_INVALID | | | | | | 81% missing on training dates |
| B1-02-ALOWS | B1 | FORMULA_INVALID | | | | | | 78% missing on training dates |
| B1-03-CMDI | B1 | REPRODUCED | -0.23 | -1.41 | -0.41 | -1.14 | -0.56 | -0.42 |
| B1-04-FSI | B1 | NOT_REPRODUCIBLE | | | | | | needs basis and premium; component formulas not stated |
| B1-05-AATI | B1 | REPRODUCED_ASSUMED | 0.14 | 0.90 | -0.42 | -2.29 | -0.47 | -0.51 |
| B1-06-MRSI | B1 | REPRODUCED_ASSUMED | -0.57 | -4.04 | -0.38 | -1.47 | -0.88 | -0.48 |
| B1-07-ABMI | B1 | NOT_REPRODUCIBLE | | | | | | basis movement is the core input |
| B1-08-FPS | B1 | FORMULA_INVALID | | | | | | 74% missing on training dates |
| B1-09-FTVA | B1 | FORMULA_INVALID | | | | | | 74% missing on training dates |
| B1-10-MMLI | B1 | FORMULA_INVALID | | | | | | 75% missing on training dates |
| B1-11-FPDI | B1 | FORMULA_INVALID | | | | | | 71% missing on training dates |
| B1-12-FMSI | B1 | VARIANT | -0.36 | -2.48 | 0.36 | 0.98 | -0.59 | 0.30 |
| B1-13-LPAI | B1 | REPRODUCED | 0.54 | 3.67 | 0.82 | 2.82 | -0.33 | 0.70 |
| B1-14-FPMI | B1 | FORMULA_INVALID | | | | | | 78% missing on training dates |
| B1-15-FBVI | B1 | NOT_REPRODUCIBLE | | | | | | basis volatility is the core input |
| B1-16-FVMDI | B1 | NOT_REPRODUCIBLE | | | | | | two of four multiplicative terms need basis/premium; product undefined without t |
| B1-17-SVI | B1 | REPRODUCED_ASSUMED | -0.32 | -4.02 | -0.17 | -1.33 | -0.08 | -0.23 |
| B1-18-VASI | B1 | REPRODUCED_ASSUMED | 0.04 | 0.22 | 1.40 | 6.07 | 0.05 | 1.33 |
| B1-19-FMSO | B1 | NOT_REPRODUCIBLE | | | | | | spot/premium ratio is the core input |
| B1-20-FIG | B1 | FORMULA_INVALID | | | | | | 83% missing on training dates |
| B1-21-LSI | B1 | FORMULA_INVALID | | | | | | 78% missing on training dates |
| B1-22-MMM | B1 | FORMULA_INVALID | | | | | | 74% missing on training dates |
| B1-23-PSVCI | B1 | NOT_REPRODUCIBLE | | | | | | component formulas not stated |
| B1-24-BVI | B1 | NOT_REPRODUCIBLE | | | | | | basis-based; formulas not stated |
| B1-25-FMAT | B1 | NOT_REPRODUCIBLE | | | | | | basis component; formulas not stated |
| B1-26-BVS | B1 | NOT_REPRODUCIBLE | | | | | | basis and premium only |
| B1-27-MMDI | B1 | NOT_REPRODUCIBLE | | | | | | component formulas not stated |
| B1-28-MVO | B1 | NOT_REPRODUCIBLE | | | | | | component formulas not stated |
| B1-29-BAVO | B1 | NOT_REPRODUCIBLE | | | | | | normalised basis is a multiplicative term |
| B1-30-SRMI | B1 | NOT_REPRODUCIBLE | | | | | | needs spot price changes |
| B1-31-BMI | B1 | NOT_REPRODUCIBLE | | | | | | component formulas not stated |
| B1-32-BMVI | B1 | NOT_REPRODUCIBLE | | | | | | basis volatility is a multiplicative term |
| B1-33-SFCD | B1 | NOT_REPRODUCIBLE | | | | | | basis convergence ratio is a multiplicative term |
| B1-34-FPRTI | B1 | NOT_REPRODUCIBLE | | | | | | price-range movement and volume weighting not defined |
| B1-35-AMEI | B1 | NOT_REPRODUCIBLE | | | | | | component formulas not stated |
| B1-36-FMS | B1 | NOT_REPRODUCIBLE | | | | | | component formulas not stated |
| B1-37-DMP | B1 | NOT_REPRODUCIBLE | | | | | | STVT/LSI undefined and basis in denominator |
| B1-38-FCSR | B1 | NOT_REPRODUCIBLE | | | | | | close/spot - 1 needs spot price |
| B1-39-CMSI | B1 | NOT_REPRODUCIBLE | | | | | | weights, RSI window and sentiment not stated |
| B1-40-FLABT | B1 | NOT_REPRODUCIBLE | | | | | | basis EMA is the core input |
| B2-F01 | B2 | VALID | -0.75 | -3.66 | 0.23 | 0.75 | -0.53 | 0.20 |
| B2-F02 | B2 | VALID | -0.32 | -1.87 | 1.33 | 4.43 | 0.17 | 1.30 |
| B2-F03 | B2 | VALID | -0.48 | -3.33 | -0.60 | -2.85 | -0.38 | -0.67 |
| B2-F04 | B2 | FORMULA_INVALID | | | | | | 70% missing on training dates |
| B2-F05 | B2 | VALID | 0.23 | 1.06 | -0.24 | -0.55 | -1.41 | -0.29 |
| B2-F06 | B2 | VALID | -0.17 | -1.23 | 1.20 | 6.00 | 0.19 | 1.17 |
| B2-F07 | B2 | VALID | -0.32 | -2.32 | -1.07 | -4.32 | -1.09 | -1.10 |
| B2-F08 | B2 | FORMULA_INVALID | | | | | | 100% missing on training dates |
| B2-F09 | B2 | VALID | -0.10 | -0.39 | -0.28 | -0.78 | -0.80 | -0.31 |
| B2-F10 | B2 | VALID | 0.19 | 1.01 | 0.22 | 1.06 | 0.09 | 0.15 |
| B2-F11 | B2 | VALID | -0.16 | -0.96 | -0.59 | -2.95 | -0.59 | -0.61 |
| B2-F12 | B2 | FORMULA_INVALID | | | | | | 73% missing on training dates |
| B2-F13 | B2 | VALID | 0.12 | 0.84 | 0.10 | 0.28 | -0.66 | 0.04 |
| B2-F14 | B2 | VALID | 0.17 | 0.95 | 0.16 | 0.64 | -0.22 | 0.12 |
| B2-F15 | B2 | FORMULA_INVALID | | | | | | 84% missing on training dates |
| B2-F16 | B2 | FORMULA_INVALID | | | | | | 70% missing on training dates |
| B2-F17 | B2 | VALID | 0.12 | 1.22 | -0.03 | -0.12 | -0.67 | -0.08 |
| B2-F18 | B2 | FORMULA_INVALID | | | | | | 100% missing on training dates |
| B2-F19 | B2 | FORMULA_INVALID | | | | | | 72% missing on training dates |
| B2-F20 | B2 | VALID | 0.71 | 4.43 | -0.00 | -0.00 | -0.90 | -0.03 |

### 다중 팩터 (OOS 연환산 수익률 / Sharpe, 기본 비용)

| Arm | static LS | dynamic(LS) LS | dynamic(LO) LS | static LO | dynamic(LS) LO | dynamic(LO) LO |
|---|---|---|---|---|---|---|
| B0 | -0.07 / -0.25 | -0.48 / -1.51 | -0.27 / -0.96 | 0.03 / 0.12 | -0.42 / -1.29 | -0.31 / -1.18 |
| B1 | -0.08 / -0.35 | -0.24 / -0.89 | -0.04 / -0.19 | -0.51 / -3.10 | -0.31 / -2.83 | -0.29 / -2.12 |
| B2 | -0.69 / -2.10 | -0.80 / -2.41 | -0.72 / -2.68 | -1.10 / -3.77 | -1.31 / -4.73 | -1.02 / -4.72 |
| B1+B2 | -0.99 / -2.80 | -1.31 / -4.79 | -0.86 / -3.49 | -1.05 / -3.57 | -1.26 / -5.11 | -1.24 / -6.33 |

## Intraday · 30분 리밸런스

### 단일 팩터 (Long-short, 기본 비용, 연환산)

| Factor | Arm | State | Val ann | Val SR | OOS ann | OOS SR | LO OOS ann | OOS stressed ann |
|---|---|---|---|---|---|---|---|---|
| B0i-MOM12 | B0i | VALID | -0.22 | -1.99 | -0.45 | -4.11 | -0.25 | -0.92 |
| B0i-MOM48 | B0i | VALID | -0.01 | -0.05 | 0.20 | 1.86 | 0.11 | -0.10 |
| B0i-REV3 | B0i | VALID | -0.97 | -9.47 | -0.77 | -6.88 | -0.40 | -1.36 |
| B0i-LOWVOL | B0i | VALID | -0.31 | -2.64 | 0.06 | 0.59 | -0.01 | 0.02 |
| B0i-VOLTREND | B0i | VALID | -0.52 | -8.82 | -0.71 | -14.21 | -0.15 | -1.12 |
| B0i-RANGE | B0i | VALID | 0.11 | 1.24 | -0.33 | -4.00 | -0.31 | -0.44 |
| B2i-F01 | B2i | VALID | -0.33 | -5.60 | -0.50 | -11.42 | -0.24 | -0.96 |
| B2i-F02 | B2i | VALID | -0.37 | -5.99 | -0.09 | -1.61 | -0.16 | -0.37 |
| B2i-F03 | B2i | VALID | -0.37 | -6.96 | -0.26 | -5.21 | -0.20 | -0.71 |
| B2i-F04 | B2i | VALID | -0.21 | -2.86 | -0.05 | -0.83 | -0.01 | -0.39 |
| B2i-F05 | B2i | VALID | -0.26 | -3.94 | -0.13 | -1.72 | -0.04 | -0.21 |
| B2i-F06 | B2i | VALID | -0.64 | -7.82 | -0.37 | -4.74 | -0.40 | -0.69 |
| B2i-F07 | B2i | VALID | -0.65 | -6.72 | -0.87 | -8.59 | -0.44 | -1.13 |
| B2i-F08 | B2i | VALID | -0.69 | -8.16 | -0.51 | -6.60 | -0.41 | -0.82 |
| B2i-F09 | B2i | VALID | -0.80 | -13.66 | -0.54 | -9.66 | -0.21 | -1.09 |
| B2i-F10 | B2i | VALID | -0.23 | -4.08 | -0.39 | -5.93 | -0.27 | -0.74 |
| B2i-F11 | B2i | VALID | -0.20 | -3.55 | -0.37 | -6.49 | -0.09 | -0.70 |
| B2i-F12 | B2i | VALID | -0.14 | -2.55 | -0.54 | -9.44 | -0.29 | -0.80 |
| B2i-F13 | B2i | VALID | -0.48 | -6.94 | -0.45 | -5.65 | -0.29 | -0.88 |
| B2i-F14 | B2i | VALID | -0.71 | -12.10 | -0.74 | -14.81 | -0.34 | -1.23 |
| B2i-F15 | B2i | VALID | -0.57 | -10.88 | -0.74 | -16.42 | -0.36 | -1.22 |
| B2i-F16 | B2i | VALID | -0.65 | -8.54 | -0.32 | -3.99 | -0.06 | -0.70 |
| B2i-F17 | B2i | VALID | -0.51 | -7.32 | -0.31 | -4.82 | -0.23 | -0.66 |
| B2i-F18 | B2i | VALID | -0.29 | -4.03 | -0.29 | -5.01 | -0.09 | -0.64 |
| B2i-F19 | B2i | VALID | -0.14 | -1.22 | -0.54 | -5.31 | -0.20 | -1.04 |
| B2i-F20 | B2i | VALID | -0.67 | -13.85 | -0.62 | -12.91 | -0.41 | -0.99 |

### 다중 팩터 (OOS 연환산 수익률 / Sharpe, 기본 비용)

| Arm | static LS | dynamic(LS) LS | dynamic(LO) LS | static LO | dynamic(LS) LO | dynamic(LO) LO |
|---|---|---|---|---|---|---|
| B0i | -0.75 / -7.71 | -0.83 / -9.07 | -0.80 / -10.25 | -0.67 / -7.32 | -0.59 / -7.95 | -0.65 / -8.44 |
| B2i | -0.69 / -10.31 | -0.89 / -13.12 | -0.69 / -10.31 | -0.37 / -6.54 | -0.48 / -8.21 | -0.37 / -6.54 |

## 선택 편향 (단일 팩터 중 검증 Sharpe 최고, DSR)

- B0: B0-STREV 일별 SR 0.239 vs SR0 0.298 (시도 6) → DSR 0.384
- B1: B1-13-LPAI 일별 SR 0.263 vs SR0 0.244 (시도 7) → DSR 0.537
- B2: B2-F20 일별 SR 0.289 vs SR0 0.244 (시도 13) → DSR 0.590
- B0i: B0i-RANGE 일별 SR 0.035 vs SR0 0.165 (시도 6) → DSR 0.069
- B2i: B2i-F19 일별 SR -0.034 vs SR0 0.194 (시도 20) → DSR 0.005
