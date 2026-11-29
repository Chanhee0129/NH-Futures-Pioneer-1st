"""Track 1 Paper-40 fidelity — all 40 factors of Table B1 (Cheng, Liu, Zhou, arXiv:2509.23609) on the KRX panel.

  python -m futures_alpha_graph.track1.paper40 freeze     (writes configs/track1_paper40.json + its SHA-256; no data used)

Classes (per row, decided from the paper text only):
  A  EXPLICIT        formula fully stated in Table B1
  B  APPROX_MINOR    components stated; only windows / normalisation / combination weights assumed
  C  APPROX_MAJOR    components named with their inputs, but their formulas are not stated -> our definitions
  D  NOT_REPRODUCIBLE a core definition is missing (no defensible approximation)
Nothing here claims to be the authors' implementation: their code is not published. Every assumption is written next
to the formula and frozen before any KRX performance of these definitions is computed.

Global assumptions (frozen):
  G1 "normalize" = time-series z-score over 60 sessions of the same series: Z(x) = zscore(x, 60)
  G2 components are combined by an equal-weight sum unless the row says multiply / subtract / average
  G3 a final "normalize" in the row is applied as an outer Z(.)
  G4 price for momentum / averages / volatility = same-contract return index cl(); ratios to spot use the raw close via
     prem() (= close / spot - 1) and basis() (= spot - close)
  G5 "price change" = daily log return ret(); "n-day percentage change" = diff(x, n) / lag(x, n)
  G6 basis = spot - futures (matches the paper's wording); futures premium/discount = (futures - spot) / spot. Where the
     row divides the premium by spot, prem() is used; where it adds/subtracts it to price-unit quantities, the level
     prem() x spot() is used
  G7 unstated windows: short 5, medium 10, long 20; maximum-volume window 20; EMA spans 5 / 20 (or 10 when a single
     EMA); RSI 14 (Wilder); moving average of basis 20; rolling std of basis 20
"""
from __future__ import annotations

import hashlib
import json
import sys

from futures_alpha_graph.factors import dsl
from futures_alpha_graph.settings import PKG, now_kst_iso

CFG = PKG / "configs" / "track1_paper40.json"


def Z(x: str) -> str:
    return "zscore(" + x + ", 60)"


X = '"X"'
cl, op, hi, lo, vol, amt, ret = (f"{a}({X})" for a in ("cl", "op", "hi", "lo", "vol", "amt", "ret"))
spot, basis, prem = (f"{a}({X})" for a in ("spot", "basis", "prem"))


def cumret(n: int) -> str:
    return f"cumret({X}, {n})"


def VCORR(n: int) -> str:
    return f"ts_corr({ret}, diff(log({vol}), 1), {n})"


ATR14 = f"ts_mean(max2(max2({hi} - {lo}, abs({hi} - lag({cl}, 1))), abs({lo} - lag({cl}, 1))), 14)"
VR20 = f"{vol} / ts_mean({vol}, 20)"
AR20 = f"{amt} / ts_mean({amt}, 20)"
DPR = f"(({hi} - {lo}) / {op})"
RSI14 = f"100 - 100 / (1 + ts_mean(max2({ret}, 0), 14) / (ts_mean(abs(min2({ret}, 0)), 14) + 0.0000001))"
SRMI_RATIO = f"(({cl} / lag({cl}, 1)) / ({spot} / lag({spot}, 1)))"

# row, abbr, class, expr (None = not implemented), assumptions, difference from the existing implementation
P40 = [
    (1, "IMVSI", "B", Z(f"ts_mean({cl}, 5) - ts_mean({cl}, 20)") + " + " + Z(f"ts_std({ret}, 10)") + " + " + Z(prem),
     "combination weights not stated -> equal sum (G2); sentiment = premium/spot = prem (G6)", "B1-01 removed sentiment; B1R-01 identical"),
    (2, "ALOWS", "B", Z(Z(f"{vol} / {op}") + " + " + Z(f"{ATR14} / {spot}") + " + " + Z(f"ewm({prem}, 10)")),
     "ATR inputs not stated -> true range on high/low/close; 'combine and normalize' -> equal sum then outer Z", "B1-02 removed premium and used ATR/close; B1R-02 had no outer Z"),
    (3, "CMDI", "A", f"abs({cl} - ts_mean({cl}, 60)) * ts_std({vol}, 30) * ts_std({ret}, 30)",
     "percentage price change = daily return (G5)", "B1-03 identical"),
    (4, "FSI", "C", Z(Z(f"{basis} / {spot}") + " + " + Z(prem) + " + " + Z(cumret(5)) + " + " + Z(f"{VR20} + {AR20}")),
     "component formulas not stated: BI = basis/spot, FPDI = premium, PM = 5-day return, VAI = volume and amount relative to 20-day means; equal sum, outer Z", "not implemented before"),
    (5, "AATI", "B", f"(ts_std({ret}, 10) / ts_std({ret}, 30)) * ({cumret(5)} / {cumret(20)})",
     "volatility series = daily return; short/long horizons 5/20 (G7)", "B1-05 identical"),
    (6, "MRSI", "B", f"(({cl} - ts_max({hi}, 10)) + ({cl} - ts_min({lo}, 10))) * ({vol} - ts_mean({vol}, 10)) * {VCORR(10)}",
     "max/min on high/low; correlation window 10 (G7)", "B1-06 identical"),
    (7, "ABMI", "B", Z(Z(f"diff({basis}, 1)") + " + " + Z(f"diff({basis}, 1) / {vol}") + " + " + Z(cumret(5))),
     "price momentum not defined -> 5-day return; equal sum then outer Z", "not implemented before"),
    (8, "FPS", "B", Z(Z(f"ts_mean({basis} / {spot}, 7)") + " + " + Z(f"{vol} / ts_mean({vol}, 7)") + " + " + Z(f"({hi} - {lo}) / (({op} + {cl}) / 2)")),
     "equal sum; 'normalize again' -> outer Z", "B1-08 removed basis; B1R-08 had no outer Z"),
    (9, "FTVA", "B", Z(Z(f"ts_mean(({cl} - {lo}) / ({hi} - {lo}), 7)") + " + " + Z(f"max2({vol} / ts_mean({vol}, 7), 1)")),
     "'counting only increases' -> max(volume/MA7, 1); equal sum, outer Z", "B1-09 had no outer Z"),
    (10, "MMLI", "B", Z(Z(f"ts_mean({ret}, 7)") + " + " + Z(f"{vol} / {amt}")),
     "equal sum, outer Z; amount = exchange-reported traded value (KRX)", "B1-10 had no outer Z and a derived amount"),
    (11, "FPDI", "B", Z(Z(f"diff({basis} / {spot}, 1)") + " + " + Z(f"({hi} - {lo}) / {cl} * {vol}")),
     "normalized basis = basis/spot; equal sum, outer Z", "B1-11 removed basis; B1R-11 had no outer Z"),
    (12, "FMSI", "B", Z(Z(prem) + " + " + Z(f"ts_sum({vol} * {ret}, 7) / ts_sum({vol}, 7)")),
     "premium as % of spot = prem; equal sum, outer Z", "B1-12 removed premium; B1R-12 had no outer Z"),
    (13, "LPAI", "A", f"(({hi} - {lo}) / {op}) * ({cl} - ({hi} + {lo}) / 2) * (({cl} - ts_mean({cl}, 10)) * {vol}) * (diff({amt}, 1) / lag({amt}, 1))",
     "'weighted by volume' -> multiplied by volume", "B1-13 identical (amount now measured)"),
    (14, "FPMI", "B", Z(f"diff({cl}, 5) / lag({cl}, 5)") + " + " + Z(f"diff({vol}, 5) / lag({vol}, 5)"),
     "combination not stated -> equal sum of normalised parts; optional final z-score not applied", "B1-14 identical"),
    (15, "FBVI", "B", Z(Z(f"ts_std({basis}, 10)") + " + " + Z(vol)),
     "'normalized volume' = Z(volume); equal sum, outer Z", "not implemented before"),
    (16, "FVMDI", "B", f"({basis} / {spot}) * abs({prem}) * (1 / ({hi} - {lo})) * ts_corr(diff({vol}, 5) / lag({vol}, 5), diff({amt}, 1) / lag({amt}, 1), 20)",
     "basis deviation from spot = basis/spot; volume momentum = 5-day % change; correlation window 20; multiply all four", "not implemented before"),
    (17, "SVI", "B", f"(1 / ts_std({ret}, 20)) * (diff({vol}, 10) / lag({vol}, 10)) * {VCORR(20)}",
     "combination not stated -> product; volume change in the correlation = log difference", "B1-17 identical"),
    (18, "VASI", "B", f"(ts_std({ret}, 5) / ts_std({ret}, 30)) * (ts_sum(max2({ret}, 0), 5) / (abs(ts_sum(min2({ret}, 0), 5)) + 0.000001)) * {VCORR(5)}",
     "combination not stated -> product", "B1-18 identical"),
    (19, "FMSO", "B", Z(Z(f"1 / (1 + {prem})") + " + " + Z(f"{vol} / ts_max({vol}, 20)")),
     "SPR = spot/(spot + premium level) = 1/(1 + prem) (G6); max window 20; equal sum, outer Z", "not implemented before"),
    (20, "FIG", "B", Z(Z(DPR) + " + " + Z(prem) + " + " + Z(f"{vol} / ts_max({vol}, 20) * {DPR}")),
     "VSS = (volume / 20-day max volume) x DPR; equal sum, outer Z", "B1-20 removed premium; B1R-20 had no outer Z and a simpler VSS"),
    (21, "LSI", "B", Z(Z(f"ts_std({hi} - {lo}, 10)") + " * " + Z(f"ts_std(diff({vol}, 1) / lag({vol}, 1), 10)")),
     "rolling-std window 10; final normalize -> outer Z", "B1-21 had no outer Z"),
    (22, "MMM", "B", Z(f"diff({prem}, 1)") + " + " + Z(f"{hi} - {lo}") + " + " + Z(f"diff({vol}, 1)"),
     "rate of change of premium -> 1-day change of the ratio (a % change of a near-zero ratio is unstable)", "B1-22 removed premium; B1R-22 identical"),
    (23, "PSVCI", "C", f"(1 / {DPR}) * (diff({vol}, 1) / lag({vol}, 1)) * {VCORR(10)}",
     "intraday stability = 1/((high-low)/open); volume change rate = 1-day %; coordination = 10-day return-volume correlation; product", "not implemented before"),
    (24, "BVI", "C", Z(f"ts_std({basis}, 20)") + f" * ts_corr({ret}, diff({basis}, 1), 20) * ({VR20})",
     "basis volatility = 20-day std of basis (standardised); price-basis correlation = 20-day corr(return, basis change); volume adjustment = volume / 20-day mean", "not implemented before"),
    (25, "FMAT", "C", "(" + Z(ret) + " + " + Z(f"{basis} / {spot}") + " + " + Z(AR20) + ") / 3",
     "DPMI = daily return; BI = basis/spot; LI = traded value / 20-day mean; 'normalize each and average'", "not implemented before"),
    (26, "BVS", "B", f"ts_std({basis}, 20) - ts_mean({prem} * {spot}, 20)",
     "windows 20; premium converted to a price level so BV - MFPD has one unit (G6)", "not implemented before"),
    (27, "MMDI", "C", f"{cumret(10)} * ({VR20}) * (ts_std({ret}, 20) / ts_mean(ts_std({ret}, 20), 60))",
     "momentum = 10-day return; volume dynamics = volume / 20-day mean; adjusted volatility = 20-day vol / its 60-day mean", "not implemented before"),
    (28, "MVO", "C", f"{cumret(10)} * ({VR20}) * ts_std({ret}, 20)",
     "momentum = 10-day return; volume dynamics = volume / 20-day mean; volatility = 20-day std", "not implemented before"),
    (29, "BAVO", "B", f"(ewm({vol}, 5) - ewm({vol}, 20)) * ({basis} / {spot})",
     "EMA spans 5 / 20 (G7)", "not implemented before"),
    (30, "SRMI", "C", f"ewm({SRMI_RATIO} * ({VR20}), 10)",
     "futures/spot daily change ratio = (1 + futures change)/(1 + spot change); volume weight = volume / 20-day mean; EMA span 10", "not implemented before"),
    (31, "BMI", "C", f"(abs({cumret(20)}) / ts_sum(abs({ret}), 20)) * (diff(diff(log({vol}), 1), 1) + diff({ret}, 1))",
     "trend intensity = 20-day efficiency ratio; volume acceleration = 2nd difference of log volume; price acceleration = 1-day change of the return", "not implemented before"),
    (32, "BMVI", "B", f"ts_std({basis}, 20) * {cumret(20)} * ({VR20})",
     "20 days for all three; momentum score = 20-day return", "not implemented before"),
    (33, "SFCD", "B", f"({basis} / ts_mean({basis}, 20)) * (diff({vol}, 10) / lag({vol}, 10))",
     "basis moving-average window 20", "not implemented before"),
    (34, "FPRTI", "C", f"{DPR} * diff({DPR}, 1) * ({VR20})",
     "DPR = (high-low)/open (row 20 definition); PRM = 1-day change of DPR; volume weighting = volume / 20-day mean", "not implemented before"),
    (35, "AMEI", "C", f"(abs(diff({cl}, 10)) / ts_sum(abs(diff({cl}, 1)), 10)) * (({cl} - ts_mean({cl}, 20)) / ts_mean({cl}, 20)) / ts_std({ret}, 20)",
     "efficiency ratio 10 (Kaufman); deviation from the 20-day MA as a fraction; volatility adjustment = 20-day std", "not implemented before"),
    (36, "FMS", "C", "(" + Z(cumret(10)) + " + " + Z(VR20) + " + " + Z(f"({hi} - {lo}) / {cl}") + ") / 3",
     "momentum = 10-day return; volume intensity = volume / 20-day mean; volatility range = (high-low)/close; normalize each and average", "not implemented before"),
    (37, "DMP", "D", None,
     "STVT and the row's LSI are never defined (and LSI is not stated to be row 21) -> not reproducible", "not implemented"),
    (38, "FCSR", "A", prem,
     "close / spot - 1 exactly: prem() is computed in the panel as (close - spot) / spot with the raw close", "Phase 1 NOT_REPRODUCIBLE (no spot then); KR_PAPER40_RECOVERY mislabelled it FORMULA_UNPUBLISHED"),
    (39, "CMSI", "C", "(" + Z(cumret(10)) + " + " + Z(RSI14) + " + " + Z(prem) + ") / 3",
     "weights not stated -> equal; RSI 14; sentiment = futures premium (the paper uses the premium as sentiment in rows 1-2)", "not implemented before"),
    (40, "FLABT", "C", Z(Z(f"ewm({basis}, 10)") + " * " + Z(f"{VR20} + {AR20}")),
     "EMA span 10; liquidity ratio = volume and amount relative to 20-day means; 'adjusted basis trend' = EMA basis x liquidity; outer Z", "not implemented before"),
]


def parse(expr: str):
    """Paper reconstructions are human-written (not LLM output), so the size limits are raised explicitly."""
    return dsl.parse(expr, max_nodes=400, max_depth=40, max_chars=2000)


def definitions() -> list[dict]:
    out = []
    for row, abbr, cls, e, assume, vs in P40:
        if e is not None:
            parse(e.replace(X, '"AAA"'))
        out.append({"row": row, "abbr": abbr, "class": cls, "expr": e, "assumptions": assume, "vs_existing": vs,
                    "factor_id": f"P40-{row:02d}-{abbr}"})
    return out


def freeze() -> dict:
    cfg = {"_comment": "Paper-40 fidelity definitions and evaluation design, frozen 2026-11-30 BEFORE any KRX performance of these definitions was computed. Retrospective study on data already seen; kr-protocol-1.0 results are unchanged.",
           "version": "paper40-1.0", "frozen_at": now_kst_iso(), "source": "arXiv:2509.23609v1 Table B1 (paraphrased in research/literature/paper01_factors_b1.json)",
           "global_assumptions": [line.strip() for line in __doc__.split("Global assumptions (frozen):")[1].strip().splitlines()],
           "factors": definitions(),
           "numbering": {"default": "Table B1 row = paper Factor number (positional)",
                         "conflict": "Section 6.3 names Factor 7 FSI (row 4) and Factor 34 FMAT (row 25); unresolved, both mappings reported"},
           "groups": {"P40_A_EXPLICIT": "class A", "P40_B_APPROX_MINOR": "class B", "P40_C_APPROX_MAJOR": "class C", "MULTI_AB": "A + B", "MULTI_ALL": "A + B + C"},
           "conditions": {"E1": "signal at the D close, filled at the D close, held to the D+1 close, no cost (paper-like DIAGNOSTIC; same-close fills are not guaranteed)",
                          "E2": "NH data after the D close, enter at the D+1 open, hold to the D+2 open (same contract), no cost",
                          "E3": "data.go.kr data (D+1 13:00), enter at the D+1 close, hold to the D+2 close, no cost",
                          "E4": "E3 timing with the KRX cost C_KR (0.0025% + 1 tick per side); sensitivities: E4_NH (E2 timing + C_KR), E4_PAPER (E3 timing + 0.025% per side)"},
           "single_factor": {"portfolio": "daily top 10% long / bottom 10% short (long-only = top 10%), equal weight, KR_PAPER universe (MAIN + SECOND, PIT), >= 10 series",
                             "direction": "primary = as published (higher value = long); secondary = sign of the polarity-segment long-short mean return of the same condition (never the evaluation period's sign)"},
           "multi_factor": {"standardisation": "daily cross-sectional z-score inside the eligible universe, clipped at +-3",
                            "static": "polarity = sign of the factor's mean daily long-short gross return over the polarity segment (paper: sign from historical long-short returns of the first segment); composite = equal-weight mean of polarity x z",
                            "dynamic": "polarity each day = sign of the cumulative gross return of the factor's single-factor strategy (long-short or long-only reference) known at decision time (realised lag 1 for E1, 2 for E2-E4); expanding window from the first date (paper: 'cumulative historical returns', window not stated)",
                            "portfolios": ["static_LS", "static_LO", "dynamic_LS_refLS", "dynamic_LS_refLO", "dynamic_LO_refLO", "dynamic_LO_refLS"]},
           "periods": {"polarity_segment": ["2020-01-03", "2022-12-29"], "evaluation": ["2023-01-02", "2026-11-26"],
                       "eval_pre_gpt4_cutoff": ["2023-01-02", "2023-04-28"], "eval_post_gpt4_cutoff": ["2023-05-02", "2026-11-26"], "full": ["2020-01-03", "2026-11-26"],
                       "note": "the 40 factors were generated by GPT-4 with training data to 2023-04 (paper Sec. 1/5.2), so 2023-05.. is post-cutoff for them"},
           "metrics": ["IC (Pearson)", "rank IC", "Sharpe (252)", "annualised arithmetic return", "cumulative compounded return", "max drawdown"],
           "llm_calls": 0, "nh_orders": 0}
    CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    h = hashlib.sha256(CFG.read_bytes()).hexdigest()
    (CFG.parent / "track1_paper40.sha256").write_text(h + "\n", encoding="utf-8")
    return {"sha256": h, "counts": {c: sum(1 for f in cfg["factors"] if f["class"] == c) for c in "ABCD"}}


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "freeze":
        print(freeze())
