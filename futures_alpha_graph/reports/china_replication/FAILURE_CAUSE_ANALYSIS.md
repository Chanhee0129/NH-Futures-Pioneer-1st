# FAILURE_CAUSE_ANALYSIS: at which stage did the performance disappear?

Written 2026-11-30. Brief §9.4 categories:
- A: not reproduced because data or formulas differ
- B: reproduced only with diagnostic fills
- C: disappears after costs
- D: survives costs

All numbers are F-AB, CN-FULL, unless noted.

## 1. Stage by stage

| Stage | Condition | Static LS Sharpe (IS) | Dynamic LS refLS (IS) | Change |
|---|---|---|---|---|
| 0 | Paper Table 5 | 3.02 | 4.13 | — |
| 1 | **Our T0 (factor vs same-day return; leakage check)** | single-factor median \|SR\| 6.2, 30/39 with \|t\| > 2 | — | The same size as the paper |
| 2 | T1 same close, next day (paper-like, diagnostic) | 0.27 (t 0.6) | 0.24 (t 0.5) | **The paper-scale performance disappears here** |
| 3 | T2 next-session open | 0.56 (t 1.2) | 1.03 (t 2.4) | Within noise (2018 alone) |
| 4 | T2 + 2.5bp one-way | −0.45 | −0.14 | Turns negative after cost |
| 5 | T2 + fee + 0.5 tick | −0.26 | 0.07 | — |
| 6 | Strict OOS / post-paper T2 | −0.09 / −0.40 | −0.09 / −0.53 | Does not hold out of sample |

**Classification: A, with no evidence for B, C or D.**
- The paper-scale performance is not reproduced even under the diagnostic T1 condition.
- The only condition we find that matches it in size is **T0, the relation between the D factor and the D return**. In a real backtest that would be look-ahead.

## 2. Checking each brief §9.2 item separately

| Question | Check | Answer |
|---|---|---|
| Does a high Sharpe appear only with same-close fills? | T1 vs T2 vs T3 | **No high Sharpe in T1 either** (0.27). It appears only in T0 (same day) |
| Does it survive next-session fills? | T2 | Not significant in IS (static t 1.2), negative in OOS and POST |
| Is it concentrated in illiquid products? | CN-LIQ (bottom third removed) | T2 IS 0.81 / 0.98, similar to the full set. Not a liquidity artefact, but it has no signal to begin with |
| Did roll price gaps leak into returns? | Same-contract returns; largest daily \|return\| 18.6% (the 2022 nickel event); no roll gaps | No |
| Do basis/premium definitions drive the result? | F-A (3 exact formulas; CMDI and LPAI do not use spot) T1 IS 0.49; CN-COMMON 0.04 | The basis definition does not explain it |
| Is it concentrated in a product or a year? | 2018 T2 Sharpe 3.22, 2019–2026 −0.8 to +0.7; top 5 series take 65% of PnL (static) | **The year concentration (2018) is large** |
| Are normalisation or polarity different from the paper? | static vs dynamic; F-A/F-AB/F-ABC; the polarity window | No combination comes near the paper. The polarity window overlapping evaluation inflates OOS static by +1.6 Sharpe (1.90 vs 0.34) |
| Is there a gap even without costs? | C0 | Yes: the gap exists before any cost (T1 0.27 vs 3.02) |
| Are real costs above the paper's 2.5bp? | China median fee + 1 tick = 3.5bp per side; the paper effectively charged 5bp of capital per day | Real costs are about the paper's level or slightly higher. Costs are not the main cause |

## 3. Relationship with the earlier Korea studies

| Market | Same close (E1 / T1) | Next open, gross (E2 / T2) | After cost | Cause |
|---|---|---|---|---|
| Korea (KRX, A + B static LS) | 12.0 | 3.37 | about −1.4 (C3) | **Execution timing (E1 → E2) and cost (single-stock futures 1 tick ≈ 12.5bp)**. The gross E2 signal is real but sits only in the expensive single-stock futures (lowcost-1.0) |
| China (this study) | 0.27 | 0.56 | −0.45 (C1a) | **No signal from the start.** Costs are low (3.5bp), but the break-even is 1.4bp |
| Paper (China, Wind) | 3.02 | not reported | 2.40 (5bp/day) | Similar in size to our T0 (same day) → possible look-ahead in the paper's backtest |

- Korea's high E1 Sharpe (12.0) is the **same-close reversal of the KRX cross-section, dominated by single-stock futures**.
- China's commodities, index futures and rates do not show that cross-sectional reversal (T1 0.27).
- So the difference between the paper and our Korea study is a mix of **market structure** (Korea's single-stock futures cross-section) and **the paper's own backtest timing**. It is not a data problem.

## 4. Remaining uncertainty

- The authors' Wind data and code are not public, so the T0 hypothesis is **inferred from consistency, not proven**.
  - Another possibility: if Wind's "return" (based on the previous settlement price) is lined up wrongly by one day, the same effect appears.
  - Asking the authors (email draft in CHINA_DATA_SOURCE_AUDIT.md §5, **not sent**) is the only way to confirm it.
- Our formulas (classes B/C) are not the authors' code. But class A (3 exact formulas) gives the same conclusion, and the T0 match shows our factors **do follow the paper's results** in the same-day relation. So formula differences are unlikely to be the main cause.
