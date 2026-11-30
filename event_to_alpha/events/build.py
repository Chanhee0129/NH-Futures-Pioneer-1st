"""Build EVENT_DATASET: one structured record per Korean trading day with news, plus per-headline NEWS rows.

python -m event_to_alpha.events.build [--no-llm]
Outputs (data_local, git-ignored): EVENT_DATASET.parquet / events.jsonl / NEWS_ITEMS.parquet / day_features.parquet
Outputs (committed, no headline text): outputs/NEWS_COVERAGE.csv
"""
from __future__ import annotations

import json
import sys

import pandas as pd

from event_to_alpha import config as C
from event_to_alpha.events import llm, news
from event_to_alpha.graph import cross_market as G

MIN_HEADLINES = 5


def official_by_day() -> pd.DataFrame:
    p = C.DATA / "official_events.parquet"
    return pd.read_parquet(p) if p.exists() else pd.DataFrame(columns=["kr_date"])


def us_rows() -> pd.DataFrame:
    return pd.read_parquet(C.DATA / "us_aligned.parquet")


def news_days() -> list[str]:
    plan = json.loads((C.CONFIGS / "news_day_samples.json").read_text(encoding="utf-8"))
    days = sorted(set(plan["pilot30"]) | set(plan["sample240"]) | set(plan.get("sample120", [])))
    return [d for d in days if (C.DATA / "news" / "gfg" / f"{pd.Timestamp(d):%Y%m%d}.parquet").exists()
            or (C.DATA / "news" / "gkg" / f"{pd.Timestamp(d):%Y%m%d}.parquet").exists()]


def build(use_llm: bool = True, only: list[str] | None = None) -> dict:
    off = official_by_day()
    us = us_rows()
    plan = json.loads((C.CONFIGS / "news_day_samples.json").read_text(encoding="utf-8"))
    log = {}
    for line in (C.DATA / "news" / "gfg_log.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        log[r["kr_date"]] = r
    records, items, feats, cov = [], [], [], []
    days = only or news_days()
    for d in sorted(set(plan["pilot30"]) | set(plan["sample240"])):
        lg = log.get(d)
        cov.append({"kr_date": d, "in_pilot30": d in plan["pilot30"], "in_sample240": d in plan["sample240"],
                    "status": lg["status"] if lg else "NOT_COLLECTED", "snapshot_utc": lg.get("snapshot") if lg else None,
                    "available_at_utc": lg.get("last_modified") if lg else None, "frontpages": lg.get("frontpages") if lg else None,
                    "headlines_all": lg.get("headlines") if lg else None})
    for i, d in enumerate(days):
        raw = news.load_day(d)
        if raw is None:
            continue
        sel = news.select_headlines(raw)
        src = str(raw.news_source.iloc[0]) if "news_source" in raw and len(raw) else "GDELT_GFG_FRONTPAGE"
        t = pd.Timestamp(d)
        urow = us.loc[t] if t in us.index else pd.Series(dtype=float)
        mf = news.market_facts(urow)
        oe = off[pd.to_datetime(off.kr_date) == t] if len(off) else off
        of = news.official_facts(oe) if len(oe) else []
        hl = [{"evidence_id": r.evidence_id, "text": r.link_text} for r in sel.itertuples()]
        evidence = hl + mf + of
        for r in sel.itertuples():
            items.append({"kr_date": d, "evidence_id": r.evidence_id, "article_id": f"{t:%Y%m%d}-{r.evidence_id}",
                          "headline": r.link_text, "available_text": r.link_text, "text_type": "headline_only",
                          "source": r.frontpage, "source_url": r.to_url, "published_at": None,
                          "first_seen_at": str(r.first_seen_at), "available_at": str(r.available_at), "market_date": d,
                          "language": "en", "news_source": src, "duplicate_group": r.duplicate_group, "n_frontpages": int(r.n_frontpages),
                          "n_duplicates": int(r.n_duplicates), "link_perc": float(r.link_perc)})
        lex = news.lexicon_features(sel.link_text) if len(sel) else news.lexicon_features(pd.Series([], dtype=str))
        status = "OK" if len(sel) >= MIN_HEADLINES else "INSUFFICIENT_HEADLINES"
        rec = None
        if use_llm and status == "OK":
            rec = llm.extract(d, evidence)
        out = rec["output"] if rec else None
        lf = llm.features(out)
        shocks = [s for s in (out or {}).get("shocks", []) if s.get("evidence_ids")]
        active = sorted({s["shock_type"] for s in shocks if s.get("direction") in ("UP", "DOWN", "MIXED")})
        cands = G.candidates_for_shocks(active)
        event = {
            "event_id": f"E2A-{t:%Y%m%d}", "kr_date": d, "event_type": "+".join(active) if active else "NO_ACTIVE_SHOCK",
            "observed_facts": (out or {}).get("observed_facts", []), "primary_shock": (out or {}).get("primary_shock", "UNKNOWN"),
            "secondary_shocks": [s["shock_type"] for s in shocks if s["shock_type"] != (out or {}).get("primary_shock")],
            "shocks": shocks, "economic_mechanisms": sorted({s.get("mechanism") for s in shocks if s.get("mechanism")}),
            "supporting_evidence": sorted({i for s in shocks for i in s["evidence_ids"]}),
            "contradicting_evidence": (out or {}).get("contradicting_evidence", []),
            "affected_asset_candidates": cands, "candidate_source": "Cross-Market Graph paths (Python), not LLM",
            "conditional_hypotheses": G.conditional_hypotheses(shocks),
            "alternative_explanations": (out or {}).get("alternative_explanations", []),
            "invalidation_conditions": (out or {}).get("invalidation_conditions", []),
            "missing_information": (out or {}).get("missing_information", []) + ["market consensus (not available)"],
            "uncertainty": (out or {}).get("uncertainty", "HIGH"), "risk_sentiment": (out or {}).get("risk_sentiment"),
            "analysis_status": (out or {}).get("analysis_status", status if not use_llm else "NOT_RUN") if status == "OK" else status,
            "n_headlines": len(sel), "news_source": src, "official_event_ids": [o["official_event_id"] for o in of],
            "evidence": evidence, "validation": rec["validation"] if rec else None,
            "model_version": C.OLLAMA_MODEL if rec else None, "prompt_version": C.LLM_PROMPT_VERSION,
            "available_at": str(sel.available_at.max()) if len(sel) else None,
        }
        records.append(event)
        feats.append({"date": t, "news_ok": float(status == "OK"), "news_source": src, **lex, **lf})
        print(i + 1, len(days), d, len(sel), event["event_type"], event["analysis_status"], flush=True)
    ev = pd.DataFrame(records)
    with (C.DATA / "events.jsonl").open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    flat = ev.copy()
    for c in flat.columns:
        if flat[c].map(lambda x: isinstance(x, (list, dict))).any():
            flat[c] = flat[c].map(lambda x: json.dumps(x, ensure_ascii=False, default=str))
    flat.to_parquet(C.DATA / "EVENT_DATASET.parquet", index=False)
    pd.DataFrame(items).to_parquet(C.DATA / "NEWS_ITEMS.parquet", index=False)
    pd.DataFrame(feats).to_parquet(C.DATA / "day_features.parquet", index=False)
    cv = pd.DataFrame(cov)
    sel_n = {r["kr_date"]: r["n_headlines"] for r in records}
    cv["macro_headlines_selected"] = cv.kr_date.map(sel_n)
    cv["usable_for_llm"] = cv.macro_headlines_selected.fillna(0) >= MIN_HEADLINES
    cv.to_csv(C.OUT / "NEWS_COVERAGE.csv", index=False)
    return {"days": len(records), "news_items": len(items), "llm_ok": int(sum(r["analysis_status"] == "OK" for r in records))}


if __name__ == "__main__":
    print(build(use_llm="--no-llm" not in sys.argv))
