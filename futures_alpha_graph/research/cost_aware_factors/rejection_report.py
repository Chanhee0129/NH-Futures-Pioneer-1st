"""Cost-aware factors — FACTOR_REJECTION_REPORT.md from FACTOR_VALIDATION_RESULTS.csv (every failed factor listed).

  python -m futures_alpha_graph.research.cost_aware_factors.rejection_report
"""
from __future__ import annotations

import pandas as pd

from futures_alpha_graph.settings import PKG

REP = PKG / "reports" / "cost_aware_factors"
CLS = {"A": "equity index", "B": "KTB", "C": "FX", "D": "single stock"}


def main():
    v = pd.read_csv(REP / "FACTOR_VALIDATION_RESULTS.csv")
    a = pd.read_csv(REP / "ALL_FACTORS.csv").set_index("factor_id")
    out = ["# FACTOR_REJECTION_REPORT: validation V1–V6 of every factor (caf-1.0)", "",
           "Rules: see RESEARCH_METHOD.md §5 (pre-registered). Failed factors were **never** replaced, and no arm got extra generations. "
           "The only edit applied to LLM output is the pre-registered placeholder conversion `X` → `\"X\"`.", "",
           "## 1. Counts", "", "| Group | Factors | Valid | V1 syntax | V2 units / fields | V3 look-ahead | V4 duplicate | V6 coverage |", "|---|---|---|---|---|---|---|---|"]
    for g, d in v.groupby("experiment_group"):
        fs = d.fail_stage.fillna("VALID")
        out.append(f"| {g} | {len(d)} | {int(d.valid.sum())} ({d.valid.mean():.0%}) | {int((fs == 'V1').sum())} | {int((fs == 'V2').sum())} | "
                   f"{int((fs == 'V3').sum())} | {int((fs == 'V4').sum())} | {int((fs == 'V6').sum())} |")
    out += ["", "Counts by the first failing stage. V3 (prefix truncation) failed for no factor: the grammar cannot express negative lags.", "",
            "## 2. LLM factors by arm and asset class (valid / 10)", "", "| Arm | Equity index | KTB | FX | Single stock |", "|---|---|---|---|---|"]
    llm = v[v.experiment_group.isin(["B2", "B3", "B4"])]
    for g, d in llm.groupby("experiment_group"):
        out.append(f"| {g} | " + " | ".join(str(int(d[d['class'] == c].valid.sum())) for c in "ABCD") + " |")
    dup = llm[llm.V4 == "FAIL"]
    out += ["", "## 3. What went wrong (LLM arms)", "",
            f"- **Exact repeats ({len(dup)} factors, {int((llm.fail_stage == 'V4').sum())} with no earlier failure):** in the second call of a class the model often returned the first call's formulas again, although it "
            "was shown them under 'ALREADY PROPOSED'. The same rule was applied to every arm.",
            f"- **Unit errors ({int((llm.fail_stage == 'V2').sum())}):** most often a percent rate added to a price level, an index level or the dollar index "
            "(e.g. `us10y - ktb10y + usdkrw - us3m`), or the annualised premium (a ratio per day) mixed with percent rates. B3 and B4, whose prompts "
            "describe macro mechanisms, combined many more macro series in one sum and failed V2 much more often than B2.",
            f"- **Variables that do not exist ({int((llm.fail_stage == 'V1').sum())}):** `net_buying_foreign()` (investor flows; not available), `ktb30y()`, "
            "nested accessors such as `vol(kospi(X))` or `cumret(kospi(X), 20)`.",
            f"- **No coverage ({int((llm.fail_stage == 'V6').sum())}):** `term()` needs a traded second contract, which most index and KTB series lack; "
            "`yld()` exists only for KTB futures but was used for single stocks.", "",
            "## 4. Every failed factor", "", "| Factor | Class | Stage | Reason | Formula (as executed) |", "|---|---|---|---|---|"]
    for r in v[~v.valid.astype(bool)].itertuples():
        reason = {"V1": r.V1_reason, "V2": r.V2_reason, "V4": f"duplicate of {r.V4_duplicate_of}",
                  "V6": f"coverage {r.coverage_share}, median instruments/day {r.median_instruments_per_day}"}.get(r.fail_stage, "")
        out.append(f"| {r.factor_id} | {CLS.get(r[3], r[3])} | {r.fail_stage} | {str(reason).replace('|', '/')} | `{str(r.formula_dsl).replace('|', '/')}` |")
    warn = v[v.V4_redundant_warning.astype(str) == "True"]
    out += ["", f"## 5. Warnings (kept, not failed)", "", f"- |Spearman| ≥ 0.95 with an earlier factor of the same arm and class: {len(warn)} factors "
            f"({', '.join(warn.factor_id.head(30))}).",
            f"- Percent/ratio mixes (PCT_RATIO_MIX): {int(v.V2_warnings.fillna('').str.contains('PCT').sum())}.",
            "- Strict V2 caveat: `spot(X) - kospi(X)` is flagged even for KOSPI200 itself, where both are the same index. This affects no LLM factor."]
    (REP / "FACTOR_REJECTION_REPORT.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    print("written", len(v[~v.valid.astype(bool)]))


if __name__ == "__main__":
    main()
