# KRX DATA ACCESS — fields, history range, ETF PDF, and how to get a key (Phase 2, items 1–3)

Checked 2026-11-29 from public pages only: the KRX Open API service pages, whose specs are embedded in the page;
the KRX FAQ and 이용약관; and the data.go.kr dataset pages, whose Swagger is embedded in the page. No login and no
data calls (there is no key yet).

## 1. KRX Open API — the three requested services
Rules common to all three:
- Request: `GET https://data-dbg.krx.co.kr/svc/apis/<path>.json`, with HTTP header `AUTH_KEY: <key>` and one
  parameter `basDd=YYYYMMDD`. One date per call.
- Limits: 10,000 calls per key per day; HTTP 429 means the limit is reached; there is no per-second limit.
- Timing: data is updated at 08:00 on the next business day; there is no same-day data.
- Prices are unadjusted confirmed values. History starts **2010-01-04**.

| Service | Path | Fields (OutBlock_1) |
|---|---|---|
| 증권상품 › **ETF 일별매매정보** | `etp/etf_bydd_trd` | BAS_DD, ISU_CD, ISU_NM, TDD_CLSPRC, CMPPREVDD_PRC, FLUC_RT, **NAV**, TDD_OPNPRC, TDD_HGPRC, TDD_LWPRC, ACC_TRDVOL, ACC_TRDVAL, MKTCAP, **INVSTASST_NETASST_TOTAMT (순자산총액)**, **LIST_SHRS (상장좌수)**, IDX_IND_NM, OBJ_STKPRC_IDX, CMPPREVDD_IDX, FLUC_RT_IDX |
| 파생상품 › **주식선물(유가) 일별매매정보** | `drv/eqsfu_stk_bydd_trd` | BAS_DD, PROD_NM, MKT_NM (정규/야간), ISU_CD (short code), ISU_NM (the contract month is only inside the name), TDD_CLSPRC, CMPPREVDD_PRC, TDD_OPNPRC, TDD_HGPRC, TDD_LWPRC, SPOT_PRC, **SETL_PRC (정산가)**, ACC_TRDVOL, ACC_TRDVAL, **ACC_OPNINT_QTY (미결제약정)**. Spread instruments are included, with null settlement price and open interest. |
| 주식 › **유가증권 일별매매정보** | `sto/stk_bydd_trd` | BAS_DD, ISU_CD, ISU_NM, MKT_NM, SECT_TP_NM, TDD_CLSPRC, CMPPREVDD_PRC, FLUC_RT, TDD_OPNPRC, TDD_HGPRC, TDD_LWPRC, ACC_TRDVOL, ACC_TRDVAL, MKTCAP, LIST_SHRS |

- **Expired futures:** the query embedded in the service page selects every contract live on `basDd`. A past date
  should therefore return contracts that have since expired. This is a reading of the page source and is
  **UNVERIFIED** until the first call.
- **What this unlocks:**
  - Item 2: AUM, NAV and listed shares for all 16 ETFs from 2026-05-27.
  - Item 4: closing and settlement prices of expired months.
  - Item 6: every Samsung and SK hynix roll since 2010, plus control stocks.

## 2. Net creations from listed shares (item 2)
- Creations and redemptions settle in whole creation units (CU), so `Δ상장좌수_t / CU` should be an integer, and
  `net creation_t ≈ Δ상장좌수_t × NAV_t`.
- `data/normalizers/krx_panels.py` computes both and flags any non-integer CU count as a data issue.
- **Caveat:** KRX reports the shares listed at the day's close. A creation ordered on day t is usually listed on
  t+1 (T+1 settlement), so Δshares is lagged by about a day. H1-v2 therefore uses flows ex post only, never as a
  same-day signal.
- **Not computed:** no AUM or share data has been collected yet, so there is no number here.

## 3. Historical ETF PDF for all 16 funds (item 3)
- **KRX Open API has no PDF service.** FAQ #13 lists "ETF PDF 데이터" among data not provided.
- **data.krx.co.kr screen [13108] PDF** (menuId MDC0201030108) requires login.
- Data Marketplace terms 제10조② prohibit collecting data with automated tools. KRX's 2026-06-01 notice says to use
  the screen's own search/download buttons only, and says unofficial libraries such as pykrx are prohibited.
- **Legitimate options:**
  - Manual download from [13108] by the user. That is 16 funds × about 126 days, so impractical.
  - Purchasing the data (데이터 상품). Not done: no paid data.
  - Per-day manager pages. Already used for ACE, PLUS and SOL; KODEX, TIGER and KIWOOM block plain requests.
- **Conclusion:** the full 16-fund basket history is **not obtainable** through any official automated path.
  - What we have: 6 funds with daily baskets.
  - What AUM adds: with AUM for all 16 funds, the H1-v2 demand covers every fund.
  - What stays a scenario: the futures share of the 10 funds without baskets (S0/S1/S2 in `configs/h1v2_design.json`).

## 4. data.go.kr alternative (faster approval)
| Dataset | Endpoint | Fields used |
|---|---|---|
| 금융위원회_증권상품시세정보 (15094806) | `https://apis.data.go.kr/1160100/GetSecuritiesProductInfoService_V2/getETFPriceInfo_V2` | basDt, srtnCd, clpr, **nav**, **nPptTotAmt (순자산총액)**, **stLstgCnt (상장좌수)** |
| 금융위원회_파생상품시세정보 (15094802) | `.../GetDerivativeProductInfoService_V2/getStockFuturesPriceInfo_V2` | clpr, stmPrc (정산가격), opnint (미결제약정). Coverage of single-stock futures by month is **UNVERIFIED** |

- Approval is automatic; the development account allows 10,000 calls per day.
- Data is available after 13:00 on the next business day.
- Licence: 공공누리 4유형 (no commercial use, no modification, no redistribution).
- The data.go.kr pages do not state when the data starts.
- The project implements the ETF endpoint as a fallback (`--source datagokr`).

**Verified with the user's key (2026-11-29), details in PHASE3_REPORT.md §2:**
- Both APIs answer HTTP 200 with resultCode `00`.
- Both start **2020-01-02**; earlier dates return totalCount 0.
- The futures API returns **every listed month**, including months that later expired. Filter with `likeItmsNm` and a
  `beginBasDt`/`endBasDt` range; `endBasDt` is exclusive.
- `itmsNm` truncates long names (`POSCO 홀딩`, `LG에너지솔`); `prdCtg` keeps the full name.
- The ETF fields NAV, 순자산총액 and 상장좌수 are filled for all 16 funds from 2026-05-27.
- 순자산총액_t ≈ 상장좌수_{t+1} × NAV_t.
- Both routes are implemented: `--what etf|futures --source datagokr`.

## 5. What to apply for (the user's action)
**A. KRX Open API (recommended; covers items 1, 2, 4 and 6)**
1. Sign up and log in at https://openapi.krx.co.kr.
2. Apply for an **인증키**. It is issued after admin approval.
3. Apply separately for each service ("API 이용신청" on its page): **ETF 일별매매정보**, **주식선물(유가) 일별매매정보**,
   **유가증권 일별매매정보**.
   - Period: 12M.
   - Purpose: 개인 연구.
4. Wait for approval. The FAQ says applications are processed in a batch at 09:00 on business days, so the earliest
   is Monday 2026-11-30 09:00 or later.
5. Put the key in `secrets/krx.env` (repository root) as `KRX_AUTH_KEY=...`. The file is
   git-ignored and already registered in `etf_flow_lab/.env` as `EFL_KRX_ENV`.
6. Run (about 4,300 calls for the futures history since 2010, under the 10,000/day limit):
   ```powershell
   $py = "etf_flow_lab\.venv\Scripts\python"
   & $py -m etf_flow_lab.data.collectors.krx --what etf --start 20260527 --end 20261127
   & $py -m etf_flow_lab.data.collectors.krx --what futures --start 20100104 --end 20261127
   & $py -m etf_flow_lab.data.collectors.krx --what stocks --start 20251201 --end 20261127
   & $py -m etf_flow_lab.data.normalizers.krx_panels
   & $py -m etf_flow_lab.research.price_crosscheck
   & $py -m etf_flow_lab.research.phase2_flow
   ```

**Status log**
- 2026-11-29 (Sun): key issued and stored. Six probe calls (3 services × 2 dates) all returned HTTP 401
  `Unauthorized API Call`. A deliberately invalid key returns `Unauthorized Key` instead, so the key itself is
  valid; the three service approvals are still pending (KRX batches them on business days from 09:00). No data
  collected. The client now reports these two cases separately.
- 2026-11-29 21:31: still 401 on all three services, and on four other services tried. Phase 3 therefore uses
  data.go.kr (§4); the KRX route stays ready for when approval arrives (2010–2019 history, 유가증권 stocks).

**B. data.go.kr (optional, faster; ETF AUM, NAV and shares only)**
1. Log in at https://www.data.go.kr.
2. Click 활용신청 on **금융위원회_증권상품시세정보**. Approval is automatic, but the key can take up to about an hour
   to activate.
3. Put the **Decoding** 일반 인증키 in the same file as `DATA_GO_KR_SERVICE_KEY=...`.
4. Run `-m etf_flow_lab.data.collectors.krx --what etf --source datagokr --start 20260527 --end 20261128`.

**Terms to respect:**
- Non-commercial research only, with no redistribution.
- KRX data must not be used after the key's term ends.
- Raw responses therefore stay in git-ignored `artifacts/data/krx/`. Only derived statistics go into reports.
