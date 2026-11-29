# H3 LITERATURE REVIEW — does mechanical futures demand reverse? (Phase 2, item 7)

**H3**: the daily-reset demand of single-stock leveraged/inverse ETFs (and their roll trades) is a temporary,
non-informational futures demand shock. It moves the futures price in the day's direction into the close, and this
move reverses afterwards (overnight / next morning / after the roll window).

Every reference below was resolved on Crossref (or OpenAlex where noted) with matching authors, year and venue.
Findings tagged **[abstract]** were read in the abstract. Findings tagged **[recall]** are from memory of the paper,
were **not** re-read here, and must be checked against the PDF before they are quoted.

## 1. Theory: why a mechanical shock should reverse
| Paper | DOI | Relevance |
|---|---|---|
| Grossman & Miller (1988), J. Finance 43 | 10.1111/j.1540-6261.1988.tb04594.x | Liquidity providers absorb an imbalance for a price concession that reverts when the final counterparties arrive [recall] |
| Campbell, Grossman & Wang (1993), QJE 108 | 10.2307/2118454 | Returns are more negatively autocorrelated after high-volume (non-informational) days [recall] |
| Brunnermeier & Pedersen (2005), J. Finance 60 | 10.1111/j.1540-6261.2005.00781.x | Predators trade ahead of a forced trader and then unwind, causing overshoot then reversal [recall] |
| Admati & Pfleiderer (1991), RFS 4 | 10.1093/rfs/4.3.443 | "Sunshine" (pre-announced) liquidity trades attract liquidity, so impact and reversal are small [recall] |
| Hendershott & Menkveld (2014), JFE 114 | 10.1016/j.jfineco.2014.08.001 | Inventory-driven price pressure decays with a half-life of about a day [recall] |
| Nagel (2012), RFS 25 | 10.1093/rfs/hhs066 | Short-term reversal returns are the return to liquidity provision and rise with volatility [recall] |

## 2. Leveraged-ETF rebalancing
| Paper | DOI | Relevance |
|---|---|---|
| Tuzun (2013), Fed FEDS 2013-48 | 10.17016/feds.2013.48 | A 1% index move triggers about USD 1.04bn of price-insensitive rebalancing that moves prices, especially in 2008–09 and 2011 [abstract] |
| Shum, Hejazi, Haryanto & Rodier (2016), Rev. Finance 20 | 10.1093/rof/rfv061 | Rebalancing amplifies last-hour moves and volatility, mainly in volatile periods [recall] |
| Ivanov & Lenkey (2018), J. Fin. Markets 41 | 10.1016/j.finmar.2018.09.001 | Creations and redemptions largely offset the rebalance, so net flow and amplification are much smaller than gross estimates. **Reason reversal may be absent: netting** [recall] |
| Barbon, Beckmeyer, Buraschi & Moerke (2021), SSRN | 10.2139/ssrn.3925725 | LETF rebalancing plus option-dealer imbalances predict end-of-day returns, which then reverse [recall] |
| Baltussen, Da, Lammers & Martens (2021), JFE 142 | 10.1016/j.jfineco.2021.04.029 | Hedging demand (incl. LETF) drives last-half-hour market momentum [recall] |
| Ben-David, Franzoni & Moussawi (2018), J. Finance 73 | 10.1111/jofi.12727 | ETF arbitrage adds non-fundamental, mean-reverting noise to underlying prices [recall] |
| Bogousslavsky & Muravyev (2023), J. Fin. Markets 66 | 10.1016/j.finmar.2023.100852 | Closing-auction institutional flow creates closing-price pressure that partly reverts [recall] |

## 3. Roll / expiry / index-event flows
| Paper | DOI | Relevance |
|---|---|---|
| Bessembinder, Carrion, Tuttle & Venkataraman (2016), JFE 121 | 10.1016/j.jfineco.2016.02.011 | Around the predictable USO roll, liquidity and resiliency **improve** and there is no systematic predation; impact is temporary [abstract] |
| Mou (2010), SSRN | 10.2139/ssrn.1716841 | GSCI ("Goldman") roll has price impact; front-running earned high Sharpe ratios 2000–2010, falling with arbitrage capital [abstract] |
| Stoll & Whaley (1987), FAJ 43; (1991), FAJ 47 | 10.2469/faj.v43.n2.16; 10.2469/faj.v47.n1.58 | Expiration-day volume and price effects with partial next-open reversal; small magnitudes [recall] |
| Harris & Gurel (1986), J. Finance 41 | 10.1111/j.1540-6261.1986.tb04550.x | Index-inclusion demand shock reverses within about two weeks [recall] |
| Etula, Rinne, Suominen & Vaittinen (2020), RFS 33 | 10.1093/rfs/hhz054 | Month-end liquidity needs cause temporary price pressure [abstract] |
| Coval & Stafford (2007), JFE 86 | 10.1016/j.jfineco.2006.09.007 | Flow-driven fire sales and purchases reverse over months [recall] |
| Baltussen, van Bekkum & Da (2019), JFE 132 | 10.1016/j.jfineco.2018.07.016 | Index autocorrelation turned negative as indexing and index derivatives grew [recall] |

## 4. Korea
| Paper | DOI | Relevance |
|---|---|---|
| Lee & Kim (2018), Hitotsubashi J. Econ. (OpenAlex W2902037257; not in Crossref) | 10.15057/29713 | Korean LETF rebalancing, done partly in futures that close after stocks, affects the next day's **close-to-open** returns [abstract]. Closest prior evidence for the overnight channel |
| **Zhao (2026), SSRN "Preying on Leveraged ETFs"** | 10.2139/ssrn.7229918 | Samsung and SK hynix, after the 2026 listings: pre-open news is reversed one day later, with no such pattern in control stocks. Unrefereed. **Closest to H3**; our DiD is an independent check of a similar claim on futures [abstract] |
| Lin, Nguyen & Wang (2026), KJFS 55(5) | 10.26845/kjfs.2026.10.55.5.441 | Single-stock LETFs on Samsung and SK hynix: little persistent abnormal return, higher volatility and downside risk [abstract] |
| Yoon (2026), KJFS 55(4) | 10.26845/kjfs.2026.8.55.4.337 | Simulation: closing rebalance creates directional distortion; model only [abstract] |
| Kim, Lee & Kang (2015), J. Deriv. Quant. Stud. 23 | 10.1108/jdqs-03-2015-b0002 | Korean LETFs and volatility; the abstract gives no result |
| Kim, Nam & Kim (2008), SSRN | 10.2139/ssrn.1099170 | KOSPI 200 expiration effects (abstract not available through the API) |
| Kang (2026), SSRN | 10.2139/ssrn.7415639 | A fixed-notional reset would cut direct rebalance orders to about 46.7% [abstract]. Design context |
| Kim & Kang (2026), SSRN; Kim, Hwang & Kang (2025), KJFS; Yang (2026), SSRN | 10.2139/ssrn.7610937; 10.26845/kjfs.2025.12.54.6.471; 10.2139/ssrn.7158999 | Context: cost of leverage, ETF liquidity, sector correlation around the 2026 listings and the 2026-07-16 FSC tightening [abstract] |

## 5. Controls a test of H3 must beat
- **Generic short-term reversal**: Lehmann (1990, QJE, 10.2307/2937816), Jegadeesh (1990, J. Finance,
  10.1111/j.1540-6261.1990.tb05110.x), and Nagel (2012). Our `S_REV` (fade the late move) is the daily version.
- **Time-series and intraday momentum**: Moskowitz, Ooi & Pedersen (2012, JFE, 10.1016/j.jfineco.2011.11.003) and
  Gao, Han, Li & Zhou (2018, JFE, 10.1016/j.jfineco.2018.05.009). Our `S_MOM` is the momentum control.
- **Overnight vs intraday split and time of day**: Lou, Polk & Skouras (2019, JFE, 10.1016/j.jfineco.2019.03.011) and
  Heston, Korajczyk & Sadka (2010, J. Finance, 10.1111/j.1540-6261.2010.01573.x). These are why H3 is tested as a
  **difference-in-differences against control stocks**: overnight reversal common to all stocks is not ETF flow.
- **Calendar**: contract-switch days are excluded. Expiry and month-end effects (Stoll–Whaley, Etula et al.) are common
  to treated and control stocks, so the DiD removes them.

## 6. What the literature predicts for this market
- Pressure should exist: the flow is price-insensitive and same-signed for every fund, since L(L−1) > 0.
- Reversal should be **small or absent** when the flow is predictable and published daily. Here the baskets are
  public every morning (Admati–Pfleiderer; Bessembinder et al.).
- Creations and redemptions also net part of the flow (Ivanov–Lenkey).
- Front-runners can move the pressure **before** the close (Zhao; Mou). The reversal may then appear inside the day
  instead of overnight.
- Any reversal should be larger on volatile days (Nagel), which is why |r| thresholds are reported.

## Not verified
- Cheng & Madhavan (2009), the J. Investment Management version: found only as an OpenAlex SSRN record without a DOI.
- A journal version of Barbon et al. or of Mou.
- A separate 1990 Stoll–Whaley expiration paper.
- Every **[recall]** finding above.
