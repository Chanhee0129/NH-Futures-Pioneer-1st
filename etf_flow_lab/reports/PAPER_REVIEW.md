# PAPER REVIEW — Disclosed Futures Exposure and Asynchronous Closing Valuation

Kang, H. G., Kim, D., & Sun, H. (2026). *Disclosed Futures Exposure and Asynchronous Closing Valuation: Evidence
from Korean Daily-Reset ETFs.* SSRN working paper 7263138. https://doi.org/10.2139/ssrn.7263138

Candidate published version (same three authors): *When NAV is marked after the ETF closes: Futures composition and
closing gaps.* Pacific-Basin Finance Journal 101 (2027), 103417. https://doi.org/10.1016/j.pacfin.2026.103417

## 0. Access status — read this first

| Source | Result (2026-11-29) |
|---|---|
| SSRN abstract page and PDF (Delivery.cfm) | **HTTP 403** to automated access |
| ScienceDirect article page | **HTTP 403**; Elsevier full-text API needs an institutional key (not used) |
| Crossref record of the SSRN DOI | **Read** — contains the full abstract |
| Crossref / OpenAlex / Semantic Scholar / Scopus for the PBFJ DOI | Metadata only (authors, affiliations, volume, 36 references); **no abstract** |
| Author pages, RePEc, preprint mirrors | none found |

**The full text of neither version was read.** Everything below that goes beyond the abstract is marked as our own
design. No sample period, ETF count, regression coefficient or table value of the paper is reported here, because
none could be read. Legal routes to the full text: download the SSRN PDF in a normal browser session (SSRN serves
working papers free to registered users), institutional ScienceDirect access, or a request to the authors
(Kang — Hanyang University Business School; Kim — Chung-Ang University; Sun — Hanyang University).

Relation between the two papers: same three authors (matching ORCIDs), different titles; the SSRN record was created
2026-08-14 and the PBFJ record 2026-10-30. OpenAlex automatically merges the SSRN DOI into the PBFJ work as its
green-OA copy, which suggests (but does not prove) that the PBFJ article is the published version. **What changed
between versions is unknown.**

## 1. What the abstract says (paraphrased from the Crossref record)

1. **Motivation.** The daily reset of leveraged and inverse ETFs implies a predictable end-of-day exposure
   adjustment, but not which instrument carries it out.
2. **Setting.** Korea's simultaneous launch of single-name leveraged and inverse ETFs.
3. **Data.** Official portfolio-composition files (creation baskets) matched to intraday prices of the ETFs, the
   underlying stocks and the corresponding single-stock futures.
4. **Descriptive result.** Published creation baskets route a large share of directional notional through futures,
   and that share differs across funds with the same underlying stock and the same leverage target.
5. **Central test.** Within stock-date cells: when futures move after the ETF and cash markets have closed, funds
   with greater leverage-weighted disclosed futures exposure show a more negative ETF-close-minus-official-NAV gap.
6. **Robustness.** Alternative specifications, subsamples and contract-roll exclusions (details not readable).
7. **Market level.** Accounting-implied reset pressure aligns more with futures returns than with cash-stock returns
   over part of the afternoon; this depends on the chosen window; execution-level hedge records are unavailable.
8. **Basis.** Quote-based post-close futures–cash adjustment looks similar in treated and untreated stocks.
9. **Conclusion.** Disclosed futures composition predicts cross-product differences in closing gaps created by
   asynchronous closes; the basis adjustment itself is not specific to treated stocks.

## 2. Analysis checklist (brief §3.1)

| Item | What is known | Status |
|---|---|---|
| Research question | Does disclosed futures composition explain cross-product ETF-close vs NAV gaps when futures trade after the cash/ETF close? | abstract |
| ETF sample | "single-name leveraged and inverse ETFs" from Korea's simultaneous launch | count/tickers UNKNOWN |
| Underlying stocks | Not named in the abstract. Public sources: the 2026-05-27 launch covered Samsung Electronics and SK hynix only | paper UNKNOWN, context from FSC |
| Data period | — | UNKNOWN |
| How composition was obtained | "official portfolio-composition files" (creation baskets) | vendor/portal UNKNOWN |
| Actual futures exposure definition | "disclosed futures exposure" | formula UNKNOWN |
| Leverage-weighted futures exposure | named in the abstract | formula UNKNOWN |
| ETF close vs official NAV | "gap between the ETF close and official NAV" | sign convention/units UNKNOWN |
| Cash vs futures close time | "futures move after the ETF and cash markets have already closed" | clock times not in abstract; KRX rules: cash 15:30, stock futures 15:45 (our source notes) |
| Stock-date fixed effects | "compares products within stock-date cells" | implementation UNKNOWN (likely stock×date FE or demeaning) |
| Rebalancing pressure estimate | "accounting-implied reset pressure" | formula UNKNOWN |
| Price and volume analysis | price alignment over "part of the afternoon" | volume not mentioned |
| Time-of-day results | window-dependent | UNKNOWN details |
| Roll-date exclusions | robustness check exists | rule UNKNOWN |
| Comparison stocks | "treated and untreated stocks" in the basis test | selection UNKNOWN |
| Robustness | alternative specs, subsamples, roll exclusions | details UNKNOWN |
| Limitations stated | no execution-level hedge records; window dependence | abstract |
| Profitability claim | none in the abstract | — |

Inference hints from the reference list (not evidence of method): Cameron–Gelbach–Miller (2008) wild cluster
bootstrap, Politis–Romano (1992) circular block bootstrap, LSEG 2026 data, nine KRX 2026 items, FSC 2026, KOFIA 2025.

## 3. Three categories (brief §3.1)

### (a) Verified by the paper (per its abstract)
- V1. Creation baskets route a large share of directional notional through futures; the share varies within the
  same underlying and leverage target.
- V2. Within stock-date cells, higher leverage-weighted disclosed futures exposure ↔ more negative ETF-close-minus-NAV
  gap, conditional on post-close futures moves; robust to roll exclusions.
- V3. Market-level reset pressure lines up more with futures than cash returns over part of the afternoon
  (window-dependent).
- V4. Post-close futures–cash basis adjustment is similar for treated and untreated stocks.

### (b) Not established causally by the paper
- That funds actually executed their reset hedges in futures (no execution records).
- That ETF reset flow moves futures prices (V3 is an alignment, window-dependent).
- That ETFs cause the post-close basis adjustment (V4 says it is not specific to treated stocks).
- Any tradable profit. V2 is a valuation-timing effect: official NAV marks futures at their later close, while the
  ETF's last trade happened earlier. A gap that exists only because the NAV uses a later price is **not** an
  arbitrage that can be captured at the ETF close.

### (c) Our new hypotheses (this project, NOT from the paper)
- **R0 (replication)**: on our own data, gap_{i,t} ≈ −FE_{i,t} × r^{post}_{s,t}, where FE is the disclosed futures
  notional per unit of NAV and r^{post} the underlying front-month futures return from 15:30 to 15:45 KST.
- **H1 (daily-reset flow)**: estimated reset demand L(L−1)·A·r, converted to futures contracts under execution-share
  scenarios and scaled by liquidity known at signal time, predicts the futures return from the signal time to the
  pre-auction close beyond plain momentum.
- **H2 (contract-roll flow)**: disclosed near-month futures holdings rolled by index rules (D-3..D, 25%/day) or fund
  rules (from D-3) predict the calendar spread (F_far − F_near) during and after the roll window.
- **H3 (LLM value)**: rule extraction from disclosures (rule parser ± GPT) adds information that changes H1/H2 inputs.

## 4. How the paper constrains this project
- Disclosed baskets ≠ fund positions ≠ executed trades. We treat the PDF as the *disclosed creation basket* and
  scale to fund level only under an explicit assumption (fund mirrors basket).
- Official NAV and the 15:45 futures close are **after** the ETF close: they can be used to *explain* a gap ex post
  (R0) but never as an input to a trading signal formed before 15:30.
- The paper's market-level evidence is weak by its own account (window-dependent), so H1 profitability is an open,
  a-priori unlikely question that must pass costs.
