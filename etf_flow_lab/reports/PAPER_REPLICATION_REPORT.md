# PAPER REPLICATION REPORT (R0) — closing gap vs disclosed futures exposure

Protocol: `PAPER_REPLICATION_PROTOCOL.md` (pre-registered before estimation). Code: `research/r0_replication.py`.
Results: `artifacts/research/r0_results.json`. **This is an abstract-level replication on our own sample; the
paper's tables could not be read (SSRN/ScienceDirect 403).**

## Sample
- PLUS 0193K0 (Samsung +2x, spot index) and PLUS 0193L0 (Samsung futures-index −2x): the only funds with official
  NAV and ETF close obtainable without login (plusetf `standardPrice`).
- 120 trading days, 2026-05-27 … 2026-11-27, where NAV, close, basket (FE) and NH 1-minute front-month bars at the
  cash close and the futures auction all exist. 65 NAV rows per fund dropped (no ETF close / zero price rows).
- r_post = front-month futures auction print (15:45, or 16:45 on the 2026-11-19 CSAT day) / cash-close bar
  (15:29 bar close; 16:29 on CSAT day) − 1, NH continuous 1-minute series (unadjusted — verified against basket prices).
- FE = signed futures weight of the basket in force that day (manager PDF; ACE/PLUS weights are value / CU value).

## Results (gap and predictor in %, HAC Newey–West 5 lags)
| Test | N | Slope (expected ≈ −1) | 95% CI | R² |
|---|---|---|---|---|
| Within stock-date (+2x minus −2x, = stock×date FE) | 120 | **−0.821** | [−0.974, −0.669] | 0.658 |
| … circular block bootstrap (block 5, 2,000 draws) | 120 | | [−1.042, −0.718] | |
| Time series 0193K0 (+2x) | 120 | −0.886 | CI excludes 0 | 0.32 |
| Time series 0193L0 (−2x) | 120 | −0.798 | CI excludes 0 | 0.77 |
| Excluding roll windows (D-3..D) | 103 | −0.84 / −0.76 (per fund) | exclude 0 | ≈0.29 / 0.79 |
| FE from the next day's basket (holdings at t close) | 119 | −0.87 / −0.79 | exclude 0 | ≈ same |
| Placebo: 15:14→15:29 futures return (pre-close) | 120 | −0.363 | [−0.58, −0.14] | 0.12 |

**Verdict: REPLICATED (abstract level).** A fund's ETF-close-minus-NAV gap moves almost one-for-one with
−FE × (post-cash-close futures return): when futures rise after 15:30, a +2x fund's NAV (marked with the 15:45 futures
price) rises above its 15:30 ETF close (negative gap), and the −2x fund shows the mirror image. The within-date
difference between the two funds is explained with R² 0.66.

Caveats:
- The placebo (a return known before the close) also has a negative, much weaker slope. Plausible causes: ETF closing
  auction ends at 15:30 while LP quotes lag the last minutes of futures moves, and/or autocorrelation of late-afternoon
  futures returns. We report it; the post-close effect is 2.3× larger with 5× the R².
- Two funds on one underlying only; the paper's sample is larger and the exact specification differs.
- Not a trading result: NAV and the 15:45 price are known only after the ETF has closed.

## Descriptive replication (paper result V1)
Disclosed futures exposure differs across funds with the same underlying and the same +2x target
(`artifacts/data/exposure_panel.parquet`, 6 funds, 126 basket dates):

| Fund | FE mean | FE min–max | stock weight mean | futures share mean |
|---|---|---|---|---|
| ACE Samsung +2x (0194M0) | 0.883 | 0.670 – 1.573 | 0.924 | 0.44 |
| PLUS Samsung +2x (0193K0) | 0.879 | 0.752 – 1.193 | 0.803 | 0.48 |
| ACE SK hynix +2x (0194T0) | 0.927 | 0.666 – 1.484 | 0.908 | 0.46 |
| SOL SK hynix +2x (0197W0, 11 days) | 0.994 | 0.923 – 1.032 | 0.999 | 0.50 |
| PLUS Samsung −2x (0193L0) | −1.972 | −2.026 – −1.594 | 0 | 1.00 |
| SOL SK hynix −2x (0197X0, 11 days) | −1.966 | −2.109 – −1.804 | 0 | 1.00 |

Also visible: ACE and PLUS hold other managers' leveraged ETFs (up to 26% of the basket) — not looked through.
