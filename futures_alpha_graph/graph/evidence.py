"""Evidence registry: what we actually read, and how each source is used.

`use` separates (a) methods taken directly from a paper, (b) standard financial-engineering methods, (c) this
project's own proposals. Nothing here claims a paper's result we did not read.
"""
from futures_alpha_graph.settings import PKG, read_json

LIT = PKG / "research" / "literature"

PAPERS = [
    {"id": "P01", "title": "Large Language Models and Futures Price Factors in China", "doi": "10.1002/fut.70061",
     "url": "https://arxiv.org/html/2509.23609v1", "access": "FULL_TEXT (arXiv v1 HTML); Wiley DOI page FAILED (403)",
     "notes_file": "research/literature/paper01_llm_futures_factors.md",
     "used_for": ["LLM generates factors from column schema + domain role only (no data shown)",
                  "factor code validation and dropping of failing factors",
                  "IS/OOS split after the model's training cutoff", "comparison against conventional factors"],
     "summary": "GPT-4 was given only column names/meanings of Chinese daily futures data and asked for original "
                "factors as code; 40 usable factors kept after manual look-ahead fixes; evaluated by decile "
                "long-short portfolios, IC/IR and IPCA alpha. Daily frequency, not intraday."},
    {"id": "P02", "title": "Commodity Network and Predictable Returns", "doi": "10.1002/fut.22420",
     "url": "https://doi.org/10.1002/fut.22420", "access": "ABSTRACT_ONLY (Wiley 403)",
     "notes_file": "research/literature/papers02_06.md",
     "used_for": ["idea of directional cross-commodity networks and network momentum (abstract level only)"],
     "summary": "Abstract: 32 commodities, dynamic directional networks, a network-momentum predictor consistent with "
                "overreaction. Construction details were NOT read; our network-momentum factor is our own design."},
    {"id": "P03", "title": "An Innovative High-Frequency Statistical Arbitrage in Chinese Futures Market",
     "doi": "10.1016/j.jik.2023.100429", "url": "https://doi.org/10.1016/j.jik.2023.100429",
     "access": "FULL_TEXT (elsevier.es mirror); ScienceDirect 403", "notes_file": "research/literature/papers02_06.md",
     "used_for": ["all-pairs screening with ADF + Engle-Granger on 5-minute bars", "dynamic hedge ratio",
                  "z-score entry/exit for spreads", "half-life"],
     "summary": "47 Chinese commodity index series, 5-minute bars; ADF + EG cointegration + Hurst<0.5 filter; Kalman "
                "hedge ratio; enter |z|>2, exit z=0. Costs not quantified; reported Sharpe implausible."},
    {"id": "P04", "title": "AlphaAgent (KDD 2025)", "doi": "10.1145/3711896.3736838",
     "url": "https://arxiv.org/html/2502.16789v2", "access": "FULL_TEXT (arXiv v2 HTML); ACM 403",
     "notes_file": "research/literature/papers02_06.md",
     "used_for": ["AST-based originality (largest common subtree vs existing factors)",
                  "hypothesis-formula alignment check", "complexity control (length, parameters, raw features)"],
     "summary": "Factors as ASTs; regularisers for originality, hypothesis alignment and complexity; idea->factor->"
                "eval agent loop on equities (daily)."},
    {"id": "P05", "title": "Intraday Predictability in Commodity Futures", "doi": "10.1016/j.jbankfin.2026.107834",
     "url": "https://doi.org/10.1016/j.jbankfin.2026.107834", "access": "ABSTRACT_ONLY (ScienceDirect 403)",
     "notes_file": "research/literature/papers02_06.md",
     "used_for": ["cross-commodity lagged returns as predictors; Lasso / Elastic Net comparison (abstract level)"],
     "summary": "Abstract: 36 contracts, 1-minute data 2018-2024, lagged returns of all contracts as predictors, "
                "Lasso/EN beat ML models, predictability strongest at 1 minute and decays fast. Details NOT read."},
    {"id": "P06", "title": "The Deflated Sharpe Ratio", "doi": "10.3905/jpm.2014.40.5.094",
     "url": "https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf",
     "access": "FULL_TEXT (author PDF); DOI page login / SSRN 403", "notes_file": "research/literature/papers02_06.md",
     "used_for": ["expected maximum Sharpe under N trials", "DSR = PSR at SR0", "effective number of trials"],
     "summary": "DSR corrects Sharpe for selection over many trials and non-normal returns; worked example "
                "reproduced (SR0=0.1132, DSR=0.9004)."},
]
DOCS = [
    {"id": "D01", "title": "NHFutures Rest-Api-SDK docs/API.md", "url":
     "https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md", "access": "FULL_TEXT (raw GitHub, 1,025 lines)",
     "used_for": ["endpoint request fields, pagination (nxt_key), product/market-operation queries"]},
    {"id": "D02", "title": "NH symbol master files (apidev.futures.co.kr/guide/master)", "url":
     "https://apidev.futures.co.kr/guide/master/cme_fut.mst.gz", "access": "DOWNLOADED 2026-11-29",
     "used_for": ["listed contracts, expiries, tick size/value, front-month flags"]},
    {"id": "D03", "title": "NH REST product-detail / market-operations (DEMO)", "url": "apidemo.futures.co.kr",
     "access": "LIVE READ-ONLY CALLS 2026-11-29", "used_for": ["contract unit, tick value, margin, trading hours"]},
]


def all_evidence() -> list[dict]:
    out = []
    for p in PAPERS:
        out.append({**p, "kind": "PAPER"})
    for d in DOCS:
        out.append({**d, "kind": "OFFICIAL_DOC"})
    acc = read_json(LIT / "papers02_06_access.json", [])
    by = {a["paper_id"]: a for a in acc}
    for e in out:
        if e["id"] in by:
            e["urls_tried"] = by[e["id"]].get("urls_tried")
            e["full_text_read"] = by[e["id"]].get("full_text_read")
    for e in out:
        if e["id"] == "P01":
            e["full_text_read"] = True
            e["urls_tried"] = [{"url": "https://arxiv.org/html/2509.23609v1", "status": "FULL_TEXT"},
                               {"url": "https://arxiv.org/abs/2509.23609", "status": "ABSTRACT_ONLY"},
                               {"url": "https://doi.org/10.1002/fut.70061", "status": "FAILED"}]
    return out


def prompt_digest() -> str:
    lines = []
    for p in PAPERS:
        lines.append(f"[{p['id']}] {p['title']} — access: {p['access']}. {p['summary']}")
    for d in DOCS:
        lines.append(f"[{d['id']}] {d['title']} — {', '.join(d['used_for'])}")
    return "\n".join(lines)
