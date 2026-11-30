# External data-availability audit (US macro news -> Korean futures)

Checked 2026-12-01 (KST) with plain `curl` (default curl User-Agent, no API keys, no accounts, no terms accepted).
Nothing larger than ~20 MB was downloaded; large files were sized with HEAD requests or range reads only.
Scratch dir (untrusted downloads): `C:\Users\hyunj\AppData\Local\Temp\claude\09582c31ce315b99\ef49e6de-7004-4844-b575-843dcbdbd161\scratchpad\ext_audit`

## Summary

| Source | Verdict | One-line reason |
|---|---|---|
| CAMEF (KDD 2025) | PARTIAL | 3.98 GB `dataset.zip` on Google Drive (HEAD-verified, not downloaded); text is LLM summaries + raw crawls, no licence, event times hard-coded 08:30 ET, ends 2024-06 |
| What Moves Markets? | AVAILABLE | 8.8 MB CSV downloaded: 51,571 events 2002-03-01 to 2020-08-31 with ET/CET timestamps; **no consensus/actual/surprise values**; no licence |
| FinDKG | AVAILABLE (limited use) | Small TXT triplets on GitHub, weekly 2018-01-07 to 2023-01-01, entity/relation IDs only (no text, no intraday time); GPL-3.0 repo vs "non-commercial" site wording |
| BLS schedule (CPI/Empsit/PPI) | NOT_AVAILABLE (scripted) | All bls.gov schedule URLs return HTTP 403 "Access Denied" (Akamai) to curl; not bypassed |
| DOL weekly claims | AVAILABLE | `oui.doleta.gov/press/<YYYY>/` directory listings give every release date (MMDDYY.pdf) 2020-2026; PDF header gives "8:30 A.M. (Eastern)" |
| BEA GDP/PCE | AVAILABLE (dates) / PARTIAL (times) | 2025-2027 schedule with times (HTML + ICS); 2020-2024 release dates via news archive (dates only; times not on listing) |
| Fed FOMC | AVAILABLE | Calendar page covers 2021-2027 + historical pages per year; statement pages state "For release at 2:00 p.m." |
| ALFRED vintages (no key) | AVAILABLE | `alfredgraph.csv?id=X&vintage_date=D` returns true vintages (verified first prints flip on release day); `fredgraph.csv` silently IGNORES `vintage_date` |

---

## 1. CAMEF (Zhang et al., KDD 2025)

**URLs checked**
- `https://api.github.com/repos/lakebodhi/CAMEF` -> HTTP 200. Default branch `publish-camef-code`, created 2025-05-26, last push 2026-05-26, `license: null`.
- `https://api.github.com/repos/lakebodhi/CAMEF/license` -> **HTTP 404** (no licence file).
- `https://api.github.com/repos/lakebodhi/CAMEF/git/trees/HEAD?recursive=1` -> 200. Files:
  - `CAMEF/` code (`model/CAMEF.py`, `data/dataloader.py`, `train.py`, `test.py`, `moment.yml`)
  - `dataset_sample/Time-Series/SP500.csv` 22,324,663 B; `dataset_sample/Time-Series/INDU.csv` 13,406,803 B
  - `dataset_sample/Texts/read_me` (1 byte; **no sample texts in repo**)
  - `resources/CAMEF_Poster.pdf` 3.98 MB, `resources/CAMEF_Slides.pdf` 3.20 MB
- README download links: dataset `https://drive.google.com/file/d/1ejmUgVOOiHST3RjHPqsn2P3i_woGPYX_/view`; trained models in a separate Drive folder.
- `https://drive.google.com/uc?export=download&id=1ejmUgVOOiHST3RjHPqsn2P3i_woGPYX_` -> 303 -> drive.usercontent virus-scan interstitial ("dataset.zip (3.7G) is too large for Google to scan"). HEAD on the confirm URL -> HTTP 200, `Content-Disposition: attachment; filename="dataset.zip"`, **`Content-Length: 3981659497` (3.98 GB)**. Not downloaded. No HuggingFace mirror referenced.
- `https://arxiv.org/html/2502.04592v3` -> HTTP 200. arXiv licence link on abs page: `arxiv.org/licenses/nonexclusive-distrib/1.0/` (covers the paper, not the data).

**Coverage (paper Table 1A, events)**

| Event | Raw format | Period | No. events | No. counterfactuals | Source |
|---|---|---|---|---|---|
| FOMC (minutes) | HTML | 1993.3-2024.6 | 255 | 2,550 | federalreserve.gov |
| Unemployment Insurance Claims | PDF, TXT | 2002.10-2024.6 | 913 | 9,130 | oui.doleta.gov |
| Employment Situation | HTML, TXT | 1994.2-2024.6 | 363 | 3,630 | bls.gov |
| GDP Advance | HTML | 1996.8-2024.6 | 333 | 3,330 | bea.gov |
| CPI | HTML, TXT | 1994.2-2024.6 | 357 | 3,570 | bls.gov |
| PPI | HTML, TXT | 1994.2-2024.6 | 348 | 3,480 | bls.gov |

Market data (Table 1B): 5-min OHLC for SPX 2008.01-2024.06 (331,257 pts), INDU 2012.07-2024.06, NDX 2008.01-2024.06, USGG1M and USGG5YR 2013.01-2024.06 (the README says 10-year yield; the paper says 5-year, an inconsistency). Bloomberg-style tickers suggest a commercial vendor origin; the source is not stated.

**Verified from sample CSV (range reads)**: header `date,date_int,Open,High,Low,Close`; SP500 first row `2008-01-02 09:30:00`, last `2024-04-17 16:15:00` (flat filler bars after 16:00); INDU sample `2012-07-02 09:30:00` to `2020-09-28 13:25:00` (sample is truncated). Timezone not stated (bars start 09:30, so presumably ET).

**Text content (README folder spec, not opened)**: `events/processed_events_and_counterfactuals/<1..6>/<date>/` with `*_full_summary.txt` (LLaMA-3 summary of the official release), `*_report_sent0..9.txt` (10 LLM counterfactuals), `*_sentiment_report.txt`, `*_chunk_summaries.txt`; plus `raw_dataset/raw/`, `html_process/` holding the crawled official text (PDF/HTML/TXT converted to text; tables flattened with `|`).

**Release timestamps**: none stored as data. Event files are keyed by date only (`YYYYMMDD.txt...`). `CAMEF/data/dataloader.py` lines 106-110 hard-code the time:
```python
if event_id == 4:
    date += '1400005'   # 7 digits: malformed
else:
    date += '083000'
```
`event_id` is a constructor argument (default 0), not the folder type, so **all events, including FOMC minutes (actually 14:00 ET), are aligned to 08:30**. Our project must not reuse these alignments.

**Licence**: none (GitHub licence API 404, repo `license: null`). README: "All data are collected from publicly available government and financial databases." No redistribution terms for the market data.

**Verdict: PARTIAL.** Downloadable without login (3.98 GB zip on Google Drive), but too large for this audit; no licence; no consensus/surprise values; no intraday release timestamps; text is mostly LLM-derived; ends 2024-06.
**What we can use**: the raw official release texts (2020-2024 slice) as a convenience cache if the zip is pulled later with approval. Better to re-fetch originals from the agencies (public domain US government works) and take times from the official calendars below. Do not use their 5-min market data (unknown licence, US indices not our KRX target) or their timestamp alignment.

## 2. What Moves Markets? (Kerssenfischer & Schmeling)

**URLs checked**
- `https://markkersen.github.io/WhatMovesMarkets/` -> HTTP 200 (MATLAB-published overview page; no licence text found; no terms).
- `https://api.github.com/repos/markkersen/WhatMovesMarkets` -> 200, `license: null`, last push 2024-02-20; `/license` -> **404**. Repo files: `WhatMovesMarkets_eventdatabase.csv` (8,821,882 B), `index.html`, `_config.yml`, PNG charts.
- `https://markkersen.github.io/WhatMovesMarkets/WhatMovesMarkets_eventdatabase.csv` -> HTTP 200, `text/csv`, Content-Length 8,821,882, Last-Modified 2024-02-20. **Downloaded.**

**Downloaded file**: `C:\Users\hyunj\AppData\Local\Temp\claude\09582c31ce315b99\ef49e6de-7004-4844-b575-843dcbdbd161\scratchpad\ext_audit\wmm\WhatMovesMarkets_eventdatabase.csv`
SHA-256 `123687dac08f87248000b3f1169372e13a1d7513f6223d5db4e84e67e081bdb9`

- Rows: **51,571** (plus header)
- Columns (11): `eventstart, eventend, name, type, subtype, subsubtype, description, source, scheduled, eventstart_CET, eventend_CET`
- Timestamp format `DD.MM.YYYY hh:mm:ss`; `eventstart` in US Eastern time, `_CET` in Europe/Berlin. `eventend` filled for only 831 rows (otherwise `NaT`).
- First event `01.03.2002 01:00:00`; last `31.08.2020 21:45:00` (ET). Roughly 1,700-3,200 events per year.
- `type`: Macro Release 27,627; Auction 14,055; Central Bank 8,670; Ad Hoc 1,219. `scheduled` = 1 for 47,378 rows, 0 for 4,193. (The page calls the flag "unscheduled"; the CSV column is `scheduled`.)
- US macro (subtype `US`, 5,902 rows, 23 indicators), e.g. Jobless Claims 968 (2002-03-07 to 2020-08-27), Employment Report 223, CPI and Earnings Data 223, PPI 223, "GDP, GDP Price Index, PCE" 214, Retail Sales 222, ISM 242, UMich 445; all CPI/PPI/GDP stamped 08:30:00.
- Fed (2,067 rows): Speech by FOMC member 930, Speech by Chair 400, Beige Book 165, Press Release (FOMC statements) 155 (14:15 pre-2013, 14:00 later), Minutes 149 (14:00), Press Conference 46, Ad Hoc Press Release 75. Also ECB 4,401, BoJ 794, BoE 502 and others; Ad Hoc themes (EU debt crisis, GFC, ratings, Trump, Covid-19, OPEC).
- Macro `source` is mostly "Bloomberg"; `description` is non-empty for 35% of rows (e.g. "FOMC Statement: no change"); Fed rows link to federalreserve.gov pages.
- **No consensus, actual, or surprise columns.** The page says less important releases were excluded via LASSO.

Five example rows:
```
"01.03.2002 01:00:00","NaT","FI Consumer Confidence","Macro Release","FI","Consumer Confidence","","Bloomberg",1,"01.03.2002 07:00:00","NaT"
29.07.2020 14:00:00,NaT,Fed: Press Release,Central Bank,Fed,Press Release,FOMC Statement: no change,https://www.federalreserve.gov/newsevents/pressreleases/monetary20200729a.htm,1,29.07.2020 20:00:00,NaT
07.08.2020 08:30:00,NaT,US Employment Report,Macro Release,US,Employment Report,,Bloomberg,1,07.08.2020 14:30:00,NaT
12.08.2020 08:30:00,NaT,US CPI and Earnings Data,Macro Release,US,CPI and Earnings Data,,Bloomberg,1,12.08.2020 14:30:00,NaT
"31.08.2020 21:45:00","NaT","CN HSBC Manufacturing PMI","Macro Release","CN","HSBC Manufacturing PMI","","Bloomberg",1,"01.09.2020 03:45:00","NaT"
```

**Licence**: none stated (no LICENSE file, nothing on the page). Treat as academic use with citation; do not redistribute.
**Verdict: AVAILABLE** (timestamps yes, surprise values no). **Coverage stops 2020-08-31**, so it does not cover our 2020-2026 window beyond the first 8 months of 2020.
**What we can use**: a validated pre-2020-09 event-time reference (to cross-check our own calendar builder and for a longer history backtest), the event taxonomy, and the ad hoc / unscheduled Fed list. Surprise values must come from elsewhere (for example ALFRED first prints minus our own consensus proxy).

## 3. FinDKG (Li & Sanna Passino)

**URLs checked**
- `https://xiaohui-victor-li.github.io/FinDKG/` -> HTTP 200. Says dataset is "research available (non-commercial purpose only)" and downloadable on GitHub.
- `https://api.github.com/repos/xiaohui-victor-li/FinDKG` -> 200, **`license: GPL-3.0`** (LICENSE file is GPL v3), last push 2024-07-24.
- Dataset files (raw.githubusercontent, all small): `FinDKG_dataset/FinDKG/{train,valid,test}.txt` (1.78 MB / 181 KB / 206 KB), `entity2id.txt`, `relation2id.txt`, `stat.txt`; `FinDKG_dataset/FinDKG-full/` (train 3.40 MB) plus `time2id.txt`. Not saved locally; streamed for counting only.
- Related: LLM extractor `https://huggingface.co/victorlxh/ICKG-v2.0` (linked, not checked); paper SSRN 4608445.

**Format**: tab-separated integer quadruples `subject relation object time_id 0`. 13,645 entities, 15 relations (Relate_To, Impact, Negative_Impact_On, Positive_Impact_On, Raise, Decrease, Announce, ...), 12 entity types (PERSON, GPE, ORG/REG, ORG/GOV, COMP, EVENT, ...). `time2id.txt` maps weekly IDs to dates.

**Coverage (verified)**
- FinDKG (default): train 119,549 (weeks 0-99, 2018-01-07 to 2019-12-01), valid 11,444 (to 2020-03-01), test 13,069 (2020-03-08 to 2020-05-31).
- FinDKG-full: train 222,732 (to 2022-06-26), valid 9,404, test 10,013 (2022-10-02 to **2023-01-01**). 261 weekly buckets.
- Built from Wayback Machine news captures; **no article text, URLs, or intraday timestamps** in the release; weekly granularity.

**Licence**: GitHub GPL-3.0 vs site "non-commercial purpose only" vs README "freely available for academic and research purposes". The terms conflict, so treat it as research-only.
**Verdict: AVAILABLE**, but low fit: weekly, ends 2023-01-01, no time of day, no source text.
**What we can use**: at most a weekly macro-entity context feature or schema inspiration (relation types). Not usable for event-time alignment with KRX intraday or daily bars.

## 4. Official US release calendars (no API keys)

### 4a. BLS (CPI, Employment Situation, PPI): **NOT_AVAILABLE via script (blocked)**
All of these return **HTTP 403** to default curl (`Server: AkamaiGHost`, page title "Access Denied"):
`https://www.bls.gov/schedule/`, `/schedule/news_release/cpi.htm`, `/schedule/news_release/empsit.htm`, `/schedule/news_release/ppi.htm`, `/schedule/2024/home.htm`, `/bls/archived_sched.htm`, `/schedule/schedule.ics`.
Not bypassed (no UA spoofing). Workable substitutes that were verified:
- **ALFRED vintage dates** give the BLS release day exactly (see 4e: CPI Dec-2022 first appears in vintage 2023-01-12; NFP Dec-2022 in 2023-01-06). Times are not included; BLS CPI/Empsit/PPI are 08:30 ET by standing practice, and WhatMovesMarkets confirms 08:30 for all 223 CPI/PPI/Empsit events 2002-2020.
- Manual browser export of the BLS schedule pages by the user remains an option.

### 4b. DOL weekly claims: **AVAILABLE**
- `https://www.dol.gov/ui/data.pdf` -> 200 `application/pdf` (614 KB, Last-Modified 2026-11-25). Page 1 header: "EMBARGOED UNTIL 8:30 A.M. (Eastern) Wednesday, November 25, 2026".
- `https://oui.doleta.gov/unemploy/claims_arch.asp` -> 200: "published each week on Thursday morning at 8:30am EST", plus an explicit list of non-Thursday exceptions (2026-11-25, 2027-11-10, 2027-11-24, all 8:30 AM).
- `https://oui.doleta.gov/press/<YYYY>/` -> 200 directory listings, file names = release date `MMDDYY.pdf`: 2020 has 53 files (`010220.pdf` .. `123120.pdf`), 2026 has 47 (`010826.pdf` .. `112526.pdf`). Spot check `https://oui.doleta.gov/press/2020/032620.pdf` -> 200. 2021-2025 listings also return 200.
- `https://www.dol.gov/newsroom/releases` -> 403; `oui.doleta.gov/unemploy/archive.asp` lists 2025 PDFs only.
- Usable: exact release dates 2020-2026 from the directory listings, all at 08:30 ET.

### 4c. BEA GDP / PCE (Personal Income and Outlays): **AVAILABLE (dates), PARTIAL (times before 2025)**
- `https://www.bea.gov/news/schedule/full` -> 200: 2026 schedule with times ("January 22 8:30 AM ... Gross Domestic Product ..."; PIO "10:00 AM" on 2026-01-22). Links to `/news/schedule/full-2025` (200, has 4 GDP advance releases with 8:30 AM) and `/news/schedule/next-year` (2027).
- `https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics` -> 200 iCalendar, 169 VEVENTs (2025: 56, 2026: 66, 2027: 47), UTC DTSTART (e.g. `20250130T133000Z` GDP 4Q24 advance = 08:30 ET).
- `full-2020` .. `full-2024` and `full/2020` render the generic page (no year schedule).
- `https://www.bea.gov/news/archive?field_related_product_target_id=451&created_1=7` (GDP, 2020) -> 200: every GDP release title + date (e.g. "Gross Domestic Product, 1st Quarter 2020 (Advance Estimate) April 29, 2020"). Product 476 = Personal Income. Year option values: `created_1=1` is 2026 ... `7` is 2020. **Dates only; no time on the listing**; time would need each release page or the 08:30 assumption (note: the 2026 schedule lists Personal Income and Outlays at 10:00 AM on 2026-01-22, so 08:30 is not universal).
- ALFRED also gives GDP release days (GDPC1 vintage 2020-04-29 includes 2020Q1).

### 4d. Federal Reserve FOMC: **AVAILABLE**
- `https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm` -> 200 (166 KB): meetings for **2021-2027**, minutes release dates ("Released February 18, 2026"), SEP flags (`*`), 48 statement links `monetaryYYYYMMDDa.htm` (2021-01-27 .. 2026-10-28). The calendar page itself has no clock times.
- `https://www.federalreserve.gov/monetarypolicy/fomchistorical2020.htm` -> 200 (also 2019): 2020 statement links incl. unscheduled `monetary20200303a`, `20200315a`, `20200319b`, `20200323a`, `20200331a`.
- Statement pages carry the time: `monetary20260128a.htm` -> "For release at 2:00 p.m." January 28, 2026; `monetary20200315a.htm` -> "For release at 5:00 p.m." (Sunday emergency cut). Minutes are 14:00 ET by practice (WMM: 147/149 at 14:00).
- Usable: full 2020-2026 statement and minutes dates, and exact statement times by fetching each statement page (~60 pages).

### 4e. ALFRED / FRED vintages without API key: **AVAILABLE (ALFRED graph CSV only)**

| Request | HTTP | Result |
|---|---|---|
| `https://alfred.stlouisfed.org/graph/alfredgraph.csv?id=CPIAUCSL&vintage_date=2023-01-15` | 200 `application/csv` | header `observation_date,CPIAUCSL_20230115`; first lines `1947-01-01,21.480`; last `2022-12-01,298.112` (latest FRED value 298.832, so this is a real vintage) |
| same, `vintage_date=2023-01-11` / `2023-01-12` | 200 | last row `2022-11-01,298.349` / `2022-12-01,298.112`, so the first print appears on CPI release day |
| `alfredgraph.csv?id=PAYEMS&vintage_date=2023-01-05` / `2023-01-06` | 200 | `2022-11-01,153548` / `2022-12-01,153743` (latest FRED: 154342) |
| `alfredgraph.csv?id=ICSA&vintage_date=2020-03-26` | 200 | `2020-03-21,3283000` (first print of the Covid claims spike) |
| `alfredgraph.csv?id=GDPC1&vintage_date=2020-04-29` | 200 | `2020-01-01,18987.877` |
| `alfredgraph.csv?id=PPIFIS&vintage_date=2023-01-18` | 200 | `2022-12-01,140.206` |
| `alfredgraph.csv?id=CPIAUCSL_20230112` | 200 | **ignored**: returns latest (header `CPIAUCSL_20261130`) |
| `alfredgraph.csv?id=CPIAUCSL&vintage_date=2023-01-11,2023-01-12` | 200 | only first vintage column returned |
| `https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCSL&vintage_date=2023-01-15` | 200 | **`vintage_date` silently ignored**: returns latest data through 2026-10 |
| `fredgraph.csv?id=PAYEMS&cosd=2022-01-01&coed=2022-12-01&vintage_date=2023-01-06` | 200 | Dec-2022 = 154342 = latest, so ignored |
| `https://api.stlouisfed.org/fred/series/vintagedates?series_id=CPIAUCSL` (no key) | 400 | "Variable api_key is not set." |
| `https://fred.stlouisfed.org/releases/calendar?rid=10&y=2023` | 200 | "The first year that releases are available is 2025." |

Method for first-release values without a key: query `alfredgraph.csv` with `vintage_date` = release day (from DOL/BEA/Fed calendars or a date scan) and take the last row. Release-day detection by scanning consecutive vintage dates also works (one request per day; rate-limit politely).

## What our project can use (recommendation)
1. **Event calendar 2020-2026**: build it ourselves from Fed statement pages (exact times), DOL press directory (dates, 08:30 ET), BEA schedule/ICS (2025-2027 with times) + BEA archive (2020-2024 dates), and ALFRED release-day detection for BLS CPI/NFP/PPI (08:30 ET by convention, since bls.gov is blocked). Cross-check pre-2020-09 dates against WhatMovesMarkets.
2. **Actual values (first print)**: ALFRED `alfredgraph.csv` with `vintage_date` (never `fredgraph.csv`).
3. **Consensus/surprise**: **none of the three datasets provide it.** This remains an open data gap.
4. **Text**: official release text should be fetched from the agencies directly (Fed, DOL, BEA work; BLS blocked to scripts). CAMEF's 3.98 GB zip is optional and unlicensed; download only with explicit approval.
5. FinDKG: not useful for intraday or daily event alignment.
