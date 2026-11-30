# Financial Knowledge Base for Korean Futures Factor Research

Purpose: the economic mechanisms a quant researcher needs before proposing or judging factors on KRX futures. It covers principles and the reasons behind them. It is not a set of ready-made strategies. Paper IDs (P01-P36) refer to PAPER_EVIDENCE.csv / LITERATURE_REVIEW.md. Exchange facts were checked on KRX pages on 2026-11-30 where marked "KRX-verified"; anything not checked is marked UNVERIFIED. Contract terms change, so check the current KRX specification before relying on any number.

Notation: S = spot (index level, bond price, or exchange rate), F = futures price, r = domestic (KRW) risk-free rate, q = dividend yield, T = time to expiry in years.

---

## A. Equity index futures (KOSPI200, KOSDAQ150, mini KOSPI200)

### A1. Cost of carry and fair value
- A long futures position replicates a long spot position financed with borrowed money, minus the dividends the futures holder does not receive. No-arbitrage fair value is therefore spot grown at the financing rate minus the dividend yield over the contract's life: F = S·exp((r − q)T), or in discrete form F ≈ S·(1 + r·T) − (dividends expected before expiry).
- Basis = F − S. With r above the dividend yield the basis is positive (contango); when large dividends fall before expiry, the theoretical basis can be negative.
- Korean dividend seasonality matters. Historically most KOSPI200 companies paid annual dividends with a December record date, so the December contract embedded most of the year's expected dividends and its theoretical basis differed sharply from other quarters. Recent Korean corporate-governance reforms let many firms set the record date after the annual meeting (around February-April); the exact current pattern is UNVERIFIED and should be measured from data, not assumed.
- Implied dividend (or implied carry) = what the observed futures price says about expected dividends given the financing rate. It is the equity version of carry in P22.

### A2. Mispricing and arbitrage bands
- Index arbitrage (buy the cheap leg, sell the rich one, hold to expiry) needs trading the whole basket, paying spot-side taxes and fees, borrowing stock for the short-spot side and financing margin. These costs create a band around fair value inside which deviations are not arbitrageable (P14).
- Deviations are persistent and grow with time to maturity (P14). In Korea, KOSPI200 mispricing moves with investor sentiment and widens in high volatility and under short-sale restrictions, because arbitrage is harder then (P29). Korea's stock short-selling ban (late 2023 to early 2025; exact dates should be checked) is such a regime.
- Research use: the deviation of the basis from carry-implied fair value is a *state variable* (hedging pressure, sentiment, dividend revisions), not a free lunch. Its sign and meaning depend on the regime.

### A3. Expiry effects
- KOSPI200 futures expire on the second Thursday of the contract month, with final settlement the next day (KRX-verified via search of the KRX page). March, June, September and December expiries coincide with options expiries ("quadruple witching" days), when index-arbitrage unwinds can move spot prices near the close.
- Around expiry, liquidity migrates from the front to the next contract (the roll). Roll timing, the calendar spread at the roll and the price at which positions are rolled are a recurring cost and a source of noise in continuous series. Back-adjusted continuous series must be built without look-ahead.

### A4. Foreign and institutional flows
- Futures are the cheapest instrument for expressing a view on the Korean market, so information tends to appear in futures first: KOSPI200 futures led the cash index intraday (P27; international parallel P15).
- Investor-type data show foreign institutions' futures trades have the largest permanent price impact, domestic individuals the smallest (P28). KRX publishes daily net buying by investor type, which makes flow a natural, economically grounded state variable.
- Flows are partly hedging (e.g., foreign investors hedging Korean equity holdings, institutions hedging program trades) and partly directional; the two have different implications. Large global risk-off episodes tend to show joint foreign selling of spot and futures and KRW weakness.

### A5. Term structure across months
- Several quarterly contracts are listed (KRX lists four quarterly, two half-yearly and one yearly month for KOSPI200 futures; KRX-verified via search), but liquidity is concentrated in the front month. The slope between front and next contracts reflects financing rate, dividends falling between the two expiries, and hedging demand.
- Spot premium and roll (term) premium are different sources of return (P23). Calendar-spread (term) premia are small relative to the spot premium, so they only matter at very low turnover.

### A6. Liquidity and volatility
- KOSPI200 futures are among the most liquid index futures in Asia; KOSDAQ150 futures and back months are much thinner. Edges measured on thin contracts can be cost artefacts (P30).
- Volatility clusters; position sizes scaled by recent volatility (as in P24) keep risk stable across calm and stressed periods. Mispricing and spreads widen in high volatility (P29).
- A night session exists for KOSPI200 futures (KRX page, via search), so overnight information from US markets is partly priced before the Korean cash open.

---

## B. KTB (Korea Treasury Bond) futures: 3Y, 10Y, 30Y (5Y also listed)

### B1. Price-yield relation
- A bond's price is the present value of its coupons and principal; when yields rise, price falls, and the fall is larger for longer-maturity bonds (higher duration). Futures prices inherit this inverse relation.
- KRX KTB futures are priced off a notional KTB with a **5% coupon and semi-annual coupon payments** for the 3Y, 10Y and 30Y contracts (KRX-verified on the KRX specification pages). The notional coupon was lowered from 8% to 5% in an earlier reform (FSC 2010 release, via search). Because current market yields are below 5%, quoted futures prices sit above 100.
- Settlement is in cash. KRX selects a basket of actual KTBs; their market yields (reported by KOFIA) determine the final settlement price through the notional-bond pricing formula (KRX-verified). Last trading day is the third Tuesday of the contract month (KRX-verified for 3Y and 10Y).
- Practical consequence: a KTB futures price is a deterministic transformation of a yield. Signals can be formed in yield space (more interpretable) and mapped to price space for P&L.

### B2. Duration and DV01
- Modified duration measures percentage price change per unit yield change; DV01 (value of a basis point) is the money change per 1bp, roughly duration × price × contract notional × 0.0001.
- 3Y, 10Y and 30Y contracts have very different DV01s per contract. Comparing or combining them requires DV01-weighting; otherwise a "curve" trade is just a disguised duration bet.
- Convexity: price-yield is curved, so DV01 changes with the yield level; it matters most for 30Y.

### B3. Level, slope, curvature
- Yield-curve moves are dominated by a level factor (all yields up or down), then slope (long minus short) and curvature (middle versus wings) (P16).
- Mapping to KRX: outright 3Y/10Y/30Y positions are mostly level bets; DV01-neutral 3Y-vs-10Y is a slope bet; 3Y/10Y/30Y butterflies are curvature bets. Each factor has its own economic driver (level: policy and inflation outlook; slope: growth expectations and term premium; curvature: supply and investor-segment demand, e.g., insurers' demand for long bonds).

### B4. Carry and roll-down
- Bond carry = coupon/yield income minus financing cost. Roll-down = price gain as a bond ages and slides down an upward-sloping curve toward lower yields. Together they are the bond return if the curve does not move (P22).
- For a futures contract, carry shows up in the futures-spot relation and in the slope of the curve around the contract's maturity point. A steep curve implies positive carry and roll-down for long positions.
- Expected excess bond returns vary over time and can be forecast from the shape of the forward curve at horizons of months to a year (P17). Both carry and curve shape change slowly, which suits low turnover.

### B5. Policy-rate expectations
- Short-maturity yields (3Y) are anchored by expectations of the Bank of Korea base rate path; long yields add term premium and inflation expectations.
- Monetary policy meetings, inflation releases and growth data move the front end most. Market pricing of future rate cuts or hikes appears as a slope change.

### B6. US-Korea rate linkage
- Korean long yields co-move strongly with US Treasury yields, partly through global term premia and foreign investors' bond holdings. Overnight US yield changes are a leading input for the KTB open.
- The US-Korea rate gap also enters the currency basis (section C) and affects foreign bond inflows; a wide negative gap (US rates above Korean) has coincided with KRW weakness in recent years (general observation, UNVERIFIED as a stable relation).

---

## C. Currency futures (USD/KRW, JPY/KRW, EUR/KRW)

### C1. Covered interest parity
- Buying foreign currency forward equals buying it spot and investing at the foreign rate while borrowing KRW. With simple interest: F/S = (1 + r_KRW·T) / (1 + r_foreign·T).
- So the futures basis reveals the implied rate differential: (F − S)/S ≈ (r_KRW − r_foreign)·T. When KRW rates are below USD rates, USD/KRW futures trade below spot.
- CIP can deviate persistently because bank balance sheets are constrained, especially over quarter-ends (P20). The gap between the futures-implied differential and the actual money-market differential is a gauge of dollar-funding stress, not a riskless profit for an ordinary trader.
- Market structure: KRX currency futures are physically delivered, last trading day third Monday of the contract month (KRX-verified for EUR futures; USD per KRX general page and third-party listings). JPY futures are quoted per 100 yen (UNVERIFIED here). Much KRW forward activity is in the offshore NDF market, which also feeds into onshore pricing.

### C2. Uncovered interest parity and carry
- UIP would require the higher-yielding currency to depreciate by the rate gap. It fails empirically (P18): high-rate currencies tend not to depreciate enough, so a carry position (long high-rate, short low-rate) earns a premium on average.
- The premium compensates global risk: carry loses in global volatility spikes and risk-off episodes (P19). KRW behaves as a risk-sensitive currency: it usually weakens when global equity volatility rises.
- With only a few KRX currency futures, carry is a time-series tilt (sign and size of the rate differential embedded in each contract's basis), not a cross-sectional sort.

### C3. Dollar cycle
- Broad USD strength or weakness (driven by US rates, US growth relative to the world, and global risk appetite) is a common factor behind USD/KRW, and indirectly JPY/KRW and EUR/KRW (cross rates).
- JPY is a funding/safe-haven currency; JPY/KRW tends to rise in global stress. EUR/KRW mixes euro-area and Korean drivers.

### C4. FX momentum and volatility
- Currencies show medium-horizon momentum that is only weakly correlated with carry (P21), so the two diversify; time-series momentum is also documented in currency futures (P24).
- FX volatility is regime-dependent: long quiet periods with occasional jumps (policy intervention, global shocks). Volatility scaling and awareness of authority smoothing operations are relevant for KRW.

---

## D. Single-stock futures (KRX SSF)

### D1. Market structure
- Single-stock futures are listed on a set of liquid KOSPI and KOSDAQ names (eligible list published by KRX). Listed months are two non-quarterly and four quarterly months; last trading day is the second Thursday of the contract month (KRX-verified). Liquidity varies greatly across names; many contracts are thin.
- Fair value follows the same cost-of-carry logic as index futures, with the stock's own expected dividends. The single-stock basis therefore carries information on dividend expectations and on stock borrowing difficulty (hard-to-borrow stocks tend to have futures below carry value).

### D2. Relative value and industry-relative strength
- With dozens of names, a real cross-section exists. Relative signals (stock versus its industry or versus KOSPI200) remove market beta, which is cheap to hedge with index futures.
- Industry-relative strength and within-industry comparisons control for common sector shocks (semiconductors, autos, batteries, banks), which dominate Korean single-stock variance.

### D3. Momentum and reversal
- Medium-horizon (several months to a year) relative momentum, skipping the most recent month, is the classic persistent signal (P25, P26). Very short-horizon (days to a week) returns tend to reverse, but that reversal is fast and does not survive costs (P12).
- Momentum crashes occur at sharp market rebounds; combining momentum with a value-type signal reduces this (P26).

### D4. Spot-futures information flow, volume and open interest
- Futures can lead spot when informed traders prefer leverage and low cost (index evidence P27, P28). For single stocks, the direction is less clear because spot liquidity is often higher than futures liquidity.
- Volume and open interest: rising open interest with a price move suggests new positions (conviction); falling open interest suggests closing. Abnormal futures volume relative to spot can indicate informed or hedging activity. These are conditioning variables, not stand-alone signals.

### D5. Corporate actions and dividends
- Dividends, rights issues, splits and mergers change fair value and may trigger contract adjustments. Ex-dividend dates create mechanical jumps in spot that futures already anticipate; ignoring them produces false signals. KRX adjustment rules were not checked here (UNVERIFIED).

### D6. Persistent signals and low turnover
- Single-stock futures have the widest relative spreads of the KRX futures discussed here. Only slow, persistent signals (medium-horizon relative momentum, industry-relative value, earnings-revision-type information where available) are plausible after costs. Overlapping portfolios and buffers (section E) are essential.

---

## E. Cross-cutting: transaction costs and turnover

### E1. Why daily rebalancing kills thin edges
- Net return ≈ gross return − (turnover × cost per unit traded). A signal that flips daily pays the spread every day; its gross edge must exceed that cost every day. For contracts where the minimum price increment is large relative to daily moves, the half-spread alone can exceed the expected daily edge of most signals.
- Anomalies with monthly one-sided turnover below roughly half the portfolio tend to survive costs; very few higher-turnover ones do (P11). Fast reversal-type signals fail even for large institutions; slow value and momentum survive (P12). Gross Sharpe ratios from daily decile rebalancing with a flat small fee (P01) are not informative about tradability.

### E2. Holding period versus edge
- The expected edge per trade grows with the holding period for persistent signals, while the cost per trade is fixed. So the break-even holding period is the point where cumulative expected edge exceeds round-trip cost (spread, fees, slippage, roll).
- Signal half-life matters: a signal whose predictive power decays in days cannot be held for months; a carry or trend signal that decays over months can. Weight signals by their persistence (P10).
- Futures add a roll cost at each expiry: holding longer than one contract means paying the calendar-spread cost at each roll.

### E3. Buffers, no-trade regions and partial adjustment
- Proportional costs (spreads, fees) imply a no-trade region: do nothing while the current position is close enough to the target; trade only when the gap exceeds a threshold, and then only to the edge of the region.
- Hysteresis (buy/hold spread): require a stronger signal to open a position than to keep it (P11). This removes most noise-driven flips.
- Impact costs (growing with trade size) imply partial adjustment: move a fraction of the way toward an aim portfolio that already anticipates where the target is heading (P10).
- Netting: combining several signals before trading lets opposite trades cancel, lowering total turnover (P13).

### E4. Measuring and reporting
- Report gross and net results, one-sided turnover, average holding period, the break-even cost per trade, and the share of profit coming from the least liquid contracts (P30).
- Treat every generated candidate as a statistical test: high significance hurdles (P33), deflated Sharpe ratio (P34), reality check / SPA tests over the whole candidate set (P35, P36), and a sealed out-of-sample period after the LLM's training cutoff. Expect predictability to shrink over time as markets become more liquid and ideas become public (P31, P32).
