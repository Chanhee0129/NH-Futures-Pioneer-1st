# FACTOR_REJECTION_REPORT: validation V1–V6 of every factor (caf-1.0)

Rules: see RESEARCH_METHOD.md §5 (pre-registered). Failed factors were **never** replaced, and no arm got extra generations. The only edit applied to LLM output is the pre-registered placeholder conversion `X` → `"X"`.

## 1. Counts

| Group | Factors | Valid | V1 syntax | V2 units / fields | V3 look-ahead | V4 duplicate | V6 coverage |
|---|---|---|---|---|---|---|---|
| B0 | 49 | 46 (94%) | 0 | 0 | 0 | 1 | 2 |
| B1 | 156 | 152 (97%) | 0 | 4 | 0 | 0 | 0 |
| B2 | 40 | 24 (60%) | 0 | 7 | 0 | 7 | 2 |
| B3 | 40 | 11 (28%) | 4 | 16 | 0 | 8 | 1 |
| B4 | 40 | 13 (32%) | 3 | 22 | 0 | 1 | 1 |
| R0 | 40 | 36 (90%) | 0 | 0 | 0 | 0 | 4 |

Counts by the first failing stage. V3 (prefix truncation) failed for no factor: the grammar cannot express negative lags.

## 2. LLM factors by arm and asset class (valid / 10)

| Arm | Equity index | KTB | FX | Single stock |
|---|---|---|---|---|
| B2 | 9 | 5 | 3 | 7 |
| B3 | 4 | 3 | 0 | 4 |
| B4 | 2 | 4 | 2 | 5 |

## 3. What went wrong (LLM arms)

- **Exact repeats (33 factors, 16 with no earlier failure):** in the second call of a class the model often returned the first call's formulas again, although it was shown them under 'ALREADY PROPOSED'. The same rule was applied to every arm.
- **Unit errors (45):** most often a percent rate added to a price level, an index level or the dollar index (e.g. `us10y - ktb10y + usdkrw - us3m`), or the annualised premium (a ratio per day) mixed with percent rates. B3 and B4, whose prompts describe macro mechanisms, combined many more macro series in one sum and failed V2 much more often than B2.
- **Variables that do not exist (7):** `net_buying_foreign()` (investor flows; not available), `ktb30y()`, nested accessors such as `vol(kospi(X))` or `cumret(kospi(X), 20)`.
- **No coverage (4):** `term()` needs a traded second contract, which most index and KTB series lack; `yld()` exists only for KTB futures but was used for single stocks.

## 4. Every failed factor

| Factor | Class | Stage | Reason | Formula (as executed) |
|---|---|---|---|---|
| B1-P40-26-BVS@A | equity index | V2 | UNIT_MISMATCH price - (ratio*price) | `ts_std(basis("X"), 20) - ts_mean(prem("X") * spot("X"), 20)` |
| B1-P40-26-BVS@B | KTB | V2 | UNIT_MISMATCH price - (ratio*price) | `ts_std(basis("X"), 20) - ts_mean(prem("X") * spot("X"), 20)` |
| B1-P40-26-BVS@C | FX | V2 | UNIT_MISMATCH price - (ratio*price) | `ts_std(basis("X"), 20) - ts_mean(prem("X") * spot("X"), 20)` |
| B1-P40-26-BVS@D | single stock | V2 | UNIT_MISMATCH price - (ratio*price) | `ts_std(basis("X"), 20) - ts_mean(prem("X") * spot("X"), 20)` |
| B0-ROLL@A | equity index | V6 | coverage 0.232, median instruments/day 2.0 | `term("X")` |
| B0-ROLL@B | KTB | V6 | coverage 0.301, median instruments/day 0.0 | `term("X")` |
| B0-D-MKTREL | single stock | V4 | duplicate of B0-MOM20@D (/corr/ 1.0000: constant multiple / sign flip) | `cumret("X", 20) - log(kospi("X") / lag(kospi("X"), 20))` |
| B2-A-09 | equity index | V6 | coverage 0.232, median instruments/day 2.0 | `term("X") * ret("X")` |
| B2-B-01 | KTB | V6 | coverage 0.301, median instruments/day 0.0 | `term("X") / dte("X")` |
| B2-B-06 | KTB | V2 | UNIT_MISMATCH ratio - price | `term("X") - basis("X")` |
| B2-B-07 | KTB | V2 | UNIT_MISMATCH pct - price | `yld("X") - spot("X")` |
| B2-B-09 | KTB | V4 | duplicate of B2-B-05 (/corr/ 0.9996: constant multiple / sign flip) | `us3m("X") - krwrate("X") + carry("X")` |
| B2-B-10 | KTB | V2 | UNIT_MISMATCH price + pct | `basis("X") + yld("X")` |
| B2-C-02 | FX | V2 | UNIT_MISMATCH volindex - pct | `vkospi("X") - krwrate("X")` |
| B2-C-05 | FX | V2 | UNIT_MISMATCH pct - price_kospi | `ktb3y("X") - kospi("X")` |
| B2-C-06 | FX | V4 | duplicate of B2-C-01 | `carry("X") / ts_mean(carry("X"), 60)` |
| B2-C-07 | FX | V2 | UNIT_MISMATCH pct - price_kospi | `ktb3y("X") - kospi("X")` |
| B2-C-08 | FX | V4 | duplicate of B2-C-03 | `prem("X") / ts_mean(prem("X"), 30)` |
| B2-C-09 | FX | V4 | duplicate of B2-C-04 | `bok("X") - krwrate("X")` |
| B2-C-10 | FX | V2 | UNIT_MISMATCH volindex - pct | `vkospi("X") - krwrate("X")` |
| B2-D-05 | single stock | V4 | duplicate of B2-D-01 | `prem("X") * 365 / dte("X")` |
| B2-D-09 | single stock | V4 | duplicate of B2-D-04 | `cl("X") / spot("X") - 1` |
| B2-D-10 | single stock | V4 | duplicate of B2-D-03 | `ts_std(vol("X"), 20) / spot("X")` |
| B3-A-02 | equity index | V1 | function not allowed: Name(id='net_buying_foreign', ctx=Load() | `net_buying_foreign("X")` |
| B3-A-03 | equity index | V6 | coverage 0.232, median instruments/day 2.0 | `term("X")` |
| B3-A-07 | equity index | V1 | function not allowed: Name(id='net_buying_foreign', ctx=Load() | `net_buying_foreign("X")` |
| B3-A-08 | equity index | V4 | duplicate of B3-A-03 | `term("X")` |
| B3-A-09 | equity index | V4 | duplicate of B3-A-05 | `ts_rank(cl("X"), 20)` |
| B3-A-10 | equity index | V4 | duplicate of B3-A-04 | `ts_std(vol("X"), 20)` |
| B3-B-03 | KTB | V2 | UNIT_MISMATCH pct - dxy | `us10y("X") - ktb10y("X") - us3m("X") + ktb3y("X") - dxy("X")` |
| B3-B-04 | KTB | V2 | UNIT_MISMATCH pct - dxy | `ktb10y("X") - ktb3y("X") - us10y("X") + us3m("X") - dxy("X")` |
| B3-B-05 | KTB | V2 | UNIT_MISMATCH pct - volindex;UNIT_MISMATCH mixed + price_kospi;UNIT_MISMATCH mixed - price_fx | `ktb10y("X") - ktb3y("X") - vix("X") + kospi("X") - usdkrw("X")` |
| B3-B-06 | KTB | V2 | UNIT_MISMATCH pct - dxy | `ktb10y("X") - ktb3y("X") - us10y("X") + us3m("X") - dxy("X")` |
| B3-B-08 | KTB | V4 | duplicate of B3-B-02 | `ktb3y("X") - bok("X") - us3m("X") + krwrate("X")` |
| B3-B-09 | KTB | V2 | UNIT_MISMATCH pct - dxy | `us10y("X") - ktb10y("X") - us3m("X") + ktb3y("X") - dxy("X")` |
| B3-B-10 | KTB | V2 | UNIT_MISMATCH pct - volindex;UNIT_MISMATCH mixed + price_kospi;UNIT_MISMATCH mixed - price_fx | `ktb10y("X") - ktb3y("X") - vix("X") + kospi("X") - usdkrw("X")` |
| B3-C-01 | FX | V2 | UNIT_MISMATCH (ratio/days) - pct;UNIT_MISMATCH mixed + pct;UNIT_MISMATCH mixed - pct | `prem("X") * 365 / dte("X") - krwrate("X") + us3m("X") - bok("X")` |
| B3-C-02 | FX | V2 | UNIT_MISMATCH (ratio/days) - pct;UNIT_MISMATCH mixed - pct;UNIT_MISMATCH mixed + pct | `prem("X") * 365 / dte("X") - krwrate("X") - us3m("X") + bok("X")` |
| B3-C-03 | FX | V2 | UNIT_MISMATCH (ratio/days) - price_fx;UNIT_MISMATCH mixed + pct;UNIT_MISMATCH mixed - pct | `prem("X") * 365 / dte("X") - usdkrw("X") + us3m("X") - bok("X")` |
| B3-C-04 | FX | V2 | UNIT_MISMATCH price_fx + dxy | `ts_std(usdkrw("X"), 60) * tanh(vix("X") / 100) + ts_std(dxy("X"), 60) * tanh(vkospi("X") / 100)` |
| B3-C-05 | FX | V2 | UNIT_MISMATCH price + (money/count) | `cl("X") - spot("X") + ts_std(amt("X"), 60) / ts_mean(oi("X"), 60) * tanh(dte("X") / 30)` |
| B3-C-06 | FX | V2 | UNIT_MISMATCH (ratio/days) - pct;UNIT_MISMATCH mixed - pct;UNIT_MISMATCH mixed + pct | `prem("X") * 365 / dte("X") - krwrate("X") - us3m("X") + bok("X")` |
| B3-C-07 | FX | V2 | UNIT_MISMATCH (ratio/days) - pct;UNIT_MISMATCH mixed - pct;UNIT_MISMATCH mixed + pct | `prem("X") * 365 / dte("X") - krwrate("X") - us3m("X") + bok("X")` |
| B3-C-08 | FX | V2 | UNIT_MISMATCH (ratio/days) - pct;UNIT_MISMATCH mixed - pct;UNIT_MISMATCH mixed + pct | `prem("X") * 365 / dte("X") - krwrate("X") - us3m("X") + bok("X")` |
| B3-C-09 | FX | V2 | UNIT_MISMATCH (ratio/days) - price_fx;UNIT_MISMATCH mixed + pct;UNIT_MISMATCH mixed - pct | `prem("X") * 365 / dte("X") - usdkrw("X") + us3m("X") - bok("X")` |
| B3-C-10 | FX | V2 | UNIT_MISMATCH price_fx + dxy | `ts_std(usdkrw("X"), 60) * tanh(vix("X") / 100) + ts_std(dxy("X"), 60) * tanh(vkospi("X") / 100)` |
| B3-D-01 | single stock | V1 | cumret() needs a product code string | `ts_rank(ret("X") - cumret(kospi("X"), 20), 20)` |
| B3-D-06 | single stock | V1 | cumret() needs a product code string | `ts_rank(ret("X") - cumret(kospi("X"), 20), 20)` |
| B3-D-07 | single stock | V4 | duplicate of B3-D-02 | `basis("X") / spot("X") * 365 / dte("X")` |
| B3-D-08 | single stock | V4 | duplicate of B3-D-03 | `oi("X") / amt("X")` |
| B3-D-09 | single stock | V4 | duplicate of B3-D-04 | `carry("X") / ts_std(vol("X"), 20)` |
| B3-D-10 | single stock | V4 | duplicate of B3-D-05 | `carry("X") / spot("X")` |
| B4-A-01 | equity index | V2 | UNIT_MISMATCH ratio - (pct/days) | `prem("X") - krwrate("X") * 365 / dte("X")` |
| B4-A-02 | equity index | V6 | coverage 0.231, median instruments/day 2.0 | `term("X") * vol("X") / dte("X")` |
| B4-A-03 | equity index | V2 | UNIT_MISMATCH price_fx - pct;UNIT_MISMATCH mixed - price_kospi | `usdkrw("X") - bok("X") - 0.5 * (kospi("X") - ts_mean(kospi("X"), 20))` |
| B4-A-04 | equity index | V1 | vol() needs a product code string | `vol("X") / vol(kospi("X")) - 1` |
| B4-A-05 | equity index | V2 | UNIT_MISMATCH price - none | `cl("X") - ts_mean(cl("X"), 50) / ts_std(cl("X"), 50)` |
| B4-A-06 | equity index | V2 | UNIT_MISMATCH price_fx - pct;UNIT_MISMATCH mixed - ((price_kospi*count)/days) | `usdkrw("X") - bok("X") - 0.5 * (kospi("X") - ts_mean(kospi("X"), 20)) * vol("X") / dte("X")` |
| B4-A-07 | equity index | V2 | UNIT_MISMATCH ratio - (pct/days) | `prem("X") - krwrate("X") * 365 / dte("X")` |
| B4-A-09 | equity index | V1 | vol() needs a product code string | `vol("X") - vol(cl2("X")) * dte("X") / 365` |
| B4-B-02 | KTB | V2 | UNIT_MISMATCH pct - (pct*1/days) | `yld("X") - krwrate("X") * (365 / dte("X"))` |
| B4-B-05 | KTB | V2 | UNIT_MISMATCH (price/pct) - price_kospi | `spot("X") / ktb10y("X") - kospi("X")` |
| B4-B-06 | KTB | V2 | UNIT_MISMATCH pct - (pct*1/days);UNIT_MISMATCH pct + mixed | `ktb10y("X") - ktb3y("X") + (yld("X") - krwrate("X") * (365 / dte("X")))` |
| B4-B-07 | KTB | V2 | UNIT_MISMATCH pct + price_fx;UNIT_MISMATCH mixed - pct | `us10y("X") - ktb10y("X") + usdkrw("X") - us3m("X")` |
| B4-B-09 | KTB | V1 | function not allowed: Name(id='ktb30y', ctx=Load()) | `ktb30y("X") - ktb10y("X") - (ktb10y("X") - ktb3y("X"))` |
| B4-B-10 | KTB | V2 | UNIT_MISMATCH pct - (pct*1/days);UNIT_MISMATCH pct + mixed | `bok("X") - krwrate("X") + (ktb3y("X") - krwrate("X") * (365 / dte("X")))` |
| B4-C-02 | FX | V2 | UNIT_MISMATCH price - pct | `basis("X") - (krwrate("X") - bok("X"))` |
| B4-C-03 | FX | V2 | UNIT_MISMATCH volindex - dxy | `vix("X") - dxy("X")` |
| B4-C-04 | FX | V2 | UNIT_MISMATCH ratio - price | `cumret("X", 20) - spot("X")` |
| B4-C-06 | FX | V2 | UNIT_MISMATCH price - pct | `basis("X") - (krwrate("X") - bok("X"))` |
| B4-C-07 | FX | V2 | UNIT_MISMATCH price - pct | `basis("X") - (krwrate("X") - bok("X"))` |
| B4-C-08 | FX | V2 | UNIT_MISMATCH volindex - dxy | `vix("X") - dxy("X")` |
| B4-C-09 | FX | V2 | UNIT_MISMATCH ratio - price | `cumret("X", 20) - spot("X")` |
| B4-C-10 | FX | V4 | duplicate of B4-C-05 | `vix("X") * vol("X")` |
| B4-D-01 | single stock | V2 | UNIT_MISMATCH ratio - price_kospi;UNIT_MISMATCH mixed + none;UNIT_MISMATCH mixed - none | `ret("X") - ts_mean(kospi("X"), 20) + ts_rank(ret("X"), 20) - ts_rank(kospi("X"), 20)` |
| B4-D-02 | single stock | V2 | UNIT_MISMATCH (price/days) - pct | `basis("X") / dte("X") - yld("X")` |
| B4-D-06 | single stock | V2 | UNIT_MISMATCH ratio - price_kospi;UNIT_MISMATCH mixed + none;UNIT_MISMATCH mixed - none | `ret("X") - ts_mean(kospi("X"), 20) + ts_rank(ret("X"), 20) - ts_rank(kospi("X"), 20)` |
| B4-D-07 | single stock | V2 | UNIT_MISMATCH (price/days) - pct | `basis("X") / dte("X") - krwrate("X")` |
| B4-D-08 | single stock | V2 | UNIT_MISMATCH count + price;UNIT_MISMATCH mixed - price | `oi("X") - ts_mean(oi("X"), 20) + cl("X") - ts_mean(cl("X"), 20)` |
| R0-A-02 | equity index | V6 | coverage 0.214, median instruments/day 2.0 | `zscore(zscore(diff(vkospi("X"), 3), 60) + zscore(ts_max(term("X"), 3), 60), 120)` |
| R0-A-08 | equity index | V6 | coverage 0.233, median instruments/day 2.0 | `zscore(zscore(ts_mean(term("X"), 60), 60) + zscore(ewm(vkospi("X"), 10), 60), 120)` |
| R0-C-10 | FX | V6 | coverage 0.478, median instruments/day 1.0 | `zscore(zscore(zscore(vol("X"), 5), 60) + zscore(ts_min(oi("X"), 120), 60), 120)` |
| R0-D-10 | single stock | V6 | coverage 0.43, median instruments/day 57.0 | `zscore(zscore(ts_min(term("X"), 10), 60) + zscore(ts_max(ret("X"), 3), 60), 120)` |

## 5. Warnings (kept, not failed)

- |Spearman| ≥ 0.95 with an earlier factor of the same arm and class: 14 factors (B1-P40-28-MVO@A, B1-P40-28-MVO@B, B1-P40-28-MVO@C, B1-P40-28-MVO@D, B0-B-YLDMOM, B0-D-MKTREL, B2-A-07, B2-B-06, B2-B-07, B2-B-09, B2-D-06, B3-B-07, B4-B-06, B4-B-10).
- Percent/ratio mixes (PCT_RATIO_MIX): 3.
- Strict V2 caveat: `spot(X) - kospi(X)` is flagged even for KOSPI200 itself, where both are the same index. This affects no LLM factor.
