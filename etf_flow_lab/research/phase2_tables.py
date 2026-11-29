"""Render Phase 2 result tables (Markdown) straight from the result JSON files, so report numbers are never typed
by hand. Output: reports/phase2_tables.md (included by reference from H3_RESEARCH_REPORT.md / PHASE2_REPORT.md).
"""
from __future__ import annotations

from etf_flow_lab.settings import ARTIFACTS, REPORTS, read_json

RES = ARTIFACTS / "research"


def _f(v, d=3):
    return "—" if v is None else f"{v:,.{d}f}"


def _ci(a, d=3):
    return "—" if not a or a[0] is None else f"[{a[0]:,.{d}f}, {a[1]:,.{d}f}]"


def h3_tables(h: dict) -> list[str]:
    out = ["## H3 (efl-h3-explore-v1) — sample", "",
           f"Rows used {h['audit']['rows_used']} (stock-days); dropped: missing bars {h['audit']['missing']}, "
           f"contract-switch days {h['audit']['excluded_switch']}, |return| > 30% {h['audit']['dropped_abs_ret_gt_30pct']}. "
           f"Dates {h['audit']['date_range'][0]} … {h['audit']['date_range'][1]}.", "",
           "| Cell | stock-days |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in h["audit"]["by_cell"].items()]
    out += ["", "## H3 — difference-in-differences slopes (cluster-robust by date; date-block bootstrap)", "",
            "| Test | y ~ x | β base (control, pre) | β DiD (treat×post) | 95% CI | bootstrap CI | one-sided p (H3 sign) | Holm | n |",
            "|---|---|---|---|---|---|---|---|---|"]
    p1, hm = h.get("one_sided_p_negative", {}), h.get("holm", {})
    for k, t in h["tests"].items():
        yx = t["formula"].split(" + ")[0].replace(" ~ ", " ~ ")
        out.append(f"| {k} | {yx} | {_f(t['beta_base'])} | **{_f(t['beta_did'])}** | {_ci(t['ci95'])} | "
                   f"{_ci(t.get('bootstrap_ci95'))} | {_f(p1.get(k))} | {_f(hm.get(k))} | {t['n']} |")
    out += ["", "## H3 — cell slopes (OLS slope of y on x within each cell)", "",
            "| Relation | control_pre | control_post | treated_pre | treated_post |", "|---|---|---|---|---|"]
    for rel, cells in h["cells"].items():
        out.append(f"| {rel} | " + " | ".join(_f((cells.get(c) or {}).get("slope")) for c in
                                               ("control_pre", "control_post", "treated_pre", "treated_post")) + " |")
    out += ["", "## H3 — strategies vs controls (1 contract per stock-day; auction-print fills = research only)", "",
            "| Strategy | Cell | trades | mean gross bp | 95% CI bp | mean net C3 bp | net C1 KRW | net C3 KRW | net C4 KRW |",
            "|---|---|---|---|---|---|---|---|---|"]
    for k, s in h["strategies"].items():
        for c in ("control_pre", "control_post", "treated_pre", "treated_post"):
            v = s.get(c)
            if v:
                out.append(f"| {k} | {c} | {v['trades']} | {_f(v['mean_gross_bp'], 1)} | "
                           f"{_ci(v['mean_gross_bp_ci95'], 1)} | {_f(v['mean_net_C3_bp'], 1)} | {_f(v['net_C1_krw'], 0)} | "
                           f"{_f(v['net_C3_krw'], 0)} | {_f(v['net_C4_krw'], 0)} |")
    out += ["", f"Verdict object: `{h['verdict']}`", ""]
    return out


def crosscheck_tables(x: dict) -> list[str]:
    n = x.get("nh_cont_1min", {})
    out = ["## Basket-implied contract prices vs NH actual closes", "",
           f"Pairs {n.get('pairs')}; exact match share {_f(n.get('exact_share'))}; within one tick "
           f"{_f(n.get('within_1_tick_share'))}; max |diff| {_f(n.get('max_abs_ticks'), 4)} ticks; "
           f"expired contracts covered: {', '.join(n.get('expired_contracts_checked', []))}.", "",
           "| Contract | pairs | exact | first | last |", "|---|---|---|---|---|"]
    out += [f"| {c} | {r['pairs']} | {r['exact']} | {r['first']} | {r['last']} |"
            for c, r in n.get("by_contract", {}).items()]
    k = x.get("krx_openapi")
    if isinstance(k, dict):
        out += ["", f"Official daily prices ({', '.join(k.get('official_source', []))}): {k['pairs']} basket-date pairs "
                f"over {k.get('contracts')} contracts; exact vs official close {_f(k['exact_close'])}, vs settlement "
                f"{_f(k['exact_settle'])}; of the {n.get('pairs')} NH-checked pairs, "
                f"{k.get('nh_checked_pairs_also_official')} are in the official data and "
                f"{k.get('nh_checked_pairs_official_exact')} match exactly.", ""]
    else:
        out += ["", f"Official price comparison: {k}", ""]
    return out


def h1v2_tables(h: dict) -> list[str]:
    out = [f"## H1-v2 as registered ({h['version']}) — {h['status']}", "",
           f"ETF coverage: {h.get('etf_coverage')}", "",
           "| underlying:y:scenario | n | β r_T | t | β pressure/ADV | t | R² |", "|---|---|---|---|---|---|---|"]
    for k, v in h.get("regressions", {}).items():
        s = k.split(":")[-1]
        if "beta_r_T" in v:
            out.append(f"| {k} | {v['n']} | {_f(v['beta_r_T'])} | {_f(v['t_r_T'], 2)} | "
                       f"{_f(v[f'beta_pressure_adv_{s}'])} | {_f(v[f't_pressure_adv_{s}'], 2)} | {_f(v['r2'])} |")
    out += ["", "| arm:underlying | trades | gross KRW | net C1 KRW | net C3 KRW | net C4 KRW | mean net C3 KRW 95% CI |",
            "|---|---|---|---|---|---|---|"]
    for k, v in h.get("arms", {}).items():
        out.append(f"| {k} | {v['trades']} | {_f(v['gross_krw'], 0)} | {_f(v['net_C1_krw'], 0)} | "
                   f"{_f(v['net_C3_krw'], 0)} | {_f(v['net_C4_krw'], 0)} | {_ci(v['mean_net_C3_ci95'], 0)} |")
    return out + [""]


def h2v2_tables(h: dict) -> list[str]:
    out = [f"## H2-v2 as registered ({h['version']}) — {h['status']}", "",
           "| cell | events | mean Δspread D-4→D-1 (bp) | near-month OI share at D-2 |", "|---|---|---|---|"]
    for c, v in h.get("cells", {}).items():
        out.append(f"| {c} | {int(v['n'])} | {_f(v['mean'], 2)} | {_f(v['oi_D2'])} |")
    out += ["", "| test | n | β treat×post | t | 95% CI (clustered by expiry month) |", "|---|---|---|---|---|"]
    for t in ("T1", "T1_settle", "T2"):
        if t in h:
            v = h[t]
            out.append(f"| {t} | {v['n']} | {_f(v['beta_treat_post'], 3)} | {_f(v['t'], 2)} | {_ci(v['ci95'], 3)} |")
    s = h.get("spread_trade_post_treated")
    if s:
        out += ["", f"Calendar-spread trade (long next / short near, D-4 close → D-1 close, post-treated, 1 lot): "
                f"{s['events']} events, gross {_f(s['gross_krw'], 0)} KRW, net C1 {_f(s['net_C1_krw'], 0)}, "
                f"net C3 {_f(s['net_C3_krw'], 0)}, net C4 {_f(s['net_C4_krw'], 0)} KRW."]
    return out + [""]


def phase3_tables(r: dict) -> list[str]:
    cov = r["etf_coverage"]
    out = [f"# Phase 3 tables ({r['version']}, design sha256 {r['design_sha256'][:12]}…) — EXPLORATORY (RETROSPECTIVE)",
           "", "Generated by research/phase2_tables.py from artifacts/research/phase3_results.json — do not edit by hand.",
           "", f"ETF data: {cov['funds']} funds, {cov['rows']} rows, {cov['first']} … {cov['last']}.", "",
           "| ETF | CU seed | CU observed (gcd of Δshares) | integer-CU share | AUM last (KRW bn) | Σ net creation (KRW bn) |",
           "|---|---|---|---|---|---|"]
    for c, v in cov["cu_seed_vs_observed"].items():
        out.append(f"| {c} | {v['seed']} | {_f(v['observed'], 0)} | {_f(v['integer_share'])} | "
                   f"{_f(cov['aum_last_krw'][c] / 1e9, 1)} | {_f(cov['net_creation_krw_total'][c] / 1e9, 1)} |")
    out += ["", "AUM (순자산총액) alignment — share of fund-days where shares × NAV is within 0.5% / 2% of AUM_t:", "",
            "| alignment | n | within 0.5% | within 2% |", "|---|---|---|---|"]
    out += [f"| {k} | {v['n']} | {_f(v['within_0.5pct'])} | {_f(v['within_2pct'])} |"
            for k, v in cov.get("aum_alignment", {}).items()]
    h = r["h1v2_ext"]
    out += ["", f"## H1-v2 extension arms — verdict: {h['verdict']}", "",
            "Incremental regressions (standardized: bp of the outcome per 1 sd of the regressor; HAC 5):", "",
            "| underlying:y:arm | n | β r_T | t | β pressure | t | one-sided p | Holm | corr(pressure, r_T) |",
            "|---|---|---|---|---|---|---|---|---|"]
    for k, v in h["incremental"].items():
        u, a = k.split(":")[0], k.split(":")[-1]
        if "beta_r_T" in v:
            out.append(f"| {k} | {v['n']} | {_f(v['beta_r_T'], 1)} | {_f(v['t_r_T'], 2)} | {_f(v['beta_p_' + a], 1)} | "
                       f"{_f(v['t_p_' + a], 2)} | {_f(h['one_sided_p'].get(k))} | {_f(h['holm'].get(k))} | "
                       f"{_f(h['corr_with_r_T'].get(u + ':' + a))} |")
    out += ["", "Post-hoc diagnostic (not in the design): adding r_T × time trend.", "",
            "| fit | n | t r_T | t pressure | t r_T×trend |", "|---|---|---|---|---|"]
    for k, v in h["posthoc_time_trend_diagnostic"].items():
        if "t_r_T" in v:
            pk = [x for x in v if x.startswith("t_p_")][0]
            out.append(f"| {k} | {v['n']} | {_f(v['t_r_T'], 2)} | {_f(v[pk], 2)} | {_f(v['t_rT_x_trend'], 2)} |")
    out += ["", "Ex-post creations (never a signal): y ~ r_T + pressure(E2) + creation/ADV.", "",
            "| underlying:y | n | t r_T | t pressure | β creation (bp/sd) | t creation |", "|---|---|---|---|---|---|"]
    for k, v in h["ex_post_flow"].items():
        if "t_r_T" in v:
            out.append(f"| {k} | {v['n']} | {_f(v['t_r_T'], 2)} | {_f(v['t_p_E2_disclosed'], 2)} | "
                       f"{_f(v['beta_creation_adv_ex_post'], 1)} | {_f(v['t_creation_adv_ex_post'], 2)} |")
    out += ["", "Arms (entry 15:01 open, exit 15:33 close, 1 lot):", "",
            "| underlying:arm | trades | hit rate | mean gross bp | mean net C3 bp | net C1 KRW | net C3 KRW | net C4 KRW | "
            "mean net C3 KRW 95% CI |", "|---|---|---|---|---|---|---|---|---|"]
    for k, v in h["arms"].items():
        out.append(f"| {k} | {v['trades']} | {_f(v['hit_rate'], 2)} | {_f(v['mean_gross_bp'], 1)} | "
                   f"{_f(v['mean_net_C3_bp'], 1)} | {_f(v['net_C1_krw'], 0)} | {_f(v['net_C3_krw'], 0)} | "
                   f"{_f(v['net_C4_krw'], 0)} | {_ci(v['mean_net_C3_krw_ci95'], 0)} |")
    out += ["", "Arm minus momentum (E0), net C3 bp per day on days either traded (0 = no trade). A positive value can "
            "come from simply trading fewer losing days.", "",
            "| underlying:arm | days | mean diff bp | 95% CI | days shared with E0 |", "|---|---|---|---|---|"]
    for k, v in h["vs_momentum"].items():
        out.append(f"| {k} | {v['days_either_traded']} | {_f(v['mean_diff_net_C3_bp_per_day'], 1)} | "
                   f"{_ci(v['ci95'], 1)} | {v['same_days_as_momentum']} |")
    x = r["r0_ext"]
    out += ["", f"## R0 extension — verdict: {x['verdict']}", "",
            f"Complete observations by fund: {x['complete_obs_by_fund']}; incomplete rows dropped {x['rows_incomplete']}.",
            "", "| fund | n | leverage | underlying | slope | 95% CI | R² | placebo slope |",
            "|---|---|---|---|---|---|---|---|"]
    for c, v in x["per_fund"].items():
        if "main" in v:
            out.append(f"| {c} | {v['n']} | {v['leverage']} | {v['underlying']} | {_f(v['main']['slope'])} | "
                       f"{_ci(v['main']['ci95'])} | {_f(v['main']['r2'])} | {_f(v['placebo_pre_close']['slope'])} |")
        else:
            out.append(f"| {c} | {v['n']} | | | {v['note']} | | | |")
    out += ["", "| pooled fit (fund FE, SE clustered by date) | n | slope | 95% CI |", "|---|---|---|---|"]
    for k, v in x.items():
        if k.startswith("pooled"):
            out.append(f"| {k} | {v['n']} | {_f(v['slope'])} | {_ci(v['ci95'])} |")
    out += ["", f"NAV source check (PLUS manager NAV vs data.go.kr NAV): {x['nav_source_check_plus']}", ""]
    h3 = r["h3v2"]
    out += [f"## H3-v2 (intensity interaction) — verdict: {h3['verdict']}", "",
            f"n = {h3['n']} treated post-listing stock-days; intensity mean {_f(h3['intensity_mean'])}, "
            f"sd {_f(h3['intensity_sd'])}.", "",
            "| test | formula | β interaction (per 1 sd of I) | 95% CI | one-sided p (H3 sign) | Holm |",
            "|---|---|---|---|---|---|"]
    for k, v in h3["tests"].items():
        out.append(f"| {k} | {v['formula']} | {_f(v['beta_interaction'], 4)} | {_ci(v['ci95'], 4)} | "
                   f"{_f(h3['one_sided_p'][k])} | {_f(h3['holm'][k])} |")
    return out + [""]


def main():
    lines = ["# Phase 2 result tables (generated by research/phase2_tables.py — do not edit by hand)", ""]
    x = read_json(RES / "price_crosscheck.json", {})
    if x:
        lines += crosscheck_tables(x)
    h = read_json(RES / "h3_results.json", {})
    if h.get("tests"):
        lines += h3_tables(h)
    elif h:
        lines += [f"H3: {h.get('verdict')}", ""]
    f = read_json(RES / "phase2_flow_results.json", {})
    if f:
        lines += (h1v2_tables(f["h1v2"]) if "regressions" in f["h1v2"] else [f"- H1-v2: {f['h1v2'].get('status')}", ""])
        lines += (h2v2_tables(f["h2v2"]) if "cells" in f["h2v2"] else [f"- H2-v2: {f['h2v2'].get('status')}", ""])
    (REPORTS / "phase2_tables.md").write_text("\n".join(lines), encoding="utf-8")
    p3 = read_json(RES / "phase3_results.json", {})
    if p3:
        (REPORTS / "phase3_tables.md").write_text("\n".join(phase3_tables(p3)), encoding="utf-8")


if __name__ == "__main__":
    main()
