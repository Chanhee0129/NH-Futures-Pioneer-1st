# REBALANCING RESEARCH REPORT (H1 — ETF daily-reset flow)

Design frozen before any return statistic: `configs/research_design.json` (efl-design-v1, SHA-256 in
`configs/research_design.sha256`). Code: `research/h1_reset.py`; results `artifacts/research/h1_results.json`,
trades `artifacts/research/h1_trades.csv`, comparison `reports/BACKTEST_COMPARISON.csv`.

## Mechanism
dE = L(L−1)·A·r (accounting approximation; ignores flows, intraday execution, tracking error). For +2x: 2·A·r, for
−2x: 6·A·r. **Every fund in this market needs to trade in the direction of the day's move**, so the reset signal's sign
is identical to momentum; only its magnitude (AUM, futures execution share, liquidity) can add information.

## What could and could not be built
| Arm | Definition | Status |
|---|---|---|
| B0 | sign(r_day at 15:00) if \|r_day\| > θ | evaluated |
| B1 | B0 gated by reset pressure / cumulative volume to 15:00, relative to its trailing 20-day median (unit AUM — AUM history unavailable) | evaluated (proxy) |
| B2 | B1 × disclosed futures share of the available baskets | evaluated (proxy) |
| B3 | + creations/redemptions and liquidity | NOT EVALUATED (no flow data) |
| Proposed | + verified fund rules for all 16 funds | NOT EVALUATED (AUM, 8 funds without documents) |
Expected fund-level futures demand is therefore **NO DATA**; the website shows per-creation-unit estimates and a
scenario calculator labelled SCENARIO.

## Setup
Front-month continuous 1-minute bars (actual contract prices). r_day = F(14:59 bar close)/previous auction print − 1;
entry 15:01 open; exit 15:33 close (before the 15:35 closing auction; auction fills not simulated); 1 contract;
expiry day and the next day excluded. Parameters chosen on train (05-28 … 08-31) by C3 Sharpe; validation 09-01 …
10-15; test 10-16 … 11-27, evaluated once. Selected: B0 θ=2%; B1, B2 θ=0, κ=1.5.

## Predictive statistics (Spearman rank IC of r_day vs fwd)
| | train | validation | test |
|---|---|---|---|
| Samsung | +0.02 | −0.00 | −0.17 |
| SK hynix | +0.10 | −0.17 | −0.38 (p 0.04) |
Pressure proxy rank IC on test: −0.25 / −0.43. Incremental regression fwd ~ r_day + pressure (all days, HAC):
t(pressure) = 0.71 (Samsung), −0.64 (SK hynix) → **no information beyond momentum**. Robustness signal times
14:30 / 15:15 show unstable signs.

## Backtest (KRW, 1 contract; C3 = fees + half spread + 1 tick slippage per side)
| Arm | Underlying | Split | Trades | Gross | Net C3 | Net C4 | 95% CI mean net/trade |
|---|---|---|---|---|---|---|---|
| B0 | Samsung | validation | 11 | −20,000 | −189,084 | −358,168 | [−23,539, −11,746] |
| B0 | Samsung | test | 21 | −64,000 | −277,285 | −490,569 | [−18,609, −7,657] |
| B0 | SK hynix | validation | 14 | −150,000 | −604,075 | −1,058,151 | [−118,710, 28,110] |
| B0 | SK hynix | test | 22 | −1,150,000 | −1,849,682 | −2,549,363 | [−119,259, −54,870] |
| B1 | Samsung | test | 13 | −64,000 | −202,930 | −341,860 | [−19,528, −11,854] |
| B1 | SK hynix | test | 12 | −770,000 | −1,151,547 | −1,533,093 | [−111,688, −82,635] |
| B2 | Samsung | test | 13 | −64,000 | −202,930 | −341,860 | [−19,528, −11,854] |
| B2 | SK hynix | test | 11 | −710,000 | −1,059,766 | −1,409,531 | [−130,125, −56,139] |
In-sample (train) SK hynix was positive (B0 +2.78m gross), which is why the parameters were chosen; it did not carry
over. Cost per trade (C3): ≈10–15k KRW Samsung (100/500 KRW ticks), ≈32k KRW SK hynix (1,000 KRW tick).
Holm-adjusted p (one-sided, mean net > 0, test): 1.00 for every arm × underlying.

## Gate 4 → FAILED for B0, B1, B2 (NO-GO)
Too few test trades (≤ 22 < 30), negative test and validation net P&L, CIs below zero. No arm is promoted to NH DEMO.

## Limits
Small sample (one bear-market half-year: Samsung futures fell from ~360k to ~172k), no AUM, no flows, no execution
records, continuous-session exit only (the reset trades themselves concentrate in the closing auctions, which we do
not model). Futures returns, not stock returns, are used as r (no intraday cash data); for spot-index funds this is an
approximation.
