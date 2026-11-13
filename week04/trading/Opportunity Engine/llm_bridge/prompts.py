"""Bridge-specific versions; the existing quant-first policy remains authoritative."""
from week04.trading.llm_decision.earnings_analyzer import SYSTEM as BASE_ANALYSIS
from week04.trading.llm_decision.thesis_validator import SYSTEM as BASE_VALIDATION

PROMPT_VERSION = 'spread-reversion-bridge-3.1'
ANALYSIS_SYSTEM = BASE_ANALYSIS + """
This is a latency-bounded intraday review. Write concise English strings:
at most 12 words per finding, 20 words per hypothesis explanation, 30 words for
convergence explanation and at most three short unknowns. Copy evidence IDs exactly.
Do not repeat every number already supplied. UNKNOWN is the correct classification
when the given observations do not establish duration, cause or a new economic level.
"""
VALIDATION_SYSTEM = BASE_VALIDATION + """
Write a concise English explanation (at most 30 words).
Preserve the exact envelope and original candidate ID. Copy evidence IDs exactly.
Never treat a chart conflict as verified external evidence or call UNKNOWN an ABSTAIN.
"""
