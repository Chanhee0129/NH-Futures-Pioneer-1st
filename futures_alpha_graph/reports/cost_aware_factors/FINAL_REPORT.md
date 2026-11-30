# FINAL_REPORT: Track 1 v2 — Cost-Aware LLM Factor Discovery for Korean Futures (caf-1.0)

Written 2026-11-30, on branch `research/cost-aware-korean-factors`.
- The protocol was pre-registered in `f8acca5` before the main generation.
- Generation used a local LLM: 120 factors, 9.5k–18k prompt tokens per arm, **$0**.
- No NH calls; **0 orders** (REAL and DEMO). No paid data.
- Frozen earlier results were not modified: Paper-40 `8dbce73`/`3fa0b5b`, forensic `c83a7ec`, low-cost `4295def`, China `9d14418`.

## Final verdict: **RESEARCH ONLY**

Pre-registered mapping (VERDICT.json):
- No walk-forward candidate met the criteria, and the multiple-testing gates failed.
- Several hypothesis tests are significant:
  - H2 co-primary (turnover);
  - H3 (class-specific vs generic);
  - H4 (signal persistence in single stocks).

## 1. What was built

1. **Code audit and reuse:**
   - The Track 1 KRX panel: 615,509 series-days, 2020-01..2026-11, expired contracts included.
   - The Paper-40 definitions.
   - The corrected low-cost cost matrix.
   - The NH data and timing audit.
   - The China study's lessons (same-day look-ahead, flat-cost errors, overlapping sign windows).
   - The original DSL is untouched; the extended copy is `cdsl.py`.
2. **Literature:** 36 papers, 35 fully verified (`LITERATURE_REVIEW.md`, `PAPER_EVIDENCE.csv`). A knowledge base for each asset class (`FINANCIAL_KNOWLEDGE_BASE.md`) and 4 short prompt packs with no costs and no formulas.
3. **New data** (free, official):
   - FRED: US 3M/2Y/10Y, VIX and the dollar index, with publication lags.
   - The BOK base rate.
   - Derived: KTB implied yields from the 5% notional bond, and a covered-interest-parity KRW short rate (3.27% vs a BOK rate of 3.25% on the last day), annualised carry, calendar spread, days to expiry.
   - **Blocked:**
     - data.go.kr stock API (key not registered);
     - ECOS (no key);
     - investor flows (needs a KRX key or login);
     - dividends;
     - historical spreads.
4. **Universe (point in time):**
   - Equity index: 22 products, about 5 liquid per day.
   - KTB: 3Y/10Y/30Y, 2–3 per day.
   - FX: USD/JPY/EUR, 3 per day.
   - Single stocks: 338 products, about 102 per day.
5. **Experiment:** B0 traditional (49 factor×class units), B1 Paper-40 (39 × 4), B2/B3/B4 LLM (40 each), R0 random (40).
   - All six sets went through the same validation (V1–V6), the same walk-forward engine (4 expanding folds, 20-session embargo) and the same costs (C0–C4).
   - 7 policies (P0–P4) and 4 timings were tested; E4 is primary.
6. **Website:**
   - New pages **Factor Discovery Lab** (#/discovery, every factor including failures) and **Knowledge Graph** (#/kgraph).
   - Cards on Overview, Universe, Backtest, Portfolio Lab, Live Trading and Research Library.
   - Everything is served from `/api/cost_aware`, which reads the computed CSV/JSON outputs.

## 2. Main results

### 2.1 Factor quality

| | B0 | B1 | B2 Vanilla | B3 Finance | B4 Cost |
|---|---|---|---|---|---|
| Factors | 49 | 156 | 40 | 40 | 40 |
| Valid (V1–V6) | 46 (94%) | 152 (97%) | **24 (60%)** | **11 (28%)** | **13 (32%)** |
| Main failure | — | units | duplicates 7, units 7 | units 16, duplicates 8, invented variables 4 | units 22, invented 3 |
| Median rank IC, direction applied (valid) | 0.009 | 0.008 | 0.005 | 0.005 | 0.021 |
| Declared median holding period | — | — | 5 days | 5 days | **10 days** |
| Direction agreement, declared vs train (valid) | 57% | 41% | 45% | 52% | 19% |

Adding knowledge (B3, B4) made the local 8B model write longer macro sums (e.g. `us10y − ktb10y + usdkrw − us3m`), many with unit errors. The second batch of each class often repeated the first batch exactly.

The model mostly ignored the instruction to write "NOT_PROVIDED" only when no costs were given: B4 wrote it in 100% of its factors despite receiving costs. Its stated directions agree with the train-estimated direction less often than chance (19%).

### 2.2 Performance

Historical evaluation 2023-01..2026-11, E4 timing, C3 = commission + 1 tick, valid factors, medians:

| | B0 | B1 | B2 | B3 | B4 | R0 |
|---|---|---|---|---|---|---|
| Gross Sharpe, P0 | 0.08 | 0.09 | 0.19 | 0.31 | 0.30 | −0.07 |
| Net Sharpe, P0 | −0.53 | −0.73 | −0.53 | −1.32 | −0.52 | −0.60 |
| Net Sharpe, P2 buffer | −0.34 | −0.57 | −0.30 | −0.52 | **+0.05** | −0.50 |
| Turnover per day, P0 | 0.34 | 0.73 | 0.39 | 1.08 | **0.30** | 0.20 |
| Average holding days, P0 | 5.0 | 3.1 | 3.0 | 2.8 | 5.4 | 8.0 |
| Break-even cost bp/side, P0 | 0.4 | 0.4 | 0.7 | 2.8 | 2.4 | −0.4 |
| Max drawdown, P0 | −23% | −25% | −20% | −44% | −25% | −23% |
| Share with net Sharpe > 0 (ITT, P0) | 20% | 13% | 10% | 8% | 13% | 15% |
| NH-computable valid factors | 46 | 128 | 24 | 10 | 12 | 36 |

Net Sharpe by asset class (median, valid, C3; P0 / P2):

| Class | B0 | B1 | B2 | B3 | B4 |
|---|---|---|---|---|---|
| Equity index | −0.31 / 0.02 | −0.30 / −0.30 | −0.31 / −0.01 | 0.13 / 0.15 | −0.30 / 0.12 |
| KTB | −0.58 / −0.48 | −1.01 / −0.71 | −1.00 / −0.58 | −1.62 / −0.36 | **0.60 / 0.51** (n = 4) |
| FX | −0.43 / 0.02 | −0.33 / −0.23 | −0.38 / 0.07 | (no valid) | −0.36 / 0.39 (n = 2) |
| Single stock | −0.80 / −0.49 | −2.49 / −2.10 | −1.75 / −1.06 | −1.54 / −1.00 | −2.09 / −1.82 |

### 2.3 Hypotheses (details in STATISTICAL_TEST_REPORT.md)

- **H1 (B3 > B2):** not supported. B3 produced fewer valid factors (28% vs 60%) and no better IC.
- **H2 (B4 > B3 after costs, primary):**
  - The ITT median test was degenerate: both medians are 0, because most factors are invalid. p = 1.
  - **Co-primary turnover: B4 trades 72% less (0.30 vs 1.08, p = 0.010).**
  - Valid-only net Sharpe −0.52 vs −1.32 (p = 0.10).
  - Break-even cost is not higher (2.4 vs 2.8bp).
  - Reading: cost information changed *how often* the factors trade, not how well they predict.
- **H3 (class-specific > generic Paper-40):** supported (+0.25 Sharpe, p = 0.008), but both groups are negative after costs.
- **H4 (persistence beats cost in single stocks):** strongly supported.
  - Spearman(signal autocorrelation, net Sharpe) = 0.77.
  - Holding 20 days instead of rebalancing daily raises net Sharpe by a median of +1.58.
  - Even so, the median single-stock factor stays negative under every policy except P3.
- **H5 (economic > random stability):** not supported (76% vs 75%).
- **Multiple testing:**
  - 0 of 282 factors pass BH-FDR.
  - The P0 reality check gives p = 0.996.
  - Walk-forward selected portfolio: net Sharpe **−0.38** (gross 0.35), C4 −0.89, positive in 1 of 3 complete folds, deflated Sharpe ≈ 0. Its validation Sharpe was 1.2–4.6; its test years had a median of −0.03.

### 2.4 Things that looked good and why they are not strategies

- **B4 KTB macro spreads** (`us10y − ktb10y`, `us10y − ktb3y`, `ktb10y − us10y − us3m`):
  - Net Sharpe 0.6–1.0, holding 30–140 days.
  - Negative in fold F1, strong in 2025–2026.
  - Three versions of the same bet on two instruments, and not significant after multiple testing.
  - A hypothesis for the forward test, not a result.
- **Paper-40 MMM / FPRTI on single stocks with P3:** net Sharpe 1.6 / 1.4, and the exploratory reality check over all 1,974 policy series gives p = 0.009. But P3 holds 1–2 stocks at half the capital, and 10 days make up 55–64% of the PnL. That is a concentration effect.
- **Single-stock basis / carry** (B2-D-01, B3-D-02 and Paper-40 premium factors): gross Sharpe 2.5–2.6, but daily turnover makes them −1.8 net. The futures premium of single stocks mean-reverts too fast for a 12bp-per-side cost, the same conclusion as the Paper-40 audit.

## 3. Why it failed

1. **Model capacity:**
   - The local 8B model was the only model allowed under the cost policy.
   - It often failed at units, invented data, repeated itself and stated directions wrongly.
   - The finance-knowledge prompt *hurt* formula validity.
   - A stronger model might behave differently. That is untested and would need a paid-API approval and a new pre-registration (caf-1.1).
2. **Costs dominate:**
   - The gross predictability of daily KRX futures signals is small (median |rank IC| 0.009–0.023).
   - Tick costs of 1.5–2bp (index, KTB, FX) and about 12.4bp (stocks) consume it unless the holding period is long.
3. **Few independent bets:** 2–5 liquid instruments per class outside single stocks.
4. **Selection noise:** 6-month validation windows across 1,540 configurations select luck, not skill.
5. **DEMO scale:** at about 100M KRW the index sleeve rounds to 0 contracts and the KTB sleeve to 0/±1.

## 4. What is genuinely learned

- Telling the LLM about costs reliably lengthens its intended horizon (declared 10 vs 5 days) and lowers realised turnover by 72%. That is the H2 mechanism.
- **Trading policy matters more than factor generation:**
  - In single stocks, moving from P0 to P1_20 / P2 / P3 raises the median net Sharpe of the same factors by +0.3 to +2.0.
  - Prompting changed nothing significant on predictive power.
- Single-stock futures carry real gross information, in basis and premium, but no tested policy turns it into robust net returns.

See FINAL_RECOMMENDATION.md for the 15 answers and next steps.
