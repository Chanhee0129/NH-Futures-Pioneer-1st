# ROBUSTNESS_REPORT (caf-1.0)

Data: `ROBUSTNESS_BY_REGIME.csv` (group medians of factor-level net Sharpe, E4, C3), `TRANSACTION_COST_SENSITIVITY.csv`, `FACTOR_BACKTEST_RESULTS.csv` (timings E0–E3), `WALK_FORWARD_RESULTS.csv`.

## 1. Cost sensitivity

Median Sharpe of the valid factors, P0 daily policy:

| Group | C0 | C1 commission | C2 +0.5 tick | C3 +1 tick | C4 +2 ticks |
|---|---|---|---|---|---|
| B0 Traditional | 0.08 | −0.18 | −0.39 | −0.53 | −0.74 |
| B1 Paper-40 | 0.09 | −0.15 | −0.42 | −0.73 | −1.07 |
| B2 Vanilla | 0.19 | −0.12 | −0.27 | −0.53 | −0.83 |
| B3 Finance-aware | 0.31 | 0.21 | −0.51 | −1.32 | −2.18 |
| B4 Cost-aware | 0.30 | 0.14 | **−0.08** | −0.52 | −0.69 |
| R0 Random | −0.07 | −0.18 | −0.44 | −0.60 | −0.67 |

B3 and B4 start with about the same gross Sharpe (0.31 vs 0.30). B3's signals trade about 3.5 times more, so B3 collapses as costs rise while B4 degrades slowly. This is the cleanest piece of evidence for the cost-awareness effect. It is a turnover effect, not a better prediction.

## 2. Execution timing

Median gross Sharpe of the valid factors, P0:

| Group | E0 same day (diagnostic) | E1 same close | E2 next open | E3 next close |
|---|---|---|---|---|
| B0 | −0.63 | 0.10 | 0.08 | −0.11 |
| B1 | −0.19 | 0.12 | 0.07 | 0.05 |
| B2 | −0.25 | 0.26 | 0.19 | 0.18 |
| B3 | −0.13 | 0.27 | 0.31 | 0.30 |
| B4 | 0.37 | 0.35 | 0.30 | 0.32 |

There is no large overstatement from the same-close fill (E1 vs E2) in this study. That differs from the Paper-40 work, where E1 was driven by illiquid stock futures. A negative E0 for B0, B1 and B2 means these factors tend to buy what has just fallen, a short-term reversal. B4's slow macro factors hardly change from day to day, so their E0 equals their E1.

## 3. Policies (holding period)

Median net Sharpe of the valid LLM factors, C3:

| Group | P0 | P1_5 | P1_10 | P1_20 | P2 | P3 | P4 |
|---|---|---|---|---|---|---|---|
| B2 | −0.53 | −0.31 | −0.28 | −0.11 | −0.30 | −0.26 | −0.54 |
| B3 | −1.32 | −0.12 | −0.16 | **+0.30** | −0.52 | −0.04 | −0.52 |
| B4 | −0.52 | −0.18 | **+0.12** | −0.02 | **+0.05** | +0.03 | −0.08 |

Lower trading frequency helps every arm. Applying a low-turnover policy recovers most of what B3 lost to costs. This is the H4 result generalised beyond single stocks: **the trading rule matters more than the factor prompt.**

## 4. Regimes

Group medians of factor-level net Sharpe (P2):

| Group | All | KOSPI up | KOSPI down | High vol | Low vol | Rates up | Rates down | Drop 1% extreme days |
|---|---|---|---|---|---|---|---|---|
| B0 | −0.34 | −0.57 | −0.09 | −0.23 | −0.57 | −0.39 | −0.38 | −0.42 |
| B1 | −0.57 | −0.64 | −0.54 | −0.48 | −0.80 | −0.55 | −0.65 | −0.51 |
| B2 | −0.30 | −0.35 | −0.18 | −0.13 | −0.55 | −0.31 | −0.41 | −0.36 |
| B3 | −0.52 | −0.57 | −0.31 | −0.32 | −0.83 | +0.16 | −1.14 | −0.65 |
| B4 | +0.05 | −0.50 | +0.12 | −0.12 | −0.61 | +0.18 | −0.33 | −0.01 |
| R0 | −0.50 | −0.37 | −0.62 | −0.47 | −0.65 | −0.40 | −0.59 | −0.52 |

No group is positive across regimes. B4's small positive median depends on the rising-rate and KOSPI-down periods, and it disappears when the 1% most extreme days are removed (−0.01).

## 5. Walk-forward stability

- Factors with the same test-fold sign in at least 3 of 4 folds:
  - economic factors (B0, B2–B4): 76%;
  - random formulas: 75%.
- Most of this "stability" is consistently negative net Sharpe, caused by costs.
- Selected portfolio by test year:
  - F1–F3 net Sharpe was positive in only 1 of 3 years.
  - The validation Sharpe of the chosen configurations (1.2–4.6) did not carry into their test years: median test net Sharpe −0.03, with 48% of picks positive.

## 6. Removing products and illiquidity

- Instrument concentration of the selected class portfolios:
  - FX: the largest instrument has 67% of the absolute PnL (above the 50% limit).
  - KTB: 47%.
  - Single stocks: 3%.
- Liquidity is filtered point in time (60-session median volume ≥ 100, traded value ≥ 1bn KRW). Thin sector-index futures still enter class A on some days, and the integer-contract check shows they cannot be held at the DEMO scale.
