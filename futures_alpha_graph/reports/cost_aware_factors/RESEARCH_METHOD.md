# RESEARCH_METHOD: cost-aware LLM factor discovery for Korean futures (caf-1.0)

Branch `research/cost-aware-korean-factors`. Code: `futures_alpha_graph/research/cost_aware_factors/`. The frozen protocol is `configs/cost_aware_factors.json`, pre-registered in commit `f8acca5`.

## 1. Re-use of earlier work (audited, not modified)

| Earlier study | Commit | What is reused here |
|---|---|---|
| Track 1 KRX dataset (data.go.kr FSC derivative API) | `0099960` | KRX panel of 615,509 series-days, 2020-01-03..2026-11-26, all listed and expired contracts, main and second contract roles, point-in-time eligibility. Raw data stays local (KOGL type 4 licence) |
| Paper-40 fidelity | `8dbce73` / `3fa0b5b` | 39 frozen factor definitions (B1), used unchanged |
| Forensic reference engine | `c83a7ec` | Same position→return→cost accounting conventions. This study's engine is a fresh implementation, cross-checked with known-answer tests |
| Low-cost universe | `4295def` | Corrected daily cost matrix: actual trade ticks rather than ticks inferred from settlement prices; NH online commission rates. Also the NH data-field and timing audit and the ~100M KRW DEMO capital |
| China replication | `9d14418` | Its lessons: the same-day (T0) look-ahead risk, why a flat 5bp-per-day cost is wrong, and why sign windows must not overlap |

No market data was downloaded again. The new downloads were the free official series below.

## 2. Data and features

- **FRED** (no key):
  - DGS3MO, DGS2, DGS10, DFF, SOFR, VIXCLS: an observation dated t is used from KRX date t+2 calendar days onward.
  - DTWEXBGS, DEXKOUS, DEXJPUS, DEXUSEU: H.10 weekly release, so t+10 calendar days.
- **Bank of Korea** base-rate history (official web table), applied from the decision date.
- **data.go.kr stock-price API**: the project key is not registered for it (HTTP 403), so stock-level volume, traded value and market cap are DATA LIMITED.
- **New features** (`features.py`; the accessors are listed in `cdsl.py`):
  - dte: days to expiry.
  - term: calendar spread.
  - carry: annualised premium.
  - yld: KTB futures implied yield from the 5% notional bond.
  - Global series: KOSPI200, VKOSPI, USD/KRW, the 3Y/10Y KTB implied yields, the US yields, VIX, the dollar index, the BOK rate.
  - krwrate: a market-implied KRW short rate from covered interest parity. It ends at 3.27% against a BOK rate of 3.25% on 2026-11-26, which is a sanity check.

## 3. Universe (point in time)

Each instrument is the main contract. It is eligible on a day if, over the trailing 60 sessions, its median volume is at least 100 contracts and its median traded value is at least 1bn KRW, and it traded that day.

| Group | Products | Median eligible per day | Ever eligible |
|---|---|---|---|
| A equity index | 22 | 5 | 22 |
| B KTB | 5 | 2 | 3 |
| C FX | 4 | 3 | 3 |
| D single stocks | 338 | 102 | 257 |

Mini KOSPI200 is excluded from research because it has the same underlying as KOSPI200; it is allowed as the execution contract. ETF, VKOSPI and gold futures are recorded but not part of the core study.

## 4. Factor sets

| Set | n | Source |
|---|---|---|
| B0 Traditional | 49 factor×class units | 10 generic (momentum 20/60/6-1, reversal, carry, roll, volatility, volume surprise, OI change, basis) plus 9 class-specific. Frozen before any result |
| B1 Paper-40 | 39 × 4 classes | `configs/track1_paper40.json`, unchanged |
| B2 Vanilla LLM | 40 | Data dictionary and rules only |
| B3 Finance-aware LLM | 40 | + knowledge pack for the asset class (`KNOWLEDGE_PROMPT_PACKS.json`, about 400 words, no costs and no formulas) |
| B4 Cost-aware LLM | 40 | + knowledge pack + measured KRX costs, ticks, liquidity, data timing, NH contract-count constraints + the brief's §9.5 instruction |
| R0 Random control | 40 | Seeded grammar sampler (H5) |

**Generation:**
- Model and server: local `qwen3:8b-q4_K_M` (digest `500a1f06…`) on Ollama, at $0.
- Decoding: temperature 0.7, top-p 0.9, no thinking, JSON mode, context 8,192.
- Calls: 2 calls × 5 factors per (arm, class). The order is interleaved class → batch → arm, and the seed depends only on (class, batch), so the three arms share seeds.
- The second batch is shown the first batch's formulas, with the same rule for every arm.
- The structure pilot (2 factors per arm) found that writing formulas with a quoted `"X"` broke the JSON. The fix: the model writes the placeholder unquoted, and `prompts.to_dsl` converts it deterministically. Pilot factors were never evaluated.

**Why not a stronger model:** a paid API would have exceeded the approved budget. The project LLM policy blocks new paid calls, and the brief forbids paid calls beyond the approved scope. The local 8B model is the strongest available model, and all three arms use it identically. This is a central limitation.

## 5. Validation V1–V6 (`validate.py`)

- **V1 Syntax:** an allowlisted AST parse, at most 80 nodes, depth ≤ 10, windows ≤ 250, only the placeholder product; it must evaluate without error.
- **V2 Financial:** a dimensional analysis. Adding or subtracting a price, count, money amount, days, a percent rate or an index level against a different unit outside a normalising function is a UNIT_MISMATCH and fails. The declared direction and horizon must be well-formed.
- **V3 Temporal:** prefix truncation at 40/60/80% of the sample; values before the cut must not change. The grammar does not allow negative lags.
- **V4 Redundancy:** a formula identical to an earlier one in the same arm and class (every constant included) fails, as does one with |corr| ≥ 0.999 on train, which catches constant multiples and sign flips. |corr| ≥ 0.95 earns a warning. The maximum |corr| with B1 is reported.
  - Post-freeze clarification: the first implementation used `dsl.canonical`, which ignores numbers. It therefore called `cumret(X,20)` and `cumret(X,60)` duplicates, which is not "mathematically identical". This was corrected before any performance was computed.
- **V5 Complexity:** hard limits as in V1; a warning above 6 distinct constants.
- **V6 Coverage:** in the historical evaluation, a median of ≥ 1 instrument per day (≥ 20 for single stocks) and ≥ 50% finite values. NH computability is recorded.

Invalid factors are never replaced. No arm got extra generations.

## 6. Signals, timing, costs, policies

- **Signal:**
  - Normalisation: time-series classes use a rolling 250-session z-score per instrument; single stocks use a daily cross-sectional z-score.
  - Direction: the sign of the mean train IC at the factor's horizon, with a 20-session embargo. The LLM's declared direction is recorded, and its agreement with the estimated direction is reported.
  - Horizon: the declared horizon, snapped to {1, 3, 5, 10, 20}.
- **Timing:**
  - E0: same-day relation (diagnostic only).
  - E1: same close (not executable).
  - E2: D+1 open → D+2 open.
  - E3: D+1 close → D+2 close.
  - **E4 (primary):** E2 unless the factor uses `amt()`, which data.go.kr publishes at 13:00 the next day; then E3.
- **Costs per side:**
  - C1: commission only (NH online ≈ 0.98bp).
  - C2 / C3 / C4: commission + 0.5 / 1 / 2 ticks. C3 is primary.
  - C5: half the measured NH snapshot spread. There is only one session of snapshots, so C5 is UNVERIFIED for history.
  - How costs are charged: on |Δw| only, so a held position pays nothing, plus 2|w| on main-contract roll days.
- **Policies:**
  - P0 daily: time-series sign(s) at full size / top-bottom 10% for single stocks.
  - P1: rebalance every 5, 10 or 20 sessions.
  - P2: entry-hold buffer. Time series enter at |s| > 1 and exit at |s| < 0.25 or a sign flip; single stocks enter in the top/bottom 10% and stay while in the top/bottom 25%.
  - P3: cost-aware. The expected h-day return is β·s, with β from train OLS. Enter if it exceeds 2 × C3; exit if it falls below C3.
  - P4: time-series three-state (s > 1 long, s < −1 short, flat otherwise). Single stocks use their own-history z.
- **Sizing:**
  - Time series: w = pos × min(10% / vol60, 4) / N.
  - Single stocks: gross 1, 0.5 per side.

## 7. Periods

Expanding-window walk-forward with four folds:
- Train: 2020-07 to the fold's end; validation: the next 6 months; test: the next calendar year (F4's test runs from 2026-01 to 11-26).
- Embargo: 20 sessions.
- Historical evaluation: the four test years joined together, 2023-01..2026-11.
- These years were already used in earlier Track 1 studies, so the historical evaluation is **not** a clean holdout. The forward test (after the freeze) was **not run** in this study.

## 8. Statistics and selection

Statistics:
- HAC (Newey-West, 10 lags) t on daily net returns.
- BH-FDR at q = 0.10.
- White reality check: stationary bootstrap, mean block 10, 2,000 reps.
- Deflated Sharpe for selected portfolios, with n_trials = the number of factor × policy configurations in the validation pool.
- Permutation tests for H1–H3.

Walk-forward selection:
- Test fold k uses validation segments 1..k only.
- A factor-policy is eligible if its mean validation net Sharpe is ≥ 0.5 and it is NH-computable.
- Up to 3 per class, with pairwise train |corr| < 0.5.
- Equal weight within a class; classes weighted by inverse train volatility.

Candidate criteria, fixed before any results:
- Historical-evaluation net Sharpe ≥ 0.5.
- Positive in ≥ 2 of F1–F3.
- No instrument with more than 50% of the PnL.
- C4 net Sharpe > 0.
- Passes the prefix test.
