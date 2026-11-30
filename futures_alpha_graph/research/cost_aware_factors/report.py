"""Cost-aware factors — verdict (pre-registered mapping) and RESEARCH_PROTOCOL.json.

  python -m futures_alpha_graph.research.cost_aware_factors.report
The narrative reports (FINAL_REPORT.md etc.) quote the numbers written here and in the CSV/JSON outputs.
"""
from __future__ import annotations

import hashlib
import json

from futures_alpha_graph.research.cost_aware_factors import protocol
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json

OUT = ARTIFACTS / "cost_aware_factors"
REP = PKG / "reports" / "cost_aware_factors"


def p_of(x):
    return None if not isinstance(x, dict) else x.get("p_one_sided", x.get("p"))


def main():
    cfg = protocol.load(require_frozen=True)
    t = read_json(REP / "HYPOTHESIS_TESTS.json", {})
    sel = read_json(OUT / "selection.json", {})
    nh = read_json(OUT / "nh_feasibility.json", {})
    port = sel.get("portfolio", {})
    candidate = bool(port.get("candidate"))
    rc = (t.get("reality_check_P0_C3") or {}).get("p_value")
    dsr = port.get("deflated_sharpe")
    mt_pass = (dsr is not None and dsr > 0.95) or (rc is not None and rc < 0.05)
    picks = nh.get("picks", [])
    nh_ok = candidate and any((p.get("net_sharpe_C3_integer_100M") or -9) > 0 and p.get("basis") == "SELECTED" for p in picks)
    hyp = {"H1": p_of((t.get("H1") or {}).get("primary_gross_sharpe_ITT")),
           "H2": p_of((t.get("H2") or {}).get("primary_net_sharpe_C3_P0_ITT")),
           "H3": p_of((t.get("H3") or {}).get("net_sharpe_C3_P2_valid")),
           "H4_spearman": ((t.get("H4") or {}).get("spearman_autocorr_vs_net_sharpe") or {}).get("p"),
           "H4_P2_vs_P0": p_of((t.get("H4") or {}).get("P2_vs_P0")),
           "H4_P1_20_vs_P0": p_of((t.get("H4") or {}).get("P1_20_vs_P0")),
           "H5": (t.get("H5") or {}).get("fisher_p_one_sided")}
    rho = ((t.get("H4") or {}).get("spearman_autocorr_vs_net_sharpe") or {}).get("rho")
    supported = {k: (v is not None and v < 0.05 and (k != "H4_spearman" or (rho or 0) > 0)) for k, v in hyp.items()}
    if candidate and mt_pass and nh_ok:
        verdict = "GO — DEMO APPROVAL REQUIRED"
    elif candidate:
        verdict = "CONDITIONAL GO — FORWARD VALIDATION REQUIRED"
    elif any(supported.values()):
        verdict = "RESEARCH ONLY"
    else:
        verdict = "NO-GO"
    v = {"generated_at": now_kst_iso(), "verdict": verdict, "candidate": candidate, "multiple_testing_pass": mt_pass,
         "reality_check_p": rc, "deflated_sharpe_selected": dsr, "nh_integer_feasible_selected": nh_ok,
         "hypothesis_p_values": hyp, "hypothesis_supported_at_5pct": supported, "selected_portfolio": port,
         "summary": ""}
    v["summary"] = (f"Verdict {verdict}: walk-forward selected portfolio net Sharpe {port.get('net_sharpe_C3')} (candidate criteria "
                    f"{'met' if candidate else 'not met'}); hypotheses supported at 5%: {[k for k, s in supported.items() if s] or 'none'}.")
    (REP / "VERDICT.json").write_text(json.dumps(v, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    sha = hashlib.sha256((PKG / "configs" / "cost_aware_factors.json").read_bytes()).hexdigest()
    proto = {"generated_at": now_kst_iso(), "config_file": "configs/cost_aware_factors.json", "config_sha256": sha, "frozen_commit": "f8acca5",
             "protocol": cfg,
             "post_freeze_changes": [
                 "V4 duplicate rule: the first implementation used dsl.canonical (ignores numeric constants, so cumret(X,20) and cumret(X,60) "
                 "were 'duplicates'). Replaced before any performance was computed by identical-AST (constants included) plus |corr| >= 0.999 "
                 "(constant multiple / sign flip), which is what 'mathematically identical' in the protocol and the brief means.",
                 "P4 for single stocks was not wired in the first engine draft (zero weights); implemented as specified (own-history z) before the "
                 "evaluation that produced the reported results.",
                 "IC helper column alignment and hit-rate computation fixed (code errors; no rule changed)."],
             "results": v, "llm_api_cost_usd": 0, "nh_orders": 0, "nh_calls": 0, "paid_data_usd": 0}
    (REP / "RESEARCH_PROTOCOL.json").write_text(json.dumps(proto, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(v, indent=1, default=str)[:2500])


if __name__ == "__main__":
    main()
