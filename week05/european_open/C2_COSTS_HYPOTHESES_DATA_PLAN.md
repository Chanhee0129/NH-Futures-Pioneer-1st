# European Open MGC — cost decomposition, 08:00 diagnosis, data-purchase quote (2026-11-18, round 2)

The Test set is still sealed. Orders are still blocked. No LLM call, NH call, or purchase was made in this round.
Everything below uses Train (45) + Validation (15) only and the frozen arms B1/B2/R1. Nothing was re-optimised.

## 1. Databento quote: no purchase

**Exact quote not available.** Databento's cost API `metadata.get_cost` is free, but it needs an API key, and no key exists here.
Creating an account is your decision. The figures below come from public pricing (`results/databento_fee_research_sources.md`)
and from DBN record sizes, so they are **estimates**.

| Product (GLBX.MDP3, `MGC.v.0` = most-volume month, not back-adjusted) | $/GB | Record | Estimated volume and cost for 2025-05-19 → 2026-07-28 (303 LSE days) |
|---|---|---|---|
| `ohlcv-1m`, 06:30–10:00 London only | $70 | 56 B | 63.6k rows ≈ 3.6 MB → **≈ $0.25** |
| `ohlcv-1m`, full day | $70 | 56 B | ≈ 23 MB → **≈ $1.6** |
| `bbo-1m` (bid/ask sampled every minute), window | $18 | 80 B | ≈ 5 MB → **≈ $0.1** |
| `bbo-1s`, window | $18 | 80 B | ≈ 0.3 GB → **≈ $5.5** |
| `mbp-1` (every top-of-book change), window | $1.80 | 80 B | event-driven; not estimable without `get_cost`. Likely a few GB → about $5–20 |
| `ohlcv-1d`, all MGC months (contract-volume check) | $70 | 56 B | tiny (< $0.1) |

- New accounts get a $125 credit (valid 6 months), which covers the estimates above.
- The $199/month Standard plan includes 16+ years of OHLCV but only the last 12 months of L1 (BBO/MBP-1). Data from 2025-05 is outside that and would be billed per GB.
- **Licence:** Databento states that historical data older than 24 hours needs no exchange licence unless it is redistributed. Its terms of service still apply.
  The raw files and the verified CSVs stay git-ignored. Only aggregate statistics are committed.
- **Months covered:** `MGC.v.0` picks the previous day's most-traded month. The expected front months are Q25 → Z25 → G26 → J26 → M26 → Q26, but I have not verified them; `ohlcv-1d` across all months will confirm each day.
  Fills use each contract's own prices.

**How many sessions this buys.** 2025-05-19 → 2026-07-28 has 303 LSE business days. Allowing about 5% for roll days and incomplete windows, that is **about 285 eligible sessions**.
A shorter purchase, 2025-11-17 → 2026-07-28, has 175 business days, **about 165 sessions**, which is already ≥150.

**A new Test set without leakage.** The Aug–Oct 2026 sessions have already been seen as Train/Validation. So a plain chronological 60/20/20 split
over all the data would put seen dates into Test. The fix, decided before any new data arrives:
- Train = purchased history plus the 45 seen Train sessions.
- Validation = the last ~25% of the purchased history plus the 15 seen Validation sessions.
- **Test = the 16 still-sealed sessions (2026-10-27 → 11-17) plus forward sessions from 2026-11-19.** Test reaches 30 sessions in early December 2026.
  It is opened only once, recorded in the shared registry.

## 2. Breaking down the $6 round-trip cost

The v2 figure of $6 = fees $1/side × 2 + spread 2 ticks ($2) + slippage 1 tick/side × 2 ($2).

| Component | Value used | Evidence |
|---|---|---|
| CME exchange fee (non-member, Globex) | $0.70/side | CME Fee Finder estimate |
| NFA fee | $0.01/side | NFA, effective 2026-07-01 |
| NH broker commission | **unknown** | No public NH Investment & Securities page found. A $0.79 figure belongs to NH Futures, a different firm, so it is not used. |
| Spread | 1 tick (minimum) or 2 ticks | 2 ticks is the live NH median on 2026-11-17, taken outside the 08:00 window. There is no historical bid/ask. |
| Slippage | 0 or 1 tick/side | Assumption |

Net USD for the frozen arms, with round-trip cost shown (B0 = 0). Full 96-row grid in `results/market_study/cost_and_clock_diagnostics.json`.

| Arm | Split | $1.0 (zero fee, 1-tick spread) | $2.42 (CME+NFA, 1 tick) | $5.42 (CME+NFA, 2 ticks, 1 tick slip) | $6.0 (v2) | $9.0 |
|---|---|---|---|---|---|---|
| B1 | Train (31 trades) | +33 | −11 | −74 | −92 | −185 |
| B1 | Validation (10) | −103 | −117 | −133 | −139 | −169 |
| B2 | Train (22) | −100 | −131 | −213 | −226 | −292 |
| B2 | Validation (8) | −96 | −107 | −119 | −124 | −148 |
| R1 | Train (19) | −91 | −117 | −146 | −157 | −214 |
| R1 | Validation (8) | +29 | +18 | +6 | +1 | −23 |

Even before the unknown NH commission, B1 and B2 are negative in every Validation scenario. R1 is positive on Validation, but only on 8 trades, and its Train is negative even at near-zero cost.
Selecting R1 because of that would be fitting to Validation, so I do not promote it.
(The core engine sets stop and target levels from the cost-adjusted entry price. That is why gross P&L changes slightly from one cost scenario to the next.)

## 3. Why 08:00 is no better than the 07:00 / 09:00 controls

Train + Validation, base cost, same rules at each clock:

| Arm | Clock | Trades | Gross/trade (95% CI) | Gross hit rate | Stop-out | Median stop / MFE / MAE (ticks) |
|---|---|---|---|---|---|---|
| B1 | 07:00 | 43 | +6.77 (−5.4, +19.0) | 51% | 42% | 37 / 35 / 25 |
| B1 | **08:00** | 41 | **+0.37 (−9.0, +10.0)** | 39% | 56% | 28 / 31 / 31 |
| B1 | 09:00 | 43 | −4.12 (−13.9, +6.7) | 33% | 67% | 28 / 32 / 36 |
| R1 | **08:00** | 27 | +0.22 (−7.9, +8.4) | 37% | 63% | 19 / 26 / 36 |
| R1 | 09:00 | 36 | +4.81 (−3.3, +13.1) | 47% | 53% | 19 / 35 / 34 |

(MFE = largest move in the trade's favour; MAE = largest move against it.)

- **Costs are not the cause.** B1 at 08:00 makes $0.37 per trade before costs, so it only breaks even if a round trip costs $0.37 or less, and Validation loses $92 even at zero cost.
- **No direction after the breakout.** Median MFE equals median MAE at 08:00, so the 15 minutes after the signal behave like a random walk.
- **Stops sit inside the post-open noise.** Volatility expands at 08:00 (range ratio vs 07:00 +0.22, CI 0.15–0.28). But the stop is sized from the quieter pre-open (1.5 × ATR = 28 ticks), which is below the median adverse move of 31 ticks. So 56–73% of trades are stopped out.
- **Entry delay is not the cause.** Price moves from the signal-bar close to the actual entry by an average of only +0.2 ticks (CI −3.0 to +3.7).
- **Verdict:** **reject** the opening-breakout continuation (H1) and failed-breakout fade (H2) hypotheses at 08:00. The 08:00 volatility expansion (F1) is confirmed, but it is a regime, not a direction.

**New candidates, registered and frozen before any test** (`results/hypothesis_registry_v2.json`):
- H3: use the volatility regime as a risk filter, with stops sized from the opening 5-minute range.
- H4: the overnight Asia-session drift partly reverses when London dealers re-price inventory. Needs 00:00–10:00 bars; not computed.
- H5: FX-led repricing, where 6E/6B lead MGC by a minute or more.
- H6: direction from macro-release surprises; blocked because no point-in-time consensus data exists.

## 4. LLM research agent and orders

`agentic/research_loop.py` (real LLM calls, candidate generation, Train backtest, critique, Validation veto, and a one-time holdout registry) and its tests are unchanged.
`order_activation` is still **ORDER_BLOCKED**. No SHADOW mode is used. Unverified strategies are not connected to orders.

## 5. Today's 17:00 KST (08:00 London) open: not observed

The CPI collector runs until 09:00 UTC (18:00 KST). Two options were ruled out:
- Reading its runtime output: denied by the permission check, and it is A's live file.
- Opening a new NH session or WebSocket: could conflict with A's token and quota.

There is no other independent free path. A paid live feed such as Databento would need your approval. So today's session was **not observed or scored**.
It belongs to the forward Test set in any case, so it could only ever have been checked for data coverage.

## 6. Next steps (need your decision)

1. Create a Databento account and run `metadata.get_cost` for the requests in section 1, which costs nothing. Approve a purchase only after that quote.
2. Confirm NH's actual MGC commission from your account fee schedule.
3. After the data arrives: qualify it → score H3, H4 and H5 on the new Train/Validation only → open Test once, for at most one candidate that passes Validation.
4. Collect forward sessions (from 11-19) by a path that does not touch A's collector. Orders stay blocked until the Test pass and your DEMO approval.
