# NH Market Universe · 데이터 품질 감사 보고서

생성: 2026-11-29T03:11:32+09:00 (artifacts 기준 자동 생성)

## 1. 수집 범위

- NH master 파일 수집일: 20261129 (공개 다운로드, 인증 불필요). 파일별 SHA-256은 `artifacts/universe/build_summary.json`.
- Discoverable 상품: **472** (해외 159, 국내 313), 상장 계약 4579 (선물 3047).
- NH REST (DEMO, 읽기 전용): 해외 product-detail / market-operations 전 페이지, 국내 price-all-futures 22개 품목 일봉.
- 5분봉 수집: 2026-11-29T01:58:46+09:00 ~ 2026-11-29T02:19:02+09:00 (1216.2 s), 목표 시작일 2026-07-01, chart-minute 실호출 4479회.

## 2. API 사실 (실측)

- `chart-minute`: 페이지당 495봉, `nxt_key`로 최신부터 과거로 페이지 이동. 만기 지난 월물은 조회 불가 → 연구 이력은 현재 상장된 월물(근월·차월·직전 월물)의 존속 기간으로 제한됩니다.
- 타임스탬프는 KST 봉 시작 시각, 미완성 봉은 제외, 거래 없는 분은 봉이 없음.
- 해외 연결선물(`cidx_yn`)은 문서상 '해외는 연결 없음' → 연구용 연속선물은 자체 롤(전일 거래량, 2일 히스테리시스, 비율 백어저스트)로 생성. 롤 구간의 가격 점프는 수익률·손익에서 제외.
- 시장 전체 미결제약정: 국내 선물은 `price-all-futures`·국내 분봉 `occurs1_opint`로 제공, 해외 REST 응답에는 없음. 계좌 잔고 API(open-interest)는 시장 OI가 아님.
- 현물가·재고·Basis는 NH API에서 제공되지 않음 (없는 상태로 기록).
- 일부 상품은 호가 단위·가격 표시가 조정계수(adjv)로 스케일됨 (6J, 곡물 0.01). 손익 계산은 master의 표시가격 기준 tick으로 수행.
- 해외 chart-daily HTTP 400 (EMG_001) 상품: DHB, DHY, HYB, IQB, N2K, NDOW, NES, NNQ, NOK, SAAPL, SEK, SGOOG, SMETA, SNVDA, SPFE0, SPLTR, SSPCX, STSLA, XAAPL, XGOOG, XMETA, XNVDA, XPFE0, XPLTR, XSPCX, XTSLA.
- Korean 상품명은 master·REST 모두 U+FFFD로 손상되어 영어명을 사용.

## 3. Universe 분리

- 기준 창: 15:00, 18:00 KST. Research 규칙: {"min_sessions": 60, "min_window_coverage": 0.8, "min_window_median_volume": 20}
- Tradable 규칙: {"max_margin_usd": 10000, "require_tick_value": true, "require_window_in_hours": true} + DEMO 주문가능수량 조회(읽기 전용) 성공
- **Discoverable 472 → Research 40 → Tradable 33**

| Code | Class | Exch | Research | Tradable | 사유 |
|---|---|---|---|---|---|
| KW | AGRICULTURE | CME | N | N | median window volume 13/bar < 20 |
| ZC | AGRICULTURE | CME | Y | Y | — |
| ZL | AGRICULTURE | CME | Y | Y | — |
| ZM | AGRICULTURE | CME | Y | Y | — |
| ZS | AGRICULTURE | CME | Y | Y | — |
| ZW | AGRICULTURE | CME | Y | Y | — |
| CL | ENERGY | CME | Y | Y | — |
| HO | ENERGY | CME | Y | N | margin $12,628 > $10,000 |
| MCL | ENERGY | CME | N | N | only 18 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 4/bar < 20 |
| NG | ENERGY | CME | Y | Y | — |
| QM | ENERGY | CME | N | N | only 0 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 1/bar < 20 |
| RB | ENERGY | CME | Y | Y | — |
| DX | EQUITY_INDEX | ICE | Y | Y | — |
| EMD | EQUITY_INDEX | CME | N | N | only 16 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 4/bar < 20 |
| ES | EQUITY_INDEX | CME | Y | N | margin $28,601 > $10,000 |
| FDX | EQUITY_INDEX | ERX | N | N | only 55 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| FDXM | EQUITY_INDEX | ERX | N | N | only 55 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| FDXS | EQUITY_INDEX | ERX | N | N | only 55 sessions with >= 80% of 15:00-18:00 KST bars (need 60); settlement currency not reported by NH product-detail (PnL cannot be converted reliably) |
| FESB | EQUITY_INDEX | ERX | N | N | only 56 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| FESX | EQUITY_INDEX | ERX | N | N | only 58 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| FMCH | EQUITY_INDEX | ERX | N | N | only 8 sessions with >= 80% of 15:00-18:00 KST bars (need 60); settlement currency not reported by NH product-detail (PnL cannot be converted reliably); median window volume 8/bar < 20 |
| FMWO | EQUITY_INDEX | ERX | N | N | only 10 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| FSMI | EQUITY_INDEX | ERX | N | N | only 30 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| FSTB | EQUITY_INDEX | ERX | N | N | only 7 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| FVS | EQUITY_INDEX | ERX | N | N | only 3 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 14/bar < 20 |
| FXXP | EQUITY_INDEX | ERX | N | N | only 56 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| HSI | EQUITY_INDEX | HKE | N | N | only 9 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 3/bar < 20 |
| M2K | EQUITY_INDEX | CME | N | N | only 56 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| MEM | EQUITY_INDEX | ICE | N | N | only 56 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| MES | EQUITY_INDEX | CME | Y | Y | — |
| MFS | EQUITY_INDEX | ICE | N | N | only 52 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| MNQ | EQUITY_INDEX | CME | Y | Y | — |
| MYM | EQUITY_INDEX | CME | N | N | only 58 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| NIY | EQUITY_INDEX | CME | N | N | only 59 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| NKD | EQUITY_INDEX | CME | N | N | only 58 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 12/bar < 20 |
| NQ | EQUITY_INDEX | CME | N | N | only 58 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| RTY | EQUITY_INDEX | CME | N | N | only 56 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| SFC | EQUITY_INDEX | SGX | N | N | only 7 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 10/bar < 20 |
| SNK | EQUITY_INDEX | SGX | Y | N | margin $2,475,000 > $10,000; NH trading hours 08:30 ~ 15:30 do not cover window |
| SSG | EQUITY_INDEX | SGX | N | N | only 5 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| TWN | EQUITY_INDEX | SGX | N | N | only 6 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 9/bar < 20 |
| VX | EQUITY_INDEX | CBO | N | N | only 26 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 13/bar < 20 |
| VXM | EQUITY_INDEX | CBO | N | N | only 8 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 4/bar < 20 |
| YM | EQUITY_INDEX | CME | N | N | only 56 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| 6A | FX | CME | Y | Y | — |
| 6B | FX | CME | Y | Y | — |
| 6C | FX | CME | Y | Y | — |
| 6E | FX | CME | Y | Y | — |
| 6J | FX | CME | Y | Y | — |
| 6L | FX | CME | N | N | only 8 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 7/bar < 20 |
| 6M | FX | CME | Y | Y | — |
| 6N | FX | CME | Y | Y | — |
| 6S | FX | CME | Y | Y | — |
| 6Z | FX | CME | N | N | only 22 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 8/bar < 20 |
| E7 | FX | CME | N | N | only 56 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 8/bar < 20 |
| HCUS | FX | HKE | Y | N | margin $12,382 > $10,000; NH trading hours 09:30 ~ 17:30 do not cover window |
| IU | FX | SGX | N | N | only 4 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 6/bar < 20 |
| M6A | FX | CME | N | N | only 54 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 7/bar < 20 |
| M6B | FX | CME | N | N | only 22 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 5/bar < 20 |
| M6E | FX | CME | Y | Y | — |
| MCD | FX | CME | N | N | only 17 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 4/bar < 20 |
| MKU | FX | SGX | N | N | only 13 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| RP | FX | CME | N | N | only 41 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 10/bar < 20 |
| SUC | FX | SGX | N | N | settlement currency not reported by NH product-detail (PnL cannot be converted reliably) |
| HG | INDUSTRIAL_METALS | CME | Y | N | margin $12,650 > $10,000 |
| MHG | INDUSTRIAL_METALS | CME | N | N | only 10 sessions with >= 80% of 15:00-18:00 KST bars (need 60); settlement currency not reported by NH product-detail (PnL cannot be converted reliably); median window volume 3/bar < 20 |
| GF | LIVESTOCK | CME | N | N | only 0 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 0/bar < 20 |
| HE | LIVESTOCK | CME | N | N | only 0 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 0/bar < 20 |
| LE | LIVESTOCK | CME | N | N | only 0 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 0/bar < 20 |
| GC | PRECIOUS_METALS | CME | Y | N | margin $23,337 > $10,000 |
| MGC | PRECIOUS_METALS | CME | Y | Y | — |
| MSI | PRECIOUS_METALS | CME | N | N | only 0 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 1/bar < 20 |
| PA | PRECIOUS_METALS | CME | N | N | median window volume 16/bar < 20 |
| PL | PRECIOUS_METALS | CME | N | N | only 53 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| SI | PRECIOUS_METALS | CME | Y | N | margin $19,830 > $10,000 |
| FBTP | RATES | ERX | N | N | only 42 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| FBTS | RATES | ERX | N | N | only 39 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| FF | RATES | CME | N | N | only 1 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| FGBL | RATES | ERX | Y | Y | — |
| FGBM | RATES | ERX | Y | Y | — |
| FGBS | RATES | ERX | Y | Y | — |
| FGBX | RATES | ERX | Y | Y | — |
| FOAT | RATES | ERX | Y | Y | — |
| SJB | RATES | SGX | N | N | only 11 sessions with >= 80% of 15:00-18:00 KST bars (need 60); median window volume 10/bar < 20 |
| SR1 | RATES | CME | N | N | only 6 sessions with >= 80% of 15:00-18:00 KST bars (need 60) |
| SR3 | RATES | CME | Y | Y | — |
| TN | RATES | CME | Y | Y | — |
| UB | RATES | CME | Y | Y | — |
| ZB | RATES | CME | Y | Y | — |
| ZF | RATES | CME | Y | Y | — |
| ZN | RATES | CME | Y | Y | — |
| ZT | RATES | CME | Y | Y | — |

그 외 379개 상품은 5분봉을 수집하지 않음(유동성 기준 미달·국내·LME·개별주식 선물 등). 사유는 웹사이트 Universe 페이지에 상품별로 표시.

## 4. 상품별 연속 시계열 품질 (Research 후보)

| Code | 기간 | 세션 | 창 양호일 | 창 커버리지(중앙) | 창 거래량/봉 | 사용 월물 | 롤 |
|---|---|---|---|---|---|---|---|
| 6A | 2026-07-01~2026-11-27 | 130 | 64 | 1.00 | 156 | 6AZ26 | 0 |
| 6B | 2026-07-01~2026-11-27 | 129 | 63 | 1.00 | 188 | 6BZ26 | 0 |
| 6C | 2026-07-01~2026-11-27 | 130 | 60 | 1.00 | 123 | 6CZ26 | 0 |
| 6E | 2026-07-01~2026-11-27 | 130 | 65 | 1.00 | 391 | 6EZ26 | 0 |
| 6J | 2026-07-01~2026-11-27 | 130 | 65 | 1.00 | 307 | 6JZ26 | 0 |
| 6L | 2026-09-30~2026-11-27 | 51 | 8 | 0.67 | 7 | 6LZ26 | 0 |
| 6M | 2026-07-01~2026-11-27 | 105 | 61 | 1.00 | 98 | 6MZ26 | 0 |
| 6N | 2026-07-01~2026-11-27 | 126 | 63 | 1.00 | 69 | 6NZ26 | 0 |
| 6S | 2026-07-01~2026-11-27 | 124 | 64 | 1.00 | 68 | 6SZ26 | 0 |
| 6Z | 2026-08-11~2026-11-27 | 84 | 22 | 0.74 | 8 | 6ZZ26 | 0 |
| CL | 2026-07-01~2026-11-27 | 130 | 104 | 1.00 | 131 | CLF27 | 0 |
| DX | 2026-07-01~2026-11-27 | 129 | 60 | 1.00 | 33 | DXZ26 | 0 |
| E7 | 2026-07-06~2026-11-27 | 122 | 56 | 0.96 | 8 | E7Z26 | 0 |
| EMD | 2026-08-25~2026-11-27 | 74 | 16 | 0.72 | 4 | EMDZ26 | 0 |
| ES | 2026-07-01~2026-11-27 | 130 | 61 | 1.00 | 1,016 | ESZ26 | 0 |
| FBTP | 2026-07-01~2026-11-27 | 125 | 42 | 0.67 | 1,524 | FBTPZ26 | 0 |
| FBTS | 2026-08-21~2026-11-27 | 84 | 39 | 1.00 | 1,163 | FBTSZ26 | 0 |
| FDX | 2026-07-03~2026-11-27 | 110 | 55 | 1.00 | 149 | FDXZ26 | 0 |
| FDXM | 2026-07-01~2026-11-27 | 120 | 55 | 1.00 | 151 | FDXMZ26 | 0 |
| FDXS | 2026-07-01~2026-11-27 | 127 | 55 | 0.97 | 110 | FDXSZ26 | 0 |
| FESB | 2026-08-04~2026-11-27 | 76 | 56 | 1.00 | 574 | FESBZ26 | 0 |
| FESX | 2026-07-01~2026-11-27 | 130 | 58 | 1.00 | 1,870 | FESXZ26 | 0 |
| FF | 2026-07-01~2026-11-27 | 130 | 1 | 0.47 | 86 | FFF27, FFZ26 | 1 |
| FGBL | 2026-07-01~2026-11-27 | 128 | 69 | 1.00 | 4,463 | FGBLZ26 | 0 |
| FGBM | 2026-07-09~2026-11-27 | 106 | 68 | 1.00 | 3,872 | FGBMZ26 | 0 |
| FGBS | 2026-08-17~2026-11-27 | 90 | 69 | 1.00 | 3,471 | FGBSZ26 | 0 |
| FGBX | 2026-07-06~2026-11-27 | 118 | 65 | 1.00 | 663 | FGBXZ26 | 0 |
| FMCH | 2026-09-09~2026-11-27 | 70 | 8 | 0.61 | 8 | FMCHZ26 | 0 |
| FMWO | 2026-09-04~2026-11-27 | 72 | 10 | 0.71 | 24 | FMWOZ26 | 0 |
| FOAT | 2026-07-22~2026-11-27 | 97 | 67 | 1.00 | 1,292 | FOATZ26 | 0 |
| FSMI | 2026-07-14~2026-11-27 | 95 | 30 | 0.67 | 146 | FSMIZ26 | 0 |
| FSTB | 2026-09-01~2026-11-27 | 67 | 7 | 0.62 | 29 | FSTBZ26 | 0 |
| FVS | 2026-07-02~2026-11-27 | 124 | 3 | 0.33 | 14 | FVSZ26 | 0 |
| FXXP | 2026-09-07~2026-11-27 | 72 | 56 | 1.00 | 286 | FXXPZ26 | 0 |
| GC | 2026-07-01~2026-11-27 | 130 | 104 | 1.00 | 342 | GCG27, GCZ26 | 1 |
| GF | 2026-07-01~2026-11-27 | 128 | 0 | 0.00 | 0 | GFF27 | 0 |
| HCUS | 2026-07-01~2026-11-27 | 130 | 76 | 1.00 | 117 | HCUSZ26 | 0 |
| HE | 2026-07-01~2026-11-27 | 128 | 0 | 0.00 | 0 | HEG27, HEZ26 | 1 |
| HG | 2026-07-01~2026-11-27 | 130 | 86 | 1.00 | 68 | HGH27, HGZ26 | 1 |
| HO | 2026-07-01~2026-11-27 | 130 | 94 | 0.97 | 27 | HOF27, HOZ26 | 1 |
| HSI | 2026-07-02~2026-11-27 | 126 | 9 | 0.25 | 3 | HSIZ26 | 0 |
| IU | 2026-09-20~2026-11-27 | 30 | 4 | 0.28 | 6 | IUF27, IUZ26 | 1 |
| KW | 2026-07-01~2026-11-27 | 128 | 103 | 0.97 | 13 | KWH27, KWZ26 | 1 |
| LE | 2026-07-01~2026-11-27 | 128 | 0 | 0.00 | 0 | LEG27, LEZ26 | 1 |
| M2K | 2026-07-01~2026-11-27 | 130 | 56 | 1.00 | 56 | M2KZ26 | 0 |
| M6A | 2026-07-06~2026-11-27 | 124 | 54 | 0.86 | 7 | M6AZ26 | 0 |
| M6B | 2026-07-06~2026-11-27 | 123 | 22 | 0.64 | 5 | M6BZ26 | 0 |
| M6E | 2026-07-06~2026-11-27 | 125 | 63 | 1.00 | 30 | M6EZ26 | 0 |
| MCD | 2026-07-06~2026-11-27 | 125 | 17 | 0.64 | 4 | MCDZ26 | 0 |
| MCL | 2026-07-01~2026-11-27 | 130 | 18 | 0.25 | 4 | MCLF27, MCLG27 | 1 |
| MEM | 2026-07-14~2026-11-27 | 78 | 56 | 1.00 | 227 | MEMZ26 | 0 |
| MES | 2026-07-01~2026-11-27 | 130 | 72 | 1.00 | 604 | MESZ26 | 0 |
| MFS | 2026-08-19~2026-11-27 | 75 | 52 | 0.97 | 30 | MFSZ26 | 0 |
| MGC | 2026-07-01~2026-11-27 | 130 | 105 | 1.00 | 643 | MGCG27, MGCZ26 | 1 |
| MHG | 2026-07-01~2026-11-27 | 127 | 10 | 0.44 | 3 | MHGH27 | 0 |
| MKU | 2026-07-01~2026-11-27 | 109 | 13 | 0.11 | 20 | MKUZ26 | 0 |
| MNQ | 2026-07-01~2026-11-27 | 130 | 106 | 1.00 | 2,012 | MNQZ26 | 0 |
| MSI | 2026-07-01~2026-11-27 | 127 | 0 | 0.06 | 1 | MSIF27, MSIH27, MSIK27 | 2 |
| MYM | 2026-07-01~2026-11-27 | 130 | 58 | 1.00 | 105 | MYMZ26 | 0 |
| NG | 2026-07-01~2026-11-27 | 130 | 62 | 0.88 | 21 | NGF27 | 0 |
| NIY | 2026-08-11~2026-11-27 | 90 | 59 | 1.00 | 73 | NIYZ26 | 0 |
| NKD | 2026-07-31~2026-11-27 | 91 | 58 | 1.00 | 12 | NKDZ26 | 0 |
| NQ | 2026-07-01~2026-11-27 | 130 | 58 | 1.00 | 510 | NQZ26 | 0 |
| PA | 2026-07-01~2026-11-27 | 130 | 68 | 0.97 | 16 | PAH27, PAZ26 | 1 |
| PL | 2026-07-01~2026-11-27 | 130 | 53 | 0.76 | 28 | PLF27 | 0 |
| QM | 2026-07-01~2026-11-27 | 77 | 0 | 0.06 | 1 | QMF27, QMG27 | 1 |
| RB | 2026-07-01~2026-11-27 | 130 | 90 | 0.97 | 32 | RBF27, RBZ26 | 1 |
| RP | 2026-07-01~2026-11-27 | 90 | 41 | 0.83 | 10 | RPZ26 | 0 |
| RTY | 2026-07-01~2026-11-27 | 129 | 56 | 1.00 | 108 | RTYZ26 | 0 |
| SFC | 2026-07-03~2026-11-27 | 111 | 7 | 0.22 | 10 | SFCZ26 | 0 |
| SI | 2026-07-01~2026-11-27 | 130 | 82 | 1.00 | 74 | SIH27, SIZ26 | 1 |
| SJB | 2026-07-22~2026-11-27 | 87 | 11 | 0.61 | 10 | SJBZ26 | 0 |
| SNK | 2026-07-01~2026-11-27 | 114 | 60 | 0.94 | 51 | SNKZ26 | 0 |
| SR1 | 2026-07-01~2026-11-27 | 129 | 6 | 0.53 | 34 | SR1X26, SR1Z26 | 1 |
| SR3 | 2026-07-01~2026-11-27 | 130 | 83 | 0.86 | 694 | SR3H27, SR3U26, SR3Z26 | 2 |
| SSG | 2026-07-17~2026-11-27 | 34 | 5 | 0.06 | 180 | SSGZ26 | 0 |
| SUC | 2026-07-01~2026-11-27 | 130 | 107 | 1.00 | 241 | SUCZ26 | 0 |
| TN | 2026-07-08~2026-11-27 | 110 | 77 | 1.00 | 1,045 | TNH27, TNZ26 | 1 |
| TWN | 2026-09-11~2026-11-27 | 35 | 6 | 0.33 | 9 | TWNZ26 | 0 |
| UB | 2026-07-13~2026-11-27 | 112 | 73 | 1.00 | 541 | UBH27, UBZ26 | 1 |
| VX | 2026-07-01~2026-11-27 | 130 | 26 | 0.42 | 13 | VXZ26 | 0 |
| VXM | 2026-09-03~2026-11-27 | 75 | 8 | 0.08 | 4 | VXMZ26 | 0 |
| YM | 2026-07-01~2026-11-27 | 129 | 56 | 1.00 | 95 | YMZ26 | 0 |
| ZB | 2026-07-01~2026-11-27 | 130 | 76 | 1.00 | 576 | ZBH27, ZBZ26 | 1 |
| ZC | 2026-07-01~2026-11-27 | 128 | 104 | 1.00 | 120 | ZCH27, ZCZ26 | 1 |
| ZF | 2026-07-01~2026-11-27 | 128 | 77 | 1.00 | 2,027 | ZFH27, ZFZ26 | 1 |
| ZL | 2026-07-01~2026-11-27 | 128 | 104 | 1.00 | 58 | ZLF27, ZLZ26 | 1 |
| ZM | 2026-07-01~2026-11-27 | 128 | 104 | 1.00 | 47 | ZMF27, ZMZ26 | 1 |
| ZN | 2026-07-01~2026-11-27 | 129 | 78 | 1.00 | 3,042 | ZNH27, ZNZ26 | 1 |
| ZS | 2026-07-01~2026-11-27 | 128 | 103 | 1.00 | 27 | ZSF27 | 0 |
| ZT | 2026-07-01~2026-11-27 | 126 | 72 | 1.00 | 1,292 | ZTH27, ZTZ26 | 1 |
| ZW | 2026-07-01~2026-11-27 | 128 | 104 | 1.00 | 51 | ZWH27, ZWZ26 | 1 |

## 5. 계약별 무결성 검사

검사 계약 206개: 중복 타임스탬프, 5분 격자 이탈, OHLC 모순, 0/음수 가격, 15 MAD 초과 급변. 이상 계약 10개 (대부분 데이터 없음):

- 6ZF27: NO_DATA rows=0 bad_ohlc=None dup=None
- EMDH27: NO_DATA rows=0 bad_ohlc=None dup=None
- FDXSF27: NO_DATA rows=0 bad_ohlc=None dup=None
- FDXSX26: NO_DATA rows=0 bad_ohlc=None dup=None
- FESBH27: NO_DATA rows=0 bad_ohlc=None dup=None
- FMCHH27: NO_DATA rows=0 bad_ohlc=None dup=None
- FMWOH27: NO_DATA rows=0 bad_ohlc=None dup=None
- FSTBH27: NO_DATA rows=0 bad_ohlc=None dup=None
- SSGF27: NO_DATA rows=0 bad_ohlc=None dup=None
- ZFM27: NO_DATA rows=0 bad_ohlc=None dup=None

15 MAD 초과 급변 봉이 있는 계약 159개 (삭제하지 않고 기록): ZTH27(36), SNKZ26(34), 6BZ26(34), MKUZ26(31), 6LZ26(30), 6SZ26(26), ZFH27(24), FDXMZ26(23), DXZ26(22), SUCF27(21), SFCZ26(20), E7Z26(20), FDXZ26(19), 6CZ26(19), SJBZ26(19), 6NZ26(18), M6AZ26(18), FGBXZ26(18), ZMZ26(16), 6JZ26(16)

## 6. DEMO 주문 가능 여부 (읽기 전용 주문가능수량 조회, 주문 없음)

- ZCH27: 매수 82 / 매도 82
- ZLF27: 매수 43 / 매도 43
- ZMF27: 매수 58 / 매도 58
- ZSF27: 매수 39 / 매도 39
- ZWH27: 매수 44 / 매도 44
- CLF27: 매수 11 / 매도 11
- HOF27: 매수 7 / 매도 7
- NGF27: 매수 30 / 매도 30
- RBF27: 매수 11 / 매도 11
- DXZ26: 매수 47 / 매도 47
- ESZ26: 매수 3 / 매도 3
- MESZ26: 매수 34 / 매도 34
- MNQZ26: 매수 21 / 매도 21
- SNKZ26: 매수 6 / 매도 6
- 6AZ26: 매수 51 / 매도 51
- 6BZ26: 매수 53 / 매도 53
- 6CZ26: 매수 112 / 매도 112
- 6EZ26: 매수 47 / 매도 47
- 6JZ26: 매수 32 / 매도 32
- 6MZ26: 매수 82 / 매도 82
- 6NZ26: 매수 75 / 매도 75
- 6SZ26: 매수 25 / 매도 25
- HCUSZ26: 매수 53 / 매도 53
- M6EZ26: 매수 473 / 매도 473
- SUCZ26: 실패 overseas/orderable-quantity HTTP 400 code=7004 
- HGH27: 매수 7 / 매도 7
- GCG27: 매수 4 / 매도 4
- MGCG27: 매수 42 / 매도 42
- SIH27: 매수 5 / 매도 5
- FGBLZ26: 매수 37 / 매도 37
- FGBMZ26: 매수 62 / 매도 62
- FGBSZ26: 매수 81 / 매도 81
- FGBXZ26: 매수 22 / 매도 22
- FOATZ26: 매수 41 / 매도 41
- SR3Z26: 매수 438 / 매도 438
- TNH27: 매수 35 / 매도 35
- UBH27: 매수 17 / 매도 17
- ZBH27: 매수 24 / 매도 24
- ZFH27: 매수 72 / 매도 72
- ZNH27: 매수 48 / 매도 48
- ZTH27: 매수 75 / 매도 75
