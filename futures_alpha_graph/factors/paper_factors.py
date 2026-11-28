"""Paper-based research track factor sets (cross-sectional; product placeholder "X").

B0  conventional cross-sectional futures factors (momentum, reversal, volatility, volume trend, range).
B1  P01 Table B1 factors reproducible from NH data. Each of the 40 rows gets a status:
      REPRODUCED          inputs available, formula fully stated
      REPRODUCED_ASSUMED  inputs available, but a window / combination rule is NOT STATED -> our documented choice
      VARIANT             needs basis / spot / premium (not in NH): that component removed, spot -> futures close
      NOT_REPRODUCIBLE    depends only on unavailable variables, or the formula is not stated at all
    "amount" is not returned by NH overseas chart-daily; it is derived as volume x close x multiplier (USD).
B2  zero-shot schema-only LLM factors generated with the paper's prompt principles (role, column list only,
    >= 2 variables, originality, name + meaning + formula + code), as DSL expressions with product "X".
"""
from __future__ import annotations

import json

from futures_alpha_graph.factors import dsl
from futures_alpha_graph.research import llm
from futures_alpha_graph.settings import PKG, read_json

B0_DAILY = [
    ("B0-MOM20", "20-day momentum", "MOMENTUM", 'cumret("X", 20)'),
    ("B0-MOM5", "5-day momentum", "MOMENTUM", 'cumret("X", 5)'),
    ("B0-STREV", "1-day reversal", "REVERSAL", '-ret("X")'),
    ("B0-LOWVOL", "low 20-day volatility", "VOLATILITY", '-ts_std(ret("X"), 20)'),
    ("B0-VOLTREND", "volume trend 5d/20d", "LIQUIDITY", 'log(ts_mean(vol("X"), 5) / ts_mean(vol("X"), 20))'),
    ("B0-RANGE", "10-day average high-low range", "VOLATILITY", 'ts_mean(rng("X"), 10)'),
]
B0_INTRADAY = [
    ("B0i-MOM12", "1-hour momentum", "MOMENTUM", 'cumret("X", 12)'),
    ("B0i-MOM48", "4-hour momentum", "MOMENTUM", 'cumret("X", 48)'),
    ("B0i-REV3", "15-minute reversal", "REVERSAL", '-cumret("X", 3)'),
    ("B0i-LOWVOL", "low 1-day volatility", "VOLATILITY", '-ts_std(ret("X"), 288)'),
    ("B0i-VOLTREND", "volume surge 1h vs 1d", "LIQUIDITY", 'log(ts_mean(vol("X"), 12) / ts_mean(vol("X"), 288))'),
    ("B0i-RANGE", "1-hour average bar range", "VOLATILITY", 'ts_mean(rng("X"), 12)'),
]

import os

# Pre-registered run v1 uses 60 days. FAG_PAPER_NORM_WINDOW is only for the labelled post-hoc sensitivity run.
NORM_WINDOW = int(os.environ.get("FAG_PAPER_NORM_WINDOW", "60"))


def z(e: str) -> str:
    """time-series normalisation used where the paper says 'normalize' (window = NORM_WINDOW, assumption)"""
    return f'zscore({e}, {NORM_WINDOW})'

# (row, abbr, status, expr or None, note)
B1_ROWS = [
    (1, "IMVSI", "VARIANT", z('ts_mean(cl("X"), 5) - ts_mean(cl("X"), 20)') + ' + ' + z('ts_std(ret("X"), 10)'),
     "sentiment component (premium/spot) removed; equal-weight sum of normalised parts assumed"),
    (2, "ALOWS", "VARIANT", z('vol("X") / op("X")') + ' + ' + z('ts_mean(max2(max2(hi("X") - lo("X"), abs(hi("X") - lag(cl("X"), 1))), abs(lo("X") - lag(cl("X"), 1))), 14) / cl("X")'),
     "ATR(14)/spot -> ATR(14)/close; premium EMA removed"),
    (3, "CMDI", "REPRODUCED", 'abs(cl("X") - ts_mean(cl("X"), 60)) * ts_std(vol("X"), 30) * ts_std(ret("X"), 30)',
     "as described (unit-dependent, as in the paper)"),
    (4, "FSI", "NOT_REPRODUCIBLE", None, "needs basis and premium; component formulas not stated"),
    (5, "AATI", "REPRODUCED_ASSUMED", '(ts_std(ret("X"), 10) / ts_std(ret("X"), 30)) * (cumret("X", 5) / cumret("X", 20))',
     "short/long price-change horizons not stated: 5 and 20 days assumed"),
    (6, "MRSI", "REPRODUCED_ASSUMED", '((cl("X") - ts_max(hi("X"), 10)) + (cl("X") - ts_min(lo("X"), 10))) * (vol("X") - ts_mean(vol("X"), 10)) * ts_corr(ret("X"), diff(log(vol("X")), 1), 10)',
     "max/min taken on high/low; correlation window not stated: 10 days assumed"),
    (7, "ABMI", "NOT_REPRODUCIBLE", None, "basis movement is the core input"),
    (8, "FPS", "VARIANT", z('vol("X") / ts_mean(vol("X"), 7)') + ' + ' + z('(hi("X") - lo("X")) / ((op("X") + cl("X")) / 2)'),
     "basis-strength component removed"),
    (9, "FTVA", "REPRODUCED_ASSUMED", z('ts_mean((cl("X") - lo("X")) / (hi("X") - lo("X")), 7)') + ' + ' + z('max2(vol("X") / ts_mean(vol("X"), 7), 1)'),
     "'counting only increases' implemented as max(volume/MA7, 1); equal-weight combination assumed"),
    (10, "MMLI", "REPRODUCED_ASSUMED", z('ts_mean(ret("X"), 7)') + ' + ' + z('vol("X") / amt("X")'),
     "amount derived from volume x close x multiplier, so volume/amount reduces to 1/(close x multiplier)"),
    (11, "FPDI", "VARIANT", z('(hi("X") - lo("X")) / cl("X") * vol("X")'), "basis-movement component removed"),
    (12, "FMSI", "VARIANT", z('ts_sum(vol("X") * ret("X"), 7) / ts_sum(vol("X"), 7)'),
     "premium/spot component removed"),
    (13, "LPAI", "REPRODUCED_ASSUMED", '((hi("X") - lo("X")) / op("X")) * (cl("X") - (hi("X") + lo("X")) / 2) * ((cl("X") - ts_mean(cl("X"), 10)) * vol("X")) * (diff(amt("X"), 1) / lag(amt("X"), 1))',
     "formula as described, but amount is a proxy (volume x close x multiplier x FX), so not an exact reproduction (Phase 2 relabel; v1 called it REPRODUCED)"),
    (14, "FPMI", "REPRODUCED_ASSUMED", z('diff(cl("X"), 5) / lag(cl("X"), 5)') + ' + ' + z('diff(vol("X"), 5) / lag(vol("X"), 5)'),
     "combination not stated: sum of normalised parts assumed"),
    (15, "FBVI", "NOT_REPRODUCIBLE", None, "basis volatility is the core input"),
    (16, "FVMDI", "NOT_REPRODUCIBLE", None, "two of four multiplicative terms need basis/premium; product undefined without them"),
    (17, "SVI", "REPRODUCED_ASSUMED", '(1 / ts_std(ret("X"), 20)) * (diff(vol("X"), 10) / lag(vol("X"), 10)) * ts_corr(ret("X"), diff(log(vol("X")), 1), 20)',
     "combination not stated: product assumed"),
    (18, "VASI", "REPRODUCED_ASSUMED", '(ts_std(ret("X"), 5) / ts_std(ret("X"), 30)) * (ts_sum(max2(ret("X"), 0), 5) / (abs(ts_sum(min2(ret("X"), 0), 5)) + 0.000001)) * ts_corr(ret("X"), diff(log(vol("X")), 1), 5)',
     "combination not stated: product assumed"),
    (19, "FMSO", "NOT_REPRODUCIBLE", None, "spot/premium ratio is the core input"),
    (20, "FIG", "VARIANT", z('(hi("X") - lo("X")) / op("X")') + ' + ' + z('vol("X") / ts_max(vol("X"), 20)'),
     "premium component removed; max-volume window 20 days assumed"),
    (21, "LSI", "REPRODUCED_ASSUMED", z('ts_std(hi("X") - lo("X"), 10)') + ' * ' + z('ts_std(diff(vol("X"), 1) / lag(vol("X"), 1), 10)'),
     "rolling-std window not stated: 10 days assumed"),
    (22, "MMM", "VARIANT", z('hi("X") - lo("X")') + ' + ' + z('diff(vol("X"), 1)'),
     "premium-momentum component removed"),
    (23, "PSVCI", "NOT_REPRODUCIBLE", None, "component formulas not stated"),
    (24, "BVI", "NOT_REPRODUCIBLE", None, "basis-based; formulas not stated"),
    (25, "FMAT", "NOT_REPRODUCIBLE", None, "basis component; formulas not stated"),
    (26, "BVS", "NOT_REPRODUCIBLE", None, "basis and premium only"),
    (27, "MMDI", "NOT_REPRODUCIBLE", None, "component formulas not stated"),
    (28, "MVO", "NOT_REPRODUCIBLE", None, "component formulas not stated"),
    (29, "BAVO", "NOT_REPRODUCIBLE", None, "normalised basis is a multiplicative term"),
    (30, "SRMI", "NOT_REPRODUCIBLE", None, "needs spot price changes"),
    (31, "BMI", "NOT_REPRODUCIBLE", None, "component formulas not stated"),
    (32, "BMVI", "NOT_REPRODUCIBLE", None, "basis volatility is a multiplicative term"),
    (33, "SFCD", "NOT_REPRODUCIBLE", None, "basis convergence ratio is a multiplicative term"),
    (34, "FPRTI", "NOT_REPRODUCIBLE", None, "price-range movement and volume weighting not defined"),
    (35, "AMEI", "NOT_REPRODUCIBLE", None, "component formulas not stated"),
    (36, "FMS", "NOT_REPRODUCIBLE", None, "component formulas not stated"),
    (37, "DMP", "NOT_REPRODUCIBLE", None, "STVT/LSI undefined and basis in denominator"),
    (38, "FCSR", "NOT_REPRODUCIBLE", None, "close/spot - 1 needs spot price"),
    (39, "CMSI", "NOT_REPRODUCIBLE", None, "weights, RSI window and sentiment not stated"),
    (40, "FLABT", "NOT_REPRODUCIBLE", None, "basis EMA is the core input"),
]


def b0_daily():
    return [{"factor_id": i, "factor_name": n, "factor_category": c, "expr": e, "origin": "TRADITIONAL",
             "group": "B0"} for i, n, c, e in B0_DAILY]


def b0_intraday():
    return [{"factor_id": i, "factor_name": n, "factor_category": c, "expr": e, "origin": "TRADITIONAL",
             "group": "B0i"} for i, n, c, e in B0_INTRADAY]


def b1_audit() -> list[dict]:
    src = read_json(PKG / "research" / "literature" / "paper01_factors_b1.json", {})
    desc = {r["abbr"]: r for r in src.get("table_b1", [])}
    out = []
    for row, abbr, status, expr, note in B1_ROWS:
        d = desc.get(abbr, {})
        rec = {"factor_id": f"B1-{row:02d}-{abbr}", "row": row, "abbr": abbr, "factor_name": d.get("full_name") or abbr,
               "paper_description": d.get("description"), "paper_inputs": d.get("inputs"), "status": status,
               "expr": expr, "implementation_note": note, "origin": "PAPER_REPRODUCTION", "group": "B1",
               "factor_category": "PAPER_" + ("VARIANT" if status == "VARIANT" else "ORIGINAL")}
        if expr:
            dsl.parse(expr.replace('"X"', '"AAA"'))      # must be valid DSL
        out.append(rec)
    return out


PAPER_SCHEMA_DAILY = """Columns (one row per futures product per trading day, NH data):
  futuresname : product code
  date        : trading day
  open, high, low, close : daily prices of the traded contract (continuous series, roll-adjusted)
  volume      : contracts traded that day
  amount      : traded amount in USD (volume x close x contract multiplier)
Not available: basis, spot price, futures premium/discount, open interest."""
PAPER_SCHEMA_INTRADAY = """Columns (one row per futures product per 5-minute bar, NH data):
  futuresname : product code
  time        : bar start
  open, high, low, close : prices of the traded contract in the bar (continuous series, roll-adjusted)
  volume      : contracts traded in the bar
Not available: basis, spot price, futures premium/discount, open interest, amount."""
DSL_X = """Write factor_calculation as ONE expression of this restricted DSL, using the literal product code "X" (the
factor is computed for every product separately and products are then ranked cross-sectionally):
  px("X") / cl("X") close, op("X") open, hi("X") high, lo("X") low, vol("X") volume, ret("X") one-period log return,
  rng("X") log(high/low){amt}
  lag(x,n) diff(x,n) ts_mean(x,n) ts_std(x,n) ts_sum(x,n) zscore(x,n) ts_max(x,n) ts_min(x,n) ewm(x,n) ts_rank(x,n)
  ts_corr(x,y,n) ts_beta(y,x,n) resid(y,x,n) cumret("X",n) log abs sign sqrt tanh clip(x,lo,hi) where(c,a,b) gt lt
  max2 min2, + - * /, numeric constants. Windows are integer literals >= 1 (only past data)."""
B2_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["factors"],
    "properties": {"factors": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["factor_id", "factor_name", "economic_meaning", "mathematical_formula", "columns_used",
                     "factor_calculation"],
        "properties": {"factor_id": {"type": "string"}, "factor_name": {"type": "string"},
                       "economic_meaning": {"type": "string"}, "mathematical_formula": {"type": "string"},
                       "columns_used": {"type": "array", "items": {"type": "string"}},
                       "factor_calculation": {"type": "string"}}}}},
}
B2_SYSTEM = ("You are a futures fund manager. You create original quantitative factors for cross-sectional futures "
             "selection. You are given only column names and their meanings, never any data.")


def b2_generate(*, intraday: bool, n_per_call: int = 10, n_calls: int = 2, group: str = "B2") -> dict:
    """Paper-style zero-shot generation; the second call lists the first call's factors and asks for others
    (approximation of the paper's repeated 'generate another factor' turns)."""
    schema = PAPER_SCHEMA_INTRADAY if intraday else PAPER_SCHEMA_DAILY
    doc = DSL_X.format(amt="" if intraday else ', amt("X") amount')
    facs, calls = [], []
    for k in range(n_calls):
        prev = "\n".join(f"- {f['factor_name']}: {f['factor_calculation']}" for f in facs) or "none"
        user = f"""{schema}

{doc}

Please generate {n_per_call} new factors. Each factor must use at least two of the columns above. Originality is
the most important criterion: do not repeat common textbook factors or the factors already created:
{prev}
For each factor give a name, its economic meaning, a mathematical definition (LaTeX) and the DSL code.
factor_id format {group}-F{len(facs) + 1:02d}, {group}-F{len(facs) + 2:02d}, ..."""
        res = llm.call_json(purpose=f"paper_schema_only_{group}_{k + 1}", system=B2_SYSTEM, user=user,
                            schema=B2_SCHEMA, effort="high", max_tokens=32000)
        for i, f in enumerate(res["data"]["factors"]):
            f["factor_id"] = f"{group}-F{len(facs) + 1:02d}"
            f["expr"] = f["factor_calculation"]
            f["origin"] = "LLM_SCHEMA_ONLY"
            f["group"] = group
            f["llm_call_id"] = res["call_id"]
            f["llm_model"] = res["model"]
            facs.append(f)
        calls.append({"call_id": res["call_id"], "cost_usd": res["cost_usd"]})
    return {"factors": facs, "calls": calls, "cost_usd": round(sum(c["cost_usd"] for c in calls), 4)}


def instantiate(expr: str, code: str) -> str:
    return expr.replace('"X"', f'"{code}"')
