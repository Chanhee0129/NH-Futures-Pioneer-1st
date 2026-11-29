"""Factor sets for the domestic (KRX) evaluation.

B1R — the 7 paper Table B1 factors that Phase 1 could only run as VARIANTs (spot / basis / premium part removed). With
      the KRX panel those parts exist, so the paper description is followed again. Kept separate from B1 (the original
      variants stay as they were). Interpretation choices are written next to each formula; the paper's code is not
      published, so these remain text-based reconstructions.
      premium = (futures - spot) / spot (panel definition); basis = spot - futures.
"""
from __future__ import annotations

from futures_alpha_graph.factors import dsl

ATR14 = 'ts_mean(max2(max2(hi("X") - lo("X"), abs(hi("X") - lag(cl("X"), 1))), abs(lo("X") - lag(cl("X"), 1))), 14)'

B1R = [
    ("B1R-01-IMVSI", "IMVSI restored", "B1-01-IMVSI",
     'zscore(ts_mean(cl("X"), 5) - ts_mean(cl("X"), 20), 60) + zscore(ts_std(ret("X"), 10), 60) + zscore(prem("X"), 60)',
     "sentiment = premium / spot = prem; equal-weight sum of the three normalised parts (weights not stated)"),
    ("B1R-02-ALOWS", "ALOWS restored", "B1-02-ALOWS",
     f'zscore(vol("X") / op("X"), 60) + zscore({ATR14} / spot("X"), 60) + zscore(ewm(prem("X"), 10), 60)',
     "ATR(14) / spot price and 10-day EMA of the premium-discount ratio restored"),
    ("B1R-08-FPS", "FPS restored", "B1-08-FPS",
     'zscore(ts_mean(basis("X") / spot("X"), 7), 60) + zscore(vol("X") / ts_mean(vol("X"), 7), 60) + zscore((hi("X") - lo("X")) / ((op("X") + cl("X")) / 2), 60)',
     "basis strength = 7-day mean of basis / spot restored"),
    ("B1R-11-FPDI", "FPDI restored", "B1-11-FPDI",
     'zscore(diff(basis("X") / spot("X"), 1), 60) + zscore((hi("X") - lo("X")) / cl("X") * vol("X"), 60)',
     "basis movement = 1-day change of basis / spot restored"),
    ("B1R-12-FMSI", "FMSI restored", "B1-12-FMSI",
     'zscore(prem("X"), 60) + zscore(ts_sum(vol("X") * ret("X"), 7) / ts_sum(vol("X"), 7), 60)',
     "premium-discount as a percentage of spot restored"),
    ("B1R-20-FIG", "FIG restored", "B1-20-FIG",
     'zscore((hi("X") - lo("X")) / op("X"), 60) + zscore(prem("X"), 60) + zscore(vol("X") / ts_max(vol("X"), 20), 60)',
     "premium-discount influence = premium / spot restored; max-volume window 20 days (not stated)"),
    ("B1R-22-MMM", "MMM restored", "B1-22-MMM",
     'zscore(diff(prem("X"), 1), 60) + zscore(hi("X") - lo("X"), 60) + zscore(diff(vol("X"), 1), 60)',
     "premium-discount momentum = 1-day change of the premium-discount ratio restored"),
]


def b1r() -> list[dict]:
    out = []
    for fid, name, orig, expr, note in B1R:
        dsl.parse(expr.replace('"X"', '"AAA"'))
        out.append({"factor_id": fid, "factor_name": name, "restores": orig, "expr": expr, "implementation_note": note,
                    "status": "RESTORED_FROM_TEXT", "origin": "PAPER_REPRODUCTION", "group": "B1R"})
    return out
