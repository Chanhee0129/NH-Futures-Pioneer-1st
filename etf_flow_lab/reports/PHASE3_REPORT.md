# PHASE 3 REPORT — Public Data API Recovery (data.go.kr) & H1-v2 / H2-v2 / R0 extension (2026-11-29)

**Scope and integrity**
- **Data source:** data.go.kr (공공데이터포털) FSC APIs. The KRX Open API key is valid, but its three service
  approvals are still pending (HTTP 401 `Unauthorized API Call`).
- **Unchanged:** Phase 1 (efl-design-v1: R0/H1/H2 and the forward protocol) and Phase 2 (H3 NOT SUPPORTED).
- **Registered designs:** `h1v2_design.json` and `h2v2_design.json` are run exactly as registered.
- **New work:** recorded in `configs/phase3_design.json` (`efl-phase3-explore-v1`, SHA-256 `261ca938…`). It was frozen
  after only coverage counts had been looked at.
- **Status:** every result here is **EXPLORATORY (RETROSPECTIVE)**. The only confirmatory test is the forward window
  2026-11-30 … 2027-01-29.
- **Activity:** 0 new LLM calls (GPT-6 Luna extractions reused), 0 NH REAL/DEMO orders, 0 KRX data rows.
- **data.go.kr usage:**
  - 16 ETF calls and 340 futures calls (277 + 63 for a name fix), plus about 40 probe calls.
  - Daily limit is 10,000 per API.
  - Raw rows stay git-ignored (`artifacts/data/krx/`, 공공누리 4유형: no redistribution).
- **Exact numbers:** `reports/phase3_tables.md` and `reports/phase2_tables.md`, both generated from the result JSON.
- **Source attribution:** 금융위원회, 공공데이터포털 — 증권상품시세정보 (15094806) and 파생상품시세정보 (15094802), under
  공공누리 제4유형. Only derived statistics are published here; raw rows are not redistributed.

## 1. Key file
- **Path:** `secrets/krx.env` at the main checkout's repository root, not inside a worktree; `etf_flow_lab/.env`
  points to it via `EFL_KRX_ENV`.
- **Keys:** `KRX_AUTH_KEY` was kept as it was. `DATA_GO_KR_SERVICE_KEY` was entered by the user, 64 characters.
- **Git:** the file is ignored by `.gitignore:12 secrets*` and has never been tracked.
- Neither key was printed or written anywhere else.

## 2. data.go.kr API verification (actual responses)
| Check | 증권상품시세정보 `getETFPriceInfo_V2` | 파생상품시세정보 `getStockFuturesPriceInfo_V2` |
|---|---|---|
| Key works | HTTP 200, resultCode `00` "NORMAL SERVICE." | HTTP 200, resultCode `00` |
| Fields | clpr, **nav**, **nPptTotAmt (순자산총액)**, **stLstgCnt (상장좌수)**, trqu, trPrc, mrktTotAmt, bssIdxClpr | itmsNm (month inside the name), clpr, **stmPrc (정산가)**, sptPrc, trqu, **opnint (미결제약정)**, prdCtg |
| Expired months | — | **yes**: every listed month on each date, e.g. `삼성전자 F 202001` on 2020-01-02 |
| Earliest date | **2020-01-02** (069500 full history = 1,694 rows; oldest 20200102) | **2020-01-02** (every earlier year returns totalCount 0) |
| Filters that work | `likeSrtnCd` + `beginBasDt`/`endBasDt` (end exclusive) | `likeItmsNm` + `beginBasDt`/`endBasDt`; exact `itmsNm` returns 0 (names are padded) |
| Pagination | `numOfRows` ≤ 1,000 + `pageNo`, `totalCount` | same; 2,859–3,825 rows per date for all derivatives in the dates probed |
| Publication | 2026-11-27 (Fri) not yet available on Sun 11-29 (totalCount 0); latest = 11-26 | same |

- **Name quirk:** `itmsNm` truncates long names (`POSCO 홀딩`, `LG에너지솔`). The first pass therefore dropped POSCO
  after its 2022-03 rename and all of LG에너지솔루션. This was fixed by adding the truncated aliases and
  re-collecting only those files.
- **Other quirks:**
  - `clpr = 0` means no trade (72% of month rows, mostly far months).
  - Odd rows exist, e.g. `금양 F 202504` on 2026-11-26; these are outside our stocks.
- **Deviation from the KRX plan:**
  - H2-v2 was designed with history from 2010. data.go.kr starts in 2020, so the pre-listing period is
    2020-01-02 … 2026-05-26.
  - Nothing else in H2-v2 changed.

## 3. ETF data (16 funds)
- **Coverage:** 16 funds × 125 days (2026-05-27 … 11-26), with close, NAV, AUM, listed shares, volume and value.
  No missing NAV.
- **Creation units:**
  - Every non-zero change in listed shares is a whole multiple of the fund's creation unit, for all 16 funds.
  - **PLUS 삼성전자선물인버스2X (0193L0)** moves in units of **20,000** shares, not the 25,000 in the seed.
    The GPT-6 Luna extraction had already read 20,000 from the prospectus.
  - KODEX SK하이닉스 (seed CU missing) moves in units of 25,000.
- **AUM timing (new finding):**
  - 순자산총액 of day t ≈ listed shares of **t+1** × NAV of t. This holds for 92.8% of fund-days within 0.5%, versus
    45.7% for same-day shares.
  - So AUM already includes the creations and redemptions ordered on t, which are listed the next day.
  - This supports the estimate `net creation_t = (shares_{t+1} − shares_t) × NAV_t`. It is an **estimate**: no
    actual creation/redemption records were obtained.
- **No lookahead:** day-t values are never used intraday on t. H1-v2 uses AUM_{t−1}, which is published around 13:00
  on t, before the 15:00 signal.
- **Joining with baskets:** ACE, PLUS and SOL disclosed futures exposure (`exposure_panel.parquet`) joins on
  fund-date. Complete observations: ACE ×2 and PLUS ×2 have 119 each; SOL ×2 have 10 each.

## 4. H1-v2 — does actual AUM-sized order flow add to price momentum?
- **Key structural fact:** every fund has L(L−1) > 0 (2 for +2x, 6 for −2x). Aggregate reset demand therefore
  **always has the sign of the day's return r_T**.
  - Size information can only change *which days* to trade, never the direction.
  - The AUM-sized pressure is 0.93–0.96 correlated with r_T.
- **Registered run (efl-h1v2-design-v1, B0/B3/B4):** exploratory, with no arm profitable after C3.
  - Samsung: B0 −1.03m, B3 −0.57m, B4 −0.66m KRW.
  - SK hynix: B0 −0.91m, B3/B4 −1.80m KRW.
- **Extension arms (efl-phase3-explore-v1):**
  - The arms: E0 momentum, E1 size, E2 disclosed futures share, E3 same-day liquidity, E4 GPT operating rules.
  - The execution share is **not** assumed equal to the holding share. The arms span that assumption, and a
    constant scale on every fund cannot change trades (thresholds are relative).
  - **Incremental information (Holm across 16 one-sided tests):** only **Samsung E3** survives.
    - fwd 15:01→15:33: β = +56 bp per sd, t 3.05, Holm p 0.018.
    - press 15:20→auction: +115 bp per sd, t 2.85, Holm p 0.033.
  - **Post-hoc check (labelled as such):** Samsung E3 keeps t ≈ 2.9 after adding r_T × time trend. The SK hynix
    tests are all Holm 1.0.
  - **Trading:** **no arm is profitable after C3** for either stock. Mean net C3 per trade:
    - Samsung: E0 −57.5 bp, E3 −67.3 bp.
    - SK hynix: E0 −13.3 bp, E3 −18.6 bp.
    - Some arms lose less than momentum only because they trade fewer days.
  - **E1, E2 and E4 trade the same days for SK hynix:** the fund mix barely changes the relative size of the demand.
- **Ex-post creations (never a signal):** same-day creation flow lines up with the auction move in opposite
  directions for the two stocks (press, creation/ADV):
  - Samsung: t +2.89.
  - SK hynix: t −2.73.
  - Two opposite-signed results are not a mechanism.
- **Verdict: PARTIAL (exploratory).** AUM/liquidity-scaled demand carries some statistical information for Samsung
  near the close, but it is not a tradable edge after costs. Confirmation is only possible on the forward window.

## 5. H2-v2 — roll effect (data.go.kr, all months 2020-01 … 2026-11)
- **Events:** 797 complete roll windows.
  - Before the listing (2020-01 … 2026-05): control 583, treated 154.
  - After the listing (2026-06 … 11): control 48, treated **12**.
  - The 12 post-listing treated events are the only actual ETF roll events. More history adds comparison events,
    not ETF events.
- **Generic expiry effect:** the calendar spread barely moves from D−4 to D−1 before the listing (control +1.8 bp,
  treated −0.1 bp).
- **T1, price (calendar spread change D−4→D−1):** DiD −20.3 bp, CI [−50.8, +10.2] (clustered by expiry month).
  **Not significant, and the wrong sign** for H2: the funds sell near and buy next, which predicts a widening.
  Settlement prices give the same result; close equals settlement on these rows.
- **T2, positions (near-month OI share at D−2):** treated post-listing 0.44 vs about 0.61–0.68 elsewhere. DiD
  **−0.177, t −9.4**, CI [−0.21, −0.14].
  - Open interest moves to the next month markedly earlier for Samsung and SK hynix after the funds listed.
  - This is consistent with the funds' D−3…D roll windows (GPT extraction: 0193L0 `roll_start_offset −3`, 25% per day).
- **Calendar-spread trade (post-treated, 12 events, 1 lot):** gross −550,000 KRW, net C3 −1,113,103 KRW.
- **Verdict:** the ETF footprint is visible in **positions (open interest)**, not in **prices**. There is no
  tradable roll premium.

## 6. Price cross-check vs official prices (item 4 of Phase 2, now closed)
- Basket-implied prices were compared with the data.go.kr official close and settlement price.
- **256 basket-date pairs, 12 contracts: 100% exact** against both close and settlement.
- All 207 pairs previously checked against NH are among them, and all 207 match.

## 7. R0 extension and H3
- **R0 extension:** official NAV and close (data.go.kr) are combined with each fund's own disclosed futures exposure
  (complete observations only).
  - Per-fund slopes:
    - PLUS +2x −0.89, PLUS −2x −0.80, **ACE Samsung +2x −1.21** (new): all CIs exclude 0.
    - ACE SK hynix −2.48: wide CI, R² 0.07, **and its placebo (−2.43) is as large** as the main effect.
    - SOL: only 10 observations each.
  - Pooled with fund fixed effects:
    - All funds: −1.13, CI [−1.67, −0.60]. The placebo rule passes, but the pooled placebo CI [−1.61, 0.06] nearly
      excludes 0.
    - **Samsung funds: −0.87, CI [−0.99, −0.76]**. Its placebo is −0.34, under half the main effect.
    - SK hynix funds: inconclusive.
  - **NAV source check:** PLUS manager-page NAV vs data.go.kr NAV over 250 pairs: max |diff| 0.47 KRW, closes
    identical.
  - **Reading:** the paper's closing-gap mechanism extends to a third Samsung fund (ACE). SK hynix evidence does not
    pass a placebo check. efl-design-v1's R0 result is unchanged.
- **H3:** the NOT SUPPORTED verdict stands. **H3-v2** (does the reversal scale with AUM-sized reset intensity?): no.
  Holm p press 0.24, rev_on 1.0, rev_am 1.0.

## 8. LLM cost
- No new calls. Prior GPT-6 Luna results were used for E4 (execution-share rules) and for the creation-unit check.
- Data, not extraction, is the bottleneck; model comparison and extraction tuning are deferred.

## 9. What remains
- **KRX Open API** (once the services are approved): 2010–2019 history for H2-v2 pre-events, and 유가증권 stock
  data. Run the KRX_DATA_ACCESS.md §5 commands; the collector and normalizer accept both sources.
- **Forward window 2026-11-30 … 2027-01-29:** H1-v2 B3/B4 and the Samsung E3 observation are evaluated only on new
  data.
  - data.go.kr publishes T+1 after 13:00.
  - Re-run the Phase 3 commands (README) after each update.
- **Orders:** none. NH DEMO remains ineligible without Gate 4 on forward data and separate written approval.
