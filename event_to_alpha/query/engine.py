"""Quant Query Engine: natural language -> restricted QuerySpec -> fixed Python execution (no generated code).

The LLM (local Qwen3-8B) only fills an enum-constrained JSON spec. If the LLM is unavailable, a deterministic keyword
parser fills the same spec. Results of user queries are always EXPLORATORY (not pre-registered).
"""
from __future__ import annotations

import json
import re

import numpy as np
import pandas as pd
import requests
import statsmodels.api as sm

from event_to_alpha import config as C
from event_to_alpha.graph import cross_market as G

EVENT_FILTERS = {
    "ANY_DAY": "all trading days",
    "CPI": "CPI release mapped to the next KR session", "PPI": "PPI release", "PCE": "PCE release", "NFP": "Employment report",
    "JOBLESS_CLAIMS": "weekly initial claims", "GDP": "GDP release", "FOMC_STATEMENT": "FOMC statement", "FOMC_MINUTES": "FOMC minutes",
    "INFLATION_RELEASE": "CPI or PPI or PCE", "GROWTH_RELEASE": "NFP or GDP or claims",
    "NFP_WEAKER": "NFP first print below previous month's first-print change (labour slowdown, not a consensus surprise)",
    "NFP_STRONGER": "NFP first print above previous",
    "CPI_HOTTER": "CPI m/m first print above previous month's", "CPI_COOLER": "CPI m/m first print below previous month's",
    "US_EQUITY_SELLOFF": "S&P 500 <= -1.0% over the US session(s)", "US_TECH_SELLOFF": "NASDAQ-100 <= -1.5%",
    "US_EQUITY_RALLY": "S&P 500 >= +1.0%", "US_YIELD_SPIKE": "US 2Y +8bp or more", "US_YIELD_DROP": "US 2Y -8bp or less",
    "US_VIX_JUMP": "VIX +3 points or more",
    "LLM_INFLATION_UP": "LLM record: INFLATION UP (news-sample days only)", "LLM_INFLATION_DOWN": "LLM: INFLATION DOWN",
    "LLM_GROWTH_UP": "LLM: GROWTH UP", "LLM_GROWTH_DOWN": "LLM: GROWTH DOWN",
    "LLM_POLICY_HAWKISH": "LLM: MONETARY_POLICY UP", "LLM_POLICY_DOVISH": "LLM: MONETARY_POLICY DOWN",
}
SHOCK_TYPES = ["INFLATION", "GROWTH", "MONETARY_POLICY", "OTHER", "UNKNOWN"]
HOLDING = {"INTRADAY_OPEN_CLOSE": "oc_ret", "PRICED_GAP_DIAGNOSTIC": "gap_ret", "FIVE_DAY_SENSITIVITY": "fwd5_ret"}
DIRECTION_RULES = ["GRAPH_SIGN", "REVERSAL_OF_GAP", "LONG", "SHORT", "NO_TRADE_STUDY_ONLY"]
PORTFOLIO = ["EQUAL_RISK", "SINGLE_ASSET_EACH"]
SPEC_SCHEMA = {
    "type": "object",
    "properties": {
        "event_filter": {"type": "string", "enum": list(EVENT_FILTERS)},
        "shock_type": {"type": "string", "enum": SHOCK_TYPES},
        "universe": {"type": "array", "items": {"type": "string", "enum": C.ASSETS}, "minItems": 1, "maxItems": 4},
        "date_range": {"type": "object", "properties": {"start": {"type": "string"}, "end": {"type": "string"}}, "required": ["start", "end"]},
        "entry_policy": {"type": "string", "enum": ["KRX_OPEN_AUCTION"]},
        "holding_policy": {"type": "string", "enum": list(HOLDING)},
        "direction_rule": {"type": "string", "enum": DIRECTION_RULES},
        "cost_model": {"type": "string", "enum": list(C.COST_MODELS)},
        "portfolio_policy": {"type": "string", "enum": PORTFOLIO},
    },
    "required": ["event_filter", "shock_type", "universe", "date_range", "entry_policy", "holding_policy", "direction_rule",
                 "cost_model", "portfolio_policy"],
}
SYS = ("Convert the user's research question into the JSON spec. Use only allowed enum values. Map Korean asset names: "
       "미니코스피200/지수선물/코스피 -> MINI_KOSPI200, 3년 국채 -> KTB3, 10년 국채 -> KTB10, 국채선물 -> KTB3 and KTB10, "
       "달러선물/원달러 -> USDKRW. Default date_range 2020-01-01..2026-12-31, cost_model C3, holding INTRADAY_OPEN_CLOSE, "
       "entry KRX_OPEN_AUCTION, direction NO_TRADE_STUDY_ONLY unless the user asks for a basket/strategy (then GRAPH_SIGN), "
       "portfolio EQUAL_RISK. Event filter guide: " + "; ".join(f"{k}={v}" for k, v in EVENT_FILTERS.items()))


def rule_parse(q: str) -> dict:
    ql = q.lower()
    uni = []
    if re.search(r"미니|코스피|지수선물|kospi|index futures", ql):
        uni.append("MINI_KOSPI200")
    if re.search(r"3년", ql):
        uni.append("KTB3")
    if re.search(r"10년", ql):
        uni.append("KTB10")
    if re.search(r"국채선물|국채|ktb|bond futures", ql) and not re.search(r"3년|10년", ql):
        uni += ["KTB3", "KTB10"]
    if re.search(r"달러|usd|원달러|환율", ql):
        uni.append("USDKRW")
    ef, st = "ANY_DAY", "UNKNOWN"
    rules = [(r"고용.*(둔화|약화|부진)|일자리.*(감소|둔화)|labor.*(slow|weak)|payroll.*weak", "NFP_WEAKER", "GROWTH"),
             (r"고용.*(강|호조|증가)|payroll.*strong", "NFP_STRONGER", "GROWTH"),
             (r"고용|nfp|payroll|비농업", "NFP", "GROWTH"),
             (r"실업수당|claims", "JOBLESS_CLAIMS", "GROWTH"),
             (r"인플레이션.*(충격|상승|급등)|cpi.*(hot|상승)|물가.*(상승|급등)", "CPI_HOTTER", "INFLATION"),
             (r"인플레이션.*(둔화|하락)|물가.*(둔화|하락)", "CPI_COOLER", "INFLATION"),
             (r"인플레이션|cpi|물가|inflation", "INFLATION_RELEASE", "INFLATION"),
             (r"fomc|연준|금리 결정|fed", "FOMC_STATEMENT", "MONETARY_POLICY"),
             (r"기술주.*(하락|급락|매도)|tech.*sell|나스닥.*(하락|급락)", "US_TECH_SELLOFF", "OTHER"),
             (r"(미국 )?증시.*(하락|급락)|selloff|sell-off", "US_EQUITY_SELLOFF", "OTHER"),
             (r"금리.*(급등|상승)", "US_YIELD_SPIKE", "MONETARY_POLICY"),
             (r"gdp|성장률", "GDP", "GROWTH")]
    for pat, f, s in rules:
        if re.search(pat, ql):
            ef, st = f, s
            break
    strat = bool(re.search(r"바스켓|basket|전략|strategy|백테스트|backtest|거래비용", ql))
    yr = re.findall(r"(20[12]\d)", ql)
    start = f"{min(yr)}-01-01" if yr else "2020-01-01"
    end = f"{max(yr)}-12-31" if yr else "2026-12-31"
    return {"event_filter": ef, "shock_type": st, "universe": sorted(set(uni)) or list(C.ASSETS),
            "date_range": {"start": start, "end": end}, "entry_policy": "KRX_OPEN_AUCTION",
            "holding_policy": "FIVE_DAY_SENSITIVITY" if re.search(r"5일|5 day|five", ql) else "INTRADAY_OPEN_CLOSE",
            "direction_rule": "GRAPH_SIGN" if strat else "NO_TRADE_STUDY_ONLY", "cost_model": "C3", "portfolio_policy": "EQUAL_RISK"}


def llm_parse(q: str) -> tuple[dict | None, str]:
    try:
        body = {"model": C.OLLAMA_MODEL, "stream": False, "think": False, "format": SPEC_SCHEMA,
                "options": {"temperature": 0, "seed": 7, "num_ctx": 4096, "num_predict": 400},
                "messages": [{"role": "system", "content": SYS}, {"role": "user", "content": q}]}
        r = requests.post(C.OLLAMA_URL + "/api/chat", json=body, timeout=90)
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"]), "LLM(" + C.OLLAMA_MODEL + ")"
    except Exception as e:  # noqa: BLE001 - fall back deterministically
        return None, f"RULE_PARSER (LLM unavailable: {type(e).__name__})"


def validate_spec(spec: dict) -> list[str]:
    errs = []
    for k in SPEC_SCHEMA["required"]:
        if k not in spec:
            errs.append(f"missing {k}")
    if spec.get("event_filter") not in EVENT_FILTERS:
        errs.append("event_filter not allowed")
    if spec.get("shock_type") not in SHOCK_TYPES:
        errs.append("shock_type not allowed")
    for a in spec.get("universe", []):
        if a not in C.ASSETS:
            errs.append(f"asset {a} outside fixed universe")
    for k, allowed in [("holding_policy", HOLDING), ("direction_rule", DIRECTION_RULES), ("cost_model", C.COST_MODELS),
                       ("portfolio_policy", PORTFOLIO)]:
        if spec.get(k) not in allowed:
            errs.append(f"{k} not allowed")
    try:
        pd.Timestamp(spec["date_range"]["start"]), pd.Timestamp(spec["date_range"]["end"])
    except Exception:  # noqa: BLE001
        errs.append("bad date_range")
    extra = set(spec) - set(SPEC_SCHEMA["properties"])
    if extra:
        errs.append(f"unknown fields {sorted(extra)}")
    return errs


FILTER_SHOCK = {"CPI": "INFLATION", "PPI": "INFLATION", "PCE": "INFLATION", "INFLATION_RELEASE": "INFLATION", "CPI_HOTTER": "INFLATION",
                "CPI_COOLER": "INFLATION", "NFP": "GROWTH", "JOBLESS_CLAIMS": "GROWTH", "GDP": "GROWTH", "GROWTH_RELEASE": "GROWTH",
                "NFP_WEAKER": "GROWTH", "NFP_STRONGER": "GROWTH", "FOMC_STATEMENT": "MONETARY_POLICY", "FOMC_MINUTES": "MONETARY_POLICY",
                "US_YIELD_SPIKE": "MONETARY_POLICY", "US_YIELD_DROP": "MONETARY_POLICY", "US_EQUITY_SELLOFF": "OTHER", "US_TECH_SELLOFF": "OTHER",
                "US_EQUITY_RALLY": "OTHER", "US_VIX_JUMP": "OTHER", "LLM_INFLATION_UP": "INFLATION", "LLM_INFLATION_DOWN": "INFLATION",
                "LLM_GROWTH_UP": "GROWTH", "LLM_GROWTH_DOWN": "GROWTH", "LLM_POLICY_HAWKISH": "MONETARY_POLICY", "LLM_POLICY_DOVISH": "MONETARY_POLICY"}


def enforce_explicit(q: str, spec: dict) -> tuple[dict, list[str]]:
    """Deterministic constraints the user stated explicitly override the LLM (years, 5-day holding, filter->shock type)."""
    s = dict(spec)
    notes = []
    rs = rule_parse(q)
    if re.search(r"20[12]\d", q) and s.get("date_range") != rs["date_range"]:
        s["date_range"] = rs["date_range"]
        notes.append("date_range from explicit year")
    if rs["holding_policy"] == "FIVE_DAY_SENSITIVITY" and s.get("holding_policy") != "FIVE_DAY_SENSITIVITY":
        s["holding_policy"] = "FIVE_DAY_SENSITIVITY"
        notes.append("holding from explicit '5일'")
    fs = FILTER_SHOCK.get(s.get("event_filter"))
    if fs and s.get("shock_type") != fs:
        s["shock_type"] = fs
        notes.append(f"shock_type implied by event_filter ({fs})")
    return s, notes


def parse(q: str, use_llm: bool = True) -> dict:
    spec, how = (llm_parse(q) if use_llm else (None, "RULE_PARSER"))
    errs = validate_spec(spec) if spec else ["no spec"]
    if errs:
        rs = rule_parse(q)
        return {"spec": rs, "parser": how if spec is None else f"RULE_PARSER (LLM spec rejected: {errs[:3]})", "llm_errors": errs if spec else []}
    spec, notes = enforce_explicit(q, spec)
    return {"spec": spec, "parser": how + (" + RULE_CONSTRAINTS" if notes else ""), "llm_errors": [], "overrides": notes}


# ----------------------------------------------------------------------------- execution
_DESIGN: pd.DataFrame | None = None
_EVENTS: dict | None = None


def _load():
    global _DESIGN, _EVENTS
    if _DESIGN is None:
        _DESIGN = pd.read_parquet(C.DATA / "design.parquet")
        off = pd.read_parquet(C.DATA / "official_events.parquet").dropna(subset=["kr_date"])
        off["kr_date"] = pd.to_datetime(off.kr_date)
        _EVENTS = {"official": off, "llm": {}}
        p = C.DATA / "events.jsonl"
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                r = json.loads(line)
                _EVENTS["llm"][pd.Timestamp(r["kr_date"])] = r
    return _DESIGN, _EVENTS


def event_days(f: str) -> tuple[set, str]:
    d, ev = _load()
    day = d.drop_duplicates("date").set_index("date")
    off = ev["official"]
    def offd(types, cond=None):
        x = off[off.event_type.isin(types)]
        if cond is not None:
            x = x[cond(x)]
        return set(x.kr_date)
    m = {"ANY_DAY": lambda: set(day.index),
         "INFLATION_RELEASE": lambda: offd(["CPI", "PPI", "PCE"]), "GROWTH_RELEASE": lambda: offd(["NFP", "GDP", "JOBLESS_CLAIMS"]),
         "NFP_WEAKER": lambda: offd(["NFP"], lambda x: x.change_vs_prev < 0), "NFP_STRONGER": lambda: offd(["NFP"], lambda x: x.change_vs_prev > 0),
         "CPI_HOTTER": lambda: offd(["CPI"], lambda x: x.change_vs_prev > 0), "CPI_COOLER": lambda: offd(["CPI"], lambda x: x.change_vs_prev < 0),
         "US_EQUITY_SELLOFF": lambda: set(day.index[day.us_spx_ret <= -0.01]), "US_TECH_SELLOFF": lambda: set(day.index[day.us_ndx_ret <= -0.015]),
         "US_EQUITY_RALLY": lambda: set(day.index[day.us_spx_ret >= 0.01]), "US_YIELD_SPIKE": lambda: set(day.index[day.us_dy2_bp >= 8]),
         "US_YIELD_DROP": lambda: set(day.index[day.us_dy2_bp <= -8]), "US_VIX_JUMP": lambda: set(day.index[day.us_dvix >= 3])}
    if f in m:
        return m[f](), "official calendar / market panel"
    if f in ("CPI", "PPI", "PCE", "NFP", "JOBLESS_CLAIMS", "GDP", "FOMC_STATEMENT", "FOMC_MINUTES"):
        return offd([f]), "official calendar (ALFRED / Fed)"
    if f.startswith("LLM_"):
        st, dr = {"LLM_INFLATION_UP": ("INFLATION", "UP"), "LLM_INFLATION_DOWN": ("INFLATION", "DOWN"), "LLM_GROWTH_UP": ("GROWTH", "UP"),
                  "LLM_GROWTH_DOWN": ("GROWTH", "DOWN"), "LLM_POLICY_HAWKISH": ("MONETARY_POLICY", "UP"),
                  "LLM_POLICY_DOVISH": ("MONETARY_POLICY", "DOWN")}[f]
        s = {k for k, r in ev["llm"].items() if any(x.get("shock_type") == st and x.get("direction") == dr for x in r.get("shocks", []))}
        return s, f"LLM records on {len(ev['llm'])} news-sample days only"
    return set(), "unknown"


def run(spec: dict) -> dict:
    errs = validate_spec(spec)
    if errs:
        return {"status": "INVALID_SPEC", "errors": errs}
    d, ev = _load()
    days, src = event_days(spec["event_filter"])
    s, e = pd.Timestamp(spec["date_range"]["start"]), pd.Timestamp(spec["date_range"]["end"])
    tgt = HOLDING[spec["holding_policy"]]
    sub = d[d.asset.isin(spec["universe"]) & d.date.between(s, e)]
    if sub.empty:
        return {"status": "DATA_UNAVAILABLE", "reason": f"no market data in {s.date()}..{e.date()} for {spec['universe']}"}
    ev_mask = sub.date.isin(days)
    if ev_mask.sum() == 0:
        return {"status": "DATA_UNAVAILABLE", "reason": f"no '{spec['event_filter']}' days in range ({src})", "event_source": src}
    rows, trades = [], []
    for a, g in sub.groupby("asset"):
        g = g.dropna(subset=[tgt])
        evg, other = g[g.date.isin(days)], g[~g.date.isin(days)]
        if len(evg) < 3:
            rows.append({"asset": a, "event_days": len(evg), "status": "TOO_FEW_EVENTS"})
            continue
        X = sm.add_constant(g.date.isin(days).astype(float).values)
        res = sm.OLS((g[tgt] * 1e4).values, X).fit(cov_type="HAC", cov_kwds={"maxlags": 5})
        rows.append({"asset": a, "event_days": len(evg), "mean_bp_event": round(float(evg[tgt].mean() * 1e4), 2),
                     "mean_bp_other": round(float(other[tgt].mean() * 1e4), 2), "diff_bp": round(float(res.params[1]), 2),
                     "t_hac": round(float(res.tvalues[1]), 2), "mean_gap_bp_event": round(float(evg.gap_ret.mean() * 1e4), 2),
                     "hit_up": round(float((evg[tgt] > 0).mean()), 3), "status": "OK"})
        if spec["direction_rule"] != "NO_TRADE_STUDY_ONLY":
            st = spec["shock_type"]
            if spec["direction_rule"] == "GRAPH_SIGN":
                c = {x["asset"]: x["hypothesized_sign_for_up_shock"] for x in G.candidates_for_shocks([st])}
                sgn = {"+": 1, "-": -1}.get(c.get(a), 0)
                flip = -1 if spec["event_filter"] in ("NFP_WEAKER", "CPI_COOLER", "US_EQUITY_SELLOFF", "US_TECH_SELLOFF", "US_YIELD_DROP",
                                                       "LLM_INFLATION_DOWN", "LLM_GROWTH_DOWN", "LLM_POLICY_DOVISH") else 1
                pos = pd.Series(sgn * flip, index=evg.index)
            elif spec["direction_rule"] == "REVERSAL_OF_GAP":
                pos = -np.sign(evg.gap_ret)  # NOTE: needs the open price -> only valid for the live 09:05 variant
            else:
                pos = pd.Series(1 if spec["direction_rule"] == "LONG" else -1, index=evg.index)
            cost = 0.0 if spec["cost_model"] == "C0" else (C.COMMISSION_RATE + C.COST_MODELS[spec["cost_model"]] * evg.tick / evg.open)
            net = pos * evg[tgt] - 2 * cost * (pos != 0)
            trades.append(pd.DataFrame({"date": evg.date, "asset": a, "pos": pos, "gross": pos * evg[tgt], "net": net}))
    out = {"status": "OK", "label": "EXPLORATORY — user query, not pre-registered; no multiple-testing correction",
           "event_source": src, "n_event_days": int(len(days & set(sub.date))), "target": tgt, "by_asset": rows}
    if trades:
        t = pd.concat(trades)
        t = t[t.pos != 0]
        if len(t):
            daily = t.groupby("date").net.mean() if spec["portfolio_policy"] == "EQUAL_RISK" else t.groupby("date").net.sum()
            sh = float(daily.mean() / daily.std() * np.sqrt(252)) if len(daily) > 2 and daily.std() > 0 else None
            out["strategy"] = {"direction_rule": spec["direction_rule"], "trades": int(len(t)), "days": int(daily.shape[0]),
                               "mean_net_bp_per_trade": round(float(t.net.mean() * 1e4), 2), "mean_gross_bp_per_trade": round(float(t.gross.mean() * 1e4), 2),
                               "hit_rate": round(float((t.net > 0).mean()), 3), "event_day_sharpe_annualised": sh,
                               "cumulative": [{"date": str(k.date()), "cum_net_bp": round(float(v) * 1e4, 2)} for k, v in daily.cumsum().items()],
                               "warning": "REVERSAL_OF_GAP uses the opening price (look-ahead for an opening-auction entry)" if spec["direction_rule"] == "REVERSAL_OF_GAP" else None}
        else:
            out["strategy"] = {"status": "NO_SIGNAL", "reason": "graph gives no unambiguous sign for these assets/shock"}
    return out
