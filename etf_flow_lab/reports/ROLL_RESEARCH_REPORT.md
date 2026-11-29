# ROLL RESEARCH REPORT (H2 — ETF contract-roll flow and the calendar spread)

Code `research/h2_roll.py`; outputs `artifacts/research/h2_roll_schedule.csv`, `h2_events.csv`, `h2_results.json`.

## Verified roll rules (documents)
| Group | Rule | Evidence |
|---|---|---|
| Futures-index funds (1Q ×2, KIWOOM ×2, PLUS −2x, SOL −2x) | KRX single-stock futures index: hold the near month; D-3..D (D = near-month last trading day) near weights 0.75 / 0.50 / 0.25 / 0, i.e. 25% per day; halt → weights frozen and caught up later | PLUS −2x prospectus p6–p7 (table), KRX methodology seq 267 |
| ACE (spot index) | fund rolls near → next, split execution starting 3 business days before expiry; end not stated | ACE prospectus p11 |
| TIGER (spot index) | futures replaced by the next contract at expiry; schedule not stated | TIGER prospectus p22 |
| PLUS +2x | generic "차기 선물로 재투자" risk text | PLUS prospectus p12 |
| 1Q | roll into "차근월물 또는 원월물" (next or deferred month) | 1Q prospectus p8 |
| KODEX, RISE, SOL +2x | UNKNOWN (documents not obtained) | — |
All managers do **not** follow one rule.

## Disclosed roll timing (from daily baskets; trade date = basket date − 1 trading day)
First trading-day offset at which the near-month share drops below 100%:
| Fund | Offsets observed (count of expiries) |
|---|---|
| ACE Samsung / ACE SK hynix | D-3 (5), D-2 (1) — matches the prospectus |
| PLUS Samsung +2x | D-2 (6 of 6 expiries) |
| PLUS Samsung −2x (futures index) | D-3 (6 of 6). Near share at D-3 / D-2 / D-1 close: 0.63–0.88 / 0.22–0.65 / 0.05–0.23 — the fund rolls **ahead of** its index's 0.75 / 0.50 / 0.25 schedule |
| SOL (June only) | D-2 |
Daily-reset demand and roll demand are kept separate: the roll moves an existing position between months
(exposure-neutral, `quant/roll.py`), the reset changes total exposure.

## Calendar spread (actual contract closes, never an adjusted series)
Expired near months are not served by NH, so both legs are taken from basket valuations (previous-day closes) on days
a fund held both months, plus NH for Dec-26/Jan-27. 14 expiries → **9 events** with a spread on two dates inside the
window (start D-4 or D-3 → end D-1).

| Statistic | Value |
|---|---|
| Δ(F_far − F_near), mean | +3.0 bp of the near price |
| median | 0.0 bp |
| events with widening | 3 of 9 |
| 95% block-bootstrap CI of the mean | [−22.4, +29.8] bp |
| R0 "long far / short near" D-4/D-3 → D-1, gross | −15,001 KRW over 9 events (1 contract per leg) |
| net C1 / C3 / C4 | −38,714 / −416,714 / −818,426 KRW |
Hypothesis direction (long funds dominate: 14 of 16 are +2x → near sold, far bought → spread widens during the window)
is **not supported**; no reversal test is possible because the near month expires at D.

## Constraints
Two entries + two exits; far month liquidity ≈1% of the near month (e.g. 11-27 15:45: Jan-27 86 vs Dec-26 31,270
Samsung contracts in the auction bar) → leg risk; expiry day ends 15:20 with no auction; closing-auction fills not
modelled (all spreads here are auction closes → research only).

## Verdict: **DATA LIMITED** (9 < 20 pre-registered events); no effect detected; not a trading candidate.
R1 (net long/short demand sign) and R2 (AUM-scaled) need shares outstanding → NOT EVALUATED.
Forward: the Dec-26 roll (2026-12-07 … 12-10) is observable live for both legs (FORWARD_TEST_PROTOCOL.md).
