# PHASE 2 REPORT — Data Recovery & Structural Alpha Research (2026-11-29)

**Scope and constraints**
- Kept as they were: the frozen R0/H1/H2 study (efl-design-v1), its forward protocol and every Phase 1 artifact.
  Nothing in `artifacts/data/nh/`, `configs/research_design.json` or the Phase 1 results changed.
- New work runs under its own versions: `efl-h3-explore-v1`, `efl-h1v2-design-v1` and `efl-h2v2-design-v1`,
  each frozen with SHA-256.
- Every result from an already-evaluated window is labelled exploratory.
- **0 LLM API calls** this phase; the GPT extraction results are reused unchanged.
- **0 NH REAL / DEMO orders.** NH was used only through read-only market-data calls: 389 live calls, 0 errors.
- No paid data. No login and no access workaround. The KRX key is the user's action.
- Exact numbers: `reports/phase2_tables.md`, generated from the result JSON files.

> **Update (Phase 3, same day):** items 2, 4 (official prices), 5 and 6 were run on data.go.kr data. See
> PHASE3_REPORT.md. The table below is the Phase 2 state as committed in b4f98dd.

## Status of the 10 requested items
| # | Item | Status | Result |
|---|---|---|---|
| 1 | KRX Open API fields and history (ETF, stock futures (유가), 유가증권) | **DONE (public spec)** | Fields confirmed incl. NAV, 순자산총액, 상장좌수, 정산가, 미결제약정; history from 2010-01-04; 10,000 calls/day; T+1 08:00. KRX_DATA_ACCESS.md §1 |
| 2 | ETF AUM, NAV, listed shares; net creations from Δshares | **WAITING FOR USER KEY** | Collector, normalizer (`net_creation_krw = Δshares × NAV`, integer-CU check) and tests are ready. No data without a key, so no number is reported. Note: shares at close lag creations by about T+1 |
| 3 | 16-fund historical PDF via an official KRX path | **NOT AVAILABLE** | The Open API has no PDF service (FAQ #13). Screen [13108] needs login and its terms ban automated collection. Remaining paths: manual download, or paid data (not done) |
| 4 | Expired contracts' actual daily prices vs basket-implied prices | **VERIFIED (NH)**, KRX settle comparison pending | NH's continuous 1-minute series contains expired front months. **207 / 207 day-pairs match exactly**, across 12 expired contracts (Jun–Nov 2026, both stocks). Basket on day t = front-month **closing auction price** of t−1. Whether that equals the official KRX closing or settlement price needs the KRX key |
| 5 | H1-v2 with actual fund size | **DESIGNED, DATA PENDING** | `configs/h1v2_design.json`: demand = Σ L(L−1)·AUM_{t−1}·r_T·futures share / (F·10), vs 20-day ADV. Historical part exploratory; **confirmatory only on forward data from 2026-11-30** |
| 6 | More H2 roll events | **DESIGNED, DATA PENDING** | NH cannot add events (no expired far legs). KRX stock futures give every month since 2010, so all post-listing rolls get both legs plus up to 197 pre-listing rolls per stock (2010-01 … 2026-05) and 8 control stocks for a DiD (`configs/h2v2_design.json`) |
| 7 | H3: transient futures demand shock → reversal | **EXPLORATORY — NOT SUPPORTED** | Literature verified (H3_LITERATURE_REVIEW.md). DiD on 10 stocks × 242 days: no ETF-specific closing pressure (DiD 0.000, CI [−0.037, 0.037]) and no ETF-specific reversal (all 6 Holm p = 1.0). H3_RESEARCH_REPORT.md |
| 8 | Momentum and generic reversal as controls | **DONE** | `S_MOM` and `S_REV` reported in every cell. Generic reversal in **control** stocks after May is the only significant gross effect (+33 bp, CI [15, 53]), and it is not ETF-specific. No arm is positive after C3 in KRW |
| 9 | Legal routes to the paper's full text | **IDENTIFIED** | SSRN 7263138 is free green OA (submitted version, different title); the published PBFJ version is subscription. Routes: browser download (possibly a free SSRN account), library, ILL, author request. PAPER_ACCESS.md |
| 10 | Website | **DONE** | New page 10 "Phase 2" (`#/phase2`). It shows only whether a key is present, never the key; the order endpoint is still 403 |

## What the user needs to do to unlock items 2, 5 and 6
1. Apply for a KRX Open API key at openapi.krx.co.kr.
2. Apply for 3 services: **ETF 일별매매정보**, **주식선물(유가) 일별매매정보**, **유가증권 일별매매정보**. Approval is
   batched on business days from 09:00, so the earliest is 2026-11-30.
3. Write the key to `secrets/krx.env` as `KRX_AUTH_KEY=...`.
4. Run the commands in KRX_DATA_ACCESS.md §5.
- **Faster partial option:** data.go.kr 금융위원회_증권상품시세정보 (automatic approval) gives AUM, NAV and listed
  shares. It is enough for H1-v2, but not for H2-v2.

## Conclusions so far
- **Prices:** the basket-implied contract prices used in Phase 1 are exact NH closing-auction prices. The H2 events
  and the R0 inputs built from them are therefore not approximations.
- **Mechanism:** the strongest version of the structural-flow idea testable without AUM (H3) finds no
  ETF-specific effect in futures prices. This matches the literature's prediction for predictable, published flows.
- **Trading:** no new trading candidate. NH DEMO stays ineligible, and any future candidate still needs Gate 4 on
  forward data plus the user's separate written approval.
