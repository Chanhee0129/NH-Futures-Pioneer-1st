# LITERATURE REVIEW — predictable institutional flow, leveraged-ETF rebalancing, rolls and closing prices

**Provenance.** Except for the core paper (see PAPER_REVIEW.md), the works below are cited from the analyst's
background knowledge of the published literature; their full texts were not re-read in this session. Bibliographic
details (volume/pages) should be checked before external use. Findings are summarised at the level the authors
themselves claim; none of them is used here as evidence of profitability in Korean single-stock futures.

## 1. Comparison table

| Topic | Work | Mechanism | Data needed | Method | NH applicability |
|---|---|---|---|---|---|
| Leveraged ETF rebalancing | Cheng & Madhavan (2009), *J. Investment Management* | Daily reset implies end-of-day trades proportional to L(L−1)·A·r, always in the direction of the day's move | AUM, leverage, intraday returns | Analytical derivation + simulation | Basis of our ΔE formula (H1) |
| Leveraged ETF rebalancing | Shum, Hejazi, Haryanto & Rodier (2016), *Review of Finance* | Rebalancing demand amplifies late-day volatility/returns | ETF AUM, intraday prices | Panel regressions on last-hour returns | Directly analogous to H1 |
| Leveraged ETF rebalancing (counter) | Ivanov & Lenkey (2018), *J. Financial Markets* | Late-day amplification is small once flows offset rebalancing and dealers net exposures | Flows + AUM + intraday prices | Regressions with flow adjustment | Warns that ΔE overstates net demand → include creations/redemptions (B3) |
| Portfolio-insurance analogy | Tuzun (2013), Federal Reserve FEDS WP | LETF rebalancing resembles portfolio insurance; amplifies momentum near close | AUM, returns | Event-style regressions | Same sign as momentum → H1 must beat B0 |
| ETF flow-induced trading | Ben-David, Franzoni & Moussawi (2018), *J. Finance* | Arbitrage/creation activity transmits non-fundamental demand to underlying | ETF ownership, flows | Panel with ownership instruments | Creation/redemption data (TIGER nav endpoint blocked; partial via PDF) |
| ETF arbitrage & predictability | Brown, Davies & Ringgenberg (2021), *Review of Finance* | Creations/redemptions reveal non-fundamental demand that later reverses | Daily share changes | Portfolio sorts | Shares outstanding needed (limited for our 6 ETFs) |
| ETF mispricing | Petajisto (2017), *Financial Analysts Journal* | Premiums/discounts partly stale-price artefacts of NAV timing | ETF price, NAV, iNAV | Cross-sectional dispersion | Supports reading closing gaps as timing artefacts (R0) |
| Predictable institutional trading | Brunnermeier & Pedersen (2005), *J. Finance* | Predictable forced trades invite front-running (predatory trading) | Theory | Model | Motivation for H1/H2; also implies the edge may be competed away |
| Predictable roll trading | Bessembinder, Carrion, Tuttle & Venkataraman (2016), *J. Financial Economics* | Pre-announced ETF futures rolls (USO) are absorbed with temporary price pressure and fast resiliency | Intraday futures by contract, roll calendar | Event study on roll days | Closest analogue to H2: spread pressure exists but is small and short |
| Index roll front-running | Mou (2011), SSRN WP "Limits to arbitrage and commodity index investment" | Goldman (GSCI) roll creates predictable spread moves that can be front-run | Contract-level futures, index roll schedule | Event study + trading strategy | H2 design (pre-roll vs during-roll spread), with transaction costs |
| Commodity index rolls | Stoll & Whaley (2010), *J. Applied Finance* | Index rolls have limited lasting price impact | Futures by contract | Event study | Prior for H2 effects being small |
| Closing price pressure | Cushing & Madhavan (2000), *J. Financial Markets* | Institutional demand at the close creates temporary pressure that reverses | Intraday prices, order imbalance | Regressions on close imbalance | Close-auction effects; our fills avoid the futures closing auction |
| Closing auctions | Kandel, Rindi & Bosetti (2012), *J. Financial Intermediation* | Closing call auctions improve price discovery at the close | Exchange data around auction introduction | Event study | Futures closing auction (15:35–15:45) cannot be modelled as continuous fills |
| Temporary price pressure & reversal | Campbell, Grossman & Wang (1993), *QJE*; Hendershott & Menkveld (2014), *JFE* | Liquidity-driven price pressure mean-reverts; intermediaries' inventory limits drive its size | Prices, volume, inventory | Volume-conditioned autocorrelation; state-space | H1/H2 "pressure vs reversal" directions |
| Fire-sale / flow pressure | Coval & Stafford (2007), *JFE*; Lou (2012), *RFS* | Flow-driven trades move prices and later reverse | Fund flows, holdings | Event studies, flow-based portfolios | Analogy for AUM-scaled H1 pressure |
| Index inclusion effects | Harris & Gurel (1986), *J. Finance* | Demand shocks from index changes move prices temporarily | Index changes | Event study | Methodological template for event windows |
| Futures–cash basis | MacKinlay & Ramaswamy (1988), *RFS*; Stoll & Whaley (1990), *JFQA* | Futures lead cash; basis mean-reverts within arbitrage bounds | Synchronous futures and cash prices | Lead-lag regressions, basis dynamics | Post-close basis (V4 of the core paper); we lack intraday cash prices from NH |

## 2. What the literature implies for this project
1. **H1 is momentum-signed by construction.** L(L−1) > 0 for +2x and −2x, so reset demand always has the sign of the
   day's move (Cheng & Madhavan). Any H1 test must show value *beyond* B0 momentum, and Ivanov & Lenkey show flows
   can offset much of the mechanical demand.
2. **H2 effects in other markets are real but small and short-lived** (Bessembinder et al.; Stoll & Whaley), and the
   front-running literature (Mou; Brunnermeier & Pedersen) implies competition. With two legs, each crossing a spread
   in a 1,000-KRW-tick (SK hynix) or 100-KRW-tick (Samsung) market, costs are a first-order obstacle.
3. **Closing gaps are mostly valuation timing** (Petajisto; core paper V2/V4) — they are explained by later futures
   prices that are not known at the ETF close, so they are not a trading signal at 15:30.
4. **No paper in this list establishes profitable trading of Korean single-stock futures on ETF flows.** We claim none.

## 3. Data requirements derived (feeds DATA_SOURCE_AUDIT.md)
| Need | Why | Status in this project |
|---|---|---|
| Daily PDF per ETF | disclosed futures exposure, contract month mix | 6 of 16 ETFs (ACE, PLUS, SOL) back to 2026-06 |
| Official NAV + ETF close | closing gap (R0) | PLUS (2 ETFs) direct; others not available without login |
| Shares outstanding / flows | B3 (creations/redemptions) | not available for collected ETFs (TIGER nav endpoint blocked) |
| Intraday futures by contract | H1 returns, H2 spreads | NH: live contracts + continuous front month; expired months unavailable |
| Intraday cash prices | basis, spot-index returns | not available from NH; KRX data needs login |
