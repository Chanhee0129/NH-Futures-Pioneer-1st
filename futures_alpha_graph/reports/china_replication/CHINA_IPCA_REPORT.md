# CHINA_IPCA_REPORT: IPCA-5 benchmark and multi-factor alpha

Written 2026-11-30. To regenerate: `python -m futures_alpha_graph.research.china_replication.cn_ipca`. Results: [CHINA_IPCA_RESULTS.csv](CHINA_IPCA_RESULTS.csv), fit summary in `artifacts/china_replication/ipca.json`.

## 1. Implementation

| Item | Paper | This replication |
|---|---|---|
| Model | IPCA-5 (Kelly, Pruitt & Su 2019) | Restricted IPCA, K = 5, own ALS implementation (research/ipca.py) |
| Characteristics | The raw variables GPT could see (exact transforms not stated) | 11 + constant: premium, basis/spot, 1/5/20-day return, (H−L)/C, (C−O)/O, log volume, log traded value, Δlog volume, ΔOI/OI. Daily cross-sectional ranks in [−0.5, 0.5]; missing = 0 (median) |
| Training | Same as the polarity window | Same as the polarity window (PAPER_IS 2010–2017, STRICT 2010–2023-04, POST 2010–2024-10, PAPER_OOS_DIAG 2023-05 – 2023-12) |
| Test | Backtest window | Evaluation window |
| Investable vs explanatory | Not distinguished | **investable**: Γ fixed from training, test factor returns = managed portfolios Z_tΓ (known at t). **explanatory**: Γ re-estimated on the test window (descriptive) |
| Alpha | Intercept of the portfolio return on IPCA factors (Tables 6/11) | Same; daily gross return (C0) of the F-AB multi-factor portfolios, Newey-West t (lag 3), annualised |

Differences: the characteristic transforms, missing-value handling and the alpha regression's HAC setting are not in the paper (**ASSUMED**). Training R² (cross-sectional fit pooled over all dates): PAPER_IS 0.63, STRICT 0.49, POST 0.48.

## 2. Results (F-AB, CN-FULL, investable version; explanatory in brackets)

| Portfolio | Paper IS (LS alpha) | China T1 IS | China T2 IS | China T2 strict OOS | China T2 POST |
|---|---|---|---|---|---|
| Static LS | 0.133*** | 0.023 (t 0.39) [0.044] | 0.044 (t 0.67) [0.058] | −0.002 (t −0.02) | −0.092 (t −0.66) |
| Dynamic LS (refLS) | 0.125*** | −0.001 (t −0.01) [0.015] | 0.114 (t 1.84) [0.131, t 2.13] | −0.002 (t −0.02) | −0.126 (t −1.07) |
| Dynamic LS (refLO) | 0.147*** | −0.098 (t −1.57) | 0.001 (t 0.01) | 0.063 (t 0.68) | 0.108 (t 1.11) |
| Static LO | 0.107*** (LO alpha) | 0.012 (t 0.32) | 0.030 (t 0.76) | 0.021 (t 0.33) | −0.069 (t −0.80) |

Paper OOS (Table 11) LS alphas: static 0.302***, dynamic refLO 0.175***, dynamic refLS 0.342***.
- In the paper-method OOS (sign window overlapping evaluation, diagnostic), China T1 static LS reaches **0.205 (t 2.55)**.
- With the strict window the same portfolio drops to **0.014 (t 0.14)**.
- **The paper's large OOS static alpha is consistent with the effect of its overlapping sign window.**

## 3. Conclusion

- In the tradable conditions (T1–T3) and the strict windows, **no portfolio shows significant alpha over IPCA-5**.
  - The largest is T2 IS dynamic refLS at 0.114/year, t 1.84. That is below the 1% significance the paper reports (***), and the sign flips in strict OOS and POST.
- An IPCA benchmark was **implemented**, unlike the earlier Korea study. But the characteristic definitions are not the authors', so this is **an approximation, not an exact replication**.
