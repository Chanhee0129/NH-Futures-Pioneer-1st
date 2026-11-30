# Literature Review: Cost-Aware LLM Factor Discovery for Korean Futures

Scope: KRX KOSPI200 / KOSDAQ150 index futures, 3Y/10Y/30Y KTB futures, USD/JPY/EUR currency futures and single-stock futures. 36 papers, grouped into 12 topics. Every bibliographic field was checked against Crossref, arXiv or publisher/index pages (see the Verification log). Reported results are the authors' own claims and are labelled as such; they are not replicated here. Fields that could not be verified are marked UNVERIFIED. Paper IDs (P01-P36) match PAPER_EVIDENCE.csv and FINANCIAL_KNOWLEDGE_BASE.md.

Note on the must-check list: the Cheng et al. paper exists both as arXiv:2509.23609 and as Journal of Futures Markets 46(2), DOI 10.1002/fut.70061. The journal lists the authors as Cheng, Liu, Zhou; arXiv v1 lists Cheng, Zhou, Liu. 'AlphaGPT' is the paper titled 'Alpha-GPT' (arXiv:2308.00016, later EMNLP 2025 demos). 'Alpha-R1' and 'R&D-Agent-Quant' are real. The Frazzini-Israel-Moskowitz paper is an unpublished working paper (SSRN), so it is marked partial.

## Contents

- T01 LLM-based financial factor generation: P01, P02, P03, P04, P05, P06
- T02 Alpha mining / alpha discovery: P07, P08, P09
- T03 Transaction-cost-aware portfolio optimisation and dynamic trading: P10, P12, P13
- T04 Stock index futures: cost of carry and mispricing: P14, P15
- T05 Bond futures and the yield curve: P16, P17
- T06 Currency futures, covered/uncovered interest parity, currency carry: P18, P19, P20, P21
- T07 Futures carry and roll yield: P22, P23
- T08 Time-series momentum: P24
- T09 Cross-sectional momentum: P25, P26
- T10 Low-turnover strategies (buffers, rebalancing bands, partial adjustment): P11
- T11 Korean futures market microstructure: P27, P28, P29
- T12 Erosion of predictability by trading costs, liquidity and data mining: P30, P31, P32, P33, P34, P35, P36


## T01. LLM-based financial factor generation

**Synthesis.** LLM factor-generation work has moved quickly from prompting a general model to write factor code (P01, P03) to agent loops with memory and feedback (P04, P05), regularised search against decay (P02), and small RL-tuned models that screen rather than generate (P06). The common pattern is: the LLM proposes an economically labelled formula, a backtester scores it, and the loop repeats. Three weaknesses recur. First, transaction costs are either absent or reduced to a flat fee (P01 uses one flat fee on daily decile turnover), so headline Sharpe ratios are gross-like. Second, every loop iteration is a hidden hypothesis test, and none of these papers corrects for the number of trials in the way P33-P36 require. Third, the only futures-specific study (P01) finds that the best LLM factors tend not to use the basis, which suggests the models bring equity-style price-volume logic to futures rather than carry logic. For a small KRX universe and an 8B model, P06's 'gate over a fixed pool' design and P02's originality/complexity regularisers fit best.

#### P01. Large Language Models and Futures Price Factors in China
*Yuhan Cheng; Yanchu Liu; Heyang Zhou (arXiv v1 lists the order Cheng, Zhou, Liu)* - Journal of Futures Markets 46(2):262-282 (online 2025-11-02); preprint arXiv:2509.23609, 2025. `10.1002/fut.70061; arXiv:2509.23609` (verified: Y)

- **Hypothesis:** A general-purpose LLM (GPT-4), given only a data schema, can propose futures factors that price the cross-section of Chinese futures returns, including after the model's training cutoff.
- **Data:** Daily data for 104 leading and secondary continuous contracts (Chinese stock index futures and liquid commodity futures, Wind), 2010-2024; in-sample 2018-01 to 2023-04, out-of-sample 2023-05 to 2024-10 (arXiv v1).
- **Core principle:** LLM as a hypothesis generator; factors are then evaluated by standard portfolio sorts and against an IPCA benchmark.
- **Signal construction:** GPT-4 is prompted to act as a fund manager and write original factor functions in Python over schema columns (basis, spot, premium/discount, OHLC, volume, amount), using at least two columns; no data are shown to the model. Factors with look-ahead or degenerate output are removed by hand, leaving 40. Contracts are ranked daily; long top decile / short bottom decile, plus long-only and static/dynamic multi-factor combinations.
- **Horizon:** Daily ranking and rebalancing.
- **Transaction costs:** Gross results plus a version net of a flat 0.025% fee; no spread, slippage or roll cost modelling reported. Authors say the fee has minor impact.
- **Reported result (authors' claim):** Authors claim high Sharpe ratios and annualised returns with acceptable drawdowns and significant alphas over IPCA, strongest after the GPT training cutoff. In arXiv v1 tables the best single factor's out-of-sample long-short Sharpe ratio exceeds 10.
- **Limitations:** Short out-of-sample window (about 1.5 years); 12 of 40 factors had negative in-sample long-short returns; manual screening of factors; daily decile turnover with a flat small fee makes net figures optimistic; Sharpe ratios of this size suggest unmodelled frictions; best factors tend not to use basis, i.e. the LLM showed little futures-specific carry logic.
- **Idea for Korean futures:** Schema-only prompting is directly reusable for KRX data, but the KRX universe is small (a dozen or so liquid contracts), so decile sorts are infeasible; use time-series or within-asset-class signals, force explicit basis/carry reasoning in the prompt, and evaluate net of realistic spread and tick costs at low turnover.

#### P02. AlphaAgent: LLM-Driven Alpha Mining with Regularized Exploration to Counteract Alpha Decay
*Ziyi Tang; Zechuan Chen; Jiarui Yang; Jiayao Mai; Yongsen Zheng; Keze Wang; Jinrui Chen; Liang Lin* - Proceedings of the 31st ACM SIGKDD Conference on Knowledge Discovery and Data Mining (KDD '25) V.2, pp. 2813-2822, 2025. `10.1145/3711896.3736838; arXiv:2502.16789` (verified: Y)

- **Hypothesis:** LLM-mined alphas decay quickly because they are homogeneous, over-complex and loosely tied to economic ideas; regularising originality, complexity and hypothesis alignment slows decay.
- **Data:** Chinese CSI 500 and US S&P 500 constituents; evaluation over roughly four years (abstract).
- **Core principle:** Crowding and overfitting cause alpha decay; diversity and parsimony are regularisers.
- **Signal construction:** Agents propose a market hypothesis, translate it into a formula expression, and backtest it. Candidate formulas are penalised for abstract-syntax-tree similarity to an existing alpha library, for structural complexity, and for low LLM-judged consistency between hypothesis and formula; feedback drives further rounds.
- **Horizon:** Daily-frequency cross-sectional equity signals (exact holding rule UNVERIFIED from abstract).
- **Transaction costs:** Not described in the abstract; UNVERIFIED.
- **Reported result (authors' claim):** Authors claim it beats traditional and LLM baselines in bull and bear markets and resists decay; a search summary of the paper reports an 81% higher effective-factor ratio with 30% fewer tokens (not re-checked in full text).
- **Limitations:** Equity cross-section only; LLM-as-judge alignment score is subjective; no explicit cost-aware objective in the abstract; short evaluation period.
- **Idea for Korean futures:** Originality (AST distance) and complexity caps are cheap guards against overfitting a small futures universe; a hypothesis-alignment check fits a design where an 8B model must state the economic mechanism before writing a factor.

#### P03. Alpha-GPT: Human-AI Interactive Alpha Mining for Quantitative Investment
*Saizhuo Wang; Hang Yuan; Leon Zhou; Lionel Ni; Heung-Yeung Shum; Jian Guo* - Proceedings of EMNLP 2025: System Demonstrations, pp. 196-206 (preprint arXiv:2308.00016, 2023), 2025 (preprint 2023). `10.18653/v1/2025.emnlp-demos.14; arXiv:2308.00016` (verified: Y)

- **Hypothesis:** An LLM can mediate between a researcher's natural-language trading ideas and a formulaic alpha search engine, making alpha mining interactive.
- **Data:** Equity alpha-mining platform data; exact datasets UNVERIFIED (demo paper).
- **Core principle:** Human domain knowledge narrows the search space; LLM translates ideas into formulas and summarises backtests.
- **Signal construction:** The user states an idea; the LLM produces seed formula alphas; an algorithmic search refines them; backtest results are summarised back to the user, who steers the next round (interactive or autonomous mode).
- **Horizon:** Not specified at abstract level (equity alpha horizons, typically daily).
- **Transaction costs:** Not described; UNVERIFIED.
- **Reported result (authors' claim):** Authors report effectiveness and a top-10 placement among over 41,000 teams in the WorldQuant International Quant Championship (author claim).
- **Limitations:** System-demo paper; limited controlled evaluation; competition ranking is not an out-of-sample cost-aware test.
- **Idea for Korean futures:** Use explicit, written economic hypotheses per KRX asset class as seed prompts and keep the human/LLM dialogue log as an audit trail of researcher degrees of freedom.

#### P04. QuantAgent: Seeking Holy Grail in Trading by Self-Improving Large Language Model
*Saizhuo Wang; Hang Yuan; Lionel M. Ni; Jian Guo* - arXiv preprint (cs.AI; q-fin.CP), 2024. `arXiv:2402.03755` (verified: Y)

- **Hypothesis:** An LLM agent that alternates between refining answers with a knowledge base (inner loop) and testing them in the market (outer loop) can progressively find viable trading signals.
- **Data:** Market data for signal mining; specific universe UNVERIFIED from abstract.
- **Core principle:** Self-improvement through accumulated, tested knowledge; feedback from realised performance.
- **Signal construction:** The agent writes signal code; results, implementation details, trading idea and reviews are stored in a knowledge base that conditions subsequent generations.
- **Horizon:** Not specified in abstract.
- **Transaction costs:** Not described; UNVERIFIED.
- **Reported result (authors' claim):** Authors claim the agent uncovers viable signals and improves forecast accuracy, with a theoretical efficiency argument.
- **Limitations:** Preprint; empirical detail limited; feedback loop risks overfitting to the backtest unless a sealed test period is kept.
- **Idea for Korean futures:** Store each tested KRX hypothesis with its net-of-cost result so the model learns which mechanisms fail after costs; keep the final test period outside the loop.

#### P05. R&D-Agent-Quant: A Multi-Agent Framework for Data-Centric Factors and Model Joint Optimization
*Yuante Li; Xu Yang; Xiao Yang; Minrui Xu; Xisen Wang; Weiqing Liu; Jiang Bian* - NeurIPS 2025 (Datasets and Benchmarks Track); arXiv:2505.15155, 2025. `arXiv:2505.15155` (verified: Y)

- **Hypothesis:** Jointly and iteratively optimising factors and prediction models with LLM agents yields better strategies than fixed factor libraries or models alone.
- **Data:** Real stock-market data through the Qlib framework (Chinese A-share indices per paper; exact indices not re-checked).
- **Core principle:** Research-development-feedback loop; bandit scheduling between factor and model improvements.
- **Signal construction:** A research agent forms hypotheses, a coding agent (Co-STEER) implements factors/models, backtests feed a feedback agent, and a multi-armed bandit picks the next direction.
- **Horizon:** Daily cross-sectional equity prediction (Qlib setting).
- **Transaction costs:** Backtests in Qlib; cost assumptions not stated in abstract (UNVERIFIED).
- **Reported result (authors' claim):** Authors report up to 2x the annualised return of classical factor libraries with 70% fewer factors, outperforming deep time-series models; v2 states a cost under USD 10 per run.
- **Limitations:** Equity-only; many iterations against the same backtest raise multiple-testing concerns; costs not central to the objective.
- **Idea for Korean futures:** Count every agent iteration as a trial for deflated-Sharpe or reality-check adjustment (P34-P36); keep factor count small, consistent with its 'fewer factors' finding.

#### P06. Alpha-R1: Alpha Screening with LLM Reasoning via Reinforcement Learning
*Zuoyou Jiang; Li Zhao; Rui Sun; Ruohan Sun; Zhongjian Li; Jing Li; Daxin Jiang; Zuo Bai; Cheng Hua* - arXiv preprint (q-fin.TR); poster at NeurIPS 2026 workshop 'SLM-Agents: 1st Workshop on SLMs for Agentic Systems', 2025. `arXiv:2512.23515` (verified: Y)

- **Hypothesis:** A small reasoning LLM trained by reinforcement learning can switch alpha factors on or off by judging whether each factor's economic rationale fits current market conditions, reducing alpha decay.
- **Data:** S&P 500 and CSI 300 equity data; candidate pool based on described formulaic alphas; 12-month out-of-sample test.
- **Core principle:** Regime-conditional factor selection by economic reasoning rather than by recent correlation alone.
- **Signal construction:** Each candidate factor has a semantic description; a text description of market context (including news) is compared with it; an 8B-parameter model (public release built on Qwen3-8B) trained with group relative policy optimisation, rewarded by realised portfolio return, decides which factors are active.
- **Horizon:** Factor activation updated over time; 12-month OOS evaluation.
- **Transaction costs:** Not described in abstract; UNVERIFIED.
- **Reported result (authors' claim):** Authors report annualised returns of 47.87% (S&P 500) and 40.57% (CSI 300) with Sharpe ratios 1.62 and 2.23 over a 12-month OOS window, noting a bounded candidate-pool evaluation.
- **Limitations:** Single 12-month OOS window; reward on realised returns invites overfitting; costs and turnover from switching factors not central.
- **Idea for Korean futures:** Most relevant design for an 8B model: use it as a gate over a fixed, pre-registered KRX factor pool rather than as a free-form generator; penalise switching to control turnover.

## T02. Alpha mining / alpha discovery

**Synthesis.** Formulaic alpha mining (P07-P09) frames signals as short expressions over price/volume data and searches that space by reinforcement learning (P08) or generative networks with dynamic re-weighting (P09). P07 shows the target style: fast, mostly reversal-type equity alphas with holding periods of days. P08's useful idea is to score a new factor by its marginal contribution to the existing combination, not by stand-alone IC. These methods were built for large equity cross-sections, where diversification across thousands of names hides per-trade costs; in a dozen KRX futures that hiding place does not exist.

#### P07. 101 Formulaic Alphas
*Zura Kakushadze* - Wilmott 2016(84):72-81, 2016. `10.1002/wilm.10525` (verified: Y)

- **Hypothesis:** Real-world quantitative trading alphas can be written as explicit formulas over price and volume data.
- **Data:** US equities (alphas from a production environment).
- **Core principle:** Short-horizon price-volume regularities (reversal, volume-price correlation, intraday position).
- **Signal construction:** 101 explicit formulas combining ranks, time-series correlations, delays, deltas and decays of price, volume and VWAP.
- **Horizon:** Short; the author reports average holding periods on the order of days.
- **Transaction costs:** Formulas and statistics reported without a full net-of-cost evaluation.
- **Reported result (authors' claim):** Author reports low average pairwise correlations among the alphas and that returns relate to volatility rather than strongly to turnover.
- **Limitations:** No out-of-sample net performance; high-turnover equity signals; widely published, so likely crowded.
- **Idea for Korean futures:** Defines the formula vocabulary LLMs tend to reproduce; most of these signals are too fast for thin futures edges, so KRX work should steer the model away from this style.

#### P08. Generating Synergistic Formulaic Alpha Collections via Reinforcement Learning
*Shuo Yu; Hongyan Xue; Xiang Ao; Feiyang Pan; Jia He; Dandan Tu; Qing He* - Proceedings of the 29th ACM SIGKDD Conference on Knowledge Discovery and Data Mining (KDD '23), pp. 5476-5486, 2023. `10.1145/3580305.3599831; arXiv:2306.12964` (verified: Y)

- **Hypothesis:** Alphas should be mined for their contribution to a combined model, not individually, to obtain a synergistic set.
- **Data:** Chinese A-share data (index universes per paper; not re-checked).
- **Core principle:** Marginal contribution to a combination; diversity beats individually strong but correlated signals.
- **Signal construction:** A reinforcement-learning generator emits formula tokens; the reward is the improvement in the downstream linear combination model's performance when the new alpha is added to the pool.
- **Horizon:** Daily cross-sectional prediction.
- **Transaction costs:** Investment simulation reported; cost treatment not re-checked (UNVERIFIED).
- **Reported result (authors' claim):** Authors report better prediction metrics and investment simulation results than previous alpha-mining approaches.
- **Limitations:** Equity cross-section; formula search space prone to overfitting; no turnover penalty in the reward.
- **Idea for Korean futures:** Reward an LLM-proposed KRX factor by its marginal net-of-cost contribution to the existing set, not by stand-alone IC.

#### P09. AlphaForge: A Framework to Mine and Dynamically Combine Formulaic Alpha Factors
*Hao Shi; Weili Song; Xinting Zhang; Jiahe Shi; Cuicui Luo; Xiang Ao; Hamid Arian; Luis Angel Seco* - Proceedings of the AAAI Conference on Artificial Intelligence 39(12):12524-12532 (AAAI-25), 2025. `10.1609/aaai.v39i12.33365; arXiv:2406.18394` (verified: Y)

- **Hypothesis:** Fixed-weight factor combinations go stale; dynamically re-weighting a mined factor zoo improves performance.
- **Data:** Real-world equity datasets (markets not named in the abstract).
- **Core principle:** Time-varying factor efficacy; diversity in generation.
- **Signal construction:** Stage 1: a generative-predictive network produces diverse formulaic factors stored in a 'factor zoo'. Stage 2: each day factors are re-scored on recent performance, filtered and re-weighted into one composite signal.
- **Horizon:** Daily re-weighting.
- **Transaction costs:** Not described in abstract; daily re-weighting implies turnover (UNVERIFIED).
- **Reported result (authors' claim):** Authors report outperformance of formulaic-alpha benchmarks and improved returns in quantitative and real-money tests.
- **Limitations:** Daily re-weighting on recent performance risks chasing noise and raising turnover.
- **Idea for Korean futures:** A cautionary contrast: in thin-edge futures, dynamic re-weighting should be slow and cost-penalised (see P10).

## T03. Transaction-cost-aware portfolio optimisation and dynamic trading

**Synthesis.** Cost-aware portfolio theory says costs should shape the signal and the trading rule, not be subtracted afterwards. P10 derives the optimal rule under quadratic costs: hold a partial position that moves toward an aim portfolio, overweighting slow-decaying signals. P12 shows from live institutional trades that execution and cost-aware construction cut realised costs, and that slow factors (value, momentum) survive while fast reversal does not. P13 shows that combining signals lowers costs because trades net out, so costs can justify more signals rather than fewer. Together: slow signals, partial adjustment and netting are the three levers.

#### P10. Dynamic Trading with Predictable Returns and Transaction Costs
*Nicolae Gârleanu; Lasse Heje Pedersen* - The Journal of Finance 68(6):2309-2340, 2013. `10.1111/jofi.12080` (verified: Y)

- **Hypothesis:** With quadratic trading costs and signals of different persistence, the optimal policy is to trade partially toward an aim portfolio that anticipates future targets.
- **Data:** Theory, plus an application to commodity futures.
- **Core principle:** Aim in front of the target and trade partially toward it; slow-decaying signals deserve more weight because they can be traded slowly.
- **Signal construction:** The aim portfolio is a weighted average of the current mean-variance portfolio and expected future ones; each period the position moves a fixed fraction toward the aim, the fraction falling as costs rise.
- **Horizon:** Multi-period; signals with horizons from days to years.
- **Transaction costs:** Central: quadratic (price-impact) costs in the objective.
- **Reported result (authors' claim):** Authors report superior net returns versus naive benchmarks in commodity futures.
- **Limitations:** Quadratic cost assumption; requires estimates of signal decay; linear-proportional costs (spread/tick) imply no-trade regions instead.
- **Idea for Korean futures:** Core template: blend KRX carry/momentum signals by their persistence and move positions partially; one-tick spreads add a no-trade band on top.

#### P12. Trading Costs of Asset Pricing Anomalies (later version titled 'Trading Costs')
*Andrea Frazzini; Ronen Israel; Tobias J. Moskowitz* - Working paper (AQR / SSRN; NBER conference draft 2012); later SSRN version 2018, 2012 (revised 2018). `10.2139/ssrn.2294498; later version 10.2139/ssrn.3229719` (verified: partial)

- **Hypothesis:** Academic cost estimates overstate what a large, cost-optimising institution actually pays.
- **Data:** Nearly USD 1 trillion of live trades by a large institutional manager in 19 developed equity markets, 1998-2011.
- **Core principle:** Execution and portfolio construction (cost-aware optimisation) materially reduce realised costs; costs are a design variable, not just a deduction.
- **Signal construction:** Size, value, momentum and short-term reversal portfolios, built with and without cost optimisation; actual price impact estimated from live executions.
- **Horizon:** Monthly-style factor portfolios; short-term reversal much faster.
- **Transaction costs:** Central: measured price impact from real trades; break-even fund sizes.
- **Reported result (authors' claim):** Authors claim costs many times smaller and break-even sizes more than an order of magnitude larger than prior estimates; size, value and momentum survive costs, short-term reversal does not.
- **Limitations:** Unpublished working paper; one manager's execution; equities, not futures.
- **Idea for Korean futures:** Slow factors survive, fast reversal does not: KRX factor search should target slow mechanisms and treat execution style (passive orders, netting) as part of the strategy.

#### P13. A Transaction-Cost Perspective on the Multitude of Firm Characteristics
*Victor DeMiguel; Alberto Martín-Utrera; Francisco J. Nogales; Raman Uppal* - The Review of Financial Studies 33(5):2180-2222, 2020. `10.1093/rfs/hhz085` (verified: Y)

- **Hypothesis:** Transaction costs change which and how many characteristics matter for an optimal portfolio.
- **Data:** US stocks and a large set of firm characteristics.
- **Core principle:** Trades required by different signals partly cancel, so combining signals reduces total trading.
- **Signal construction:** Parametric portfolio policy over characteristics with transaction costs in the objective; tests which characteristics are jointly significant.
- **Horizon:** Monthly rebalancing.
- **Transaction costs:** Central: costs inside the portfolio optimisation.
- **Reported result (authors' claim):** Authors report that costs raise the number of jointly significant characteristics from 6 to 15 because of trade netting.
- **Limitations:** Equity cross-section; cost model calibration matters.
- **Idea for Korean futures:** Evaluate an LLM factor by its contribution after netting against existing KRX positions; a combined signal can be cheaper to trade than any single one.

## T04. Stock index futures: cost of carry and mispricing

**Synthesis.** Index futures are tied to spot by cost of carry: futures fair value reflects the spot level, financing rate, expected dividends and time to expiry. Because arbitrage is costly, prices move inside a no-arbitrage band, and mispricing grows with maturity and is persistent (P14). Futures also lead spot at the minute scale because they are cheaper to trade (P15; P27 for Korea). For daily-or-slower research, the basis is best read as a state variable (dividend expectations, hedging pressure, sentiment; see P29) rather than as an arbitrage opportunity.

#### P14. Index-Futures Arbitrage and the Behavior of Stock Index Futures Prices
*A. Craig MacKinlay; Krishna Ramaswamy* - The Review of Financial Studies 1(2):137-158, 1988. `10.1093/rfs/1.2.137` (verified: Y)

- **Hypothesis:** Futures mispricing relative to cost-of-carry value grows with time to maturity and is path dependent because of arbitrage costs.
- **Data:** Intraday S&P 500 index and index futures data, 1980s.
- **Core principle:** Cost of carry defines fair value; transaction costs create a no-arbitrage band; arbitrageurs close deviations only when they cross the band.
- **Signal construction:** Mispricing = observed futures price minus theoretical carry value, studied by maturity and conditional on past mispricing.
- **Horizon:** Intraday to contract life.
- **Transaction costs:** Explicit: arbitrage band from trading costs.
- **Reported result (authors' claim):** Authors present evidence that mispricing increases with maturity and depends on its own path; futures price changes are serially uncorrelated and more volatile than the index.
- **Limitations:** Early US market; index non-synchronous trading affects measured mispricing.
- **Idea for Korean futures:** Track KOSPI200 basis relative to carry value as a state variable (sentiment, hedging pressure, dividend expectations), not as a free arbitrage; deviations within the band are not tradable.

#### P15. The Dynamics of Stock Index and Stock Index Futures Returns
*Hans R. Stoll; Robert E. Whaley* - Journal of Financial and Quantitative Analysis 25(4):441-468, 1990. `10.2307/2331010` (verified: Y)

- **Hypothesis:** In frictionless markets index and futures returns would be contemporaneously correlated; frictions produce a lead-lag.
- **Data:** Five-minute returns on S&P 500 and Major Market Index and their futures, about five years.
- **Core principle:** Futures are cheaper and faster to trade, so information arrives there first.
- **Signal construction:** Time-series regressions of index returns on lagged futures returns (and vice versa) after purging infrequent trading effects.
- **Horizon:** Minutes.
- **Transaction costs:** Not a trading test; costs are the explanation for the lead.
- **Reported result (authors' claim):** Authors report futures lead the index by about five minutes, occasionally ten minutes or more, with a weaker reverse effect.
- **Limitations:** Old US data; intraday lead is far too short for a daily strategy.
- **Idea for Korean futures:** Lead-lag at minute scale is not exploitable at low turnover; useful only as evidence that futures, not spot, carry the timely signal.

## T05. Bond futures and the yield curve

**Synthesis.** Treasury returns are driven by a small number of curve factors: level, slope and curvature (P16). Expected excess bond returns are time-varying and partly predictable from the shape of the forward curve (P17), with predictability at horizons of months to a year. Bond carry (yield plus roll-down) is a predictor in its own right (P22). For KTB futures this implies building positions in factor space (duration-neutral slope trades, level trades) and using slow curve-shape signals.

#### P16. Common Factors Affecting Bond Returns
*Robert B. Litterman; José Scheinkman* - The Journal of Fixed Income 1(1):54-61, 1991. `10.3905/jfi.1991.692347` (verified: Y)

- **Hypothesis:** A few common factors drive Treasury returns across maturities.
- **Data:** US Treasury securities.
- **Core principle:** Yield-curve moves decompose into level, steepness (slope) and curvature; hedging duration alone ignores slope and curvature risk.
- **Signal construction:** Principal-component style factor analysis of returns; hedges built on factor exposures.
- **Horizon:** Not a trading signal paper (risk decomposition).
- **Transaction costs:** None.
- **Reported result (authors' claim):** Authors report three factors explain the large majority of return variation.
- **Limitations:** US sample; descriptive; factor stability varies over time.
- **Idea for Korean futures:** Express KTB 3Y/10Y/30Y positions in level/slope/curvature terms (e.g., DV01-neutral steepeners) so that signals target a factor, not unintended duration.

#### P17. Bond Risk Premia
*John H. Cochrane; Monika Piazzesi* - American Economic Review 95(1):138-160, 2005. `10.1257/0002828053828581` (verified: Y)

- **Hypothesis:** Expected excess bond returns vary over time and are predictable from the forward curve.
- **Data:** US zero-coupon forward rates (Fama-Bliss data), maturities 1-5 years.
- **Core principle:** Term premia are countercyclical; a single combination of forward rates captures them, partly unrelated to level/slope/curvature.
- **Signal construction:** Regress one-year excess returns on several forward rates; the fitted combination is tent-shaped and forms one return-forecasting factor.
- **Horizon:** One year.
- **Transaction costs:** None (forecasting regression).
- **Reported result (authors' claim):** Authors report R-squared up to 0.44 for one-to-five-year bonds; the factor also forecasts stock returns.
- **Limitations:** Overlapping annual returns; later work questions out-of-sample stability and small-sample inference.
- **Idea for Korean futures:** Forward-curve shape (from KTB 3Y/10Y/30Y futures implied yields) can proxy term-premium state at slow (monthly) horizons, consistent with low turnover.

## T06. Currency futures, covered/uncovered interest parity, currency carry

**Synthesis.** Covered interest parity links futures/forward prices to the interest differential, so the futures basis reveals the market-implied rate gap (P20 shows CIP itself can deviate persistently because of bank balance-sheet constraints). Uncovered parity fails (P18): high-interest currencies do not depreciate enough to offset their rate advantage, which creates a carry premium that compensates global risk (P19). FX momentum exists and is weakly related to carry, but its profits sit partly in costly currencies (P21). KRX lists only a few currency futures against KRW, so cross-sectional currency sorts are not available; time-series carry and trend tilts are.

#### P18. Forward and spot exchange rates
*Eugene F. Fama* - Journal of Monetary Economics 14(3):319-338, 1984. `10.1016/0304-3932(84)90046-1` (verified: Y)

- **Hypothesis:** Forward rates contain both an expected future spot rate and a time-varying premium.
- **Data:** Monthly forward and spot rates for major currencies (1970s-early 1980s).
- **Core principle:** Uncovered interest parity fails: the forward premium (interest differential) does not predict depreciation one-for-one, implying a variable risk premium.
- **Signal construction:** Regressions of future spot changes and forward-minus-future-spot on the forward premium.
- **Horizon:** One month.
- **Transaction costs:** None.
- **Reported result (authors' claim):** Author reports that premium and expected spot change are negatively correlated and the premium is the more variable component.
- **Limitations:** Floating-rate era sample; rational-expectations assumption.
- **Idea for Korean futures:** The futures basis on USD/KRW encodes the KRW-USD rate differential; UIP failure is the reason a carry tilt can earn a premium (with crash risk).

#### P19. Common Risk Factors in Currency Markets
*Hanno Lustig; Nikolai Roussanov; Adrien Verdelhan* - Review of Financial Studies 24(11):3731-3777, 2011. `10.1093/rfs/hhr068` (verified: Y)

- **Hypothesis:** Currency carry returns compensate for exposure to a global risk factor.
- **Data:** Portfolios of developed and emerging currencies sorted on forward discounts.
- **Core principle:** High-rate currencies load more on a global slope factor (HML_FX) related to global equity volatility.
- **Signal construction:** Sort currencies on forward discount (interest differential); the high-minus-low portfolio return is the slope factor.
- **Horizon:** Monthly rebalancing.
- **Transaction costs:** Bid-ask spreads on forwards accounted for in portfolio returns (per paper).
- **Reported result (authors' claim):** Authors report the slope factor explains most of the cross-section of currency excess returns, leaving no significant anomaly.
- **Limitations:** Requires many currencies for sorts; crash risk episodes.
- **Idea for Korean futures:** KRX lists only a few currency futures, so cross-sectional carry is not feasible; treat KRW carry versus USD/JPY/EUR as a time-series tilt conditioned on global risk (equity volatility).

#### P20. Deviations from Covered Interest Rate Parity
*Wenxin Du; Alexander Tepper; Adrien Verdelhan* - The Journal of Finance 73(3):915-957, 2018. `10.1111/jofi.12620` (verified: Y)

- **Hypothesis:** Post-2008 CIP deviations are persistent and systematic, not explained by credit risk or transaction costs.
- **Data:** Forward and cross-currency basis data for major currencies, post-crisis period.
- **Core principle:** Balance-sheet constraints on banks (regulation) prevent arbitrage; deviations spike at quarter ends.
- **Signal construction:** CIP basis = difference between direct dollar rate and synthetic dollar rate implied by FX forwards plus foreign rate.
- **Horizon:** Short-dated forwards (days to months).
- **Transaction costs:** Explicitly argue that bid-ask costs do not explain the deviations.
- **Reported result (authors' claim):** Authors report large, persistent arbitrage opportunities, strongest for contracts spanning quarter ends, correlated with other fixed-income spreads.
- **Limitations:** Major currencies; arbitrage requires balance sheet, unavailable to most.
- **Idea for Korean futures:** The KRW futures basis can deviate from the money-market rate differential (dollar funding pressure); the implied-minus-actual differential is a dollar-funding-stress indicator, not a free arbitrage.

#### P21. Currency momentum strategies
*Lukas Menkhoff; Lucio Sarno; Maik Schmeling; Andreas Schrimpf* - Journal of Financial Economics 106(3):660-684, 2012. `10.1016/j.jfineco.2012.06.009` (verified: Y)

- **Hypothesis:** Past winning currencies keep outperforming past losers.
- **Data:** A broad cross-section of currencies (forward and spot rates).
- **Core principle:** Under- and over-reaction; limits to arbitrage.
- **Signal construction:** Sort currencies on past excess returns; long winners, short losers.
- **Horizon:** Formation and holding periods of one to twelve months.
- **Transaction costs:** Bid-ask spreads considered; authors say costs explain part of the profits.
- **Reported result (authors' claim):** Authors report spreads up to roughly 10% per year, distinct from carry and only weakly related to technical rules; limits to arbitrage make profits hard to capture.
- **Limitations:** Profits concentrated in costly, less liquid currencies.
- **Idea for Korean futures:** FX momentum for USD/JPY/EUR vs KRW should be time-series, slow, and judged after costs; its weak link with carry makes it a diversifier.

## T07. Futures carry and roll yield

**Synthesis.** Carry generalises across asset classes as the return earned if prices stay unchanged (P22): equity carry from the futures-spot gap, bond carry from yield plus roll-down, FX carry from the rate differential, commodity carry from curve slope. P23 splits futures returns into spot and term (roll) components and finds the basis is the dominant state variable, with term premia much smaller than spot premia. Carry is observable ex ante and moves slowly, so it is naturally low-turnover, but it suffers in global risk-off episodes.

#### P22. Carry
*Ralph S.J. Koijen; Tobias J. Moskowitz; Lasse Heje Pedersen; Evert B. Vrugt* - Journal of Financial Economics 127(2):197-225, 2018. `10.1016/j.jfineco.2017.11.002` (verified: Y)

- **Hypothesis:** Carry, the return earned if prices do not change, predicts returns in every asset class.
- **Data:** Global equity index futures, government bond futures, commodities, currencies, US Treasuries, credit and options.
- **Core principle:** Expected return = carry + expected price change; carry is model-free and observable ex ante.
- **Signal construction:** Equities: futures-implied dividend yield minus local rate (from the futures-spot gap). Bonds: yield spread plus roll-down along the curve. Currencies: interest differential from forward/futures discount. Commodities: slope of the futures curve.
- **Horizon:** Monthly rebalancing; cross-sectional and time-series versions.
- **Transaction costs:** Futures and forwards limit costs; not the focus.
- **Reported result (authors' claim):** Authors report carry predicts returns cross-sectionally and over time, is not explained by known predictors, and is exposed to global recession, liquidity and volatility risk.
- **Limitations:** Carry crashes in bad times; cross-sectional version needs many assets.
- **Idea for Korean futures:** The most natural low-turnover signal for KRX: equity index carry from KOSPI200 basis, KTB carry and roll-down from the curve, and FX carry from the futures basis; changes slowly, so trades rarely.

#### P23. An Anatomy of Commodity Futures Risk Premia
*Marta Szymanowska; Frans de Roon; Theo Nijman; Rob van den Goorbergh* - The Journal of Finance 69(1):453-482, 2014. `10.1111/jofi.12096` (verified: Y)

- **Hypothesis:** Commodity futures returns contain spot premia and term premia, both linked to the basis.
- **Data:** Commodity futures panel.
- **Core principle:** Basis (curve slope) is the key state variable; term premia relate to changes in basis across maturities.
- **Signal construction:** Sort on basis, momentum, volatility, inflation, hedging pressure and liquidity; decompose returns into spot and term components.
- **Horizon:** Monthly.
- **Transaction costs:** Not central.
- **Reported result (authors' claim):** Authors report spot premia of 5-14% per year and term premia of 1-3% per year; a basis high-minus-low factor explains spot premia.
- **Limitations:** Commodities only; the term-premium part needs multiple maturities.
- **Idea for Korean futures:** Separating spot and roll components applies to KOSPI200 and KTB term structures across listed months; calendar-spread (term) premia are small, so they only survive at very low turnover.

## T08. Time-series momentum

**Synthesis.** Time-series momentum (P24) uses each instrument's own past return; it needs no cross-section and works across equity index, bond, currency and commodity futures, with persistence of up to a year and partial reversal later. Positions are volatility-scaled. This makes it one of the few documented signals that fits a small futures universe and a monthly trading clock.

#### P24. Time series momentum
*Tobias J. Moskowitz; Yao Hua Ooi; Lasse Heje Pedersen* - Journal of Financial Economics 104(2):228-250, 2012. `10.1016/j.jfineco.2011.11.003` (verified: Y)

- **Hypothesis:** An asset's own past return predicts its future return.
- **Data:** 58 liquid futures and forwards (equity index, currency, commodity, bond).
- **Core principle:** Initial under-reaction and delayed over-reaction; speculators profit from hedgers.
- **Signal construction:** Sign of the past 12-month excess return (also other look-backs) with positions scaled by ex-ante volatility.
- **Horizon:** Returns persist 1-12 months and partially reverse later; monthly rebalancing.
- **Transaction costs:** Liquid futures; costs discussed as small relative to monthly rebalanced returns.
- **Reported result (authors' claim):** Authors report significant time-series momentum in each asset class, substantial diversified abnormal returns with little exposure to standard factors, and best performance in extreme markets.
- **Limitations:** Later-period performance weaker; crowding; reversal at long horizons.
- **Idea for Korean futures:** Works with a small universe since it needs no cross-section; monthly-scale trend on KOSPI200, KTB and KRW futures is a slow, cheap signal.

## T09. Cross-sectional momentum

**Synthesis.** Cross-sectional momentum ranks assets against each other on medium-horizon past returns (P25) and appears across asset classes, negatively correlated with value (P26). For KRX, a cross-section exists only among single-stock futures (and weakly among a few index/bond/FX contracts). Overlapping holding periods and skipping the most recent month are standard ways to avoid short-term reversal and reduce turnover.

Cross-listed: P21 (currency momentum) is covered under T06.

#### P25. Returns to Buying Winners and Selling Losers: Implications for Stock Market Efficiency
*Narasimhan Jegadeesh; Sheridan Titman* - The Journal of Finance 48(1):65-91, 1993. `10.1111/j.1540-6261.1993.tb04702.x` (verified: Y)

- **Hypothesis:** Stocks with high past 3-12 month returns outperform past losers over the following 3-12 months.
- **Data:** US stocks (NYSE/AMEX), 1965-1989.
- **Core principle:** Delayed price response to firm-specific information.
- **Signal construction:** Rank stocks on past J-month return, buy top decile, sell bottom decile, hold K months with overlapping portfolios; skipping a week to avoid short-term reversal.
- **Horizon:** 3-12 months formation and holding.
- **Transaction costs:** Rough adjustment for round-trip costs discussed.
- **Reported result (authors' claim):** Authors report profits of roughly 1% per month for the 6-month/6-month strategy, partly reversing beyond a year.
- **Limitations:** Later shown to be costly to trade in small, illiquid names (P30); momentum crashes.
- **Idea for Korean futures:** For KRX single-stock futures, rank within the futures-eligible universe on medium-horizon returns, skip the latest month, and hold for months; overlapping portfolios reduce turnover.

#### P26. Value and Momentum Everywhere
*Clifford S. Asness; Tobias J. Moskowitz; Lasse Heje Pedersen* - The Journal of Finance 68(3):929-985, 2013. `10.1111/jofi.12021` (verified: Y)

- **Hypothesis:** Value and momentum premia exist across asset classes and share common factor structure.
- **Data:** Eight markets/asset classes: individual stocks in four regions, equity index futures, government bonds, currencies, commodities.
- **Core principle:** Value and momentum are negatively correlated; global funding liquidity risk is a partial common source.
- **Signal construction:** Momentum: past 12-month return skipping the most recent month. Value: book-to-market for stocks; long-horizon reversal or yield/real-exchange-rate measures for other assets. Rank-weighted long-short portfolios.
- **Horizon:** Monthly rebalancing.
- **Transaction costs:** Not central.
- **Reported result (authors' claim):** Authors report consistent premia across all eight markets, strong comovement across asset classes, and negative value-momentum correlation.
- **Limitations:** Cross-sectional sorts with few assets per non-equity class are noisy.
- **Idea for Korean futures:** Combining a value-type signal (long-horizon reversal / basis) with momentum diversifies KRX strategies and nets trades (P13).

## T10. Low-turnover strategies (buffers, rebalancing bands, partial adjustment)

**Synthesis.** Turnover is the main determinant of whether a gross anomaly survives costs (P11). Simple rules help a lot: rebalance less often, trade only cheap instruments, and use a buy/hold spread so the threshold to open a position is stricter than the threshold to keep it. P10 gives the theoretical counterpart (partial adjustment toward an aim) and P13 shows netting across signals lowers costs. With proportional costs such as a bid-ask spread, the optimal rule has a no-trade region around the target; with impact costs, partial adjustment. Both reduce trading of noise.

Cross-listed: P10 (partial adjustment) and P13 (netting) are covered under T03.

#### P11. A Taxonomy of Anomalies and Their Trading Costs
*Robert Novy-Marx; Mihail Velikov* - Review of Financial Studies 29(1):104-147, 2016. `10.1093/rfs/hhv063` (verified: Y)

- **Hypothesis:** Anomaly profitability after costs depends mainly on turnover, and simple cost-mitigation rules matter.
- **Data:** US stock anomalies with effective bid-ask spread estimates.
- **Core principle:** Turnover times cost per trade is the drag; asymmetric entry/exit rules reduce turnover.
- **Signal construction:** Standard anomaly sorts, then cost-mitigation variants: less frequent rebalancing, trading only cheap stocks, and a buy/hold spread (stricter threshold to open than to keep a position).
- **Horizon:** Monthly to annual rebalancing by anomaly.
- **Transaction costs:** Central: effective spreads; net returns and capacity.
- **Reported result (authors' claim):** Authors report that most anomalies with monthly one-sided turnover below about 50% keep significant net spreads when designed to mitigate costs, few above do, and the buy/hold spread is the single most effective simple mitigation.
- **Limitations:** US equities; spread estimates, not full price impact.
- **Idea for Korean futures:** Adopt hysteresis: enter a KRX futures position at a stronger signal than needed to keep it; report one-sided turnover and the break-even cost per trade for every factor.

## T11. Korean futures market microstructure

**Synthesis.** Korean evidence is consistent with the international pattern. KOSPI200 futures led the cash index intraday from the market's early years (P27). Futures trades carry more permanent price information than options trades, and foreign institutions' futures trades are the most informed while domestic individuals' are the least (P28). KOSPI200 futures mispricing relative to carry value moves with sentiment, especially in high volatility and under short-sale restrictions, and regulatory changes that reduced retail activity improved efficiency (P29). Investor-type flows and basis are therefore economically grounded state variables for Korean index futures.

#### P27. A further investigation of the lead-lag relationship between the spot market and stock index futures: Early evidence from Korea
*Jae H. Min; Mohammad Najand* - Journal of Futures Markets 19(2):217-232, 1999. `10.1002/(SICI)1096-9934(199904)19:2<217::AID-FUT5>3.0.CO;2-8` (verified: Y)

- **Hypothesis:** KOSPI200 futures lead the cash index in returns; volatility links run both ways.
- **Data:** Intraday data from the early years of the KOSPI200 futures market (sample dates not stated on index page).
- **Core principle:** Futures as the lower-cost venue for information.
- **Signal construction:** Lead-lag regressions of returns and volatilities between cash and futures; trading volume as volatility driver.
- **Horizon:** Minutes (up to about 30 minutes).
- **Transaction costs:** None.
- **Reported result (authors' claim):** Authors report futures lead the cash market by up to 30 minutes; volatility causality is more often bidirectional and sample dependent; volume explains volatility in both markets.
- **Limitations:** Early, thin market; intraday horizon.
- **Idea for Korean futures:** Supports using futures-derived information (basis, futures volume/open interest) as the timely state; minute-scale lead itself is not a low-turnover strategy.

#### P28. The Information Content of Trades: An Analysis of KOSPI 200 Index Derivatives
*Doojin Ryu* - Journal of Futures Markets 35(3):201-221, 2015 (online 2013). `10.1002/fut.21637` (verified: Y)

- **Hypothesis:** Futures trades carry more permanent information than options trades, and informativeness differs by investor type.
- **Data:** KOSPI200 futures and options transaction data with investor type and trade direction.
- **Core principle:** Permanent price impact identifies informed trading.
- **Signal construction:** Regressions of price changes on signed trade flows by investor type over successive intervals (Schlag-Stoll approach).
- **Horizon:** Intraday intervals.
- **Transaction costs:** None.
- **Reported result (authors' claim):** Author reports a large permanent component of futures-trade impact, more price discovery in futures than options, futures leading options, and foreign institutions' futures trades as most informed while domestic individuals are least informed.
- **Limitations:** Intraday; investor-type data access; sample-specific.
- **Idea for Korean futures:** Daily foreign-institution net futures flow (published by KRX) is an economically motivated state variable; test it at multi-day horizons, where it can be traded cheaply.

#### P29. Investor Sentiment, Mispricing, and Limited Arbitrage in the Futures Market
*Doojin Ryu; Doowon Ryu; Heejin Yang* - Journal of Futures Markets 45(8):879-895, 2025. `10.1002/fut.22594` (verified: Y)

- **Hypothesis:** Investor sentiment drives KOSPI200 futures mispricing, more so when arbitrage is constrained.
- **Data:** KOSPI200 futures and spot, across volatility regimes, short-sale restriction periods and regulatory changes.
- **Core principle:** Limits to arbitrage: volatility and short-sale bans widen the band in which mispricing persists.
- **Signal construction:** Mispricing relative to cost-of-carry value regressed on sentiment measures, interacted with volatility, short-sale restrictions and regulatory dummies.
- **Horizon:** Daily.
- **Transaction costs:** Arbitrage constraints are the mechanism; no trading strategy.
- **Reported result (authors' claim):** Authors report the sentiment-mispricing link strengthens in high volatility and under short-sale restrictions, and reforms reducing domestic retail activity improved efficiency.
- **Limitations:** Sentiment proxies are indirect; regime-specific.
- **Idea for Korean futures:** KOSPI200 basis deviation from carry value is a sentiment/hedging-pressure indicator whose meaning depends on regime (short-sale rules, volatility); condition any basis signal on those states.

## T12. Erosion of predictability by trading costs, liquidity and data mining

**Synthesis.** Predictability erodes for three reasons. Trading costs: momentum profits concentrate in costly stocks (P30), though large institutions pay less than academic estimates (P12). Arbitrage capital and liquidity: anomaly returns roughly halved in the more liquid era (P31). Data mining and publication: predictors lose about a quarter of their return out of sample and more after publication (P32). The statistical answer is to raise significance thresholds for factor discovery (P33), deflate the selected Sharpe ratio for the number of trials (P34), and use data-snooping tests across all candidates (P35, P36). An LLM that has read the published literature will tend to propose published, already-decayed ideas.

#### P30. The illusory nature of momentum profits
*David A. Lesmond; Michael J. Schill; Chunsheng Zhou* - Journal of Financial Economics 71(2):349-380, 2004. `10.1016/S0304-405X(03)00206-X` (verified: Y)

- **Hypothesis:** Momentum profits do not survive realistic trading costs.
- **Data:** US stocks; several cost estimates (spreads, commissions, LDV estimator).
- **Core principle:** Momentum portfolios concentrate in high-cost stocks, so gross profits overstate what can be earned.
- **Signal construction:** Standard relative-strength portfolios evaluated net of estimated round-trip costs.
- **Horizon:** 3-12 months formation/holding.
- **Transaction costs:** Central.
- **Reported result (authors' claim):** Authors argue momentum profits are largely illusory after costs (content from general knowledge of the paper; abstract not retrieved).
- **Limitations:** Cost estimates contested (compare P12).
- **Idea for Korean futures:** Check whether a KRX signal's profits come from the least liquid contracts or months (e.g., KOSDAQ150, thin single-stock futures, back months).

#### P31. Have capital market anomalies attenuated in the recent era of high liquidity and trading activity?
*Tarun Chordia; Avanidhar Subrahmanyam; Qing Tong* - Journal of Accounting and Economics 58(1):41-58, 2014. `10.1016/j.jacceco.2014.06.001` (verified: Y)

- **Hypothesis:** Higher liquidity and cheaper trading make arbitrage easier and erode anomalies.
- **Data:** US stock anomalies before and after decimalisation.
- **Core principle:** Arbitrage capital and lower costs compress predictable returns.
- **Signal construction:** Returns of prominent anomaly portfolios compared across eras; linked to hedge fund assets, short interest and turnover.
- **Horizon:** Monthly.
- **Transaction costs:** Liquidity as the mechanism.
- **Reported result (authors' claim):** Authors report anomaly returns roughly halved after decimalisation, attributed to more arbitrage activity.
- **Limitations:** US-specific regime change.
- **Idea for Korean futures:** Expect any KRX edge found in older data to be smaller in recent, more liquid years; weight recent periods in evaluation.

#### P32. Does Academic Research Destroy Stock Return Predictability?
*R. David McLean; Jeffrey Pontiff* - The Journal of Finance 71(1):5-32, 2016. `10.1111/jofi.12365` (verified: Y)

- **Hypothesis:** Predictors weaken out of sample and after publication.
- **Data:** 97 published cross-sectional stock return predictors.
- **Core principle:** Data mining plus investor learning from publication.
- **Signal construction:** Compare predictor portfolio returns in-sample, out-of-sample (pre-publication) and post-publication.
- **Horizon:** Monthly.
- **Transaction costs:** Not central; effects larger in illiquid stocks.
- **Reported result (authors' claim):** Authors report returns 26% lower out-of-sample and 58% lower post-publication.
- **Limitations:** Equities; publication timing as proxy for awareness.
- **Idea for Korean futures:** An LLM trained on published literature will propose published (decayed) ideas; haircut expected returns and require out-of-sample evidence after the model's training cutoff.

#### P33. ... and the Cross-Section of Expected Returns
*Campbell R. Harvey; Yan Liu; Heqing Zhu* - Review of Financial Studies 29(1):5-68, 2016 (online 2015). `10.1093/rfs/hhv059` (verified: Y)

- **Hypothesis:** With hundreds of tested factors, the usual t > 2 hurdle is too low.
- **Data:** Hundreds of published factors.
- **Core principle:** Multiple-testing correction (family-wise error, false discovery rate).
- **Signal construction:** Not a signal; a framework for significance thresholds over time.
- **Horizon:** n/a
- **Transaction costs:** None.
- **Reported result (authors' claim):** Authors argue a newly discovered factor should clear a t-statistic above 3.0.
- **Limitations:** Unobserved number of unpublished tests must be assumed.
- **Idea for Korean futures:** Each LLM-generated factor is a test; count all generated candidates and raise the bar accordingly.

#### P34. The Deflated Sharpe Ratio: Correcting for Selection Bias, Backtest Overfitting, and Non-Normality
*David H. Bailey; Marcos López de Prado* - The Journal of Portfolio Management 40(5):94-107, 2014. `10.3905/jpm.2014.40.5.094` (verified: Y)

- **Hypothesis:** The best Sharpe ratio among many trials is inflated; it must be deflated for the number of trials and non-normal returns.
- **Data:** Methodological.
- **Core principle:** Expected maximum Sharpe under the null grows with the number of trials.
- **Signal construction:** Not a signal; a test statistic using number of trials, their variance, skewness, kurtosis and sample length.
- **Horizon:** n/a
- **Transaction costs:** None (apply to net returns).
- **Reported result (authors' claim):** Authors propose the deflated Sharpe ratio as the probability that the true Sharpe exceeds zero after selection.
- **Limitations:** Number of effective independent trials is hard to know.
- **Idea for Korean futures:** Report deflated Sharpe for the selected KRX factor using the total number of LLM candidates and iterations.

#### P35. A Reality Check for Data Snooping
*Halbert White* - Econometrica 68(5):1097-1126, 2000. `10.1111/1468-0262.00152` (verified: Y)

- **Hypothesis:** Testing whether the best of many models truly beats a benchmark requires accounting for the search.
- **Data:** Methodological; application to technical trading rules.
- **Core principle:** Bootstrap the distribution of the maximum performance across all models tried.
- **Signal construction:** Not a signal; stationary-bootstrap test of the best model's excess performance.
- **Horizon:** n/a
- **Transaction costs:** None (apply to net returns).
- **Reported result (authors' claim):** Author shows apparent outperformance of selected rules can be explained by data snooping.
- **Limitations:** Conservative when many poor models are included (addressed by P36).
- **Idea for Korean futures:** Run a reality check over the full KRX candidate set versus a zero-return or buy-and-hold benchmark.

#### P36. A Test for Superior Predictive Ability
*Peter Reinhard Hansen* - Journal of Business & Economic Statistics 23(4):365-380, 2005. `10.1198/073500105000000063` (verified: Y)

- **Hypothesis:** A studentised test with a data-dependent null is more powerful than the reality check.
- **Data:** Methodological.
- **Core principle:** Down-weight clearly inferior models when computing the null distribution.
- **Signal construction:** Not a signal; SPA test statistic with bootstrap.
- **Horizon:** n/a
- **Transaction costs:** None (apply to net returns).
- **Reported result (authors' claim):** Author shows the SPA test is less sensitive to irrelevant poor alternatives than the reality check.
- **Limitations:** Still requires the full set of tried models.
- **Idea for Korean futures:** Preferred over P35 when many LLM factors are obviously poor; report both.

## Implications for this study

1. **Prefer slow, economically grounded signals.** Carry (P22, P23), time-series momentum (P24) and curve-shape signals (P17) persist for months; fast price-volume alphas (P07) and short-term reversal (P12) do not survive costs. Prompts and factor grammars should steer the LLM toward mechanisms with month-scale persistence.
2. **Carry from the basis is the native futures signal.** For KOSPI200/KOSDAQ150 futures the futures-spot gap relative to the financing rate gives implied dividend carry and a hedging-pressure/sentiment state (P14, P29). For KTB futures carry is yield plus roll-down (P22). For KRW currency futures the basis gives the implied rate differential (P18, P20). P01 found LLM factors largely ignored the basis; the study should test whether explicit financial knowledge fixes that.
3. **Trade with buffers and partial adjustment.** Use an entry threshold stricter than the exit threshold (P11), move partially toward the target (P10), and net signals before trading (P13). Report one-sided turnover and break-even cost per trade for every factor.
4. **Small universe changes the toolbox.** With roughly a dozen liquid KRX contracts, decile sorts (P01, P25) are infeasible; use time-series signals, within-class relative value (e.g. 3Y vs 10Y KTB in DV01-neutral terms, P16) and, for single-stock futures only, cross-sectional ranks.
5. **Investor-type flow is a Korean-specific candidate.** Foreign institutions are the most informed futures traders (P28); daily foreign net futures flow is a candidate state variable, to be tested at multi-day horizons where trading costs are small relative to the move.
6. **Count every LLM candidate as a test.** Apply a t > 3 style hurdle (P33), deflated Sharpe with the total number of generated factors and agent iterations (P34), and a reality check / SPA test over the full candidate set (P35, P36). Keep a sealed test period after the LLM's training cutoff (P01, P32).
7. **Use the LLM as a gate or hypothesis writer, not an unconstrained formula generator.** P06 (8B model screening a fixed pool) and P02 (originality and complexity regularisers) are the closest designs to an 8B-parameter, 8k-context setting.
8. **Evaluate net of realistic friction.** Flat small fees (P01) are not enough; the evaluation should include half-spread or tick cost per side, roll costs at expiry, and capacity, consistent with P11 and P12.

## Verification log

Bibliographic fields were checked on 2026-11-30. 'Crossref' means the Crossref REST API record for the DOI (title, authors in order, container, volume, issue, pages, year). Content notes say where the summary came from.

| paper_id | verified | fields verified | source URL(s) | notes |
|---|---|---|---|---|
| P01 | Y | title, authors (order), journal, vol/issue/pages, online date, DOI; arXiv id, date, data and method details (arXiv v1 HTML) | https://api.crossref.org/works/10.1002/fut.70061 ; https://arxiv.org/abs/2509.23609 ; https://arxiv.org/html/2509.23609v1 | Journal author order differs from arXiv v1. Content from abstract and arXiv v1 HTML (first ~100k chars). |
| P02 | Y | title, authors, KDD'25 proceedings, pages, DOI, arXiv id, abstract | https://api.crossref.org/works/10.1145/3711896.3736838 ; https://arxiv.org/abs/2502.16789 | 81%/30% figures from a search summary only. |
| P03 | Y | title, authors, venue, pages, DOI, arXiv id | https://api.crossref.org/works/10.18653/v1/2025.emnlp-demos.14 ; https://arxiv.org/html/2308.00016v2 | Competition claim from search summary of the paper. |
| P04 | Y | title, authors, date, arXiv id, abstract | https://arxiv.org/abs/2402.03755 | No journal reference. |
| P05 | Y | title, authors, NeurIPS 2025 D&B, arXiv id, abstract | https://arxiv.org/abs/2505.15155 ; https://papers.nips.cc/paper_files/paper/2025/hash/ac5c2b6e423883cbcacbcccf88491b78-Abstract-Datasets_and_Benchmarks_Track.html | Data universe not re-checked. |
| P06 | Y | title, authors, date, arXiv id, abstract numbers, NeurIPS 2026 workshop poster | https://arxiv.org/abs/2512.23515 ; https://neurips.cc/virtual/2026/171189 | Workshop, not main track. |
| P07 | Y | title, author, venue, issue, pages, DOI | https://api.crossref.org/works/10.1002/wilm.10525 | Content from general knowledge of paper; holding-period and correlation statements hedged. |
| P08 | Y | title, authors, KDD'23, pages, DOI, arXiv id | https://api.crossref.org/works/10.1145/3580305.3599831 ; https://arxiv.org/abs/2306.12964 | Data universe not re-checked. |
| P09 | Y | title, authors, AAAI vol/issue/pages, DOI, abstract | https://api.crossref.org/works/10.1609/aaai.v39i12.33365 ; https://arxiv.org/abs/2406.18394 | Content from abstract. |
| P10 | Y | title, authors, vol/issue/pages, DOI, abstract | https://api.crossref.org/works/10.1111/jofi.12080 | Content from abstract. |
| P12 | partial | title, authors, SSRN DOIs (2012 and 2018 versions), abstract via AQR page | https://api.crossref.org/works/10.2139/ssrn.2294498 ; https://api.crossref.org/works/10.2139/ssrn.3229719 ; https://www.aqr.com/Insights/Research/Working-Paper/Trading-Costs-of-Asset-Pricing-Anomalies | Unpublished working paper -> partial. |
| P13 | Y | title, authors, vol/issue/pages, DOI, abstract | https://api.crossref.org/works/10.1093/rfs/hhz085 | Content from abstract. |
| P14 | Y | title, authors, vol/issue/pages, DOI; abstract content via search | https://api.crossref.org/works/10.1093/rfs/1.2.137 | Content from abstract. |
| P15 | Y | title, authors, vol/issue/first page, DOI; abstract content via search | https://api.crossref.org/works/10.2307/2331010 | Last page 468 from RePEc listing. |
| P16 | Y | title, authors, vol/issue/pages, DOI | https://api.crossref.org/works/10.3905/jfi.1991.692347 | Content from general knowledge. |
| P17 | Y | title, authors, vol/issue/pages, DOI, abstract | https://api.crossref.org/works/10.1257/0002828053828581 | Content from abstract. |
| P18 | Y | title, author, vol/issue/pages, DOI | https://api.crossref.org/works/10.1016/0304-3932(84)90046-1 | Content from general knowledge. |
| P19 | Y | title, authors, vol/issue/pages, DOI; abstract via search | https://api.crossref.org/works/10.1093/rfs/hhr068 | Cost treatment from general knowledge. |
| P20 | Y | title, authors, vol/issue/pages, DOI, abstract | https://api.crossref.org/works/10.1111/jofi.12620 | Content from abstract. |
| P21 | Y | title, authors, vol/issue/pages, DOI, abstract (RePEc) | https://api.crossref.org/works/10.1016/j.jfineco.2012.06.009 ; https://ideas.repec.org/a/eee/jfinec/v106y2012i3p660-684.html | Content from abstract. |
| P22 | Y | title, authors, vol/issue/pages, DOI, abstract (RePEc) | https://api.crossref.org/works/10.1016/j.jfineco.2017.11.002 ; https://ideas.repec.org/a/eee/jfinec/v127y2018i2p197-225.html | Signal definitions from general knowledge. |
| P23 | Y | title, authors, vol/issue/pages, DOI, abstract | https://api.crossref.org/works/10.1111/jofi.12096 | Content from abstract. |
| P24 | Y | title, authors, vol/issue/pages, DOI, abstract (RePEc) | https://api.crossref.org/works/10.1016/j.jfineco.2011.11.003 ; https://ideas.repec.org/a/eee/jfinec/v104y2012i2p228-250.html | Content from abstract. |
| P25 | Y | title, authors, vol/issue/pages, DOI | https://api.crossref.org/works/10.1111/j.1540-6261.1993.tb04702.x | Content from general knowledge. |
| P26 | Y | title, authors, vol/issue/pages, DOI, abstract | https://api.crossref.org/works/10.1111/jofi.12021 | Content from abstract. |
| P11 | Y | title, authors, vol/issue/pages, DOI; abstract via NBER/EconPapers search | https://api.crossref.org/works/10.1093/rfs/hhv063 ; https://www.nber.org/papers/w20721 | Content from abstract. |
| P27 | Y | title, authors, vol/issue/pages, DOI, abstract (RePEc) | https://api.crossref.org/works/10.1002/(sici)1096-9934(199904)19:2<217::aid-fut5>3.0.co;2-8 ; https://ideas.repec.org/a/wly/jfutmk/v19y1999i2p217-232.html | Content from abstract. |
| P28 | Y | title, author, vol/issue/pages, DOI, abstract | https://api.crossref.org/works/10.1002/fut.21637 | Content from abstract. |
| P29 | Y | title, authors, vol/issue/pages, DOI, abstract | https://api.crossref.org/works/10.1002/fut.22594 | Content from abstract. |
| P30 | Y | title, authors, vol/issue/pages, DOI | https://api.crossref.org/works/10.1016/S0304-405X(03)00206-X | No abstract retrieved; content from general knowledge. |
| P31 | Y | title, authors, vol/issue/pages, DOI, abstract (RePEc) | https://api.crossref.org/works/10.1016/j.jacceco.2014.06.001 ; https://ideas.repec.org/a/eee/jaecon/v58y2014i1p41-58.html | Content from abstract. |
| P32 | Y | title, authors, vol/issue/pages, DOI, abstract | https://api.crossref.org/works/10.1111/jofi.12365 | Content from abstract. |
| P33 | Y | title, authors, vol/issue/pages, DOI; t>3.0 via search of abstract | https://api.crossref.org/works/10.1093/rfs/hhv059 | Content from abstract. |
| P34 | Y | title, authors, vol/issue/pages, DOI | https://api.crossref.org/works/10.3905/jpm.2014.40.5.094 | Content from general knowledge. |
| P35 | Y | title, author, vol/issue/pages, DOI | https://api.crossref.org/works/10.1111/1468-0262.00152 | Content from general knowledge. |
| P36 | Y | title, author, vol/issue/pages, DOI | https://api.crossref.org/works/10.1198/073500105000000063 | Content from general knowledge. |

Additional market facts used in FINANCIAL_KNOWLEDGE_BASE.md were checked on KRX pages: 3Y/10Y/30Y KTB futures underlying = KTB with 5% coupon, semi-annual coupon payment, cash settled against a basket of bonds (https://global.krx.co.kr/contents/GLB/02/0201/0201040501/GLB0201040501.jsp, .../0201040503/GLB0201040503.jsp, .../0201040506/GLB0201040506.jsp); KOSPI200 futures last trading day = second Thursday of the contract month (search result citing https://global.krx.co.kr/contents/GLB/02/0201/0201040201/GLB0201040201.jsp); EUR futures: physical delivery, last trading day third Monday (https://global.krx.co.kr/contents/GLB/02/0201/0201040604/GLB0201040604.jsp); single-stock futures: last trading day second Thursday, quarterly and non-quarterly months (https://global.krx.co.kr/contents/GLB/02/0201/0201040401/GLB0201040401.jsp).

Candidates checked and not included: none of the must-check candidates turned out to be non-existent; all were verified and included. For Korean studies, three verifiable Journal of Futures Markets papers on KOSPI200 futures were included; Korean-language journal papers found in searches were not included because their full bibliographic and content details could not be checked.
