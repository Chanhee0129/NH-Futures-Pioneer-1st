"""Cost-aware factors — Factor Validation Engine V1-V6 (pre-registered in configs/cost_aware_factors.json).

LLM text is never executed: formulas go through cdsl.parse (allowlisted AST) and our own interpreter.
"""
from __future__ import annotations

import ast

import numpy as np
import pandas as pd

from futures_alpha_graph.research.cost_aware_factors import cdsl, engine

DIM = {**{a: "price" for a in ("cl", "op", "hi", "lo", "px", "spot", "cl2", "basis")},
       **{a: "ratio" for a in ("ret", "prem", "term", "carry", "rng")},
       "vol": "count", "oi": "count", "amt": "money", "dte": "days",
       **{a: "pct" for a in ("yld", "ktb3y", "ktb10y", "us3m", "us2y", "us10y", "bok", "krwrate")},
       "kospi": "price_kospi", "usdkrw": "price_fx", "vkospi": "volindex", "vix": "volindex", "dxy": "dxy"}
DIMLESS = {"none", "ratio", "pct", "const"}
NORMALISING = {"zscore", "ts_rank", "sign", "tanh", "ts_corr", "gt", "lt"}
PRESERVE = {"lag", "ts_mean", "ts_sum", "ts_max", "ts_min", "ewm", "abs", "clip", "max2", "min2", "ts_std", "diff"}


def dims(expr: str) -> tuple[str, list[str], list[str]]:
    """Return (dimension of the expression, hard unit errors, warnings)."""
    errs, warns = [], []

    def rec(n):
        if isinstance(n, ast.Expression):
            return rec(n.body)
        if isinstance(n, ast.Constant):
            return "const"
        if isinstance(n, ast.UnaryOp):
            return rec(n.operand)
        if isinstance(n, ast.BinOp):
            a, b = rec(n.left), rec(n.right)
            if isinstance(n.op, (ast.Add, ast.Sub)):
                if a == "const":
                    return b
                if b == "const":
                    return a
                if a == b:
                    return a
                if a in DIMLESS and b in DIMLESS:
                    if {a, b} == {"ratio", "pct"}:
                        warns.append("PCT_RATIO_MIX")
                    return "none" if "none" in (a, b) else a
                errs.append(f"UNIT_MISMATCH {a} {'+' if isinstance(n.op, ast.Add) else '-'} {b}")
                return "mixed"
            if isinstance(n.op, ast.Mult):
                if a == "const":
                    return b
                if b == "const":
                    return a
                if a in ("none",):
                    return b
                if b in ("none",):
                    return a
                return f"({a}*{b})" if "mixed" not in (a, b) else "mixed"
            # division
            if a == b and a != "const":
                return "none"
            if b in ("const", "none"):
                return a
            if a in ("const", "none"):
                return f"1/{b}"
            return f"({a}/{b})"
        if isinstance(n, ast.Call):
            f = n.func.id
            if f in cdsl.ACCESSORS:
                return DIM.get(f, "unknown")
            if f == "cumret":
                return "ratio"
            if f in NORMALISING:
                for a in n.args:
                    if not isinstance(a, ast.Constant):
                        rec(a)
                return "none"
            if f == "log":
                d = rec(n.args[0])
                return "none" if d in ("none", "const") else f"log({d})"
            if f in PRESERVE:
                d = rec(n.args[0])
                if f == "diff" and d.startswith("log("):
                    return "ratio"
                if f in ("max2", "min2"):
                    d2 = rec(n.args[1])
                    if d2 not in ("const", d) and not (d in DIMLESS and d2 in DIMLESS):
                        errs.append(f"UNIT_MISMATCH {f}({d},{d2})")
                return d
            if f in ("ts_beta",):
                return "none" if rec(n.args[0]) == rec(n.args[1]) else "beta"
            if f == "resid":
                d = rec(n.args[0])
                rec(n.args[1])
                return d
            if f == "sqrt":
                return f"sqrt({rec(n.args[0])})"
            if f == "where":
                rec(n.args[0])
                a, b = rec(n.args[1]), rec(n.args[2])
                if a != b and "const" not in (a, b) and not (a in DIMLESS and b in DIMLESS):
                    errs.append(f"UNIT_MISMATCH where({a},{b})")
                return a if a != "const" else b
        return "unknown"
    d = rec(ast.parse(expr, mode="eval"))
    return d, errs, warns


def prefix_test(D: engine.Data, expr: str, g: str, full: pd.DataFrame) -> str:
    idx = D.idx
    for q in (0.4, 0.6, 0.8):
        cut = idx[int(len(idx) * q)]
        trunc = {c: f[f.start_utc <= cut] for c, f in D.frames.items() if c in full.columns}
        trunc = {c: f for c, f in trunc.items() if not f.empty}
        try:
            sc = D.score(expr, g, trunc, idx[idx <= cut])
        except Exception:
            return "ERROR"
        a = full.loc[sc.index, sc.columns]
        bad = ((a - sc).abs() > 1e-9 * (1 + a.abs())) & a.notna() & sc.notna()
        if bad.any().any():
            return "FAIL"
    return "PASS"


def validate(D: engine.Data, facs: list[dict], llm_limits: bool = True, train=("2020-07-01", "2025-06-30"),
             hist=("2023-01-01", "2026-11-26"), b1_scores: dict | None = None):
    """facs: dicts with factor_id, experiment_group, g (A-D), formula_dsl, factor_direction, prediction_horizon_days."""
    rows, scores = [], {}
    seen = {}
    dates = D.dates
    tr = D.idx[(dates >= train[0]) & (dates <= train[1])]
    hs = D.idx[(dates >= hist[0]) & (dates <= hist[1])]
    for f in facs:
        g, expr = f["g"], str(f.get("formula_dsl") or "")
        r = {"factor_id": f["factor_id"], "experiment_group": f["experiment_group"], "class": g, "formula_dsl": expr}
        # V1 syntax
        try:
            p = cdsl.parse(expr, allowed_products={"X"}) if llm_limits else engine.parse(expr)
            if p.max_window > 250 and llm_limits:
                raise cdsl.DSLError("window > 250")
            sc = D.score(expr, g)
            r |= {"V1": "PASS", "n_nodes": p.n_nodes, "depth": p.depth, "n_params": p.n_params, "max_window": p.max_window,
                  "accessors": ";".join(sorted(set(p.accessors)))}
        except Exception as e:
            rows.append(r | {"V1": "FAIL", "V1_reason": str(e)[:160], "valid": False, "fail_stage": "V1"})
            continue
        # V2 financial / units / declared fields
        d, errs, warns = dims(expr)
        dirn = str(f.get("factor_direction", "")).lower()
        try:
            h = float(f.get("prediction_horizon_days"))
        except (TypeError, ValueError):
            h = None
        v2 = []
        if errs:
            v2 += errs
        if dirn not in ("positive", "negative"):
            v2.append("BAD_DIRECTION")
        if h is None or not (1 <= h <= 60):
            v2.append("BAD_HORIZON")
        r |= {"V2": "FAIL" if v2 else "PASS", "V2_reason": ";".join(v2), "V2_warnings": ";".join(warns), "output_dimension": d}
        # V3 temporal
        r["V3"] = prefix_test(D, expr, g, sc)
        r["execution_timing_E4"] = engine.timing_of(expr)
        # V4 redundancy
        key = (f["experiment_group"], g)
        # exact duplicate = identical AST including every constant (mathematically the same formula); constant multiples
        # and sign flips are caught by |corr| >= 0.999 below. (dsl.canonical ignores constants, i.e. treats different
        # windows as the same structure, which is not a duplicate in the brief's sense.)
        canon = ast.dump(ast.parse(expr.replace(" ", ""), mode="eval"), annotate_fields=False)
        E = D.elig[g].reindex(columns=sc.columns).fillna(False)
        z = engine.ts_z(sc) if g in engine.TS_GROUPS else engine.cs_z(sc, E)
        zt = z.where(E).loc[tr].stack()
        dup, maxc, red = None, 0.0, None
        for prev_id, (pc, pz) in seen.get(key, {}).items():
            if pc == canon:
                dup = prev_id
                break
            j = pd.concat([zt, pz], axis=1, join="inner").dropna()
            if len(j) > 100:
                c = abs(j.iloc[:, 0].rank().corr(j.iloc[:, 1].rank()))
                if c > maxc:
                    maxc, red = c, prev_id
        b1c = None
        if b1_scores and g in b1_scores and f["experiment_group"] != "B1":
            cs = []
            for bz in b1_scores[g].values():
                j = pd.concat([zt, bz], axis=1, join="inner").dropna()
                if len(j) > 100:
                    cs.append(abs(j.iloc[:, 0].rank().corr(j.iloc[:, 1].rank())))
            b1c = max(cs) if cs else None
        if dup is None and maxc >= 0.999:
            dup = f"{red} (|corr| {maxc:.4f}: constant multiple / sign flip)"
        r |= {"V4": "FAIL" if dup else "PASS", "V4_duplicate_of": dup, "V4_max_abs_corr_same_arm": round(maxc, 3) if maxc else None,
              "V4_most_correlated": red, "V4_redundant_warning": bool(maxc >= 0.95), "V4_max_abs_corr_B1": None if b1c is None else round(b1c, 3)}
        seen.setdefault(key, {})[f["factor_id"]] = (canon, zt)
        # V5 complexity
        n_windows = len(set(int(a.value) for a in ast.walk(ast.parse(expr, mode="eval"))
                            if isinstance(a, ast.Constant) and isinstance(a.value, int) and not isinstance(a.value, bool)))
        r |= {"V5": "PASS", "distinct_integer_constants": n_windows, "V5_warning": n_windows > 6}
        # V6 coverage
        Eh = E.loc[hs]
        fin = np.isfinite(sc.loc[hs]) & Eh
        per = fin.sum(axis=1)
        share = float(fin.sum().sum() / max(Eh.sum().sum(), 1))
        need = 1 if g in engine.TS_GROUPS else 20
        v6 = float(per.median()) >= need and share >= 0.5
        r |= {"V6": "PASS" if v6 else "FAIL", "coverage_share": round(share, 3), "median_instruments_per_day": float(per.median()),
              "nh_computability": engine.nh_class(expr)}
        r["valid"] = all(r.get(k) == "PASS" for k in ("V1", "V2", "V3", "V4", "V5", "V6"))
        r["fail_stage"] = next((k for k in ("V1", "V2", "V3", "V4", "V5", "V6") if r.get(k) != "PASS"), None)
        rows.append(r)
        scores[f["factor_id"]] = (sc, z)
    return pd.DataFrame(rows), scores
