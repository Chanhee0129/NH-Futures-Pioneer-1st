"""End-to-end research pipeline (Phases 2-5).

  python -m futures_alpha_graph.research.pipeline --stage all

Stages (each writes artifacts and can be re-run; LLM outputs are cached and never silently regenerated):
  context    research universe, family representatives, splits
  relations  LLM economic relations (+ verifier), brief (B2) relations, statistical (B0/B1) relations
  layers     statistical + predictive graph layers (training split only)
  factors    conventional templates per arm, LLM factor generation (B1, Proposed), alignment review,
             static validation
  backtest   train/validation grid, selection, walk-forward (dev period only), frozen holdout evaluation, DSR
  registry   factor registry, strategies, lineage, experiment summary
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest import dsr as dsrmod
from futures_alpha_graph.backtest import engine
from futures_alpha_graph.data import panel
from futures_alpha_graph.factors import dsl, llm_generate, traditional
from futures_alpha_graph.graph import evidence, families, layers, llm_relations
from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, KST, now_kst_iso, read_json, safe_name, write_json
from futures_alpha_graph.validation import static, stats

import os as _os
CFG = read_json(CONFIGS / _os.environ.get("FAG_RESEARCH_CONFIG", "research.json"))
# v1 config has no pair_sizing key -> v1 behaviour (minimum hedge error at any size)
engine.PAIR_SIZING.update(CFG.get("pair_sizing", {"mode": "min_error", "max_error": 0.35}))
G = ARTIFACTS / "graph"
F = ARTIFACTS / "factors"
B = ARTIFACTS / "backtest"
# Intraday relation book (extension research). The paper-style cross-sectional arms B0/B1/B2 live in
# research/paper_track.py and are never mixed with these results.
GROUPS = ["B0-REL", "B3", "B4", "PROPOSED", "BASELINE"]
GROUP_DESC = {
    "B0-REL": "statistical relations (top |corr|) + conventional factors",
    "B3": "human-defined economic relations (project brief) + conventional factors",
    "B4": "LLM economic graph + conventional factors",
    "PROPOSED": "LLM economic graph + LLM-generated factors",
    "BASELINE": "own time-series momentum per product (no relations); no-trade is the zero line",
}
TEMPORAL = {
    "llm_model": "claude-opus-5-5",
    "stated_knowledge_cutoff": "2026-06 (model information stated in this environment; not verified against a "
                               "published training-data cutoff during this run)",
    "oos_type_1_holdout": "last 25% of KST trading days (after a 1-day embargo); never used for factor, parameter or "
                          "strategy selection; evaluated once after strategies were frozen",
    "oos_type_2_post_cutoff": "all market data used (2026-07-01 .. 2026-11-27) post-dates the stated cutoff, so the "
                              "LLM cannot have seen these prices IF the stated cutoff is correct; because the cutoff "
                              "is not independently verified we do not claim complete separation",
    "holdout_history": "v1 run (2026-11-29 ~03:10 KST) opened the holdout once; two VALIDATOR bugs were then found "
                       "(NaN share counted bars where thin products did not trade; duplicate rule used the smaller "
                       "tree and cross-arm scope). v2 fixes only those rules (no factor, parameter, cost or selection "
                       "rule changed). Because v2 re-opens the same holdout after v1 results were seen, the holdout "
                       "is NOT treated as a fully independent test set any more. v1 outputs are kept in "
                       "artifacts/run_v1_before_validator_fix/.",
    "frozen_before_evaluation":"factor formulas (LLM output cached), relation weights (training split), z-score "
                                "lookback and grid, costs and selection rule (configs/research.json) were fixed before "
                                "the holdout was opened; all candidates and failures are kept",
}
MAX_FACTORS_PER_ARM = 20      # candidate budget control (= number of LLM factors generated for PROPOSED)
PAIR_TYPES = {"SUPPLY_CHAIN", "SUBSTITUTE", "COMMON_EXPOSURE", "TERM_STRUCTURE", "SAME_UNDERLYING", "STATISTICAL"}
LEADLAG_TYPES = {"MACRO_SENSITIVITY", "INFORMATION_DIFFUSION"}


# =============================================================================================== context
def build_context() -> dict:
    split = read_json(ARTIFACTS / "universe" / "universe_split.json")
    prods = {p["code"]: p for p in read_json(ARTIFACTS / "universe" / "products.json") if p["market"] == "overseas"}
    pa = read_json(ARTIFACTS / "data" / "quality_products.json", {})
    research = [r["code"] for r in split["products"] if r["research"] and r["market"] == "overseas"]
    liq = {c: pa.get(c, {}).get("window_median_volume_per_bar", 0.0) for c in research}
    margin = {c: prods[c].get("margin_per_contract") for c in research}
    reps = families.representatives(research, liq, margin)
    rep_codes = sorted(set(reps.values()))
    # second-month series for term-structure relations (energy + metals representatives)
    m2 = []
    for c in rep_codes:
        if prods[c]["asset_class"] in ("ENERGY",):
            s2 = panel.continuous(c + "_M2")
            if not s2.empty and s2["start_utc"].dt.tz_convert(KST).dt.date.nunique() >= 60:
                m2.append(c + "_M2")
    frames = {c: panel.cached_continuous(c) for c in rep_codes}
    for c in m2:
        frames[c] = panel.continuous(c)
    idx = pd.DatetimeIndex(sorted(set().union(*[set(f["start_utc"]) for f in frames.values()])))
    # Common start = the date by which at least 80% of representatives have data (a single late product, e.g.
    # FGBS from 2026-08-17, must not shrink every arm's history; late products simply have no signal before).
    firsts = sorted(f["start_utc"].min() for c, f in frames.items() if not c.endswith("_M2"))
    start = firsts[int(0.8 * (len(firsts) - 1))]
    idx = idx[idx >= start]
    win = engine.window_mask(idx, CFG["trade_window_kst"])
    kdates = pd.Series(idx.tz_convert(KST).normalize().tz_localize(None), index=idx)
    days = sorted(kdates[win].unique())
    n = len(days)
    sp = CFG["split"]
    n_tr, n_va = int(n * sp["train"]), int(n * sp["validation"])
    emb = sp["embargo_days"]
    tr_days = days[:n_tr]
    va_days = days[n_tr + emb:n_tr + emb + n_va]
    oos_days = days[n_tr + emb + n_va + emb:]
    ctx = {"reps": reps, "rep_codes": rep_codes, "m2_codes": m2, "frames": frames, "index": idx, "kdates": kdates,
           "window": win, "days": {"train": tr_days, "validation": va_days, "oos": oos_days},
           "products": prods, "research": research}
    for name, ds in ctx["days"].items():
        ctx[name + "_mask"] = kdates.isin(ds).to_numpy()
    return ctx


def context_summary(ctx) -> dict:
    d = ctx["days"]
    return {"representatives": ctx["reps"], "rep_codes": ctx["rep_codes"], "m2_codes": ctx["m2_codes"],
            "index_start": str(ctx["index"][0]), "index_end": str(ctx["index"][-1]), "n_bars": int(len(ctx["index"])),
            "trade_window_kst": CFG["trade_window_kst"],
            "split": {k: {"first": str(v[0].date()) if v else None, "last": str(v[-1].date()) if v else None,
                          "n_days": len(v)} for k, v in d.items()},
            "embargo_days": CFG["split"]["embargo_days"],
            "purging_note": "labels span at most 12 bars (60 min) inside one KST trading day; positions are flat by the "
                            "window end, and splits are by whole KST days with a 1-day embargo, so no label overlaps "
                            "a split boundary."}


# =============================================================================================== relations
def stage_relations(ctx, *, force_llm=False) -> dict:
    prods = [ctx["products"][c] for c in ctx["rep_codes"]]
    path = G / "llm_relations.json"
    if path.exists() and not force_llm:
        llm_rel = read_json(path)
    else:
        llm_rel = llm_relations.run(prods)
    valid = set(ctx["rep_codes"]) | set(ctx["m2_codes"])

    def norm(code: str) -> str:
        code = code.replace(":M2", "_M2")
        base = code[:-3] if code.endswith("_M2") else code
        rep = ctx["reps"].get(families.family(base), base)
        return rep + ("_M2" if code.endswith("_M2") else "")

    rel_llm = []
    for r in llm_rel["relations"]:
        s, t = norm(r["source_product"]), norm(r["target_product"])
        if r["status"].startswith("REJECTED") or s not in valid or t not in valid or s == t:
            r["usable"] = False
            r["unusable_reason"] = r["status"] if r["status"].startswith("REJECTED") else \
                f"leg without research data ({s}, {t})"
            continue
        r["usable"] = True
        rel_llm.append({**r, "source_product": s, "target_product": t})
    write_json(path, llm_rel)
    rel_brief = []
    for r in llm_relations.BRIEF_RELATIONS:
        def brief_code(x):
            base, m2 = (x[:-3], True) if x.endswith(":M2") else (x, False)
            rep = ctx["reps"].get(base) or ctx["reps"].get(families.family(base)) or base
            return rep + ("_M2" if m2 else "")
        s, t = brief_code(r["source_product"]), brief_code(r["target_product"])
        rec = {**r, "source_product": s, "target_product": t, "origin": "BRIEF", "status": "BRIEF_DEFINED"}
        rec["usable"] = s in valid and t in valid
        if not rec["usable"]:
            rec["unusable_reason"] = f"leg without research data ({s}, {t})"
        rel_brief.append(rec)
    return {"llm": rel_llm, "llm_all": llm_rel["relations"], "brief": rel_brief,
            "brief_usable": [r for r in rel_brief if r["usable"]], "llm_meta": {k: v for k, v in llm_rel.items()
                                                                               if k != "relations"}}


def returns_panel(ctx) -> tuple[pd.DataFrame, pd.DataFrame]:
    codes = ctx["rep_codes"] + ctx["m2_codes"]
    ev = dsl.Evaluator(ctx["frames"], ctx["index"])
    rets = pd.DataFrame({c: ev.field(c, "ret") for c in codes})
    logpx = pd.DataFrame({c: np.log(ev.field(c, "px")) for c in codes})
    return rets, logpx


def stat_relations(stat_layer: list[dict], k: int) -> list[dict]:
    ranked = sorted([e for e in stat_layer if e.get("corr_ret_5m") is not None and not
                     (e["source"].endswith("_M2") or e["target"].endswith("_M2"))],
                    key=lambda e: -abs(e["corr_ret_5m"]))
    out = []
    for i, e in enumerate(ranked[:k], 1):
        out.append({"relation_id": f"S{i:02d}", "source_product": e["source"], "target_product": e["target"],
                    "relationship_type": "STATISTICAL", "directionality": "UNDIRECTED", "origin": "STATISTICAL",
                    "status": "STATISTICAL_SCREEN", "usable": True,
                    "economic_mechanism": f"|corr| of training 5-minute returns = {abs(e['corr_ret_5m']):.2f}"})
    return out


# =============================================================================================== factors
def tick_info(ctx) -> str:
    rows = []
    for c in ctx["rep_codes"]:
        p = ctx["products"][c]
        rows.append(f"{c}: tick {p['tick_size']:g} = {p['tick_value']:g} {p.get('currency') or 'USD'}, "
                    f"margin ~{p.get('margin_per_contract') or '?'}")
    return "Contract economics:\n" + "\n".join(rows)


def network_values(ctx, rets: pd.DataFrame, target: str, neigh: list[str], k=3, h=6) -> tuple[pd.Series, dict]:
    # a missing 5-minute bar = no trade (unchanged price), so missing returns count as 0 inside the window
    X = pd.DataFrame({n: rets[n].fillna(0).rolling(k).sum() for n in neigh})
    y = rets[target].fillna(0).rolling(h).sum().shift(-h).where(rets[target].notna().rolling(h).sum().shift(-h) > 0)
    tr = ctx["train_mask"] & ctx["window"]
    d = pd.concat([y.rename("_y"), X], axis=1)[tr].dropna().iloc[::h]
    if len(d) < 100:
        return pd.Series(np.nan, index=rets.index), {}
    Xt, yt = d[neigh].to_numpy(), d["_y"].to_numpy()
    lam = 1e-3 * len(d) * np.var(Xt)
    w = np.linalg.solve(Xt.T @ Xt + lam * np.eye(len(neigh)), Xt.T @ yt)
    return X @ w, {n: float(v) for n, v in zip(neigh, w)}


def build_factor_sets(ctx, rels, stat_rels, *, force_llm=False) -> dict:
    sets = {g: [] for g in GROUPS}

    def pick_templates(r, group):
        """One conventional template per relation chosen by relation type (rule fixed before any backtest):
        pair-type relations -> log-spread mean reversion; macro / information relations -> lead-lag in the
        stated direction (source -> target); hedging flow -> residual reversal."""
        allt = traditional.templates_for_relation(r, group)
        t = r.get("relationship_type")
        if t in PAIR_TYPES:
            want = [f for f in allt if f["factor_category"] == "RELATIVE_VALUE"]
        elif t in LEADLAG_TYPES:
            s, tg = r["source_product"].replace(":M2", "_M2"), r["target_product"].replace(":M2", "_M2")
            want = [f for f in allt if f["factor_category"] == "LEAD_LAG" and f["factor_id"].endswith(f"{s}>{tg}")]
        else:
            want = [f for f in allt if f["factor_category"] == "RESIDUAL_MOMENTUM"]
        return want[:1]

    def add_trad(group, relset):
        seen = set()
        for r in relset:
            for f in pick_templates(r, group):
                key = (f["factor_calculation"], json.dumps(f["target"], sort_keys=True))
                if key not in seen:
                    seen.add(key)
                    sets[group].append(f)
        neigh = {}
        for r in relset:
            s, t = r["source_product"], r["target_product"]
            neigh.setdefault(t, set()).add(s)
            if r.get("directionality") != "SOURCE_TO_TARGET":
                neigh.setdefault(s, set()).add(t)
        for t, ns in sorted(neigh.items()):
            ns = sorted(n for n in ns if n != t and not n.endswith("_M2"))
            if ns and not t.endswith("_M2"):
                sets[group].append(traditional.network_factor(t, ns, group))
        sets[group] = sets[group][:MAX_FACTORS_PER_ARM]

    sets = {g: [] for g in GROUPS}
    add_trad("B0-REL", stat_rels)
    add_trad("B3", rels["brief_usable"])
    add_trad("B4", rels["llm"])
    base_codes = list(ctx["rep_codes"])
    cap = (CFG.get("baseline_cap") or {}).get("max_candidates")
    if cap:   # liquidity-ranked cap (window volume measured in the data audit, not a performance measure)
        qa = read_json(ARTIFACTS / "data" / "quality_products.json", {})
        base_codes = sorted(base_codes, key=lambda c: -(qa.get(c, {}).get("window_median_volume_per_bar") or 0))[:cap]
    for c in sorted(base_codes):
        sets["BASELINE"].append(traditional.own_momentum(c))
    prods = [ctx["products"][c] for c in ctx["rep_codes"]] + [
        {"code": c, "name": c[:-3] + " second month"} for c in ctx["m2_codes"]]
    llm_meta = {}
    # PROPOSED factors were generated (and cached) with the full conventional template set for the LLM relations
    # as the "existing factors" list; that cached generation is reused unchanged.
    path = F / "llm_factors_PROPOSED.json"
    if path.exists() and not force_llm:
        gen = read_json(path)
    else:
        ex = [f for r in rels["llm"] for f in traditional.templates_for_relation(r, "B4")] + sets["BASELINE"][:3]
        gen = llm_generate.generate(rels["llm"], prods, ex, n_factors=20, group="PROPOSED", with_mechanism=True,
                                    tick_info=tick_info(ctx))
        write_json(path, gen)
    sets["PROPOSED"] = gen["factors"]
    llm_meta["PROPOSED"] = {k: gen[k] for k in ("call_id", "cost_usd", "model")}
    apath = F / "llm_alignment.json"
    llm_facs = sets["PROPOSED"]
    if apath.exists() and not force_llm:
        align = read_json(apath)
    else:
        align = llm_generate.alignment_review(llm_facs)
        write_json(apath, align)
    llm_meta["alignment"] = {k: align[k] for k in ("call_id", "cost_usd")}
    return {"sets": sets, "alignment": {s["factor_id"]: s for s in align["scores"]}, "llm_meta": llm_meta}


def factor_values(ctx, ev, rets, f) -> tuple[pd.Series | None, dict]:
    if f.get("kind") == "NETWORK":
        v, w = network_values(ctx, rets, f["target"]["product"], f["neighbours"], f.get("k", 3),
                              f.get("prediction_horizon", 6))
        return v, {"network_weights_train": w}
    return ev.eval(dsl.parse(f["factor_calculation"])), {}


# USD per 1 unit of currency. scale None -> use the product's price_adj; "inverse" -> quote is units per USD
FX_SOURCES = {"EUR": ("6E", 1.0), "JPY": ("6J", None), "CNY": ("HCUS", "inverse")}


def fx_series(ctx, currency: str) -> pd.Series | None:
    """USD per 1 unit of currency from NH's own CME FX futures (continuous close, quote scale x adjv)."""
    if currency in (None, "USD"):
        return None
    src = FX_SOURCES.get(currency)
    if src is None:
        raise ValueError(f"no FX source for {currency}")
    code, scale = src
    fr = ctx["frames"].get(code)
    if fr is None or fr.empty:
        fr = panel.cached_continuous(code)
    px = fr.drop_duplicates("start_utc").set_index("start_utc")["close"].sort_index()
    if scale == "inverse":
        return 1.0 / px
    scale = scale if scale is not None else (ctx["products"][code].get("price_adj") or 1.0)
    return px * scale


def make_legs(ctx, f) -> list[engine.Leg]:
    t = f["target"]
    codes = [t["long_leg"], t["short_leg"]] if t["type"] == "pair" else [t["product"]]
    legs = []
    for c in codes:
        base = c[:-3] if c.endswith("_M2") else c
        p = ctx["products"][base]
        cur = p.get("currency") or "USD"
        legs.append(engine.Leg(c, p["tick_size_quote"], p["tick_value_quote"], ctx["frames"][c], currency=cur,
                               fx=fx_series(ctx, cur)))
    return legs


# =============================================================================================== backtest
def period_bounds(days: list) -> tuple:
    if not days:
        return None
    lo = pd.Timestamp(days[0]).tz_localize(KST)
    hi = (pd.Timestamp(days[-1]) + pd.Timedelta(days=1)).tz_localize(KST)
    return lo.tz_convert("UTC"), hi.tz_convert("UTC")


def slice_trades(tr: pd.DataFrame, bounds) -> pd.DataFrame:
    if tr is None or tr.empty or bounds is None:
        return tr.iloc[0:0] if tr is not None and not tr.empty else pd.DataFrame()
    et = pd.to_datetime(tr["entry_time"])
    return tr[(et >= bounds[0]) & (et < bounds[1])]


def day_index(days) -> pd.DatetimeIndex:
    return pd.DatetimeIndex([pd.Timestamp(d) for d in days])


def evaluate_factor(ctx, f, values, rets, costs) -> dict:
    legs = make_legs(ctx, f)
    hedge = None
    if f["target"]["type"] == "pair":
        a, b = f["target"]["long_leg"], f["target"]["short_leg"]
        x, y = rets[b], rets[a]
        mp = 144
        cov = (x * y).rolling(288, min_periods=mp).mean() - x.rolling(288, min_periods=mp).mean() * y.rolling(288, min_periods=mp).mean()
        var = (x * x).rolling(288, min_periods=mp).mean() - x.rolling(288, min_periods=mp).mean() ** 2
        hedge = (cov / var.where(var > 1e-18)).ffill()
    grid = []
    for h in CFG["horizons_bars"]:
        for k in CFG["entry_thresholds_z"]:
            cfg = engine.Config(horizon=h, threshold=k, direction=int(f["expected_direction"]),
                                window=tuple(CFG["trade_window_kst"]), z_lookback=CFG["zscore_lookback_bars"])
            res = {cm: engine.run(values, legs, cfg, costs[cm], hedge_beta=hedge, max_q=CFG["max_contracts_per_leg"])
                   for cm in ("base", "stressed")}
            grid.append({"h": h, "k": k, "res": res})
    return {"legs": legs, "hedge": hedge, "grid": grid}


def select_config(rows: list[dict], min_trades: int, v2: bool) -> tuple[dict, int]:
    """v2: best validation Sharpe among configs with >= min_trades (falls back to all configs when none qualifies,
    which is then rejected for too few trades). v1: best validation Sharpe over all configs."""
    key = lambda r: (r["validation_base"]["sharpe"], r["validation_base"]["net_pnl"])
    eligible = [r for r in rows if r["validation_base"]["n_trades"] >= min_trades]
    pool = eligible if (v2 and eligible) else rows
    return max(pool, key=key), len(eligible)


def period_metrics(trades, days):
    return engine.metrics(trades, day_index(days), CFG["capital_usd_per_strategy"])


def stage_backtest(ctx, fsets, rels, rets) -> dict:
    costs = {k: engine.Costs.from_cfg(v) for k, v in CFG["costs"].items()}
    ev = dsl.Evaluator(ctx["frames"], ctx["index"])
    research_codes = set(ctx["rep_codes"]) | set(ctx["m2_codes"])
    rel_status = {r["relation_id"]: r.get("status") for r in rels["llm_all"]}
    rel_status.update({r["relation_id"]: "STATISTICAL_SCREEN" for r in rels["stat"]})
    rel_status.update({r["relation_id"]: "BRIEF_DEFINED" for r in rels["brief"]})
    bounds = {k: period_bounds(v) for k, v in ctx["days"].items()}
    train_win = ctx["train_mask"] & ctx["window"]
    records, existing, existing_vals, existing_group = [], [], {}, {}
    trial_srs = {g: [] for g in GROUPS}
    order = ["BASELINE", "B0-REL", "B3", "B4", "PROPOSED"]   # conventional first so LLM novelty is checked vs them
    t0 = time.time()
    for g in order:
        for f in fsets["sets"][g]:
            f = dict(f)
            f["group"] = g
            rec = {"factor": f, "group": g, "state_history": [{"state": "GENERATED", "at": now_kst_iso()}]}
            if f.get("kind") == "NETWORK":
                vals, extra = factor_values(ctx, ev, rets, f)
                if vals is None or vals.isna().all() or not extra.get("network_weights_train"):
                    rec.update(state="DATA_UNAVAILABLE", reasons=["not enough training data for network weights"])
                    records.append(rec)
                    continue
                st = {"state": "STATIC_PASSED", "reasons": [], "warnings": [], "parsed_info": extra}
            else:
                # duplicate scope: within the same arm; PROPOSED is additionally checked for novelty against the
                # conventional templates of the same graph (B4) and the baseline. Arms never "claim" factors from
                # each other, so identical conventional factors found by two relation sources both get evaluated.
                scope = {g, "B4", "BASELINE"} if g == "PROPOSED" else {g}
                ex_f = [e for e in existing if e["group"] in scope]
                ex_v = {k: v for k, v in existing_vals.items() if existing_group.get(k) in scope}
                st = static.validate(f, research_codes=research_codes, ev=ev, train_mask=train_win,
                                     existing=ex_f, existing_values=ex_v, relation_status=rel_status,
                                     alignment=fsets["alignment"].get(f["factor_id"]) if f.get("origin") == "LLM"
                                     else None)
                vals = st.pop("values", None)
            rec["static"] = {k: v for k, v in st.items() if k != "values"}
            if st["state"] != "STATIC_PASSED":
                rec.update(state=st["state"], reasons=st["reasons"])
                rec["state_history"].append({"state": st["state"], "at": now_kst_iso()})
                records.append(rec)
                continue
            existing.append(f)
            existing_vals[f["factor_id"]] = vals
            existing_group[f["factor_id"]] = g
            # ---------------- statistical validation (training only)
            out = evaluate_factor(ctx, f, vals, rets, costs)
            legs, hedge = out["legs"], out["hedge"]
            h0 = int(f.get("prediction_horizon", 6))
            fwd = engine.forward_return(legs, ctx["index"], h0, hedge)
            z = engine.rolling_z(vals, CFG["zscore_lookback_bars"])
            ic_tr = stats.ic_nonoverlap(z, fwd, train_win, h0)
            sv = {"ic_train": ic_tr, "horizon_for_ic": h0}
            dir_t = (ic_tr["ic_t"] or 0) * f["expected_direction"]
            if f["factor_category"] in ("RELATIVE_VALUE", "CALENDAR_SPREAD") and f["target"]["type"] == "pair":
                la, lb = f["target"]["long_leg"], f["target"]["short_leg"]
                lp = pd.DataFrame({c: np.log(ev.field(c, "px")) for c in (la, lb)})
                sv["cointegration_train"] = stats.cointegration(lp[la][ctx["train_mask"]], lp[lb][ctx["train_mask"]])
                adf = sv["cointegration_train"].get("adf_pvalue")
                stat_ok = (adf is not None and adf < 0.10) or dir_t > 2
                stat_reason = f"spread ADF p={adf} and direction-adjusted IC t={dir_t:.2f}"
            elif f["target"]["type"] == "single" and f["factor_category"] == "LEAD_LAG":
                stat_ok = dir_t > 0
                stat_reason = f"direction-adjusted IC t={dir_t:.2f} on training"
            else:
                stat_ok = dir_t > 0
                stat_reason = f"direction-adjusted IC t={dir_t:.2f} on training"
            rec["statistical"] = sv
            # ---------------- grid on train / validation (holdout untouched)
            rows = []
            for gr in out["grid"]:
                row = {"h": gr["h"], "k": gr["k"]}
                for cm in ("base", "stressed"):
                    tr_all = gr["res"][cm].trades
                    for per in ("train", "validation"):
                        row[f"{per}_{cm}"] = period_metrics(slice_trades(tr_all, bounds[per]), ctx["days"][per])
                rows.append(row)
                trial_srs[g].append(row["validation_base"]["daily_sr"])
            # v2 selection: best validation Sharpe AMONG configs with >= min trades (v1 picked the best config first and
            # then rejected it if it had too few trades, even when other configs traded enough)
            best, n_elig = select_config(rows, CFG["min_trades_for_selection"],
                                         CFG.get("version") == "v2")
            rec["selection_pool"] = {"eligible_configs": n_elig, "total_configs": len(rows)}
            rec["grid"] = [{"h": r["h"], "k": r["k"], "train_sharpe": r["train_base"]["sharpe"],
                            "val_sharpe": r["validation_base"]["sharpe"], "val_trades": r["validation_base"]["n_trades"],
                            "val_net": r["validation_base"]["net_pnl"], "val_gross": r["validation_base"]["gross_pnl"],
                            "val_net_stressed": r["validation_stressed"]["net_pnl"]} for r in rows]
            rec["selected_config"] = {"horizon_bars": best["h"], "threshold_z": best["k"],
                                      "direction": f["expected_direction"]}
            rec["train"] = {"base": best["train_base"], "stressed": best["train_stressed"]}
            rec["validation"] = {"base": best["validation_base"], "stressed": best["validation_stressed"]}
            vb, vs = best["validation_base"], best["validation_stressed"]
            if not stat_ok:
                state, reasons = "STATISTICAL_REJECTED", [stat_reason]
            elif vb["n_trades"] < CFG["min_trades_for_selection"]:
                state, reasons = "STATISTICAL_REJECTED", [f"only {vb['n_trades']} validation trades "
                                                          f"(< {CFG['min_trades_for_selection']})"]
            elif vb["net_pnl"] <= 0 or vb["sharpe"] <= 0:
                if vb["gross_pnl"] > 0:
                    state, reasons = "COST_REJECTED", [f"validation gross {vb['gross_pnl']:.0f} USD > 0 but net "
                                                       f"{vb['net_pnl']:.0f} USD after base costs"]
                else:
                    state, reasons = "STATISTICAL_REJECTED", [f"best validation config net {vb['net_pnl']:.0f} USD, "
                                                              f"Sharpe {vb['sharpe']:.2f}"]
            elif vs["net_pnl"] <= 0:
                state, reasons = "COST_REJECTED", [f"validation net turns {vs['net_pnl']:.0f} USD under stressed costs"]
            else:
                state, reasons = "VALIDATION_PASSED", [stat_reason]
            rec.update(state=state, reasons=reasons)
            rec["state_history"].append({"state": state, "at": now_kst_iso()})
            rec["_best_res"] = next(gr["res"] for gr in out["grid"] if gr["h"] == best["h"] and gr["k"] == best["k"])
            rec["_values"] = vals
            rec["_fwd_best"] = engine.forward_return(legs, ctx["index"], best["h"], hedge)
            records.append(rec)
    elapsed = time.time() - t0
    # ---------------- walk-forward inside the development period (train + validation only)
    wf = walk_forward(ctx, records, bounds)
    # ---------------- freeze, then open the holdout once
    frozen = []
    for rec in records:
        if rec["state"] != "VALIDATION_PASSED":
            continue
        spec = {"factor_id": rec["factor"]["factor_id"], "expr": rec["factor"].get("factor_calculation"),
                "target": rec["factor"]["target"], "config": rec["selected_config"]}
        rec["strategy"] = {"strategy_id": f"STR-{rec['factor']['factor_id']}", "version": 1,
                           "frozen_at": now_kst_iso(),
                           "spec_sha256": hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()}
        frozen.append(spec)
    write_json(B / "frozen_before_holdout.json", {"frozen_at": now_kst_iso(), "strategies": frozen})
    holdout_log = {"opened_at": now_kst_iso(), "n_strategies_evaluated": len(frozen),
                   "rule": "evaluated exactly once with frozen configs; no strategy changed afterwards"}
    for rec in records:
        if "_best_res" not in rec:
            continue
        res = rec["_best_res"]
        if rec["state"] == "VALIDATION_PASSED":
            ob = period_metrics(slice_trades(res["base"].trades, bounds["oos"]), ctx["days"]["oos"])
            os_ = period_metrics(slice_trades(res["stressed"].trades, bounds["oos"]), ctx["days"]["oos"])
            rec["oos"] = {"base": ob, "stressed": os_}
            if ob["net_pnl"] > 0 and os_["net_pnl"] > 0 and ob["n_trades"] > 0:
                st = "OOS_PASSED"
                rr = ["holdout net positive under base and stressed costs (awaiting operator DEMO approval)"]
            elif ob["gross_pnl"] > 0 and ob["net_pnl"] <= 0:
                st, rr = "COST_REJECTED", [f"holdout gross {ob['gross_pnl']:.0f} > 0 but net {ob['net_pnl']:.0f}"]
            else:
                st, rr = "OOS_REJECTED", [f"holdout net {ob['net_pnl']:.0f} USD over {ob['n_trades']} trades"]
            rec.update(state=st, reasons=rr)
            rec["state_history"].append({"state": st, "at": now_kst_iso()})
            h = rec["selected_config"]["horizon_bars"]
            oos_win = ctx["oos_mask"] & ctx["window"]
            rec["ic_oos"] = stats.ic_nonoverlap(res["base"].zscore, rec["_fwd_best"], oos_win, h)
        h = rec["selected_config"]["horizon_bars"]
        rec["ic_validation"] = stats.ic_nonoverlap(res["base"].zscore, rec["_fwd_best"],
                                                   ctx["validation_mask"] & ctx["window"], h)
    return {"records": records, "trial_srs": trial_srs, "walk_forward": wf, "holdout_log": holdout_log,
            "elapsed_s": round(elapsed, 1), "bounds": {k: [str(v[0]), str(v[1])] if v else None
                                                         for k, v in bounds.items()}}


def walk_forward(ctx, records, bounds) -> dict:
    """Monthly folds inside train+validation. For each fold month M (from the 3rd dev month), each arm picks its
    single best factor-config by net Sharpe on all dev data before M, then trades M. No holdout data is used."""
    dev_days = ctx["days"]["train"] + ctx["days"]["validation"]
    months = sorted({pd.Timestamp(d).strftime("%Y-%m") for d in dev_days})
    out = {}
    for g in GROUPS:
        cands = [r for r in records if r["group"] == g and "_best_res" in r]
        folds = []
        for m in months[2:]:
            m_days = [d for d in dev_days if pd.Timestamp(d).strftime("%Y-%m") == m]
            prior = [d for d in dev_days if pd.Timestamp(d).strftime("%Y-%m") < m][:-CFG["split"]["embargo_days"]]
            if not m_days or not prior:
                continue
            pb, mb = period_bounds(prior), period_bounds(m_days)
            best, best_sr = None, -np.inf
            for r in cands:
                mt = period_metrics(slice_trades(r["_best_res"]["base"].trades, pb), prior)
                if mt["n_trades"] >= 10 and mt["sharpe"] > best_sr:
                    best, best_sr = r, mt["sharpe"]
            if best is None:
                folds.append({"month": m, "picked": None, "net_pnl": 0.0, "n_trades": 0})
                continue
            mt = period_metrics(slice_trades(best["_best_res"]["base"].trades, mb), m_days)
            folds.append({"month": m, "picked": best["factor"]["factor_id"], "prior_sharpe": best_sr,
                          "net_pnl": mt["net_pnl"], "gross_pnl": mt["gross_pnl"], "n_trades": mt["n_trades"],
                          "sharpe": mt["sharpe"]})
        out[g] = {"folds": folds, "net_pnl": float(sum(f["net_pnl"] for f in folds)),
                  "n_trades": int(sum(f["n_trades"] for f in folds))}
    return out


# =============================================================================================== registry
def stage_registry(ctx, rels, fsets, bt, layer_out, t_start) -> dict:
    records = bt["records"]
    tdir = B / "trades"
    tdir.mkdir(parents=True, exist_ok=True)
    fac_out, strategies = [], []
    group_summary = {}
    for rec in records:
        f = rec["factor"]
        row = {**{k: v for k, v in f.items()}, "state": rec["state"], "reasons": rec.get("reasons", []),
               "state_history": rec["state_history"], "static": rec.get("static"),
               "statistical": rec.get("statistical"), "grid": rec.get("grid"),
               "selected_config": rec.get("selected_config"), "train": rec.get("train"),
               "validation": rec.get("validation"), "oos": rec.get("oos"), "ic_validation": rec.get("ic_validation"),
               "ic_oos": rec.get("ic_oos"), "strategy": rec.get("strategy")}
        if "_best_res" in rec:
            res = rec["_best_res"]["base"]
            tr = res.trades
            if not tr.empty:
                tr = tr.copy()
                tr["period"] = np.select(
                    [pd.to_datetime(tr["entry_time"]) < pd.Timestamp(bt["bounds"]["validation"][0]),
                     pd.to_datetime(tr["entry_time"]) < pd.Timestamp(bt["bounds"]["oos"][0])],
                    ["train", "validation"], default="oos")
                # holdout trades are only stored for strategies that were frozen before the holdout opened
                if rec.get("strategy") is None:
                    tr = tr[tr["period"] != "oos"]
                recs = json.loads(tr.to_json(orient="records", date_format="iso"))
                write_json(tdir / f"{safe_name(f['factor_id'])}.json", recs)
                row["n_trades_stored"] = len(recs)
        fac_out.append(row)
        if rec.get("strategy"):
            strategies.append({**rec["strategy"], "factor_id": f["factor_id"], "group": rec["group"],
                               "config": rec["selected_config"], "target": f["target"], "state": rec["state"],
                               "relation_ids": f.get("relation_ids", []),
                               "source_references": f.get("source_references", [])})
    days_oos = ctx["days"]["oos"]
    for g in GROUPS:
        recs = [r for r in records if r["group"] == g]
        n_gen = len(recs)
        by_state = {}
        for r in recs:
            by_state[r["state"]] = by_state.get(r["state"], 0) + 1
        passed = [r for r in recs if r.get("strategy")]
        # equal-weight portfolio of strategies frozen before the holdout
        port = {}
        for per in ("validation", "oos"):
            days = ctx["days"][per]
            total = pd.Series(0.0, index=day_index(days))
            gross = pd.Series(0.0, index=day_index(days))
            for r in passed:
                trs = slice_trades(r["_best_res"]["base"].trades, period_bounds(days))
                total = total.add(engine.daily_pnl(trs, day_index(days), "net"), fill_value=0)
                gross = gross.add(engine.daily_pnl(trs, day_index(days), "gross"), fill_value=0)
            cap = CFG["capital_usd_per_strategy"] * max(len(passed), 1)
            rr = total / cap
            port[per] = {"n_strategies": len(passed), "net_pnl": float(total.sum()), "gross_pnl": float(gross.sum()),
                         "sharpe": float(rr.mean() / rr.std() * np.sqrt(252)) if rr.std() > 0 else 0.0,
                         "daily": [{"date": str(d.date()), "net": float(v)} for d, v in total.items()]}
        best = max(passed, key=lambda r: r["validation"]["base"]["sharpe"], default=None)
        dsr = None
        if best is not None:
            vb = best["validation"]["base"]
            dsr = dsrmod.deflated(vb["daily_sr"], vb["n_days"], vb["daily_skew"], vb["daily_kurt"], bt["trial_srs"][g])
            ob = best["oos"]["base"]
            dsr["oos_psr_vs_0"] = dsrmod.psr(ob["daily_sr"], 0.0, ob["n_days"], ob["daily_skew"], ob["daily_kurt"])
        llm_cost = fsets["llm_meta"]["PROPOSED"]["cost_usd"] if g == "PROPOSED" else None
        # pair-spread and single-product strategies are separate trading books (never forced into one portfolio)
        books = {}
        for book, test in (("PAIR", lambda r: r["factor"]["target"]["type"] == "pair"),
                           ("SINGLE", lambda r: r["factor"]["target"]["type"] != "pair")):
            sub = [r for r in passed if test(r)]
            bk = {"n_strategies": len(sub), "n_factors": sum(1 for r in recs if test(r))}
            for per in ("validation", "oos"):
                days = ctx["days"][per]
                tot = pd.Series(0.0, index=day_index(days))
                for r in sub:
                    tot = tot.add(engine.daily_pnl(slice_trades(r["_best_res"]["base"].trades, period_bounds(days)),
                                                   day_index(days), "net"), fill_value=0)
                bk[f"{per}_net"] = float(tot.sum())
            books[book] = bk
        group_summary[g] = {
            "description": GROUP_DESC[g], "n_factors": n_gen, "by_state": by_state,
            "n_trials": len(bt["trial_srs"][g]),
            "static_pass_rate": (sum(1 for r in recs if r.get("static", {}).get("state") == "STATIC_PASSED") / n_gen)
            if n_gen else None,
            "duplicate_rate": (by_state.get("DUPLICATE", 0) / n_gen) if n_gen else None,
            "validation_pass": len(passed),
            "oos_pass": sum(1 for r in recs if r["state"] == "OOS_PASSED"),
            "portfolio": port, "best_validated": None if best is None else {
                "factor_id": best["factor"]["factor_id"], "config": best["selected_config"],
                "validation": best["validation"]["base"], "oos": best["oos"]["base"],
                "oos_stressed": best["oos"]["stressed"], "dsr": dsr},
            "books": books,
            "walk_forward_dev": bt["walk_forward"].get(g), "llm_generation_cost_usd": llm_cost,
            "llm_cost_per_factor_usd": (llm_cost / n_gen) if llm_cost and n_gen else None,
        }
    lineage = build_lineage(rels, fac_out, strategies)
    summary = {"generated_at": now_kst_iso(), "runtime_s": round(time.time() - t_start, 1),
               "context": context_summary(ctx), "config": CFG, "groups": group_summary,
               "holdout": bt["holdout_log"], "relations": {
                   "llm_total": len(rels["llm_all"]), "llm_usable": len(rels["llm"]),
                   "brief_usable": len(rels["brief_usable"]), "statistical": len(rels["stat"]),
                   "llm_status_counts": _counts([r["status"] for r in rels["llm_all"]])},
               "llm_meta": {"relations": rels["llm_meta"], "factors": fsets["llm_meta"]},
               "comparisons": comparisons(group_summary), "temporal_integrity": TEMPORAL,
               "run_version": CFG.get("version", "v1"),
               "run_type": ("RETROSPECTIVE_AUDIT: re-evaluation on the already-opened 2026-10-23..11-27 holdout after validator/sizing/stress fixes; not an independent test" if CFG.get("version") == "v2" else "INITIAL_RUN")}
    write_json(F / "registry.json", fac_out)
    write_json(B / "strategies.json", strategies)
    write_json(B / "experiment_summary.json", summary)
    write_json(G / "lineage.json", lineage)
    write_json(G / "relations_all.json", {"llm": rels["llm_all"], "brief": rels["brief"], "statistical": rels["stat"]})
    return summary


def _counts(xs):
    out = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


def comparisons(gs: dict) -> list[dict]:
    def oos(g):
        b = gs[g]["best_validated"]
        return None if b is None else b["oos"]["net_pnl"]
    rows = []
    for a, b, q in (("B0-REL", "B4", "LLM economic graph vs statistical relations (conventional factors)"),
                    ("B3", "B4", "LLM economic graph vs human-defined relations (conventional factors)"),
                    ("B4", "PROPOSED", "LLM-generated factors vs conventional factors (same LLM graph)"),
                    ("BASELINE", "PROPOSED", "Proposed vs own-momentum baseline")):
        rows.append({"question": q, "a": a, "b": b,
                     "a_portfolio_oos_net": gs[a]["portfolio"]["oos"]["net_pnl"],
                     "b_portfolio_oos_net": gs[b]["portfolio"]["oos"]["net_pnl"],
                     "a_best_oos_net": oos(a), "b_best_oos_net": oos(b),
                     "a_wf_dev_net": (gs[a]["walk_forward_dev"] or {}).get("net_pnl"),
                     "b_wf_dev_net": (gs[b]["walk_forward_dev"] or {}).get("net_pnl"),
                     "a_validation_pass": gs[a]["validation_pass"], "b_validation_pass": gs[b]["validation_pass"]})
    return rows


def build_lineage(rels, factors, strategies) -> dict:
    nodes, edges = [], []
    ev_ids = {e["id"] for e in evidence.all_evidence()}
    for e in evidence.all_evidence():
        nodes.append({"id": e["id"], "type": "Evidence", "label": e["title"][:48], "access": e.get("access")})
    rel_all = [(r, "LLM") for r in rels["llm_all"]] + [(r, "BRIEF") for r in rels["brief"]] + \
              [(r, "STAT") for r in rels["stat"]]
    prods = set()
    for r, origin in rel_all:
        rid = r["relation_id"]
        nodes.append({"id": f"M:{rid}", "type": "Mechanism", "label": f"{rid} {r['relationship_type']}",
                      "origin": origin, "status": r.get("status"), "text": r.get("economic_mechanism")})
        for k in ("source_product", "target_product"):
            code = r[k].replace(":M2", "_M2")
            prods.add(code)
            edges.append({"source": f"P:{code}", "target": f"M:{rid}", "type": "PRODUCT_MECHANISM"})
        for e in r.get("supporting_evidence", []) or []:
            if e in ev_ids:
                edges.append({"source": e, "target": f"M:{rid}", "type": "EVIDENCE"})
    for p in sorted(prods):
        nodes.append({"id": f"P:{p}", "type": "Product", "label": p})
    strat_by_f = {s["factor_id"]: s for s in strategies}
    for f in factors:
        fid = f["factor_id"]
        nodes.append({"id": f"H:{fid}", "type": "Hypothesis", "label": (f.get("hypothesis") or "")[:60]})
        nodes.append({"id": f"F:{fid}", "type": "Factor", "label": fid, "state": f["state"], "group": f["group"]})
        nodes.append({"id": f"V:{fid}", "type": "Validation", "label": f["state"], "state": f["state"]})
        for rid in f.get("relation_ids") or []:
            edges.append({"source": f"M:{rid}", "target": f"H:{fid}", "type": "MECHANISM_HYPOTHESIS"})
        for e in f.get("source_references") or []:
            if e in ev_ids:
                edges.append({"source": e, "target": f"H:{fid}", "type": "EVIDENCE"})
        edges.append({"source": f"H:{fid}", "target": f"F:{fid}", "type": "HYPOTHESIS_FACTOR"})
        edges.append({"source": f"F:{fid}", "target": f"V:{fid}", "type": "FACTOR_VALIDATION"})
        if fid in strat_by_f:
            s = strat_by_f[fid]
            nodes.append({"id": f"S:{s['strategy_id']}", "type": "Strategy", "label": s["strategy_id"],
                          "state": s["state"]})
            edges.append({"source": f"V:{fid}", "target": f"S:{s['strategy_id']}", "type": "VALIDATION_STRATEGY"})
    return {"nodes": nodes, "edges": edges}


# =============================================================================================== main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--force-llm", action="store_true", help="regenerate LLM relations/factors (new API calls)")
    a = ap.parse_args(argv)
    t0 = time.time()
    ctx = build_context()
    write_json(G / "context.json", context_summary(ctx))
    print("context", context_summary(ctx)["split"], flush=True)
    rels = stage_relations(ctx, force_llm=a.force_llm)
    rets, logpx = returns_panel(ctx)
    stat_layer = layers.statistical_layer(rets[ctx["rep_codes"]], logpx[ctx["rep_codes"]], ctx["train_mask"])
    rels["stat"] = stat_relations(stat_layer, max(len(rels["llm"]), 5))
    pairs = set()
    for r in rels["llm"] + rels["brief_usable"] + rels["stat"]:
        s, t = r["source_product"], r["target_product"]
        pairs.add((s, t))
        pairs.add((t, s))
    market = ctx["reps"].get("SP500")
    pred = layers.predictive_layer(rets, ctx["train_mask"], ctx["validation_mask"], market, sorted(pairs))
    write_json(G / "statistical_layer.json", stat_layer)
    write_json(G / "predictive_layer.json", pred)
    print(f"relations llm={len(rels['llm'])} brief={len(rels['brief_usable'])} stat={len(rels['stat'])}", flush=True)
    fsets = build_factor_sets(ctx, rels, rels["stat"], force_llm=a.force_llm)
    print({g: len(v) for g, v in fsets["sets"].items()}, flush=True)
    bt = stage_backtest(ctx, fsets, rels, rets)
    summary = stage_registry(ctx, rels, fsets, bt, {"stat": stat_layer, "pred": pred}, t0)
    print(json.dumps({g: {k: v for k, v in s.items() if k in ("by_state", "validation_pass", "oos_pass")}
                      for g, s in summary["groups"].items()}, indent=1), flush=True)


if __name__ == "__main__":
    main()
