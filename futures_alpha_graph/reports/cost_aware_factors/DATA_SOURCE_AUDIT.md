# DATA_SOURCE_AUDIT: Korean futures financial data (caf-1.0)

Written 2026-11-30. Every source is free and official or public. No paid data, no subscription, no NH call, no credentials sent to any external service. The data.go.kr key is read from the git-ignored `secrets/` file and never printed.

## 1. Sources checked

| Source | Status | What it gives | Point-in-time rule | Licence / storage |
|---|---|---|---|---|
| data.go.kr FSC derivative price API (Track 1 cache) | **USED** (reused, no new calls) | OHLC, settlement, volume, measured traded value, open interest, underlying spot for every KRX futures contract incl. expired, 2020-01-02.. | D values usable after the D close. Published by data.go.kr at D+1 13:00 KST | KOGL type 4: raw rows git-ignored; only aggregates committed |
| NH REST API (domestic futures) | **REUSED AUDIT** (no new call) | chart-daily OHLC/volume/OI; price-all-futures snapshot (spot, quotes) for the current session only; no traded value | complete after 15:45; snapshot only from the day collection starts | earlier read-only audit `reports/track1_lowcost/NH_EXECUTION_FEASIBILITY.md` |
| FRED (St. Louis Fed) | **USED** | US 3M/2Y/10Y yields, fed funds, SOFR, VIX, broad dollar index, H.10 FX rates | H.15/VIX: obs t used from KRX date ≥ t+2 calendar days. H.10 weekly release: t+10 | public CSV; raw git-ignored |
| Bank of Korea base-rate page | **USED** | base-rate decisions since 1999 (2026: 2.75% Jul-16, 3.00% Aug-27, 3.25% Nov-26) | effective from the decision date (announced around 10:00 KST); never revised | public page; CSV git-ignored |
| data.go.kr stock price API (GetStockSecuritiesInfoService) | **BLOCKED** | stock OHLCV, traded value, shares, market cap | — | project key not registered: HTTP 403 `SERVICE_KEY_IS_NOT_REGISTERED_ERROR` (2026-11-30). The user would have to apply for it on data.go.kr |
| BOK ECOS API | **NOT USED** | cash KTB yields (2Y/3Y/5Y/10Y/30Y), CD/CP rates, vintages | — | needs a personal API key (none provided; not requested in chat) |
| KRX Open API / data portal | **NOT USED** | investor flows (foreign / institution), program trading | — | Open API key absent; data portal downloads require login |
| KOFIA bond service, DART | **NOT USED** | final-quote yields; corporate actions / dividends | — | not scripted in this study (no key/time); listed as next data to obtain |
| Wind / Bloomberg / paid feeds | **NOT USED** | — | — | forbidden by the brief |

## 2. Derived proxies (and why they are acceptable)

- **KTB yields:** implied from KTB futures prices using the KRX notional bond. The KRX specification pages, checked in the literature review, confirm a 5% coupon, semi-annual payments and 3/10/30 years. On 2026-11-26 the 3Y comes out at 3.61% and the 10Y at 3.77%. These are futures-implied yields, not cash yields.
- **KRW short rate:** `krwrate = US 3M + 100 × annualised USD/KRW futures premium`, by covered interest parity. It tracks the BOK base rate closely (3.27% vs 3.25% on the last day). Near expiry it is noisy, so it is set to NaN when the contract has fewer than 5 days left.
- **Equity index fair value:** dividends are not available, so the observed premium `(F−S)/S` and the annualised `carry` embed both the financing rate and dividends; they cannot be separated.

## 3. Things deliberately not done

- Current NH quotes and spreads are not treated as historical measurements. The C5 cost model rests on one snapshot session and is therefore UNVERIFIED for history.
- Revised macro data is not used as if known in real time. Only the base rate is used, and it is never revised.
- Tick sizes are not inferred from settlement prices. The low-cost study fixed that bug, and this study reuses the corrected per-day tick.

## 4. What would most improve the study (data to obtain next)

1. KRX investor flows by type (foreign/institutional futures net buying), needing a KRX Open API key or the data portal.
2. ECOS cash KTB yields and the CD 91-day rate (a free ECOS key).
3. Stock-level volume, traded value and market cap (registering the existing data.go.kr key for the stock API).
4. A daily NH post-close snapshot of quotes, to measure real spreads (C5) and the opening-auction cost going forward. This needs approval and a pre-registered collection.
5. Expected dividends (KRX dividend index futures, or DART dividend disclosures).

Full per-item status: `DATA_AVAILABILITY_MATRIX.csv`. Feature definitions and timing: `KR_FINANCIAL_FEATURE_SCHEMA.json`.
