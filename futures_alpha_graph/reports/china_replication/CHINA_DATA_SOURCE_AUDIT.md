# CHINA_DATA_SOURCE_AUDIT: where the Chinese futures data came from and what is missing

Written 2026-11-30. Only free, public sources were used, with no key or payment. AKShare 1.18.88 ran in a separate virtual environment (`futures_alpha_graph/.venv_ak`, git-ignored) so the main environment was not touched.
- Collection code: [research/china_replication/collect.py](../../research/china_replication/collect.py). It is resumable and never downloads the same day twice.
- Raw files: `artifacts/china_replication/raw/` (git-ignored; exchange data is not redistributed).

## 1. Source priority (as the brief requires)

| Priority | Source | Result |
|---|---|---|
| 1 | The authors' public data or code | **None.** arXiv and the journal's DOI page have no data or code link; the journal page itself is blocked by Cloudflare (403). An email draft for the corresponding author is in §5 (**not sent**; needs approval) |
| 2 | Official exchange history | SHFE, CZCE, CFFEX and INE daily statistics read through AKShare (below). The **DCE** official site returns HTTP 412 plus a JavaScript anti-bot challenge to scripted requests → **not circumvented** |
| 3 | AKShare | Primary path (calls the exchange sites directly or Sina/100ppi) |
| 4 | Other free sources | Sina per-contract daily (fills DCE), Sina CSI index closes |
| 5 | Paid sources | Wind / iFinD / Tushare Pro etc. were not checked for quotes or bought. This study can be done without them; they are needed only for pre-2018 DCE, and the user would have to approve |

## 2. Endpoints actually tested (sample queries, then full collection)

| Function | Real AKShare 1.18.88 signature | Sample result (2010-01-05 / 2018-01-03 / 2023-05-05 / 2026-11-26) | Use |
|---|---|---|---|
| `get_futures_daily(start_date, end_date, market)` SHFE | `market='SHFE'` | 93 / 161 / 250 / 304 rows | Full collection 2010-01-04 → 2026-11-27 |
| same, CZCE | `market='CZCE'` | **2010-01-05 BadZipFile** / 151 / 198 / 247 | AKShare supports only dates after 2010-08-24 → **collected from 2010-08-25** (2010-01 – 2010-08 missing) |
| same, CFFEX | `market='CFFEX'` | 0 (before listing) / 18 / 28 / 28 | 2010-04-16 (IF listing) → |
| same, INE | `market='INE'` | 0 / 2018-01-03 IndexError (before listing) / 60 / 66 | 2018-03-26 → |
| same, DCE | `market='DCE'` | **all JSONDecodeError**: the server answers HTTP 412 with a JS challenge page | Not used (no circumvention) |
| same, GFEX | `market='GFEX'` | 0 / 0 / 8 / 54 | Not in Table A1 → not collected |
| `futures_zh_daily_sina(symbol)` | per contract, e.g. `M1909` | Expired contracts exist only from **about 2018-09** (M1909 starts 2018-09-17; M1801 and earlier fail). Columns date, OHLC, volume, hold (OI), settle. **No traded value, no previous settle** | DCE 18 products × 2018-01 – 2027-12 contracts |
| `futures_spot_price(date)` | 100ppi spot plus near/dominant contract basis | 2011–2012 **empty** (the docs say 2011+, but nothing came back); from 2013 25 products → 2023 48 | Full collection 2013-01-04 → |
| `futures_spot_price_previous`, `futures_spot_price_daily` | Same source | Checked the signatures only (the daily version is a wrapper over the single-day call) | Single-day calls used instead |
| `get_roll_yield`, `get_roll_yield_bar` | Computed from the same exchange daily data | Not called (computed directly from contract data) | — |
| `futures_settle(date, market)` | Settlement parameters | Not needed: settlement prices come from the daily statistics | — |
| `futures_rule(date)` | Margin, price limit, multiplier, tick | Available **only from 2021-01-04** (2018 and 2020 fail: "No tables found") | Multiplier and tick taken from the 2021 snapshot (**ASSUMED** for earlier years) |
| `futures_fees_info()` | Current exchange fee table | **2026-11-30 snapshot only** | C2 cost (applying the current fees to all history is a **scenario**) |
| `futures_comm_info()` | Fee comparison | AttributeError (site changed) | Not used |
| `stock_zh_index_daily('sh000300' etc.)` | Sina index daily | CSI 300/500, SSE 50, CSI 1000 from 2002 | Spot for the index futures |
| `futures_hist_em('豆粕主连')` | Eastmoney continuous only | Main continuous from 2000, includes traded value, about 54 s per call | Not used (continuous only; source of the traded value unclear) |

## 3. Data issues found

1. **Traded value (amount) by exchange.** The measured value comes from the exchange-published turnover in 10,000 CNY (×1e4 = CNY).
   - CFFEX: all years. CZCE: from 2010-08.
   - SHFE/INE: **only from 2022** (the field is empty before that).
   - DCE: **none** (Sina has no traded value).
   - Unit check: turnover / (volume × settle × multiplier) has a median of 1.000 for every exchange-year where it is published (CHINA_DATA_QUALITY.csv).
   - `amount_est` = volume × settle × multiplier is kept as a separate field and is never used as a measured value.
2. **Bilateral volume.** Some exchanges counted volume, OI and turnover on both sides until 2019-12-31.
   - The measured ratio of daily volume in Jan 2020 to Nov–Dec 2019 decides which series are halved before 2020 (`cn_build.json`).
3. **Night sessions.** The exchanges and Sina already file the night session under the next trading day's date; nothing was merged by calendar date. Their "open" is the night-session open.
4. **CZCE three-digit codes** (e.g. AP805): the decade is resolved from the trading date (unit tested).
5. **Settlement price ≠ close.** Kept as separate fields; returns use the same contract's close.
6. **Contracts with no trades.** SHFE reports 0 as the price → treated as NaN, and the row's quality is NO_TRADE.
7. **Spot units.** If a product's median futures/spot ratio falls outside [0.67, 1.5], its spot is dropped as a unit mismatch (`spot_unit_mismatch_varieties`).
   - 100ppi spot means a fixed grade and region (e.g. a regional spot price), so its delivery grade can differ from the futures. **Publication time is UNVERIFIED** (assumed available by the D close).
8. **Multiplier and tick before 2021** use the 2021 snapshot. A small number of tick changes in that period may be missed (only nunique across 2021+ snapshots can be checked).

## 4. Independent-source cross-check

- The same contracts and dates in Sina versus the official SHFE/CZCE/CFFEX/INE data: [CHINA_SOURCE_CROSSCHECK.csv](CHINA_SOURCE_CROSSCHECK.csv).
- The match shares for close, open and settle and the volume/OI ratios are in CHINA_DATASET_REPORT.md §4.

## 5. Email draft for the corresponding author (not sent; needs approval)

> To: corresponding author (Lingnan College, Sun Yat-sen University)
> Subject: Data / code request: "Large Language Models and Futures Price Factors in China" (fut.70061)
>
> Dear Prof. Liu, we are replicating your study as academic research. Could you share (i) the Wind leading/secondary continuous-contract
> construction rule and whether prices were adjusted, (ii) the definition of the "return", "basis" and "futures premium and discount"
> fields, (iii) how the 0.025% transaction fee was applied, and (iv) if possible, the factor code? We will cite your work and not
> redistribute any data. Thank you.

The draft above is an example. The address and sender name are not filled in; the user decides whether to send it.
