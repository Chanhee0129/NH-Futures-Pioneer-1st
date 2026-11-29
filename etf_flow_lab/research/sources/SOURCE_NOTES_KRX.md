# Source notes — KRX rules, calendar, data access (collected 2026-11-29)

Labels: OFFICIAL = KRX/FSC/FSS page; 2ND = broker/news/third party; UNVERIFIED = not confirmed.

## Single-stock futures (주식선물)
- Regular session 08:45–15:45; last trading day 08:45–15:20 (OFFICIAL, global.krx.co.kr GLB0201040401).
- Opening auction 08:30–08:45, continuous 08:45–15:35, closing auction 15:35–15:45 (price set at 15:45); last
  trading day: continuous to 15:20, no closing auction (KRX-authored 2025 rule briefing, hosted by Hanwha; stated
  for ETF/sector futures "same as current"; applied to stock futures = UNVERIFIED inference).
- Multiplier 10 shares (OFFICIAL). Contract months: 2 non-quarterly + 4 quarterly (OFFICIAL; since 2024-04-22).
- Tick by futures price (OFFICIAL): <2,000:1; <5,000:5; <20,000:10; <50,000:50; <200,000:100; <500,000:500;
  ≥500,000:1,000.
- Last trading day = 2nd Thursday (moved earlier if holiday); final settlement next day; cash settlement (2ND);
  final settlement price = underlying close on LTD (2ND, UNVERIFIED vs current KRX rule text).
- Price limits ±10/20/30% staged; real-time limit 3% (KOSPI200 constituents) since 2024-04-22 (2ND).
- Stock futures are NOT in the KRX night session (OFFICIAL, Night Session Guide Apr 2025).

## Equity market
- Regular 09:00–15:30, closing auction 15:20–15:30; 시간외종가 15:40–16:00 (2ND).
- KRX after-market 16:00–20:00 from 2026-09-14 (2ND); ETFs reportedly excluded (conflicting sources, UNVERIFIED).
- iNAV every 10 s in regular session (2ND). Daily NAV published after close; exact time sources disagree.

## Calendar 2026 non-trading weekdays (2ND kospi24; Jun 3 / Jul 17 confirmed via Asiae citing KRX)
Jan 1; Feb 16–18; Mar 2; May 1; May 5; May 25; Jun 3; Jul 17; Aug 17; Sep 24–25; Oct 5; Oct 9; Dec 25; Dec 31.
Stock futures LTD 2026 (2nd Thursday, holiday-checked): Jan 8, Feb 12, Mar 12, Apr 9, May 14, Jun 11, Jul 9,
Aug 13, Sep 10, Oct 8, Nov 12, Dec 10. 2027: Jan 14, Feb 11, Mar 11, Apr 8, May 12 (inferred), Jun 10.
Cross-check: NH master file lists the Samsung/SK hynix Dec-2026 contract expiry as 20261210, Jan 20270114,
Feb 20270211, Mar 20270311, Jun 20270610, Sep 20270909 (NH stk_fut_opt.mst, downloaded 2026-11-29).

## Data access
- data.krx.co.kr: login mandatory since 2025-12-27 (lookups free); terms Art.10② prohibit unauthorized
  automated collection; Art.12② no redistribution. → **not used for automated collection in this project.**
- KRX Open API: issued key required (1 year, 10,000 calls/day, non-commercial, per-service approval). No key →
  not used.
- data.go.kr ETF price API: serviceKey required, D+1, Nuri Type 4. No key → not used.
- OpenDART: crtfc_key required. No key in this project → not used. ETF prospectuses are posted on DART and
  dis.kofia.or.kr (per Samsung KODEX prospectus).
- dis.kofia.or.kr: maintenance notice on 2026-11-27; SEIBro: no official API found.

## Fees
- NH선물 stock futures commission: not publicly listed (UNVERIFIED). NH API page lists KOSPI200 futures 0.00145%.
- Related-agency (exchange) fee for stock futures 0.0015697% of value (2ND, Mirae page; garbled).
- Comparison: KIS online stock futures 0.0057%; Next Securities 0.0147%.
