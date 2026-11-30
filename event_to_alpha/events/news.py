"""Daily news unit: headline selection, duplicate grouping, evidence IDs, lexicon (B2) features.

Evidence ID scheme for Korean trading day t (YYYYMMDD):
  H<n>  headline (GDELT GFG frontpage link text; text_type = headline_only)
  M<n>  US market fact computed from MARKET_PANEL (already public before 08:30 KST)
  O<n>  official release (ALFRED first print / Fed statement) released before 08:30 KST
"""
from __future__ import annotations

import hashlib
import html
import re

import numpy as np
import pandas as pd

from event_to_alpha import config as C

MACRO = re.compile(
    r"\b(?:fed|federal reserve|powell|fomc|rate (?:hike|cut)s?|interest rates?|inflation|cpi|ppi|pce|consumer prices?|"
    r"jobs|payrolls?|unemployment|jobless|labor market|hiring|layoffs?|wages?|gdp|recession|economy|economic|"
    r"treasur\w*|yields?|bond|stocks?|dow|s&p|nasdaq|wall street|dollar|tariffs?|oil|stimulus|markets?|"
    r"earnings|selloff|sell-off|rally|volatility|vix|debt ceiling|shutdown|deficit|banks?|crisis)\b", re.I)
NAV = re.compile(r"^(stock ideas|etf performance|live currency|market data|latest news|watchlist|see the latest|"
                 r"maria bartiromo|ishares|top stories|more news|newsletter)", re.I)

# B2 conventional lexicon (fixed in protocol; transparent word lists, not tuned)
LEX = {  # noqa: E501
    "lex_inflation": r"\b(inflation\w*|cpi|ppi|pce|price (?:increases?|surge|jump)|prices (?:rise|rising|jump|surge|soar)|hot(?:ter)? inflation)\b",
    "growth_pos": r"\b(beats?|strong(?:er)?|surg\w+|jump\w*|record high|boom\w*|growth accelerat\w*|hiring|gains?|rall\w+|rebound\w*|recover\w*)\b",
    "growth_neg": r"\b(recession|slump\w*|plung\w+|weak(?:er|ness)?|layoffs?|job losses|contraction|slowdown|tumbl\w+|sink\w*|crash\w*|fall\w*|drops?)\b",
    "hawk": r"\b(rate hikes?|hike\w*|hawkish|tighten\w*|higher for longer|raise rates)\b",
    "dove": r"\b(rate cuts?|cut rates|dovish|eas(?:e|ing)|pause|pivot|stimulus)\b",
    "risk_off": r"\b(selloff|sell-off|plunge\w*|fear\w*|panic|turmoil|crisis|volatility|vix|safe haven|rout)\b",
}


def norm(s: str) -> str:
    s = s.lower().replace("’", "'").replace("‘", "'")
    s = re.sub(r"[^a-z0-9%$.' ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _jacc(a: set, b: set) -> float:
    return len(a & b) / max(1, len(a | b))


def load_day(kr_date: str, min_macro: int = 5) -> pd.DataFrame | None:
    """Pre-registered primary = GDELT GFG frontpages; fallback = GDELT GKG titles when GFG has < min_macro macro headlines."""
    t = pd.Timestamp(kr_date)
    p = C.DATA / "news" / "gfg" / f"{t:%Y%m%d}.parquet"
    if p.exists():
        d = pd.read_parquet(p)
        if len(select_headlines(d)) >= min_macro:
            return d.assign(news_source="GDELT_GFG_FRONTPAGE")
    q = C.DATA / "news" / "gkg" / f"{t:%Y%m%d}.parquet"
    if q.exists():
        return pd.read_parquet(q)
    return pd.read_parquet(p).assign(news_source="GDELT_GFG_FRONTPAGE") if p.exists() else None


def select_headlines(df: pd.DataFrame, max_n: int = 36) -> pd.DataFrame:
    """Macro-relevant headlines, duplicate groups (normalised text or token Jaccard >= 0.7), ranked by how many
    frontpages show the group, then by prominence (lowest link_perc). Deterministic."""
    d = df.copy()
    d["link_text"] = d.link_text.map(lambda x: html.unescape(html.unescape(str(x))))
    d = d[d.link_text.str.count(" ") >= 4]
    d = d[~d.link_text.str.match(NAV)]
    d = d[d.link_text.str.contains(MACRO)]
    if d.empty:
        return d.assign(duplicate_group=[], evidence_id=[])
    d["norm"] = d.link_text.map(norm)
    d = d.sort_values(["link_perc", "frontpage"]).reset_index(drop=True)
    groups, reps = [], []
    for i, n in enumerate(d.norm):
        toks = set(n.split())
        gid = None
        for g, (rn, rt) in enumerate(reps):
            if n == rn or _jacc(toks, rt) >= 0.7:
                gid = g
                break
        if gid is None:
            gid = len(reps)
            reps.append((n, toks))
        groups.append(gid)
    d["group_idx"] = groups
    g = d.groupby("group_idx").agg(n_frontpages=("frontpage", "nunique"), best_perc=("link_perc", "min")).reset_index()
    d = d.merge(g, on="group_idx")
    rep = d.sort_values(["group_idx", "link_perc"]).drop_duplicates("group_idx")
    rep = rep.sort_values(["n_frontpages", "best_perc"], ascending=[False, True]).head(max_n).reset_index(drop=True)
    rep["evidence_id"] = [f"H{i + 1}" for i in range(len(rep))]
    rep["duplicate_group"] = [hashlib.sha1(n.encode()).hexdigest()[:12] for n in rep.norm]
    rep["n_duplicates"] = rep.group_idx.map(d.groupby("group_idx").size())
    return rep


def lexicon_features(headlines: pd.Series) -> dict:
    txt = [h.lower() for h in headlines]
    cnt = {k: sum(bool(re.search(p, t)) for t in txt) for k, p in LEX.items()}
    n = max(1, len(txt))
    return {"lex_n_econ": len(txt), "lex_inflation": cnt["lex_inflation"] / n,
            "lex_growth_tone": (cnt["growth_pos"] - cnt["growth_neg"]) / n,
            "lex_policy_hawk": (cnt["hawk"] - cnt["dove"]) / n, "lex_risk_off": cnt["risk_off"] / n}


def market_facts(row: pd.Series) -> list[dict]:
    """M-evidence from the aligned US panel row (one per Korean day)."""
    f = []
    def add(text, var, val):
        f.append({"evidence_id": f"M{len(f) + 1}", "text": text, "variable": var, "value": val})
    if pd.notna(row.get("us_spx_ret")):
        add(f"S&P 500 moved {100 * row.us_spx_ret:+.2f}% over the latest US session(s) (closes {pd.Timestamp(row.spx_base_date):%Y-%m-%d} to {pd.Timestamp(row.spx_last_date):%Y-%m-%d}).", "us_spx_ret", round(100 * row.us_spx_ret, 2))
    if pd.notna(row.get("us_ndx_ret")):
        add(f"Nasdaq-100 moved {100 * row.us_ndx_ret:+.2f}%.", "us_ndx_ret", round(100 * row.us_ndx_ret, 2))
    if pd.notna(row.get("us_dy2_bp")):
        add(f"US 2-year Treasury yield changed {row.us_dy2_bp:+.0f} bp to {row.y2_last:.2f}%.", "us_dy2_bp", round(row.us_dy2_bp, 0))
    if pd.notna(row.get("us_dy10_bp")):
        add(f"US 10-year Treasury yield changed {row.us_dy10_bp:+.0f} bp to {row.y10_last:.2f}%.", "us_dy10_bp", round(row.us_dy10_bp, 0))
    if pd.notna(row.get("us_dvix")):
        add(f"VIX changed {row.us_dvix:+.1f} points to {row.vix_last:.1f}.", "us_dvix", round(row.us_dvix, 1))
    if pd.notna(row.get("us_dx_ret")):
        add(f"US dollar index futures moved {100 * row.us_dx_ret:+.2f}%.", "us_dx_ret", round(100 * row.us_dx_ret, 2))
    return f


def official_facts(ev: pd.DataFrame) -> list[dict]:
    out = []
    for _, e in ev.iterrows():
        if e.event_type in ("FOMC_STATEMENT", "FOMC_MINUTES"):
            txt = f"{e.event_type.replace('_', ' ').title()} released {e.release_date} {e.release_time_et} ET (content not parsed)."
        elif e.event_type == "FED_OTHER_POLICY_RELEASE":
            txt = f"Federal Reserve release {e.release_date} {e.release_time_et} ET: {str(e.get('title', '')).replace('Federal Reserve Board - ', '')}."
        else:
            txt = (f"{e.event_type} for {e.obs_period} released {e.release_date} {e.release_time_et} ET: first print "
                   f"{e.value:+.2f} {e.unit} vs previous {e.prev_value_same_vintage:+.2f} (change {e.change_vs_prev:+.2f}; no consensus available).")
            if e.event_type == "JOBLESS_CLAIMS":
                txt = (f"Initial jobless claims (week of {e.obs_period}) released {e.release_date}: {e.value:,.0f} vs previous "
                       f"{e.prev_value_same_vintage:,.0f} (no consensus available).")
        out.append({"evidence_id": f"O{len(out) + 1}", "text": txt, "official_event_id": e.official_event_id,
                    "event_type": e.event_type, "source_url": e.source_url})
    return out
