# CHINA_REPLICATION_VERDICT

Written 2026-11-30. Pre-registration: `cn-replication-1.0` (configs/china_replication.json, sha256 `0b77420c…`, commit `72d09fc`, frozen before any China performance was computed).
Factors: the frozen `paper40-1.0` definitions (sha256 `f36e78b9…`), with no formula change. No new LLM calls, no NH orders (REAL or DEMO), no paid data.

## Verdict: **REPLICATION NOT SUPPORTED** (data was sufficient → not DATA LIMITED)

| Gate | Criterion (frozen) | Result | Verdict |
|---|---|---|---|
| R1 data | ≥ 80% of products cover ≥ 80% of IS days (and ≥ 90% of OOS days) after listing | 52/52 products, 104/104 series | **PASS** |
| R2 implementation | ≥ 30 factors computable; synthetic recovery; placebo; no future data | 39/39 computable; planted signal Sharpe 28.3 / inverse −28.2 / random −0.05; future-data perturbation test 0 violations across 39 factors × 4 series | **PASS** |
| R3 direction | T1/C0, paper IS: Spearman of our 39 single-factor Sharpes vs the paper's Table 2 > 0 with p < 0.05, AND both primary portfolios Sharpe > 0, t > 2 in IS, plus Sharpe > 0 in STRICT_OOS | Spearman **−0.11** (p = 0.74). static LS Sharpe **0.27** (t 0.60), dynamic LS refLS **0.24** (t 0.53) | **FAIL** |
| E1 timing | T2/C0: a primary portfolio with t > 2.24 in IS, positive in STRICT_OOS and POST | static 0.56 (t 1.24) / −0.09 / −0.40; dynamic 1.03 (t 2.37) / −0.09 / −0.53 | **FAIL** |
| E2 paper cost | T2/C1a (2.5bp one-way) > 0 in all three windows | static −0.45 / −1.10 / −1.29; dynamic −0.14 / −1.10 / −1.47 | **FAIL** |
| E3 robustness | CN-LIQ, top-1% days removed, leave one asset class out, ≤ 60% from one class | dynamic: CN-LIQ 0.01, top-1% removed −0.18, worst class left out −0.62 | **FAIL** |
| E4 realistic | T2/C3 STRICT_OOS + POST > 0 | static −1.03, dynamic −1.13 | **FAIL** |

→ Under the frozen rule, **Stage 2 (US transfer backtests) is not run.** Only US data feasibility and the product mapping were prepared (US_DATA_FEASIBILITY.md, CHINA_US_PRODUCT_MAPPING.csv).

### Change to the verdict-mapping code (disclosed)

- The verdict-mapping function in gates.py was first written before any results. Its first draft would call the outcome "DIAGNOSTIC REPLICATION ONLY" whenever both T1 primary Sharpes were merely positive (0.27 and 0.24).
- In the brief, DIAGNOSTIC means the diagnostic (same-close) execution **does replicate** and the performance only disappears at a tradable time. So after the first run the rule was tightened to "Gate R passes and Gate E fails" (direction: stricter). The gate criteria themselves (configs) were not changed.

## Main numbers (F-AB = A + B, 26 factors, CN-FULL; comparison table in PAPER_REPLICATION_COMPARISON.md)

| Item | Paper | China T1 (same close) | China T2 (next open) | China T2 + 0.5 tick |
|---|---|---|---|---|
| Static LS Sharpe, IS | 3.02 | 0.27 | 0.56 | −0.26 |
| Dynamic LS (refLS) Sharpe, IS | 4.13 | 0.24 | 1.03 | 0.07 |
| Static LS Sharpe, OOS (paper method / strict) | 3.44 | 1.90 (diagnostic, sign window overlaps) / 0.34 (strict) | 0.62 / −0.09 | −0.87 (strict) |
| Static LS annual return, IS | 81.1% | 2.9% | 7.5% | −4.9% |
| Single-factor LS Sharpe median, IS | 0.50 | 0.12 | −0.02 | — |
| Single factors with \|t\| > 2, IS (BH 5%) | — | 5 (1) | 5 (1) | — |
| Daily turnover Σ\|ΔW\| (gross 2) | not stated | 2.08 | 2.39 | — |
| Break-even cost (bp per side) | — | 0.7 | 1.4 (dynamic 2.2) | China median C4 = 3.5bp |

## Key interpretation

1. **The paper's extreme single-factor Sharpes look like the relation between a factor and the same day's return (T0).**
   - Among the 9 factors where the paper's IS |Sharpe| > 4, the sign matches our T0 result in **8/9** (T1 4/9, T2 3/9). Our T0 median |Sharpe| on those factors is 9.7.
   - Factor examples (paper vs T0 vs T1): FTVA 7.9 / 12.6 / −0.5; SVI 8.2 / 8.1 / 0.5; MMM 8.9 / 12.4 / −1.1; ABMI −27.3 / −15.1 / 1.7.
   - Spearman with the paper's Table 2: T0 **0.32**, T1 **−0.11**, T2 −0.11. **This is consistent with the paper's backtest pairing the D-close factor with D's return, but it does not prove it** (the authors' code is not public).
2. **In the tradable conditions (T1–T3) the 39 factors show almost no predictive power.** Median IC ≈ 0; after BH correction only 0–1 of the 39 single-factor tests survive.
3. The multi-factor T2 IS result (0.56–1.03) comes from **2018 alone** (2018 Sharpe 3.22; 2019–2023 −0.8 to +0.7). 2018 is also when DCE was missing for 4 months and the cross-section was small (median 66).
4. The 20-day staggered holding (T4_20) is positive in IS (0.98, t 2.55) and POST (0.63) but **negative in STRICT_OOS (−0.40)**. It is one of 2,160 multi-factor configurations and was not a pre-specified test (even the primary portfolios have deflated Sharpe ≤ 0.04), so it is not a verified result.
5. Chinese costs are low (median fee + 1 tick ≈ 3.5bp per side), but the T2 break-even is 1.4–2.2bp. **With no signal, even low costs cannot be overcome.**

## Limits

- No Wind data or code: the continuous-contract rule, the "return" definition, the basis/premium definitions and the standardisation are **ASSUMED** (CHINA_PAPER_SPEC.md).
- No DCE data before 2018-05 → the 2010–2017 polarity window uses only 4 exchanges.
- Spot exists only from 2013 (100ppi) and is missing for 8 products. Measured traded value is missing for DCE and for SHFE/INE before 2021-07.
- Fees are the 2026-11-30 snapshot applied to all history (scenario). Price limits and failed fills at the open are not modelled (positions are assumed filled).
- The paper's results were known in advance (replication), and "OOS" here is historical data, not a forward test.
