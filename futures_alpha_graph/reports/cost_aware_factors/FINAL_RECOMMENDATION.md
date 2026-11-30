# FINAL_RECOMMENDATION: Track 1 v2 — Cost-Aware LLM Factor Discovery (caf-1.0)

## Verdict: **RESEARCH ONLY**

- There is no strategy to trade on DEMO.
- The study answers its main research question with a measurable effect: cost information lowers turnover by 72%.
- It also shows clearly why that effect is not enough on its own.

Branch `research/cost-aware-korean-factors`, with commits `f8acca5` (pre-registration) and the results commit. LLM cost $0, NH calls 0, orders 0, paid data $0.

## Answers to the 15 questions

| # | Question | Answer (measured) |
|---|---|---|
| 1 | What data was added per asset class? | **Common:** days to expiry, calendar spread, annualised carry, and corrected tick/cost per day. **Index:** VKOSPI, KOSPI200 level, CIP-implied KRW short rate. **KTB:** implied 3Y/10Y/30Y yields (5% notional bond), BOK base rate, US 3M/2Y/10Y (FRED, 2-day lag). **FX:** USD/JPY/EUR spot (data.go.kr), CIP rate differential, broad dollar index (10-day lag), VIX. **Single stocks:** underlying close only. Stock volume, market cap, investor flows, dividends, ECOS cash yields and historical spreads could **not** be obtained (key not registered / no key / login required) |
| 2 | How many of the 120 new LLM factors are valid? | **48 of 120** (B2 24, B3 11, B4 13). The failures: 45 unit mismatches, 16 exact repeats or constant multiples, 7 invented variables, 4 with no coverage. None failed the look-ahead test |
| 3 | What hypotheses and formulas were generated per class? | **Index:** carry/basis trends, VKOSPI–volume correlation, CIP rate differential vs premium. **KTB:** US–Korea long-rate spreads (`us10y − ktb10y`), curve slope vs the US curve, policy-rate expectations. **FX:** premium relative to its average, BOK rate vs implied KRW rate, VIX × volume. **Single stocks:** basis/carry, OI-to-volume, volatility-adjusted carry. Full list: `ALL_FACTORS.csv`, Factor Discovery Lab |
| 4 | Did B3 produce better factors than B2? | **No.** Validity 28% vs 60% (knowledge led to longer macro sums with unit errors); \|rank IC\| 0.014 vs 0.013 (n.s.); valid median net Sharpe −1.32 vs −0.53 |
| 5 | Is B4 better than B3 after costs? | **Not on the primary ITT test** (degenerate: both medians 0, p = 1). Valid only: −0.52 vs −1.32 (p = 0.10); with the P2 buffer +0.05 vs −0.52. Under rising costs B4 degrades far less (C2 −0.08 vs −0.51) |
| 6 | Does cost information reduce turnover? | **Yes.** 0.30 vs 1.08 per day (−72%, p = 0.010). Declared holding period 10 vs 5 days. Break-even cost is not higher (2.4 vs 2.8bp) |
| 7 | Which class has the strongest predictability? | Highest median \|rank IC\| is KTB (0.023), then FX (0.020), index (0.016), single stocks (0.009). The largest *gross* portfolio Sharpe is in single stocks (basis/carry 2.5), which costs wipe out |
| 8 | Were valid signals found in index, KTB and FX futures? | **Not robustly.** The best are B4's KTB US–Korea spread factors (net 0.6–1.0, t ≤ 1.97, negative in F1, three versions of one bet) and B2-C-04 (BOK − implied KRW rate, FX, net 0.70). None survives BH-FDR or the reality check |
| 9 | Did low turnover overcome single-stock costs? | **Partly.** Persistence predicts net performance (ρ = 0.77). P1_20 adds +1.58 median net Sharpe vs daily. But the median single-stock factor stays negative except under P3, whose positive cases are 1–2-name concentration bets with 10 days giving 55–64% of the PnL |
| 10 | Better than the Chinese paper's factors? | Class-specific factors beat Paper-40 on the same data (+0.25 net Sharpe, p = 0.008), but both are negative after costs (−0.32 vs −0.57, P2). The selection rule still picked mostly B0/B1 factors (41 of 48 picks) |
| 11 | Did multiple testing and robustness pass? | **No.** 0/282 pass BH-FDR; P0 reality check p = 0.996; selected portfolio net Sharpe −0.38, deflated Sharpe ≈ 0, positive in 1/3 folds; no group is positive across regimes |
| 12 | Are there factors computable from NH data alone? | **Yes** (NH plus the free FRED/BOK series): 46 B0, 128 B1, 24 B2, 10 B3, 12 B4 valid factors. Only `amt()` factors are not. Spot-based inputs need a daily post-close NH snapshot from day 1 (NH keeps no history) |
| 13 | Can it trade on the NH DEMO account? | **No.** There is no validated candidate. At ~100M KRW the index sleeve rounds to 0 contracts (e.g. KOSPI200 0.07 mini contracts), KTB is binary 0/±1 (104–118M notional), and margin was not retrieved |
| 14 | What data should be obtained next? | (1) KRX investor flows (KRX Open API key); (2) ECOS cash KTB yields and the CD rate (free ECOS key); (3) the data.go.kr stock-price API registration for the existing key; (4) a pre-registered daily NH post-close snapshot to measure real spreads (C5) and the opening-auction cost; (5) expected dividends (DART / dividend futures) |
| 15 | Is there a strategy worth using for the final project? | **Not as a trading strategy.** As a research deliverable, yes: the pre-registered B2/B3/B4 experiment, its negative and positive findings (turnover effect, persistence, policy > prompt) and the site's Factor Discovery Lab are a complete, honest result |

## Recommendations

1. **Do not run DEMO trading** with any factor from this study.
2. To pursue the H2 question further:
   - The binding constraint was model capacity.
   - A caf-1.1 run with a stronger model is the right next experiment. It needs your approval of a paid budget (estimate before any call) and a new pre-registration.
   - Keep everything else identical: the same prompts, the same validation, the same engine.
   - Fix the ITT design so that the primary metric is not degenerate. For example, the primary unit could be valid-only with validity rate as a co-primary, or the mean instead of the median.
3. Treat **"low-turnover policy first, factor second"** as the design rule for Korean futures. Any future factor should be evaluated at P1_20 / P2 by default.
4. Forward-track, virtually only, the hypothesis that the US–Korea long-rate spread predicts KTB futures (B4-B-03), under `FORWARD_TEST_PROTOCOL.md`. Start only after you approve the read-only collector. It is a hypothesis, not a validated signal.
