# FORWARD_TEST_PROTOCOL (caf-1.0)

Status: **NOT RUN.** This document defines the forward test. Nothing has been collected or traded under it.

## 1. What is tested

- The final-fold selection in `SELECTED_FACTORS.json` / `FINAL_PORTFOLIO_CONFIG.json`: walk-forward fold F4, chosen on validation data through 2025-12-31.
- Its formulas, directions, policies, sizing and cost model are frozen by this commit. They must not change during the forward test.
- If `FINAL_PORTFOLIO_CONFIG.json` says "NOT A CANDIDATE", the forward test may still run as **virtual research tracking**. It must not be used to justify DEMO orders until the candidate criteria are met on forward data.

## 2. Data and timing (each KRX session D)

1. After the 15:45 KST close of D, read NH chart-daily OHLC, volume and open interest for the main and second contracts of every universe product (read only).
2. Also read one NH price-all-futures snapshot. This gives the spot / underlying level that history takes from data.go.kr; NH keeps no history of it, so it must be captured every day from day 1.
3. Fetch FRED and BOK series with the same lags as the study (US t → KRX t+2, H.10 t+10).
4. Compute the features and factors with the frozen code (`features.py`, `cdsl.py`, `engine.py`). Factors that use `amt()` wait for data.go.kr at D+1 13:00 and act at the D+1 close.
5. The target positions are virtual fills: D+1 opening price (E2), or D+1 close for `amt()` factors.
6. Cross-check on D+1 after 13:00 against data.go.kr. In the earlier study, NH close equalled data.go.kr close on 99.998% of days.

## 3. Evaluation and stopping

- Minimum length: 60 KRX sessions before any statement. The pre-registered judgement is at 120 sessions.
- Metrics:
  - Net Sharpe (C3, and C5 once real spreads are logged).
  - Turnover; break-even cost.
  - Drawdown.
  - The share of the snapshot-measured spread actually paid.
- Pass rule:
  - Forward net Sharpe > 0, with its 90% block-bootstrap interval excluding < −0.5.
  - No single instrument above 50% of the PnL.
  - Realised costs ≤ 1.5 × the C3 model.
- Stop rule: the drawdown exceeds 2 × the worst historical-evaluation drawdown, or the data is stale for more than 2 sessions.

## 4. Orders

- REAL orders: forbidden.
- DEMO orders: forbidden until the user approves separately, in chat, for a specific account, date and configuration hash. The approval must also show the integer-contract sizes for the ~100M KRW DEMO capital (see `NH_INTEGER_CONTRACT_CHECK.csv`).
- No other automated session may trade the same account at the same time.
