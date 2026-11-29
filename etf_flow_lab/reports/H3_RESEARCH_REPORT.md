# H3 RESEARCH REPORT — does ETF reset pressure into the close reverse? (EXPLORATORY)

- **Version and status:** `efl-h3-explore-v1`, frozen with SHA-256 in `configs/h3_design.json` before any control
  or pre-listing data was examined. The status is **EXPLORATORY**: the treated post-listing window was already used
  by efl-design-v1, so nothing here can make a trading candidate.
- **Code:** `research/h3_reversal.py`.
- **Exact numbers:** `reports/phase2_tables.md`, generated from `artifacts/research/h3_results.json`.
- **Literature:** `reports/H3_LITERATURE_REVIEW.md`.

## Design
- **Hypothesis:** every listed fund's reset demand L(L−1)·AUM·r has the sign of the day's return. If that demand is
  a temporary liquidity shock, it should push the futures price in the day's direction into the close (15:20 →
  closing auction) and then reverse overnight or the next morning.
- **Identification:** difference-in-differences. AUM history is unavailable (no KRX key yet), so the treatment is the
  listing itself.
  - Treated: Samsung Electronics and SK hynix futures.
  - Controls: eight large-cap KRX stock futures with no single-stock leveraged ETF — POSCO홀딩스, 현대차, 신한지주,
    기아, 삼성SDI, KB금융, NAVER and LG에너지솔루션.
  - Periods: before the 2026-05-27 listing (2025-12-01 … 05-26) and after it (05-27 … 11-27).
- **Data:** NH DEMO continuous front-month 1-minute bars, read-only, unadjusted actual contract prices.
  - 10 stocks × 242 days, from 389 live API calls with no errors.
  - Used: **1,850 stock-days** (treated 194 pre / 214 post; controls 669 pre / 773 post).
  - Dropped: contract-switch days (LTD and LTD+1), and 200 non-switch days with a missing 15:19 or auction bar.
    These are mostly thin control stocks (about 5% of their days). The pre-registered rule drops such days rather
    than fill them.
- **Variables:**
  - r_sig = 15:19 price / previous auction − 1
  - press = auction / 15:19 price − 1
  - rev_on = next first-bar open / auction − 1
  - rev_am = the same, 60 bars after the open
  - rev_1d = the next day's 15:19 price / auction − 1

## Results
**1. No ETF-specific pressure at the close.**
- The press-on-r_sig slope is small and negative in every cell: controls −0.034 / −0.037, treated −0.014 / −0.017
  (pre / post).
- The DiD is **0.000**, 95% CI [−0.037, 0.037].
- The negative sign in every cell, treated and control, before and after, is a mechanical artefact: r_sig and press
  share the 15:19 price, so its bid–ask bounce enters both. It is not ETF flow.

**2. No ETF-specific reversal.**
- Six one-sided DiD tests in H3's direction (T2: reversal of the late move; T3: reversal of the day's move; each at
  three horizons).
- One-sided p from 0.22 to 0.83; **Holm-adjusted p = 1.0 for all six**.
- Four of the six point estimates have the wrong (positive) sign: T2 rev_on and all three T3. Every confidence
  interval includes zero.

**3. Strategies against the two controls (cost C3, 1 contract):**

| Strategy | Treated, post-listing | Comment |
|---|---|---|
| `S_MOM` momentum (15:19 → auction) | +4.3 bp gross, CI [−11, +21]; net C3 −32.5 bp | Same as before the listing |
| `S_REV` generic reversal (auction → next open) | +20.9 bp gross, CI [−43, +83]; net −14.8 bp | Control stocks after May also earn **+33 bp (CI [15, 53])**: a market-wide regime, not ETF flow |
| `S_H3` fade the day's move (auction → next open, θ = 0 / 1% / 2%) | −4.6 / −8.1 / −11.1 bp gross; all net C3 negative | |
| `S_H3` (auction → 60 min after open) | +38.4 / +38.1 / +45.1 bp gross, CIs from about −45 to +150; net C3 +1.6 / +1.5 / +8.5 bp per trade, but **total net C3 KRW negative** in every θ | Control stocks after May show the same +39 to +43 bp, so the treated stocks gain nothing over the market |

- The treated stocks' S_H3 result improved from strongly negative before the listing (−56 bp, CI [−115, −2]: fading
  the day's move lost money overnight) to about zero after it.
- The control stocks improved too (+8 → +17 bp). The extra treated improvement is within noise (T3 rev_on DiD
  +0.036, CI [−0.13, 0.21]).
- **Why the per-trade bp and the KRW totals disagree:** a trade's bp is relative to its own contract notional, while
  the KRW total is dominated by high-priced contracts, where a tick and the C3 cost are both larger in KRW. Both are
  reported.

## Verdict: **EXPLORATORY — NOT SUPPORTED**
- **Not found:** at the daily close → next-morning horizon, single-stock futures show no reversal that appears only
  after the leveraged ETFs listed, and no closing pressure either.
- **This is consistent with the literature's reasons for absent reversal** (H3_LITERATURE_REVIEW §6):
  - the flow is predictable and the baskets are published daily (sunshine trading);
  - creations and redemptions net it;
  - liquidity providers in the closing auction absorb it.
- **It does not contradict Zhao (2026)**, who measures a different object: reversal of pre-open news in the stocks,
  one day later.
- **Trading candidate:** none. NH DEMO is not eligible.

## Limits
- **AUM:** without AUM, the treatment is binary. Days with large reset notional cannot be told apart from small ones.
  H3-v2 should interact with L(L−1)·AUM·r / ADV once KRX data is available (H1-v2 builds that variable).
- **Sample length:** 6 months before and 6 after. The post period includes the 2026-07-16 FSC tightening and a much
  more volatile market (Samsung's r_sig standard deviation 4.4% → 5.9%).
- **Fill model:** auction prints are assumed fillable at the print (MOC/MOO), with C0–C4 charged on top. There is no
  auction fill model.
- **No re-tuning:** the design was not changed after the results; no variant was selected.
