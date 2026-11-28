"""Conventional (non-LLM) factor templates applied to a relation set.

These are standard financial-engineering constructions (pairs mean reversion, lead-lag, residual reversal,
network momentum, own time-series momentum). They are the "기존 금융 팩터" arm of the comparison.
"""
from __future__ import annotations


def _code(x: str) -> str:
    return x.replace(":M2", "_M2")


def templates_for_relation(rel: dict, group: str) -> list[dict]:
    s, t = _code(rel["source_product"]), _code(rel["target_product"])
    rid = rel["relation_id"]
    out = [{
        "factor_id": f"{group}-{rid}-PAIRZ", "factor_name": f"Pair log-spread mean reversion {t}/{s}",
        "factor_category": "RELATIVE_VALUE", "origin": "TRADITIONAL", "relation_ids": [rid],
        "factor_calculation": f'resid(log(px("{t}")), log(px("{s}")), 576)',
        "mathematical_formula": rf"\epsilon_t = \log P^{{{t}}}_t - (\hat a_t + \hat b_t \log P^{{{s}}}_t),\ "
                                rf"\text{{rolling OLS over 576 bars}}",
        "expected_direction": -1, "prediction_horizon": 6,
        "target": {"type": "pair", "long_leg": t, "short_leg": s},
        "hypothesis": "temporary dislocations of the hedged log spread revert (P03-style stat-arb)",
        "source_references": ["P03"],
    }]
    dirs = [(s, t)] if rel.get("directionality") == "SOURCE_TO_TARGET" else [(s, t), (t, s)]
    for a, b in dirs:
        out.append({
            "factor_id": f"{group}-{rid}-LL-{a}>{b}", "factor_name": f"Lead-lag {a} -> {b}",
            "factor_category": "LEAD_LAG", "origin": "TRADITIONAL", "relation_ids": [rid],
            "factor_calculation": f'cumret("{a}", 3) - ts_beta(ret("{b}"), ret("{a}"), 288) * cumret("{b}", 3)',
            "mathematical_formula": rf"\sum_{{k=0}}^{{2}} r^{{{a}}}_{{t-k}} - \hat\beta_t \sum_{{k=0}}^{{2}} r^{{{b}}}_{{t-k}}",
            "expected_direction": 1, "prediction_horizon": 3, "target": {"type": "single", "product": b},
            "hypothesis": f"{a} moves not yet reflected in {b} are followed by {b} catch-up (P05-style lead-lag)",
            "source_references": ["P05"],
        })
    out.append({
        "factor_id": f"{group}-{rid}-RREV-{t}", "factor_name": f"Residual reversal {t} vs {s}",
        "factor_category": "RESIDUAL_MOMENTUM", "origin": "TRADITIONAL", "relation_ids": [rid],
        "factor_calculation": f'ts_sum(resid(ret("{t}"), ret("{s}"), 288), 6)',
        "mathematical_formula": rf"\sum_{{k=0}}^{{5}} (r^{{{t}}}_{{t-k}} - \hat\alpha - \hat\beta r^{{{s}}}_{{t-k}})",
        "expected_direction": -1, "prediction_horizon": 6, "target": {"type": "single", "product": t},
        "hypothesis": "idiosyncratic moves net of the related market partially revert",
        "source_references": [],
    })
    return out


def network_factor(target: str, neighbours: list[str], group: str, k: int = 3) -> dict:
    """Weights are estimated on the training split only (ridge), applied unchanged afterwards."""
    return {
        "factor_id": f"{group}-NET-{target}", "factor_name": f"Network momentum into {target}",
        "factor_category": "NETWORK_MOMENTUM", "origin": "TRADITIONAL", "kind": "NETWORK",
        "relation_ids": [], "neighbours": neighbours, "k": k,
        "factor_calculation": " + ".join(f'w_{n} * cumret("{n}", {k})' for n in neighbours),
        "mathematical_formula": rf"\sum_{{j \in N({target})}} \hat w_j \sum_{{i=0}}^{{{k - 1}}} r^j_{{t-i}}",
        "expected_direction": 1, "prediction_horizon": 6, "target": {"type": "single", "product": target},
        "hypothesis": "returns of economically connected markets predict the target (network momentum; P02 idea, "
                      "own construction)", "source_references": ["P02"],
    }


def own_momentum(target: str) -> dict:
    return {"factor_id": f"BASE-TSMOM-{target}", "factor_name": f"Own 1h momentum {target}",
            "factor_category": "BASELINE_MOMENTUM", "origin": "BASELINE", "relation_ids": [],
            "factor_calculation": f'cumret("{target}", 12)',
            "mathematical_formula": rf"\sum_{{k=0}}^{{11}} r^{{{target}}}_{{t-k}}",
            "expected_direction": 1, "prediction_horizon": 6, "target": {"type": "single", "product": target},
            "hypothesis": "simple time-series momentum baseline", "source_references": []}
