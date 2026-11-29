# PAPER REPLICATION PROTOCOL (R0) — pre-registered 2026-11-29, before looking at gap statistics

The paper's exact variable definitions and regressions could not be read (PAPER_REVIEW.md §0). This protocol is
therefore **our own design that mirrors the abstract**, not a reproduction of the authors' tables. Results must be
reported as "abstract-level replication on a different, smaller sample".

## 1. Sample
- ETFs: those with both an official NAV and an ETF close obtainable without login — PLUS 0193K0 (Samsung +2x) and
  PLUS 0193L0 (Samsung futures −2x). ACE/SOL baskets are used for the descriptive exposure analysis only (no
  closing price available without login).
- Dates: KRX trading days 2026-05-28 … 2026-11-27 for which the PDF, NAV, ETF close and NH front-month 1-minute
  futures bars at 15:30 and 15:45 all exist. Missing inputs → the day is dropped and counted (never filled).

## 2. Variables (our definitions)
- **NAV timing.** The PLUS `standardPrice.price` for date t is taken as the official NAV *for the close of t*
  (the value checked against PDF-implied CU values; any one-day misalignment found in that check is reported and the
  alignment fixed before estimation).
- **gap_{i,t}** = close_{i,t} / NAV_{i,t} − 1 (in %). Cross-checked against the manager's reported 괴리율.
- **FE_{i,t}** (leverage-weighted disclosed futures exposure) = signed futures weight / 100 from the PDF in force on
  day t (manager weight = futures notional / CU value). For −2x funds FE < 0.
- **r^{post}_{t}** = F(15:45 bar close) / F(15:29 bar close) − 1 on the NH continuous front-month 1-minute series
  (bar start timestamps; the 15:29 bar is the last full bar before the cash close; the 15:45 bar contains the
  closing-auction print). Front-month mapping is checked against the live Dec-26 contract.
- **Predicted gap** = −FE_{i,t} × r^{post}_{t} (NAV marks futures at 15:45, ETF last traded ≤ 15:30).

## 3. Tests
1. Time series per ETF: gap_{i,t} = a + b·(FE_{i,t}·r^{post}_t) + e. Expected b ≈ −1. HAC (Newey–West, 5 lags) SEs.
2. Within stock-date (paper's design): Δgap_t = gap_{+2x,t} − gap_{−2x,t} on Δ(FE·r^{post})_t. With only two
   products per date this is the stock-date fixed-effects estimator; reported with HAC SEs and a circular block
   bootstrap (block 5 days, 2,000 draws).
3. Roll exclusion: re-estimate without the 4 trading days D-3..D of each monthly expiry.
4. Placebo: replace r^{post} with the 15:15→15:29 return (known before the close) — should not explain the gap
   the same way.
5. Descriptive (V1): futures share and FE by fund and date for all 6 ETFs (ACE, PLUS, SOL); dispersion within the same
   underlying and leverage target.

## 4. Decision rules
- "Replicated (abstract level)" if test 1 or 2 gives b < 0 with a 95% CI excluding 0 and the placebo does not.
- Otherwise "not replicated on this sample", with sample size stated.
- No trading conclusion is drawn from R0: NAV and r^{post} are after the ETF close (look-ahead for any 15:30 signal).
