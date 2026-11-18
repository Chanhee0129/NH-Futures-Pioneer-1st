# European Open MGC — C1/C2 data, Quant study, LLM loop, order adapter (2026-11-18)

Branch `feat/week05-european-open-data`, v2 seed commit `8d1633e` (ZIP sha256 `94f4b68f…66b6dd`, unmodified).
No NH network calls, no WebSocket, no orders. The live CPI collector worktree was not touched.

## Verdicts

| Gate | Result | Why |
|---|---|---|
| DATA_GO | **PARTIAL** | 76 eligible 91-bar sessions (2026-08-03 → 11-17), one contract (MGCZ26) |
| RESEARCH_GO | **NO_GO** | every trading arm is negative after the $6 base cost on Train and Validation |
| OOS_GO | **NO_GO, Test sealed** | 45/15/16 split is below the 60/30/30 rule; Test was never scored |
| LLM_GO (research) | ran, **vetoed** | 2 real calls (claude-sonnet-4-5), 8 proposals, both cohort champions vetoed |
| PAPER_GO | adapter + fake-broker tests only | |
| ORDER_GO | **BLOCKED** | no validated real-data edge, no Test pass, NH MGC fees not verified, no DEMO approval |

## Data (C1)

- Source: private copy of `week05/runtime/dataset.json` (feat/week05-macro-event-trading), NH DEMO REST minute bars,
  sha256 `8323f570…179e141`, 92,600,499 bytes, 137,528 MGCZ26 bars from 2026-05-17 22:00 to 2026-11-17 15:19 UTC.
- 132 London weekdays audited. 80 have complete 07:30–09:00 windows; the 52 `NO_GO_INCOMPLETE_91_MINUTE_WINDOW` dates
  (2026-05-18 → 07-28) are when MGCZ26 was a thin deferred month (window volume < 1,400). From 2026-07-29 every
  window has 91/91 bars and > 8,000 contracts. Roll transition 07-29..07-31 and the 08-31 bank holiday are excluded → 76.
- `contract_verified` = MGCZ26's own window has all 91 minutes traded and window volume ≥ 2,000 (pre-registered from the
  volume gap, before any returns), not in the roll transition. Front month by volume across MGC months is **not
  verified** (no expired-month history). Fills use raw MGCZ26 prices; no back-adjustment.
- `lse_open_verified`: gov.uk bank-holidays.json. `macro_calendar_verified`: ONS 07:00 releases (complete for the range)
  + flash-PMI days (EZ 09:00 / DE 08:30 / FR 08:15, same day; EZ dates complete). Sources in
  `results/market_data/macro_calendar_sources.csv`. 17 eligible sessions are macro days.
- `market_available_at` = bar end + 2 s (live NH MGCZ26 p95 receipt latency 0.914 s + 1 s resolution). Modeled, not a
  historical receipt log. Bar label = minute start (KST), matched against live ticks for one full minute only.
- No historical bid/ask: spread is an assumption. A missing minute means no record (no-trade vs loss indistinguishable) and is never filled.

## Quant-only study (C2, Train 45 / Validation 15)

Net USD per 1 contract, base cost $6 round trip (B0 = 0 everywhere):

| Arm | Train zero / base / 2x / 4x | Validation zero / base / 2x / 4x |
|---|---|---|
| B1 baseline breakout | +51 / −92 / −300 / −681 (31 trades) | −97 / −139 / −181 / −271 (10) |
| B2 pre-registered filtered breakout | −87 / −226 / −349 / −576 (22) | −44 / −124 / −156 / −220 (8) |
| R1 failed-breakout fade | −81 / −157 / −233 / −501 (19) | +33 / +1 / −66 / −201 (8) |

Price discovery (Train+Val, 60 sessions with complete 07/08/09 windows): the post/pre 1-minute range ratio is higher
at 08:00 than at 07:00 (mean diff +0.22, CI [0.15, 0.28]) and slightly higher than at 09:00 (+0.07, CI [0.004, 0.14]).
Volume ratios and 5/15/30-minute moves do not differ from the placebo clocks (CIs include 0). The B1 breakout at
07:00 / 08:00 / 09:00 nets +33 / −231 / −435 (08:00 is not better than the placebo clocks). **Confirmed:** volatility expands relative to the pre-open around 08:00
London. **Still a hypothesis:** that this expansion carries a tradable direction (continuation or fade) after costs.

## LLM research loop

`agentic/research_loop.py`: HYPOTHESIS → CANDIDATE_SCHEMA → SIGNAL_VALIDATION → TRAIN_BACKTEST → CRITIQUE (Train-only
feedback into round 2) → VALIDATION_VETO → SYNTHESIS → HOLDOUT_ONCE, append-only registry shared across output
folders. Real run: 2 calls, 3,503 input / 1,190 output tokens, 0 rejected candidates re-proposed. Matched 4 vs 4 budget;
fixed champion Val −71 (5 trades), LLM champion Val −7 (3 trades); both vetoed.

## Order adapter

`trading/adapter.py`: `EOCandidate`/`EOEdge`/`check_entry_eo` (new types, not mapped onto continuation/reversal),
`signal_as_of` (parity-tested with the backtest), `EODecisionEngine` (LLM decides ENTER/HOLD/EXIT/NO_TRADE), and
`EuropeanOpenTradingEngine` on the existing `TradingEngine`. The model's NO_TRADE suppresses a quant signal and its
EXIT closes a position; it cannot pick an unsupported direction or bypass risk, edge or activation gates.
`order_activation` today returns `ORDER_BLOCKED`. NH broker is never constructed by these modules.

## Reproduce (repo root)

```powershell
python -m week05.european_open.market_data.qualify --dataset <copy of dataset.json> --holidays <bank-holidays.json> --macro week05/european_open/results/market_data/macro_calendar_sources.csv --macro-scope-complete --macro-coverage 2026-05-18 2026-11-17 --latency <websocket_analysis.json>
python -m week05.european_open.market_study.study --bars week05/european_open/runtime/verified_mgc_bars.csv --sessions week05/european_open/runtime/verified_sessions.csv
python -m week05.european_open.agentic.research_loop --bars week05/european_open/runtime/verified_mgc_bars.csv --sessions week05/european_open/runtime/verified_sessions.csv --provider anthropic --rounds 2
python -m pytest -q week05/tests week05/live_cpi/test_live_cpi.py week05/european_open/test_european_open.py week05/european_open/tests
```

## What is needed next

1. Expired MGC month history (MGCQ26/MGCM26 and earlier, 1-minute, ideally with quotes), e.g. Databento GLBX.MDP3
   `ohlcv-1m`/`mbp-1` or CME DataMine — paid, needs your approval. Without it the sample grows ~21 sessions/month,
   reaching 60/30/30 (150 sessions) around March 2027.
2. NH's actual MGC commission for the cost model.
3. Only after a validation pass and a single Test pass: DEMO preflight and your explicit approval.
