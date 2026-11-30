# FINAL_RUNBOOK: cost-aware factor study (caf-1.0)

## What runs where

| Step | Command / place | Network | Writes |
|---|---|---|---|
| Rebuild results | `REPRODUCTION_COMMANDS.md` steps 1–7 | FRED, BOK, local Ollama (generation only) | `artifacts/cost_aware_factors/`, `reports/cost_aware_factors/` |
| Website (live) | `futures_alpha_graph/.venv/Scripts/python -m uvicorn futures_alpha_graph.backend.app:app --port 8790`, then open `#/discovery`, `#/kgraph`, `#/backtest`, `#/portfolio`, `#/live`, `#/library` | none | none |
| Website (static) | `reports/build_static_site.py` → `site/` (git-ignored because it contains NH prices) | none | `site/`, `site.zip` |
| Forward test (virtual) | not implemented as a scheduled job. To start it, follow `FORWARD_TEST_PROTOCOL.md` and pre-register a collector first | NH read-only, FRED, BOK | — |

## Safety rules (unchanged)

- REAL orders: forbidden.
- DEMO orders: forbidden until the user approves separately. No code in `research/cost_aware_factors/` can place orders; a test asserts this.
- This study made **0 NH calls**. Issuing a new NH token can invalidate tokens that other running sessions use (AI Futures League, the forward tests), so any future NH read must reuse the existing session tooling.
- The local LLM was used only during generation, sending sequential requests to the shared Ollama 11435. Running these factors needs no LLM.
- Never commit raw data: the KRX panel (KOGL 4), FRED/BOK CSVs, feature caches (`*.pkl`), `.env`, `secrets/`.

## If something must be re-run

- **Do not re-freeze the protocol.** `protocol.load()` refuses to run if the config or `prompts.py` changed.
- **Do not regenerate the LLM factors.** The committed responses in `artifacts/cost_aware_factors/llm/main/` are the study inputs. A new generation is a new study version (caf-1.1), needing a new pre-registration and a cost check if a paid model is used.
- If the KRX panel is extended past 2026-11-26, the historical-evaluation numbers change. Treat those new sessions as forward data, not as a re-run.
