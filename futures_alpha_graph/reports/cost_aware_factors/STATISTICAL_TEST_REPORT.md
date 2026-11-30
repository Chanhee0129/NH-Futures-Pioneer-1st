# STATISTICAL_TEST_REPORT (caf-1.0)

All tests were pre-registered (`RESEARCH_HYPOTHESES.md`). Machine-readable values: `HYPOTHESIS_TESTS.json`, `VERDICT.json`, `FACTOR_MULTIPLE_TESTING.csv`.

Setting:
- Historical evaluation: the four test years 2023-01..2026-11 (952 sessions).
- Timing E4 (next open; next close for factors using traded value).
- Cost C3 (commission + 1 tick per side).
- Directions estimated on train only, per fold.

## 1. Hypotheses

| Test | A | B | Median A | Median B | Diff | p (one-sided) | Result |
|---|---|---|---|---|---|---|---|
| **H1** gross Sharpe, ITT (P0) | B3 | B2 | 0.00 | 0.00 | 0.00 | 1.00 | not supported |
| H1 validity rate | B3 | B2 | 27.5% | 60.0% | −32.5 pt | 1.00 (Fisher) | opposite direction |
| H1 \|rank IC\| (valid) | B3 | B2 | 0.014 | 0.013 | +0.002 | 0.27 | n.s. |
| H1 direction agreement, declared vs train (valid) | B3 | B2 | 0.75 | 0.38 | +0.38 | 0.33 | n.s. |
| **H2 PRIMARY** net Sharpe, ITT (P0) | B4 | B3 | 0.00 | 0.00 | 0.00 | 1.00 | not supported |
| H2 co-primary: turnover (valid, lower = better) | B4 | B3 | 0.30 | 1.08 | −0.77 | **0.010** | **supported** |
| H2 co-primary: break-even cost bp (valid) | B4 | B3 | 2.42 | 2.84 | −0.42 | 0.40 | not supported |
| H2 net Sharpe, valid only (P0) | B4 | B3 | −0.52 | −1.32 | +0.79 | 0.10 | n.s. |
| H2 net Sharpe ITT (P2 buffer) | B4 | B3 | 0.00 | 0.00 | 0.00 | 1.00 | not supported |
| **H3** net Sharpe (P2, valid): class-specific (B3+B4+B0 class) vs Paper-40 | SPEC | B1 | −0.32 | −0.57 | +0.25 | **0.008** | **supported** (both negative) |
| H3 equity index / KTB / FX / single stock | | | | | +0.45 / +0.46 / +0.32 / +1.09 | 0.035 / 0.026 / 0.082 / 0.134 | |
| **H4** Spearman(signal autocorrelation, net Sharpe), single stocks n = 74 | | | | | ρ = **0.77** | 1.5e-15 | **supported** |
| H4 P1_20 vs P0 (paired, same factor) | | | | | median +1.58 Sharpe | 5e-13 | **supported** |
| H4 P2 vs P0 | | | | | +0.33 | 1e-12 | **supported** |
| H4 P3 vs P0 | | | | | +1.96 | 1e-13 | supported (see §3 caveat) |
| **H5** share of factors with the same test-fold sign in ≥ 3/4 folds | economic 76.5% | random 75.0% | | | +1.5 pt | 0.50 | not supported |

**Why the ITT primaries are degenerate.** More than half of the B2, B3 and B4 factors failed validation; an invalid factor counts as 0. So the median of each arm's 40 ITT values is exactly 0, and the median test cannot detect any difference.

This was a design weakness of the pre-registration. It is reported as is, not replaced after the fact. The informative comparisons are therefore:
- the co-primary turnover test, which is significant;
- the valid-only net Sharpe, B4 −0.52 vs B3 −1.32 (p = 0.10);
- the P2 policy, where the B4 valid median net Sharpe is +0.05 against B3 −0.52 and B2 −0.30 (see the group table in `EXPERIMENT_GROUP_COMPARISON.csv`).

## 2. Multiple testing

- **Factor-level HAC t, BH-FDR q = 0.10** (E4, C3, P0):
  - Of 282 valid factor×class units, 4 are nominally significant at 5% (one-sided).
  - **0 survive BH.**
- **White reality check over all 282 P0 net series:** best annualised Sharpe 0.98, **p = 0.996**. This is the pre-registered verdict input: there is no evidence that the best daily-rebalanced factor beats zero.
- **Exploratory, not part of the verdict rule:** the same reality check over all 1,974 factor×policy net series gives p = 0.009. The best series is Paper-40 FPRTI on single stocks with the P3 cost-aware policy (historical net Sharpe 1.41, positive in 4/4 folds).
  - It is extremely concentrated. P3 on single stocks often holds only 1–2 names at a 0.5 capital weight; FPRTI is invested on 540 of 952 days, and its 10 best days give 55% of its cumulative PnL.
  - The second best is Paper-40 MMM on single stocks with P3 (net 1.64). It is active on 184 days, and its 10 best days give 64% of its PnL.
  - The reality check's statistic is not studentized, so it favours such high-variance series.
  - Neither series was chosen by the walk-forward selection rule.
  - These are not usable strategies, and they are not evidence that LLM factors work: both are Paper-40 factors.
- **Deflated Sharpe of the walk-forward-selected portfolio:** ≈ 0. It was computed with n_trials = 1,540 validation configurations and a selected net Sharpe of −0.38.

## 3. Caveats

- The historical evaluation (2023–2026) was already used in earlier Track 1 studies, so it is not a clean holdout. A forward test is required for any real claim (`FORWARD_TEST_PROTOCOL.md`).
- Effective sample sizes are small:
  - KTB futures: 2–3 instruments; FX: 3; index futures: about 5 liquid per day.
  - Time-series results in these classes are close to single bets on one macro variable.
- P3 on single stocks sizes each side at 0.5 capital however many names qualify. That makes it a concentration strategy, and its high Sharpes should not be read as diversified alpha.
