# REPRODUCTION_COMMANDS (caf-1.0)

Run from the repository root. Use the project venv `futures_alpha_graph/.venv`; set `PYTHONIOENCODING=utf-8` on Windows.

You also need the Track 1 KRX panel (`artifacts/track1_dataset/kr/*.parquet`, git-ignored, KOGL 4). Rebuild it with the Track 1 collectors on branch `research/track1-paper-dataset-audit` (`track1.kr_collect`, `track1.kr_dataset`) and the low-cost cost matrix (`track1.lowcost_matrix`).

```powershell
# 1. extra free official data (FRED, BOK); probe of the unregistered data.go.kr stock API
futures_alpha_graph/.venv/Scripts/python -m futures_alpha_graph.research.cost_aware_factors.collect_extra fred
futures_alpha_graph/.venv/Scripts/python -m futures_alpha_graph.research.cost_aware_factors.collect_extra bok
futures_alpha_graph/.venv/Scripts/python -m futures_alpha_graph.research.cost_aware_factors.collect_extra probe_stock
# 2. feature panel (point in time) -> artifacts/cost_aware_factors/features.pkl
futures_alpha_graph/.venv/Scripts/python -m futures_alpha_graph.research.cost_aware_factors.features
# 3. protocol: already frozen in commit f8acca5 - do NOT re-freeze (load() verifies the SHA-256)
# 4. LLM generation (local Ollama qwen3:8b-q4_K_M on 127.0.0.1:11435, digest checked; $0)
futures_alpha_graph/.venv/Scripts/python -m futures_alpha_graph.research.cost_aware_factors.generate pilot
futures_alpha_graph/.venv/Scripts/python -m futures_alpha_graph.research.cost_aware_factors.generate main
futures_alpha_graph/.venv/Scripts/python -m futures_alpha_graph.research.cost_aware_factors.export_factors
# 5. validation + walk-forward evaluation (6 worker processes, ~12 min)
futures_alpha_graph/.venv/Scripts/python -W ignore -m futures_alpha_graph.research.cost_aware_factors.evaluate
futures_alpha_graph/.venv/Scripts/python -m futures_alpha_graph.research.cost_aware_factors.rejection_report
# 6. hypothesis tests, selection, robustness, NH feasibility, data reports, final reports
futures_alpha_graph/.venv/Scripts/python -W ignore -m futures_alpha_graph.research.cost_aware_factors.stats
futures_alpha_graph/.venv/Scripts/python -W ignore -m futures_alpha_graph.research.cost_aware_factors.select
futures_alpha_graph/.venv/Scripts/python -W ignore -m futures_alpha_graph.research.cost_aware_factors.robustness
futures_alpha_graph/.venv/Scripts/python -W ignore -m futures_alpha_graph.research.cost_aware_factors.nh_feasibility
futures_alpha_graph/.venv/Scripts/python -W ignore -m futures_alpha_graph.research.cost_aware_factors.dataset_report
futures_alpha_graph/.venv/Scripts/python -m futures_alpha_graph.research.cost_aware_factors.report
# 7. tests, static site, screenshots
futures_alpha_graph/.venv/Scripts/python -m pytest futures_alpha_graph/tests -q
futures_alpha_graph/.venv/Scripts/python futures_alpha_graph/reports/build_static_site.py
futures_alpha_graph/.venv/Scripts/python futures_alpha_graph/reports/capture.py
```

**Determinism.**
- Generation is not bit-for-bit reproducible across Ollama or driver versions, even with fixed seeds. The exact responses used are committed in `artifacts/cost_aware_factors/llm/main/` and are the inputs to every later step.
- Validation and evaluation are deterministic given those responses and the data cache.
- Permutation tests and the reality check use fixed seeds.
