# PAPER_REPLICATION_COMPARISON: paper vs China replication vs Korea

Written 2026-11-30. The numbers come from [PAPER_REPLICATION_COMPARISON.csv](PAPER_REPLICATION_COMPARISON.csv),
the factor-level table [PAPER_FACTOR_ONE_TO_ONE.csv](PAPER_FACTOR_ONE_TO_ONE.csv), and CHINA_SINGLE/MULTI_FACTOR_RESULTS.csv.
China = CN-FULL (52 products / 104 series), F-AB group (26 factors). Korea = KRX panel, paper40-1.0 MULTI_AB (A + B), evaluation 2023-01 – 2026-11.

## 1. Comparison table (IS = paper IS 2018-01-02 – 2023-04-07)

| Item | Paper | China T1 (same close, diagnostic) | China T2 (next open) | China T2 after cost (C3 = fee + 0.5 tick) | Korea (E2 next open, gross) |
|---|---|---|---|---|---|
| Single-factor LS Sharpe median | 0.50 | 0.12 | −0.02 | — | −0.82 |
| Positive-Sharpe factors | 30/40 | 22/39 | 17/39 | — | — |
| Static LS Sharpe | 3.02 (net 2.40) | 0.27 (C1P −0.64) | 0.56 | −0.26 | 3.37 |
| Dynamic LS (refLS) Sharpe | 4.13 (net 3.52) | 0.24 | 1.03 | 0.07 | 3.36 |
| Static LO Sharpe | 2.26 | 0.59 | 0.79 | 0.42 | 1.85 |
| Dynamic LO (refLS) Sharpe | 2.77 | 0.63 | 1.06 | 0.65 | 1.93 |
| Static LS annual return (compound) | 81.1% | 2.9% | 7.5% | −4.9% | — |
| Static LS max drawdown | 16.2% | 27.2% | 27.6% | — | — |
| IC median (single) | 0.014 | −0.002 | −0.001 | — | — |
| IR median (single) | 0.070 | −0.007 | −0.009 | — | — |
| Turnover Σ\|ΔW\| / day (gross 2) | not stated (fee rule implies 1.0 of capital) | 2.08 | 2.39 | — | 3.25 |
| Break-even cost (bp per side) | — | 0.7 | 1.4 (dynamic 2.2) | — | about 8.5 (lowcost U0) |

OOS (paper OOS window 2023-05-04 – 2024-10-31):

| Item | Paper | China T1 strict / paper-method (diagnostic) | China T2 strict | China T2 C3 strict |
|---|---|---|---|---|
| Single-factor LS Sharpe median | 1.69 | −0.08 | −0.06 | — |
| Static LS Sharpe | 3.44 | 0.34 / **1.90** | −0.09 | −0.87 |
| Dynamic LS (refLS) Sharpe | 3.63 | 0.38 | −0.09 | −0.87 |
| Static LO Sharpe | 2.41 | 0.65 | 0.61 | 0.18 |

- In the paper-method OOS, the static polarity is decided from 2023-05 – 2023-12, which lies inside the evaluation window. There, T1 static LS comes out at 1.90, versus 0.34 when the polarity window strictly precedes the evaluation.
- **The paper's OOS static results contain this look-ahead in its sign selection.** The same structure in our replication lifts the Sharpe by about 1.6.

## 2. Factor level (default mapping, Table B1 row = factor number)

| Timing | Spearman with paper Table 2 Sharpe | Spearman with paper Table 1 IC | Median \|Sharpe\| | Factors with \|Sharpe\| > 4 | Sign match on the paper's 9 factors with \|SR\| > 4 |
|---|---|---|---|---|---|
| Paper Table 2 | — | — | 1.09 | 9 | — |
| **T0 (same day; leak check)** | **0.32** | **0.34** | **6.22** | 22 | **8/9** |
| T1 same close | −0.11 | −0.60 | 0.30 | 0 | 4/9 |
| T2 next open | −0.11 | −0.60 | 0.33 | 0 | 3/9 |
| T3 next close | 0.05 | −0.08 | 0.31 | 0 | — |

Representative factors (IS LS Sharpe):

| Row | Factor | Paper | China T0 | China T1 | China T2 |
|---|---|---|---|---|---|
| 1 | IMVSI | 5.92 | 9.74 | 0.13 | 0.18 |
| 7 | ABMI | −27.33 | −15.13 | 1.73 | 1.51 |
| 9 | FTVA | 7.92 | 12.59 | −0.48 | −0.33 |
| 17 | SVI | 8.23 | 8.11 | 0.49 | 0.52 |
| 18 | VASI | 4.66 | 5.53 | −0.17 | −0.22 |
| 22 | MMM | 8.86 | 12.44 | −1.08 | −1.21 |
| 28 | MVO | 4.93 | 13.40 | 0.09 | −0.02 |
| 34 | FPRTI | −18.03 | 0.92 | −0.66 | −0.57 |
| 38 | FCSR | 3.81 | 5.06 | −0.85 | −0.94 |

- Factor 34 is flagged for the numbering conflict (Sec. 6.3 calls it FMAT; row 25 FMAT has T0 15.3). Rows 4/7/25/34 are numbering-conflict rows, so read them with care.
- The paper's ABMI (row 7) −27.3 and our T0 −15.1 point the same way. ABMI includes the D basis change and the 5-day return, which mechanically move with the D return.

## 3. Where the gap comes from (detail in FAILURE_CAUSE_ANALYSIS.md)

| Source of difference | Evidence | Size |
|---|---|---|
| Possible same-day pairing (look-ahead) in the paper's backtest | The paper's extreme values match T0 in 8/9 signs; T0 Spearman 0.32 vs T1 −0.11 | Largest (median \|SR\| 6.2 vs 0.3) |
| Paper OOS static sign window overlapping evaluation | Same structure in China: 1.90 vs strict 0.34 | about +1.6 Sharpe |
| Cost rule (5bp/day flat) | Under T1, C1P drops 0.27 → −0.64 | The paper's net results are only 0.6 below gross, because gross was very high |
| Data differences (DCE missing before 2018, spot from 2013, traded value missing) | Our CN-NODCE / CN-MAIN / CN-COMMON give similar conclusions (T1 IS 0.04–0.69) | Small (cannot explain a paper-scale Sharpe) |
| Formula assumptions (B/C classes) | Class A only (F-A, 3 exact formulas) also T1 IS 0.49 / T2 0.71 | No difference from F-AB |

## 4. IPCA-5

See CHINA_IPCA_REPORT.md.
