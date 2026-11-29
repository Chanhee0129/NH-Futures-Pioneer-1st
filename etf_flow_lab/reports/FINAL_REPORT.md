# ETF Flow Lab — FINAL REPORT (Track 2, 2026-11-29)

**ETF 공시 및 운용 규칙에 기반한 구조적 선물 수급 예측과 투자 전략 발굴**
Disclosure-Aware Futures Alpha Discovery on Korean single-stock leveraged/inverse ETFs (Samsung Electronics,
SK hynix).

## 0. Bottom line
| Gate | Verdict |
|---|---|
| G1 Data ready | **DATA LIMITED** — 6/16 funds have daily baskets, 2/16 have NAV+close, no AUM/flows anywhere, expired futures only via baskets |
| G2 Mechanism | **PARTIAL** — the paper's closing-gap mechanism is replicated (slope −0.82, R² 0.66); reset flow (H1) and roll flow (H2) show no price effect |
| G3 LLM value | **LIMITED** — rule parser + gpt-6-luna is the most accurate extractor (97.9%, 0 critical errors), but no strategy input changes |
| G4 Trading candidate | **FAILED → NO-GO**. No strategy goes to NH DEMO. 0 REAL / 0 DEMO orders were sent. |

## 1. The core paper — what it says and what we reproduced
Kang, Kim & Sun (SSRN 7263138; published version candidate PBFJ 103417, same authors). **Only the abstract could be
read** (SSRN and ScienceDirect return 403 to automated access). Abstract claims: creation baskets route a large,
fund-varying share of directional notional through futures; within stock-date cells, higher leverage-weighted
disclosed futures exposure → more negative ETF-close-minus-NAV gap when futures move after the cash close; market-level
reset pressure aligns with futures over part of the afternoon (window-dependent); basis adjustment not specific to
treated stocks. No profitability claim. (PAPER_REVIEW.md)
Our replication on PLUS 0193K0/0193L0, 120 days: within-date slope −0.821 [−0.974, −0.669], block bootstrap
[−1.04, −0.72], R² 0.66; robust to roll-window exclusion and basket timing; pre-close placebo −0.36 (R² 0.12).
Fund-level futures exposure varies 0.67–1.57 for +2x funds with the same underlying. (PAPER_REPLICATION_REPORT.md)

## 2. ETFs and NH futures obtained
16 ETFs (8 managers, all listed 2026-05-27; 14 × +2x, 2 × −2x) in `ETF_UNIVERSE.csv`. Data collected for ACE
(0194M0, 0194T0), PLUS (0193K0, 0193L0), SOL (0197W0, 0197X0; 11 days before HTTP 403). Blocked/not used: KODEX
(Cloudflare), KIWOOM (TLS failure), TIGER (500), RISE/1Q (no endpoint). NH: Samsung A11…, SK hynix A50…; live
Dec-26/Jan-27/Feb/Mar/Jun/Sep contracts and the continuous front month (`NH_FUTURES_MAPPING.csv`).

## 3. History available
Baskets 2026-05-27 … 11-27 (126 days); PLUS NAV/close 120 usable days; NH continuous 1-minute 2026-05-04 … 11-27
(141 days, both stocks); Dec-26 daily from 2025-12-12; expired Jun–Nov contracts: 0 rows on NH (recovered daily
closes from baskets on held days). NH continuous *daily* on DEMO is stale and unusable. (DATA_COVERAGE_REPORT.md)

## 4. Local LLM
Installed models only; Qwen3-8B Q4_K_M on the GPU (portable Ollama, started for the benchmark and stopped): 86.5%
alone, 96.9% with the rule parser, 2 critical errors, quotes match the page only 51–59%. (LOCAL_MODEL_BENCHMARK.md)

## 5. Flash / Opus / Terra / Sol
Not used. Escalation trigger (a critical error by gpt-6-luna on an eval case) never fired: 0 critical errors.

## 6. External LLM API cost
gpt-6-luna only: 16 calls, 225,415 input / 12,085 output tokens, **$0.0269 at list price** ($0.10 / $0.50 per 1M).
Free-token status: UNVERIFIED (a project key cannot read it); user-approved pilot cap $0.50. Project cumulative
$1.9886 of $50 (incl. $1.9617 from Futures Alpha Graph). Claude Code development usage is separate and not an API
cost of this project. (`LLM_COST_LEDGER.json`, `LLM_ROUTING_POLICY.json`)

## 7. H1 — daily reset flow
Reset demand is momentum-signed for every listed fund (L(L−1) > 0). Out of sample the 15:00 return does not predict
15:01→15:33 futures returns (test rank IC −0.17 / −0.38) and the liquidity-scaled pressure proxy adds nothing
(t ≈ 0.7). All arms lose on validation and test, gross and net; Holm p = 1.0. AUM history missing → B3/Proposed not
evaluated. (REBALANCING_RESEARCH_REPORT.md)

## 8. H2 — contract roll flow
Rules verified: futures-index funds roll D-3..D at 25%/day (KRX method; PLUS −2x actually rolls ahead of its index);
ACE from D-3; PLUS +2x from D-2; others unknown. 9 events with actual two-leg spreads: mean +3 bp, CI [−22, +30];
calendar spread trade negative gross and net. DATA LIMITED. (ROLL_RESEARCH_REPORT.md)

## 9. Value beyond price momentum
None found: B1/B2 (flow-scaled) do not beat B0 and B0 itself does not work out of sample.

## 10. Real contribution of the LLM
Better extraction (+3.1 pp, 0 critical errors, finds "next or deferred month" for 1Q), identical research results
with or without it. (LLM_CONTRIBUTION_REPORT.md)

## 11. After real costs
C1–C4 all negative for every H1 arm on validation/test and for H2. Round-trip C3 cost ≈ 3.2 ticks (Samsung 100 KRW,
SK hynix 1,000 KRW ticks) — larger than any measured edge. (`BACKTEST_COMPARISON.csv`)

## 12. NH DEMO
**Not eligible.** Order endpoint blocked server-side (`trading/order_guard.py`, HTTP 403); no order code path exists.

## 13. Tests
`pytest etf_flow_lab/tests` → **38 passed**: finance math (±2x reset, netting, CU scaling, contract arithmetic,
roll neutrality, spread P&L, costs), data integrity (basket timing vs NH, no look-ahead, auction-window and
expiry handling, missing ≠ 0), LLM safety (schema, injected fields, untrusted-document wrapper, cost caps, worst-case
reservation, monitor has no LLM path), order blocking (guard + HTTP 403), Playwright 9-page check (no console
errors, no horizontal overflow at 1440 px, filters, graph, evidence highlight, 403 on order).

## 14. Website
`etf_flow_lab\.venv\Scripts\python -m etf_flow_lab.web.app` → **http://127.0.0.1:8792** (8791 was already used by
another session's Futures Alpha Graph server, left untouched; set `EFL_PORT` to change).

## 15. Screenshots and reports
`etf_flow_lab/reports/screenshots/*.png` (9 pages + evidence + backtest tab), `browser_check.json`; all reports in
`etf_flow_lab/reports/`.

## 16–17. Git
Branch `research/track2-etf-flow-lab` (see README for the commit hash; push result in the session summary).

## 18. Why it failed and what next
- Data, not the idea, is the binding constraint: no AUM/flows (needs KRX Data Marketplace login or KRX Open API key —
  user decision), only 2 funds with NAV, expired-contract intraday history absent on NH.
- The economics are adverse: reset demand is momentum, competed by LPs/arbitrageurs who see the same baskets; the
  roll is spread over 3–4 days and the far month is thin; tick costs dominate.
- Next: (1) run the frozen forward protocol (FORWARD_TEST_PROTOCOL.md) to observe the Dec/Jan rolls with both legs
  intraday; (2) with a KRX Open API key, add AUM, shares outstanding and creations/redemptions for all 16 funds and
  re-run B1–B3 as a new pre-registered version; (3) obtain the paper's full text legally (browser download / library)
  to align R0 with the authors' exact specification; (4) study the closing-auction mechanism (where reset trades
  actually execute) only once auction-level data and a fill model exist.

## Phase 2 addendum (2026-11-29) — see PHASE2_REPORT.md
Sections 0–18 above are unchanged.

**Price cross-check.**
- Basket-implied contract prices equal NH's actual closing-auction prices on 207/207 day-pairs.
- This covers 12 expired contracts.

**H3 (exploratory).**
- Leveraged-ETF reset pressure into the close, and its reversal, were tested by difference-in-differences: 2 treated
  vs 8 control stock futures, before and after the 2026-05-27 listing, 1,850 stock-days.
- Result: NOT SUPPORTED. Holm p = 1.0 for all six reversal tests.
- Controls: momentum and generic reversal. Neither is profitable for the treated stocks after C3.

**AUM-sized H1-v2 and KRX-based H2-v2.**
- Both are pre-registered.
- Both wait for the user's KRX Open API key; the steps are in KRX_DATA_ACCESS.md.

**Unavailable or identified.**
- The 16-fund historical PDF has no official automated path.
- The paper's SSRN version is free green open access (submitted version).

**Activity this phase.** 0 LLM API calls, 0 NH orders.

## Phase 3 addendum (2026-11-29) — see PHASE3_REPORT.md
**Data.** data.go.kr (KRX key valid, but service approval pending):
- 16 ETFs with NAV, AUM, listed shares and volume from 2026-05-27.
- Every stock-futures month for 10 stocks from 2020-01-02. The API's history starts there.

**Prices.** 256 basket-implied contract prices match the official close and settlement exactly, including all 207
pairs checked against NH.

**H1-v2.**
- Reset demand always has the sign of the day's return.
- AUM/liquidity-scaled demand adds statistical information for Samsung only (E3, Holm p 0.018 / 0.033).
- No arm is profitable after C3. Verdict: PARTIAL, exploratory.

**H2-v2.**
- 797 roll events, 12 of them actual post-listing ETF rolls.
- No ETF-specific calendar-spread effect (−20 bp, CI [−51, +10]).
- Open interest moves to the next month much earlier (near-month share at D−2 −0.18, t −9.4).
- The spread trade loses after costs.

**R0 extension.** The closing-gap slope holds for the Samsung funds, now including ACE: pooled −0.87,
CI [−0.99, −0.76]. The SK hynix funds fail the placebo check.

**H3.** NOT SUPPORTED stands; H3-v2 finds no scaling with AUM.

**Activity this phase.** 0 LLM calls, 0 NH orders.
