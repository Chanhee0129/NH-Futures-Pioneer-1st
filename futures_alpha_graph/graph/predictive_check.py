"""Display-only: re-estimate each training-period lead-lag edge on the VALIDATION split (holdout excluded).

  python -m futures_alpha_graph.graph.predictive_check

Writes artifacts/graph/predictive_validation.json. Not used for any factor or strategy selection.
"""
from __future__ import annotations

from futures_alpha_graph.research import pipeline as P
from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso, read_json, write_json
from futures_alpha_graph.validation import stats


def main():
    ctx = P.build_context()
    rets, _ = P.returns_panel(ctx)
    market = ctx["reps"].get("SP500")
    edges = read_json(ARTIFACTS / "graph" / "predictive_layer.json", {}).get("edges", [])
    vm = ctx["validation_mask"]
    out = []
    for e in edges:
        s, t = e["source"], e["target"]
        if s not in rets or t not in rets:
            continue
        m = rets[market] if market in rets and market not in (s, t) else None
        v = stats.lead_lag(rets[s].where(vm), rets[t].where(vm), None if m is None else m.where(vm),
                           k=e.get("k", 3), h=e.get("h", 3))
        same_sign = (v.get("beta_src") is not None and e.get("beta_src") is not None
                     and (v["beta_src"] > 0) == (e["beta_src"] > 0))
        out.append({"source": s, "target": t, "train_t": e.get("t_src"), "train_beta": e.get("beta_src"),
                    "val_t": v.get("t_src"), "val_beta": v.get("beta_src"), "val_n": v.get("n"),
                    "status": "CONFIRMED_IN_VALIDATION" if same_sign and abs(v.get("t_src") or 0) >= 2 else
                              "SAME_SIGN_WEAK" if same_sign else "NOT_CONFIRMED"})
    d = ctx["days"]
    write_json(ARTIFACTS / "graph" / "predictive_validation.json",
               {"generated_at": now_kst_iso(), "train": [str(d["train"][0].date()), str(d["train"][-1].date())],
                "validation": [str(d["validation"][0].date()), str(d["validation"][-1].date())],
                "note": "lead-lag regressions (k=3 source bars -> h=3 forward bars, own lags + US equity factor "
                        "controls, HAC t). Holdout not used. Statistical predictability is not economic causality.",
                "edges": out})
    print(len(out), sum(1 for x in out if x["status"] == "CONFIRMED_IN_VALIDATION"))


if __name__ == "__main__":
    main()
