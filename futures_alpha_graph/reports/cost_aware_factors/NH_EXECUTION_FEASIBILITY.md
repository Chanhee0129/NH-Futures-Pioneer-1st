# NH_EXECUTION_FEASIBILITY (caf-1.0)

**No NH call and no order in this study** (REAL 0, DEMO 0). Issuing a new NH token can invalidate the tokens used by other sessions running at the same time (AI Futures League, the forward tests), so NH facts come from the Track 1 low-cost read-only audit (`reports/track1_lowcost/NH_EXECUTION_FEASIBILITY.md`, 2026-11-30).

## 1. Data NH can supply for these factors

| Input | NH source | Historical in NH? | Live timing |
|---|---|---|---|
| open/high/low/close, volume, open interest (main and second contract) | chart-daily | yes (current contracts) | after 15:45 close |
| spot / underlying level (spot, basis, prem, carry, kospi, vkospi, usdkrw) | price-all-futures snapshot | **no**: capture daily after the close from day 1; history comes from data.go.kr | after close |
| traded value `amt()` | not available | no | data.go.kr D+1 13:00, so trade at the D+1 close |
| US yields, VIX, dollar index, BOK rate | not NH; FRED / BOK (free) | n/a | lagged 2 / 10 days |
| ktb3y, ktb10y, yld, dte, term | derived from NH closes and the contract calendar | yes | after close |

NH-computable valid factors (everything except `amt()`):

| Group | NH-computable / valid |
|---|---|
| B0 | 46 / 46 |
| B1 | 128 / 152 |
| B2 | 24 / 24 |
| B3 | 10 / 11 |
| B4 | 12 / 13 |

## 2. Integer contracts with the real DEMO capital (~100M KRW)

`NH_INTEGER_CONTRACT_CHECK.csv` re-sizes the F4-selected strategies to 100M KRW of capital in whole contracts and re-prices them over the historical evaluation. Mini KOSPI200 is the execution contract for KOSPI200.

| Class | Strategy (F4 selection) | Net Sharpe, fractional | Net Sharpe, whole contracts, 100M | Days with 0 contracts | Typical contracts |
|---|---|---|---|---|---|
| Equity index | B0-A-VKOSPI P2 | 0.42 | 0.35 | 56% | 0 (max 10) |
| Equity index | Paper-40 ALOWS P1_20 | −0.10 | 0.07 | 6% | 3 |
| KTB | B0-BASIS P1_10 | 0.78 | 0.66 | 0% | 3 (max 3) |
| KTB | Paper-40 FBVI P1_10 | −0.07 | 0.48 | 0% | 3 |
| FX | B0-MOM120 P0 | 0.11 | 0.11 | 0% | 10 |
| FX | B0-CARRY P2 | 0.33 | 0.36 | 59% | 0 (max 18) |
| Single stock | Paper-40 FPRTI P3 | 1.41 | 1.37 | 43% | 24 (max 879) |
| Single stock | B0-CARRY P1_20 | 0.33 | 0.34 | 43% | 155 (max 625) |

**How to read this table.** It applies the final (F4) configuration to all four test years. For F1–F3 that is not a walk-forward result; the walk-forward portfolio itself had net Sharpe −0.38.

Observations:
- **Index futures.** At 100M KRW the volatility-scaled weights (2–3% per index) round to **0 contracts** for most products on the last session: KOSPI200 0.07 mini contracts, KOSDAQ150 0.22, KRX300 0.02. The equity-index sleeve barely exists at this capital.
- **KTB futures.** Contracts are about 104–118M KRW notional, so the sleeve is 0 or ±1 contract per maturity. Duration (DV01) weighting across maturities is impossible.
- **FX futures.** USD/JPY/EUR contracts are 8–15M KRW, so 2–4 contracts per signal are feasible. JPY and EUR futures are thin (about 200–400 contracts a day).
- **Single-stock futures.** These are small (median about 0.7M KRW), so whole-contract sizing works, but costs are about 12.4bp per side.

## 3. Execution chain (if a candidate ever appears)

1. NH chart-daily plus the post-close snapshot.
2. Feature engine, then factor engine (frozen code).
3. Signal.
4. P3 cost filter.
5. Risk manager:
   - daily loss limit;
   - margin check, using a margin figure that must first be read from NH (not retrieved here);
   - stale-data block when inputs are more than 1 session old;
   - duplicate-order guard;
   - reconciliation of unconfirmed orders;
   - account-conflict check, so that no other session trades the same account.
6. NH DEMO executor, which is **blocked**. No LLM is involved at run time.

## 4. Conclusion

**Not executable as a validated strategy:**
- No walk-forward candidate passed the pre-registered criteria.
- The index sleeve cannot be held in whole contracts at 100M KRW.
- KTB sizing is binary.

Operation is limited to virtual tracking and read-only checks.
