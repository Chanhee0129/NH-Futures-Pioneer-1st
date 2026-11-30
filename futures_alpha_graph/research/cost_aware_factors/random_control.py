"""Cost-aware factors — R0 random-formula control (H5): seeded grammar sampler, 10 formulas per class.

The sampler draws 1-2 class-relevant accessors, wraps each in a random causal operator with a random window and
combines them with a random arithmetic operator; the final expression is z-scored. Direction and horizon are drawn
at random too. Nothing about returns is used. Deterministic for a given seed.
"""
from __future__ import annotations

import random

from futures_alpha_graph.research.cost_aware_factors import cdsl

ACC = {
    "A": ["cl", "vol", "oi", "ret", "prem", "basis", "term", "kospi", "vkospi", "carry"],
    "B": ["cl", "vol", "oi", "ret", "yld", "ktb3y", "ktb10y", "us10y", "basis", "term"],
    "C": ["cl", "vol", "oi", "ret", "carry", "krwrate", "us3m", "dxy", "usdkrw", "prem"],
    "D": ["cl", "vol", "oi", "ret", "prem", "basis", "term", "spot", "kospi", "carry"],
}
UNARY_W = ["ts_mean", "ts_std", "zscore", "diff", "ts_rank", "ewm", "ts_max", "ts_min"]
WINDOWS = [3, 5, 10, 20, 40, 60, 120]


def term(rng: random.Random, g: str) -> str:
    a = rng.choice(ACC[g])
    x = f'{a}("X")'
    if a in ("cl", "vol", "oi", "kospi", "usdkrw", "dxy", "spot") and rng.random() < 0.5:
        x = f"log({x})"
    op = rng.choice(UNARY_W)
    return f"{op}({x}, {rng.choice(WINDOWS)})"


def sample(seed: int = 7, per_class: int = 10) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for g in "ABCD":
        made = 0
        while made < per_class:
            if rng.random() < 0.4:
                body = term(rng, g)
            else:
                body = f"zscore({term(rng, g)}, 60) {rng.choice(['+', '-', '*'])} zscore({term(rng, g)}, 60)"
            expr = f"zscore({body}, 120)"
            try:
                cdsl.parse(expr)
            except cdsl.DSLError:
                continue
            made += 1
            out.append({"factor_id": f"R0-{g}-{made:02d}", "experiment_group": "R0", "asset_class": g, "formula_dsl": expr,
                        "factor_direction": rng.choice(["positive", "negative"]), "prediction_horizon_days": rng.choice([1, 5, 20]),
                        "economic_hypothesis": "NONE (random control)"})
    return out
