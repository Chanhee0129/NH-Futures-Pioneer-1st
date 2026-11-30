# US_DATA_FEASIBILITY: US commodity futures data readiness (Stage 2 preparation)

Written 2026-11-30. This study made **no new NH call, no paid data purchase and no new account or key**.
The facts below reuse earlier read-only audits:
- NH: `reports/track1_dataset_audit/NH_DATA_FEASIBILITY.md`, `PHASE2_OVERSEAS_REPORT.md`, `NH_HISTORY_COVERAGE.csv`, `NH_UNIVERSE_CATALOG.parquet`
- Databento quote: `DATABENTO_COST_QUOTE.md`

Product mapping: [CHINA_US_PRODUCT_MAPPING.csv](CHINA_US_PRODUCT_MAPPING.csv) (`python -m futures_alpha_graph.research.china_replication.us_mapping`).

## 1. Tradable universe (NH overseas catalog, read-only)

| Group | NH codes (order quantity readable) | Note |
|---|---|---|
| Energy | CL, MCL, QM (WTI); NG, QG; RB; HO | GAS (ICE gas oil) is in the catalog but its daily series was never requested |
| Precious metals | GC, MGC; SI, MSI; PL; PA | |
| Industrial metals | HG, MHG | LME metals are in the catalog, but **order quantity is not readable** through the API |
| Grains / oilseeds | ZC, ZS, ZM, ZL, ZW, KW, ZO, ZR | |
| Livestock / dairy | HE, LE, GF, DA | |

- One series per underlying (Standard, Mini and Micro count as one exposure): **20 commodity exposures**.
- Under the paper's top/bottom 10%, that is **2 per side**.
- Correspondence with China's Table A1:
  - **10 close counterparts:** SC↔CL, AU↔GC, AG↔SI, CU↔HG, C↔ZC, A/B↔ZS, M↔ZM, Y↔ZL, LH↔HE.
  - **6 proxies:** OI, RM, CS, P, LU, BU.
  - **36 with no counterpart.** These include the Chinese equity indices, the CZCE chemicals and softs, ferrous metals, and LME metals that are not orderable through the API.

## 2. Data sources and limits

| Source | What exists | Limit |
|---|---|---|
| NH overseas continuous (`cidx_yn=1`) | Daily for 119 roots, starting 1997–2003 | **OHLC usable only from about 2021-10** (degenerate rows before that); close raw from 2011 (back-adjusted before); **no OI, no traded value, no contract id, no second-month series**; roll rule verified for 41 roots |
| NH per contract | Only currently listed contracts | Expired contracts cannot be queried |
| Massive (existing $0 personal key) | Settle and volume for 15 roots, 2024-12-02 – 2026-11-27 | Short period, no traded value |
| Databento GLBX.MDP3 | Quoted 2026-11-29: v.0+v.1 continuous for 67 NH roots, 2011–2026, **$13.56**; all individual contracts **$282** | **Not bought.** Needs the user's account and key, plus approval. The $125 free credit cannot be assumed to cover a real download |
| FRED / EIA | WTI and Henry Hub spot | Metals spot (LBMA) is no longer on FRED; grain cash prices exist only in part of USDA |
| Traded value | None from free sources | **The 6 traded-value factors (FSI, MMLI, LPAI, FVMDI, FMAT, FLABT) cannot be computed** |

## 3. US data gate (Track 1 criteria; not loosened)

| Check | Status |
|---|---|
| Enough independent underlyings | 20 (paper: 52 products / 104 series) → equal-weight top/bottom 10% concentrates on 2 products per side |
| Normal long OHLCV history | ✗ OHLC from 2021-10 only (NH) |
| Leading + secondary series | ✗ NH gives only one continuous series per root |
| Measured traded value | ✗ |
| Spot / basis | Only WTI and natural gas are usable |
| Factor coverage | 33 factors at most without traded value; basis/premium factors only for energy |
| Point-in-time data availability | ✓ (US settle → next session; verified in Phase 2) |
| Evaluation length | 2021-10 – 2026-11 (about 5 years) with NH data alone |

**Verdict: DATA NO-GO stays in place** (same criteria as before; not lifted without new data).
- If Databento v.0/v.1 2011–2026 ($13.56, needs the user's approval and key) were bought, OHLCV and the second-month series problems would be solved. Traded value and metals/agricultural spot would still be missing.
- The input file for a key would be `futures_alpha_graph/.env` (git-ignored, with an existing example file). The key is never entered in the chat.

## 4. Relationship to Stage 2

Under the frozen rule (configs/china_replication.json `gates.rule`), US transfer backtests (Transfer A/B/C) run **only if China passes both Gate R and Gate E**.
- If the gate fails, no `US_FACTOR_TRANSFER_RESULTS.csv` or `US_COST_SENSITIVITY.csv` is created.
- Results that were not run are not filled in with made-up numbers.
- See CHINA_REPLICATION_VERDICT.md and US_TRANSFER_REPORT.md for this run's outcome.
