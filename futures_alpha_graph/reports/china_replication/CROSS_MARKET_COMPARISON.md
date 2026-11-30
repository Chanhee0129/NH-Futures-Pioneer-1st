# CROSS_MARKET_COMPARISON: paper (China, Wind) · China replication · Korea · US

Written 2026-11-30. Same 39 frozen factors (paper40-1.0), same portfolio rules (top/bottom 10%, static/dynamic polarity).

| Item | Paper (China, Wind) | China replication (AKShare) | Korea (KRX, data.go.kr) | US (NH) |
|---|---|---|---|---|
| Universe | 52 products / 104 series | 52 / 104 (DCE from 2018-05) | KR_PAPER MAIN + SECOND, PIT (single-stock futures dominate) | 20 commodity exposures, 1 series each |
| Period | IS 2018-01 – 2023-04, OOS 2023-05 – 2024-10 | Same + POST 2024-11 – 2026-11 | Evaluation 2023-01 – 2026-11 | — |
| Same-close (E1/T1) A+B static LS Sharpe | 3.02 (IS) / 3.44 (OOS) | 0.27 / 0.34 (strict) | 12.0 | not run |
| Next open (E2/T2) gross | not reported | 0.56 / −0.09 / −0.40 (POST) | 3.37 | not run |
| Single-factor LS Sharpe median (tradable timing) | 0.50 (IS) | −0.02 (T2 IS) | −0.82 (E2) | not run |
| Cost per side (fee + 1 tick) | 0.025% (actually charged as 5bp of capital per day) | median 3.5bp (index 0.7bp) | single-stock futures about 12.5bp, index 1.5bp | Micro/Standard fees UNVERIFIED |
| Break-even cost (bp per side) | — | 1.4 (static T2 IS) / 2.2 (dynamic) | about 8.5 (U0) | — |
| After-cost result | Static net 2.40 | −0.45 (2.5bp) / −0.26 (C3) | −1.36 (C3) | — |
| Verdict | — | REPLICATION NOT SUPPORTED | NO-GO (low cost and signal in different products) | DATA NO-GO, Stage 2 not run |

## Interpretation

1. **The Korean failure was a problem of execution and cost.** Korea has a real gross signal at the next open (3.37), but it lives only in single-stock futures with a 12.5bp tick cost.
2. **The China failure is a problem of no signal.** China's costs are low (3.5bp), but with next-open (T2) entry the gross Sharpe is 0.56 (from 2018 alone) and it does not hold after that.
3. **The paper's numbers fit neither market's tradable condition.** They look like our same-day T0 relation (sign match 8/9 on the extreme factors, Spearman 0.32).
4. The "cross-sectional reversal" that our Korean results relied on is a single-stock futures (equity) effect. The Chinese commodity cross-section does not show it.
   → **We have no evidence that would justify carrying these factors over to US commodities.**
