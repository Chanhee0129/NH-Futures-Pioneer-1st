"""Cost-aware factors — export generated factors and generation costs to reports/.

  python -m futures_alpha_graph.research.cost_aware_factors.export_factors
Writes B2_VANILLA_FACTORS.json, B3_FINANCE_AWARE_FACTORS.json, B4_COST_AWARE_FACTORS.json, ALL_FACTORS.csv,
FACTOR_GENERATION_COSTS.csv, PROMPTS_USED.md (one full prompt per arm and class, exactly as sent).
"""
from __future__ import annotations

import json

import pandas as pd

from futures_alpha_graph.research.cost_aware_factors import evaluate, prompts, protocol
from futures_alpha_graph.settings import ARTIFACTS, PKG

LLM = ARTIFACTS / "cost_aware_factors" / "llm" / "main"
REP = PKG / "reports" / "cost_aware_factors"
NAMES = {"B2": "B2_VANILLA_FACTORS.json", "B3": "B3_FINANCE_AWARE_FACTORS.json", "B4": "B4_COST_AWARE_FACTORS.json"}


def main():
    cfg = protocol.load(require_frozen=True)
    d = json.loads((LLM / "factors.json").read_text(encoding="utf-8"))
    for arm, fn in NAMES.items():
        facs = [f | {"formula_dsl_executed": prompts.to_dsl(f.get("formula_dsl"))} for f in d["factors"][arm]]
        (REP / fn).write_text(json.dumps({"experiment_group": arm, "model": d["server"], "generated_at": d["generated_at"],
                                          "note": "LLM statements (horizon, persistence, mechanisms) are hypotheses, not measured results",
                                          "factors": facs}, ensure_ascii=False, indent=1), encoding="utf-8")
    rows = []
    for f in evaluate.factor_sets(cfg):
        rows.append({"factor_id": f["factor_id"], "experiment_group": f["experiment_group"], "class": f["g"],
                     "factor_name": f.get("factor_name"), "formula_dsl": f["formula_dsl"], "formula_raw": f.get("formula_raw", f["formula_dsl"]),
                     "declared_direction": f.get("factor_direction"), "declared_horizon": f.get("prediction_horizon_days"),
                     "suggested_holding_days": f.get("suggested_holding_days"), "lookback_days": f.get("lookback_days"),
                     "economic_hypothesis": f.get("economic_hypothesis"), "economic_mechanism": f.get("economic_mechanism"),
                     "expected_signal_persistence": f.get("expected_signal_persistence"), "turnover_rationale": f.get("turnover_rationale"),
                     "transaction_cost_considerations": f.get("transaction_cost_considerations"),
                     "failure_conditions": "; ".join(map(str, f.get("failure_conditions") or [])) if isinstance(f.get("failure_conditions"), list) else f.get("failure_conditions"),
                     "related_research": "; ".join(map(str, f.get("related_research") or [])) if isinstance(f.get("related_research"), list) else f.get("related_research")})
    pd.DataFrame(rows).to_csv(REP / "ALL_FACTORS.csv", index=False, encoding="utf-8")
    led = pd.DataFrame(json.loads((LLM / "ledger.json").read_text(encoding="utf-8")))
    led["model"] = cfg["generation"]["model"]
    led["provider"] = cfg["generation"]["provider"]
    led.to_csv(REP / "FACTOR_GENERATION_COSTS.csv", index=False, encoding="utf-8")
    md = ["# Prompts used (exactly as sent; one per arm for class D batch 1)", "",
          "Generation settings: " + json.dumps({k: cfg["generation"][k] for k in ("model", "temperature", "top_p", "think", "num_ctx", "format")}), ""]
    for arm in ("B2", "B3", "B4"):
        call = json.loads(next(LLM.glob(f"call_*_{arm}_D_0.json")).read_text(encoding="utf-8"))
        md += [f"## {arm}", "", "```text", call["messages"][0]["content"], "", call["messages"][1]["content"], "```", ""]
    (REP / "PROMPTS_USED.md").write_text("\n".join(md), encoding="utf-8")
    print(led.groupby("arm")[["prompt_tokens", "output_tokens", "seconds"]].sum())


if __name__ == "__main__":
    main()
