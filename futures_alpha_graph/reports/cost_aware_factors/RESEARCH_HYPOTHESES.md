# RESEARCH_HYPOTHESES: cost-aware LLM factor discovery for Korean futures (caf-1.0)

Pre-registered in `configs/cost_aware_factors.json` (SHA-256 in `configs/cost_aware_factors.sha256`), committed in `f8acca5` **before** the main LLM generation. All hypotheses are tests; none is assumed to come out positive.

| ID | Hypothesis | Comparison | Primary metric (pre-registered) | Test |
|---|---|---|---|---|
| H1 | Financial knowledge makes the LLM produce better-founded, better-suited factors | B3 Finance-aware vs B2 Vanilla | Gross Sharpe (E4 timing, no cost, P0 daily policy), intention-to-treat (ITT: an invalid factor counts as 0). Secondary: validity rate, direction agreement, \|rank IC\| | One-sided permutation test of the median difference, labels permuted within asset class, 10,000 permutations, α = 0.05 |
| **H2 (primary)** | Adding cost information makes the LLM produce factors that do better **after** costs | B4 Cost-aware vs B3 | Net Sharpe (E4, C3 = commission + 1 tick, P0), ITT. Co-primary: lower turnover, higher break-even cost (valid factors). Secondary: P2 policy, valid-only | Same permutation test |
| H3 | Asset-class-specific factors beat one generic formula applied to every product | Class-specific (B3+B4, B0 class factors) vs Paper-40 (B1) on the same class | Net Sharpe (E4, C3, P2 buffer policy), valid factors | Permutation test, overall and by class |
| H4 | In high-cost single-stock futures, persistent signals beat short-lived ones after costs | Single-stock factors | Spearman(signal lag-1 autocorrelation, net Sharpe); P1_20 / P2 / P3 vs P0 on the same factor | Spearman test; paired one-sided Wilcoxon |
| H5 | Economically motivated factors are more stable across periods than random formulas | B0, B2–B4 vs R0 random control | Share of factors whose test-fold net Sharpe has the same sign in ≥ 3 of 4 folds | One-sided Fisher exact test |

**Why ITT is used for the Sharpe metrics:** an LLM arm that produces more unusable formulas is worse at the task, so its invalid factors count as zero (no trade) rather than being dropped. Turnover and break-even cost are only defined for factors that trade, so they use valid factors only. Counting an invalid factor as zero turnover would reward invalid output.

**Known limitation stated in advance:** the base model (qwen3:8b) was pre-trained on finance text. B2 therefore cannot be a "no finance knowledge" condition; it is "no knowledge *provided in the prompt*".
