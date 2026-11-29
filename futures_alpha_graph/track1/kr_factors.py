"""Track 1 (domestic) — computability of the 43 existing factors and recoverability of the paper's 40 factors on the
KRX panel (data.go.kr), with the prefix-invariance look-ahead test. No performance is computed here, no LLM calls.

  python -m futures_alpha_graph.track1.kr_factors
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from futures_alpha_graph.factors import dsl, paper_factors
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

KR = ARTIFACTS / "track1_dataset" / "kr"
T1 = ARTIFACTS / "track1_dataset"
REP = PKG / "reports" / "track1_dataset_audit"
KR_COLUMNS = {"close", "open", "high", "low", "volume", "amount", "return", "spot", "basis", "premium_discount",
              "open_interest", "second_contract"}


def frames(panel: pd.DataFrame, elig: pd.DataFrame, role: str = "MAIN") -> tuple[dict, dict]:
    """DSL frames for one role; product codes K001.. (DSL codes must be A-Z0-9). Values only where the series is
    PIT-eligible on that date are kept for scoring; history is kept for warm-up."""
    p = panel[(panel.contract_role == role) & (panel.quality_status == "OK")]
    names = sorted(p["product"].unique())
    code = {n: f"K{i:03d}" for i, n in enumerate(names)}
    out = {}
    for n, g in p.groupby("product"):
        g = g.sort_values("date")
        r = g["return"].fillna(0.0)
        idx_px = g.close.iloc[0] * np.exp(r.cumsum())             # point-in-time same-contract return index
        k = (idx_px / g.close).to_numpy()
        f = pd.DataFrame({"start_utc": g.date.dt.tz_localize("UTC").to_numpy(), "open": g.open.to_numpy(), "high": g.high.to_numpy(),
                          "low": g.low.to_numpy(), "close": g.close.to_numpy(), "volume": g.volume.to_numpy(), "amount": g.amount.to_numpy()})
        f["adj_close"] = idx_px.to_numpy()
        f["adj_open"], f["adj_high"], f["adj_low"] = f.open * k, f.high * k, f.low * k
        f["ret"] = g["return"].to_numpy()
        out[code[n]] = f
    return out, code


def computability(panel: pd.DataFrame, elig: pd.DataFrame) -> list[dict]:
    fr, code = frames(panel, elig)
    idx = pd.DatetimeIndex(sorted(set().union(*[set(f.start_utc) for f in fr.values()])))
    inv = {v: k for k, v in code.items()}
    E = elig[[c for c in elig.columns if c.endswith(":MAIN")]].rename(columns=lambda c: code.get(c[:-5]))
    E = E.reindex(index=idx.tz_localize(None), columns=list(fr)).fillna(False).set_index(idx)
    cut = idx[int(len(idx) * 0.6)]
    b2 = read_json(ARTIFACTS / "paper" / "llm_factors_B2_daily.json", {}).get("factors", [])
    facs = [("B0", f) for f in paper_factors.b0_daily()] + [("B1", f) for f in paper_factors.b1_audit()] + [("B2", f) for f in b2]
    pilot = pd.read_csv(T1 / "quality" / "factor_pilot.csv")
    ok43 = set(pilot.loc[pilot.pilot_status == "COMPUTED", "factor_id"])
    out = []
    ev = dsl.Evaluator(fr, idx)
    trunc = {c: f[f.start_utc <= cut] for c, f in fr.items()}
    ev2 = dsl.Evaluator(trunc, idx[idx <= cut])
    for grp, f in facs:
        expr = f.get("expr")
        rec = {"group": grp, "factor_id": f["factor_id"], "in_phase1_43": f["factor_id"] in ok43}
        if not expr:
            out.append(rec | {"kr_status": "NOT_COMPUTED_NO_EXPRESSION"})
            continue
        try:
            sc = pd.DataFrame({c: ev.eval(dsl.parse(paper_factors.instantiate(expr, c))) for c in fr})
        except Exception as e:
            out.append(rec | {"kr_status": "EVALUATION_ERROR", "error": str(e)[:120]})
            continue
        v = sc.where(E)
        per = v.notna().sum(axis=1)
        try:
            sc2 = pd.DataFrame({c: ev2.eval(dsl.parse(paper_factors.instantiate(expr, c))) for c in fr if not trunc[c].empty})
            a = sc.loc[sc2.index, sc2.columns]
            leak = bool((((a - sc2).abs() > 1e-9 * (1 + a.abs())) & a.notna() & sc2.notna()).any().any())
        except Exception:
            leak = None
        out.append(rec | {"kr_status": "COMPUTED", "finite_share_of_eligible": round(float(v.notna().sum().sum() / max(E.sum().sum(), 1)), 3),
                          "median_products_with_value_per_date": float(per[per > 0].median()) if (per > 0).any() else 0.0,
                          "dates_with_ge_40_products": int((per >= 40).sum()),
                          "uses_amount": "amt(" in expr, "amount_is_measured": True,
                          "lookahead_prefix_test": "ERROR" if leak is None else ("FAIL" if leak else "PASS")})
    return out


def paper40(panel: pd.DataFrame) -> pd.DataFrame:
    dep = pd.read_csv(REP / "PAPER_FACTOR_DEPENDENCIES.csv")
    ok = panel[(panel.quality_status == "OK") & (panel.contract_role == "MAIN")]
    cov = {"close": 1.0, "open": float(ok.open.notna().mean()), "high": float(ok.high.notna().mean()), "low": float(ok.low.notna().mean()),
           "volume": 1.0, "amount": float((ok.amount > 0).mean()), "spot": float(ok.spot_price.notna().mean()),
           "basis": float(ok.basis.notna().mean()), "premium_discount": float(ok.futures_premium_discount.notna().mean()),
           "return": float(ok["return"].notna().mean()), "futuresname": 1.0,
           "price_unspecified": 1.0}   # paper does not say which price; close/settlement/spot all exist -> formula ambiguity, not data
    rows = []
    for r in dep.itertuples():
        need = [c.strip() for c in str(r.required_columns).split(";") if c.strip() and c.strip() != "nan"]
        missing = [c for c in need if c not in cov]
        low = [c for c in need if c in cov and cov[c] < 0.9]
        data_ok = not missing and not low
        formula = str(r.formula_published)
        if data_ok and "price_unspecified" in need and "text description" in formula and r.previous_status not in ("NOT_REPRODUCIBLE", "UNKNOWN"):
            cls = "DATA_COMPLETE_FORMULA_FROM_TEXT (VARIANT risk: price field not specified in the paper)"
        elif not data_ok:
            cls = "DATA_MISSING: " + ",".join(missing + low)
        elif r.previous_status in ("NOT_REPRODUCIBLE", "UNKNOWN") or formula.lower().startswith("no"):
            cls = "DATA_COMPLETE_FORMULA_UNPUBLISHED"
        elif "text description" in formula:
            cls = "DATA_COMPLETE_FORMULA_FROM_TEXT (VARIANT risk: paper code not published)"
        else:
            cls = "DATA_COMPLETE"
        rows.append({"row_in_table_b1": r.row_in_table_b1, "abbr": r.abbr, "required_columns": r.required_columns,
                     "phase1_recovery_class": r.recovery_class, "phase1_previous_status": r.previous_status,
                     "kr_column_coverage_min": min([cov.get(c, 0.0) for c in need]) if need else None, "kr_class": cls})
    return pd.DataFrame(rows), cov


def main():
    panel = pd.read_parquet(KR / "kr_panel.parquet")
    elig = pd.read_parquet(KR / "kr_pit_eligibility.parquet")
    comp = pd.DataFrame(computability(panel, elig))
    comp.to_csv(REP / "KR_FACTOR_COMPUTABILITY.csv", index=False, encoding="utf-8")
    p40, cov = paper40(panel)
    p40.to_csv(REP / "KR_PAPER40_RECOVERY.csv", index=False, encoding="utf-8")
    s = {"generated_at": now_kst_iso(), "factors_43_computed": int(((comp.kr_status == "COMPUTED") & comp.in_phase1_43).sum()),
         "factors_43_lookahead_pass": int(((comp.lookahead_prefix_test == "PASS") & comp.in_phase1_43).sum()),
         "status_counts": comp.kr_status.value_counts().to_dict(),
         "paper40_classes": p40.kr_class.str.split(":").str[0].str.split(" ").str[0].value_counts().to_dict(),
         "kr_column_coverage_main_ok_rows": cov, "llm_calls": 0}
    write_json(KR / "kr_factors.json", s)
    print(s)


if __name__ == "__main__":
    main()
