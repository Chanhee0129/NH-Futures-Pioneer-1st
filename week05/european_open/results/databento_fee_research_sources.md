# Databento GLBX.MDP3 / MGC data and fee research

Researched 2026-11-18 from public pages only (no login, no sign-up, no forms submitted). Each number is marked
`CONFIRMED_ON_PAGE` (read on the cited page during this session) or `NOT_FOUND`. "DERIVED" marks my own arithmetic,
which is never presented as confirmed.

Scope reminder: MGC front/most-active month, 06:30-10:00 London, ~300 London business days, 2025-05-19 .. 2026-07-28.

## 1. Databento historical pricing (CME Globex MDP 3.0 = GLBX.MDP3)

### Pay-as-you-go $/GB by schema (CME tab, usage-based estimator dropdown) [S1]

| Schema | $/GB (uncompressed DBN) | Status |
|---|---|---|
| MBO | $1.80 | CONFIRMED_ON_PAGE |
| MBP-1 | $1.80 | CONFIRMED_ON_PAGE |
| CMBP-1 | $1.80 | CONFIRMED_ON_PAGE |
| MBP-10 | $0.50 | CONFIRMED_ON_PAGE |
| TBBO | $28.00 | CONFIRMED_ON_PAGE |
| Trades | $28.00 | CONFIRMED_ON_PAGE |
| BBO-1s / BBO-1m | $18.00 | CONFIRMED_ON_PAGE |
| CBBO-1s / CBBO-1m | $18.00 | CONFIRMED_ON_PAGE |
| OHLCV-1s / OHLCV-1m | $70.00 | CONFIRMED_ON_PAGE |
| OHLCV-1h / OHLCV-1d | $190.00 | CONFIRMED_ON_PAGE |
| Definition | $1.70 | CONFIRMED_ON_PAGE |
| Statistics | $1.00 | CONFIRMED_ON_PAGE |
| Status | $4.00 | CONFIRMED_ON_PAGE |

The rates are per GB of data, not per record. Sparse schemas cost more per GB, but a single symbol in a 3.5 h window produces very few bytes. Per-record prices: NOT_FOUND.

### Metering and credits [S1][S2][S3]
- Usage is "metered based on the data's uncompressed size (GB or MB) in binary format". Encoding (CSV/JSON) and compression do not change cost. Batch downloads are paid once and can be re-downloaded for 30 days. Streaming is paid on every request. CONFIRMED_ON_PAGE [S1]
- New users get **$125** in free credits. Credits are shared across the team, **expire after six months**, and can be used for usage-based historical data or a subscription plan. CONFIRMED_ON_PAGE [S1][S2]
- Usage-based pricing "is available for historical data only". CONFIRMED_ON_PAGE [S1]

### Subscription plans, CME tab [S1]
| Plan | Price | Historical included | Status |
|---|---|---|---|
| Usage-based | $/GB, no fee | 16+ years available, pay per GB | CONFIRMED_ON_PAGE |
| Standard | **$199/month**, monthly | OHLCV/definitions/statistics/status 16+ yrs; L1 (MBP-1, CMBP-1, TBBO, BBO, CBBO, Trades) **last 12 months**; MBP-10/MBO last 1 month; "Pay as you go for more history"; live data "No license fees" | CONFIRMED_ON_PAGE |
| Plus | **$1,750/month + license fees**, annual contract | L1 16+ years; MBP-10/MBO last 1 month; external distribution | CONFIRMED_ON_PAGE |
| Unlimited | **$4,500/month + license fees**, annual contract | 16+ years in all schemas | CONFIRMED_ON_PAGE |

- FAQ: "You can use any subscription plan for historical data only." CONFIRMED_ON_PAGE [S1]
- FAQ: "The metadata.get_cost method returns a cost of $0.00 when the requested historical data is included in your plan." CONFIRMED_ON_PAGE [S1]
- Price history: the 2026-05-29 blog says Standard renews at $199 after a 12-month $179 grandfathered rate, with the change effective 2026-06-22. The Standard plan was launched at $179 in April 2025. CONFIRMED_ON_PAGE [S4][S5]
- **Caveat for this project:** Standard includes "Last 12 months" of L1. On 2026-11-18 that window would not reach back to 2025-05-19, so the older part of the bbo/mbp-1 range would be billed pay-as-you-go. This is my reading of the table, not a quote.

### Cost estimator / get_cost
- "Access to metadata, symbology, and account management is free." `get_cost` is a metadata method used "to determine cost before you request any data". CONFIRMED_ON_PAGE [S6]
- The get_cost reference example constructs `db.Historical("$YOUR_API_KEY")`, so an API key (and therefore an account) is implied. The page has no explicit sentence saying "requires an API key". Explicit "get_cost is free" sentence: NOT_FOUND (only the metadata-is-free statement above). [S7]
- The get_cost page warns that the estimate "may be overstated unless the start and end are aligned to 10-minute boundaries". CONFIRMED_ON_PAGE [S7]
- The pricing page has a "Get price estimate" widget (product + schema + date range gives an estimated GB figure). I did not run it, because adding products may need login. Actual GB for MGC: NOT_FOUND.

## 2. Record sizes (uncompressed DBN, bytes per record)

Source: DBN Rust crate compile-time asserts in `record.rs` [S8]. The Databento schema doc pages list fields but no totals [S9].

| Record (schema) | Bytes | Status |
|---|---|---|
| OhlcvMsg (ohlcv-1s/1m/1h/1d) | 56 | CONFIRMED_ON_PAGE [S8] |
| Mbp1Msg (mbp-1; tbbo uses the same struct) | 80 | CONFIRMED_ON_PAGE [S8] (TBBO-uses-Mbp1Msg: from DBN source, not separately quoted) |
| BboMsg (bbo-1s/bbo-1m) | 80 | CONFIRMED_ON_PAGE [S8] |
| Cmbp1Msg (cmbp-1) | 80 | CONFIRMED_ON_PAGE [S8] |
| TradeMsg (trades) | 48 | CONFIRMED_ON_PAGE [S8] |
| Record header | 16 | CONFIRMED_ON_PAGE [S10] |

- bbo-1s/bbo-1m emit a record only if a trade or BBO update happened in the interval, with forward-fill otherwise. `ts_recv` is the interval end. CONFIRMED_ON_PAGE [S11]
- Documented typical per-day size for one futures symbol: **NOT_FOUND**.
- DERIVED upper bounds (my arithmetic, not confirmed): 210 one-minute bars per window x 300 days = 63,000 records. ohlcv-1m is at most about 3.5 MB (about $0.25 at $70/GB). bbo-1m is at most about 5.0 MB (about $0.09 at $18/GB). bbo-1s is at most 12,600 x 300 x 80 B, about 302 MB (about $5.4). mbp-1 depends on event count and is not estimable without get_cost. Continuous-symbol requests and roll days can add records. Confirm with `metadata.get_cost`.

## 3. Licensing

### Databento
- "You do NOT need a license to access historical (T+1) data", with historical defined as older than 24 hours. Exceptions: you plan to redistribute the data, exotic OTC data, or ICE raw PCAPs. CONFIRMED_ON_PAGE [S12]
- Real-time data needs a license for professionals. Non-professionals can sign an attestation. CONFIRMED_ON_PAGE [S12]
- CME live licensing on Databento: personal use is "Included with Standard plan (up to 2 devices)". Commercial use is "$973/exchange $2,170 distribution + $35.40/personal user or $119.80/commercial user". CONFIRMED_ON_PAGE [S13]
- On Standard, Databento is vendor of record and "Applicable license fees are included in the plan price". Plus and Unlimited "support commercial use, including distribution". CONFIRMED_ON_PAGE [S1]
- A separate display vs non-display fee for historical-only use on Databento: NOT_FOUND.

### CME Group
- The CME market data policy education center has a "Historical Licensing" section: "Read more about what's required of a historical data distributor including reporting requirements". It links to the guideline PDF [S15]. CONFIRMED_ON_PAGE [S14]. I could not read the PDF (CME blocks automated fetch), so its contents are NOT_FOUND.
- Search-result snippets only, NOT read on the page (not confirmed): the CME fee lists say a real-time/delayed license includes historical access, and that distribution of historical information via data feed carries a license fee. Schedule 5 to the ILA says no licensee may distribute Historical Information unless the package is licensed. CME's definition of historical is reportedly "more than eight hours after publication". [S16][S17]
- Whether personal research use of vendor-sourced historical CME data needs a direct CME licence or fee: Databento says no license is needed for T+1 historical unless you redistribute [S12]. A CME page saying this explicitly: NOT_FOUND.

## 4. Databento continuous symbology [S18]
- Format `[ROOT].[ROLL_RULE].[RANK]`, used with `stype_in=continuous`. Available on GLBX.MDP3. Not supported in the web portal. CONFIRMED_ON_PAGE
- `c` = calendar: offset from the nearest expiration (`.c.0` = front month). `n` = rank by open interest **as of the previous day's close**. `v` = rank by **previous day's trading volume**. CONFIRMED_ON_PAGE
- Example: `NG.c.0` pointed to October on 2022-09-28 and to November on 2022-09-29, after October expired. CONFIRMED_ON_PAGE
- Prices are **not back-adjusted**. CONFIRMED_ON_PAGE
- For this project, `MGC.v.0` (most volume) or `MGC.n.0` (most OI) can be used. Note that `MGC.c.0` would point at odd months (MGC lists only Feb/Apr/Jun/Aug/Oct/Dec, so the nearest listed month is used). An exact intraday roll timestamp for n/v: NOT_FOUND (implied daily, based on prior-day data).

## 5. MGC fees
- CME Non-Member Fee Finder, MGC (COMEX), CME Globex trade: **"Estimated fee per side*: $0.7"** ("Exchange fees are charged per side (both buy and sell side) per contract"). CONFIRMED_ON_PAGE [S19]. A separate clearing fee line: NOT_FOUND. The tool gives one estimated exchange fee.
- CME SER-9676 amended non-member fees for COMEX micro metals effective 2026-04-01. The figures were not readable (403/timeout). NOT_FOUND [S20]
- NFA assessment fee: **$0.01 per side** for futures as of 2026-07-01, rising to **$0.02 per side on 2027-07-01**. CONFIRMED_ON_PAGE [S21]. Note: for the 2025-05..2026-06 part of the study period the rate may have differed. The historical rate is NOT_FOUND here.
- NH투자증권 (NH Investment & Securities): no public page listing an overseas-futures per-contract commission for CME micro contracts was found. **NOT_FOUND**.
  - Related but different entity: a 2024-07-29 Metro Seoul article says **NH선물 (NH Futures)** charges USD 0.79/contract one-way for micro products (USD-settled), and USD 2.49 for regular/mini products. CONFIRMED_ON_PAGE [S22]. This is NOT NH투자증권 and may be outdated.

## 6. MGC contract specs (CME) [S23][S24]
- Contract unit: 10 troy ounces. CONFIRMED_ON_PAGE
- Minimum price fluctuation: **0.10 per troy ounce = $1.00** (tick value $1.00/contract). CONFIRMED_ON_PAGE
- Listed contracts: "Monthly contracts listed for any Feb, Apr, Jun, Aug, Oct, and Dec in the nearest 24 months". CONFIRMED_ON_PAGE
- Hours: Sun-Fri 6:00 p.m.-5:00 p.m. ET (5:00 p.m.-4:00 p.m. CT), with a 60-min daily break. Termination is the third-last business day of the contract month. Settlement is deliverable. CONFIRMED_ON_PAGE
- Most active: CME Volume & OI for trade date 2026-11-16 shows DEC 2026 with 326,370 volume / 104,128 OI, against a total of 336,469 / 120,126. FEB 2027 is next with 9,290 / 9,892. CONFIRMED_ON_PAGE [S24]. This single day shows the nearest even (bi-monthly) contract dominating. A CME statement of which months are "typically most active": NOT_FOUND.

## Sources
- [S1] https://databento.com/pricing#cme (CME tab; rendered in browser 2026-11-18: plan cards, compare table, $/GB dropdown, FAQ)
- [S2] https://databento.com/docs/faqs/usage-pricing-and-data-credits
- [S3] https://databento.com/datasets/GLBX.MDP3
- [S4] https://databento.com/blog/updates-to-subscription-pricing
- [S5] https://databento.com/blog/introducing-new-cme-pricing-plans
- [S6] https://databento.com/docs/api-historical/basics/metered-pricing
- [S7] https://databento.com/docs/api-reference-historical/metadata/metadata-get-cost
- [S8] https://raw.githubusercontent.com/databento/dbn/main/rust/dbn/src/record.rs
- [S9] https://databento.com/docs/schemas-and-data-formats/whats-a-schema ; https://databento.com/docs/schemas-and-data-formats/ohlcv ; https://databento.com/docs/schemas-and-data-formats/mbp-1
- [S10] https://databento.com/docs/standards-and-conventions/databento-binary-encoding
- [S11] https://databento.com/docs/schemas-and-data-formats/bbo
- [S12] https://databento.com/blog/introduction-market-data-licensing
- [S13] https://databento.com/docs/portal/live-data
- [S14] https://www.cmegroup.com/market-data/license-data/market-data-policy-education-center.html
- [S15] https://www.cmegroup.com/market-data/distributor/files/cme-group-data-licensing-policy-guidelines-historical-information-distribution.pdf (not readable)
- [S16] https://www.cmegroup.com/market-data/files/january-2026-market-data-fee-list.pdf (snippet only)
- [S17] https://www.cmegroup.com/market-data/files/schedule-5-to-the-ila-january-2026.pdf (snippet only)
- [S18] https://databento.com/docs/standards-and-conventions/symbology
- [S19] https://www.cmegroup.com/company/clearing-fees/fee-finder/product-fees.html?uniqueId=CMX-OMWOQRKBA5HF-FUT&venueTrans=globexTrade
- [S20] https://www.cmegroup.com/content/dam/cmegroup/notices/ser/2026/02/ser-9676.pdf (not readable)
- [S21] https://www.nfa.futures.org/faqs/members/nfa-assessment-fees.html
- [S22] https://www.metroseoul.co.kr/article/20240729500646
- [S23] https://www.cmegroup.com/markets/metals/precious/e-micro-gold.contractSpecs.html
- [S24] https://www.cmegroup.com/markets/metals/precious/e-micro-gold.volume.html
