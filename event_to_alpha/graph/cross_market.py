"""Cross-Market Graph: US Events -> Economic Mechanisms -> US Market Variables -> Korean Futures.

Edge types
  ECONOMIC_HYPOTHESIS            fixed a priori from literature (no coefficient, dashed in the UI)
  OBSERVED_ASSOCIATION           US variable -> KR asset with a coefficient estimated on data (HAC CI), e.g. gap reaction
  VALIDATED_PREDICTIVE_RELATION  only if the walk-forward OOS test of the protocol passes (none is assumed)
Hypothesised directions are for an UP shock (more inflation / stronger growth / more hawkish / risk-on).
"""
from __future__ import annotations

NODES = [
    # layer 1: US financial events (shock types)
    {"id": "EV_INFLATION", "layer": 1, "label": "US inflation news / CPI·PPI·PCE", "shock": "INFLATION"},
    {"id": "EV_GROWTH", "layer": 1, "label": "US growth & labour news / NFP·claims·GDP", "shock": "GROWTH"},
    {"id": "EV_MONETARY", "layer": 1, "label": "Fed decisions, minutes & speakers", "shock": "MONETARY_POLICY"},
    {"id": "EV_OTHER", "layer": 1, "label": "Other market events (geopolitics, fiscal, oil, banks)", "shock": "OTHER"},
    # layer 2: mechanisms
    {"id": "M_RATE_EXPECT", "layer": 2, "label": "Policy-rate expectations (hike/cut)"},
    {"id": "M_INFL_PRESSURE", "layer": 2, "label": "Inflation pressure"},
    {"id": "M_GROWTH_OUTLOOK", "layer": 2, "label": "Growth outlook"},
    {"id": "M_RISK_AVERSION", "layer": 2, "label": "Risk aversion"},
    {"id": "M_USD_LIQUIDITY", "layer": 2, "label": "Global dollar demand"},
    # layer 3: US market variables (panel columns)
    {"id": "US_2Y", "layer": 3, "label": "US 2Y yield", "variable": "us_dy2_bp"},
    {"id": "US_10Y", "layer": 3, "label": "US 10Y yield", "variable": "us_dy10_bp"},
    {"id": "US_SPX", "layer": 3, "label": "S&P 500", "variable": "us_spx_ret"},
    {"id": "US_NDX", "layer": 3, "label": "NASDAQ-100", "variable": "us_ndx_ret"},
    {"id": "US_VIX", "layer": 3, "label": "VIX", "variable": "us_dvix"},
    {"id": "US_DOLLAR", "layer": 3, "label": "Dollar index futures (DX)", "variable": "us_dx_ret"},
    # layer 4: Korean futures
    {"id": "MINI_KOSPI200", "layer": 4, "label": "미니코스피200 선물", "family": "EQUITY_INDEX"},
    {"id": "KTB3", "layer": 4, "label": "3년 국채선물", "family": "RATES"},
    {"id": "KTB10", "layer": 4, "label": "10년 국채선물", "family": "RATES"},
    {"id": "USDKRW", "layer": 4, "label": "미국달러 선물", "family": "FX"},
]

R = {"R01": "Boehm & Kroner (2026, ReStud)", "R02": "Kerssenfischer & Schmeling (2024, JME)",
     "R03": "Bybee, Kelly, Manela & Xiu (2024, JF)", "R04": "Jarociński & Karadi (2020, AEJ:Macro)",
     "R05": "Fung, Lam & Lam (2010, JEF)", "R06": "Han, Hwang & Ryu (2015, Applied Economics)",
     "R10a": "Joo, Seon & Lee (2016, AJFS)"}


def _e(src, dst, mech, direction, refs, note=""):
    return {"edge_id": f"{src}->{dst}", "source_node": src, "target_node": dst, "relation_type": "ECONOMIC_HYPOTHESIS",
            "economic_mechanism": mech, "hypothesized_direction": direction, "estimated_coefficient": None,
            "confidence_interval": None, "holding_horizon": None, "source_evidence_ids": [], "paper_references": refs,
            "counter_evidence_ids": [], "validation_status": "UNVALIDATED_HYPOTHESIS", "available_at": "a priori (protocol e2a-1.0)",
            "note": note}


EDGES = [
    # L1 -> L2
    _e("EV_INFLATION", "M_INFL_PRESSURE", "inflation news raises expected inflation", "+", ["R01", "R02"]),
    _e("EV_INFLATION", "M_RATE_EXPECT", "higher inflation -> expected Fed tightening", "+", ["R01", "R02", "R04"]),
    _e("EV_GROWTH", "M_GROWTH_OUTLOOK", "stronger activity/labour data -> better outlook", "+", ["R01", "R02", "R03"]),
    _e("EV_GROWTH", "M_RATE_EXPECT", "stronger growth -> higher expected policy path", "+", ["R01", "R02"]),
    _e("EV_GROWTH", "M_RISK_AVERSION", "growth scare raises risk aversion", "-", ["R01"], "UP growth lowers risk aversion"),
    _e("EV_MONETARY", "M_RATE_EXPECT", "hawkish surprise raises expected rate path", "+", ["R04", "R02"]),
    _e("EV_MONETARY", "M_RISK_AVERSION", "pure policy tightening tightens financial conditions", "+", ["R04", "R01"],
       "information-effect days (yields and stocks both up) reverse this sign (Jarociński-Karadi)"),
    _e("EV_MONETARY", "M_USD_LIQUIDITY", "tighter Fed -> stronger dollar demand", "+", ["R01"]),
    _e("EV_OTHER", "M_RISK_AVERSION", "market-negative shocks raise risk aversion", "-", ["R02"], "UP = market-supportive"),
    # L2 -> L3
    _e("M_RATE_EXPECT", "US_2Y", "front-end yields price the policy path", "+", ["R04", "R01"]),
    _e("M_RATE_EXPECT", "US_10Y", "term rates follow expected path", "+", ["R01"]),
    _e("M_INFL_PRESSURE", "US_10Y", "inflation compensation in long yields", "+", ["R01"]),
    _e("M_GROWTH_OUTLOOK", "US_SPX", "cash-flow news", "+", ["R01", "R03"]),
    _e("M_GROWTH_OUTLOOK", "US_NDX", "cash-flow news", "+", ["R01"]),
    _e("M_RATE_EXPECT", "US_NDX", "duration-heavy equities fall with higher rates", "-", ["R01"]),
    _e("M_RISK_AVERSION", "US_VIX", "risk aversion raises implied volatility", "+", ["R01"]),
    _e("M_RISK_AVERSION", "US_SPX", "risk aversion lowers equities", "-", ["R01"]),
    _e("M_USD_LIQUIDITY", "US_DOLLAR", "dollar demand", "+", ["R01"]),
    _e("M_RISK_AVERSION", "US_DOLLAR", "safe-haven dollar", "+", ["R01"]),
    # L3 -> L4 (price reaction hypotheses; the gap absorbs most of it — see R06/R10a)
    _e("US_2Y", "KTB3", "global rates spill over to Korean front end (price falls when yields rise)", "-", ["R01"]),
    _e("US_10Y", "KTB10", "global term rates spill over (price falls when yields rise)", "-", ["R01"]),
    _e("US_10Y", "KTB3", "term-rate spillover", "-", ["R01"]),
    _e("US_SPX", "MINI_KOSPI200", "global equity cycle; overnight futures price it before the open", "+", ["R01", "R05", "R06", "R10a"]),
    _e("US_NDX", "MINI_KOSPI200", "tech-heavy KOSPI200 co-moves with Nasdaq", "+", ["R01"]),
    _e("US_VIX", "MINI_KOSPI200", "risk-off lowers EM equities", "-", ["R01"]),
    _e("US_DOLLAR", "USDKRW", "broad dollar strength lifts USD/KRW", "+", ["R01"]),
    _e("US_VIX", "USDKRW", "risk-off weakens KRW", "+", ["R01"]),
    _e("US_2Y", "USDKRW", "US rate rise widens differential, KRW weakens", "+", ["R01"]),
]

NODE_IDS = {n["id"] for n in NODES}
SHOCK_NODE = {n["shock"]: n["id"] for n in NODES if n.get("shock")}
ASSETS = [n["id"] for n in NODES if n["layer"] == 4]


def _adj():
    a = {}
    for e in EDGES:
        a.setdefault(e["source_node"], []).append(e)
    return a


def paths_from(event_node: str) -> list[list[dict]]:
    """All Event -> Mechanism -> US variable -> asset paths (length 3 edges)."""
    adj = _adj()
    out = []
    for e1 in adj.get(event_node, []):
        for e2 in adj.get(e1["target_node"], []):
            for e3 in adj.get(e2["target_node"], []):
                if e3["target_node"] in ASSETS:
                    out.append([e1, e2, e3])
    return out


def path_sign(path: list[dict]) -> int:
    s = 1
    for e in path:
        s *= 1 if e["hypothesized_direction"] == "+" else -1
    return s


def candidates_for_shocks(shock_types: list[str]) -> list[dict]:
    """Assets reachable from today's active shocks, with the hypothesised price-direction for an UP shock.
    Assets with paths of both signs are marked AMBIGUOUS (graph alone cannot sign them)."""
    res = {}
    for st in shock_types:
        node = SHOCK_NODE.get(st)
        if not node:
            continue
        for p in paths_from(node):
            a = p[-1]["target_node"]
            r = res.setdefault(a, {"asset": a, "shocks": set(), "signs": set(), "paths": []})
            r["shocks"].add(st)
            r["signs"].add(path_sign(p))
            r["paths"].append(" -> ".join([p[0]["source_node"]] + [e["target_node"] for e in p]))
    out = []
    for a, r in res.items():
        out.append({"asset": a, "shocks": sorted(r["shocks"]),
                    "hypothesized_sign_for_up_shock": ("+" if r["signs"] == {1} else "-" if r["signs"] == {-1} else "AMBIGUOUS"),
                    "n_paths": len(r["paths"]), "paths": r["paths"][:6]})
    return sorted(out, key=lambda x: x["asset"])


def conditional_hypotheses(shocks: list[dict]) -> list[str]:
    out = []
    for s in shocks:
        st, d = s.get("shock_type"), s.get("direction")
        if st == "INFLATION" and d in ("UP", "DOWN"):
            out.append(f"IF inflation pressure {d} is real THEN US 2Y {'up' if d == 'UP' else 'down'}, KTB futures "
                       f"{'down' if d == 'UP' else 'up'}, USD/KRW {'up' if d == 'UP' else 'down'} (H1); mostly priced by the KRX open")
        if st == "GROWTH" and d in ("UP", "DOWN"):
            out.append(f"IF growth news {d} THEN mini KOSPI200 {'up' if d == 'UP' else 'down'}; KTB "
                       f"{'down (yields up)' if d == 'UP' else 'up (growth scare)'}; USD/KRW {'down' if d == 'UP' else 'up'} (H2)")
        if st == "MONETARY_POLICY" and d in ("UP", "DOWN"):
            out.append(f"IF Fed path {'more hawkish' if d == 'UP' else 'more dovish'} THEN KTB {'down' if d == 'UP' else 'up'}, "
                       f"USD/KRW {'up' if d == 'UP' else 'down'}; equities {'down' if d == 'UP' else 'up'} unless information effect (H3)")
    return out


def validate_graph() -> list[str]:
    errs = []
    for e in EDGES:
        if e["source_node"] not in NODE_IDS or e["target_node"] not in NODE_IDS:
            errs.append(f"unknown node in {e['edge_id']}")
        ls = {n["id"]: n["layer"] for n in NODES}
        if ls[e["target_node"]] != ls[e["source_node"]] + 1:
            errs.append(f"edge skips/back-links layers: {e['edge_id']}")
        if e["relation_type"] == "ECONOMIC_HYPOTHESIS" and e["estimated_coefficient"] is not None:
            errs.append(f"hypothesis edge with coefficient: {e['edge_id']}")
        if not e["paper_references"]:
            errs.append(f"hypothesis edge without reference: {e['edge_id']}")
    if len({e["edge_id"] for e in EDGES}) != len(EDGES):
        errs.append("duplicate edge ids")
    return errs
