# Source notes — ETF universe, documents, data endpoints (collected 2026-11-29)

16 single-stock ETFs from 8 managers, all listed 2026-05-27 (FSC press release 2026-05-26; Hana Securities note
2026-05-26): 14 × +2x, 2 × −2x, no −1x ETF. No later listings found; FSC 2026-07-16 (fsc.go.kr/no010101/87353)
suspended new single-stock listings. Complete KRX list not checkable (data.krx.co.kr login).

Holdings snapshot (manager pages, 2026-11-27/30): no swaps; "spot-type" funds hold stock + Dec-26 stock futures +
cash; ACE and PLUS also hold other managers' leveraged ETFs; KIWOOM / 1Q (futures-index benchmarks) still hold
~33–51% stock; the two −2x funds are futures-only.

Futures ISIN: Samsung Dec-26 KR4A116C0003, SK hynix Dec-26 KR4A506C0001.

## KRX index registry (index.krx.co.kr, base 2025-01-02 = 1000, announced 2026-05-18)
Futures: KRX 삼성전자 선물 지수 FGG02P (D842); KRX SK하이닉스 선물 지수 FGG03P (D846).
Futures lev/inv: Samsung lev FGX05P, −1X FGX07P, −2X FGX09P; SK hynix lev FGX06P, −1X FGX08P, −2X FGX10P.
Spot: KRX 삼성전자 지수 KGG08P, KRX SK하이닉스 지수 KGG09P; leverage KGX02P / KGX03P.
TWAP variants announced 2026-06-29 (FGG04P/05P, FGX11P–16P) — no ETF found tracking them.

## Roll rule — KRX 단일종목 선물 지수 방법론 (seq 267, 2026.04), via index.krx.co.kr (no login)
Near month held; over 4 trading days D-3..D (D = near LTD) weights near/next: 0.75/0.25, 0.50/0.50, 0.25/0.75,
0/1. Prices: last traded price; variable list also includes session-VWAP per contract (exact formula UNVERIFIED —
did not extract). Halt during roll: weights frozen, caught up later. Applies to futures-index ETFs (KIWOOM, 1Q, SOL
inverse, probably PLUS inverse). Spot-index ETFs' own fund roll timing: not stated (UNVERIFIED).

## Document URLs (official manager sites)
- KODEX 0193W0: https://www.samsungfund.com/upload/invest/2ETFV5-A.pdf (투자설명서), /upload/core/2ETFV5-Aa.pdf
  (간이), /upload/agreement/2ETFV5-B.pdf (규약). SK hynix 2ETFV6 same pattern (429 at check time).
- TIGER: https://investments.miraeasset.com/tigeretf/upload/etf/{file}: Samsung 20260716014650004000.pdf
  (투자설명서), 20260716014650007122.pdf (간이), 20260716014650001068.pdf (규약); SK hynix 20260716014738004625.pdf,
  20260716014738009097.pdf, 20260716014738000929.pdf.  (간이/규약 names inferred from "…" pattern — verify.)
- ACE: https://papi.aceetf.co.kr/api/funds/{fundCd}/documents (K55101EV7093 Samsung, K55101EV7101 SK hynix).
- RISE: https://kbam.co.kr/api/products/attachments/etf/44K5/… and 44K6.
- PLUS: https://www.plusetf.co.kr/upload/fund/<filename from product page> (n=006405 lev, 006406 inv).
- SOL: token-gated download (GET /file/token then &token=) — not used.
- KIWOOM: POST /common/fileDownload (HTTP 500 from scripts) — methodology also on index.krx.co.kr.
- 1Q: https://api.hanaam.com/content/legacy-etf/etf/ Samsung 6a6beed2e701f.pdf (투자설명서), 6a14fd21b33f3.pdf
  (규약), 6a6beed2e70ac.pdf (간이); SK hynix 6a6bef475d263.pdf, 6a14ff4eb0373.pdf, 6a6bef475d302.pdf.
- KRX methodology: OTP GET https://index.krx.co.kr/contents/COM/GenerateOTP.jspx?name=fileDown&filetype=att&url=/IDX/01/0111/01110600/mkd01110600_02&seq=267&lang=ko
  then POST https://file.krx.co.kr/download.jspx code=<otp>.

## Daily data endpoints (no login)
| Manager | Endpoint | Returns |
|---|---|---|
| KIWOOM | POST https://www.kiwoometf.com/service/etf/KO02010200MAjax4 schGubun1=<code>&startDate=YYYYMMDD | holdings by date |
| KIWOOM | POST …/KO02010200MAjax2 gubun=price&schGubun1=<fundNo 3283/3284>&startDate=YYYY-MM-DD&endDate=&pageNo= | price, NAV, index |
| KODEX | GET https://www.samsungfund.com/api/v1/kodex/product/{fId}.do | info, CU, recent price/NAV |
| KODEX | GET /api/v1/kodex/product-pdf/{fId}.do?gijunYMD=YYYY.MM.DD | holdings by date |
| KODEX | GET /api/v1/kodex/product-price/{fId}.do?srchTerm= | price history |
| TIGER | POST https://investments.miraeasset.com/tigeretf/ko/product/search/detail/pdfListAjax.ajax ksdFund=ISIN&fixDate=YYYY.MM.DD&listCnt= | holdings (HTML) |
| TIGER | POST …/navAjax.ajax ksdFund,strtDt,endDt,pageIndex,firstIndex,listCnt | shares, net assets, CU count, NAV/CU, CU created/redeemed |
| ACE | GET https://papi.aceetf.co.kr/api/funds/{fundCd}/pdf?page=1&size=1000&std_dt=YYYYMMDD | holdings |
| PLUS | GET https://www.plusetf.co.kr/api/v1/product/pdf/list?n=006405&page=0&d=YYYYMMDD&pageSize=10 | holdings |
| PLUS | GET /api/v1/product/standardPrice/list?n=006405&f=YYYYMMDD&t=YYYYMMDD | NAV, price, premium |
| SOL | GET https://www.soletf.com/api/fund/pdfList?fund_cd=211114&work_dt=YYYYMMDD | holdings |
| RISE, 1Q | none found (server-rendered) | — |

data.krx.co.kr: login required (LOGOUT); KRX OPEN API: key required (401). Not used.

## Extension group (KOSPI200/KOSDAQ150 lev/inv, verified on manager lists)
122630 KODEX 레버리지; 252670 KODEX 200선물인버스2X; 114800 KODEX 인버스; 233740 KODEX 코스닥150 레버리지;
251340 KODEX 코스닥150선물 인버스; 252710 TIGER 200선물인버스2X; 233160 TIGER 코스닥150 레버리지.
Holdings not checked → extension only.
