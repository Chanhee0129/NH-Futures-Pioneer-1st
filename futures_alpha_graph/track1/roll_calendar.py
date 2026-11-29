"""Exchange contract calendars used to predict when the NH connected series changes contract.

The NH connected series (overseas chart-daily, cidx_yn=1) carries no contract id. Its roll session is predicted as
`anchor(contract) - k` sessions, where the anchor comes from the published exchange rule below and k is learned
from ground truth (Massive per-contract settlements, NH per-contract daily bars). The business-day calendar is the
product's own NH trading dates (so exchange holidays are taken from the data, not assumed), extended with weekdays
after the last NH date.

Rule labels with a suffix (FND_METAL, FND_GRAIN, FND_ENERGY, EOM_LIVESTOCK, LTD3F_EUREX, VIX30_EUREX) use the same
anchor as the base rule but learn their own offset k (families split by contract type).

Anchors (published contract rules, simplified to the session calendar):
  LTD3F   last trade = 3rd Friday of the contract month (CME/ICE/Eurex equity index quarterlies)
  LTD2F1  last trade = business day before the 2nd Friday (CME Nikkei)
  FX3W2   last trade = 2 business days before the 3rd Wednesday (CME FX, ICE DX, HKEX USD/CNH)
  FX3W1   last trade = 1 business day before the 3rd Wednesday (CME CAD)
  FND     last business day of the month before the contract month (first notice day for physically delivered
          CME treasuries, metals, grains, energy products whose roll precedes delivery)
  CL25    3 business days before the 25th calendar day of the month before the contract month (NYMEX WTI)
  NG1     3 business days before the 1st calendar day of the contract month (NYMEX Henry Hub)
  EOM     last business day of the contract month (live cattle, SOFR 1M, fed funds)
  LTHU    last Thursday of the contract month (feeder cattle)
  BD10    10th business day of the contract month (lean hogs)
  EUBD    2 exchange days before the 10th calendar day of the contract month (Eurex bond futures)
  HK2L    second-last business day of the contract month (HKEX index, SGX A50/Taiwan monthly)
  VIX30   30 calendar days before the 3rd Friday of the following month (Cboe VIX, Eurex VSTOXX)
  SR3Q    business day before the 3rd Wednesday of the month 3 months after the contract month (CME SOFR 3M)
"""
from __future__ import annotations

import pandas as pd

MONTH = {c: i + 1 for i, c in enumerate("FGHJKMNQUVXZ")}
Q = "HMUZ"
ALL12 = "FGHJKMNQUVXZ"

# product -> (anchor rule, contract months the NH front walks through). GC/MGC (no October), ZS (no Q/U) and HE (no May)
# follow the contract sequence observed in the Massive ground truth (2024-12 .. 2026-11).
RULES = {
    # CME equity index
    **{p: ("LTD3F", Q) for p in ("ES", "NQ", "YM", "RTY", "EMD", "M2K", "MES", "MNQ", "MYM")},
    "NKD": ("LTD2F1", Q), "NIY": ("LTD2F1", Q),
    # CME FX
    **{p: ("FX3W2", Q) for p in ("6A", "6B", "6E", "6J", "6S", "6N", "6M", "6Z", "E7", "J7", "M6A", "M6B", "M6E",
                                 "MSF", "RP", "RY")},
    "6C": ("FX3W1", Q), "MCD": ("FX3W1", Q), "6L": ("EOM_PREV", ALL12),
    # rates
    **{p: ("FND", Q) for p in ("ZT", "ZF", "Z3N", "ZN", "TN", "ZB", "UB")},
    "SR3": ("SR3Q", Q), "SR1": ("EOM", ALL12), "FF": ("EOM", ALL12),
    # energy
    "CL": ("CL25", ALL12), "MCL": ("CL25", ALL12), "QM": ("CL25", ALL12),
    "HO": ("FND_ENERGY", ALL12), "RB": ("FND_ENERGY", ALL12),
    "NG": ("NG1", ALL12), "QG": ("NG1", ALL12),
    # metals
    "GC": ("FND_METAL", "GJMQZ"), "MGC": ("FND_METAL", "GJMQZ"), "SI": ("FND_METAL", "HKNUZ"), "MSI": ("FND_METAL", "HKNUZ"),
    "HG": ("FND_METAL", "HKNUZ"), "MHG": ("FND_METAL", "HKNUZ"), "PL": ("FND_METAL", "FJNV"), "PA": ("FND_METAL", "HMUZ"),
    # grains
    "ZC": ("FND_GRAIN", "HKNUZ"), "ZW": ("FND_GRAIN", "HKNUZ"), "KW": ("FND_GRAIN", "HKNUZ"), "ZO": ("FND_GRAIN", "HKNUZ"),
    "ZS": ("FND_GRAIN", "FHKNX"), "ZL": ("FND_GRAIN", "FHKNQUVZ"), "ZM": ("FND_GRAIN", "FHKNQUVZ"), "ZR": ("FND_GRAIN", "FHKNUX"),
    # livestock
    "LE": ("EOM_LIVESTOCK", "GJMQVZ"), "GF": ("LTHU", "FHJKQUVX"), "HE": ("BD10", "GJMNQVZ"),
    # ICE US
    "DX": ("FX3W2", Q), "MEM": ("LTD3F", Q), "MFS": ("LTD3F", Q),
    # Eurex
    **{p: ("LTD3F_EUREX", Q) for p in ("FESX", "FDX", "FDXM", "FESB", "FSMI", "FSTB", "FXXP", "FMWO")},
    **{p: ("EUBD", Q) for p in ("FGBL", "FGBM", "FGBS", "FGBX", "FBTP", "FBTS", "FOAT", "FBON", "CONF")},
    "FVS": ("VIX30_EUREX", ALL12),
    # Cboe
    "VX": ("VIX30", ALL12), "VXM": ("VIX30", ALL12),
    # HKEX / SGX monthly
    **{p: ("HK2L", ALL12) for p in ("HSI", "HCEI", "HTI", "MCH", "SFC", "TWN")},
    "HCUS": ("FX3W2", ALL12),
}


def _cal(sessions: pd.DatetimeIndex, end: pd.Timestamp) -> pd.DatetimeIndex:
    s = pd.DatetimeIndex(sorted(set(pd.DatetimeIndex(sessions).normalize())))
    last = s[-1] if len(s) else pd.Timestamp("2000-01-03")
    ext = pd.bdate_range(last + pd.Timedelta(days=1), max(end, last) + pd.Timedelta(days=120))
    return s.append(ext)


def _on_or_before(cal: pd.DatetimeIndex, d: pd.Timestamp) -> pd.Timestamp:
    i = cal.searchsorted(d, side="right") - 1
    return cal[max(i, 0)]


def _nth_weekday(y: int, m: int, weekday: int, n: int) -> pd.Timestamp:
    d = pd.Timestamp(y, m, 1)
    d += pd.Timedelta(days=(weekday - d.weekday()) % 7)
    return d + pd.Timedelta(weeks=n - 1)


def _shift(cal: pd.DatetimeIndex, d: pd.Timestamp, n: int) -> pd.Timestamp:
    i = cal.searchsorted(d)
    return cal[min(max(i + n, 0), len(cal) - 1)]


def anchor(rule: str, y: int, m: int, cal: pd.DatetimeIndex) -> pd.Timestamp:
    """Anchor session for the contract of year y, month m (calendar `cal`)."""
    py, pm = (y, m - 1) if m > 1 else (y - 1, 12)
    month_sessions = cal[(cal.year == y) & (cal.month == m)]
    prev_sessions = cal[(cal.year == py) & (cal.month == pm)]
    rule = {"FND_ENERGY": "FND", "FND_METAL": "FND", "FND_GRAIN": "FND", "EOM_LIVESTOCK": "EOM",
            "LTD3F_EUREX": "LTD3F", "VIX30_EUREX": "VIX30"}.get(rule, rule)     # same anchor, separate k family
    if rule == "LTD3F":
        return _on_or_before(cal, _nth_weekday(y, m, 4, 3))
    if rule == "LTD2F1":
        return _shift(cal, _nth_weekday(y, m, 4, 2), -1)
    if rule in ("FX3W2", "FX3W1"):
        return _shift(cal, _nth_weekday(y, m, 2, 3), -2 if rule == "FX3W2" else -1)
    if rule == "FND":
        return prev_sessions[-1] if len(prev_sessions) else _on_or_before(cal, pd.Timestamp(y, m, 1) - pd.Timedelta(days=1))
    if rule == "EOM_PREV":
        return prev_sessions[-1] if len(prev_sessions) else _on_or_before(cal, pd.Timestamp(y, m, 1) - pd.Timedelta(days=1))
    if rule == "CL25":
        d25 = pd.Timestamp(py, pm, 25)
        base = d25 if d25 in set(cal) else _on_or_before(cal, d25)
        return _shift(cal, base, -3)
    if rule == "NG1":
        return _shift(cal, pd.Timestamp(y, m, 1), -3)
    if rule == "EOM":
        return month_sessions[-1] if len(month_sessions) else _on_or_before(cal, pd.Timestamp(y, m, 28))
    if rule == "LTHU":
        d = pd.Timestamp(y, m, 1) + pd.offsets.MonthEnd(0)
        d -= pd.Timedelta(days=(d.weekday() - 3) % 7)
        return _on_or_before(cal, d)
    if rule == "BD10":
        return month_sessions[9] if len(month_sessions) >= 10 else _shift(cal, pd.Timestamp(y, m, 1), 9)
    if rule == "EUBD":
        return _shift(cal, pd.Timestamp(y, m, 10), -2)
    if rule == "HK2L":
        return month_sessions[-2] if len(month_sessions) >= 2 else _on_or_before(cal, pd.Timestamp(y, m, 27))
    if rule == "VIX30":
        ny, nm = (y, m + 1) if m < 12 else (y + 1, 1)
        return _on_or_before(cal, _nth_weekday(ny, nm, 4, 3) - pd.Timedelta(days=30))
    if rule == "SR3Q":
        ty, tm = (y, m + 3) if m <= 9 else (y + 1, m - 9)
        return _shift(cal, _nth_weekday(ty, tm, 2, 3), -1)
    raise ValueError(rule)


def contract_schedule(product: str, sessions, start: str, end: str) -> pd.DataFrame:
    """One row per contract month in the NH front cycle: contract label, anchor session (date)."""
    rule, months = RULES[product]
    cal = _cal(pd.DatetimeIndex(sessions), pd.Timestamp(end))
    rows = []
    for y in range(pd.Timestamp(start).year - 1, pd.Timestamp(end).year + 2):
        for c in months:
            a = anchor(rule, y, MONTH[c], cal)
            rows.append({"contract": f"{product}{c}{str(y)[-2:]}", "year": y, "month": MONTH[c], "anchor": a})
    df = pd.DataFrame(rows).sort_values("anchor").reset_index(drop=True)
    return df[(df.anchor >= pd.Timestamp(start) - pd.Timedelta(days=200)) & (df.anchor <= pd.Timestamp(end) + pd.Timedelta(days=200))]


def predicted_rolls(product: str, sessions, k: int, start: str, end: str) -> pd.DataFrame:
    """Roll session = the session k sessions before the expiring contract's anchor; the series is on the next
    contract from that session on. Returns rows (from_contract, to_contract, anchor, roll_session)."""
    sch = contract_schedule(product, sessions, start, end)
    cal = _cal(pd.DatetimeIndex(sessions), pd.Timestamp(end))
    out = []
    for i in range(len(sch) - 1):
        a = sch.iloc[i]
        out.append({"from": a.contract, "to": sch.iloc[i + 1].contract, "anchor": a.anchor,
                    "roll_session": _shift(cal, a.anchor, -k)})
    return pd.DataFrame(out)
