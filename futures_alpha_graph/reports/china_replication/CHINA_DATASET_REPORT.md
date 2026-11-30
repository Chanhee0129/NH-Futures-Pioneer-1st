# CHINA_DATASET_REPORT: the rebuilt China leading/secondary panel

Written 2026-11-30. To regenerate: `python -m futures_alpha_graph.research.china_replication.panel`, then `... .dataset_report`.
Raw data and parquet files are git-ignored; only aggregates are committed. Sources: [CHINA_DATA_SOURCE_AUDIT.md](CHINA_DATA_SOURCE_AUDIT.md).

## 1. Size

| Item | Value |
|---|---|
| Table A1 products | **52/52 have data** (CFFEX 4, CZCE 13, DCE 18, SHFE 14, INE 3) |
| Series | **104/104** (MAIN + SECOND) |
| Contract-days (all listed contracts) | 1,296,670 |
| Panel rows (series × day) | 270,050, of which 268,921 are valid (traded, OHLC consistent) |
| Trading days | 4,103 (2010-01-05 – 2026-11-27) |
| MAIN contract switches | 3,045 |
| Products with a MAIN row on ≥ 80% of IS evaluation days after listing | **52/52** |
| Products with a MAIN row on ≥ 90% of STRICT_OOS evaluation days | **52/52** |

Daily cross-section (median number of valid series; full table in [CHINA_CROSS_SECTION_COUNTS.csv](CHINA_CROSS_SECTION_COUNTS.csv)):

| Window | Median series | Note |
|---|---|---|
| 2010–2017 (paper's polarity window) | 32 | **No DCE** (Sina has no pre-2018 contracts) and no CZCE 2010-01 – 2010-08. 14 series in 2010 → 44 in 2016 |
| 2018-01 – 2023-04 (paper IS) | 96 | DCE starts 2018-05 → 66 in 2018, 83 in 2019, 95 in 2020 |
| 2023-05 – 2024-10 (paper OOS) | 104 | Full |
| 2024-11 – 2026-11 (post-paper) | 104 | Full |

Against the paper:
- **From 2019 on, the replication is close to the paper's full 104 series.**
- **The 2010–2017 static polarity window is limited to the 4 non-DCE exchanges (median 32 series).** The paper's Wind data had about 34 products' worth of series listed in that window (upper bound from listing dates), DCE included.
- So the static polarity decided from 2010–2017 uses a different cross-section from the paper. The STRICT_OOS and POST polarity windows (2010 – 2023/2024) include DCE from 2018.

## 2. Variable coverage

| Variable | Missing share of valid rows | Note |
|---|---|---|
| OHLC, volume, OI | 0% | |
| Spot / basis / premium | 16.2% | No spot in the source: AP, B, CJ, CS, LU, NR, PK, SC; for the rest 2010–2012 is missing (100ppi starts 2013). No unit mismatch flagged (futures/spot median 0.80–1.09; JM 0.80 is the lowest) |
| Measured traded value | 49.2% | DCE none; SHFE/INE only from **2021-07-28**; CZCE from 2010-08; CFFEX all years |
| Spot and traded value together | 42.6% | |

Factor impact:
- The 6 factors that use traded value (FSI, MMLI, LPAI, FVMDI, FMAT, FLABT) are computed only for CFFEX and CZCE before 2021-07, plus SHFE/INE after that. **DCE is always excluded from them.**
- The spot factors are computed only from 2013 and only for products with spot.
- Per-factor computability: CHINA_FACTOR_VALIDATION.csv.

## 3. Units and definitions

| Check | Result |
|---|---|
| Bilateral → unilateral volume (2020-01-01) | Jan 2020 / Nov–Dec 2019 daily volume ratio: SHFE 0.50, CZCE 0.44, INE 0.59, DCE (Sina) 0.43, CFFEX 1.10 → **volume, OI and turnover halved before 2020 for SHFE/CZCE/INE/DCE** |
| Turnover unit | turnover × 1e4 / (volume × settle × multiplier) = 1.000 median for every published exchange-year (in 10,000 CNY, unilateral) |
| INE 2018–2021 turnover | Published as 0 on traded days → treated as not published (NaN) |
| SHFE daily file listing INE products | SC/LU/NR also appear in SHFE's file → kept only the INE rows (duplicates removed) |
| Night sessions | Already filed under the next trading day by the exchange; "open" = night-session open |
| Return | Same contract's log close-to-close. Largest absolute daily return 18.6% (nickel, 2022-03, a real event); no roll gaps |
| Basis sign | basis = spot − futures (paper's wording; same as Paper-40 G6); premium = (futures − spot)/spot, per contract (MAIN and SECOND separately) |

## 4. Quality and independent-source cross-check

- [CHINA_DATA_QUALITY.csv](CHINA_DATA_QUALITY.csv): OHLC violations are DCE (Sina) 212, SHFE 2, INE 1, CFFEX/CZCE 0. These rows are excluded as NO_TRADE_OR_BAD_OHLC.
- Moves beyond 1.5× the price limit appear mostly in thin, non-MAIN CZCE/DCE contracts.
- [CHINA_SOURCE_CROSSCHECK.csv](CHINA_SOURCE_CROSSCHECK.csv): 10 contracts that exist in both Sina and the official exchange data.

| Contract | Days | Close match | Open match | Settle match | Volume ratio |
|---|---|---|---|---|---|
| RB2105, CU2105, MA2305, SR2105, TA2105 | 242–243 | 100% | 100% | 100% | 1.00 |
| AG2312, RU2401 | 242–243 | 99.6% | 100% | 99.6–100% | 1.00 |
| AU2112 | 262 | 97.3% | 100% | 100% | 1.00 |
| IF2106 | 164 | 98.8% | 100% | 0%¹ | 1.00 |
| SC2106 | 652 | 95.4% | 93.6% | 100% | 1.00 |

¹ The "settle" field in Sina's CFFEX data is not the exchange settlement price (a different definition). DCE settlement prices from Sina have no independent check. The close/volume/OI of the other exchanges match the official data, so we take Sina's DCE OHLCV as trustworthy.

## 5. Costs (current fees, 2026-11-30 snapshot; see CHINA_UNIVERSE.csv)

| Exchange | Products | Fee (bp per side) | 1 tick (bp) | C4 = fee + 1 tick (bp) |
|---|---|---|---|---|
| CFFEX | 4 | 0.24 | 0.44 | **0.68** |
| SHFE | 14 | 0.31 | 2.77 | 3.61 |
| INE | 3 | 0.21 | 2.52 | 2.63 |
| DCE | 18 | 0.51 | 2.63 | 3.78 |
| CZCE | 13 | 0.59 | 3.26 | 3.83 |
| All (median) | 52 | — | — | **3.48** (min 0.55, max 8.31) |

China's per-side cost is much lower than in Korea (stock futures C3 ≈ 12.5bp, index ≈ 1.5bp). But:
- **the paper's 2.5bp is close to China's 1-tick cost**, and
- **the current fees are applied to all history, so this is a scenario.** Fees changed many times in the past.
