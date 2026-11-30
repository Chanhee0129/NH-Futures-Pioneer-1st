# FINAL_RECOMMENDATION: China paper replication and US commodity transfer

Written 2026-11-30. Pre-registration `cn-replication-1.0` (commit `72d09fc`, frozen before any results). No new LLM calls ($0), no NH orders (REAL and DEMO: 0), no paid data ($0).
Frozen results from earlier studies (Paper-40 `8dbce73`/`3fa0b5b`, lowcost `4295def`, forensic `c83a7ec`) were not modified.

## Final verdict: **REPLICATION NOT SUPPORTED**

(The data was sufficient, so not DATA LIMITED. The US transfer was not run because Stage 1 failed.)

## Answers to the 11 questions

| # | Question | Answer (measured) |
|---|---|---|
| 1 | How much of the paper's Chinese data set was rebuilt? | **52/52 products, 104/104 series.** 268,921 valid series-days; median 96 series per day in the IS window and 104 in OOS/POST. Limits: no DCE before 2018-05, so the 2010–2017 polarity window uses 4 exchanges (median 32 series); no CZCE 2010-01 – 2010-08; spot only from 2013 (8 products have none); measured traded value missing for DCE and for SHFE/INE before 2021-07 |
| 2 | How many of the 39 factors can be computed? | **39/39** (6 traded-value factors exclude DCE; spot factors from 2013). DMP is not reproducible and was not evaluated |
| 3 | How different are IC and Sharpe from the paper? | Single-factor IC median: paper 0.014 vs China T1 −0.002. LS Sharpe median: 0.50 vs 0.12. Rank correlation of factor Sharpes with the paper: **−0.11**. Multi static LS: 3.02 vs 0.27, dynamic 4.13 vs 0.24 |
| 4 | Can the paper's high returns be reproduced with no cost? | **No** (paper-like same-close T1: annual 2.9% vs paper 81%). Only the same-day (T0) relation, which is look-ahead, matches the paper's size (sign match 8/9 on the extreme factors) |
| 5 | Does performance hold with next-session fills? | T2 IS static 0.56 (t 1.2), dynamic 1.03 (t 2.4), almost all from 2018. Strict OOS −0.09, POST −0.40/−0.53 → **does not hold** |
| 6 | Is it profitable after real Chinese costs? | **No.** T2 + 2.5bp: −0.45/−0.14 (IS), −1.10 (OOS). Break-even 1.4–2.2bp vs China median fee + 1 tick of 3.5bp |
| 7 | Was the Korean failure due to market, data or execution? | Korea: a real gross signal (E2 3.37) **in single-stock futures** but defeated by **execution timing and cost**. China: **no signal** even before cost. The paper: **probably its backtest timing** (same-day relation). Data differences are not the main cause (class A only, CN-COMMON and CN-NODCE give the same conclusion) |
| 8 | Is there a factor worth transferring to the US? | **No.** After BH correction 0–1 of the 39 single factors in tradable conditions; Gates R and E fail |
| 9 | Do the factors keep their predictive power in the US? | **Not run** (rule: gate failed). Not filled with made-up numbers |
| 10 | Can NH costs be overcome? | No candidate. China's break-even (1.4–2.2bp) is already below even the lowest-cost markets |
| 11 | Can it run on the NH DEMO account? | **NO-GO.** No candidate strategy; Chinese products cannot be traded on NH; US Stage 2 not run |

## Key evidence

- Gate results: CHINA_REPLICATION_VERDICT.md (R1 PASS, R2 PASS, R3 FAIL; E1–E4 FAIL).
- Comparison with the paper: PAPER_REPLICATION_COMPARISON.md. Cause by stage: FAILURE_CAUSE_ANALYSIS.md. IPCA: CHINA_IPCA_REPORT.md.
- Two structural problems were found in the paper itself:
  1. **The fee was charged as a flat 5bp of capital per day, independent of turnover** (back-solved from the tables, std 0.03bp).
  2. **The OOS static sign window overlaps the evaluation window** (the same structure lifts our Sharpe by +1.6).

## Not done / remaining

- The authors' Wind data and code were not available, so the **same-day pairing hypothesis is unconfirmed**.
  - An email draft for the corresponding author is in CHINA_DATA_SOURCE_AUDIT.md §5 (**not sent**; needs the user's approval).
- Pre-2018 DCE data: the official site blocks automated access (not circumvented). DCE yearly history files downloaded manually by the user could be used as an addition.
- US data purchase (Databento $13.56 quote), new strategy search and DEMO runs were **not done**.

## Recommendation

1. **Do not move the Paper-40 factors to US commodities or to NH DEMO.**
2. To take this line further, the only worthwhile step is to **send the email to the authors** (user's decision): confirm the "return" definition and how the backtest was aligned.
3. Results not shown in the tables, such as the 20-day staggered holding (T4_20) at IS 0.98 / strict OOS −0.40, are among 2,160 configurations and were not pre-specified tests (even the primary portfolios have deflated Sharpe ≤ 0.04). **They must not be presented as strategies.**
