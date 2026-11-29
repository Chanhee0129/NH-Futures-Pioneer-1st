# PAPER ACCESS — legal routes to the core paper's full text (Phase 2, item 9)

Checked 2026-11-29 through the public Crossref and OpenAlex APIs only. No login, no paywall workaround and no
personal data sent. SSRN refuses automated fetches (HTTP 403) and was not retried.

## The two versions (they have different titles)
| Version | Identifier | Title | Status |
|---|---|---|---|
| Published | DOI 10.1016/j.pacfin.2026.103417 (PII S0927538X26003641), Pacific-Basin Finance Journal 101, art. 103417 (Jan 2027 issue, online 2026-10-30) | "When NAV is marked after the ETF closes: Futures composition and closing gaps" | Subscription (Crossref lists only Elsevier TDM licences; OpenAlex journal copy is_oa = false) |
| Working paper | DOI 10.2139/ssrn.7263138 (SSRN 7263138, posted 2026-08-14) | "Disclosed Futures Exposure and Asynchronous Closing Valuation: Evidence from Korean Daily-Reset ETFs" | OpenAlex: green OA, submitted version; oa_url = the SSRN page |
Authors of both: Hyoung-Goo Kang (Hanyang), Donghyun Kim (Chung-Ang), Han Sun (Hanyang). OpenAlex lists no other
repository copy (no arXiv, Zenodo or homepage preprint was found).

## Legal routes, and what each needs from you
| # | Route | What you need | Notes |
|---|---|---|---|
| 1 | **SSRN download** — open `https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7263138` in a normal browser and click Download | Possibly a free SSRN account (email + accepting SSRN's terms) | Free. This is the **submitted** version; the published version may differ. Recommended first step. |
| 2 | ScienceDirect through a university library | Current affiliation with an institution subscribing to Pacific-Basin Finance Journal (campus network / VPN / proxy) | Gives the published version of record. |
| 3 | Interlibrary loan / document delivery | Library membership | May cost a fee or take a few days. |
| 4 | Ask an author for a copy | You send the request yourself | Elsevier's author-sharing policy allows scholarly sharing. Nothing was sent on your behalf. |
| 5 | ScienceDirect pay-per-view | A purchase — your decision | Not done (purchases are out of scope without approval). |

## What changes once the PDF is available
Put it under `etf_flow_lab/data/private/` (git-ignored; copyrighted full texts are never committed). Then R0 can be
aligned with the authors' exact sample, variable definitions and fixed effects. Until then
PAPER_REPLICATION_REPORT.md is a replication of the **abstract's** claims only.
