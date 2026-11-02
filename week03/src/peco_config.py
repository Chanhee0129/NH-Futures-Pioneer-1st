"""PECO overlay; legacy strategy.yaml and its reproduction remain unchanged."""
from pathlib import Path
import os
import yaml
from .common import ROOT, load_config, finite


def load_peco(path=None):
    c = load_config()
    overlay = yaml.safe_load(Path(path or ROOT/"config/peco.yaml").read_text(encoding="utf-8"))
    for key, value in overlay.items():
        if isinstance(value, dict):
            c.setdefault(key, {}).update(value)
        else:
            c[key] = value
    p, r = c["political"], c["risk"]
    if p["policy"] not in ("S0", "S1", "S2", "P0", "P1", "P2", "P3", "P4") or p["hypothesis"] not in ("H+", "H-", "H0"):
        raise ValueError("invalid_political_policy")
    if p["policy"].startswith("P"):
        validate_research_parameters(p)
    if r["quantity"] != 1 or r["max_position"] != 1 or not 0 < r["max_daily_entries"] <= 2:
        raise ValueError("only_one_contract_two_daily_entries")
    planned = r["fixed_stop_ticks"] + 2*(c["costs"]["research_commission_per_side_usd"]
                                       + c["costs"]["research_slippage_ticks_per_side"])
    if not 0 < r["fixed_stop_ticks"] <= 25 or planned > r["max_planned_loss_usd"] or r["max_planned_loss_usd"] > 25:
        raise ValueError("planned_loss_limit_including_assumed_costs")
    if not 0 < r["daily_loss_usd"] <= 50 or not 0 < r["holding_seconds"] <= 86400:
        raise ValueError("invalid_risk_budget")
    for k in ("research_commission_per_side_usd", "research_slippage_ticks_per_side"):
        if not finite(c["costs"][k]) or c["costs"][k] < 0:
            raise ValueError("invalid_research_cost")
    c["universe"]["strategy_revision"] = p["experiment_version"]
    c["legacy_entry_enabled"] = False
    if p["policy"].startswith("S"):
        from .strategy.phase_signals import validate_phases
        validate_phases(c)
        if "LLM_ENABLED" in os.environ:
            c["llm"]["enabled"]=os.environ["LLM_ENABLED"].lower()=="true"
    if p["selection_file"]:
        from .data.political_events import load_selections
        c["_political_selections"] = load_selections(ROOT/p["selection_file"])
    return c


def validate_research_parameters(p):
    if p["p3_base"] not in ("P1", "P2"):
        raise ValueError("invalid_p3_parent")
    if p["window_minutes"] not in (5, 15, 30, 60):
        raise ValueError("invalid_political_window")
    if not 0 < p["epsilon"] < .01 or not 0 < p["lower_level"] < p["upper_level"] < 1:
        raise ValueError("invalid_probability_levels")
    if not 0 < p["hysteresis"] < (p["upper_level"]-p["lower_level"])/2:
        raise ValueError("invalid_hysteresis")
    for k in ("positive_threshold", "negative_threshold", "minimum_observations",
              "history_tolerance_seconds", "maximum_gap_seconds"):
        if not finite(p[k]) or p[k] <= 0:
            raise ValueError("invalid_political_parameter:"+k)
    if any(not finite(p[k]) for k in ("senate_weight", "house_weight")):
        raise ValueError("invalid_composition_weights")
