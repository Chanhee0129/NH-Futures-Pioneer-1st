"""Phase 2 — financial-engineering chain audit for every factor:

  Economic Mechanism -> Hypothesis -> Mathematical Formula -> Prediction Target -> Position Construction -> PnL

Automated checks (all factors) + manual verdicts for the 20 PROPOSED factors (written by the developer from the
recorded factor specs; no LLM API call). A factor whose mechanism and trade structure disagree is NOT edited in
place: a separate research-candidate version (…-v2) is registered and evaluated only as exploratory / forward work.

  python -m futures_alpha_graph.research.hypothesis_audit
"""
from __future__ import annotations

import json

import numpy as np

from futures_alpha_graph.backtest.engine import pair_quantities
from futures_alpha_graph.factors import dsl
from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso, read_json, write_json

OUT = ARTIFACTS / "audit"

# Verdict codes
OK = "CONSISTENT"
RV_OUTRIGHT = "MISMATCH_RV_MECHANISM_OUTRIGHT_TRADE"      # spread / relative mechanism, traded as one outright leg
HEDGE = "MISMATCH_HEDGE_DEFINITION"                       # signal spread and traded spread use different hedges
INFEASIBLE = "POSITION_INFEASIBLE"                        # integer-contract hedge impossible within the leg cap
AMBIG = "AMBIGUOUS_DIRECTION"                             # hypothesis does not fix the sign
RESID_OUTRIGHT = "MISMATCH_RESIDUAL_HYPOTHESIS_OUTRIGHT"  # idiosyncratic-residual claim traded with full exposure
UNIT = "UNIT_DEPENDENT_CROSS_SECTION"                     # raw price/volume units ranked across products

MANUAL_PROPOSED = {
    "PROPOSED-F01": (OK, "lead-lag FGBL->ZN gap traded outright on ZN, as hypothesised"),
    "PROPOSED-F02": (OK, "conditional Bund-implied gold gap traded outright on MGC"),
    "PROPOSED-F03": (OK, "FOAT/FGBL residual reversion traded as beta-hedged pair; residual and hedge both return-beta"),
    "PROPOSED-F04": (OK, "ZN/ZF residual reversion traded as beta-hedged pair"),
    "PROPOSED-F05": (RV_OUTRIGHT, "mechanism is DX vs FX-basket mispricing, but only DX is traded outright, so the PnL "
                                  "is dominated by the USD factor rather than the basket gap; a faithful version needs "
                                  "a multi-leg (DX vs 5 FX futures) engine, not implemented"),
    "PROPOSED-F06": (OK, "6S vs 6E continuation traded as pair; hypothesis is 1:1 return difference, engine hedges by "
                         "rolling beta (minor)"),
    "PROPOSED-F07": (OK, "AUD/NZD copper-adjusted reversal traded as pair"),
    "PROPOSED-F08": (OK, "HCUS->HG gap traded outright on HG"),
    "PROPOSED-F09": (OK, "HG move -> 6A traded outright on 6A"),
    "PROPOSED-F10": (OK, "energy-complex conditional CL->6C gap traded outright on 6C"),
    "PROPOSED-F11": (AMBIG, "hypothesis states continuation for positive values and reversal for negative values; the "
                            "single expected_direction (+1) cannot encode both"),
    "PROPOSED-F12": (RV_OUTRIGHT, "relation R07 is TERM_STRUCTURE (near vs next month: storage/carry). The factor is the "
                                  "CL minus CL_M2 12-bar return (a calendar-spread signal) but the position is an "
                                  "outright CL long/short, so PnL is driven by the flat-price move, not the spread the "
                                  "mechanism is about"),
    "PROPOSED-F13": (OK, "calendar-spread differential predicts the HO-CL crack; traded as HO/CL pair"),
    "PROPOSED-F14": (OK, "CL->RB gap traded outright on RB"),
    "PROPOSED-F15": (OK, "crush-margin widening -> bean demand -> ZS outright: directional mechanism stated explicitly"),
    "PROPOSED-F16": (OK, "HO-implied ZL-ZS gap traded as ZL/ZS pair"),
    "PROPOSED-F17": (OK, "German short-rate move ex-US -> EUR (rate differential), outright 6E, direction -1"),
    "PROPOSED-F18": (OK, "ZN-implied MNQ-MES gap traded as pair"),
    "PROPOSED-F19": (OK, "chained FGBL->ZN->6J implied move traded outright on 6J"),
    "PROPOSED-F20": (INFEASIBLE, "SI/MGC pair: one SI (5,000 oz) is ~7x the notional of one MGC (10 oz); no integer "
                                 "hedge exists within 5 contracts per leg, so the engine could not open a single trade"),
}

# Separate research-candidate versions (not edits of the originals). Directions follow the ORIGINAL hypothesis text;
# nothing here was chosen by looking at backtest results.
V2_CANDIDATES = [
    {"factor_id": "PROPOSED-F12-v2", "parent": "PROPOSED-F12", "factor_category": "CALENDAR_SPREAD",
     "factor_calculation": 'ts_sum(ret("CL"), 12) - ts_sum(ret("CL_M2"), 12)', "expected_direction": 1,
     "prediction_horizon": 12, "target": {"type": "pair", "product": "", "long_leg": "CL", "short_leg": "CL_M2"},
     "hypothesis": "calendar-spread strengthening (CL front outperforming the next month) continues: the factor now "
                   "predicts the spread return it measures, traded as long front / short next month",
     "mathematical_formula": r"\sum_{k=0}^{11} r^{CL}_{t-k} - \sum_{k=0}^{11} r^{CL\_M2}_{t-k}",
     "relation_ids": ["R07"], "origin": "AUDIT_V2", "source_references": [],
     "version_note": "v2 changes only the traded instrument (outright -> calendar spread) to match the TERM_STRUCTURE "
                     "mechanism; formula, horizon and direction text unchanged"},
    {"factor_id": "PROPOSED-F20-v2", "parent": "PROPOSED-F20", "factor_category": "RELATIVE_VALUE",
     "factor_calculation": 'ts_sum(resid(resid(ret("SI"), ret("GC"), 288), ret("HG"), 288), 6)',
     "expected_direction": -1, "prediction_horizon": 6,
     "target": {"type": "pair", "product": "", "long_leg": "SI", "short_leg": "GC"},
     "hypothesis": "same as F20 (SI residual vs gold and copper reverts) with full-size gold (100 oz) as the hedge leg so "
                   "an integer hedge exists",
     "mathematical_formula": r"\sum_{k=0}^{5} \epsilon_{t-k},\ \epsilon = \mathrm{resid}(\mathrm{resid}(r^{SI}, r^{GC}), r^{HG})",
     "relation_ids": ["R23"], "origin": "AUDIT_V2", "source_references": [],
     "version_note": "v2 swaps MGC (micro) for GC (same underlying, research universe) only for hedge feasibility; "
                     "GC margin exceeds the Tradable rule, so this is research-only"},
]
NOT_IMPLEMENTED_V2 = [{"factor_id": "PROPOSED-F05-v2", "parent": "PROPOSED-F05",
                       "reason": "needs a 6-leg DX vs FX basket position engine; not implemented in Beta"}]


TRAIN_BETA: dict[tuple, float] = {}


def _target(f):
    t = f.get("target") or {}
    return t.get("type"), t.get("product"), t.get("long_leg"), t.get("short_leg")


def auto_checks(f: dict, products: dict, last_notional: dict) -> list[str]:
    flags = []
    typ, prod, a, b = _target(f)
    cat = f.get("factor_category", "")
    if typ == "single" and cat in ("CALENDAR_SPREAD",):
        flags.append(RV_OUTRIGHT)
    if typ == "pair":
        va, vb = last_notional.get(a), last_notional.get(b)
        beta = TRAIN_BETA.get((a, b))
        if va and vb and beta is not None and pair_quantities(beta, va, vb, 5) is None:
            flags.append(INFEASIBLE)
        if f.get("factor_id", "").endswith("PAIRZ"):
            flags.append(HEDGE)
    if cat == "RESIDUAL_MOMENTUM" and typ == "single":
        flags.append(RESID_OUTRIGHT)
    return flags


def paper_unit_flags(expr: str | None) -> list[str]:
    if not expr:
        return []
    raw_level = ("cl(\"X\") - ts_mean(cl(\"X\")", "(cl(\"X\") - ts_max", "cl(\"X\") - (hi(\"X\")")
    return [UNIT] if any(s in expr for s in raw_level) and "zscore(" not in expr.split("*")[0] else []


def run() -> dict:
    reg = read_json(ARTIFACTS / "factors" / "registry.json", [])
    if not reg:
        reg = read_json(ARTIFACTS.parent / "runs" / "v1_20261129_0250" / "artifacts" / "factors" / "registry.json", [])
    products = {p["code"]: p for p in read_json(ARTIFACTS / "universe" / "products.json") if p["market"] == "overseas"}
    from futures_alpha_graph.data.panel import cached_continuous
    last_notional = {}
    codes = {c for f in reg for c in (_target(f)[1], _target(f)[2], _target(f)[3]) if c}
    for c in codes | {"GC"}:
        base = c[:-3] if c.endswith("_M2") else c
        s = cached_continuous(c) if not c.endswith("_M2") else None
        if s is None:
            from futures_alpha_graph.data.panel import continuous
            s = continuous(c)
        if s is not None and not s.empty and base in products:
            p = products[base]
            last_notional[c] = float(s["close"].iloc[-1]) * p["multiplier_quote"]
    # training-period return beta of long leg on hedge leg (the hedge the engine actually uses, median level)
    import pandas as pd
    from futures_alpha_graph.data.panel import continuous as _cont
    rets = {}
    for c in codes | {"GC"}:
        s = cached_continuous(c) if not c.endswith("_M2") else _cont(c)
        if s is not None and not s.empty:
            rets[c] = s.drop_duplicates("start_utc").set_index("start_utc")["ret"]
    cut = pd.Timestamp("2026-09-15", tz="UTC")
    for f in reg + V2_CANDIDATES:
        typ, _, a, b = _target(f)
        if typ == "pair" and a in rets and b in rets:
            d = pd.concat([rets[a], rets[b]], axis=1).dropna()
            d = d[d.index < cut]
            if len(d) > 500:
                TRAIN_BETA[(a, b)] = float(d.iloc[:, 0].cov(d.iloc[:, 1]) / d.iloc[:, 1].var())
    rows = []
    for f in reg:
        flags = auto_checks(f, products, last_notional)
        manual = MANUAL_PROPOSED.get(f["factor_id"]) if f.get("group") == "PROPOSED" else None
        verdicts = sorted(set(flags + ([manual[0]] if manual and manual[0] != OK else [])))
        rows.append({"factor_id": f["factor_id"], "group": f.get("group"), "origin": f.get("origin"),
                     "category": f.get("factor_category"), "target": f.get("target"),
                     "expected_direction": f.get("expected_direction"), "relation_ids": f.get("relation_ids"),
                     "v1_state": f.get("state"), "automated_flags": flags,
                     "manual_verdict": manual[0] if manual else None, "manual_note": manual[1] if manual else None,
                     "chain_consistent": not verdicts, "verdicts": verdicts})
    paper = []
    for src in ("paper/b1_audit.json",):
        for f in read_json(ARTIFACTS / src, []):
            uf = paper_unit_flags(f.get("expr"))
            paper.append({"factor_id": f["factor_id"], "status": f["status"], "unit_flags": uf,
                          "chain": "cross-sectional rank -> decile long/short -> equal-weight daily return",
                          "chain_consistent": not uf})
    by_group = {}
    for r in rows:
        g = by_group.setdefault(r["group"], {"n": 0, "consistent": 0, "verdicts": {}})
        g["n"] += 1
        g["consistent"] += r["chain_consistent"]
        for v in r["verdicts"]:
            g["verdicts"][v] = g["verdicts"].get(v, 0) + 1
    out = {"generated_at": now_kst_iso(), "reviewer": "manual verdicts by the developer for PROPOSED (no LLM API "
           "call); automated rules for all factors", "rows": rows, "paper_b1": paper, "by_group": by_group,
           "v2_candidates": V2_CANDIDATES, "v2_not_implemented": NOT_IMPLEMENTED_V2,
           "last_notional_usd_quote": last_notional,
           "train_beta": {f"{a}/{b}": v for (a, b), v in TRAIN_BETA.items()},
           "v2_feasibility": {c["factor_id"]: pair_quantities(TRAIN_BETA.get((c["target"]["long_leg"], c["target"]["short_leg"]), np.nan),
                                                              last_notional.get(c["target"]["long_leg"], np.nan),
                                                              last_notional.get(c["target"]["short_leg"], np.nan), 5)
                              for c in V2_CANDIDATES}}
    write_json(OUT / "hypothesis_audit.json", out)
    return out


if __name__ == "__main__":
    o = run()
    print(json.dumps(o["by_group"], indent=1))
    print([p["factor_id"] for p in o["paper_b1"] if p["unit_flags"]])
