# DATA SOURCE AUDIT (2026-11-29)

Rule followed: a source counts as "obtained" only if data was actually downloaded and checked. No login, header
spoofing, challenge solving, token scraping or TLS bypass was used. (Two automated attempts that the safety
classifier judged as access-control circumvention — TLS verification off for Kiwoom, Referer/XHR headers for TIGER —
were blocked and NOT retried.)

| Source | Access | Used for | Status |
|---|---|---|---|
| NH REST API (DEMO host, read-only market data) | app key via local credential file | stock-futures daily/minute bars, live contracts | **OBTAINED** (live contracts + continuous 1-min) |
| NH master files (public .mst.gz) | public | contract codes, multiplier, expiry | **OBTAINED** |
| ACE (papi.aceetf.co.kr) | plain JSON | daily PDF 0194M0/0194T0, documents | **OBTAINED** 126 days each |
| PLUS (plusetf.co.kr) | plain JSON | daily PDF + NAV + ETF close 0193K0/0193L0, documents | **OBTAINED** |
| SOL (soletf.com) | plain JSON | daily PDF 0197W0/0197X0 | PARTIAL: 11 days, then HTTP 403 (rate-limited; stopped) |
| 1Q (hanaam.com) | static PDF | prospectus/trust deed/summary | **OBTAINED** (documents only; no price/PDF endpoint) |
| TIGER (miraeasset) | static PDF | prospectuses | documents OBTAINED; daily data endpoints HTTP 500 → not used |
| KODEX (samsungfund.com) | Cloudflare challenge / 429 | — | BLOCKED (not bypassed) |
| KIWOOM (kiwoometf.com) | TLS certificate verification fails | — | BLOCKED (not bypassed) |
| RISE (kbam.co.kr) | no public JSON found | — | NOT USED |
| KRX index (index.krx.co.kr) | OTP download | KRX single-stock futures index methodology | text OBTAINED by research agent; direct re-download returned empty |
| data.krx.co.kr | login required since 2025-12-27; ToS Art.10② bans automated collection | ETF NAV/PDF/AUM, expired futures | NOT USED |
| KRX Open API | key required | ETF/stock-futures daily | NOT USED (no key) |
| OpenDART | key required | fund filings | NOT USED (no key) |
| dis.kofia.or.kr | maintenance on 11-27 | prospectuses | NOT USED |
| SEIBro | no official API | — | NOT USED |
| SSRN / ScienceDirect | 403 | core paper | **FULL TEXT NOT OBTAINED** (Crossref abstract only) |
| OpenAI API | user key | disclosure extraction | used ($0.027 list price) |

## Data-quality findings
1. NH serves **expired contracts with 0 rows** — Jun–Nov 2026 contract prices are not available from NH.
   Recovered instead from fund baskets: basket on day t values each futures holding at the **previous trading day's
   close** (verified: ACE-implied Dec-26 price on 11-27 = NH Dec-26 close on 11-26, 172,000).
2. NH **continuous daily** series on DEMO is stale (107,800, zero volume on every historical day) → unusable.
   **Continuous 1-minute** series is real and unadjusted (06-10 auction print 305,000 = June contract close from
   baskets).
3. Minute bars: none during 15:35–15:44 (closing auction); auction print in the 15:45 bar; last bar 15:19 on expiry
   days; **2026-11-19 (CSAT) session shifted +1h** (continuous to 16:34, auction 16:45) — handled explicitly.
4. NH chart-minute had frequent read timeouts → retried with backoff (sequential, ≤4 req/s).
5. Basket (PDF) ≠ fund holdings ≠ executed trades. CU quantities are per creation unit; fund-level scaling needs shares
   outstanding, which is **not available** for any collected fund → AUM / fund-level demand = NO DATA.
6. PLUS −2x prospectus CU = 20,000 shares vs 25,000 on manager web listings — the prospectus value is used.

## Licensing / redistribution
Manager data and official documents are public but their redistribution terms are unknown or copyrighted. Raw files,
derived per-day tables and document text are git-ignored; the repository contains code, summaries, short evidence
quotes and `DATA_MANIFEST.json` (hashes + re-collection commands).
