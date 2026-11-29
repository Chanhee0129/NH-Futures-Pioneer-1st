# DATA COVERAGE REPORT (as of 2026-11-29, last trading day 2026-11-27)

## ETFs (16 listed 2026-05-27; 14 × +2x, 2 × −2x)
| Group | Funds | Daily basket (PDF) | NAV + close | Prospectus parsed |
|---|---|---|---|---|
| ACE | 0194M0, 0194T0 | 2026-05-27 … 11-27, 126 days each | no | yes |
| PLUS | 0193K0, 0193L0 | 126 days each | 120 usable days each | yes |
| SOL | 0197W0, 0197X0 | 11 days (to 06-11) (+11-27 for 0197X0) | no | no (token-gated) |
| TIGER | 0195R0, 0195S0 | — | — | yes |
| 1Q | 0198B0, 0198D0 | — | — | yes (+ trust deed, summary) |
| KODEX, KIWOOM, RISE | 6 funds | — | — | no |
AUM / shares outstanding / creations-redemptions: **no fund** (NO DATA).

## Futures (NH DEMO, read-only)
| Series | Daily | 1-minute |
|---|---|---|
| Samsung continuous front month | stale on DEMO (unusable) | 2026-05-04 … 11-27, 141 days, 57,489 bars |
| SK hynix continuous front month | stale on DEMO (unusable) | 2026-05-04 … 11-27, 141 days, 57,533 bars |
| Dec-26 (A116C000 / A506C000) | 2025-12-12 … 2026-11-27 (234 rows) | from 2026-10-01 (40 / 38 days) |
| Jan-27 (A1171000 / A5071000) | 2026-10-12 … (35 rows) | 35 / 14 days |
| Feb/Mar/Jun/Sep-27 | listed, daily available | not collected |
| Jun–Nov 2026 (expired) | NH: 0 rows; daily closes recovered from baskets on held days | none |
Earlier probe: Dec-26 1-minute history reaches 2026-01-12; continuous 1-minute reaches 2025-12.

## Events
- Daily-reset study (H1): 111 / 110 usable days (Samsung / SK hynix) after excluding expiry days and the next day.
  Splits: train 57/56, validation 25/25, test 29/29.
- Roll study (H2): 14 expiries (Jun–Dec × 2); 9 with an observable spread change; Dec-26 roll (12-07…12-10) is
  forward only. Pre-registered minimum for inference: 20 → **DATA LIMITED**.
- Disclosure evaluation: 8 prospectuses × 12 fields = 96 source-verified cases (dev 3 ETFs / eval 5 ETFs).

## Gate 1 (Data Ready): **DATA LIMITED**
Missing: AUM and flows for every fund, ETF close/NAV for 14 of 16 funds, expired-contract intraday data, intraday cash
prices, and historical versions of prospectuses (all parsed documents are dated 2026-04 … 2026-08; earlier versions
were not available, so rules are applied retrospectively and flagged).
