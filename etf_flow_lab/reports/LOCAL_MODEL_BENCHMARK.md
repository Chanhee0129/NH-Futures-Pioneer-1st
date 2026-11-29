# LOCAL MODEL BENCHMARK and GPT pilot (disclosure rule extraction)

## Environment found (2026-11-29)
| Item | Value |
|---|---|
| GPU | NVIDIA RTX 5080, 16 GB (≈1.7 GB used by other apps before the run) |
| RAM | 32 GB (≈17 GB free) |
| System Ollama :11434 | CPU-only build (earlier audit: 5.3 tok/s); models qwen3:8b, qwen2.5:7b-instruct, qwen2.5:7b |
| Portable Ollama :11435 (GPU) | v0.40.13 with qwen3:8b-q4_K_M — started for this benchmark, stopped afterwards |
| LM Studio / llama.cpp / vLLM | not found (no listener on :1234; no install found) |
No new model was downloaded (only installed models used). Policy: the user's 2026-11-29 amendment made extraction
**GPT-first**; the local model was benchmarked for comparison at zero API cost.

## Task and evaluation
8 prospectuses (1Q ×2, TIGER ×2, ACE ×2, PLUS ×2) × 12 fields = 96 cases, references source-verified by the analyst
(not human gold). Same page selection, same JSON schema, prompt `efl-extract-v1`, temperature 0 (local),
reasoning effort low (GPT). D1 = model only; D2 = rule-parser candidates and their cited pages + model.

| Method | Field acc. | Eval split | Numeric | Date/cond. | Evidence page | Quote on page | Omission | Unsupported | Critical errors | Mean latency | Tokens in/out | Cost (list) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| D0 rule parser v1.1 | 94.8% | 95.0% | 100% | 95.8% | 78.6% | 100% | 2.7% | 0% | 2 | 0.01 s | – | $0 |
| D1 gpt-6-luna | 90.6% | 91.7% | 80.0% | 97.9% | 62.1% | 90.9% | 12.0% | 0% | **0** | 5.4 s | 106,772 / 5,320 | $0.0125 |
| **D2 rule + gpt-6-luna** | **97.9%** | 96.7% | 100% | 100% | 78.1% | 93.2% | 2.7% | 0% | **0** | 5.9 s | 118,643 / 6,765 | $0.0143 |
| D1 local qwen3:8b-q4_K_M | 86.5% | 85.0% | 77.5% | 89.6% | 62.9% | 50.7% | 13.3% | 0% | 2 | 15.2 s | 114,188 / 10,350 | $0 |
| D2 rule + local qwen3:8b | 96.9% | 96.7% | 100% | 95.8% | 76.4% | 58.7% | 0% | 0% | 2 | 15.3 s | 127,448 / 10,270 | $0 |

(D0 v1.0 before vocabulary alignment: 79.2%. v1.1 was aligned after the labels — including eval — were visible;
the changes were schema vocabulary, the 효력발생일 definition, and one roll pattern also present in the dev split.)

## Error analysis
- **Critical errors** (leverage, underlying, benchmark type, roll fields): gpt-6-luna 0 in both modes. D0 and the local
  model both mis-read 1Q's roll target "차근월물 또는 원월물" (next *or deferred* month) as NEXT_MONTH (2 critical each).
- gpt-6-luna D1 omissions were creation units (pages not in the keyword page selection), fixed in D2 by passing the
  rule parser's evidence pages. Remaining D2 omissions: 1Q Samsung futures usage, PLUS −2x underlying id.
- Local qwen3:8b: quotes match the cited page only 51–59% of the time (paraphrased or merged text), creation unit
  misread once as "1", 2.6× the latency of the API.
- No method produced a value for a field the document does not state (unsupported generation 0% everywhere).

## Escalation decision (Terra / Sol / Flash / Opus)
Trigger (policy): a critical financial-rule error by gpt-6-luna on an eval case. **Not met (0 critical errors)** →
gpt-5.6-terra, gpt-6.1-sol, Gemini Flash and Claude Opus were **not called**. Cost of the whole pilot: 16 calls,
225,415 input + 12,085 output tokens, **$0.0269 at list price** (free-token status unverified; cap $0.50).

## Recommendation
Production extraction = D2 (rule parser + gpt-6-luna), results cached; the rule parser alone is the fallback when no
API budget is approved. The local 8B model is adequate only together with the rule parser and its quotes must not be
used as evidence without the page-match check.
