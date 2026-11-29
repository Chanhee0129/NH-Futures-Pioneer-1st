# Source notes — core paper access (collected 2026-11-29)

Access result: **full text NOT obtained.**
- SSRN abstract page, Delivery.cfm PDF links: HTTP 403 (automated access blocked).
- ScienceDirect article page: HTTP 403; Elsevier full-text API needs a key (not used).
- Readable: Crossref record for 10.2139/ssrn.7263138 (contains the abstract text), Crossref/OpenAlex/Semantic
  Scholar/Scopus metadata for 10.1016/j.pacfin.2026.103417 (no abstract, 36 references).

## Bibliographic facts (Crossref / OpenAlex)
| Item | SSRN working paper | Pacific-Basin Finance Journal |
|---|---|---|
| Title | Disclosed Futures Exposure and Asynchronous Closing Valuation: Evidence from Korean Daily-Reset ETFs | When NAV is marked after the ETF closes: Futures composition and closing gaps |
| Authors | Hyoung Goo Kang, Donghyun Kim, Han Sun | same three authors |
| Affiliations (OpenAlex) | — | Hanyang Univ. (Kang, Sun), Chung-Ang Univ. (Kim) |
| Record created | 2026-08-14 | 2026-10-30; Vol. 101, article 103417 (issue 2027-01) |
| OA | OpenAlex lists SSRN as green-OA location | publisher version not OA |

Relation: same authors, different titles; OpenAlex merges the SSRN DOI into the PBFJ work automatically.
No author statement on what changed between versions was readable → **UNKNOWN**.

## Abstract content (paraphrase of the Crossref abstract)
1. Daily reset of leveraged/inverse ETFs implies a predictable end-of-day exposure adjustment, but not which
   instrument executes it.
2. Setting: Korea's simultaneous launch of single-name leveraged and inverse ETFs.
3. Data: official portfolio-composition files (creation baskets / PDF) matched to intraday prices of ETFs,
   underlying stocks and matching single-stock futures.
4. Descriptive: creation baskets route a large share of directional notional through futures; the share differs
   across funds with the same underlying and same leverage target.
5. Central test: within stock-date cells, when futures move after the ETF/cash close, funds with greater
   leverage-weighted disclosed futures exposure show a more negative ETF-close-minus-official-NAV gap.
6. Robust to alternative specifications, subsamples and contract-roll exclusions (details unknown).
7. Market level: accounting-implied reset pressure aligns more with futures than cash returns over part of the
   afternoon; window-dependent; execution-level hedge records unavailable.
8. Quote-based post-close futures–cash basis adjustment is similar in treated and untreated stocks.

## Unknown (do not guess)
ETF count/tickers, sample period, exact exposure formula, gap definition/sign convention, regression form,
clustering, coefficient magnitudes, t-stats, volume results, roll-exclusion rule, control-stock selection.
Reference list hints (not evidence of method): Cameron–Gelbach–Miller (2008), Politis–Romano (1992), LSEG 2026,
KRX 2026 (9 items), FSC 2026, KOFIA 2025.

## Regulatory context found outside the paper (secondary unless marked OFFICIAL)
- FSC 2026-05-15 (OFFICIAL, fsc.go.kr/no010101/86910): single-stock leveraged/inverse products to list from 5/27;
  names may not use "ETF"; basic deposit 10m KRW + KOFIA education.
- SBS Biz 2026-05-22: 18 products (16 ETFs + 2 ETNs) on Samsung Electronics and SK hynix, 2x daily, holding
  stocks and stock futures.
- FSC 2026-07-24 (OFFICIAL, fsc.go.kr/no010101/87403): new listings halted from 7/16; basic deposit 30m KRW cash
  from 7/31; stronger LP premium/discount management from 8/19; trading unit expansion under discussion.
- Secondary: LP closing gap limit 3%→2%; trading lot 1→20 shares (timing unverified); 8/28 regulators asked
  managers to spread rebalancing away from the close (namu.wiki, unverified).
- Secondary/unverified: ETF.com commentary on 15:30 ETF close vs 15:45 futures close; June 2026 closing
  dislocations (ACE SK hynix leveraged).
