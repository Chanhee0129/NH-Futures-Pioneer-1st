# US_TRANSFER_REPORT: China → US commodity factor transfer

Written 2026-11-30.

## Status: **NOT RUN (Stage 1 gate failed)**

- Frozen rule (configs/china_replication.json `gates.rule`): Transfer A (zero-shot), B (local polarity) and C (paper dynamic) run only if China passes **both Gate R and Gate E**.
- This run: Gate R **FAIL** (R3: Spearman of single-factor Sharpe vs the paper −0.11; primary portfolio T1 Sharpe 0.27 / 0.24, t < 1). Gate E **FAIL** (all items). See CHINA_REPLICATION_VERDICT.md.
- So **`US_FACTOR_TRANSFER_RESULTS.csv` and `US_COST_SENSITIVITY.csv` were not created.** We did not fill unrun experiments with made-up numbers, and we did not search for a new strategy in the US data.

## What was prepared (allowed scope)

| Item | File | Summary |
|---|---|---|
| China–US product mapping | [CHINA_US_PRODUCT_MAPPING.csv](CHINA_US_PRODUCT_MAPPING.csv) | 10 close counterparts, 6 proxies, 36 with no counterpart; 11 US-only NH commodities |
| US data feasibility | [US_DATA_FEASIBILITY.md](US_DATA_FEASIBILITY.md) | NH continuous OHLC usable only from 2021-10; no OI, traded value or second-month series → existing DATA NO-GO kept |
| NH execution readiness | [NH_EXECUTION_READINESS.md](NH_EXECUTION_READINESS.md) | No candidate strategy to execute |

## What it would take to run it

1. A China gate passes (e.g. the authors' data/code confirm a different definition, and the replication then passes) — under a **new pre-registration**, not by rewriting this one.
2. US data: Databento GLBX v.0/v.1 2011–2026 (quoted at $13.56) bought with the user's approval and key, to solve the second-month series and OHLCV problems.
   - Traded value and metals/agricultural spot would still be missing, so at most 33 factors, with basis factors only for energy.
3. With 20 exposures, top/bottom 10% means 2 products per side. Following the brief, run it as DATA LIMITED, or keep a separate time-series factor version.
