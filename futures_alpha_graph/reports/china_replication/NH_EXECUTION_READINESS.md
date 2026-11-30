# NH_EXECUTION_READINESS: whether an NH REST API strategy is ready

Written 2026-11-30. **No new NH call or order in this study** (REAL and DEMO: 0). The facts below reuse the earlier read-only audits (NH_DATA_FEASIBILITY.md, PHASE2_OVERSEAS_REPORT.md, lowcost NH_EXECUTION_FEASIBILITY.md).

## Conclusion: **NO-GO (no candidate to execute)**

- China: REPLICATION NOT SUPPORTED. Chinese products cannot be traded on NH, so they are research only and **not connected to any order function**.
- US: Stage 2 was not run (gate failed), so there is no US strategy with verified predictive power.
- Under the brief's rule, NH execution is reviewed only after the US shows meaningful results. That condition is not met → NO-GO stays.

## What would have to be checked if a candidate appeared (status of each item)

| Item | Current knowledge | Source |
|---|---|---|
| Current contract months | NH per-contract daily covers current contracts; roll rules verified for 41 roots | PHASE2 I2 |
| When daily OHLCV is final | US settle → NH continuous close matches settlement on 99.1% of days | PHASE2 I1 |
| Spot release time | Only WTI and Henry Hub (EIA/FRED, D+1 or later) | US_DATA_FEASIBILITY |
| When traded value is available | Not available | — |
| Basis / term structure | NH has one continuous series only, so no second contract | — |
| Next trading session | CME Globex next session (KST morning) | — |
| Multiplier / tick value | From the NH master (current values) | NH_UNIVERSE_CATALOG |
| Account size | DEMO about 100M KRW (2026-11-18/19 read-only check). Backtests assume 1B KRW and **must not be applied as is** | lowcost NH_EXECUTION_FEASIBILITY |
| Margin | Not queried (NOT FOUND) | — |
| Whole-contract portfolio | With 100M KRW the main standard contracts (CL about $60k notional) fit only a few; equal weight across 20 exposures needs Micro contracts | — |
| Order contract code | Continuous codes are never used for orders (use the per-contract code) | — |
| LLM | Not needed in real time (deterministic Python engine) | — |

Real orders stay blocked until the user approves separately.
