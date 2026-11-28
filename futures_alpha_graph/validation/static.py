"""Phase 4.1 — static factor validation (no performance information used).

States: GENERATED -> FORMULA_INVALID | DATA_UNAVAILABLE | DUPLICATE | ECONOMIC_EVIDENCE_INSUFFICIENT | (passes)
"""
from __future__ import annotations

import ast

import numpy as np
import pandas as pd

from futures_alpha_graph.factors import dsl

REQUIRED_FIELDS = ["factor_id", "factor_name", "factor_category", "hypothesis", "mathematical_formula",
                   "factor_calculation", "expected_direction", "prediction_horizon", "target"]


def target_codes(f: dict) -> list[str]:
    t = f.get("target") or {}
    if t.get("type") == "pair":
        return [t.get("long_leg", ""), t.get("short_leg", "")]
    return [t.get("product", "")]


def _unit_risk(parsed: dsl.Parsed) -> list[str]:
    """Flag + / - between raw price levels of different products (no log/ratio/regression normalisation)."""
    warns = []

    def raw_px(node):
        if isinstance(node, ast.Call) and node.func.id == "px":
            return {node.args[0].value}
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
            return raw_px(node.left) | raw_px(node.right)
        return set()

    for node in ast.walk(parsed.tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            a, b = raw_px(node.left), raw_px(node.right)
            if a and b and a != b:
                warns.append(f"raw price levels of {sorted(a)} and {sorted(b)} are added/subtracted; units must "
                             f"match the contract specs (unit_note)")
    return warns


def prefix_invariance(ev: dsl.Evaluator, parsed: dsl.Parsed, cuts: int = 3, seed: int = 7) -> bool:
    """Look-ahead test: values up to a cut must not change when later data are removed."""
    full = ev.eval(parsed)
    n = len(full)
    if n < 2000:
        return True
    rng = np.random.default_rng(seed)
    for cut in rng.integers(n // 3, n - 10, size=cuts):
        sub_idx = ev.index[:cut]
        frames = {c: f[f["start_utc"] < sub_idx[-1] + pd.Timedelta(minutes=1)] for c, f in ev.frames.items()}
        part = dsl.Evaluator(frames, sub_idx).eval(parsed)
        a, b = full.iloc[:cut].to_numpy(), part.to_numpy()
        both = np.isfinite(a) & np.isfinite(b)
        if (np.isfinite(a) != np.isfinite(b))[-200:].any() or not np.allclose(a[both], b[both], rtol=1e-7, atol=1e-10):
            return False
    return True


DUP_CORR = 0.95            # behaviourally identical
DUP_CORR_WITH_STRUCTURE = 0.80
DUP_STRUCTURE_SHARE = 0.85


def semantic_duplicate(f, parsed, values_tradable: pd.Series, existing: list[dict],
                       existing_values: dict[str, pd.Series], mask: np.ndarray) -> dict:
    """Return {"duplicate_of", "reason", "warnings", "info"} comparing only factors with the same target."""
    tgt = target_codes(f)
    canon = dsl.canonical(parsed)
    best = {"corr": 0.0, "id": None, "mcs": 0}
    warnings = []
    for e in existing:
        if target_codes(e) != tgt:
            continue
        pe = None
        if not e.get("kind"):
            try:
                pe = dsl.parse(e["factor_calculation"])
            except dsl.DSLError:
                pe = None
        mcs = dsl.max_common_subtree(parsed, pe) if pe is not None else 0
        if pe is not None and dsl.canonical(pe) == canon:
            return {"duplicate_of": e["factor_id"], "reason": f"structurally identical to {e['factor_id']} "
                    f"(same target)", "warnings": warnings, "info": {"duplicate_rule": "canonical"}}
        corr = 0.0
        v = existing_values.get(e["factor_id"])
        if v is not None:
            c = pd.concat([values_tradable, v[mask]], axis=1).dropna()
            if len(c) > 200:
                corr = abs(float(c.iloc[:, 0].corr(c.iloc[:, 1])))
        if corr > best["corr"]:
            best = {"corr": corr, "id": e["factor_id"], "mcs": mcs}
        share = mcs / max(parsed.n_nodes, 1)
        if corr > DUP_CORR:
            return {"duplicate_of": e["factor_id"], "reason": f"same target, training |corr| {corr:.2f} with "
                    f"{e['factor_id']}", "warnings": warnings, "info": {"duplicate_rule": "behaviour"}}
        if share >= DUP_STRUCTURE_SHARE and corr > DUP_CORR_WITH_STRUCTURE:
            return {"duplicate_of": e["factor_id"], "reason": f"same target, {mcs}/{parsed.n_nodes} nodes shared and "
                    f"|corr| {corr:.2f} with {e['factor_id']}", "warnings": warnings,
                    "info": {"duplicate_rule": "structure+behaviour"}}
        if share >= 0.5 and mcs >= 3:
            warnings.append(f"novelty: shares a {mcs}-node subtree with {e['factor_id']} (|corr| {corr:.2f})")
    return {"duplicate_of": None, "reason": "", "warnings": warnings,
            "info": {"max_abs_corr_same_target": round(best["corr"], 3), "most_similar_same_target": best["id"]}}


def validate(f: dict, *, research_codes: set[str], ev: dsl.Evaluator, train_mask: np.ndarray,
             existing: list[dict], existing_values: dict[str, pd.Series], relation_status: dict[str, str],
             alignment: dict | None) -> dict:
    """Returns {"state", "reasons", "warnings", "parsed_info", "values"}."""
    reasons, warnings = [], []
    missing = [k for k in REQUIRED_FIELDS if f.get(k) in (None, "", [])]
    if missing:
        return {"state": "FORMULA_INVALID", "reasons": [f"missing fields {missing}"], "warnings": []}
    try:
        parsed = dsl.parse(f["factor_calculation"])
    except dsl.DSLError as e:
        return {"state": "FORMULA_INVALID", "reasons": [f"DSL: {e}"], "warnings": []}
    unknown = sorted({c for c in parsed.products + target_codes(f) if c and c not in research_codes})
    if unknown:
        return {"state": "DATA_UNAVAILABLE", "reasons": [f"products without research data: {unknown}"],
                "warnings": []}
    t = f["target"]
    if t.get("type") not in ("single", "pair") or (t["type"] == "pair" and t.get("long_leg") == t.get("short_leg")):
        return {"state": "FORMULA_INVALID", "reasons": ["target specification invalid"], "warnings": []}
    if f.get("expected_direction") not in (1, -1):
        return {"state": "FORMULA_INVALID", "reasons": ["expected_direction must be +1 or -1"], "warnings": []}
    warnings += _unit_risk(parsed)
    info = {"n_nodes": parsed.n_nodes, "depth": parsed.depth, "n_params": parsed.n_params,
            "max_window": parsed.max_window, "products": sorted(set(parsed.products)),
            "complexity": round(parsed.complexity, 2)}
    if parsed.n_nodes > 60:
        reasons.append(f"complexity too high ({parsed.n_nodes} nodes > 60)")
        return {"state": "FORMULA_INVALID", "reasons": reasons, "warnings": warnings, "parsed_info": info}
    try:
        vals = ev.eval(parsed)
    except (dsl.DSLError, ValueError, ZeroDivisionError, FloatingPointError) as e:
        return {"state": "FORMULA_INVALID", "reasons": [f"evaluation failed: {e}"], "warnings": warnings,
                "parsed_info": info}
    tv = vals[train_mask]
    # NaN share is measured only on bars where every traded leg actually printed a bar (tradable moments);
    # bars where a thin product simply did not trade are not a formula defect.
    present = np.ones(len(vals), dtype=bool)
    for code in target_codes(f):
        fr = ev.frames.get(code)
        if fr is not None:
            present &= fr.drop_duplicates("start_utc").set_index("start_utc")["close"].reindex(ev.index).notna().to_numpy()
    tradable_train = train_mask & present
    tvt = vals[tradable_train]
    nan_share = float(tvt.isna().mean()) if len(tvt) else 1.0
    info["train_nan_share_tradable_bars"] = nan_share
    info["train_tradable_bars"] = int(tradable_train.sum())
    if nan_share > 0.5:
        return {"state": "FORMULA_INVALID", "reasons": [f"{nan_share:.0%} NaN on training bars where the target "
                                                         f"trades (division by zero / sparse inputs)"],
                "warnings": warnings, "parsed_info": info}
    if tv.dropna().nunique() < 10:
        return {"state": "FORMULA_INVALID", "reasons": ["factor is (near) constant on training data"],
                "warnings": warnings, "parsed_info": info}
    if not prefix_invariance(ev, parsed):
        return {"state": "FORMULA_INVALID", "reasons": ["look-ahead detected by prefix-invariance test"],
                "warnings": warnings, "parsed_info": info}
    # ---- duplicates: a factor = (signal, traded target). Duplicates must trade the same target AND either be
    # structurally identical or behave the same (|corr| of training values). Shared sub-structure alone is only
    # recorded as a novelty warning (v1 rejected large factors that merely contained a small existing one).
    dup = semantic_duplicate(f, parsed, tvt, existing, existing_values, tradable_train)
    info.update(dup["info"])
    warnings += dup["warnings"]
    if dup["duplicate_of"]:
        return {"state": "DUPLICATE", "reasons": [dup["reason"]], "warnings": warnings, "parsed_info": info}
    # ---- economic consistency
    rel_ok = [relation_status.get(r) for r in f.get("relation_ids", [])]
    if f.get("origin") == "LLM" and f.get("relation_ids") and all(
            s in (None, "REJECTED_SPEC", "REJECTED_REVIEW") for s in rel_ok):
        return {"state": "ECONOMIC_EVIDENCE_INSUFFICIENT", "reasons": ["all linked relations rejected or unknown"],
                "warnings": warnings, "parsed_info": info}
    if alignment is not None:
        c = 0.5 * alignment["hypothesis_vs_description"] + 0.5 * alignment["description_vs_formula"]
        info["alignment_C"] = round(c, 3)
        info["direction_consistent"] = alignment["direction_consistent"]
        if c < 0.5 or not alignment["direction_consistent"]:
            return {"state": "ECONOMIC_EVIDENCE_INSUFFICIENT",
                    "reasons": [f"hypothesis-formula alignment C={c:.2f}"
                                + ("" if alignment["direction_consistent"] else ", direction inconsistent")
                                + f" ({alignment['comment'][:160]})"],
                    "warnings": warnings, "parsed_info": info}
    return {"state": "STATIC_PASSED", "reasons": [], "warnings": warnings, "parsed_info": info, "values": vals}
