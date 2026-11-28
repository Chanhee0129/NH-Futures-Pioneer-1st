"""Freeze the revised research design before any forward evaluation.

  python -m futures_alpha_graph.research.design_freeze        # writes configs/frozen_design.json (refuses to overwrite)

Evaluation protocol (user decision relayed 2026-11-29):
  * Original design: the v1 relation-book run opened the holdout 2026-10-23..2026-11-27 once (5 frozen strategies).
    That run is reported as the one-time holdout of the original design.
  * Revised design (validator fixes, paper track, amended arms) has been looked at on the same holdout, so its
    holdout numbers are NOT independent. It is frozen here and evaluated only on NEW read-only NH data from
    FORWARD_START onward, labelled "forward test".
"""
from __future__ import annotations

import hashlib
import json

from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, now_kst_iso, read_json, write_json

FORWARD_START = "2026-11-30"
OUT = CONFIGS / "frozen_design.json"


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def build() -> dict:
    cfg = read_json(CONFIGS / "research.json")
    ctx = read_json(ARTIFACTS / "graph" / "context.json")
    reg = read_json(ARTIFACTS / "factors" / "registry.json", [])
    strategies = read_json(ARTIFACTS / "backtest" / "strategies.json", [])
    paper = read_json(ARTIFACTS / "paper" / "paper_daily_oo.json", {})
    paper_i = read_json(ARTIFACTS / "paper" / "paper_intraday.json", {})
    split = read_json(ARTIFACTS / "universe" / "universe_split.json", {})
    relation_book = [{"factor_id": f["factor_id"], "group": f["group"], "expr": f.get("factor_calculation"),
                      "kind": f.get("kind"), "neighbours": f.get("neighbours"),
                      "network_weights_train": ((f.get("static") or {}).get("parsed_info") or {}).get(
                          "network_weights_train"), "target": f["target"], "state": f["state"],
                      "selected_config": f.get("selected_config")} for f in reg]
    paper_book = {name: [{"factor_id": r["factor_id"], "arm": r["arm"], "expr": r.get("expr"), "state": r["state"]}
                         for r in book.get("factors", [])] for name, book in (("daily", paper), ("intraday", paper_i))}
    paper_multi = {name: {arm: {"factors": m.get("factors"), "static_polarity": m.get("static_polarity")}
                          for arm, m in book.get("multi", {}).items()}
                   for name, book in (("daily", paper), ("intraday", paper_i))}
    design = {
        "frozen_at": now_kst_iso(), "forward_start": FORWARD_START,
        "protocol": __doc__.strip(),
        "dataset": {"source": "NH DEMO REST chart-minute 5-minute bars (read-only)", "history_start": "2026-07-01",
                    "dev_end": ctx["split"]["oos"]["last"], "representatives": ctx["rep_codes"],
                    "second_month": ctx["m2_codes"], "roll_rule": "previous-day volume, 2-day hysteresis, ratio "
                                                                    "back-adjusted features, no returns across rolls"},
        "universe_rules": split.get("summary", {}),
        "research_config": cfg, "research_config_sha256": _sha(cfg),
        "relation_book": {"factors": relation_book, "frozen_strategies": strategies,
                          "selection_rule": cfg["selection_metric"]},
        "paper_book": {"factors": paper_book, "multi": paper_multi,
                       "rules": "all valid factors per arm; static polarity from the 2026-07-02..09-14 training "
                                "split; dynamic polarity from realised returns only"},
        "llm": "no LLM call at forward-test or trading time; all factor text is cached in artifacts",
    }
    design["design_sha256"] = _sha({k: v for k, v in design.items() if k != "frozen_at"})
    return design


def main():
    if OUT.exists():
        cur = read_json(OUT)
        print(f"already frozen at {cur['frozen_at']} sha {cur['design_sha256'][:16]} — not overwritten")
        return
    d = build()
    write_json(OUT, d)
    print(f"frozen {d['design_sha256'][:16]} forward test from {FORWARD_START}; "
          f"{len(d['relation_book']['frozen_strategies'])} relation-book strategies")


if __name__ == "__main__":
    main()
