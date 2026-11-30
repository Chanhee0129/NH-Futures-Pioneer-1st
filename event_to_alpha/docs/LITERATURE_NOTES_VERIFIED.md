# Event-to-Alpha: verified literature notes (agent draft)

Compiled 2026-12-01 by a research agent with WebSearch/WebFetch. Every claim below names
the URL actually read. Where a publisher page blocked access (Wiley, AEA, ScienceDirect
returned HTTP 403; City Univ. repository returned a bot wall), the claim comes from the
authors' working-paper PDF or a bibliographic index (IDEAS/RePEc, NBER), and that is
stated explicitly. Quotes are kept under 15 words; everything else is paraphrase.

Evidence-type legend (strict):
- PRICE_REACTION: contemporaneous price response or association around an event. Says
  nothing about whether a forecaster could have profited.
- PREDICTIVE_OOS: forecasts formed only from information available before the target
  window, evaluated on held-out data.
- NET_TRADING_PROFIT: a trading rule evaluated after transaction costs.
- DATASET / METHOD: a resource or technique, not an empirical claim about alpha.

---

## 1. Boehm & Kroner, "The U.S., Economic News, and the Global Financial Cycle"

- Verification: VERIFIED (bibliographic data from publisher; numbers from the authors'
  Fed IFDP version, which carries the published-version acknowledgements to the editor).
- Exact title on publisher page: "The U.S., Economic News, and the Global Financial Cycle"
  (IFDP/NBER working versions spell it "The US, ...").
- Authors: Christoph E. Boehm (UT Austin, NBER), T. Niklas Kroner (Federal Reserve Board).
- Venue: Review of Economic Studies, vol. 93, issue 1 (January 2026), pp. 215-249;
  published online 4 April 2025. DOI 10.1093/restud/rdaf020.
  Source: https://academic.oup.com/restud/article/93/1/215/8105821 (DOI redirect target).
- Working versions: Fed IFDP 1371 (Feb 2023), NBER WP 30994.
  Source for numbers: https://www.federalreserve.gov/econres/ifdp/files/ifdp1371.pdf
- Sample: 27 national stock indexes, intraday (Refinitiv Tick History), Oct 1996 - Dec 2019;
  12 headline US releases from the Bloomberg US Economic Calendar (Capacity Utilization,
  CB Consumer Confidence, Core CPI, Core PPI, Durable Goods, GDP advance, Initial Jobless
  Claims, ISM Manufacturing, New Home Sales, Nonfarm Payrolls, Retail Sales, UMich
  Sentiment prelim). (IFDP Table 1, Table 2.)
- Korea is NOT in the sample. The authors state Asian and Australian equity markets are
  closed at almost all US release times and were therefore excluded (IFDP Sec. 3.2).
- Method: high-frequency event study. Surprise = actual minus Bloomberg median
  expectation, standardized to 1 SD; Initial Jobless Claims sign flipped so positive means
  good real-activity news. Window: 30 minutes (t-10 to t+20 min). Pooled panel regressions
  with two-way clustered SEs, controls for other releases in the same window. Lower
  frequency explanatory power via Altavilla-Giannone-Modugno (2017) method, including
  Gurkaynak-Kisacikoglu-Wright (2020) non-headline news factors.
- Key numbers (IFDP Table 3 / Table 8, per 1 SD surprise, pooled across countries, bp):
  - Foreign stock index: NFP +17.06, GDP advance +17.60, CB Confidence +12.35, ISM +11.71,
    Retail Sales +10.52; Core CPI -8.84, Core PPI -4.87.
  - Foreign 10Y yields rise after all 12 releases; NFP +1.69 bp.
  - Real-activity news: stocks UP and yields UP together. Inflation news: yields UP,
    stocks DOWN.
  - US news explains on average 23% of quarterly variation of foreign stock indexes;
    about 15% (VIX) and 25% (commodity factor) at quarterly frequency.
  - Explanatory power for USD exchange rates is described as typically very small.
  - No pre-release drift detected in international equities (IFDP Online App. Fig. C2).
- Evidence type: PRICE_REACTION (plus variance attribution). No out-of-sample forecasting,
  no trading strategy, no costs.
- Adopt for Event-to-Alpha:
  1. Surprise definition: (actual - consensus median) / SD(surprise); flip claims sign.
  2. Sign convention by category: growth surprise -> equity +, yields +; inflation
     surprise -> equity -, yields +. Encode as separate features, not one "good/bad" score.
  3. Release list and control-for-coincident-releases logic (e.g., NFP with unemployment
     rate in the same window).
- Caveats for Korean futures: no Korean or Asian market in the sample; the mechanism
  (risk-taking capacity) is inferred for markets open at release time. For Korea the
  first tradable reaction pre-2025 was in the CME/Eurex-linked night session (KOSPI200,
  mini KOSPI200, USD futures) or at the next KRX day open (KTB futures). FX effects were
  small, which is a warning for USD/KRW signals.

## 2. Kerssenfischer & Schmeling, "What Moves Markets?"

- Verification: PARTIAL. Bibliographic record verified; numbers come from the Bundesbank
  Discussion Paper 16/2022 (April 2022), not the published JME text (publisher and the
  City Univ. repository copy were inaccessible to the agent). Published numbers may differ.
- Authors: Mark Kerssenfischer (Deutsche Bundesbank), Maik Schmeling (Goethe Univ. Frankfurt, CEPR).
- Venue: Journal of Monetary Economics, vol. 145 (2024), article 103560.
  DOI 10.1016/j.jmoneco.2024.103560.
  Sources: https://ideas.repec.org/p/zbw/bubdps/162022.html (lists published version);
  DP PDF https://www.bundesbank.de/resource/blob/891108/c1f55a2bb82646f030027c903f635875/472B63F073F071307366337C94F8C870/2022-05-20-dkp-16-data.pdf;
  https://bundesbank.de/en/publications/research/research-brief/2022-51-what-moves-markets-895718;
  https://www.suerf.org/suerf-policy-brief/53423/what-moves-markets
- Sample: 15-minute futures-based prices, March 2002 - September 2020 (DP version);
  US and euro-area (German) 2/5/10Y yields and stock indexes; up to 14 hours per day
  (2 a.m.-4 p.m. ET).
- Method: time-stamped database of 400+ scheduled series plus central bank events,
  auctions, and ad hoc events; 45-minute window (-15/+30 min). Does NOT measure surprise
  vs. consensus; instead flags "important" series whose release raises return variance
  (dummy regression with realized-power controls). Share of variance in event windows
  is "explained".
- Key numbers (DP):
  - News windows explain roughly half (about 50%) of bond and stock variance; Research
    Brief gives 41-53% range.
  - Only 55-85 of 400+ series are "important" per asset; ~20% of windows contain news,
    ~8% contain important news.
  - US 10Y yield: ad hoc 11%; top-10 scheduled -> above 30%; all important -> slightly
    above 50%.
  - US employment report is by far the most important release; 20 of the top 25 releases
    are US; FOMC statement, minutes, and Fed Chair speeches are in the top list.
  - Category shares of explained variance: growth ~35%, monetary ~20%, inflation least
    important in 2002-2020.
  - Foreign news: ~20% of explained US yield variance, up to 60% for EA yields; ~40% for
    US stocks and ~70% for EA stocks.
  - Persistence: R2 rises slightly from intraday to daily (no reversal within 24h), falls
    slightly at weekly-quarterly horizons (some mean reversion).
  - FOMC and ECB surprises partly predictable from prior news reactions (adj. R2 9-14%
    in-sample; authors explicitly do not run a large OOS exercise).
- Evidence type: PRICE_REACTION (variance attribution) + DATASET. No net trading result.
  The monetary-surprise predictability is in-sample.
- Adopt:
  1. Event taxonomy: Macro Release / Central Bank / Auction / Ad Hoc, with scheduled vs.
     unscheduled flags.
  2. "Importance" screen: keep only releases that measurably raise variance of the target
     asset before modelling direction.
  3. Expect continuation (not reversal) over the first 24h; useful prior for the US-close
     to Korea-open-to-close horizon, but it was measured in US/EA markets only.
- Caveats: unsigned variance shares, not directional alpha; no Asian assets; the
  inflation-is-least-important result is specific to 2002-2020 and likely fails in
  2021-2024.

## 3. Bybee, Kelly, Manela & Xiu, "Business News and Business Cycles"

- Verification: VERIFIED (bibliographic data via NBER page; numbers from NBER WP 29344
  PDF). Wiley publisher page returned 403, so numbers in the JF version were not read.
- Venue: Journal of Finance, vol. 79, no. 5 (2024), pp. 3105-3147. DOI 10.1111/jofi.13377.
  Sources: https://www.nber.org/papers/w29344 ;
  https://www.nber.org/system/files/working_papers/w29344/w29344.pdf
- Sample: full text of ~800,000 Wall Street Journal articles, 1984-2017; monthly
  aggregation.
- Method: LDA topic model; K = 180 topics chosen by cross-validation; topic "attention"
  shares; lasso selecting five topics; text-augmented VAR; narrative retrieval.
- Key numbers (WP): news attention explains 25% of contemporaneous monthly aggregate
  stock-market return variation (in-sample). Out-of-sample R2 with an expanding window
  (refit yearly, fitted values for next year) is 17.8% for market returns and 43.6% for
  market volatility. "Recession" attention is the strongest predictor of future
  macroeconomic outcomes in the VAR.
- Evidence type, strictly: the 25%/17.8% figures are CONTEMPORANEOUS fits (same-month
  topics explain same-month returns) evaluated with out-of-sample parameters. That is
  PRICE_REACTION/association with OOS parameter stability, not ex-ante return
  predictability. The VAR forecasting result is for macro variables. No trading test.
- Adopt:
  1. Topic-attention features as slow-moving regime variables (e.g., "recession",
     "problems" attention) to condition event responses.
  2. Expanding-window OOS evaluation protocol with a fixed small number of lasso-selected
     features.
- Caveats: monthly US data; does not speak to daily Korea open-to-close returns; WSJ text
  licensing.

## 4. Jarocinski & Karadi, "Deconstructing Monetary Policy Surprises - The Role of Information Shocks"

- Verification: VERIFIED (bibliographic data via IDEAS; numbers from ECB WP 2133 revised
  June 2018; AEA page returned 403, so AEJ text was not read and published numbers may
  differ slightly).
- Venue: American Economic Journal: Macroeconomics, vol. 12, no. 2 (April 2020), pp. 1-43.
  DOI 10.1257/mac.20180090.
  Sources: https://ideas.repec.org/a/aea/aejmac/v12y2020i2p1-43.html ;
  https://www.ecb.europa.eu/pub/pdf/scpwps/ecb.wp2133.en.pdf
- Sample (WP): 239 FOMC announcements, 1990-2016 (updated Gurkaynak-Sack-Swanson data);
  30-minute windows; 3-month fed funds futures and S&P 500 changes; euro-area ECB
  announcements with swap rates and stocks.
- Method: Bayesian VAR with high-frequency surprises and sign restrictions. Policy shock:
  rate and stocks move in opposite directions. Information shock: same direction.
  Robustness "poor man's sign restrictions": assign the whole surprise to policy if the
  stock move has opposite sign, otherwise to information.
- Key numbers (WP): about one third (34%) of FOMC announcements show positive
  rate-stock co-movement; almost half for ECB. Information shocks account for around
  50% of high-frequency variation in the euro area vs 33% in the US. Poor man's proxy
  correlates 88% (policy) and 54% (information) with the full sign-restriction shocks.
- Evidence type: METHOD + PRICE_REACTION. No forecasting or trading.
- Adopt:
  1. Decompose each FOMC surprise into policy vs. information components using the sign
     of the joint (US 2Y or FF futures, S&P/ES) move in the release window. The poor-man
     rule is directly implementable from intraday US data.
  2. Map to Korean targets with opposite expected signs: a pure hawkish policy shock
     implies KOSPI200 down / KTB yields up; a positive information shock implies KOSPI200
     up with yields up.
- Caveats: identification is ex post (needs the post-announcement move); FOMC is at
  14:00 ET = 03:00/04:00 KST, inside the KRX night session since June 2025, so the
  Korean day-session reaction may be largely pre-absorbed.

## 5. Fung, Lam & Lam, "Do the Prices of Stock Index Futures in Asia Overreact to U.S. Market Returns?"

- Verification: PARTIAL. Title/authors/venue/abstract verified; full text (sample period,
  markets, cost assumptions, magnitudes) not accessible (ScienceDirect 403).
- Authors: Alexander Kwok-Wah Fung, Kin Lam, Ka-Ming Lam.
- Venue: Journal of Empirical Finance, vol. 17, no. 3 (June 2010), pp. 428-440.
  Sources: https://ideas.repec.org/a/eee/empfin/v17y2010i3p428-440.html ;
  https://scholars.hkbu.edu.hk/en/publications/do-the-prices-of-stock-index-futures-in-asia-overreact-to-us-mark/
- Findings (abstract only): intraday price reversals in Asian index futures after extreme
  US market moves; profitable after transaction costs; not explained by risk, liquidity
  or bid-ask spread; overreaction stronger in the later sub-period; greatly reduced after
  calm-down periods; attributed to behavioural bias.
- Evidence type: NET_TRADING_PROFIT claimed (abstract). Sample, cost level and whether
  the test is out-of-sample: UNVERIFIED.
- Adopt: conditioning on extreme US returns (threshold events) and testing open-to-close
  reversal, not continuation, for the Korean day session.
- Caveats: pre-2010 data; which Asian markets is UNVERIFIED; superseded for Korea by the
  night session (see refs 6 and 10).

## 6. Han, Hwang & Ryu, "Market Overreaction and Investment Strategies"

- Verification: PARTIAL. Title/authors/venue/abstract verified; full text not accessible
  (Durham repository and T&F returned 403).
- Authors: Chulwoo Han, Soosung Hwang, Doojin Ryu.
- Venue: Applied Economics, vol. 47, issue 54 (2015, issue dated November), pp. 5868-5885.
  DOI 10.1080/00036846.2015.1058913. (Some catalogues list 2016.)
  Source: https://ideas.repec.org/a/taf/applec/v47y2015i54p5868-5885.html
- Findings (abstract): data from 1996; KOSPI200 index futures overreacted to S&P 500
  returns in 2000-2009 (Korean "growth stage"); overreaction disappeared after KOSPI200
  overnight futures were introduced in 2009; Kelly-criterion and VaR strategies earned
  significant profits after transaction costs and risk during the growth stage, but
  profits weakened after the overnight market opened.
- Evidence type: NET_TRADING_PROFIT (pre-2009 only; abstract-level). Whether profits are
  OOS: UNVERIFIED.
- Adopt: explicit regime break at the start of night trading; test overreaction only with
  the night session return included in the information set.
- Caveats: the edge is reported to vanish post-2009, which is the period our project
  trades. Treat as a negative prior for "US close -> Korea open reversal" alpha.

## 7. CAMEF (KDD 2025)

- Verification: VERIFIED (arXiv abstract page and v3 HTML; GitHub repo).
- Title: "CAMEF: Causal-Augmented Multi-Modality Event-Driven Financial Forecasting by
  Integrating Time Series Patterns and Salient Macroeconomic Announcements".
- Authors: Yang Zhang, Wenbo Yang, Jun Wang, Qiang Ma, Jie Xiong.
- Venue: KDD '25 (31st ACM SIGKDD), Toronto, Aug 2025; arXiv 2502.04592 (v1 7 Feb 2025,
  v3 8 Aug 2025). Comments field: "Accepted in SIGKDD 2025".
  Sources: https://arxiv.org/abs/2502.04592 ; https://arxiv.org/html/2502.04592v3 ;
  https://github.com/lakebodhi/CAMEF
- Data: six US release types (FOMC 255, UI claims 913, Employment 363, GDP advance 333,
  CPI 357, PPI 348 events) with 5-minute bars for S&P 500, Dow, NASDAQ-100, 1-month and
  5-year Treasury (paper) - the GitHub README says 10-year Treasury, an inconsistency.
  Sample dates are inconsistent across the paper (abstract 2008-Apr 2024; Sec. 4 says
  2004-2024; Table 1 per-event starts 1993-2002).
- Method: RoBERTa text encoder + MOMENT time-series encoder + GPT-2 decoder; LLaMA-3-8B
  generates 10 sentiment-shifted counterfactual versions of each release; triplet loss
  pulls the true event embedding closer to the price path than counterfactuals.
- Results: best in 24/30 settings; average MSE reduction 62.55% vs iTransformer and
  33.55% vs TEST; horizons 35/70/140 five-minute steps. Metrics MSE/MAE only.
- Evidence type: PREDICTIVE_OOS for intraday price-path error on a 6:2:2 split; no trading,
  no costs, no significance tests or seed variance.
- Adopt:
  1. Counterfactual augmentation (same release, sentiment-perturbed numbers) as a
     robustness test for our LLM event scorer: does the predicted sign flip when the
     surprise flips?
  2. Per-release-type event schema (FOMC, claims, employment, GDP, CPI, PPI).
- Caveats: US assets only, intraday horizons, unclear chronological split, no
  economic-value test. Not evidence of tradable alpha.

## 8. What Moves Markets? event database

- Verification: VERIFIED (project page read).
  Source: https://markkersen.github.io/WhatMovesMarkets/
- Contents: 51,571 events from 01.03.2002; four types - Macro Release 27,627; Central Bank
  8,670 (Fed, ECB, BoJ, BoE, BoC, RBA, SNB, Riksbank; press releases, minutes, speeches,
  press conferences); Auction 14,055 (mainly US, DE, FR, IT, ES); Ad Hoc 1,219 (OPEC,
  ratings, geopolitical/financial shocks). Fields: start/end timestamps in US Eastern and
  CET, type/subtype/subsubtype, description, source link, scheduled and unscheduled flags.
  Macro releases filtered to those LASSO-deemed important for some asset. CSV download.
- End date of coverage, license and surprise/consensus values: not stated on the page
  (UNVERIFIED). No consensus values implies we must source surprises separately.
- Evidence type: DATASET.
- Adopt: timestamps and taxonomy as the event calendar backbone (convert ET to KST,
  handle DST); the Ad Hoc list for unscheduled shocks.
- Caveats: license unknown; no Korean/BoK events; may not extend through 2024-2026.

## 9. FinDKG

- Verification: VERIFIED (project page, arXiv HTML v1, EconPapers record; repo README).
- Title (arXiv/ICAIF): "FinDKG: Dynamic Knowledge Graphs with Large Language Models for
  Detecting Global Trends in Financial Markets". Repo README uses an older title
  ("...for Global Finance") and says "under review".
- Authors: Xiaohui Victor Li, Francesco Sanna Passino (Imperial College London).
- Venue: ICAIF '24 (5th ACM Int. Conf. on AI in Finance), pp. 573-581; arXiv 2407.10909.
  Sources: https://xiaohui-victor-li.github.io/FinDKG/ ; https://arxiv.org/html/2407.10909v1 ;
  https://econpapers.repec.org/paper/arxpapers/2407.10909.htm ;
  https://github.com/xiaohui-victor-li/FinDKG
- Data: ~400,000 WSJ articles 1999-2023 via web archives; 13,645 entities, 12 entity
  types, 15 relation types; 144,062 temporal facts (train 119,549 / val 11,444 / test
  13,069). Extraction by fine-tuned ICKG LLM trained on GPT-4 labels.
- Results: KGTransformer ~10% better MRR/Hits vs RE-Net/EvoKG on FinDKG (figure only;
  project page says ~15%); does not beat EvoKG on ICEWS14. AI-theme long-only S&P 500
  portfolio 30 Jun 2022 - 29 Dec 2023: annualized 39.6%, Sharpe 1.81 vs QQQ 29.8%/1.32.
  Transaction costs not mentioned.
- Evidence type: DATASET/METHOD; the portfolio result is a gross, 18-month,
  single-theme backtest - not NET_TRADING_PROFIT.
- License: project page says dataset is non-commercial research use only; repo states
  GPL-3.0 for code.
- Adopt: entity/relation schema ideas for linking US events to Korean exposures
  (e.g., semiconductors, USD, rates).
- Caveats: equity thematic focus; no macro-futures application; WSJ-derived data.

## 10. Korean night session: did US-return overreaction weaken?

Institutional facts (VERIFIED):
- The first KOSPI200 futures night market (16 Nov 2009) was CME Globex-linked, not
  Eurex-linked. KRX's own guide lists CME-linked trading 2009 - April 2020 (KOSPI200
  futures, USD futures) and Eurex-linked trading from 2010 to 5 June 2025 (KOSPI200
  options from Aug 2010, mini KOSPI200 futures from Nov 2016, KOSPI200 futures from
  22 Mar 2021, weekly options, USD futures).
  Sources: https://open.krx.co.kr/contents/OPN/01/01041401/Guide_to_Night_Session_in_KRX_Derivatives_Market.pdf (April 2025);
  https://mondovisione.com/news/krx-to-open-nighttime-trading-of-kospi200-futures-on-cme-globex-2011124 ;
  https://www.asiae.co.kr/en/article/2021031510343341497
- KRX's own night session launched 9 June 2025: 18:00-06:00 KST; ten products including
  KOSPI200, mini KOSPI200, USD futures, 3Y KTB and 10Y KTB futures (KTB futures are new
  to night trading). Night trades are treated as T+1 transactions, use T+1 base price,
  and are settled together with T+1 regular trading; equity derivatives get a reduced
  8% price limit at night. Eurex link terminated 5 June 2025.
  Sources: KRX guide above; https://www.asiae.co.kr/en/article/2025052810391020018

Academic evidence found:
- Han, Hwang & Ryu (2015/2016, Applied Economics; ref 6): KOSPI200 futures overreaction
  to S&P 500 disappeared after 2009 overnight futures; strategy profits weakened.
  PARTIAL (abstract). This is the requested follow-up citation.
- Joo, Seon & Lee (2016), "Overnight Trading and Price Discovery over the Course of a
  Trading Day: Evidence from Stock Index Futures in Korea", Asia-Pacific Journal of
  Financial Studies 45(3), pp. 463-491, DOI 10.1111/ajfs.12136. Uses Jan 2009 - Mar 2011
  KOSPI200 futures trade/quote data; overnight trading contributes significantly to
  price discovery. The 26.27% share-of-price-discovery figure was seen only in a search
  snippet from an abstract index - UNVERIFIED. Bibliographic data: PARTIAL.
  Sources: https://law-journals-books.vlex.com/vid/overnight-trading-and-price-855614711 (title/authors/issue/DOI).
- Lee, Woo-baik (2015), "The Performance of After-hours Trading Strategies Using the
  Effect of Price Discovery in the KOSPI200 Nighttime Futures", Korean Finance
  Association joint conference proceedings, pp. 2680-2710 (conference paper, not
  peer-reviewed journal). Abstract: night futures information is reflected in next-day
  open; close-to-open strategies conditioned on night futures were significantly
  profitable, but open-to-close strategies were unprofitable regardless of night futures
  direction. PARTIAL (abstract only). Source: https://m.earticle.net/Article/A249109
- Kim, Choi & Lee (2010), J. of Information Technology Applications and Management
  17(3):151-162: US overnight returns spill over into Korea; KOSPI200 futures show
  open-to-close reversals; intraday system reported profitable. Sample period and cost
  treatment UNVERIFIED. Source: https://koreascience.kr/article/JAKO201006755715664.page
- KRX 2025 own night session: no peer-reviewed study found (as of 2026-12-01).

Implications for timing conventions:
- US 08:30 ET releases = 22:30 KST (EST) / 21:30 KST (EDT); FOMC 14:00 ET = 04:00/03:00
  KST. Both fall inside the night session (18:00-06:00 since June 2025; 18:00-05:00
  before). For KOSPI200/mini/USD futures the first reaction has been tradable at night
  since 2009-2016 depending on product; for 3Y/10Y KTB futures only since June 2025.
- Our target "Korean open-to-close" therefore excludes the bulk of the reaction for
  equity index and USD futures; the residual day-session move is where the 2009+ evidence
  says overreaction-based edges faded.
